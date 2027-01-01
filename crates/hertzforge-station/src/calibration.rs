//! A station's calibration, applied where the station is built.
//!
//! The control service names its data folder once, at start
//! ([`set_context`]). From then on, every hardware station the factory builds
//! has its calibration resolved here, against the devices it was bound to:
//!
//! - its records are read from `calibration/` in the data folder and the newest
//!   calibration for exactly these devices is found
//!   ([`hertzforge_calibration::status`]);
//! - its status goes into the station's provenance ([`CalibrationStamp`]), so
//!   every run made on it states the calibration it ran under;
//! - under a policy that refuses an out-of-calibration station, the station is
//!   refused before a backend exists;
//! - while the record matches and the policy applies corrections, the backend
//!   is wrapped in [`CalibratedBackend`], which corrects every output's
//!   commanded volts and every input's reading by the record's gain and offset.
//!
//! The wrapper sits around any backend. No backend carries calibration code, so
//! a backend added later is corrected the same way.
//!
//! The policy is `calibration_policy.json` in the data folder
//! (`{"enforce": "warn", "due_soon_days": 30, "apply_corrections": true}`, each
//! member optional, those the defaults). A policy file that cannot be read is
//! not taken as the defaults: the station is refused and the reason named, so a
//! station meant to refuse out-of-calibration runs never quietly stops doing so.

use crate::{StationBuildError, TrackedBackend};
use hertzforge_calibration::correction::{Bounds, Correction};
use hertzforge_calibration::record::{ChannelRef, Device, Direction, Record};
use hertzforge_calibration::spec::Coupling;
use hertzforge_calibration::status::{assess, Assessment, Policy, State};
use hertzforge_calibration::{store, Date};
use hertzforge_channel_table::{ChannelRole, ChannelTable, Interface};
use hertzforge_hal::{Backend, HalError, InputRead};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::sync::RwLock;

/// What a station does when it is not in calibration.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Enforce {
    /// Nothing: the status is recorded and shown.
    Off,
    /// The station is built; the status is recorded and shown as a warning.
    #[default]
    Warn,
    /// A hardware station that is not current or due soon is refused.
    Refuse,
}

/// A station's calibration policy.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct StationPolicy {
    pub enforce: Enforce,
    pub due_soon_days: u32,
    /// Whether a matching record's corrections are applied.
    pub apply_corrections: bool,
}

impl Default for StationPolicy {
    fn default() -> Self {
        StationPolicy {
            enforce: Enforce::Warn,
            due_soon_days: 30,
            apply_corrections: true,
        }
    }
}

/// The policy file's name in the data folder.
pub const POLICY_FILE: &str = "calibration_policy.json";

impl StationPolicy {
    /// The policy in `data_root`: the defaults when there is no file, a
    /// refusal naming the file when it cannot be read.
    pub fn read(data_root: &Path) -> Result<StationPolicy, String> {
        let path = data_root.join(POLICY_FILE);
        match std::fs::read_to_string(&path) {
            Ok(text) => serde_json::from_str(&text).map_err(|e| {
                format!(
                    "the calibration policy {} cannot be read: {e}",
                    path.display()
                )
            }),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(StationPolicy::default()),
            Err(e) => Err(format!(
                "the calibration policy {} cannot be read: {e}",
                path.display()
            )),
        }
    }
}

/// Where the control service keeps its records.
#[derive(Debug, Clone, PartialEq)]
pub struct CalibrationContext {
    pub data_root: PathBuf,
}

static CONTEXT: RwLock<Option<CalibrationContext>> = RwLock::new(None);

/// Names the data folder every station's calibration is read from. A process
/// that never calls it (a test, a probe) builds stations with no calibration
/// stamp and no corrections.
pub fn set_context(ctx: Option<CalibrationContext>) {
    *CONTEXT.write().unwrap_or_else(|e| e.into_inner()) = ctx;
}

fn context() -> Option<CalibrationContext> {
    CONTEXT.read().unwrap_or_else(|e| e.into_inner()).clone()
}

