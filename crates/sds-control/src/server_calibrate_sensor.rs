//! The sensor calibration methods of the [`Service`] (schema/PROTOCOL.md,
//! "Sensor Calibration"): an accelerometer compared with a reference gauge on
//! the station, beside the station calibration and under the same run exclusion
//! and controller rules.
//!
//! As for the station: the acknowledgment and the review are a person's alone and
//! refused to an agent, here and by the seat. A confirmation that a connection,
//! the channel swap or a remount is made is open to the seat that runs, as the
//! station calibration's `calibrate.confirm` is: it states a change a person made
//! at the bench, drives nothing, and the station is at zero while it waits. The
//! acknowledgment stays the gate before anything is driven, and an interrupt asks
//! for it again.

use super::calibrate_methods::{
    hardware_shape, refused, station_json, station_specs, table_for, Shape, SIMULATED_RECORDS,
};
use super::{Conn, Service};
use crate::calibrate::sensor::{SensorStation, SimStack, ABSOLUTE_OUTPUT_LIMIT_V, SIM_RATE_HZ};
use crate::calibrate::sensor_run::{mode_name, FolderParts, Prepared, RecordParts, SensorRun};
use crate::calibrate::station::{EngineStation, Flags, Opened, Opener};
use crate::protocol::{self, MethodError};
use crate::station::{self, Selection};
use crate::table;
use hertzforge_calibration::procedure::PlanChannel;
use hertzforge_calibration::record::{ChannelRef, Device, Direction};
use hertzforge_calibration::sensor::library;
use hertzforge_calibration::sensor::procedure::{
    Seat, SensorMode, SensorOptions, SensorPlanInput, SensorSession, SensorSettings,
    StationRecordInForce, StationSide, TestSensor,
};
use hertzforge_calibration::sensor::record::StationInForce;
use hertzforge_calibration::sensor::record::{Interface as SensorInterface, Mounting, Sensor};
use hertzforge_calibration::sensor::SensorRecord;
use hertzforge_calibration::sensor::{spec as sensor_spec, ReferenceGauge, SensorSpec};
use hertzforge_calibration::spec::Coupling;
use hertzforge_calibration::store;
use hertzforge_channel_table::ChannelTable;
use hertzforge_channel_table::Interface;
use hertzforge_hal::{DiscoveredDevice, HalError, Teds};
use hertzforge_hal_sim::CalibrationStack;
use hertzforge_module_abi::StationClass;
use serde_json::{json, Map, Value};
use std::path::Path;
use std::sync::{Arc, OnceLock, Weak};

/// The simulated stack's devices and models.
pub const STACK_OUTPUT_DEVICE: &str = "SimStackOut";
pub const STACK_INPUT_DEVICE: &str = "SimStackIn";
const STACK_OUTPUT_MODEL: &str = "Hertzforge simulated calibration stack output";
const STACK_INPUT_MODEL: &str = "Hertzforge simulated calibration stack input";
/// The simulated stack's output and input ranges, volts.
const STACK_RANGE_V: f64 = 10.0;
/// The folder under the sensor records' own where sensor specification files go.
const SENSOR_SPECS_DIR: &str = "specs";

const CONFIGURE_KEYS: [&str; 11] = [
    "mode",
    "operator",
    "ambient_c",
    "shaker",
    "sensor",
    "channel_mv_per_g",
    "reference",
    "mounting",
    "station",
    "options",
    "settings",
];
const STATION_KEYS: [&str; 6] = [
    "reference_input",
    "test_input",
    "drive_output",
    "drive_limit_v",
    "iepe",
    "station_record",
];

fn not_configured() -> MethodError {
    refused(
        "not_configured",
        "No sensor calibration is configured; configure one first.",
    )
}

fn unknown_keys(obj: &Map<String, Value>, known: &[&str], what: &str) -> Result<(), MethodError> {
    match obj.keys().find(|k| !known.contains(&k.as_str())) {
        Some(k) => Err(MethodError::bad_params(
            k,
            format!("{what} has no member {k:?}"),
        )),
        None => Ok(()),
    }
}

fn object<'a>(
    params: &'a Map<String, Value>,
    key: &str,
    what: &str,
) -> Result<Option<&'a Map<String, Value>>, MethodError> {
    match params.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Object(o)) => Ok(Some(o)),
        Some(_) => Err(MethodError::bad_params(key, format!("{what}: an object"))),
    }
}

fn entry(params: &Map<String, Value>, key: &str, what: &str) -> Result<Value, MethodError> {
    params
        .get(key)
        .cloned()
        .ok_or_else(|| MethodError::bad_params(key, format!("{what} is required")))
}

fn bad(key: &str, what: &str) -> impl Fn(serde_json::Error) -> MethodError {
    let (key, what) = (key.to_owned(), what.to_owned());
    move |e| MethodError::bad_params(&key, format!("{what}: {e}"))
}

/// The defaults with the members entered laid over them; a member the defaults
/// do not have is refused.
fn overlay(
    mut v: Value,
    entered: Option<&Map<String, Value>>,
    key: &str,
) -> Result<Value, MethodError> {
    let (Some(entered), Some(o)) = (entered, v.as_object_mut()) else {
        return Ok(v);
    };
    for (k, x) in entered {
        if !o.contains_key(k) {
            return Err(MethodError::bad_params(
                key,
                format!("{key} has no member {k:?}"),
            ));
        }
        o.insert(k.clone(), x.clone());
    }
    Ok(v)
}

