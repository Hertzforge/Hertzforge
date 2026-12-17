//! The sensor procedure: a plan of steps, and a session that walks it over a
//! station that holds a level on the reference and reads both sensors.
//!
//! Nothing here touches hardware. The session reads the station only through
//! [`ComparisonStation`]: hold a sine of a set amplitude on the reference's
//! input, then give the complex amplitude of each input at that frequency over a
//! number of blocks. The control service gives it the real station with the
//! Sine module's control loop; the tests give it a simulated calibration stack.
//!
//! The modes:
//!
//! - **Sensor check**: one point, at 159.2 Hz or 100 Hz and 1 g by default. The
//!   sensitivity found is compared with the one expected: the channel table's,
//!   else the model's nominal.
//! - **Comparison**: the reference point, then the ISO third-octave preferred
//!   frequencies across a band (10 Hz to 2 kHz by default) at one level, each
//!   compared with the sensitivity at the reference point.
//! - **Linearity**: the reference point, then the sensitivity at several levels at
//!   the reference frequency.
//!
//! The order of a plan:
//!
//! 1. **Acknowledgment**: three statements a person confirms before anything is
//!    driven ([`SENSOR_ACKNOWLEDGMENT`]). The agent seat cannot give it. A stop, an
//!    abort or a failed point asks for it again.
//! 2. **Connection**: the reference on one input and the test sensor on the other.
//! 3. **The points** with the first connection, in the first mount.
//! 4. **The channel swap**, where it is used: a person exchanges the two cables at
//!    the acquisition chassis, and the swap points are measured again. A comparison
//!    swaps at the reference point and at the lowest and highest response points;
//!    the other modes at the reference point only.
//! 5. **Remounts**, where asked: a person remounts the test sensor, and the
//!    reference point is measured again in each mount.
//! 6. **Review** (comparison and linearity): a person accepts the sensitivity found
//!    or does not. The agent seat cannot. A sensor check has no review: it writes
//!    no new sensitivity.
//!
//! The channels' mismatch is held either by the station calibration in force (its
//! gain match is a budget term) or by the swap. At a swap point the two
//! connections' ratios are combined ([`super::math::swap`]), which cancels the
//! mismatch. At any other point the ratio is divided by the mismatch the swap
//! observed, read linearly in frequency between the swap points (a delay's phase
//! is linear in frequency) and held at the nearest one beyond them. The swap's
//! residual is the spread of the gain mismatch observed across the swap points,
//! as a standard uncertainty (entered in the budget as the rectangular half-width
//! with that standard deviation). With one swap point there is no spread to take,
//! so the plan refuses unless the operator enters the residual.
//!
//! The sensitivity reported is the first mount's; the sensitivities found in each
//! mount give the repeatability term of every point, as the budget states.

use super::budget::{judge_point, BudgetInputs, ChannelMatch};
use super::math::{deviation, linearity, sensitivity, swap, wrap_deg, Phasor, Ratio, Swap};
use super::record::{
    Acceptance, ChannelSwap, FrequencyPoint, Level, Linearity, Mounting, Results, Sensor,
    SensorRecord, StationInForce, SENSOR_RECORD_FORMAT,
};
use super::reference::{ReferenceClass, ReferenceGauge};
use super::spec::SensorSpec;
use crate::date::Date;
use crate::record::{Acknowledgment, ChannelRef, Procedure};
use crate::uncertainty::{DecisionRule, Tolerance, Verdict};
use serde::{Deserialize, Serialize};

/// The three statements a person confirms before a sensor procedure drives the
/// shaker, word for word.
pub const SENSOR_ACKNOWLEDGMENT: [&str; 3] = [
    "The reference and the test sensor are mounted and torqued.",
    "The shaker and its amplifier are ready.",
    "The drive level is limited for this shaker and both sensors.",
];

/// The reference frequency, Hz (1000 rad/s).
pub const REFERENCE_HZ: f64 = 159.2;
/// The frequencies a sensor check may be run at, Hz.
pub const CHECK_HZ: [f64; 2] = [159.2, 100.0];
/// The default band of a comparison, Hz.
pub const BAND_HZ: (f64, f64) = (10.0, 2000.0);
/// How far the level read on the reference may be from the level asked, as a
/// fraction, before the point is refused.
pub const LEVEL_TOLERANCE: f64 = 0.05;

/// ISO 266's R10 series (third-octave preferred frequencies), per decade, times 100.
const R10: [u32; 10] = [100, 125, 160, 200, 250, 315, 400, 500, 630, 800];

/// The third-octave preferred frequencies from `lo` to `hi` Hz, both included,
/// from 1 Hz to 80 kHz.
pub fn third_octaves(lo: f64, hi: f64) -> Vec<f64> {
    let mut v = Vec::new();
    for decade in 0..5 {
        for m in R10 {
            let f = f64::from(m) * 10f64.powi(decade) / 100.0;
            if f >= lo * (1.0 - 1e-9) && f <= hi * (1.0 + 1e-9) {
                v.push(f);
            }
        }
    }
    v
}

/// Two frequencies this close are one.
fn same_hz(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-9 * a.abs().max(b.abs())
}

/// What the procedure is run for.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SensorMode {
    SensorCheck,
    Comparison,
    Linearity,
}

/// Who gives an acknowledgment or a review.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Seat {
    /// A person at the station.
    Person,
    /// An agent client holding the seat.
    Agent,
}

/// The sensor compared.
#[derive(Debug, Clone, PartialEq)]
pub struct TestSensor {
    pub sensor: Sensor,
    /// Its model's specification, where there is one.
    pub spec: Option<SensorSpec>,
    /// The sensitivity its channel table row holds, mV/g, where it has one.
    pub channel_mv_per_g: Option<f64>,
}

/// The station calibration in force, with the two inputs' gain match from it.
#[derive(Debug, Clone, PartialEq)]
pub struct StationRecordInForce {
    pub record: StationInForce,
    /// The two inputs' gain match, ± dB.
    pub gain_match_db: f64,
}

/// The station as the procedure uses it.
#[derive(Debug, Clone, PartialEq)]
pub struct StationSide {
    /// The input the reference is connected to first.
    pub reference_input: ChannelRef,
    /// The input the test sensor is connected to first ("channel A" of the swap).
    pub test_input: ChannelRef,
    /// The station calibration in force, where one is.
    pub station_record: Option<StationRecordInForce>,
}

/// The procedure's options.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct SensorOptions {
    /// Swap the two cables. Required when no station calibration is in force.
    pub channel_swap: bool,
    /// How many times the test sensor is remounted, 0 or more.
    pub remounts: usize,
    /// Blocks averaged at each point, 2 or more.
    pub blocks: usize,
}