thread_local! {
    /// Set while a station is built for its own calibration: see [`build_raw`].
    static RAW: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// Builds a station for its own calibration: `build` runs with every station it
/// builds left raw. Its stamp still says what the records say, but no correction
/// is applied, a `refuse` policy does not refuse it (an out-of-calibration station
/// must be calibratable), and a record whose corrections are out of bounds does not
/// stop it being built. The calibration procedure applies corrections itself.
pub fn build_raw<T>(build: impl FnOnce() -> T) -> T {
    struct Reset;
    impl Drop for Reset {
        fn drop(&mut self) {
            RAW.with(|r| r.set(false));
        }
    }
    RAW.with(|r| r.set(true));
    let _reset = Reset;
    build()
}

pub(crate) fn raw() -> bool {
    RAW.with(std::cell::Cell::get)
}

/// Today's date, in UTC.
pub fn today_utc() -> Date {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    Date::from_day_number(secs.div_euclid(86_400))
}

/// One correction in force on one channel.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct InForce {
    pub channel: ChannelRef,
    pub range_v: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub coupling: Option<Coupling>,
    pub gain: f64,
    pub offset_v: f64,
    /// The sample rate the correction was measured at, Hz.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rate_hz: Option<f64>,
    /// How the gain changes with the sample rate, per Hz.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub gain_per_hz: Option<f64>,
}

/// What a run records of the station's calibration.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct CalibrationStamp {
    #[serde(flatten)]
    pub assessment: Assessment,
    /// The status in words.
    pub words: String,
    /// SHA-256 of the applying record's file.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sha256: Option<String>,
    pub enforce: Enforce,
    /// Whether the record's corrections are applied on this station.
    pub corrections_applied: bool,
    /// The corrections the record sets on the channels this station is bound
    /// to; applied only where `corrections_applied`.
    pub corrections: Vec<InForce>,
    /// Calibration files in the folder that could not be used, with why.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub unusable_files: Vec<String>,
}

/// The calibration a newly built station takes.
pub(crate) struct Resolved {
    pub stamp: Option<CalibrationStamp>,
    pub plan: Option<CorrectionPlan>,
}

/// The physical channel `name` (`device/channel`) as a record names it.
pub fn channel_ref(name: &str, direction: Direction) -> ChannelRef {
    let (device_id, channel) = name.rsplit_once('/').unwrap_or(("", name));
    ChannelRef {
        device_id: device_id.into(),
        channel: channel.into(),
        direction,
    }
}

/// Resolves the calibration of a hardware station bound to `devices`, whose
/// input and output channels are `inputs` and `outputs` (`device/channel`, in
/// task order), with the context the service named.
pub(crate) fn resolve(
    devices: &[Device],
    inputs: &[String],
    outputs: &[String],
) -> Result<Resolved, StationBuildError> {
    let Some(ctx) = context() else {
        return Ok(Resolved {
            stamp: None,
            plan: None,
        });
    };
    resolve_at(&ctx.data_root, devices, inputs, outputs, today_utc()).map(|(stamp, plan)| {
        Resolved {
            stamp: Some(stamp),
            plan,
        }
    })
}

/// The calibration of a station bound to `devices`, with input and output
/// channels `inputs` and `outputs` (`device/channel`, in task order), from the
/// records and policy in `data_root`, on `today`: its stamp, and the
/// corrections to wrap its backend in, if any.
pub fn resolve_at(
    data_root: &Path,
    devices: &[Device],
    inputs: &[String],
    outputs: &[String],
    today: Date,
) -> Result<(CalibrationStamp, Option<CorrectionPlan>), StationBuildError> {
    let policy = StationPolicy::read(data_root).map_err(StationBuildError::Calibration)?;
    let loaded = store::load(&store::dir(data_root));
    let records = loaded.records();
    let assessment = assess(
        &records,
        devices,
        today,
        &Policy {
            due_soon_days: policy.due_soon_days,
        },
    );
    let raw = raw();
    if policy.enforce == Enforce::Refuse && !assessment.state.is_in_calibration() && !raw {
        return Err(StationBuildError::Calibration(format!(
            "this station's policy refuses a station that is not in calibration: {}",
            assessment.words()
        )));
    }
    let applying = match assessment.state {
        State::NotCalibrated | State::DoesNotMatch | State::Simulated => None,
        _ => assessment
            .record_id
            .as_deref()
            .and_then(|id| loaded.by_id(id)),
    };
    let bound: Vec<ChannelRef> = inputs
        .iter()
        .map(|n| channel_ref(n, Direction::Input))
        .chain(outputs.iter().map(|n| channel_ref(n, Direction::Output)))
        .collect();
    let in_force: Vec<InForce> = applying
        .map(|s| {
            s.record
                .corrections
                .iter()
                .filter(|c| bound.contains(&c.channel))
                .map(|c| InForce {
                    channel: c.channel.clone(),
                    range_v: c.range_v,
                    coupling: c.coupling,
                    gain: c.correction.gain,
                    offset_v: c.correction.offset_v,
                    rate_hz: c.rate_hz,
                    gain_per_hz: c.gain_per_hz,
                })
                .collect()
        })
        .unwrap_or_default();
    let bounds = Bounds::default();
    for c in &in_force {
        let k = Correction {
            gain: c.gain,
            offset_v: c.offset_v,
        };
        let within = k.check().is_ok()
            && (k.gain - 1.0).abs() <= bounds.max_gain_deviation
            && k.offset_v.abs() <= bounds.max_offset_v;
        if !within && !raw {
            return Err(StationBuildError::Calibration(format!(
                "calibration record {:?} sets gain {} and offset {} V on {}/{}, beyond what a \
                 correction may be (±{} % and ±{} V); the record is not applied and the station \
                 is not built",
                assessment.record_id.as_deref().unwrap_or(""),
                c.gain,
                c.offset_v,
                c.channel.device_id,
                c.channel.channel,
                bounds.max_gain_deviation * 100.0,
                bounds.max_offset_v
            )));
        }
    }
    let applied = policy.apply_corrections && !in_force.is_empty() && !raw;
    let plan = applied.then(|| CorrectionPlan {
        inputs: inputs
            .iter()
            .map(|n| channel_ref(n, Direction::Input))
            .collect(),
        outputs: outputs
            .iter()
            .map(|n| channel_ref(n, Direction::Output))
            .collect(),
        corrections: in_force.clone(),
    });
    let stamp = CalibrationStamp {
        words: assessment.words(),
        sha256: applying.map(|s| s.sha256.clone()),
        enforce: policy.enforce,
        corrections_applied: applied,
        corrections: in_force,
        unusable_files: loaded
            .refused
            .iter()
            .map(|(p, why)| format!("{}: {why}", p.display()))
            .collect(),
        assessment,
    };
    Ok((stamp, plan))
}

