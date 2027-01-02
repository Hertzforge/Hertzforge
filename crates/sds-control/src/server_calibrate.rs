//! The station calibration methods of the [`Service`] (schema/PROTOCOL.md,
//! "Station Calibration"): a plan, a run beside the other modules' runs under the
//! same run exclusion and controller rules, and the answers a run waits on.
//!
//! Two answers are a person's alone and refused to an agent, here and by the
//! seat: the acknowledgment that calibration is about to start with the drive
//! outputs disconnected from the amplifier, and the acceptance of corrections. An
//! agent may confirm a connection and enter a device's limits, so a run can be
//! walked by an agent with a person at the bench.

use super::{Conn, Service};
use crate::calibrate::bench::{self, Bench, Errors};
use crate::calibrate::meter::{self as cmeter, InstrumentMeter};
use crate::calibrate::run::{CalibrationRun, Phase, Prepared, RecordParts};
use crate::calibrate::station::{EngineStation, Flags, Opened, Opener};
use crate::protocol::{self, ErrorCode, MethodError};
use crate::station::{self, Selection, StationPlan};
use hertzforge_calibration::procedure::{Mode, PlanChannel, PlanInput, Session, Timing};
use hertzforge_calibration::record::{
    ChannelCorrection, ChannelRef, Device, Direction, Reference, Station,
};
use hertzforge_calibration::spec::{self, Coupling, Function, Role, Spec};
use hertzforge_calibration::{store, Correction, Date};
use hertzforge_channel_table::{
    Channel, ChannelRole, ChannelTable, Interface, PhysicalChannelRef, Units,
};
use hertzforge_hal::DiscoveredDevice;
use hertzforge_module_abi::StationClass;
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::sync::{Arc, OnceLock, Weak};
use std::time::{Duration, Instant};

/// The rate a hardware station is calibrated at: a whole number of 1 kHz periods
/// in every one-second window.
pub const HARDWARE_RATE_HZ: f64 = 51_200.0;
/// The rate a DT9837A is calibrated at. Its clock is a 48 MHz reference through a PLL, and
/// this rate is 24 MHz / 512, so it comes out whole; a one-second window holds whole 1 kHz
/// periods.
pub const DT9837_RATE_HZ: f64 = 46_875.0;
/// The rates a DT9837A calibration takes: from the slowest its output runs at to the
/// module's fastest.
const DT9837_RATES_HZ: (f64, f64) = (10_000.0, 52_734.0);
/// How far that module's programmed rate may be from the one asked, as a fraction.
const DT9837_RATE_TOLERANCE: f64 = 1.0e-3;
/// An output's range when its specification gives none, volts.
const DEFAULT_OUTPUT_RANGE_V: f64 = 10.0;
/// An input's range when neither the device nor its specification gives one.
const DEFAULT_INPUT_RANGE_V: f64 = 5.0;
/// The longest `calibrate.wait` holds a call.
const WAIT_MAX: Duration = Duration::from_secs(30);
/// How long the shutdown waits for a stopped calibration to end.
pub const SHUTDOWN_PATIENCE: Duration = Duration::from_secs(10);
/// The folder under the records' own where a simulated station's records go, so
/// they are never read as the hardware station's calibration.
pub const SIMULATED_RECORDS: &str = "simulated";
/// The folder of the station's own specification files, under its records'.
pub const SPECS_DIR: &str = "specs";

pub(super) fn refused(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message)
}

fn not_configured() -> MethodError {
    refused(
        "not_configured",
        "No calibration is configured; configure one first.",
    )
}

/// The parameters `calibrate.plan` and `calibrate.configure` share.
struct Asked {
    mode: Mode,
    meter: Option<String>,
    source: Option<String>,
    operator: String,
    ambient_c: Option<f64>,
    warm_up_min: Option<f64>,
    /// The sample rate, Hz; a DT9837A station only.
    rate_hz: Option<f64>,
}

fn mode_param(params: &Map<String, Value>) -> Result<Mode, MethodError> {
    match protocol::param_str(params, "mode")? {
        Some("calibrate") => Ok(Mode::Calibrate),
        Some("verify") => Ok(Mode::Verify),
        Some("quick_check") => Ok(Mode::QuickCheck),
        _ => Err(MethodError::bad_params(
            "mode",
            "\"mode\" is \"calibrate\", \"verify\" or \"quick_check\"",
        )),
    }
}

fn asked(params: &Map<String, Value>) -> Result<Asked, MethodError> {
    for k in params.keys() {
        if ![
            "mode",
            "meter",
            "source",
            "operator",
            "ambient_c",
            "warm_up_min",
            "rate_hz",
        ]
        .contains(&k.as_str())
        {
            return Err(MethodError::bad_params(
                k,
                format!("a calibration takes no \"{k}\""),
            ));
        }
    }
    Ok(Asked {
        mode: mode_param(params)?,
        meter: protocol::param_str(params, "meter")?
            .filter(|s| !s.is_empty())
            .map(str::to_owned),
        source: protocol::param_str(params, "source")?
            .filter(|s| !s.is_empty())
            .map(str::to_owned),
        operator: protocol::param_str(params, "operator")?
            .unwrap_or("")
            .trim()
            .to_owned(),
        ambient_c: protocol::param_f64(params, "ambient_c")?,
        warm_up_min: protocol::param_f64(params, "warm_up_min")?,
        rate_hz: protocol::param_f64(params, "rate_hz")?,
    })
}