fn mode_of(params: &Map<String, Value>) -> Result<SensorMode, MethodError> {
    match protocol::param_str(params, "mode")? {
        Some("sensor_check") => Ok(SensorMode::SensorCheck),
        Some("comparison") => Ok(SensorMode::Comparison),
        Some("linearity") => Ok(SensorMode::Linearity),
        _ => Err(MethodError::bad_params(
            "mode",
            "one of sensor_check, comparison or linearity",
        )),
    }
}

/// The built-in sensor specifications and the data folder's own, with the
/// files that could not be read.
fn sensor_specs(data_root: &Path) -> (Vec<SensorSpec>, Vec<String>) {
    let mut specs = sensor_spec::built_in();
    let mut unreadable = Vec::new();
    let dir = store::sensor_dir(data_root).join(SENSOR_SPECS_DIR);
    if let Ok(rd) = std::fs::read_dir(&dir) {
        let mut paths: Vec<_> = rd
            .filter_map(Result::ok)
            .map(|e| e.path())
            .filter(|p| p.extension().is_some_and(|x| x == "json"))
            .collect();
        paths.sort();
        for p in paths {
            match std::fs::read_to_string(&p)
                .map_err(|e| e.to_string())
                .and_then(|t| SensorSpec::from_json(&t))
            {
                Ok(s) => specs.push(s),
                Err(e) => unreadable.push(format!("{}: {e}", p.display())),
            }
        }
    }
    (specs, unreadable)
}

fn spec_named(
    specs: &[SensorSpec],
    name: Option<&str>,
    what: &str,
) -> Result<Option<SensorSpec>, MethodError> {
    let Some(name) = name else { return Ok(None) };
    specs
        .iter()
        .find(|s| s.model == name)
        .cloned()
        .map(Some)
        .ok_or_else(|| {
            refused(
                "spec_unknown",
                format!(
                    "{what} names the specification {name:?}, which is neither built in nor in \
                     calibration/sensors/specs/"
                ),
            )
        })
}

/// The simulated stack's station: one output and the stack's inputs.
fn stack_shape(stack: &CalibrationStack) -> Shape {
    let output = PlanChannel {
        channel: ChannelRef {
            device_id: STACK_OUTPUT_DEVICE.into(),
            channel: "ao0".into(),
            direction: Direction::Output,
        },
        product: STACK_OUTPUT_MODEL.into(),
        range_v: STACK_RANGE_V,
        coupling: None,
    };
    let inputs: Vec<PlanChannel> = (0..stack.channels.len())
        .map(|k| PlanChannel {
            channel: ChannelRef {
                device_id: STACK_INPUT_DEVICE.into(),
                channel: format!("ai{k}"),
                direction: Direction::Input,
            },
            product: STACK_INPUT_MODEL.into(),
            range_v: STACK_RANGE_V,
            coupling: Some(Coupling::Ac),
        })
        .collect();
    let name = |c: &PlanChannel| format!("{}/{}", c.channel.device_id, c.channel.channel);
    Shape {
        smaller_ranges: Vec::new(),
        output_names: vec![name(&output)],
        input_names: inputs.iter().map(name).collect(),
        outputs: vec![output],
        inputs,
        devices: vec![
            Device {
                device_id: STACK_OUTPUT_DEVICE.into(),
                product: STACK_OUTPUT_MODEL.into(),
                serial: String::new(),
            },
            Device {
                device_id: STACK_INPUT_DEVICE.into(),
                product: STACK_INPUT_MODEL.into(),
                serial: String::new(),
            },
        ],
        backend: "sim",
        fs: SIM_RATE_HZ,
        device_ids: Vec::new(),
        dt9837: None,
    }
}

fn find(
    names: &[String],
    asked: Option<&str>,
    default: usize,
    what: &str,
) -> Result<usize, MethodError> {
    match asked {
        None => {
            if default < names.len() {
                Ok(default)
            } else {
                Err(refused(
                    "no_channel",
                    format!("the station has no {what} to take by default; name one"),
                ))
            }
        }
        Some(n) => names.iter().position(|x| x == n).ok_or_else(|| {
            refused(
                "no_channel",
                format!(
                    "the station has no {what} {n:?}; it has {}",
                    names.join(", ")
                ),
            )
        }),
    }
}

/// The shape cut down to the two inputs (reference first) and the drive output.
fn narrowed(s: Shape, reference: usize, test: usize, output: usize) -> Shape {
    let devices: Vec<Device> = s
        .devices
        .iter()
        .filter(|d| {
            d.device_id == s.inputs[reference].channel.device_id
                || d.device_id == s.inputs[test].channel.device_id
                || d.device_id == s.outputs[output].channel.device_id
        })
        .cloned()
        .collect();
    let device_ids: Vec<String> = s
        .device_ids
        .iter()
        .filter(|id| devices.iter().any(|d| &d.device_id == *id))
        .cloned()
        .collect();
    Shape {
        smaller_ranges: Vec::new(),
        outputs: vec![s.outputs[output].clone()],
        inputs: vec![s.inputs[reference].clone(), s.inputs[test].clone()],
        input_names: vec![
            s.input_names[reference].clone(),
            s.input_names[test].clone(),
        ],
        output_names: vec![s.output_names[output].clone()],
        devices,
        backend: s.backend,
        fs: s.fs,
        device_ids,
        dt9837: s.dt9837,
    }
}