/// The corrections for a station's channels, in task order.
#[derive(Debug, Clone, PartialEq)]
pub struct CorrectionPlan {
    /// Each input channel, in the order the backend delivers them.
    pub inputs: Vec<ChannelRef>,
    /// Each output channel, in the order the backend takes them.
    pub outputs: Vec<ChannelRef>,
    pub corrections: Vec<InForce>,
}

impl CorrectionPlan {
    /// The correction for `channel` at `rate_hz`, a requested range and coupling: the
    /// smallest corrected range that holds the request (the range a device
    /// coerces the request to), with a matching or unstated coupling.
    fn find(
        &self,
        channel: &ChannelRef,
        range_v: Option<f64>,
        coupling: Option<Coupling>,
        rate_hz: f64,
    ) -> Result<Option<Correction>, String> {
        let mut candidates: Vec<&InForce> = self
            .corrections
            .iter()
            .filter(|c| &c.channel == channel && (c.coupling.is_none() || c.coupling == coupling))
            .collect();
        match range_v {
            Some(r) => {
                candidates.retain(|c| c.range_v >= r * (1.0 - 1e-9));
                candidates.sort_by(|a, b| a.range_v.total_cmp(&b.range_v));
            }
            None if candidates.len() > 1 => {
                return Err(format!(
                "the calibration record sets {} corrections on output {}/{}, one per range, and \
                     the output's range is not stated; it is not corrected",
                candidates.len(),
                channel.device_id,
                channel.channel
            ))
            }
            None => {}
        }
        Ok(candidates.first().map(|c| {
            Correction {
                gain: c.gain,
                offset_v: c.offset_v,
            }
            .at_rate(c.rate_hz, c.gain_per_hz, rate_hz)
        }))
    }
}

/// An input's correction, with the row's sensitivity: the backend delivers
/// engineering units, and the correction is in volts.
#[derive(Debug, Clone, Copy, PartialEq)]
struct InputCorrection {
    correction: Correction,
    volts_per_eu: f64,
}

/// A backend whose outputs and inputs are corrected by a calibration record.
///
/// Outputs: a commanded value `v` is written as `(v − offset) / gain`, so `v`
/// appears at the output. A commanded zero is written as zero: a stopped or
/// idle output is never driven by its correction.
///
/// Inputs: the backend delivers engineering units, so a reading `e` of a row
/// with `s` volts per unit is reported as `((e · s) − offset) / gain / s`, the
/// volts-domain correction carried through the row's own conversion.
///
/// Overload marks come from the inner backend, on what the converter saw, so a
/// correction can never hide an overload. Every other method is the inner
/// backend's.
pub struct CalibratedBackend {
    inner: Box<dyn Backend>,
    plan: CorrectionPlan,
    inputs: Vec<Option<InputCorrection>>,
    outputs: Vec<Option<Correction>>,
    scratch: Vec<f32>,
}

impl CalibratedBackend {
    pub fn new(inner: Box<dyn Backend>, plan: CorrectionPlan) -> CalibratedBackend {
        CalibratedBackend {
            inner,
            plan,
            inputs: Vec::new(),
            outputs: Vec::new(),
            scratch: Vec::new(),
        }
    }