impl Default for SensorOptions {
    fn default() -> Self {
        SensorOptions {
            channel_swap: false,
            remounts: 0,
            blocks: 4,
        }
    }
}

/// The procedure's settings.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SensorSettings {
    pub reference_hz: f64,
    /// The level on the reference, g peak.
    pub level_g: f64,
    /// A comparison's band, Hz.
    pub band_hz: (f64, f64),
    /// Linearity's levels, g peak.
    pub linearity_levels_g: Vec<f64>,
    /// In a comparison with the swap, swap at the lowest and highest response
    /// points as well as at the reference point.
    pub swap_at_band_ends: bool,
    /// The swap's residual, ± percent, entered by the operator: needed when the
    /// swap is made at one point only.
    pub swap_residual_pct: Option<f64>,
    /// The shaker's side motion, percent of its axial motion, as entered.
    pub side_motion_pct: Option<f64>,
    /// The test sensor's largest transverse sensitivity, percent; from its
    /// specification when not entered.
    pub dut_transverse_pct: Option<f64>,
    /// The reference's, likewise.
    pub reference_transverse_pct: Option<f64>,
    /// The step of the ratio's last digit, percent.
    pub resolution_pct: f64,
    /// A sensor check's tolerance on the sensitivity expected, ± percent; the
    /// specification's when not entered.
    pub check_tolerance_pct: Option<f64>,
    /// Days from the record's date to the date an accepted sensitivity is next
    /// due, for a check as for a calibration. Default 365.
    #[serde(default = "default_interval_days")]
    pub interval_days: u32,
}

/// A sensor's calibration interval when none is set, days.
pub const DEFAULT_INTERVAL_DAYS: u32 = 365;

fn default_interval_days() -> u32 {
    DEFAULT_INTERVAL_DAYS
}

impl Default for SensorSettings {
    fn default() -> Self {
        SensorSettings {
            reference_hz: REFERENCE_HZ,
            level_g: 1.0,
            band_hz: BAND_HZ,
            linearity_levels_g: vec![0.5, 1.0, 2.0, 5.0, 10.0],
            swap_at_band_ends: true,
            swap_residual_pct: None,
            side_motion_pct: None,
            dut_transverse_pct: None,
            reference_transverse_pct: None,
            resolution_pct: 0.001,
            check_tolerance_pct: None,
            interval_days: DEFAULT_INTERVAL_DAYS,
        }
    }
}

/// What a plan is made from.
#[derive(Debug, Clone, PartialEq)]
pub struct SensorPlanInput {
    pub mode: SensorMode,
    pub test: TestSensor,
    pub reference: ReferenceGauge,
    /// The reference model's specification, where there is one.
    pub reference_spec: Option<SensorSpec>,
    pub mounting: Mounting,
    pub station: StationSide,
    pub options: SensorOptions,
    pub settings: SensorSettings,
}

/// Which way round the cables are.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Connection {
    /// The reference on the station's reference input, as first connected.
    Direct,
    /// The two cables exchanged.
    Swapped,
}

/// What a point is for.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PointRole {
    Reference,
    Response,
    Linearity,
    /// The reference point again, in a later mount.
    Remount,
}

/// One point: a level held on the reference at a frequency, both inputs read.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct MeasurePoint {
    pub role: PointRole,
    pub hz: f64,
    pub level_g: f64,
    pub connection: Connection,
    /// 0 for the first mount.
    pub mount: usize,
}

/// A step of the plan.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum SensorStep {
    /// A person confirms [`SENSOR_ACKNOWLEDGMENT`]. Nothing is driven before it.
    Acknowledge,
    /// The operator mounts the sensors and connects them, then confirms.
    Connect {
        text: String,
        reference_input: ChannelRef,
        test_input: ChannelRef,
    },
    Measure(MeasurePoint),
    /// The operator exchanges the two cables at the chassis, then confirms.
    SwapCables {
        text: String,
    },
    /// The operator remounts the test sensor, then confirms.
    Remount {
        text: String,
        mount: usize,
    },
    /// A person accepts the sensitivity found, or does not.
    Review,
}

impl SensorStep {
    /// Whether the step waits on a person before the session goes on.
    pub fn blocks(&self) -> bool {
        !matches!(self, SensorStep::Measure(_))
    }
}

/// The steps, and what a person needs to know before starting.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SensorPlan {
    pub mode: SensorMode,
    pub steps: Vec<SensorStep>,
    /// The frequencies the swap is made at; empty without the swap.
    pub swap_hz: Vec<f64>,
    /// Plain statements about the plan.
    pub notes: Vec<String>,
}

fn name(c: &ChannelRef) -> String {
    format!("{}/{}", c.device_id, c.channel)
}

fn positive(v: f64) -> bool {
    v.is_finite() && v > 0.0
}

impl SensorPlanInput {
    fn dut_transverse(&self) -> Option<f64> {
        self.settings
            .dut_transverse_pct
            .or(self.test.spec.as_ref().map(|s| s.transverse_max_pct))
    }

    fn reference_transverse(&self) -> Option<f64> {
        self.settings
            .reference_transverse_pct
            .or(self.reference_spec.as_ref().map(|s| s.transverse_max_pct))
    }

    /// The sensitivity the reference point is judged against, mV/g, and its
    /// tolerance.
    fn expected(&self) -> Option<(f64, Option<Tolerance>)> {
        let spec = self.test.spec.as_ref();
        let entered = self.settings.check_tolerance_pct;
        if self.mode == SensorMode::SensorCheck {
            if let Some(ch) = self.test.channel_mv_per_g {
                let tol = entered.or(spec.map(|s| s.sensitivity_tolerance_pct));
                return Some((
                    ch,
                    tol.map(|t| {
                        Tolerance::symmetric(
                            t,
                            &format!(
                                "the channel table's sensitivity, {ch} mV/g, ±{t} %{}",
                                if entered.is_some() {
                                    " as entered".to_owned()
                                } else {
                                    format!(", from sensor specification {}", spec.unwrap().model)
                                }
                            ),
                        )
                    }),
                ));
            }
        }
        if let Some(s) = spec {
            let tol = match (self.mode, entered) {
                (SensorMode::SensorCheck, Some(t)) => Tolerance::symmetric(
                    t,
                    &format!(
                        "sensor specification {}, {} mV/g ±{t} % as entered",
                        s.model, s.nominal_mv_per_g
                    ),
                ),
                _ => s.sensitivity_tolerance(),
            };
            return Some((s.nominal_mv_per_g, Some(tol)));
        }
        self.test.channel_mv_per_g.map(|ch| {
            (
                ch,
                entered.map(|t| {
                    Tolerance::symmetric(
                        t,
                        &format!("the channel table's sensitivity, {ch} mV/g, ±{t} % as entered"),
                    )
                }),
            )
        })
    }