/// The station's own specification files, with the files that could not be read.
pub fn station_specs(data_root: &Path) -> (Vec<Spec>, Vec<String>) {
    let dir = store::dir(data_root).join(SPECS_DIR);
    let mut specs = Vec::new();
    let mut refused = Vec::new();
    let Ok(rd) = std::fs::read_dir(&dir) else {
        return (specs, refused);
    };
    let mut paths: Vec<PathBuf> = rd
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.extension().is_some_and(|x| x == "json"))
        .collect();
    paths.sort();
    for p in paths {
        match std::fs::read_to_string(&p)
            .map_err(|e| e.to_string())
            .and_then(|t| Spec::from_json(&t))
        {
            Ok(s) => specs.push(s),
            Err(e) => refused.push(format!("{}: {e}", p.display())),
        }
    }
    (specs, refused)
}

fn largest_range(specs: &[Spec], product: &str, role: Role) -> Option<f64> {
    specs
        .iter()
        .filter(|s| s.model == product && s.role == role)
        .flat_map(|s| s.lines.iter())
        .filter(|l| l.function == Function::DcVoltage)
        .map(|l| l.range_v)
        .fold(None, |m: Option<f64>, r| Some(m.map_or(r, |m| m.max(r))))
}

/// The station a calibration runs on, as the planner and the record see it.
pub(super) struct Shape {
    pub(super) outputs: Vec<PlanChannel>,
    pub(super) inputs: Vec<PlanChannel>,
    /// The inputs again on their smaller ranges, which a calibration covers too.
    pub(super) smaller_ranges: Vec<PlanChannel>,
    pub(super) devices: Vec<Device>,
    pub(super) backend: &'static str,
    pub(super) fs: f64,
    /// Each device's id and the channels' `device/channel` names, for the hardware.
    pub(super) device_ids: Vec<String>,
    pub(super) output_names: Vec<String>,
    pub(super) input_names: Vec<String>,
    /// Set on a DT9837A station.
    pub(super) dt9837: Option<Dt9837Station>,
}

/// What a DT9837A station needs beyond its channels.
#[derive(Debug, Clone, Copy)]
pub(super) struct Dt9837Station {
    /// The operator's acknowledgment of an experimental station.
    acknowledged: bool,
    /// The emulator, whose records are kept apart from a real card's.
    emulated: bool,
}

fn trailing(id: &str) -> &str {
    id.rsplit('/').next().unwrap_or(id)
}

fn sim_shape(errors: &Errors) -> Shape {
    let out = |c: ChannelRef| PlanChannel {
        channel: c,
        product: bench::OUTPUT_MODEL.into(),
        range_v: bench::OUTPUT_RANGE_V,
        coupling: None,
    };
    let inp = |c: ChannelRef| PlanChannel {
        channel: c,
        product: bench::INPUT_MODEL.into(),
        range_v: bench::INPUT_RANGE_V,
        coupling: Some(Coupling::Dc),
    };
    let outputs: Vec<PlanChannel> = bench::outputs(errors).into_iter().map(out).collect();
    let inputs: Vec<PlanChannel> = bench::inputs(errors).into_iter().map(inp).collect();
    Shape {
        smaller_ranges: Vec::new(),
        output_names: outputs
            .iter()
            .map(|c| format!("{}/{}", c.channel.device_id, c.channel.channel))
            .collect(),
        input_names: inputs
            .iter()
            .map(|c| format!("{}/{}", c.channel.device_id, c.channel.channel))
            .collect(),
        outputs,
        inputs,
        devices: vec![
            Device {
                device_id: bench::OUTPUT_DEVICE.into(),
                product: bench::OUTPUT_MODEL.into(),
                serial: String::new(),
            },
            Device {
                device_id: bench::INPUT_DEVICE.into(),
                product: bench::INPUT_MODEL.into(),
                serial: String::new(),
            },
        ],
        backend: "sim",
        fs: bench::RATE_HZ,
        device_ids: Vec::new(),
        dt9837: None,
    }
}

pub(super) fn hardware_shape(
    devices: &[DiscoveredDevice],
    specs: &[Spec],
) -> Result<Shape, MethodError> {
    let mut s = Shape {
        outputs: Vec::new(),
        inputs: Vec::new(),
        smaller_ranges: Vec::new(),
        devices: Vec::new(),
        backend: "ni",
        fs: HARDWARE_RATE_HZ,
        device_ids: Vec::new(),
        output_names: Vec::new(),
        input_names: Vec::new(),
        dt9837: None,
    };
    for d in devices {
        if d.inputs.is_empty() && d.outputs.is_empty() {
            continue;
        }
        s.device_ids.push(d.id.clone());
        s.devices.push(Device {
            device_id: d.id.clone(),
            product: d.product.clone(),
            serial: d.serial.clone(),
        });
        for c in &d.outputs {
            let range =
                largest_range(specs, &d.product, Role::Output).unwrap_or(DEFAULT_OUTPUT_RANGE_V);
            s.output_names.push(format!("{}/{}", d.id, trailing(&c.id)));
            s.outputs.push(PlanChannel {
                channel: ChannelRef {
                    device_id: d.id.clone(),
                    channel: trailing(&c.id).into(),
                    direction: Direction::Output,
                },
                product: d.product.clone(),
                range_v: range,
                coupling: None,
            });
        }
        for c in &d.inputs {
            let range = d
                .ai_max_mv
                .map(|mv| f64::from(mv) / 1000.0)
                .or_else(|| largest_range(specs, &d.product, Role::Input))
                .unwrap_or(DEFAULT_INPUT_RANGE_V);
            s.input_names.push(format!("{}/{}", d.id, trailing(&c.id)));
            s.inputs.push(PlanChannel {
                channel: ChannelRef {
                    device_id: d.id.clone(),
                    channel: trailing(&c.id).into(),
                    direction: Direction::Input,
                },
                product: d.product.clone(),
                range_v: range,
                coupling: Some(Coupling::Dc),
            });
        }
    }
    if s.outputs.is_empty() {
        return Err(refused(
            "no_outputs",
            "The selected station has no drive outputs; a calibration starts from a \
             calibrated output.",
        ));
    }
    Ok(s)
}