impl Service {
    fn sensor_stack_slot(&self) -> std::sync::MutexGuard<'_, Option<CalibrationStack>> {
        match self.sensor_calibration_stack.lock() {
            Ok(g) => g,
            Err(p) => p.into_inner(),
        }
    }

    /// For tests: the simulated stack the next sensor calibration on the simulator
    /// runs on (the default stack when none is installed). The wire offers none.
    pub fn set_sensor_calibration_stack(&self, stack: Option<CalibrationStack>) {
        *self.sensor_stack_slot() = stack;
    }

    /// For tests: what the simulated stack of the sensor calibration configured
    /// has seen (drives, emergency stops, swaps); none on the hardware.
    pub async fn sensor_calibration_seen(&self) -> Option<crate::calibrate::sensor::StackSeen> {
        let inner = self.inner.lock().await;
        inner
            .sensor_calibration
            .as_ref()
            .and_then(|r| r.stack().map(SimStack::seen))
    }

    fn current_sensor(inner: &super::Inner) -> Result<Arc<SensorRun>, MethodError> {
        inner.sensor_calibration.clone().ok_or_else(not_configured)
    }

    /// `calibrate.sensor.configure`: a sensor calibration, planned; nothing is
    /// opened or driven.
    pub(super) async fn calibrate_sensor_configure(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        unknown_keys(params, &CONFIGURE_KEYS, "calibrate.sensor.configure")?;
        let mode = mode_of(params)?;
        let operator = protocol::param_str(params, "operator")?
            .map(str::trim)
            .unwrap_or("")
            .to_owned();
        if operator.is_empty() {
            return Err(MethodError::bad_params(
                "operator",
                "A sensor calibration names its operator, for the record.",
            ));
        }
        let ambient_c = protocol::param_f64(params, "ambient_c")?;
        let shaker = protocol::param_str(params, "shaker")?
            .unwrap_or("")
            .to_owned();
        let channel_mv_per_g = protocol::param_f64(params, "channel_mv_per_g")?;
        let mut sensor: Sensor =
            serde_json::from_value(entry(params, "sensor", "the sensor compared")?)
                .map_err(bad("sensor", "the sensor compared"))?;
        let reference: ReferenceGauge =
            serde_json::from_value(entry(params, "reference", "the reference gauge")?)
                .map_err(bad("reference", "the reference gauge"))?;
        let mounting: Mounting = serde_json::from_value(entry(params, "mounting", "the mounting")?)
            .map_err(bad("mounting", "the mounting"))?;
        let st = object(params, "station", "the station's side")?
            .cloned()
            .unwrap_or_default();
        unknown_keys(&st, &STATION_KEYS, "station")?;
        let options: SensorOptions = serde_json::from_value(overlay(
            serde_json::to_value(SensorOptions::default()).unwrap_or(Value::Null),
            object(params, "options", "options")?,
            "options",
        )?)
        .map_err(bad("options", "options"))?;
        let settings: SensorSettings = serde_json::from_value(overlay(
            serde_json::to_value(SensorSettings::default()).unwrap_or(Value::Null),
            object(params, "settings", "settings")?,
            "settings",
        )?)
        .map_err(bad("settings", "settings"))?;
        let drive_limit_v = protocol::param_f64(&st, "drive_limit_v")?.ok_or_else(|| {
            MethodError::bad_params(
                "drive_limit_v",
                "station.drive_limit_v: the largest drive the shaker may take, volts peak",
            )
        })?;
        if !(drive_limit_v.is_finite() && drive_limit_v > 0.0) {
            return Err(MethodError::bad_params(
                "drive_limit_v",
                "station.drive_limit_v is a positive number of volts",
            ));
        }
        let iepe =
            protocol::param_bool(&st, "iepe")?.unwrap_or(sensor.interface == SensorInterface::Iepe);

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
        let (selection, devices) = {
            let inner = self.inner.lock().await;
            (
                inner.stations.selected().clone(),
                inner.stations.devices().to_vec(),
            )
        };
        let (sspecs, unreadable) = sensor_specs(&self.opts.data_root);
        let mut notes: Vec<String> = unreadable
            .into_iter()
            .map(|u| format!("a sensor specification file could not be read: {u}"))
            .collect();
        let test_spec = spec_named(&sspecs, sensor.spec.as_deref(), "the sensor")?;
        let reference_spec = spec_named(&sspecs, reference.spec.as_deref(), "the reference")?;

        // The station: the simulated stack, or the selected hardware.
        let (shape, stack, class, ref_default, test_default) = match &selection {
            Selection::Sim => {
                let cs = self.sensor_stack_slot().clone().unwrap_or_default();
                let (r, t) = (cs.reference_input, cs.test_input);
                let stack = SimStack::new(cs.clone()).map_err(|e| refused("stack_refused", e))?;
                (
                    stack_shape(&cs),
                    Some(stack),
                    StationClass::HertzforgeSim,
                    r,
                    t,
                )
            }
            Selection::Ni { devices: chosen } => {
                let class = station::check_ni_selection(chosen, &devices)?;
                let selected: Vec<DiscoveredDevice> = devices
                    .iter()
                    .filter(|d| chosen.contains(&d.id))
                    .cloned()
                    .collect();
                let (own, more) = station_specs(&self.opts.data_root);
                let mut specs = hertzforge_calibration::spec::built_in();
                specs.extend(own);
                notes.extend(
                    more.into_iter()
                        .map(|u| format!("a specification file could not be read: {u}")),
                );
                (hardware_shape(&selected, &specs)?, None, class, 0, 1)
            }
            // The plan is built from the NI station's shape and specification files;
            // the DT9837A has neither yet, so it is refused by name rather than
            // planned as if it were NI.
            Selection::Dt9837 { .. } => {
                return Err(refused(
                    "plan_refused",
                    "accelerometer calibration does not support the DT9837A station yet",
                ));
            }
            // The same: neither has been tried on it.
            Selection::Lanxi { .. } => {
                return Err(refused(
                    "plan_refused",
                    "accelerometer calibration does not support the LAN-XI station yet",
                ));
            }
        };
        let r = find(
            &shape.input_names,
            protocol::param_str(&st, "reference_input")?,
            ref_default,
            "reference input",
        )?;
        let t = find(
            &shape.input_names,
            protocol::param_str(&st, "test_input")?,
            test_default,
            "test input",
        )?;
        if r == t {
            return Err(refused(
                "no_channel",
                "the reference and the test sensor are on two different inputs",
            ));
        }
        let o = find(
            &shape.output_names,
            protocol::param_str(&st, "drive_output")?,
            0,
            "drive output",
        )?;
        let shape = narrowed(shape, r, t, o);
        let simulated = stack.is_some();
        if [&sensor.make, &sensor.model, &sensor.serial]
            .iter()
            .any(|f| f.trim().is_empty())
        {
            let name = shape.input_names[1].clone();
            let read = match &stack {
                Some(s) => s.backend(self.sim_speed()).read_teds(&name),
                None => {
                    let mut open = self.calibration_opener(&shape, None);
                    let n = name.clone();
                    tokio::task::spawn_blocking(move || {
                        let mut opened = open().map_err(HalError::Io)?;
                        opened.backend.read_teds(&n)
                    })
                    .await
                    .unwrap_or_else(|e| Err(HalError::Io(e.to_string())))
                }
            };
            fill_from_teds(&mut sensor, &name, read, &mut notes);
        }
        let records = store::dir(&self.opts.data_root);
        let station_dir = if simulated {
            records.join(SIMULATED_RECORDS)
        } else {
            records
        };
        let station_record = match object(&st, "station_record", "station.station_record")? {
            None => None,
            Some(o) => {
                unknown_keys(o, &["record_id", "gain_match_db"], "station.station_record")?;
                let id = protocol::param_str(o, "record_id")?.ok_or_else(|| {
                    MethodError::bad_params("record_id", "the station record's id")
                })?;
                let gain_match_db = protocol::param_f64(o, "gain_match_db")?.ok_or_else(|| {
                    MethodError::bad_params(
                        "gain_match_db",
                        "the two inputs' gain match from the station record, ± dB",
                    )
                })?;
                let loaded = store::load(&station_dir);
                let stored = loaded.by_id(id).ok_or_else(|| {
                    refused(
                        "record_unknown",
                        format!(
                            "no station calibration record {id:?} in {}",
                            station_dir.display()
                        ),
                    )
                })?;
                Some(StationRecordInForce {
                    record: StationInForce {
                        record_id: id.to_owned(),
                        sha256: stored.sha256.clone(),
                    },
                    gain_match_db,
                })
            }
        };
        let serial = sensor.serial.trim().to_owned();
        let input = SensorPlanInput {
            mode,
            test: TestSensor {
                sensor,
                spec: test_spec,
                channel_mv_per_g,
            },
            reference,
            reference_spec,
            mounting,
            station: StationSide {
                reference_input: shape.inputs[0].channel.clone(),
                test_input: shape.inputs[1].channel.clone(),
                station_record,
            },
            options,
            settings,
        };
        let session = SensorSession::new(input).map_err(|e| refused("plan_refused", e))?;
        notes.extend(session.plan().notes.iter().cloned());

        let limit_v = drive_limit_v
            .min(shape.outputs[0].range_v)
            .min(ABSOLUTE_OUTPUT_LIMIT_V);
        let mut table = table_for(&shape);
        if iepe && !simulated {
            for c in table.channels.iter_mut().take(2) {
                c.interface = Interface::Iepe;
            }
        }
        let flags = Arc::new(Flags::default());
        let slot: Arc<OnceLock<Weak<SensorRun>>> = Arc::new(OnceLock::new());
        let log_slot = slot.clone();
        let log: Arc<dyn Fn(String) + Send + Sync> = Arc::new(move |text: String| {
            if let Some(run) = log_slot.get().and_then(Weak::upgrade) {
                run.log("station", text);
            }
        });
        let opener: Opener = match &stack {
            Some(s) => {
                let s = s.clone();
                let speed = self.sim_speed();
                Box::new(move || {
                    Ok(Opened {
                        backend: s.backend(speed),
                        class: StationClass::HertzforgeSim,
                        keep: None,
                    })
                })
            }
            None => self.calibration_opener(&shape, None),
        };
        let engine = EngineStation::new(
            opener,
            table.clone(),
            shape.fs,
            shape.outputs.iter().map(|c| c.channel.clone()).collect(),
            shape.inputs.iter().map(|c| c.channel.clone()).collect(),
            flags.clone(),
            log.clone(),
        );
        let station = SensorStation::new(engine, shape.outputs[0].channel.clone(), limit_v, log);

        let run_id = {
            let mut inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            inner.run_active()?;
            inner.sensor_runs += 1;
            format!("calibrate-sensor-{:04}", inner.sensor_runs)
        };
        let source = station::source_of(class);
        let mut manifest = Map::new();
        manifest.insert("test".into(), Value::from("calibrate_sensor"));
        manifest.insert("run_id".into(), Value::from(run_id.as_str()));
        manifest.insert("operator".into(), Value::from(operator.as_str()));
        manifest.insert("source".into(), Value::from(source));
        if let Some(s) = &stack {
            manifest.insert(
                "sim".into(),
                json!({"model": "calibration-stack",
                       "parameters": serde_json::to_value(s.stack()).unwrap_or(Value::Null),
                       "seed": s.stack().seed}),
            );
        }
        manifest.insert(
            "station".into(),
            json!({"class": station::class_name(class), "backend": shape.backend,
                   "devices": shape.devices, "inputs": shape.input_names,
                   "outputs": shape.output_names}),
        );
        manifest.insert("grid".into(), json!({"fs_hz": shape.fs}));
        manifest.insert(
            "build".into(),
            json!({"version": env!("CARGO_PKG_VERSION")}),
        );
        manifest.insert(
            "recording".into(),
            json!({"streams": "off",
                   "why": "a sensor calibration keeps each point's per-block tones, not the \
                           time histories"}),
        );
        let plan_json = serde_json::to_value(session.plan()).unwrap_or(Value::Null);
        let folder = FolderParts {
            root: self.opts.records_root(),
            options: self.opts.record.clone(),
            manifest,
            table: crate::random::record::table_json(&table, 0),
            setup: json!({
                "test": "calibrate_sensor",
                "config": Value::Object(params.clone()),
                "resolved": {"plan": plan_json, "drive_limit_v": limit_v},
            }),
        };
        let sensor_records = store::sensor_dir(&self.opts.data_root);
        let parts = RecordParts {
            operator,
            ambient_c,
            software: format!("sds-control {}", env!("CARGO_PKG_VERSION")),
            shaker,
            dir: if simulated {
                sensor_records.join(SIMULATED_RECORDS)
            } else {
                sensor_records
            },
        };
        let notify_slot = slot.clone();
        let svc = Arc::downgrade(self);
        let notify: Arc<dyn Fn() + Send + Sync> = Arc::new(move || {
            if let (Some(svc), Some(run)) =
                (svc.upgrade(), notify_slot.get().and_then(Weak::upgrade))
            {
                svc.emit("calibrate.sensor.state", run.state_json());
            }
        });
        let run = SensorRun::new(
            Prepared {
                id: run_id,
                mode,
                session,
                station,
                flags,
                stack,
                parts,
                folder,
                station_json: station_json(&shape),
                notes,
                serial: serial.clone(),
            },
            notify,
        );
        let _ = slot.set(Arc::downgrade(&run));
        let state = run.state_json();
        let old = {
            let mut inner = self.inner.lock().await;
            inner.sensor_calibration.replace(run)
        };
        if let Some(old) = old {
            old.close("replaced by a new sensor calibration before it finished");
        }
        self.emit("calibrate.sensor.state", state.clone());
        Ok(state)
    }

    /// The run and the name of who answers, for an answer only the controller gives.
    async fn sensor_answering(&self, conn: &Conn) -> Result<(Arc<SensorRun>, String), MethodError> {
        let inner = self.inner.lock().await;
        // Every answer here is a person's: while an agent holds the seat, from any person's
        // screen.
        if inner.session.agent_seat().is_none() {
            inner.session.require_controller(conn.id)?;
        }
        let run = Self::current_sensor(&inner)?;
        Ok((run, inner.session.client_name(conn.id, &conn.peer)))
    }

    /// `calibrate.sensor.state`: the plan, where the procedure is and what it waits on.
    pub(super) async fn calibrate_sensor_state(&self) -> Value {
        let inner = self.inner.lock().await;
        match &inner.sensor_calibration {
            None => json!({"run_id": null, "state": "none"}),
            Some(r) => r.state_json(),
        }
    }

    /// `calibrate.sensor.results`: the results, the run's data and the record.
    pub(super) async fn calibrate_sensor_results(&self) -> Result<Value, MethodError> {
        let run = {
            let inner = self.inner.lock().await;
            Self::current_sensor(&inner)?
        };
        Ok(tokio::task::spawn_blocking(move || run.results_json())
            .await
            .unwrap_or(Value::Null))
    }

    /// `calibrate.sensor.acknowledge`: a person confirms the statements.
    pub(super) async fn calibrate_sensor_acknowledge(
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
                    "the acknowledgment confirms every statement, as the state shows them",
                )
            })?;
        let (run, by) = self.sensor_answering(conn).await?;
        if run.phase() == crate::calibrate::sensor_run::Phase::Configured {
            // The first acknowledgment makes the run live: no other run may be.
            let inner = self.inner.lock().await;
            inner.run_active()?;
            if inner.sim_running() {
                return Err(refused(
                    "run_active",
                    "A simulation is running; stop it first.",
                ));
            }
        }
        let by = protocol::param_str(params, "by")?
            .filter(|s| !s.trim().is_empty())
            .map_or(by, str::to_owned);
        let r = run.clone();
        tokio::task::spawn_blocking(move || r.acknowledge(Seat::Person, &by, &statements))
            .await
            .map_err(|e| refused("not_acknowledged", e.to_string()))?
            .map_err(|e| refused("not_acknowledged", e))?;
        Ok(run.state_json())
    }

    /// `calibrate.sensor.confirm`: the connection, the swap or the remount the
    /// procedure waits on is made.
    pub(super) async fn calibrate_sensor_confirm(&self, conn: &Conn) -> Result<Value, MethodError> {
        Self::calibration_person_only(conn, "The word that a connection is made")?;
        let (run, by) = self.sensor_answering(conn).await?;
        let r = run.clone();
        tokio::task::spawn_blocking(move || r.confirm(&by))
            .await
            .map_err(|e| refused("wrong_step", e.to_string()))?
            .map_err(|e| refused("wrong_step", e))?;
        Ok(run.state_json())
    }

    /// `calibrate.sensor.run`: the next measuring step, or (`all`) every one up
    /// to the next a person takes, on the run's own thread.
    pub(super) async fn calibrate_sensor_run(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let all = protocol::param_bool(params, "all")?.unwrap_or(false);
        let (run, by) = {
            let inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            let run = Self::current_sensor(&inner)?;
            if inner.sim_running() {
                return Err(refused(
                    "run_active",
                    "A simulation is running; stop it first.",
                ));
            }
            if let Some(c) = &inner.calibration {
                if c.phase().is_live() {
                    return Err(refused(
                        "run_active",
                        format!(
                            "Calibration {} is {}; stop it first.",
                            c.id,
                            c.phase().name()
                        ),
                    ));
                }
            }
            (run, inner.session.client_name(conn.id, &conn.peer))
        };
        let r = run.clone();
        tokio::task::spawn_blocking(move || r.run(&by, all))
            .await
            .map_err(|e| refused("run_refused", e.to_string()))?
            .map_err(|e| refused("run_refused", e))?;
        Ok(run.state_json())
    }

    /// `calibrate.sensor.interrupt`: the measurement under way ends with the ramp
    /// to zero, and the procedure asks for the acknowledgment again. Open to every
    /// connection.
    pub(super) async fn calibrate_sensor_interrupt(
        &self,
        conn: &Conn,
    ) -> Result<Value, MethodError> {
        let (run, by) = {
            let inner = self.inner.lock().await;
            let Some(run) = inner.sensor_calibration.clone() else {
                return Ok(json!({"run_id": null, "state": "none"}));
            };
            (run, inner.session.client_name(conn.id, &conn.peer))
        };
        let r = run.clone();
        let _ = tokio::task::spawn_blocking(move || r.interrupt(&by)).await;
        Ok(run.state_json())
    }

    /// `calibrate.sensor.abort`: the station's emergency stop, and the run ends.
    /// Open to every connection.
    pub(super) async fn calibrate_sensor_abort(&self, conn: &Conn) -> Result<Value, MethodError> {
        let (run, by) = {
            let inner = self.inner.lock().await;
            let Some(run) = inner.sensor_calibration.clone() else {
                return Ok(json!({"run_id": null, "state": "none"}));
            };
            (run, inner.session.client_name(conn.id, &conn.peer))
        };
        let r = run.clone();
        let _ = tokio::task::spawn_blocking(move || r.abort(&by)).await;
        Ok(run.state_json())
    }

    /// `calibrate.sensor.review`: a person accepts the sensitivity found, or not.
    /// An acceptance takes the sensitivity into the sensor library and, with
    /// `apply_to_table`, into every channel table row bound to the sensor's serial
    /// (its sensitivity in the row's unit, and its expiration the due date), the
    /// way a person's edit of the table is made. Applying to the table is refused,
    /// before anything is accepted, while another run is armed or running, when no
    /// row is bound to the serial, and when a bound row's unit is not one an
    /// accelerometer's sensitivity converts to.
    pub(super) async fn calibrate_sensor_review(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        Self::calibration_person_only(conn, "Accepting a sensor's sensitivity")?;
        let accept = protocol::param_bool(params, "accept")?
            .ok_or_else(|| MethodError::bad_params("accept", "true to accept, false to decline"))?;
        let apply = protocol::param_bool(params, "apply_to_table")?.unwrap_or(false);
        if apply && !accept {
            return Err(MethodError::bad_params(
                "apply_to_table",
                "A declined sensitivity is not applied to the channel table.",
            ));
        }
        let (run, by) = self.sensor_answering(conn).await?;
        if apply {
            let inner = self.inner.lock().await;
            Self::table_open_to_change(&inner)?;
            table_changes(&inner.table.table, &run.serial, 1.0)?;
        }
        let r = run.clone();
        tokio::task::spawn_blocking(move || r.review(Seat::Person, &by, accept))
            .await
            .map_err(|e| refused("wrong_step", e.to_string()))?
            .map_err(|e| refused("wrong_step", e))?;
        if accept {
            self.take_acceptance(conn, &run, apply).await;
        }
        Ok(run.state_json())
    }

    /// Refused while a run other than the sensor calibration under review is
    /// armed or running, or a simulation runs: the table a run uses is not
    /// changed under it.
    fn table_open_to_change(inner: &super::Inner) -> Result<(), MethodError> {
        inner.run_active_beside(super::Beside::SensorCalibration)?;
        if inner.sim_running() {
            return Err(refused(
                "run_active",
                "A simulation is running; the channel table is not changed under it.",
            ));
        }
        Ok(())
    }

    /// After an acceptance: the sensor library takes the record's value, and, when
    /// asked, the channel table rows bound to the serial take it. What was done,
    /// or why not, goes into the run's state as `applied`.
    async fn take_acceptance(&self, conn: &Conn, run: &Arc<SensorRun>, apply: bool) {
        let dir = {
            let d = store::library_dir(&self.opts.data_root);
            if run.stack().is_some() {
                d.join(SIMULATED_RECORDS)
            } else {
                d
            }
        };
        let read = run
            .record_file()
            .ok_or_else(|| "the record was not written".to_owned())
            .and_then(|(path, sha)| {
                std::fs::read_to_string(&path)
                    .map_err(|e| format!("{}: {e}", path.display()))
                    .and_then(|t| SensorRecord::from_json(&t))
                    .map(|r| (r, sha))
            });
        let (library, record) = match read {
            Err(e) => (json!({"error": e}), None),
            Ok((record, sha)) => {
                let d = dir.clone();
                let rec = record.clone();
                let written = tokio::task::spawn_blocking(move || library::accept(&d, &rec, &sha))
                    .await
                    .unwrap_or_else(|e| Err(e.to_string()));
                match written {
                    Ok(w) => (
                        json!({"serial": w.entry.serial, "version": w.entry.version,
                               "path": w.path.display().to_string(),
                               "sensitivity_mv_per_g": w.entry.current.sensitivity_mv_per_g,
                               "due_on": w.entry.current.due_on.map(|d| d.to_string())}),
                        Some(record),
                    ),
                    Err(e) => (json!({"error": e}), Some(record)),
                }
            }
        };
        let table = match (apply, &record) {
            (false, _) => Value::Null,
            (true, None) => json!({"error": "the record could not be read, so no row was changed"}),
            (true, Some(record)) => match self.apply_to_table(conn, record).await {
                Ok(v) => v,
                Err(e) => json!({"error": e.message}),
            },
        };
        let mut words = match library.get("error") {
            None => format!(
                "the sensor library holds serial {} at version {}",
                run.serial, library["version"]
            ),
            Some(e) => format!(
                "the sensor library was not changed: {}",
                e.as_str().unwrap_or("")
            ),
        };
        if apply {
            words.push_str(&match table.get("error") {
                None => format!(
                    "; channel table revision {} has the new sensitivity on {} row(s)",
                    table["revision"],
                    table["rows"].as_array().map_or(0, Vec::len)
                ),
                Some(e) => format!(
                    "; the channel table was not changed: {}",
                    e.as_str().unwrap_or("")
                ),
            });
        }
        run.set_applied(json!({"library": library, "table": table}), words);
    }

    /// The rows bound to the record's sensor take its accepted sensitivity, in
    /// each row's unit, and its due date as their expiration, through the same
    /// checks and the same keeping a person's edit of the table gets.
    async fn apply_to_table(
        &self,
        conn: &Conn,
        record: &SensorRecord,
    ) -> Result<Value, MethodError> {
        let a = record
            .acceptance
            .as_ref()
            .ok_or_else(|| refused("not_accepted", "the record holds no acceptance"))?;
        let due = a
            .due_on
            .ok_or_else(|| refused("no_due_date", "the record holds no due date"))?;
        let mut inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        Self::table_open_to_change(&inner)?;
        let changes = table_changes(
            &inner.table.table,
            record.sensor.serial.trim(),
            a.as_left_mv_per_g,
        )?;
        let mut t = inner.table.table.clone();
        let mut rows = Vec::new();
        for (i, mv_per_eu) in changes {
            let c = &mut t.channels[i];
            rows.push(json!({
                "index": c.index,
                "description": c.description,
                "units": table::unit_name(&c.units),
                "sensitivity_mv_per_eu": mv_per_eu,
                "was_mv_per_eu": c.sensitivity_mv_per_eu,
                "expiration": due.to_string(),
                "was_expiration": c.analysis.expiration,
            }));
            c.sensitivity_mv_per_eu = mv_per_eu;
            c.analysis.expiration = due.to_string();
        }
        let report = table::validate(&t, &inner.ctx());
        if !report.errors.is_empty() {
            return Err(refused(
                "table_invalid",
                format!(
                    "the table with the new sensitivity does not check: {}",
                    report.to_json()
                ),
            ));
        }
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        inner.table.table = t;
        inner.table.revision += 1;
        inner.table.keep(now);
        let revision = inner.table.revision;
        self.emit("channels.changed", inner.table.get(&inner.ctx()));
        Ok(json!({"revision": revision, "rows": rows}))
    }

    /// `calibrate.sensor.library`: the station's sensor library, the
    /// simulator's apart, and the files that are not entries.
    pub(super) async fn calibrate_sensor_library(&self) -> Value {
        let root = store::library_dir(&self.opts.data_root);
        tokio::task::spawn_blocking(move || {
            let read = |dir: &Path| {
                let l = library::load(dir);
                let entries: Vec<Value> = l
                    .entries
                    .iter()
                    .map(|s| {
                        let mut v = serde_json::to_value(&s.entry).unwrap_or(Value::Null);
                        v["path"] = Value::from(s.path.display().to_string());
                        v
                    })
                    .collect();
                let refused: Vec<Value> = l
                    .refused
                    .iter()
                    .map(|(p, why)| json!({"path": p.display().to_string(), "why": why}))
                    .collect();
                (entries, refused)
            };
            let (entries, mut unusable) = read(&root);
            let (simulated, more) = read(&root.join(SIMULATED_RECORDS));
            unusable.extend(more);
            json!({"entries": entries, "simulated": simulated, "unusable": unusable})
        })
        .await
        .unwrap_or(Value::Null)
    }
}