    fn channel_match_for_plan(&self) -> ChannelMatch {
        match (&self.station.station_record, self.options.channel_swap) {
            (Some(s), false) => ChannelMatch::Station {
                record_id: s.record.record_id.clone(),
                gain_db: s.gain_match_db,
            },
            _ => ChannelMatch::Swap { residual_pct: 0.0 },
        }
    }

    fn budget<'a>(&'a self, channel: ChannelMatch) -> Option<BudgetInputs<'a>> {
        Some(BudgetInputs {
            reference: &self.reference,
            reference_spec: self.reference_spec.as_ref(),
            channel,
            side_motion_pct: self.settings.side_motion_pct?,
            dut_transverse_pct: self.dut_transverse()?,
            reference_transverse_pct: self.reference_transverse()?,
            mounting: &self.mounting,
            resolution_pct: self.settings.resolution_pct,
        })
    }
}

/// Builds the plan, or says why it cannot be run.
pub fn sensor_plan(input: &SensorPlanInput) -> Result<SensorPlan, String> {
    let s = &input.settings;
    let o = &input.options;
    let st = &input.station;
    let sensor = &input.test.sensor;
    if sensor.model.trim().is_empty() || sensor.serial.trim().is_empty() {
        return Err("the test sensor needs its model and serial".into());
    }
    if s.interval_days == 0 {
        return Err("the calibration interval is one day or more".into());
    }
    input.reference.check()?;
    if let Some(spec) = &input.test.spec {
        spec.check()?;
        if let Some(named) = &sensor.spec {
            if named != &spec.model {
                return Err(format!(
                    "the test sensor names the specification {named:?}, and {:?} was given",
                    spec.model
                ));
            }
        }
    }
    if let Some(spec) = &input.reference_spec {
        spec.check()?;
    }
    input.mounting.check()?;
    if st.reference_input == st.test_input {
        return Err("the reference and the test sensor need two different inputs".into());
    }
    if o.blocks < 2 {
        return Err(format!(
            "each point is averaged over two blocks or more, for its noise; {} was asked",
            o.blocks
        ));
    }
    if !o.channel_swap && st.station_record.is_none() {
        return Err(
            "no station calibration is in force, so the two channels' mismatch is not known; \
             use the channel swap, or calibrate the station first"
                .into(),
        );
    }
    if let Some(r) = &st.station_record {
        if !(r.gain_match_db.is_finite() && r.gain_match_db >= 0.0) {
            return Err("the station record's gain match is not a figure in dB".into());
        }
    }
    if !positive(s.reference_hz) || !positive(s.level_g) {
        return Err("the reference frequency and the level are positive numbers".into());
    }
    if s.side_motion_pct.is_none() {
        return Err(
            "enter the shaker's side motion, as a percentage of its axial motion; the budget \
             needs it"
                .into(),
        );
    }
    if input.dut_transverse().is_none() {
        return Err(
            "the test sensor has no specification file; enter its largest transverse \
             sensitivity"
                .into(),
        );
    }
    if input.reference_transverse().is_none() {
        return Err(
            "the reference has no specification file; enter its largest transverse sensitivity"
                .into(),
        );
    }
    if input.expected().is_none() {
        return Err(
            "nothing gives the sensitivity to compare with: give the test sensor's \
             specification file or its channel table sensitivity"
                .into(),
        );
    }
    if let Some(t) = s.check_tolerance_pct {
        if !positive(t) {
            return Err("a sensor check's tolerance is a positive percentage".into());
        }
    }
    let f0 = s.reference_hz;
    let mut notes = Vec::new();
    let mut response: Vec<f64> = Vec::new();
    let mut levels: Vec<f64> = Vec::new();
    match input.mode {
        SensorMode::SensorCheck => {
            if !CHECK_HZ.iter().any(|&h| same_hz(h, f0)) {
                return Err(format!(
                    "a sensor check is run at 159.2 Hz or 100 Hz; {f0} Hz was asked"
                ));
            }
        }
        SensorMode::Comparison => {
            let (lo, hi) = s.band_hz;
            if !(positive(lo) && positive(hi) && lo < hi) {
                return Err(format!("the band {lo} to {hi} Hz is not a band"));
            }
            response = third_octaves(lo, hi)
                .into_iter()
                .filter(|&f| !same_hz(f, f0))
                .collect();
            if response.is_empty() {
                return Err(format!(
                    "no third-octave frequency lies in {lo} to {hi} Hz besides the reference"
                ));
            }
        }
        SensorMode::Linearity => {
            levels = s.linearity_levels_g.clone();
            if levels.len() < 2 || levels.iter().any(|l| !positive(*l)) {
                return Err("linearity needs two levels or more, each a positive g".into());
            }
        }
    }
    // Every level within the test sensor's range.
    if let Some(spec) = &input.test.spec {
        for &l in levels.iter().chain([s.level_g].iter()) {
            if l > spec.range_g {
                return Err(format!(
                    "{l} g is past the test sensor's range, ±{} g",
                    spec.range_g
                ));
            }
        }
    }
    // Every frequency within what the reference covers: its budget is refused
    // where the reference states nothing.
    let check_budget = input
        .budget(input.channel_match_for_plan())
        .expect("checked above");
    for &f in std::iter::once(&f0).chain(&response) {
        check_budget
            .terms(f, &[1.0, 1.0], &[])
            .map_err(|e| format!("{e}; choose a band the reference covers"))?;
    }
    // The swap points.
    let mut swap_hz = Vec::new();
    if o.channel_swap {
        swap_hz.push(f0);
        if input.mode == SensorMode::Comparison && s.swap_at_band_ends {
            for f in [response[0], *response.last().unwrap()] {
                if !swap_hz.iter().any(|&g| same_hz(g, f)) {
                    swap_hz.push(f);
                }
            }
        }
        swap_hz.sort_by(f64::total_cmp);
        match (swap_hz.len(), s.swap_residual_pct) {
            (1, None) => {
                return Err(
                    "the channels are swapped at one point only, so the swap's residual cannot \
                     be measured; enter it, or swap at the band's ends as well"
                        .into(),
                )
            }
            (1, Some(r)) if !(r.is_finite() && r >= 0.0) => {
                return Err("the swap's residual is a percentage, zero or more".into())
            }
            (n, Some(_)) if n > 1 => {
                return Err(format!(
                    "the swap's residual is taken from the {n} swap points; clear the figure \
                     entered"
                ))
            }
            _ => {}
        }
        if st.station_record.is_some() {
            notes.push(
                "the channels are swapped, so the station record's gain match does not enter \
                 the budget"
                    .into(),
            );
        }
    }

    let mut steps = vec![SensorStep::Acknowledge];
    steps.push(SensorStep::Connect {
        text: format!(
            "Mount the test sensor {} {} as the mounting entry says, and torque it. Connect the \
             reference to input {} and the test sensor to input {}.",
            sensor.model,
            sensor.serial,
            name(&st.reference_input),
            name(&st.test_input)
        ),
        reference_input: st.reference_input.clone(),
        test_input: st.test_input.clone(),
    });
    let point = |role, hz, level_g, connection, mount| {
        SensorStep::Measure(MeasurePoint {
            role,
            hz,
            level_g,
            connection,
            mount,
        })
    };
    let mut connection = Connection::Direct;
    steps.push(point(PointRole::Reference, f0, s.level_g, connection, 0));
    for &f in &response {
        steps.push(point(PointRole::Response, f, s.level_g, connection, 0));
    }
    for &l in &levels {
        steps.push(point(PointRole::Linearity, f0, l, connection, 0));
    }
    if o.channel_swap {
        steps.push(SensorStep::SwapCables {
            text: format!(
                "Exchange the two sensor cables at the acquisition chassis: the reference to \
                 input {} and the test sensor to input {}. Leave both sensors mounted.",
                name(&st.test_input),
                name(&st.reference_input)
            ),
        });
        connection = Connection::Swapped;
        for &f in &swap_hz {
            let role = if same_hz(f, f0) {
                PointRole::Reference
            } else {
                PointRole::Response
            };
            steps.push(point(role, f, s.level_g, connection, 0));
        }
    }
    for m in 1..=o.remounts {
        steps.push(SensorStep::Remount {
            text: format!(
                "Remove the test sensor, turn it on its stud, and mount it again at the same \
                 torque (mount {} of {}). Leave the cables as they are.",
                m + 1,
                o.remounts + 1
            ),
            mount: m,
        });
        steps.push(point(PointRole::Remount, f0, s.level_g, connection, m));
    }
    if input.mode != SensorMode::SensorCheck {
        steps.push(SensorStep::Review);
    }
    Ok(SensorPlan {
        mode: input.mode,
        steps,
        swap_hz,
        notes,
    })
}