    /// Maps the table's enabled rows to the plan's channels, in the order a
    /// backend assigns them: input rows to the inputs in table order, drive
    /// rows to the outputs.
    fn map(&mut self, table: &ChannelTable, rate_hz: f64) -> Result<(), String> {
        let mut inputs = Vec::new();
        let mut outputs = Vec::new();
        for row in table.channels.iter().filter(|c| c.enabled) {
            if row.role == ChannelRole::Drive {
                let Some(ch) = self.plan.outputs.get(outputs.len()) else {
                    outputs.push(None);
                    continue;
                };
                outputs.push(self.plan.find(ch, None, None, rate_hz)?);
            } else {
                let Some(ch) = self.plan.inputs.get(inputs.len()) else {
                    inputs.push(None);
                    continue;
                };
                let volts_per_eu = row.sensitivity_mv_per_eu / 1000.0;
                let range_v = row.range_max * volts_per_eu;
                let coupling = match row.interface {
                    Interface::Iepe => Coupling::Ac,
                    Interface::SingleEnded => Coupling::Dc,
                };
                let c = self
                    .plan
                    .find(ch, Some(range_v.abs()), Some(coupling), rate_hz)?;
                inputs.push(c.map(|correction| InputCorrection {
                    correction,
                    volts_per_eu,
                }));
            }
        }
        self.inputs = inputs;
        self.outputs = outputs;
        Ok(())
    }

    /// Corrects one interleaved block of drive samples into `out`.
    fn correct_drive(&self, drive: &[f32], out: &mut Vec<f32>) {
        out.clear();
        let n = self.outputs.len().max(1);
        out.extend(
            drive
                .iter()
                .enumerate()
                .map(|(i, &v)| match self.outputs.get(i % n) {
                    Some(Some(c)) if v != 0.0 => c.invert(f64::from(v)) as f32,
                    _ => v,
                }),
        );
    }

    fn correct_inputs(&self, block: &mut [f32]) {
        let n = self.inputs.len();
        let whole = block.len() - block.len() % n.max(1);
        let block = &mut block[..whole];
        if n == 0 || self.inputs.iter().all(Option::is_none) {
            return;
        }
        for (i, v) in block.iter_mut().enumerate() {
            if let Some(Some(c)) = self
                .inputs
                .get(i % n)
                .filter(|c| c.is_some_and(|c| c.volts_per_eu != 0.0))
            {
                let volts = f64::from(*v) * c.volts_per_eu;
                *v = (c.correction.invert(volts) / c.volts_per_eu) as f32;
            }
        }
    }
}

impl Backend for CalibratedBackend {
    fn caps(&self) -> hertzforge_hal::Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        self.inner.take_warnings()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &hertzforge_hal::AcquisitionConfig,
    ) -> Result<hertzforge_hal::ConfiguredActual, HalError> {
        let actual = self.inner.configure(table, acq)?;
        self.map(table, actual.actual_rate_hz)
            .map_err(HalError::Config)?;
        Ok(actual)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn reserve_frames(&self) -> usize {
        self.inner.reserve_frames()
    }
    fn pause(&mut self) -> Result<bool, HalError> {
        self.inner.pause()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let r = self.inner.read_input(out)?;
        if let InputRead::Frames(frames) = r {
            let n = (frames * self.inputs.len()).min(out.len());
            self.correct_inputs(&mut out[..n]);
        }
        Ok(r)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        if self.outputs.iter().all(Option::is_none) {
            return self.inner.write_drive(drive);
        }
        let mut scratch = std::mem::take(&mut self.scratch);
        self.correct_drive(drive, &mut scratch);
        let r = self.inner.write_drive(&scratch);
        self.scratch = scratch;
        r
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> hertzforge_hal::BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.inner.take_stop_drive()
    }
    fn output_step_v(&self) -> Option<f64> {
        self.inner.output_step_v()
    }
    fn read_teds(&mut self, input: &str) -> Result<Option<hertzforge_hal::Teds>, HalError> {
        self.inner.read_teds(input)
    }
}

/// Wraps a freshly built hardware backend in its corrections, when it has any,
/// and counts it.
pub(crate) fn wrap(backend: Box<dyn Backend>, plan: Option<CorrectionPlan>) -> Box<dyn Backend> {
    match plan {
        Some(plan) => TrackedBackend::wrap(Box::new(CalibratedBackend::new(backend, plan))),
        None => TrackedBackend::wrap(backend),
    }
}

/// The records a station would read, for a front end that lists them.
pub fn records_in(data_root: &Path) -> Vec<Record> {
    store::load(&store::dir(data_root)).records()
}