/// The DT9837A's shape: the same channels, at a rate its clock gives.
fn dt9837_shape(
    device: &DiscoveredDevice,
    specs: &[Spec],
    acknowledged: bool,
    rate_hz: Option<f64>,
) -> Result<Shape, MethodError> {
    let mut s = hardware_shape(std::slice::from_ref(device), specs)?;
    s.backend = "dt9837";
    s.fs = rate_hz.unwrap_or(DT9837_RATE_HZ);
    for i in &s.inputs {
        let mut ranges: Vec<f64> = specs
            .iter()
            .filter(|f| f.model == i.product && f.role == Role::Input)
            .flat_map(|f| &f.lines)
            .filter(|l| l.function == Function::DcVoltage && l.range_v < i.range_v)
            .map(|l| l.range_v)
            .collect();
        ranges.sort_by(|a, b| b.total_cmp(a));
        ranges.dedup();
        s.smaller_ranges
            .extend(ranges.into_iter().map(|range_v| PlanChannel {
                range_v,
                ..i.clone()
            }));
    }
    s.dt9837 = Some(Dt9837Station {
        acknowledged,
        emulated: device.simulated,
    });
    Ok(s)
}

/// The channel table a calibration runs the station with: every input in volts at
/// its range, then every output.
pub(super) fn table_for(shape: &Shape) -> ChannelTable {
    let mut channels = Vec::new();
    let row = |index: u32, c: &PlanChannel, role: ChannelRole| {
        let mut ch = Channel::new(index);
        ch.enabled = true;
        ch.interface = Interface::SingleEnded;
        ch.units = Units::VoltageV;
        ch.sensitivity_mv_per_eu = 1000.0;
        ch.range_max = c.range_v;
        ch.role = role;
        ch.description = format!(
            "calibration {} {}/{}",
            if role == ChannelRole::Drive {
                "output"
            } else {
                "input"
            },
            c.channel.device_id,
            c.channel.channel
        );
        ch.physical = Some(PhysicalChannelRef {
            device_id: c.channel.device_id.clone(),
            channel: c.channel.channel.clone(),
        });
        ch
    };
    for c in &shape.inputs {
        channels.push(row(channels.len() as u32 + 1, c, ChannelRole::Monitor));
    }
    for c in &shape.outputs {
        channels.push(row(channels.len() as u32 + 1, c, ChannelRole::Drive));
    }
    let mut t = ChannelTable::default_with_channels(channels.len());
    t.channels = channels;
    t
}

fn named(params: &Map<String, Value>, key: &str) -> Option<String> {
    params.get(key).and_then(Value::as_str).map(str::to_owned)
}

/// The meter a run reads, and what it says of itself.
struct MeterPlan {
    meter: InstrumentMeter,
    identity: String,
    reference: Option<Map<String, Value>>,
}