// ---------------------------------------------------------------------------------
// The station, as the session sees it.

/// A level to hold: a sine at `hz` whose amplitude on the `control` input is
/// `peak_v` volts peak.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Hold {
    pub control: ChannelRef,
    pub hz: f64,
    pub peak_v: f64,
}

/// What the station read while it held the level.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Tones {
    /// One entry per block; in each, the complex amplitude at the held
    /// frequency of each input asked for, in the order asked, volts peak, all
    /// against one phase origin.
    pub blocks: Vec<Vec<Phasor>>,
    /// The drive's amplitude while the blocks were read, volts peak.
    pub drive_v: f64,
}

/// The station, for a comparison: the real one holds the level with the Sine
/// module's control loop; the tests' with a simulated calibration stack.
pub trait ComparisonStation {
    /// Hold `hold`, let it settle, then estimate the tone at `hold.hz` on each of
    /// `inputs` over `blocks` blocks.
    fn hold_and_measure(
        &mut self,
        hold: &Hold,
        inputs: &[ChannelRef],
        blocks: usize,
    ) -> Result<Tones, String>;
    /// The drive to zero.
    fn zero(&mut self) -> Result<(), String>;
}

// ---------------------------------------------------------------------------------
// The run's data: the timeline and the raw points, beside the record.

/// Something that happened in the run, for its timeline.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum SensorEventKind {
    Acknowledged {
        by: String,
    },
    Connected {
        reference_input: ChannelRef,
        test_input: ChannelRef,
    },
    ChannelsSwapped {
        reference_input: ChannelRef,
        test_input: ChannelRef,
    },
    Remounted {
        mount: usize,
    },
    /// A stop, an abort or a failed point; the drive went to zero.
    Interrupted {
        reason: String,
    },
    Reviewed {
        by: String,
        accepted: bool,
    },
}

/// One timeline entry: the plan step it happened at, and when, as given.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SensorEvent {
    pub step: usize,
    /// An RFC 3339 time, as the caller gave it; empty when it gave none.
    pub at: String,
    #[serde(flatten)]
    pub event: SensorEventKind,
}

/// One point as measured, before any correction.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RawPoint {
    pub point: MeasurePoint,
    /// The inputs the reference and the test sensor were on.
    pub reference_input: ChannelRef,
    pub test_input: ChannelRef,
    /// The level asked on the reference, volts peak.
    pub peak_v: f64,
    pub drive_v: f64,
    /// Per block, the reference's tone then the test sensor's.
    pub blocks: Vec<[Phasor; 2]>,
    /// `V_test / V_ref` over the blocks (cross spectrum over the reference's
    /// auto spectrum), uncorrected.
    pub ratio: Ratio,
    pub coherence: f64,
}

/// The run's data the record does not hold: its timeline, every raw point, and
/// the mismatch the swap observed at each swap point.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SensorRunData {
    pub events: Vec<SensorEvent>,
    pub points: Vec<RawPoint>,
    pub swap_points: Vec<ChannelSwap>,
}

// ---------------------------------------------------------------------------------
// The session.

/// What the session waits on.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum SensorWaiting {
    Acknowledgment {
        statements: Vec<String>,
    },
    Connection {
        text: String,
        reference_input: ChannelRef,
        test_input: ChannelRef,
    },
    Swap {
        text: String,
    },
    Remount {
        text: String,
        mount: usize,
    },
    Review {
        sensitivity_mv_per_g: f64,
        as_found_mv_per_g: Option<f64>,
        expanded_pct: f64,
        verdict: Verdict,
    },
    /// The next step measures: [`SensorSession::run_next`].
    Nothing,
    Finished,
}

/// What a measuring step did.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct SensorProgress {
    pub step: usize,
    pub of: usize,
    pub hz: f64,
    /// The point's ratio as read, uncorrected.
    pub ratio: Ratio,
    pub coherence: f64,
}

/// What the record needs that the session does not know.
#[derive(Debug, Clone)]
pub struct SensorRecordMeta {
    pub record_id: String,
    pub date: Date,
    pub written_at: String,
    pub operator: String,
    pub ambient_c: Option<f64>,
    pub software: String,
    pub shaker: String,
}

/// A point's sensitivity and what it was found from, the mismatch taken out.
struct Found {
    mv_per_g: f64,
    phase_deg: Option<f64>,
    ratio: Ratio,
    /// The ratio's magnitude in each block.
    blocks: Vec<f64>,
    coherence: f64,
}