/// The rows of `table` bound to `serial` (by their serial number column), each
/// with `mv_per_g` in its own unit; refused when none is bound or a bound row's
/// unit is not one an accelerometer's sensitivity converts to.
fn table_changes(
    table: &ChannelTable,
    serial: &str,
    mv_per_g: f64,
) -> Result<Vec<(usize, f64)>, MethodError> {
    let serial = serial.trim();
    let bound: Vec<usize> = table
        .channels
        .iter()
        .enumerate()
        .filter(|(_, c)| !serial.is_empty() && c.analysis.serial_number.trim() == serial)
        .map(|(i, _)| i)
        .collect();
    if bound.is_empty() {
        return Err(refused(
            "no_bound_rows",
            format!(
                "No channel table row is bound to serial {serial:?} (its serial number column); \
                 accept without applying, or bind the row first."
            ),
        ));
    }
    bound
        .into_iter()
        .map(|i| {
            let c = &table.channels[i];
            library::mv_per_eu(mv_per_g, &table::unit_name(&c.units))
                .map(|v| (i, v))
                .map_err(|e| {
                    refused(
                        "unit_unknown",
                        format!(
                            "Channel {} is bound to serial {serial:?}, and {e}.",
                            c.index
                        ),
                    )
                })
        })
        .collect()
}