/// The reference record of a meter: its identity, model, serial and its own
/// calibration dates as entered.
fn reference_of(
    identity: &str,
    entered: Option<&Map<String, Value>>,
    spec_model: &str,
) -> Reference {
    let parts: Vec<&str> = identity.split(',').map(str::trim).collect();
    let model = parts
        .get(1)
        .filter(|s| !s.is_empty())
        .map_or_else(|| spec_model.to_owned(), |s| (*s).to_owned());
    let date = |k: &str| {
        entered
            .and_then(|o| o.get(k))
            .and_then(Value::as_str)
            .and_then(|s| Date::parse(s).ok())
    };
    Reference {
        identity: identity.to_owned(),
        model,
        serial: parts.get(2).map(|s| (*s).to_owned()).unwrap_or_default(),
        calibrated_on: date("calibrated_on"),
        due_on: date("due_on"),
        certificate: entered
            .and_then(|o| o.get("certificate"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned(),
    }
}

impl Service {
    fn calibration_slot(&self) -> std::sync::MutexGuard<'_, Option<Bench>> {
        match self.calibration_bench.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        }
    }

    /// For tests: the simulated bench the next calibration on the simulator runs on
    /// (the default bench when none is installed). The wire offers none.
    pub fn set_calibration_bench(&self, bench: Option<Bench>) {
        *self.calibration_slot() = bench;
    }

    /// The meter named, from the station's instruments, or the simulated bench's.
    fn meter_for(
        &self,
        name: Option<&str>,
        bench: Option<&Bench>,
        flags: &Arc<Flags>,
    ) -> Result<MeterPlan, MethodError> {
        let (mut meter, driver) = match (name, bench) {
            (Some(name), _) => {
                let bank = self.bank().ok_or_else(|| {
                    refused(
                        "no_meter",
                        format!(
                            "The station has no instruments, so no meter \"{name}\"; add the \
                             reference meter to the station's instrument list."
                        ),
                    )
                })?;
                let info = bank.info(name).ok_or_else(|| {
                    refused(
                        "no_meter",
                        format!("The station has no instrument \"{name}\"."),
                    )
                })?;
                let driver = info.driver.clone();
                if !is_meter(&driver) {
                    return Err(refused(
                        "not_a_meter",
                        format!("The instrument \"{name}\" is a {driver}, not a reference meter."),
                    ));
                }
                let n = name.to_owned();
                let call: cmeter::Call =
                    Box::new(move |command: &str, args: Value| bank.action(&n, command, &args));
                let manual = driver == sds_instruments::meter::MANUAL_DRIVER;
                (InstrumentMeter::new(call, manual, flags.clone()), driver)
            }
            (None, Some(b)) => (
                InstrumentMeter::new(
                    cmeter::owned(cmeter::bench_meter(b.clone())),
                    false,
                    flags.clone(),
                ),
                sds_instruments::meter::SIM_DRIVER.to_owned(),
            ),
            (None, None) => {
                return Err(MethodError::bad_params(
                    "meter",
                    "Name the reference meter: an instrument of the station's list.",
                ))
            }
        };
        let identity = meter
            .ask("identify")
            .ok()
            .and_then(|v| v.as_str().map(str::to_owned))
            .unwrap_or_else(|| format!("a {driver} meter"));
        let reference = meter
            .ask("reference")
            .ok()
            .and_then(|v| v.as_object().cloned());
        Ok(MeterPlan {
            meter,
            identity,
            reference,
        })
    }

    /// Everything a calibration needs that the station and the meter say, without
    /// opening the station or driving anything.
    async fn calibration_basis(
        &self,
        a: &Asked,
        flags: &Arc<Flags>,
    ) -> Result<
        (
            PlanInput,
            Shape,
            Option<Bench>,
            MeterPlan,
            Vec<String>,
            Vec<ChannelCorrection>,
            Option<Spec>,
        ),
        MethodError,
    > {
        let (selection, devices) = {
            let inner = self.inner.lock().await;
            (
                inner.stations.selected().clone(),
                inner.stations.devices().to_vec(),
            )
        };
        let (own, unreadable) = station_specs(&self.opts.data_root);
        let mut specs = spec::built_in();
        specs.extend(bench::specs());
        specs.extend(own);
        let mut notes: Vec<String> = unreadable
            .into_iter()
            .map(|u| format!("a specification file could not be read: {u}"))
            .collect();
        if let Some(r) = a.rate_hz {
            if !matches!(selection, Selection::Dt9837 { .. }) {
                return Err(MethodError::bad_params(
                    "rate_hz",
                    "Only the DT9837A station takes a sample rate for its calibration.",
                ));
            }
            if !(DT9837_RATES_HZ.0..=DT9837_RATES_HZ.1).contains(&r) {
                return Err(MethodError::bad_params(
                    "rate_hz",
                    format!(
                        "The sample rate is from {} to {} Hz.",
                        DT9837_RATES_HZ.0, DT9837_RATES_HZ.1
                    ),
                ));
            }
        }
        let (shape, bench) = match &selection {
            Selection::Sim => {
                let b = self
                    .calibration_slot()
                    .clone()
                    .unwrap_or_else(|| Bench::new(Errors::default()));
                (sim_shape(b.errors()), Some(b))
            }
            Selection::Ni { devices: chosen } => {
                let selected: Vec<DiscoveredDevice> = devices
                    .iter()
                    .filter(|d| chosen.contains(&d.id))
                    .cloned()
                    .collect();
                (hardware_shape(&selected, &specs)?, None)
            }
            Selection::Dt9837 {
                device,
                acknowledged,
            } => {
                let d = devices.iter().find(|d| &d.id == device).ok_or_else(|| {
                    refused(
                        "devices_absent",
                        format!("The selected DT9837A {device} is not in the last scan."),
                    )
                })?;
                (dt9837_shape(d, &specs, *acknowledged, a.rate_hz)?, None)
            }
            // Station calibration has not been tried on this station, so it is refused by
            // name rather than planned as if it were NI.
            Selection::Lanxi { .. } => {
                return Err(refused(
                    "plan_refused",
                    "station calibration does not support the LAN-XI station yet",
                ));
            }
        };
        let m = self.meter_for(a.meter.as_deref(), bench.as_ref(), flags)?;
        let spec_name = m
            .reference
            .as_ref()
            .and_then(|o| o.get("spec"))
            .and_then(Value::as_str)
            .map(str::to_owned);
        let meter_spec = spec_name
            .as_deref()
            .and_then(|n| {
                specs
                    .iter()
                    .find(|s| s.model == n && s.role == Role::Reference)
            })
            .cloned();
        match (&spec_name, &meter_spec) {
            (None, _) => notes.push(
                "the meter's entry names no specification file (\"reference\": {\"spec\"}); a \
                 calibration or a verification needs one"
                    .into(),
            ),
            (Some(n), None) => notes.push(format!(
                "no reference specification named \"{n}\" in the station's specification files"
            )),
            _ => {}
        }
        let source = match &a.source {
            None => None,
            Some(s) => Some(
                shape
                    .outputs
                    .iter()
                    .find(|o| format!("{}/{}", o.channel.device_id, o.channel.channel) == *s)
                    .map(|o| o.channel.clone())
                    .ok_or_else(|| {
                        MethodError::bad_params(
                            "source",
                            format!("\"{s}\" is not an output of the station"),
                        )
                    })?,
            ),
        };
        // The corrections in force now, from the record that applies, where the
        // station's policy applies them: the as-found condition.
        let in_force = match &selection {
            // Refused when the shape was planned, above.
            Selection::Sim | Selection::Lanxi { .. } => Vec::new(),
            Selection::Ni { .. } | Selection::Dt9837 { .. } => {
                let root = self.opts.data_root.clone();
                let policy = hertzforge_station::calibration::StationPolicy::read(&root)
                    .map_err(|e| refused("calibration_policy", e))?;
                let stamp = hertzforge_station::calibration::build_raw(|| {
                    hertzforge_station::calibration::resolve_at(
                        &root,
                        &shape.devices,
                        &shape.input_names,
                        &shape.output_names,
                        hertzforge_station::calibration::today_utc(),
                    )
                })
                .map_err(|e| refused("calibration_refused", e.to_string()))?
                .0;
                if policy.apply_corrections {
                    stamp
                        .corrections
                        .iter()
                        .map(|c| ChannelCorrection {
                            channel: c.channel.clone(),
                            range_v: c.range_v,
                            coupling: c.coupling,
                            correction: Correction {
                                gain: c.gain,
                                offset_v: c.offset_v,
                            },
                            rate_hz: c.rate_hz,
                            gain_per_hz: c.gain_per_hz,
                            replaces: None,
                        })
                        .collect()
                } else {
                    Vec::new()
                }
            }
        };
        let input = PlanInput {
            mode: a.mode,
            outputs: shape.outputs.clone(),
            inputs: shape
                .inputs
                .iter()
                .chain(&shape.smaller_ranges)
                .cloned()
                .collect(),
            specs,
            meter_spec: meter_spec.clone(),
            source,
            rate_hz: Some(shape.fs),
        };
        Ok((input, shape, bench, m, notes, in_force, meter_spec))
    }

    /// `calibrate.choices`: the reference meters and the source outputs a calibration can
    /// name, from a scan. Nothing is opened.
    pub(super) async fn calibrate_choices(&self) -> Result<Value, MethodError> {
        let (selection, devices) = {
            let inner = self.inner.lock().await;
            (
                inner.stations.selected().clone(),
                inner.stations.devices().to_vec(),
            )
        };
        let specs = spec::built_in();
        let shape = match &selection {
            Selection::Sim => Some(sim_shape(&Errors::default())),
            Selection::Ni { devices: chosen } => {
                let selected: Vec<DiscoveredDevice> = devices
                    .iter()
                    .filter(|d| chosen.contains(&d.id))
                    .cloned()
                    .collect();
                hardware_shape(&selected, &specs).ok()
            }
            Selection::Dt9837 { device, .. } => devices
                .iter()
                .find(|d| &d.id == device)
                .and_then(|d| hardware_shape(std::slice::from_ref(d), &specs).ok()),
            Selection::Lanxi { .. } => None,
        };
        let outputs: Vec<String> = shape
            .iter()
            .flat_map(|s| &s.outputs)
            .map(|o| format!("{}/{}", o.channel.device_id, o.channel.channel))
            .collect();
        let on_usb = tokio::task::spawn_blocking(sds_instruments::usbtmc::connected)
            .await
            .unwrap_or_else(|e| Err(e.to_string()));
        let listed = sds_instruments::list::read(&self.opts.data_root)
            .ok()
            .flatten()
            .unwrap_or_default();
        let bank = self.bank();
        let meters: Vec<Value> = bank
            .iter()
            .flat_map(|b| b.list())
            .filter(|i| is_meter(&i.driver))
            .map(|i| {
                // Only a meter on USB can be looked for without asking it anything.
                let address = listed
                    .iter()
                    .find(|e| e.name == i.name)
                    .and_then(|e| e.usb());
                let connected = match (&address, &on_usb) {
                    (Some(a), Ok(found)) => Some(found.iter().any(|f| a.is(&f.address))),
                    _ => None,
                };
                json!({"name": i.name, "title": i.title, "connected": connected})
            })
            .collect();
        let not_listed: Vec<Value> = on_usb
            .iter()
            .flatten()
            .filter(|f| {
                !listed
                    .iter()
                    .any(|e| e.usb().is_some_and(|a| a.is(&f.address)))
            })
            .map(|f| json!({"title": f.title, "usb": f.address.to_string()}))
            .collect();
        Ok(json!({
            "meters": meters,
            "not_listed": not_listed,
            "outputs": outputs,
            "bench_meter": matches!(selection, Selection::Sim),
        }))
    }

    /// `calibrate.plan`: the steps a calibration would take on this station, without
    /// opening it.
    pub(super) async fn calibrate_plan(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let a = asked(params)?;
        let flags = Arc::new(Flags::default());
        let (input, shape, _, m, notes, in_force, _) = self.calibration_basis(&a, &flags).await?;
        let session = Session::new(input, &in_force, Timing::default())
            .map_err(|e| refused("plan_refused", e))?;
        Ok(json!({
            "mode": a.mode.name(),
            "plan": session.plan(),
            "station": station_json(&shape),
            "meter": {"identity": m.identity, "reference": m.reference},
            "corrections_in_force": in_force,
            "notes": notes,
        }))
    }

    /// `calibrate.configure`: a run, configured; nothing is opened or driven.
    pub(super) async fn calibrate_configure(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let a = asked(params)?;
        {
            let inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            inner.run_active()?;
            if inner.sim_running() {
                return Err(refused(
                    "run_active",
                    "A simulation is running; stop it first.",
                ));
            }
        }
        if a.mode != Mode::QuickCheck && a.operator.is_empty() {
            return Err(MethodError::bad_params(
                "operator",
                "A calibration or a verification names its operator, for the record.",
            ));
        }
        let flags = Arc::new(Flags::default());
        let (input, shape, bench, m, mut notes, in_force, meter_spec) =
            self.calibration_basis(&a, &flags).await?;
        let session = Session::new(input, &in_force, Timing::default())
            .map_err(|e| refused("plan_refused", e))?;
        notes.extend(session.plan().notes.iter().cloned());
        let interval_days = if session.plan().steps.is_empty() {
            365
        } else {
            interval_of(&shape, &session)
        };
        let reference = reference_of(
            &m.identity,
            m.reference.as_ref(),
            meter_spec.as_ref().map_or("", |s| s.model.as_str()),
        );
        let records = store::dir(&self.opts.data_root);
        let simulated = bench.is_some() || shape.dt9837.is_some_and(|d| d.emulated);
        let dir = if simulated {
            records.join(SIMULATED_RECORDS)
        } else {
            records
        };
        let parts = RecordParts {
            operator: a.operator.clone(),
            ambient_c: a.ambient_c,
            warm_up_min: a.warm_up_min,
            software: format!("sds-control {}", env!("CARGO_PKG_VERSION")),
            station: Station {
                backend: shape.backend.into(),
                devices: shape.devices.clone(),
                rate_hz: Some(shape.fs),
                driver: String::new(),
            },
            reference,
            interval_days,
            dir,
        };
        let slot: Arc<OnceLock<Weak<CalibrationRun>>> = Arc::new(OnceLock::new());
        let log_slot = slot.clone();
        let log: Arc<dyn Fn(String) + Send + Sync> = Arc::new(move |text: String| {
            if let Some(run) = log_slot.get().and_then(Weak::upgrade) {
                run.log("station", text);
            }
        });
        let opener = self.calibration_opener(&shape, bench.clone());
        let station = EngineStation::new(
            opener,
            table_for(&shape),
            shape.fs,
            shape.outputs.iter().map(|c| c.channel.clone()).collect(),
            shape.inputs.iter().map(|c| c.channel.clone()).collect(),
            flags.clone(),
            log,
        )
        .with_rate_tolerance(if shape.dt9837.is_some() {
            DT9837_RATE_TOLERANCE
        } else {
            0.0
        });
        let run_id = {
            let mut inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            inner.run_active()?;
            inner.calibrate_runs += 1;
            format!("calibrate-{:04}", inner.calibrate_runs)
        };
        let notify_slot = slot.clone();
        let svc = Arc::downgrade(self);
        let notify: Arc<dyn Fn() + Send + Sync> = Arc::new(move || {
            if let (Some(svc), Some(run)) =
                (svc.upgrade(), notify_slot.get().and_then(Weak::upgrade))
            {
                svc.emit("calibrate.state", run.state_json());
            }
        });
        let run = CalibrationRun::new(
            Prepared {
                id: run_id,
                session,
                station,
                meter: m.meter,
                flags,
                parts,
                bench,
                station_json: station_json(&shape),
                notes,
            },
            notify,
        );
        let _ = slot.set(Arc::downgrade(&run));
        let state = run.state_json();
        {
            let mut inner = self.inner.lock().await;
            inner.calibration = Some(run);
        }
        self.emit("calibrate.state", state.clone());
        Ok(state)
    }

    pub(super) fn calibration_opener(&self, shape: &Shape, bench: Option<Bench>) -> Opener {
        match bench {
            Some(b) => {
                let speed = self.sim_speed();
                Box::new(move || {
                    Ok(Opened {
                        backend: b.backend(speed),
                        class: StationClass::HertzforgeSim,
                        keep: None,
                    })
                })
            }
            None => {
                let plan = match shape.dt9837 {
                    Some(d) => StationPlan::Dt9837 {
                        device: shape.device_ids.first().cloned().unwrap_or_default(),
                        inputs: shape.input_names.clone(),
                        outputs: shape.output_names.clone(),
                        fs_hz: shape.fs,
                        acknowledged: d.acknowledged,
                    },
                    None => StationPlan::Ni {
                        devices: shape.device_ids.clone(),
                        inputs: shape.input_names.clone(),
                        outputs: shape.output_names.clone(),
                        fs_hz: shape.fs,
                    },
                };
                let scanner = self.opts.scanner.clone();
                let root = self.opts.data_root.clone();
                let bind = self.opts.bind.clone();
                Box::new(move || {
                    let guard = crate::station::acquire_hardware(&root, &bind, "calibration")
                        .map_err(|e| match e {
                            hertzforge_station::lock::LockError::Held(h) => {
                                format!("another program holds the hardware: {}", h.advice())
                            }
                            hertzforge_station::lock::LockError::Io(m) => {
                                format!("the hardware lock: {m}")
                            }
                        })?;
                    // Raw: the procedure applies the corrections itself.
                    let built = hertzforge_station::calibration::build_raw(|| {
                        station::build(&plan, &*scanner)
                    })
                    .map_err(|e| e.message)?;
                    Ok(Opened {
                        backend: built.backend,
                        class: built.station,
                        keep: Some(Box::new(guard)),
                    })
                })
            }
        }
    }

    fn current_calibration(inner: &super::Inner) -> Result<Arc<CalibrationRun>, MethodError> {
        inner.calibration.clone().ok_or_else(not_configured)
    }

    /// `calibrate.start`: the run's thread starts; its first step waits on the
    /// acknowledgment (a quick check's on its first connection).
    pub(super) async fn calibrate_start(&self, conn: &Conn) -> Result<Value, MethodError> {
        let run = {
            let inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            let run = Self::current_calibration(&inner)?;
            if run.phase() != Phase::Configured {
                return Err(refused(
                    "wrong_state",
                    format!(
                        "calibrate.start does not apply while the run is {}.",
                        run.phase().name()
                    ),
                ));
            }
            inner.run_active()?;
            if inner.sim_running() {
                return Err(refused(
                    "run_active",
                    "A simulation is running; stop it first.",
                ));
            }
            run
        };
        run.start().map_err(|e| refused("start_refused", e))?;
        Ok(run.state_json())
    }

    /// The run and the name of who answers, for an answer only the controller gives.
    async fn answering(&self, conn: &Conn) -> Result<(Arc<CalibrationRun>, String), MethodError> {
        let inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        let run = Self::current_calibration(&inner)?;
        Ok((run, inner.session.client_name(conn.id, &conn.peer)))
    }

    /// The run and the name of the person who answers for the bench: the one in control, or
    /// anyone at a person's screen while an agent holds the seat.
    async fn person_answering(
        &self,
        conn: &Conn,
        what: &str,
    ) -> Result<(Arc<CalibrationRun>, String), MethodError> {
        Self::calibration_person_only(conn, what)?;
        let inner = self.inner.lock().await;
        if inner.session.agent_seat().is_none() {
            inner.session.require_controller(conn.id)?;
        }
        let run = Self::current_calibration(&inner)?;
        Ok((run, inner.session.client_name(conn.id, &conn.peer)))
    }

    /// A person's answer: refused to an agent connection, whatever its seat.
    pub(super) fn calibration_person_only(conn: &Conn, what: &str) -> Result<(), MethodError> {
        if conn.agent.is_some() {
            return Err(refused(
                "person_only",
                format!("{what} is a person's to give; an agent cannot."),
            ));
        }
        Ok(())
    }

    /// `calibrate.acknowledge`: a person confirms the two statements.
    pub(super) async fn calibrate_acknowledge(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        Self::calibration_person_only(conn, "The acknowledgment")?;
        let statements: Vec<String> = params
            .get("statements")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(Value::as_str)
                    .map(str::to_owned)
                    .collect()
            })
            .ok_or_else(|| {
                MethodError::bad_params(
                    "statements",
                    "the acknowledgment confirms both statements, as the state shows them",
                )
            })?;
        let (run, by) = self.person_answering(conn, "The acknowledgment").await?;
        let by = named(params, "by")
            .filter(|s| !s.trim().is_empty())
            .unwrap_or(by);
        run.acknowledge(&by, &statements)
            .map_err(|e| refused("not_acknowledged", e))?;
        Ok(run.state_json())
    }

    /// `calibrate.confirm`: the connection the step asks for is made.
    pub(super) async fn calibrate_confirm(&self, conn: &Conn) -> Result<Value, MethodError> {
        let (run, by) = self
            .person_answering(conn, "The word that a connection is made")
            .await?;
        run.confirm(&by).map_err(|e| refused("wrong_step", e))?;
        Ok(run.state_json())
    }

    /// `calibrate.limits`: a device's limits, where it has no specification file.
    pub(super) async fn calibrate_limits(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let product = protocol::param_str(params, "product")?
            .ok_or_else(|| MethodError::bad_params("product", "the device's model"))?
            .to_owned();
        let pct_reading = protocol::param_f64(params, "pct_reading")?.ok_or_else(|| {
            MethodError::bad_params("pct_reading", "the limit as a percentage of the reading")
        })?;
        let pct_range = protocol::param_f64(params, "pct_range")?.unwrap_or(0.0);
        let (run, by) = self.answering(conn).await?;
        run.enter_limits(&by, &product, pct_reading, pct_range)
            .map_err(|e| refused("wrong_step", e))?;
        Ok(run.state_json())
    }

    /// `calibrate.review`: a person accepts or declines the corrections proposed.
    pub(super) async fn calibrate_review(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let what = "Accepting corrections";
        Self::calibration_person_only(conn, what)?;
        let accept = protocol::param_bool(params, "accept")?
            .ok_or_else(|| MethodError::bad_params("accept", "true to accept, false to decline"))?;
        let (run, by) = self.person_answering(conn, what).await?;
        let decided = run
            .review(&by, accept)
            .map_err(|e| refused("wrong_step", e))?;
        let mut state = run.state_json();
        state["decided"] = decided;
        Ok(state)
    }

    /// `calibrate.stop` and `calibrate.abort`: open to every connection.
    pub(super) async fn calibrate_end(
        &self,
        conn: &Conn,
        abort: bool,
    ) -> Result<Value, MethodError> {
        let (run, by) = {
            let inner = self.inner.lock().await;
            let Some(run) = inner.calibration.clone() else {
                return Ok(json!({"run_id": null, "state": "none"}));
            };
            (run, inner.session.client_name(conn.id, &conn.peer))
        };
        match run.phase() {
            Phase::Configured => run.end_unstarted(
                if abort {
                    Phase::Aborted
                } else {
                    Phase::Stopped
                },
                "ended before it started; nothing was opened",
            ),
            p if p.is_live() => {
                if abort {
                    run.abort(&by);
                } else {
                    run.stop(&by);
                }
            }
            _ => {}
        }
        Ok(run.state_json())
    }

    /// `calibrate.state`.
    pub(super) async fn calibrate_state_now(&self) -> Value {
        let inner = self.inner.lock().await;
        match &inner.calibration {
            None => json!({"run_id": null, "state": "none"}),
            Some(r) => r.state_json(),
        }
    }

    /// `calibrate.wait`: the state once it changes from `version`, or at `timeout_s`.
    pub(super) async fn calibrate_wait(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let timeout = protocol::param_f64(params, "timeout_s")?
            .map(|s| Duration::from_secs_f64(s.clamp(0.0, WAIT_MAX.as_secs_f64())))
            .unwrap_or(WAIT_MAX);
        let run = {
            let inner = self.inner.lock().await;
            Self::current_calibration(&inner)?
        };
        let from = params
            .get("version")
            .and_then(Value::as_u64)
            .unwrap_or_else(|| run.version());
        let t0 = Instant::now();
        while run.version() == from && t0.elapsed() < timeout && !run.phase().is_over() {
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        let mut s = run.state_json();
        s["version"] = json!(run.version());
        Ok(s)
    }

    /// `calibrate.log`.
    pub(super) async fn calibrate_log(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let since = params.get("since").and_then(Value::as_u64).unwrap_or(0);
        let inner = self.inner.lock().await;
        Ok(Self::current_calibration(&inner)?.log_json(since))
    }

    /// `calibrate.clear`: the run is forgotten; one that is live is refused.
    pub(super) async fn calibrate_clear(&self, conn: &Conn) -> Result<Value, MethodError> {
        let mut inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        if inner
            .calibration
            .as_ref()
            .is_some_and(|r| r.phase().is_live())
        {
            return Err(refused(
                "run_active",
                "The calibration is running; stop it first.",
            ));
        }
        inner.calibration = None;
        let state = json!({"run_id": null, "state": "none"});
        self.emit("calibrate.state", state.clone());
        Ok(state)
    }

    /// `calibrate.records`: the station's calibration records, newest first.
    pub(super) async fn calibrate_records(&self) -> Value {
        let root = self.opts.data_root.clone();
        let read = |dir: PathBuf, simulated: bool| {
            let loaded = store::load(&dir);
            let mut out: Vec<Value> = loaded
                .records
                .iter()
                .map(|s| {
                    json!({
                        "record_id": s.record.record_id,
                        "kind": s.record.kind,
                        "date": s.record.date.to_string(),
                        "due_on": s.record.due_on.map(|d| d.to_string()),
                        "passed": s.record.passed(),
                        "operator": s.record.operator,
                        "sha256": s.sha256,
                        "path": s.path.display().to_string(),
                        "simulated": simulated,
                    })
                })
                .collect();
            let refused: Vec<Value> = loaded
                .refused
                .iter()
                .map(|(p, why)| json!({"path": p.display().to_string(), "why": why}))
                .collect();
            out.sort_by(|a, b| b["date"].as_str().cmp(&a["date"].as_str()));
            (out, refused)
        };
        let (hardware, refused_hw) = read(store::dir(&root), false);
        let (simulated, refused_sim) = read(store::dir(&root).join(SIMULATED_RECORDS), true);
        let mut unusable = refused_hw;
        unusable.extend(refused_sim);
        json!({"records": hardware, "simulated": simulated, "unusable": unusable})
    }

    /// `calibrate.record`: one record whole, as it was written, with its file's checksum.
    pub(super) fn calibrate_record(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let id = params
            .get("record_id")
            .and_then(Value::as_str)
            .unwrap_or("");
        let dir = store::dir(&self.opts.data_root);
        for (dir, simulated) in [(dir.clone(), false), (dir.join(SIMULATED_RECORDS), true)] {
            if let Some(s) = store::load(&dir).by_id(id) {
                return Ok(json!({
                    "record": s.record,
                    "sha256": s.sha256,
                    "passed": s.record.passed(),
                    "simulated": simulated,
                }));
            }
        }
        Err(refused(
            "record_unknown",
            format!("There is no calibration record {id} on this station."),
        ))
    }
}

