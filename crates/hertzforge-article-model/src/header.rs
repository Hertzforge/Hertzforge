//! `model.json` as types: what was measured, where it came from, and where each
//! array is in the block file.
//!
//! The member names and their order are the format's (`docs/article-model.md`).
//! An optional member that is not there is `None` and is left out when written,
//! never `null`.

use crate::json::Json;
use crate::{need, ModelError};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

/// A list of one value per gauge, `None` for a gauge that has no value.
pub type PerGauge = Vec<Option<f64>>;

/// Where an array is in `model.bin`.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct ArrayRef {
    pub dtype: DType,
    /// The dimensions, the last one varying fastest.
    pub shape: Vec<usize>,
    /// Bytes from the start of the file, a multiple of 8.
    pub offset: u64,
    /// Bytes, padding not counted.
    pub length: u64,
}

/// What an array's elements are, little-endian.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum DType {
    /// A double.
    F8,
    /// Two doubles, real then imaginary.
    C16,
    /// A 32-bit signed integer.
    I4,
    /// One byte.
    U1,
}

impl DType {
    /// Bytes per element.
    pub fn size(self) -> u64 {
        match self {
            DType::F8 => 8,
            DType::C16 => 16,
            DType::I4 => 4,
            DType::U1 => 1,
        }
    }
}

/// The header of a model.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Header {
    pub format: String,
    pub format_minor: u64,
    /// The model's name: the hash of everything else here. The writer sets it.
    pub content_hash: String,
    /// The block file. The writer sets it.
    pub binary: Binary,
    pub convention: String,
    pub identity: Identity,
    pub provenance: Provenance,
    pub grid: Grid,
    pub storage: Storage,
    pub level_reference: LevelReference,
    /// In the order they were measured. A level's position is its number.
    pub levels: Vec<Level>,
    /// `None` when the limits in force were not recorded.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub limits: Option<Limits>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub station_limits: Option<Vec<StationLimit>>,
    pub surveys: Surveys,
    pub validity: Validity,
    /// How the levels of a climb were reached. Minor version 1.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub climb: Option<Climb>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Binary {
    pub file: String,
    pub bytes: u64,
    pub sha256: String,
}