/// The sensor's identity from its TEDS where the operator left it blank, with a
/// note of what was read or why nothing was.
fn fill_from_teds(
    sensor: &mut Sensor,
    input: &str,
    read: Result<Option<Teds>, HalError>,
    notes: &mut Vec<String>,
) {
    let teds = match read {
        Ok(Some(t)) => t,
        Ok(None) => {
            notes.push(format!(
                "the test sensor on {input} has no TEDS; its identity is as entered"
            ));
            return;
        }
        Err(HalError::Unsupported(_)) => {
            notes.push(
                "this station does not read TEDS; the sensor's identity is as entered".into(),
            );
            return;
        }
        Err(e) => {
            notes.push(format!(
                "the TEDS of the test sensor on {input} could not be read ({e}); its identity is \
                 as entered"
            ));
            return;
        }
    };
    let mut filled = Vec::new();
    if sensor.make.trim().is_empty() {
        sensor.make = format!("TEDS manufacturer {}", teds.manufacturer_id);
        filled.push("make".to_owned());
    }
    let mut fill = |field: &mut String, name: &str, value: String| {
        if field.trim().is_empty() {
            *field = value;
            filled.push(name.to_owned());
        } else if field.trim() != value {
            notes.push(format!(
                "the {name} entered, {:?}, is not the TEDS's, {value:?}; the record keeps the one \
                 entered",
                field.trim()
            ));
        }
    };
    fill(&mut sensor.model, "model", teds.model());
    fill(&mut sensor.serial, "serial", teds.serial_number.to_string());
    sensor.teds = Some(
        teds.fields()
            .into_iter()
            .map(|(k, v)| (k.to_owned(), v))
            .collect(),
    );
    notes.push(if filled.is_empty() {
        format!("the TEDS of the test sensor on {input} was read")
    } else {
        format!(
            "the test sensor's {} came from its TEDS on {input}",
            filled.join(", ")
        )
    });
}

/// For the shutdown: interrupts a measurement under way and waits, then takes
/// the emergency stop if it is still measuring, and ends the run's folder.
/// Returns what was done, for the shutdown's account.
pub(super) fn stop_sensor_calibration(run: &SensorRun, by: &str) -> Option<String> {
    use crate::calibrate::sensor_run::Phase;
    let was = run.phase();
    if !was.is_live() {
        return None;
    }
    if was == Phase::Measuring {
        run.interrupt(by);
        if !run.join(super::calibrate_methods::SHUTDOWN_PATIENCE) {
            run.abort(by);
            run.join(super::calibrate_methods::SHUTDOWN_PATIENCE);
        }
    }
    run.close("the service shut down before the sensor calibration finished");
    Some(format!(
        "sensor calibration {} ({}) ended at shutdown",
        run.id,
        mode_name(run.mode)
    ))
}