/// The calibration interval: the shortest of the devices' specifications'.
fn interval_of(shape: &Shape, session: &Session) -> u32 {
    let _ = session;
    let products: Vec<&str> = shape
        .outputs
        .iter()
        .chain(&shape.inputs)
        .map(|c| c.product.as_str())
        .collect();
    let mut specs = spec::built_in();
    specs.extend(bench::specs());
    specs
        .iter()
        .filter(|s| products.contains(&s.model.as_str()))
        .map(|s| s.interval_days)
        .min()
        .unwrap_or(365)
}

pub(super) fn station_json(shape: &Shape) -> Value {
    let name = |c: &PlanChannel| {
        json!({
            "channel": format!("{}/{}", c.channel.device_id, c.channel.channel),
            "product": c.product,
            "range_v": c.range_v,
            "coupling": c.coupling,
        })
    };
    json!({
        "kind": shape.backend,
        "devices": shape.devices,
        "outputs": shape.outputs.iter().map(name).collect::<Vec<_>>(),
        "inputs": shape.inputs.iter().map(name).collect::<Vec<_>>(),
        "rate_hz": shape.fs,
    })
}

/// Whether an instrument's driver is a reference meter's.
fn is_meter(driver: &str) -> bool {
    [
        sds_instruments::meter::SCPI_DRIVER,
        sds_instruments::meter::SIM_DRIVER,
        sds_instruments::meter::MANUAL_DRIVER,
    ]
    .contains(&driver)
}

/// The shutdown: a live calibration takes its controlled stop, and its abort when
/// it is still live after [`SHUTDOWN_PATIENCE`].
pub(super) fn stop_calibration(run: &CalibrationRun, by: &str) -> Option<String> {
    if !run.phase().is_live() {
        return None;
    }
    run.stop(by);
    if run.join(SHUTDOWN_PATIENCE) {
        return Some(format!("calibration {} stopped", run.id));
    }
    run.abort(by);
    run.join(SHUTDOWN_PATIENCE);
    Some(format!(
        "calibration {} aborted after its stop did not end it",
        run.id
    ))
}