/// What was measured: the design, the unit of it, and the setup.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Identity {
    pub design: Design,
    /// `None` when the serial number is not known.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unit: Option<Unit>,
    pub setup: Setup,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Design {
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub part_number: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub revision: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Unit {
    pub serial: String,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Setup {
    pub channels: Vec<ChannelRow>,
    pub station: Station,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub transformations: Option<Transformations>,
    /// What a person stated and no code can check.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub declared: Option<Declared>,
}

/// One channel in use.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ChannelRow {
    /// The channel table's index, from 1.
    pub channel: u32,
    pub label: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub node: Option<u64>,
    /// `X+`, `X-`, `RX+` and so on.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub direction: Option<String>,
    pub role: Role,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub quantity: Option<String>,
    pub units: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub polarity: Option<Polarity>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sensor: Option<Sensor>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sensitivity: Option<Sensitivity>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    /// A control, with or without a limit of its own.
    Control,
    Limit,
    Monitor,
    Drive,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Polarity {
    Positive,
    Negative,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Sensor {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub make: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub serial: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Sensitivity {
    pub mv_per_unit: f64,
    pub source: SensitivitySource,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub record_sha256: Option<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SensitivitySource {
    Entered,
    SensorLibrary,
    Teds,
    NotStated,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Station {
    /// `sim`, `ni`.
    pub kind: String,
    pub devices: Vec<Device>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub calibration_record_sha256: Option<String>,
    /// `Some(true)` when the run manifest marks the station so; never `Some(false)`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub experimental: Option<bool>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Device {
    pub id: String,
    pub model: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub serial: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Transformations {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub response: Option<ResponseTransformation>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub drive: Option<DriveTransformation>,
}

/// Controlled quantities from control channels, `G_vv = T_r G_cc T_r^H`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ResponseTransformation {
    /// The quantities' labels.
    pub rows: Vec<String>,
    pub units: Vec<String>,
    /// The control channels it takes.
    pub columns: Vec<u32>,
    pub values: ArrayRef,
}

/// Drives from virtual drives, `G_dd = T_d G_uu T_d^H`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct DriveTransformation {
    /// The drive channels.
    pub rows: Vec<u32>,
    /// The virtual drives' labels.
    pub columns: Vec<String>,
    pub values: ArrayRef,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Declared {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fixture: Option<Fixture>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mounting: Option<Mounting>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub amplifier_gains: Option<Vec<AmplifierGain>>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Fixture {
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub part_number: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub serial: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Mounting {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fasteners: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub torque: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub orientation: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub notes: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct AmplifierGain {
    pub channel: u32,
    pub setting: String,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Provenance {
    pub source: Source,
    pub made_by: MadeBy,
    /// When the measurement began.
    pub measured: Time,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub run: Option<Run>,
    pub software: Software,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub parent_model: Option<String>,
    /// Another unit's model this measurement was started from.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub seed_model: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub converted_from: Option<ConvertedFrom>,
}

/// Whether hardware or the simulator was measured.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Source {
    Hardware,
    Sim,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MadeBy {
    ModelFinder,
    /// What a test ended on.
    StoredFromTest,
    /// The check after a test, kept beside the model in `parent_model`.
    Refreshed,
    Converted,
    /// Worked out from a structure's definition, not measured.
    Computed,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Time {
    /// Seconds.
    pub unix: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub utc_offset_s: Option<i64>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Run {
    pub run_uid: String,
    pub test: String,
    /// The run folder's name, not its path.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub folder: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Software {
    pub version: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub commit: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub dirty: Option<bool>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ConvertedFrom {
    pub format: String,
    pub sha256: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub setup_hash: Option<String>,
}

/// The spectral lines: line `k` is at `k * df_hz`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Grid {
    pub df_hz: f64,
    /// Lines of the whole grid, from 0 Hz.
    pub lines: usize,
    /// The half-open line range that is stored.
    pub band: [usize; 2],
    pub sample_rate_hz: f64,
    pub frame_length: usize,
}

impl Grid {
    /// The frequency of each stored line, Hz.
    pub fn frequencies(&self) -> Vec<f64> {
        (self.band[0]..self.band[1])
            .map(|k| k as f64 * self.df_hz)
            .collect()
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Storage {
    pub form: StorageForm,
    /// The gauges whose auto and cross spectra with one another are stored.
    pub full_gauges: Vec<u32>,
    /// The gauges with only an autospectrum.
    pub diagonal_gauges: Vec<u32>,
    /// The level every other level's delay is measured against.
    pub timing_level: usize,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StorageForm {
    Full,
    Partial,
}

/// What 0 dB is.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct LevelReference {
    pub description: String,
    /// One rms per controlled quantity, over the band.
    pub rms: Vec<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reference_sha256: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Level {
    pub reached: Reached,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub asked_db: Option<f64>,
    pub signal: Signal,
    /// The control law that shaped the signal, when one did.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub law: Option<Law>,
    pub drive_rms_v: Vec<f64>,
    pub time_at_level_s: f64,
    pub time_basis: TimeBasis,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub limit_mask: Option<ArrayRef>,
    /// `None` when no table was made; empty when no resonance was found.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub resonances: Option<Vec<Resonance>>,
    /// Of a sine or pulse level; a random level's is in `random`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub delay: Option<Delay>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub random: Option<Random>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sine_windows: Option<Vec<SineWindow>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pulse: Option<Pulse>,
}

/// The response a level reached, which is what it is indexed by.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Reached {
    pub statistic: ReachedStatistic,
    pub gauges: PerGauge,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub overall_db: Option<f64>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ReachedStatistic {
    BandRms,
    SineAmplitude,
    PulsePeak,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Signal {
    pub kind: SignalKind,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub shaped_to: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reference_sha256: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub spectrum: Option<ArrayRef>,
    /// The generator's seed, decimal digits.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub seed: Option<String>,
    /// The largest value over the rms, where peaks were clipped.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub peak_factor: Option<f64>,
    /// The time to and from level.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub ramp_s: Option<f64>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SignalKind {
    RandomSurvey,
    RandomShaped,
    SineDetail,
    Pulse,
}

impl SignalKind {
    pub fn is_random(self) -> bool {
        matches!(self, SignalKind::RandomSurvey | SignalKind::RandomShaped)
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Law {
    pub id: String,
    pub name: String,
    pub version: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sha256: Option<String>,
    /// Numbers, texts and booleans by name.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub params: Option<Map<String, Value>>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TimeBasis {
    Measured,
    /// Only the averaged record's length is known.
    FromFrames,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Resonance {
    /// The same number is the same resonance at every level.
    pub mode: u32,
    pub f_hz: f64,
    /// A fraction of critical.
    pub damping_ratio: f64,
    pub peak_response: PerGauge,
    /// One standard error of `f_hz`. Two levels tell a change when it is at least
    /// [`TOLD_ERRORS`](crate::check::TOLD_ERRORS) times the two errors' root sum square.
    /// Minor version 1.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub f_error_hz: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Random {
    pub frames: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub noise_frames: Option<u64>,
    pub overlap: f64,
    pub window: Window,
    pub delay: Delay,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub direction_floor: Option<f64>,
    pub matrices: Matrices,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Window {
    /// Periodic.
    Hann,
    Boxcar,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Delay {
    /// Taken out of the records before the arrays were formed.
    pub aligned_s: f64,
    /// This level against the timing level, still in the arrays.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub fitted_s: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub strength: Option<f64>,
    /// What a reader takes out.
    pub applied_s: f64,
}

/// The arrays of a random level, each line by line.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Matrices {
    pub response: ArrayRef,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub response_diagonal: Option<ArrayRef>,
    pub drive: ArrayRef,
    pub cross: ArrayRef,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub noise: Option<ArrayRef>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub noise_diagonal: Option<ArrayRef>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub directions: Option<ArrayRef>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub direction_source: Option<ArrayRef>,
}

/// One slow-sine window with one drive playing.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct SineWindow {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mode: Option<u32>,
    pub f_low_hz: f64,
    pub f_high_hz: f64,
    /// The driven drive's channel.
    pub drive: u32,
    /// 0 for dwells.
    pub sweep_rate_hz_per_s: f64,
    pub frequency: ArrayRef,
    pub response: ArrayRef,
    pub drive_voltage: ArrayRef,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Pulse {
    pub shape: String,
    pub duration_s: f64,
    pub count: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub polarity: Option<PulsePolarity>,
    pub sample_rate_hz: f64,
    pub record_length: usize,
    pub df_hz: f64,
    pub peaks: ArrayRef,
    pub response_spectra: ArrayRef,
    pub drive_spectra: ArrayRef,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PulsePolarity {
    Positive,
    Negative,
    Alternating,
}

/// The limits in force. The columns of a level's `limit_mask` are the entries of
/// `response` and then those of `drive`.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Limits {
    pub response: Vec<ResponseLimit>,
    pub drive: Vec<DriveLimit>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ResponseLimit {
    pub channel: u32,
    pub statistic: LimitStatistic,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub value: Option<f64>,
    /// In place of `value`: one per line, `NaN` where there is no limit.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub spectrum: Option<ArrayRef>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct DriveLimit {
    pub channel: u32,
    pub statistic: LimitStatistic,
    pub value: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LimitStatistic {
    Psd,
    BandRms,
    Peak,
}

/// What the station and one shaker can do.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct StationLimit {
    pub channel: u32,
    pub source: StationLimitSource,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub shaker: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub voltage_peak_v: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub voltage_rms_v: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub force_random_rms_n: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub force_sine_peak_n: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub force_shock_peak_n: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub velocity_peak_m_per_s: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub stroke_peak_to_peak_m: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub moving_mass_kg: Option<f64>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StationLimitSource {
    Entered,
    /// From the station or the shaker record.
    Read,
}

/// What a later check compares with, and its gates.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Surveys {
    pub reference_level: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub opening: Option<[Survey; 2]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub repeat_reading: Option<Reading>,
    pub gates: Gates,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub closing: Option<Survey>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub closing_reading: Option<Reading>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Survey {
    pub started: Time,
    pub time_at_level_s: f64,
    /// The level its matrices are kept as, when they are.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub level: Option<usize>,
}

/// How far a response is from the stored one.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Reading {
    /// The definition it was worked out by, such as `name/1`. Two readings are
    /// compared only when theirs are the same.
    pub method: String,
    pub whole_band_median: f64,
    /// The figure the gates judge.
    pub worst_third_octave: ThirdOctave,
    pub resonance_shifts: Vec<ResonanceShift>,
    /// Found now and not in the stored table.
    pub resonances_appeared: Vec<ResonanceAppeared>,
    /// In the stored table and not found now.
    pub resonances_gone: Vec<ResonanceGone>,
    pub significant_line_fraction: f64,
    /// The largest reading of one gauge by itself, which the gates judge too.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub worst_gauge: Option<WorstGauge>,
    /// The channels of the gauges that could not be judged on half of the lines or more. With
    /// one of these a reading is not `Current`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gauges_not_judged: Option<Vec<u32>>,
    /// The third-octave bands that could not be judged, lowest first: noise alone could make
    /// what they read. They are set aside, and the verdict is of the others.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bands_not_judged: Option<Vec<BandNotJudged>>,
}

/// A third-octave band at or over the lower gate that noise alone could make read so.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BandNotJudged {
    pub center_hz: f64,
    /// What it read: of every gauge together, or the most of the gauges named.
    pub value: f64,
    /// What noise alone reads there.
    pub noise: f64,
    /// It could not be judged for every gauge together.
    pub whole: bool,
    /// The channels of the gauges it could not be judged for by themselves.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gauges: Option<Vec<u32>>,
    /// The model's resonances in it that its gauges see: with one, the check as a whole is not
    /// judged unless it reads `Changed`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub modes: Option<Vec<u32>>,
}

impl Reading {
    /// The bands that could not be judged, and why, as a clause; none when all were.
    pub fn bands_words(&self) -> Option<String> {
        let all = self.bands_not_judged.as_ref().filter(|b| !b.is_empty())?;
        let list = |mut v: Vec<String>| match v.pop() {
            Some(last) if !v.is_empty() => format!("{} and {last}", v.join(", ")),
            last => last.unwrap_or_default(),
        };
        let numbers = |v: Vec<u32>| {
            let v: std::collections::BTreeSet<u32> = v.into_iter().collect();
            (v.len(), list(v.iter().map(u32::to_string).collect()))
        };
        // This many are named one by one.
        let name = |some: &[&BandNotJudged]| match some {
            [first, .., last] if some.len() > 3 => format!(
                "{} bands from {} to {} Hz",
                some.len(),
                first.center_hz,
                last.center_hz
            ),
            _ => format!(
                "the {} Hz band{}",
                list(some.iter().map(|b| b.center_hz.to_string()).collect()),
                if some.len() > 1 { "s" } else { "" }
            ),
        };
        let (whole, rest): (Vec<_>, Vec<_>) = all.iter().partition(|b| b.whole);
        let mut said = Vec::new();
        if !whole.is_empty() {
            said.push(name(&whole));
        }
        if !rest.is_empty() {
            let (n, channels) = numbers(
                rest.iter()
                    .flat_map(|b| b.gauges.clone())
                    .flatten()
                    .collect(),
            );
            let s = if n > 1 { "s" } else { "" };
            said.push(format!("{} of channel{s} {channels}", name(&rest)));
        }
        let them = if all.len() > 1 { "them" } else { "it" };
        let mut out = format!(
            "{} could not be judged: noise alone could make {them}",
            said.join(", and ")
        );
        let (n, modes) = numbers(all.iter().flat_map(|b| b.modes.clone()).flatten().collect());
        if n > 0 {
            let (s, are) = if n > 1 { ("s", "are") } else { ("", "is") };
            out.push_str(&format!(", and resonance{s} {modes} {are} in {them}"));
        }
        Some(out)
    }
}

/// The worst third-octave band of the gauge that changed the most.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct WorstGauge {
    pub channel: u32,
    pub center_hz: f64,
    pub value: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ThirdOctave {
    pub center_hz: f64,
    pub value: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ResonanceShift {
    pub mode: u32,
    pub f_before_hz: f64,
    pub f_after_hz: f64,
    /// Of the frequency before.
    pub shift_percent: f64,
    /// The shift over `2 * damping_ratio * f_before_hz`.
    pub shift_bandwidths: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub peak_change_db: Option<f64>,
    /// The damping ratio fitted in the stored response.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub damping_before: Option<f64>,
    /// The same in the response just measured.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub damping_after: Option<f64>,
    /// Whether the shift is more than the fit's own scatter.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub moved: Option<bool>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ResonanceAppeared {
    pub f_hz: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub damping_ratio: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ResonanceGone {
    /// Its number in the model's table; none when the table does not name it.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mode: Option<u32>,
    pub f_hz: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct Gates {
    pub current_below: f64,
    pub changed_above: f64,
    pub basis: GateBasis,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GateBasis {
    /// Set from the repeat reading.
    Repeat,
    /// There was no repeat reading.
    Floor,
}

/// Where the model may be used.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Validity {
    /// The half-open range of grid lines the model may be read on.
    pub band: [usize; 2],
    pub highest: Highest,
}

/// The highest response measured by a random level.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Highest {
    pub overall_db: f64,
    pub gauges: PerGauge,
}

/// How a Model Finder run climbed to its levels: what was asked, what held it back,
/// what each step was found to be and what it put on the article.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Climb {
    /// The highest level asked for, as a share of `level_reference` in amplitude.
    pub ceiling_share: f64,
    /// The levels planned, dB under the ceiling, rising.
    pub ladder_db: Vec<f64>,
    /// The most the run was allowed, in seconds at the ceiling.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub exposure_budget_s: Option<f64>,
    pub protections: ClimbProtections,
    pub bursts: Vec<ClimbBurst>,
    pub exposure: Vec<ClimbExposure>,
    pub ended: ClimbEnd,
    /// How the closing survey read when the model was stored. Absent without one, or in a
    /// model that does not say.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub closing_state: Option<ClimbClosing>,
    /// On the simulator, the structure it was measured on: `resonator_bank`, a built-in
    /// structure's name, or `structure_file`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub simulated_structure: Option<String>,
    /// The ceiling a person typed for the article, on a run that had one.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub typed_ceiling: Option<ClimbTypedCeiling>,
    /// What was noted during the run, a person's reasons for going on among it.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub notes: Option<Vec<String>>,
}

/// The highest level a person let the climb play, and for what it was typed. It is no word on
/// what the article takes from another signal.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbTypedCeiling {
    /// The article's design by name, with its part number, and the unit's serial number.
    pub design: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub part_number: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unit: Option<String>,
    /// The hash of the channel table and the configuration it was typed for.
    pub setup_sha256: String,
    /// Each time it was typed, in order: the one the run was armed with, then every change.
    pub typed: Vec<ClimbTyped>,
    /// The highest level the climb played, as a share of `level_reference` in amplitude.
    /// Absent when it played none.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub highest_share: Option<f64>,
}

/// A ceiling as a person typed it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbTyped {
    /// A share of `level_reference` in amplitude.
    pub share: f64,
    /// The name the person typed.
    pub by: String,
    /// The seat it was typed at.
    pub seat: String,
    pub reason: String,
    pub time: Time,
}

/// The article at the end of a run against its opening survey, as it was measured. None of
/// these says why it differs.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ClimbClosing {
    Unchanged,
    /// It differed and was coming nearer, or the exposure allowed ran out.
    NotBack,
    /// It differed for as long as the closing surveys went on.
    Different,
    NotJudged,
}

/// The protections in force. One that was switched off is absent.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbProtections {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub measured_limit: Option<ClimbMeasuredLimit>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub widened_dips: Option<ClimbWidenedDips>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub neighbor_bound: Option<ClimbNeighborBound>,
    /// How much further than the step one line's drive may grow, dB.
    pub growth_cap_db: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbMeasuredLimit {
    pub false_cut: f64,
    pub cut_db: f64,
    pub hold_db: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub early_db: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub move_shift: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub move_db: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub quick_db: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub frame_db: Option<f64>,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbWidenedDips {
    pub shift: f64,
    pub slack_db: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbNeighborBound {
    pub octaves: f64,
    pub over_db: f64,
}

/// One burst, played or refused.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbBurst {
    /// dB under the ceiling.
    pub asked_db: f64,
    pub kind: ClimbBurstKind,
    pub outcome: ClimbOutcome,
    /// How far under the level asked for a burst that was held or cut stood, dB.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub stage_db: Option<f64>,
    /// The level of the model it left, when it left one.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub level: Option<usize>,
    /// The line measured nearest to, or furthest over, the full-level limit.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub worst: Option<ClimbWorst>,
    /// What it put on its worst line over the full-level limit.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub over_limit: Option<ClimbOverLimit>,
    /// `u1`, `[B, 4]`: 1 where the drive was lowered on a line by the bound on its
    /// neighbors, the widened dips, the growth cap or a response limit.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub shaped: Option<ArrayRef>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub verdict: Option<ClimbVerdict>,
    /// Why it was refused, or why its step was abrupt, in words.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reasons: Option<Vec<String>>,
}

/// Said after a movement of a resonance that the level itself has no reading of, so the sentence
/// and the level's own list of resonances are read as one thing.
/// `core.article_model_reading.NO_PEAK` has the same words.
pub const NO_PEAK: &str = "Its own peak was not found at this level, so the movement is read from \
                           the response around it.";

impl ClimbBurst {
    /// Its reasons, [`NO_PEAK`] after each movement of a resonance that its level did not find.
    /// A model stored before the run said so itself left that out.
    pub fn reasons_said(&self, levels: &[Level]) -> Vec<String> {
        let found = self.level.and_then(|l| levels.get(l)?.resonances.as_ref());
        let mode = |reason: &str| -> Option<u32> {
            let rest = reason.strip_prefix("Resonance ")?;
            let digits = rest.split(|c: char| !c.is_ascii_digit()).next()?;
            rest.contains(" moved ").then(|| digits.parse().ok())?
        };
        let said = |reason: &String| match (found, mode(reason)) {
            (Some(found), Some(mode))
                if !found.iter().any(|r| r.mode == mode) && !reason.contains(NO_PEAK) =>
            {
                format!("{reason} {NO_PEAK}")
            }
            _ => reason.clone(),
        };
        self.reasons.iter().flatten().map(said).collect()
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ClimbBurstKind {
    Ladder,
    HalfStep,
    Retry,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ClimbOutcome {
    Completed,
    Held,
    Cut,
    Refused,
    Overloaded,
    Stopped,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbWorst {
    pub channel: u32,
    pub f_hz: f64,
    /// Over the limit, dB; under zero when every line was under it.
    pub over_db: f64,
    /// The frames averaged. Few frames read high by scatter alone.
    pub frames: u64,
}

/// The time a burst's worst line was over its limit, and that time as seconds at the
/// limit: weighted by the amplitude over the limit to the power of each exponent.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbOverLimit {
    pub time_s: f64,
    pub exponents: Vec<f64>,
    pub equivalent_s: Vec<f64>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbVerdict {
    pub step: ClimbStep,
    /// The rms over the band of measured over predicted, dB, for each control. `None`
    /// where too few lines stood clear of the noise.
    pub error_db: PerGauge,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ClimbStep {
    AsPredicted,
    Smooth,
    Abrupt,
    /// The averages scattered too much to tell.
    NotJudged,
}

/// What one part of the run put on the article.
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
pub struct ClimbExposure {
    pub part: ClimbPart,
    /// The burst's place in `bursts`, for a burst.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub burst: Option<usize>,
    /// Seconds the drives were on.
    pub time_s: f64,
    /// Those as seconds at the ceiling, by power, from the measured response.
    pub ceiling_s: f64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ClimbPart {
    OpeningSurvey,
    Burst,
    ClosingSurvey,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ClimbEnd {
    Completed,
    Budget,
    Refused,
    Stopped,
}

impl Setup {
    /// What a ledger entry names this setup by: the hash of its channels and
    /// station. Two checks with the same one were made on one setup.
    pub fn sha256(&self) -> Result<String, ModelError> {
        let rows = self.channels.iter().filter_map(|r| r.sensitivity.as_ref());
        need(rows.clone().all(|s| s.mv_per_unit.is_finite()), || {
            "a sensitivity is not finite".into()
        })?;
        let text = serde_json::to_string(self);
        let text = text.map_err(|e| ModelError::Rule(format!("the setup: {e}")))?;
        Ok(Json::parse(&text)?.setup_hash())
    }
}

impl ChannelRow {
    /// What the row is matched by: its node, direction and, for a gauge, quantity.
    /// `None` when it does not state them all, and then it matches nothing.
    pub fn place(&self) -> Option<Place<'_>> {
        let quantity = match self.role {
            Role::Drive => None,
            _ => Some(self.quantity.as_deref()?),
        };
        Some(Place {
            node: self.node?,
            direction: self.direction.as_deref()?,
            quantity,
        })
    }
}

/// Where a row is on the article. A drive has no quantity here, so a drive never
/// equals a gauge.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Place<'a> {
    pub node: u64,
    pub direction: &'a str,
    pub quantity: Option<&'a str>,
}

impl Header {
    /// Whether the reading of a survey names bands it could not judge.
    pub(crate) fn has_bands(&self) -> bool {
        let s = &self.surveys;
        let mut read = s.repeat_reading.iter().chain(&s.closing_reading);
        read.any(|r| r.bands_not_judged.is_some())
    }

    /// Whether any resonance says how fine its frequency was read.
    pub(crate) fn has_errors(&self) -> bool {
        let mut found = self.levels.iter().filter_map(|l| l.resonances.as_ref());
        found.any(|t| t.iter().any(|r| r.f_error_hz.is_some()))
    }

    /// How the closing survey reads against the opening one; none when there is none. The gates
    /// judge the bands that are left, so where the climb says that the survey was not judged and
    /// bands were set aside, their verdict does not stand.
    pub fn closing_verdict(&self) -> Option<crate::ledger::Verdict> {
        let s = &self.surveys;
        let table = self.levels.get(s.reference_level)?.resonances.iter();
        let stored: Vec<_> = table.flatten().map(crate::check::Resonance::from).collect();
        let reading = s.closing_reading.as_ref()?;
        let state = self.climb.as_ref().and_then(|c| c.closing_state);
        if state == Some(ClimbClosing::NotJudged) && reading.bands_not_judged.is_some() {
            return Some(crate::ledger::Verdict::NotJudgedBurst);
        }
        Some(s.gates.judge_against(reading, &stored))
    }

    /// The gauges: the rows that are not drives, in the order of the rows.
    pub fn gauges(&self) -> Vec<&ChannelRow> {
        self.rows(|r| r != Role::Drive)
    }

    /// The drives, in the order of the rows.
    pub fn drives(&self) -> Vec<&ChannelRow> {
        self.rows(|r| r == Role::Drive)
    }

    /// The control gauges, in the order of the rows.
    pub fn controls(&self) -> Vec<&ChannelRow> {
        self.rows(|r| r == Role::Control)
    }

    fn rows(&self, keep: impl Fn(Role) -> bool) -> Vec<&ChannelRow> {
        let rows = self.identity.setup.channels.iter();
        rows.filter(|row| keep(row.role)).collect()
    }

    /// The response transformation, when the test was controlled through one.
    pub fn response_transformation(&self) -> Option<&ResponseTransformation> {
        self.identity
            .setup
            .transformations
            .as_ref()?
            .response
            .as_ref()
    }

    /// The drive transformation, when there was one.
    pub fn drive_transformation(&self) -> Option<&DriveTransformation> {
        self.identity.setup.transformations.as_ref()?.drive.as_ref()
    }

    /// Labels of the controlled quantities: the rows of the response
    /// transformation when there is one, otherwise the control gauges.
    pub fn controlled_labels(&self) -> Vec<String> {
        match self.response_transformation() {
            Some(t) => t.rows.clone(),
            None => self.controls().iter().map(|r| r.label.clone()).collect(),
        }
    }
}