/// The results, once every point is measured.
#[derive(Debug, Clone)]
struct Computed {
    results: Results,
    swap: Option<ChannelSwap>,
    swap_points: Vec<ChannelSwap>,
}

/// A walk through a sensor plan.
pub struct SensorSession {
    plan: SensorPlan,
    input: SensorPlanInput,
    rule: DecisionRule,
    cursor: usize,
    acknowledged: Option<Acknowledgment>,
    /// The latest acknowledgment, kept for the run's data.
    acknowledgment: Option<Acknowledgment>,
    connection: Connection,
    mount: usize,
    raw: Vec<RawPoint>,
    events: Vec<SensorEvent>,
    computed: Option<Computed>,
    acceptance: Option<Acceptance>,
    finished: bool,
}

impl SensorSession {
    pub fn new(input: SensorPlanInput) -> Result<SensorSession, String> {
        let plan = sensor_plan(&input)?;
        Ok(SensorSession {
            plan,
            input,
            rule: DecisionRule::default(),
            cursor: 0,
            acknowledged: None,
            acknowledgment: None,
            connection: Connection::Direct,
            mount: 0,
            raw: Vec::new(),
            events: Vec::new(),
            computed: None,
            acceptance: None,
            finished: false,
        })
    }

    pub fn plan(&self) -> &SensorPlan {
        &self.plan
    }

    pub fn cursor(&self) -> usize {
        self.cursor
    }

    pub fn acknowledged(&self) -> bool {
        self.acknowledged.is_some()
    }

    /// The acknowledgment given last, for the run's data.
    pub fn acknowledgment(&self) -> Option<&Acknowledgment> {
        self.acknowledgment.as_ref()
    }

    /// The results, once every point is measured.
    pub fn results(&self) -> Option<&Results> {
        self.computed.as_ref().map(|c| &c.results)
    }

    /// The timeline, the raw points and the swap's observations.
    pub fn run_data(&self) -> SensorRunData {
        SensorRunData {
            events: self.events.clone(),
            points: self.raw.clone(),
            swap_points: self
                .computed
                .as_ref()
                .map(|c| c.swap_points.clone())
                .unwrap_or_default(),
        }
    }

    fn current(&self) -> Option<&SensorStep> {
        self.plan.steps.get(self.cursor)
    }

    /// What the session waits on now.
    pub fn waiting(&self) -> SensorWaiting {
        if self.finished {
            return SensorWaiting::Finished;
        }
        match self.current() {
            None => SensorWaiting::Finished,
            Some(SensorStep::Acknowledge) => SensorWaiting::Acknowledgment {
                statements: SENSOR_ACKNOWLEDGMENT
                    .iter()
                    .map(|s| (*s).to_owned())
                    .collect(),
            },
            Some(SensorStep::Connect {
                text,
                reference_input,
                test_input,
            }) => SensorWaiting::Connection {
                text: text.clone(),
                reference_input: reference_input.clone(),
                test_input: test_input.clone(),
            },
            Some(SensorStep::SwapCables { text }) => SensorWaiting::Swap { text: text.clone() },
            Some(SensorStep::Remount { text, mount }) => SensorWaiting::Remount {
                text: text.clone(),
                mount: *mount,
            },
            Some(SensorStep::Review) => {
                let p = &self
                    .computed
                    .as_ref()
                    .expect("computed before the review")
                    .results
                    .reference_point;
                SensorWaiting::Review {
                    sensitivity_mv_per_g: p.sensitivity_mv_per_g,
                    as_found_mv_per_g: self.input.test.channel_mv_per_g,
                    expanded_pct: p.result.expanded_pct,
                    verdict: p.result.verdict,
                }
            }
            Some(SensorStep::Measure(_)) => SensorWaiting::Nothing,
        }
    }

    pub fn waiting_name(&self) -> &'static str {
        match self.waiting() {
            SensorWaiting::Acknowledgment { .. } => "the acknowledgment",
            SensorWaiting::Connection { .. } => "a connection",
            SensorWaiting::Swap { .. } => "the channel swap",
            SensorWaiting::Remount { .. } => "a remount",
            SensorWaiting::Review { .. } => "a review of the sensitivity",
            SensorWaiting::Nothing => "a measurement",
            SensorWaiting::Finished => "its end",
        }
    }

    fn refuse_unless(&self, want: &str, ok: bool) -> Result<(), String> {
        if ok {
            Ok(())
        } else {
            Err(format!(
                "the procedure is not waiting on {want}; it is at {}",
                self.waiting_name()
            ))
        }
    }

    fn event(&mut self, at: &str, event: SensorEventKind) {
        self.events.push(SensorEvent {
            step: self.cursor,
            at: at.to_owned(),
            event,
        });
    }

    /// A person confirms the three statements. The agent seat cannot.
    pub fn acknowledge(
        &mut self,
        seat: Seat,
        by: &str,
        at: &str,
        statements: &[String],
    ) -> Result<(), String> {
        self.refuse_unless(
            "the acknowledgment",
            matches!(self.current(), Some(SensorStep::Acknowledge)),
        )?;
        if seat != Seat::Person {
            return Err(
                "the acknowledgment is given by a person at the station; the agent seat cannot \
                 give it"
                    .into(),
            );
        }
        if statements.len() != SENSOR_ACKNOWLEDGMENT.len()
            || statements
                .iter()
                .zip(SENSOR_ACKNOWLEDGMENT)
                .any(|(a, b)| a != b)
        {
            return Err(format!(
                "the acknowledgment confirms the three statements, word for word: \"{}\"",
                SENSOR_ACKNOWLEDGMENT.join("\", \"")
            ));
        }
        if by.trim().is_empty() {
            return Err("the acknowledgment names the person who gives it".into());
        }
        let a = Acknowledgment {
            by: by.to_owned(),
            at: at.to_owned(),
            statements: statements.to_vec(),
        };
        self.acknowledged = Some(a.clone());
        self.acknowledgment = Some(a);
        self.event(at, SensorEventKind::Acknowledged { by: by.to_owned() });
        self.cursor += 1;
        Ok(())
    }

    /// The operator has made the connection, the swap or the remount the step
    /// asks for.
    pub fn confirm(&mut self, at: &str) -> Result<(), String> {
        let st = self.input.station.clone();
        match self.current().cloned() {
            Some(SensorStep::Connect { .. }) => {
                self.connection = Connection::Direct;
                self.event(
                    at,
                    SensorEventKind::Connected {
                        reference_input: st.reference_input,
                        test_input: st.test_input,
                    },
                );
            }
            Some(SensorStep::SwapCables { .. }) => {
                self.connection = Connection::Swapped;
                self.event(
                    at,
                    SensorEventKind::ChannelsSwapped {
                        reference_input: st.test_input,
                        test_input: st.reference_input,
                    },
                );
            }
            Some(SensorStep::Remount { mount, .. }) => {
                self.mount = mount;
                self.event(at, SensorEventKind::Remounted { mount });
            }
            _ => return self.refuse_unless("a connection, a swap or a remount", false),
        }
        self.cursor += 1;
        Ok(())
    }

    /// A person accepts the sensitivity found, or does not. The agent seat
    /// cannot review.
    pub fn review(&mut self, seat: Seat, by: &str, at: &str, accept: bool) -> Result<(), String> {
        self.refuse_unless(
            "a review of the sensitivity",
            matches!(self.current(), Some(SensorStep::Review)),
        )?;
        if seat != Seat::Person {
            return Err(
                "a new sensitivity is accepted or declined by a person; the agent seat cannot"
                    .into(),
            );
        }
        if by.trim().is_empty() {
            return Err("the review names the person who gives it".into());
        }
        if accept {
            let s = self
                .computed
                .as_ref()
                .expect("computed before the review")
                .results
                .reference_point
                .sensitivity_mv_per_g;
            self.acceptance = Some(Acceptance {
                as_found_mv_per_g: self.input.test.channel_mv_per_g,
                as_left_mv_per_g: s,
                by: by.to_owned(),
                at: at.to_owned(),
                // Set when the record is written: its date and the interval.
                due_on: None,
            });
        }
        self.event(
            at,
            SensorEventKind::Reviewed {
                by: by.to_owned(),
                accepted: accept,
            },
        );
        self.cursor += 1;
        if self.cursor >= self.plan.steps.len() {
            self.finished = true;
        }
        Ok(())
    }

    /// A stop, an abort or a failure: the drive goes to zero, and the session
    /// needs the acknowledgment again before it drives. The point it was on is
    /// measured again whole; points already measured stand.
    pub fn interrupt(
        &mut self,
        station: &mut dyn ComparisonStation,
        reason: &str,
    ) -> Result<(), String> {
        let zeroed = station.zero();
        if self.finished {
            return zeroed;
        }
        self.event(
            "",
            SensorEventKind::Interrupted {
                reason: reason.to_owned(),
            },
        );
        self.acknowledged = None;
        if !matches!(self.current(), Some(SensorStep::Acknowledge)) {
            self.plan.steps.insert(self.cursor, SensorStep::Acknowledge);
        }
        zeroed
    }

    /// Run the next step if it measures; a step that waits on a person is
    /// refused.
    pub fn run_next(
        &mut self,
        station: &mut dyn ComparisonStation,
    ) -> Result<SensorProgress, String> {
        let point = match self.current() {
            Some(SensorStep::Measure(p)) => *p,
            None => return Err("the procedure has finished".into()),
            Some(_) => {
                return self
                    .refuse_unless("a measurement", false)
                    .map(|_| unreachable!())
            }
        };
        if self.acknowledged.is_none() {
            return Err("nothing is driven before the acknowledgment".into());
        }
        match self.measure(point, station) {
            Ok(raw) => {
                let progress = SensorProgress {
                    step: self.cursor + 1,
                    of: self.plan.steps.len(),
                    hz: point.hz,
                    ratio: raw.ratio,
                    coherence: raw.coherence,
                };
                self.raw.push(raw);
                self.cursor += 1;
                let more = self.plan.steps[self.cursor..]
                    .iter()
                    .any(|s| matches!(s, SensorStep::Measure(_)));
                if !more {
                    if let Err(e) = station.zero() {
                        let _ = self.interrupt(station, &e);
                        return Err(e);
                    }
                    match self.compute() {
                        Ok(c) => self.computed = Some(c),
                        Err(e) => {
                            // The point stands to be measured again once the
                            // cause is put right.
                            self.cursor -= 1;
                            self.raw.pop();
                            return Err(e);
                        }
                    }
                    if self.cursor >= self.plan.steps.len() {
                        self.finished = true;
                    }
                }
                Ok(progress)
            }
            Err(e) => {
                let _ = self.interrupt(station, &e);
                Err(e)
            }
        }
    }

    fn measure(
        &self,
        point: MeasurePoint,
        station: &mut dyn ComparisonStation,
    ) -> Result<RawPoint, String> {
        if point.connection != self.connection || point.mount != self.mount {
            return Err(
                "the connection or the mount is not the one this point is planned in".into(),
            );
        }
        let st = &self.input.station;
        let (ref_in, test_in) = match point.connection {
            Connection::Direct => (st.reference_input.clone(), st.test_input.clone()),
            Connection::Swapped => (st.test_input.clone(), st.reference_input.clone()),
        };
        let s_ref = self.input.reference.at(point.hz)?;
        let peak_v = point.level_g * s_ref.mv_per_g / 1000.0;
        let hold = Hold {
            control: ref_in.clone(),
            hz: point.hz,
            peak_v,
        };
        let n = self.input.options.blocks;
        let tones = station.hold_and_measure(&hold, &[ref_in.clone(), test_in.clone()], n)?;
        if tones.blocks.len() != n || tones.blocks.iter().any(|b| b.len() != 2) {
            return Err(format!(
                "the station gave {} block(s) of tones for {n} asked, on two inputs",
                tones.blocks.len()
            ));
        }
        let blocks: Vec<[Phasor; 2]> = tones.blocks.iter().map(|b| [b[0], b[1]]).collect();
        let (mut cross, mut rr, mut tt) = (Phasor { re: 0.0, im: 0.0 }, 0.0, 0.0);
        let mut level = 0.0;
        for [r, t] in &blocks {
            for p in [r, t] {
                if !(p.re.is_finite() && p.im.is_finite()) {
                    return Err("the station gave a tone that is not a number".into());
                }
            }
            // t × conj(r)
            cross.re += t.re * r.re + t.im * r.im;
            cross.im += t.im * r.re - t.re * r.im;
            rr += r.re * r.re + r.im * r.im;
            tt += t.re * t.re + t.im * t.im;
            level += r.magnitude();
        }
        level /= n as f64;
        if !(level.is_finite() && ((level / peak_v) - 1.0).abs() <= LEVEL_TOLERANCE) {
            return Err(format!(
                "the level was not held: the reference read {level:.6} V at {} Hz, and \
                 {peak_v:.6} V was asked",
                point.hz
            ));
        }
        let ratio = Ratio::of(cross, Phasor { re: rr, im: 0.0 })?;
        let coherence = if rr > 0.0 && tt > 0.0 {
            (cross.re * cross.re + cross.im * cross.im) / (rr * tt)
        } else {
            0.0
        };
        Ok(RawPoint {
            point,
            reference_input: ref_in,
            test_input: test_in,
            peak_v,
            drive_v: tones.drive_v,
            blocks,
            ratio,
            coherence,
        })
    }

    fn find(&self, role: &[PointRole], hz: f64, connection: Connection) -> Option<&RawPoint> {
        self.raw.iter().rev().find(|r| {
            role.contains(&r.point.role)
                && same_hz(r.point.hz, hz)
                && r.point.connection == connection
                && r.point.mount == 0
        })
    }

    /// Everything from the raw points.
    fn compute(&self) -> Result<Computed, String> {
        let inp = &self.input;
        let s = &inp.settings;
        let f0 = s.reference_hz;
        let first = [PointRole::Reference, PointRole::Response];
        // The swap's observations, in rising frequency.
        let mut swaps: Vec<(f64, Swap, &RawPoint, &RawPoint)> = Vec::new();
        for &f in &self.plan.swap_hz {
            let r1 = self
                .find(&first, f, Connection::Direct)
                .ok_or_else(|| format!("the point at {f} Hz was not measured before the swap"))?;
            let r2 = self
                .find(&first, f, Connection::Swapped)
                .ok_or_else(|| format!("the point at {f} Hz was not measured after the swap"))?;
            swaps.push((f, swap(r1.ratio, r2.ratio)?, r1, r2));
        }
        let swap_points: Vec<ChannelSwap> = swaps
            .iter()
            .map(|(f, w, ..)| ChannelSwap {
                hz: *f,
                channel_gain_ratio: w.channel_gain_ratio,
                channel_phase_deg: w.channel_phase_deg,
                residual_pct: 0.0,
            })
            .collect();
        let residual_pct = if swaps.len() > 1 {
            let dev: Vec<f64> = {
                let g: Vec<f64> = swaps.iter().map(|w| w.1.channel_gain_ratio).collect();
                let mean = g.iter().sum::<f64>() / g.len() as f64;
                g.iter().map(|x| (x / mean - 1.0) * 100.0).collect()
            };
            let n = dev.len() as f64;
            let sd = (dev.iter().map(|d| d * d).sum::<f64>() / (n - 1.0)).sqrt();
            // A rectangular half-width whose standard uncertainty is the spread.
            sd * 3f64.sqrt()
        } else {
            s.swap_residual_pct.unwrap_or(0.0)
        };
        // The mismatch at any frequency: linear in frequency between swap
        // points, held beyond them.
        let mismatch = |hz: f64| -> Option<(f64, f64)> {
            let at = |i: usize| (swaps[i].1.channel_gain_ratio, swaps[i].1.channel_phase_deg);
            if swaps.is_empty() {
                return None;
            }
            if hz <= swaps[0].0 {
                return Some(at(0));
            }
            let last = swaps.len() - 1;
            if hz >= swaps[last].0 {
                return Some(at(last));
            }
            let i = swaps
                .windows(2)
                .position(|w| w[0].0 <= hz && hz <= w[1].0)?;
            let t = (hz - swaps[i].0) / (swaps[i + 1].0 - swaps[i].0);
            let (a, b) = (at(i), at(i + 1));
            Some((a.0 + t * (b.0 - a.0), a.1 + t * wrap_deg(b.1 - a.1)))
        };
        // A raw point's ratio and block magnitudes with the mismatch taken out.
        let corrected = |r: &RawPoint| -> Result<(Ratio, Vec<f64>, f64), String> {
            let block_mag = |b: &[Phasor; 2]| b[1].magnitude() / b[0].magnitude();
            if r.point.connection == Connection::Direct && r.point.mount == 0 {
                if let Some((_, w, r1, r2)) = swaps
                    .iter()
                    .find(|w| same_hz(w.0, r.point.hz) && w.2.point.role == r.point.role)
                {
                    let blocks = r1
                        .blocks
                        .iter()
                        .zip(&r2.blocks)
                        .map(|(a, b)| (block_mag(a) * block_mag(b)).sqrt())
                        .collect();
                    return Ok((w.ratio, blocks, r1.coherence.min(r2.coherence)));
                }
            }
            let blocks: Vec<f64> = r.blocks.iter().map(block_mag).collect();
            Ok(match mismatch(r.point.hz) {
                None => (r.ratio, blocks, r.coherence),
                Some((g, ph)) => {
                    let (k, sign) = match r.point.connection {
                        Connection::Direct => (1.0 / g, -1.0),
                        Connection::Swapped => (g, 1.0),
                    };
                    (
                        Ratio {
                            magnitude: r.ratio.magnitude * k,
                            phase_deg: wrap_deg(r.ratio.phase_deg + sign * ph),
                        },
                        blocks.iter().map(|b| b * k).collect(),
                        r.coherence,
                    )
                }
            })
        };
        let channel = if inp.options.channel_swap {
            ChannelMatch::Swap { residual_pct }
        } else {
            let r = inp
                .station
                .station_record
                .as_ref()
                .expect("the plan refuses neither");
            ChannelMatch::Station {
                record_id: r.record.record_id.clone(),
                gain_db: r.gain_match_db,
            }
        };
        let budget = inp.budget(channel).expect("checked by the plan");
        let sens = |r: &RawPoint| -> Result<Found, String> {
            let (ratio, blocks, coherence) = corrected(r)?;
            let at = inp.reference.at(r.point.hz)?;
            let (mv_per_g, phase_deg) = sensitivity(at.mv_per_g, at.phase_deg, ratio);
            Ok(Found {
                mv_per_g,
                phase_deg,
                ratio,
                blocks,
                coherence,
            })
        };
        let reference_raw = self
            .find(&[PointRole::Reference], f0, Connection::Direct)
            .ok_or("the reference point was not measured")?;
        let s0 = sens(reference_raw)?.mv_per_g;
        let mut remounts = Vec::new();
        if inp.options.remounts > 0 {
            remounts.push(s0);
            for m in 1..=inp.options.remounts {
                let r = self
                    .raw
                    .iter()
                    .rev()
                    .find(|r| r.point.role == PointRole::Remount && r.point.mount == m)
                    .ok_or_else(|| format!("mount {} was not measured", m + 1))?;
                remounts.push(sens(r)?.mv_per_g);
            }
        }
        let (expected, tol0) = inp.expected().expect("checked by the plan");
        let frequency_point =
            |r: &RawPoint, at_reference: bool| -> Result<FrequencyPoint, String> {
                let Found {
                    mv_per_g: sv,
                    phase_deg: ph,
                    ratio,
                    blocks,
                    coherence: coh,
                } = sens(r)?;
                let terms = budget.terms(r.point.hz, &blocks, &remounts)?;
                let (dev_pct, dev_db) = deviation(sv, s0);
                let (error, tol) = if at_reference {
                    ((sv / expected - 1.0) * 100.0, tol0.clone())
                } else {
                    (
                        dev_pct,
                        inp.test
                            .spec
                            .as_ref()
                            .and_then(|sp| sp.response_tolerance(r.point.hz)),
                    )
                };
                Ok(FrequencyPoint {
                    hz: r.point.hz,
                    level_g: r.point.level_g,
                    ratio: ratio.magnitude,
                    ratio_phase_deg: ratio.phase_deg,
                    reference_mv_per_g: inp.reference.at(r.point.hz)?.mv_per_g,
                    sensitivity_mv_per_g: sv,
                    phase_deg: ph,
                    deviation_pct: dev_pct,
                    deviation_db: dev_db,
                    coherence: Some(coh),
                    distortion_pct: None,
                    result: judge_point(error, tol, terms, &self.rule)?,
                })
            };
        let reference_point = frequency_point(reference_raw, true)?;
        let mut response = Vec::new();
        let mut response_hz: Vec<f64> = self
            .plan
            .steps
            .iter()
            .filter_map(|s| match s {
                SensorStep::Measure(p) if p.role == PointRole::Response => Some(p.hz),
                _ => None,
            })
            .collect();
        response_hz.sort_by(f64::total_cmp);
        response_hz.dedup_by(|a, b| same_hz(*a, *b));
        for f in response_hz {
            let r = self
                .find(&[PointRole::Response], f, Connection::Direct)
                .ok_or_else(|| format!("the point at {f} Hz was not measured"))?;
            response.push(frequency_point(r, false)?);
        }
        let lin = if inp.mode == SensorMode::Linearity {
            let mut levels = Vec::new();
            for l in &s.linearity_levels_g {
                let r = self
                    .raw
                    .iter()
                    .rev()
                    .find(|r| {
                        r.point.role == PointRole::Linearity
                            && (r.point.level_g - l).abs() <= 1e-12 * l
                    })
                    .ok_or_else(|| format!("the level {l} g was not measured"))?;
                levels.push(Level {
                    level_g: *l,
                    sensitivity_mv_per_g: sens(r)?.mv_per_g,
                });
            }
            let values: Vec<f64> = levels.iter().map(|l| l.sensitivity_mv_per_g).collect();
            let (mean, worst) = linearity(&values)?;
            Some(Linearity {
                hz: f0,
                levels,
                mean_mv_per_g: mean,
                max_deviation_pct: worst,
            })
        } else {
            None
        };
        let swap = swaps
            .iter()
            .find(|w| same_hz(w.0, f0))
            .map(|w| ChannelSwap {
                hz: f0,
                channel_gain_ratio: w.1.channel_gain_ratio,
                channel_phase_deg: w.1.channel_phase_deg,
                residual_pct,
            });
        Ok(Computed {
            results: Results {
                nominal_mv_per_g: inp.test.spec.as_ref().map(|sp| sp.nominal_mv_per_g),
                reference_point,
                response,
                linearity: lin,
            },
            swap,
            swap_points,
        })
    }

    /// The results as a record. Its kind follows the reference's class.
    pub fn record(&self, meta: SensorRecordMeta) -> Result<SensorRecord, String> {
        if !self.finished {
            return Err(format!(
                "the procedure has not finished; it waits on {}",
                self.waiting_name()
            ));
        }
        let c = self.computed.as_ref().expect("computed when finished");
        let inp = &self.input;
        let mut sensor = inp.test.sensor.clone();
        if sensor.spec.is_none() {
            sensor.spec = inp.test.spec.as_ref().map(|s| s.model.clone());
        }
        let class = inp.reference.reference_class;
        let mut statements = vec![match class {
            ReferenceClass::ReferenceStandard => {
                "A calibration by comparison with a reference standard.".to_owned()
            }
            ReferenceClass::CalibratedGauge => {
                "A check against a gauge with a calibration card, not a reference standard."
                    .to_owned()
            }
            ReferenceClass::Working => format!(
                "A check against a working reference whose sensitivity came from record {}.",
                inp.reference.source_record.as_deref().unwrap_or("")
            ),
        }];
        statements.push("Traceable through the reference accelerometer named.".into());
        if let Some(gap) = inp.reference.traceability_gap(meta.date) {
            statements.push(format!("Not traceable as written: {gap}."));
        }
        statements.push(
            "Not an accredited certificate unless issued by an accredited laboratory.".into(),
        );
        if inp.options.channel_swap {
            statements.push(if self.plan.swap_hz.len() > 1 {
                format!(
                    "The channels were swapped at {} frequencies; the swap's residual is the \
                     spread of the channel mismatch observed there.",
                    self.plan.swap_hz.len()
                )
            } else {
                "The channels were swapped at the reference frequency; the swap's residual was \
                 entered by the operator."
                    .into()
            });
        }
        if inp.options.remounts > 0 {
            statements.push(format!(
                "The test sensor was mounted {} times; the sensitivity reported is the first \
                 mount's.",
                inp.options.remounts + 1
            ));
        }
        let r = SensorRecord {
            format: SENSOR_RECORD_FORMAT.into(),
            record_id: meta.record_id,
            kind: class.kind(),
            procedure: Procedure {
                name: match inp.mode {
                    SensorMode::SensorCheck => "accelerometer sensor check",
                    SensorMode::Comparison => "accelerometer comparison",
                    SensorMode::Linearity => "accelerometer linearity",
                }
                .into(),
                version: "1".into(),
                software: meta.software,
            },
            date: meta.date,
            written_at: meta.written_at,
            operator: meta.operator,
            ambient_c: meta.ambient_c,
            sensor,
            mounting: inp.mounting.clone(),
            reference: inp.reference.clone(),
            station_record: inp
                .station
                .station_record
                .as_ref()
                .map(|s| s.record.clone()),
            channel_swap: c.swap.clone(),
            shaker: meta.shaker,
            decision_rule: self.rule,
            results: c.results.clone(),
            acceptance: self.acceptance.clone().map(|mut a| {
                a.due_on = Some(
                    meta.date
                        .add_days(i64::from(self.input.settings.interval_days)),
                );
                a
            }),
            statements,
        };
        r.check()?;
        Ok(r)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_third_octaves_from_10_hz_to_2_khz_are_the_preferred_ones() {
        let v = third_octaves(10.0, 2000.0);
        assert_eq!(
            v,
            [
                10.0, 12.5, 16.0, 20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0,
                200.0, 250.0, 315.0, 400.0, 500.0, 630.0, 800.0, 1000.0, 1250.0, 1600.0, 2000.0
            ]
        );
        assert_eq!(third_octaves(100.0, 100.0), [100.0]);
    }
}
