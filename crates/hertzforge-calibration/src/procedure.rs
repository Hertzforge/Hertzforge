//! The calibration procedure: a plan of steps, and a session that walks it over a
//! station and a reference meter it is handed.
//!
//! Nothing here touches hardware. The session drives the station and reads the
//! meter only through [`StationIo`] and [`MeterIo`]; the control service gives it
//! the real station and the instrument bank's meter, and the tests give it a
//! simulated pair with a known error.
//!
//! The order (proposal section 4.2, the DC and 1 kHz parts):
//!
//! 1. **Acknowledgment** (Calibrate and Verify): two statements a person confirms
//!    before anything is driven. The session drives nothing until it has them, and
//!    needs them again after any stop, abort or failure.
//! 2. **Outputs, one at a time**, the meter alone on the output and every other
//!    output at 0 V: DC at ±90 %, ±50 %, ±10 % and 0 of the range, and a 1 kHz sine at
//!    two levels on the meter's AC volts as verification. In Calibrate mode a gain and
//!    offset is then proposed where an as-found error passes a quarter of its
//!    tolerance; the operator accepts or declines it, and the DC points are measured
//!    again as left.
//! 3. **Inputs, in groups** that one calibrated output can feed (from the output's
//!    rated current and the inputs' impedance): the output and the meter on the same
//!    node, DC at ±80 %, ±40 % and 0 of the input range, the station averaging each
//!    input over the window the meter reads in. An input that only takes AC is
//!    measured with a 1 kHz sine instead, gain only, with its lower TUR stated. Then
//!    the same proposal, acceptance and as left.
//!
//! Quick check is the same walk at no more than 1.0 V peak, with no acknowledgment,
//! no AC, no corrections and no record: its points are indications against the
//! station as it is.
//!
//! The station's corrections are applied here, in arithmetic, never by the station:
//! the session commands and reads raw volts, so the as-found is what the station
//! does with the corrections in force, and a new correction is fitted to raw values.

use crate::correction::{fit, Bounds, Correction};
use crate::date::Date;
use crate::record::{
    Acknowledgment, ChannelCorrection, ChannelRef, Direction, Kind, Measurement, Point, Procedure,
    Quantity, Record, Reference, Station, RECORD_FORMAT,
};
use crate::spec::{Coupling, Function, Role, Spec, SpecLine, SPEC_FORMAT};
use crate::uncertainty::{judge, DecisionRule, Term, Tolerance, Verdict};
use serde::{Deserialize, Serialize};

/// The two statements a person confirms before a calibration drives anything,
/// word for word.
pub const ACKNOWLEDGMENT: [&str; 2] = [
    "Calibration is about to start.",
    "The drive outputs are disconnected from the amplifier.",
];

/// The highest level Quick check drives, in volts peak.
pub const QUICK_LIMIT_V: f64 = 1.0;
/// The AC verification frequency.
pub const AC_HZ: f64 = 1000.0;
/// A correction is proposed where an as-found error passes this share of its
/// tolerance (decision 5's default).
pub const PROPOSE_SHARE: f64 = 0.25;

/// What the procedure is run for.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    /// As found, corrections on acceptance, as left; writes a calibration record.
    Calibrate,
    /// As found only; writes a verification record and changes nothing.
    Verify,
    /// At most 1.0 V, no acknowledgment, no record: indications only.
    QuickCheck,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Mode::Calibrate => "calibrate",
            Mode::Verify => "verify",
            Mode::QuickCheck => "quick_check",
        }
    }

    pub fn needs_acknowledgment(self) -> bool {
        self != Mode::QuickCheck
    }
}

/// A channel as the planner sees it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlanChannel {
    pub channel: ChannelRef,
    /// The device's model, which names its specification.
    pub product: String,
    /// The configured range, a positive full scale in volts.
    pub range_v: f64,
    /// An input's coupling: `ac` for an input that takes no DC (an IEPE front end).
    pub coupling: Option<Coupling>,
}

/// What a plan is made from.
#[derive(Debug, Clone, PartialEq)]
pub struct PlanInput {
    pub mode: Mode,
    pub outputs: Vec<PlanChannel>,
    pub inputs: Vec<PlanChannel>,
    /// The device specifications (the built-in ones and the station's own).
    pub specs: Vec<Spec>,
    /// The reference meter's specification. Calibrate and Verify need it.
    pub meter_spec: Option<Spec>,
    /// The output that feeds the inputs; the first output when `None`.
    pub source: Option<ChannelRef>,
    /// The station's sample rate, Hz, kept with each correction.
    pub rate_hz: Option<f64>,
}

/// What the station drives on one output while every other output is at 0 V.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Drive {
    Dc { volts: f64 },
    Sine { peak_v: f64, hz: f64 },
}

impl Drive {
    pub fn peak(&self) -> f64 {
        match *self {
            Drive::Dc { volts } => volts.abs(),
            Drive::Sine { peak_v, .. } => peak_v.abs(),
        }
    }
}

/// Before correction or after.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Pass {
    AsFound,
    AsLeft,
}

/// One level: the source output driven, the meter read, and the channels judged.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Level {
    pub pass: Pass,
    pub source: ChannelRef,
    pub quantity: Quantity,
    /// What the node should be: volts for DC, volts rms for AC.
    pub nominal: f64,
    pub hz: Option<f64>,
    /// The channels judged at this level: the source itself, or the inputs on it.
    pub targets: Vec<ChannelRef>,
    /// The range they are on, volts.
    pub range_v: f64,
}

/// A step of the plan.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Step {
    /// A person confirms [`ACKNOWLEDGMENT`]. Nothing is driven before it.
    Acknowledge,
    /// The operator gives the limits of a device that has no specification file.
    EnterLimits {
        product: String,
    },
    /// The operator connects the meter and the channels, then confirms.
    Connect {
        text: String,
        outputs: Vec<ChannelRef>,
        inputs: Vec<ChannelRef>,
    },
    Measure(Level),
    /// Corrections proposed for these channels; the operator accepts or declines.
    Review {
        channels: Vec<ChannelRef>,
        range_v: f64,
    },
}

impl Step {
    /// Whether the step waits on a person (or an agent) before the session goes on.
    pub fn blocks(&self) -> bool {
        !matches!(self, Step::Measure(_))
    }
}

/// The steps, and what a person needs to know before starting.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Plan {
    pub mode: Mode,
    pub steps: Vec<Step>,
    /// Products with no specification file: their limits are entered first.
    pub missing_specs: Vec<String>,
    /// Plain statements about the plan (an input calibrated at AC only, a fan-out).
    pub notes: Vec<String>,
}

/// How long the station waits after setting a level, and how long it reads.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Timing {
    pub settle_s: f64,
    pub window_s: f64,
    /// Meter readings per level.
    pub readings: usize,
}

impl Default for Timing {
    fn default() -> Self {
        Timing {
            settle_s: 0.5,
            window_s: 1.0,
            readings: 5,
        }
    }
}

fn fractions_out(mode: Mode) -> &'static [f64] {
    match mode {
        Mode::QuickCheck => &[-1.0, 0.0, 1.0],
        _ => &[-0.9, -0.5, -0.1, 0.0, 0.1, 0.5, 0.9],
    }
}

fn fractions_in(mode: Mode) -> &'static [f64] {
    match mode {
        Mode::QuickCheck => &[-1.0, 0.0, 1.0],
        _ => &[-0.8, -0.4, 0.0, 0.4, 0.8],
    }
}

/// The DC level at `fraction` of `range`, held to Quick check's limit.
fn dc_level(mode: Mode, fraction: f64, range: f64) -> f64 {
    match mode {
        Mode::QuickCheck => fraction * QUICK_LIMIT_V.min(0.9 * range),
        _ => fraction * range,
    }
}

/// The spec for a product, by model.
/// A device's specification for the channel's direction. One device can have both an output
/// and an input file; limits an operator entered cover the whole device, so a lone file of
/// the other role still answers.
fn spec_for<'a>(specs: &'a [Spec], product: &str, direction: Direction) -> Option<&'a Spec> {
    let role = match direction {
        Direction::Output => Role::Output,
        Direction::Input => Role::Input,
    };
    let of_model = || specs.iter().filter(|s| s.model == product);
    of_model()
        .find(|s| s.role == role)
        .or_else(|| of_model().next())
}

/// Builds the plan.
pub fn plan(input: &PlanInput) -> Result<Plan, String> {
    let mode = input.mode;
    if input.outputs.is_empty() {
        return Err(
            "a station calibration needs at least one output: the inputs are fed by a \
                    calibrated output"
                .into(),
        );
    }
    for c in input.outputs.iter().chain(&input.inputs) {
        if !(c.range_v.is_finite() && c.range_v > 0.0) {
            return Err(format!(
                "{}/{} has no range to calibrate",
                c.channel.device_id, c.channel.channel
            ));
        }
    }
    if mode != Mode::QuickCheck && input.meter_spec.is_none() {
        return Err(
            "a calibration or verification needs the reference meter's specification \
                    file, for its uncertainty; give it in the meter's reference block"
                .into(),
        );
    }
    let mut steps = Vec::new();
    let mut notes = Vec::new();
    let mut missing: Vec<String> = Vec::new();
    for c in input.outputs.iter().chain(&input.inputs) {
        if spec_for(&input.specs, &c.product, c.channel.direction).is_none()
            && !missing.contains(&c.product)
        {
            missing.push(c.product.clone());
        }
    }
    if mode != Mode::QuickCheck {
        for p in &missing {
            steps.push(Step::EnterLimits { product: p.clone() });
        }
    }
    if mode.needs_acknowledgment() {
        steps.push(Step::Acknowledge);
    }
    let name = |c: &ChannelRef| format!("{}/{}", c.device_id, c.channel);
    // Outputs, one at a time.
    for o in &input.outputs {
        steps.push(Step::Connect {
            text: format!(
                "Connect the meter's voltage input to output {}, with nothing else on it. Every \
                 other output stays at 0 V.",
                name(&o.channel)
            ),
            outputs: vec![o.channel.clone()],
            inputs: vec![],
        });
        let dc = |pass: Pass, f: f64| {
            Step::Measure(Level {
                pass,
                source: o.channel.clone(),
                quantity: Quantity::DcVoltage,
                nominal: dc_level(mode, f, o.range_v),
                hz: None,
                targets: vec![o.channel.clone()],
                range_v: o.range_v,
            })
        };
        let ac = |pass: Pass, f: f64| {
            Step::Measure(Level {
                pass,
                source: o.channel.clone(),
                quantity: Quantity::AcVoltage,
                nominal: f * o.range_v / std::f64::consts::SQRT_2,
                hz: Some(AC_HZ),
                targets: vec![o.channel.clone()],
                range_v: o.range_v,
            })
        };
        let pass_of = |pass: Pass| {
            let mut v: Vec<Step> = fractions_out(mode).iter().map(|&f| dc(pass, f)).collect();
            if mode != Mode::QuickCheck {
                v.extend([0.3, 0.6].iter().map(|&f| ac(pass, f)));
            }
            v
        };
        steps.extend(pass_of(Pass::AsFound));
        if mode == Mode::Calibrate {
            steps.push(Step::Review {
                channels: vec![o.channel.clone()],
                range_v: o.range_v,
            });
            // Every as-found point is measured again as left, AC with DC: a
            // correction set from the DC points is shown to hold at 1 kHz too.
            steps.extend(pass_of(Pass::AsLeft));
        }
    }
    // Inputs, in groups one output can feed.
    if !input.inputs.is_empty() {
        let source = match &input.source {
            Some(s) => input
                .outputs
                .iter()
                .find(|o| &o.channel == s)
                .ok_or_else(|| format!("the source {} is not one of the outputs", name(s)))?,
            None => &input.outputs[0],
        };
        let out_spec = spec_for(&input.specs, &source.product, Direction::Output);
        let mut by_kind: Vec<(f64, bool, Vec<&PlanChannel>)> = Vec::new();
        for i in &input.inputs {
            // A quick check looks at each input once, on its largest range.
            let larger = |o: &PlanChannel| o.channel == i.channel && o.range_v > i.range_v;
            if mode == Mode::QuickCheck && input.inputs.iter().any(larger) {
                continue;
            }
            let ac = i.coupling == Some(Coupling::Ac);
            match by_kind
                .iter_mut()
                .find(|(r, a, _)| (*r - i.range_v).abs() < 1e-9 && *a == ac)
            {
                Some(g) => g.2.push(i),
                None => by_kind.push((i.range_v, ac, vec![i])),
            }
        }
        let mut connected: Vec<ChannelRef> = Vec::new();
        for (range, ac, members) in by_kind {
            // The highest node level this group sees, held to the source's range.
            let top = (0.8 * range).min(0.95 * source.range_v);
            let fan = fan_out(out_spec, &input.specs, &members, top);
            if fan < members.len() {
                notes.push(format!(
                    "the {range} V inputs are taken {fan} at a time: the source output's rated \
                     current feeds no more at {top} V"
                ));
            }
            for group in members.chunks(fan.max(1)) {
                let targets: Vec<ChannelRef> = group.iter().map(|c| c.channel.clone()).collect();
                let names: Vec<String> = targets.iter().map(name).collect();
                // The same inputs on another range keep the connection they have.
                let connect = Step::Connect {
                    text: format!(
                        "Connect output {} to input{} {} and to the meter's voltage input, all on \
                         one node.{}",
                        name(&source.channel),
                        if names.len() > 1 { "s" } else { "" },
                        names.join(", "),
                        if ac {
                            " These inputs take no DC: they are measured with a 1 kHz sine."
                        } else {
                            " The inputs are DC coupled, with no excitation current."
                        }
                    ),
                    outputs: vec![source.channel.clone()],
                    inputs: targets.clone(),
                };
                if connected != targets {
                    steps.push(connect);
                    connected.clone_from(&targets);
                }
                let levels: Vec<(Quantity, f64, Option<f64>)> = if ac {
                    if mode == Mode::QuickCheck {
                        continue;
                    }
                    [0.4, 0.8]
                        .iter()
                        .map(|f| {
                            (
                                Quantity::AcVoltage,
                                (f * range).min(0.95 * source.range_v) / std::f64::consts::SQRT_2,
                                Some(AC_HZ),
                            )
                        })
                        .collect()
                } else {
                    fractions_in(mode)
                        .iter()
                        .map(|&f| {
                            let v = dc_level(mode, f, range);
                            (Quantity::DcVoltage, v.clamp(-top, top), None)
                        })
                        .collect()
                };
                let measure = |pass: Pass| {
                    levels
                        .iter()
                        .map(|&(quantity, nominal, hz)| {
                            Step::Measure(Level {
                                pass,
                                source: source.channel.clone(),
                                quantity,
                                nominal,
                                hz,
                                targets: targets.clone(),
                                range_v: range,
                            })
                        })
                        .collect::<Vec<_>>()
                };
                steps.extend(measure(Pass::AsFound));
                if mode == Mode::Calibrate {
                    steps.push(Step::Review {
                        channels: targets.clone(),
                        range_v: range,
                    });
                    steps.extend(measure(Pass::AsLeft));
                }
            }
            if ac {
                notes.push(format!(
                    "the {range} V AC-coupled inputs are calibrated for gain only, at 1 kHz, where \
                     the meter's AC accuracy gives a lower TUR than DC; their results say so"
                ));
            }
        }
    }
    Ok(Plan {
        mode,
        steps,
        missing_specs: missing,
        notes,
    })
}

/// How many inputs one output feeds at `volts`: all of them, unless the output's
/// rated current and the inputs' impedance say fewer.
fn fan_out(out_spec: Option<&Spec>, specs: &[Spec], inputs: &[&PlanChannel], volts: f64) -> usize {
    let current = out_spec.and_then(|s| s.output_current_a);
    let z = inputs
        .iter()
        .filter_map(|i| {
            spec_for(specs, &i.product, Direction::Input).and_then(|s| s.input_impedance_ohm)
        })
        .min_by(|a, b| a.total_cmp(b));
    match (current, z) {
        (Some(a), Some(z)) if volts > 0.0 => ((a * z / volts).floor() as usize).max(1),
        _ => inputs.len(),
    }
}

// ---------------------------------------------------------------------------------
// The station and the meter, as the session sees them.

/// What the station measured on one input over the window.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct InputStats {
    /// The mean, in raw volts.
    pub mean: f64,
    /// The RMS about the mean, in raw volts.
    pub rms_ac: f64,
    /// The means of the window's blocks, for the spread of the mean.
    pub block_means: Vec<f64>,
    /// The AC RMS of the window's blocks.
    pub block_rms: Vec<f64>,
}

/// The station, in raw volts: no correction applied.
pub trait StationIo {
    /// The range each input is on for the levels that follow. A station that has to
    /// close to change one does so here, at 0 V.
    fn set_ranges(&mut self, _ranges: &[(ChannelRef, f64)]) -> Result<(), String> {
        Ok(())
    }
    /// Drive `drive` on `output` and 0 V on every other output, then wait
    /// `settle_s`.
    fn drive(&mut self, output: &ChannelRef, drive: Drive, settle_s: f64) -> Result<(), String>;
    /// Every output to 0 V.
    fn zero(&mut self) -> Result<(), String>;
    /// Average `inputs` over `window_s`.
    fn read_inputs(
        &mut self,
        inputs: &[ChannelRef],
        window_s: f64,
    ) -> Result<Vec<InputStats>, String>;
}

/// The reference meter.
pub trait MeterIo {
    /// Set the function and range (`None`: autorange).
    fn configure(&mut self, function: Function, range: Option<f64>) -> Result<(), String>;
    fn read(&mut self) -> Result<f64, String>;
}

/// Readings have settled when they stand together within the meter's accuracy, this share
/// of the level or this many volts, whichever is most.
const SETTLED_SHARE: f64 = 0.0005;
const SETTLED_V: f64 = 0.001;
/// The most readings waited for before a level is given up.
const SETTLING_READINGS: usize = 40;

/// `want` readings in a row within `limit` of one another. A meter that has just changed
/// from DC to AC reads its old level for a while.
fn settled(meter: &mut dyn MeterIo, want: usize, limit: f64) -> Result<Vec<f64>, String> {
    let spread = |v: &[f64]| {
        let (lo, hi) = v
            .iter()
            .fold((f64::INFINITY, f64::NEG_INFINITY), |(l, h), x| {
                (l.min(*x), h.max(*x))
            });
        hi - lo
    };
    let mut all: Vec<f64> = Vec::new();
    while all.len() < want + SETTLING_READINGS {
        all.push(meter.read()?);
        let last = &all[all.len().saturating_sub(want)..];
        if last.len() == want && spread(last) <= limit {
            return Ok(last.to_vec());
        }
    }
    let last = &all[all.len() - want..];
    Err(format!(
        "the reference meter did not settle: its last {want} readings spread {:.4} V, more than \
         {limit:.4} V; check its connection and the level",
        spread(last)
    ))
}

// ---------------------------------------------------------------------------------
// The session.

/// What the session waits on.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Waiting {
    Acknowledgment {
        statements: Vec<String>,
    },
    Limits {
        product: String,
    },
    Connection {
        text: String,
        outputs: Vec<ChannelRef>,
        inputs: Vec<ChannelRef>,
    },
    Review {
        proposals: Vec<Proposal>,
    },
    /// The next step measures: [`Session::run_next`].
    Nothing,
    Finished,
}

/// A correction proposed for a channel, with why.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Proposal {
    pub channel: ChannelRef,
    pub range_v: f64,
    pub coupling: Option<Coupling>,
    /// `None` when the channel is not corrected; `reason` says why.
    pub correction: Option<Correction>,
    pub replaces: Option<Correction>,
    pub reason: String,
}

/// What a measuring step did.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Progress {
    pub step: usize,
    pub of: usize,
    pub points: usize,
}

fn same_channel(a: &ChannelRef, b: &ChannelRef) -> bool {
    a == b
}

/// A correction in force for a channel, range and coupling.
#[derive(Debug, Clone, PartialEq)]
struct InForce {
    channel: ChannelRef,
    range_v: f64,
    coupling: Option<Coupling>,
    correction: Correction,
}

/// One pair for the fit.
#[derive(Debug, Clone)]
struct Raw {
    channel: ChannelRef,
    range_v: f64,
    pass: Pass,
    quantity: Quantity,
    x: f64,
    y: f64,
}

fn same_range(a: f64, b: f64) -> bool {
    (a - b).abs() < 1e-9
}

/// A walk through a plan.
pub struct Session {
    plan: Plan,
    input: PlanInput,
    timing: Timing,
    rule: DecisionRule,
    bounds: Bounds,
    cursor: usize,
    acknowledged: Option<Acknowledgment>,
    /// The latest acknowledgment, kept for the record.
    acknowledgment: Option<Acknowledgment>,
    entered: Vec<Spec>,
    points: Vec<Point>,
    old: Vec<InForce>,
    new: Vec<InForce>,
    pending: Vec<Proposal>,
    proposals: Vec<Proposal>,
    /// Raw pairs for the fit: (channel, pass, quantity, x, y), where x is the
    /// command (outputs) or the meter (inputs) and y the meter (outputs) or the
    /// input's raw value (inputs).
    raw: Vec<Raw>,
    finished: bool,
}

impl Session {
    /// A session over `plan`, with the corrections in force now (from the record
    /// that applies, if any).
    pub fn new(
        input: PlanInput,
        in_force: &[ChannelCorrection],
        timing: Timing,
    ) -> Result<Session, String> {
        let plan = plan(&input)?;
        let old = in_force
            .iter()
            .map(|c| InForce {
                channel: c.channel.clone(),
                range_v: c.range_v,
                coupling: c.coupling,
                correction: match input.rate_hz {
                    Some(r) => c.correction.at_rate(c.rate_hz, c.gain_per_hz, r),
                    None => c.correction,
                },
            })
            .collect();
        Ok(Session {
            plan,
            input,
            timing,
            rule: DecisionRule::default(),
            bounds: Bounds::default(),
            cursor: 0,
            acknowledged: None,
            acknowledgment: None,
            entered: Vec::new(),
            points: Vec::new(),
            old,
            new: Vec::new(),
            pending: Vec::new(),
            proposals: Vec::new(),
            raw: Vec::new(),
            finished: false,
        })
    }

    pub fn plan(&self) -> &Plan {
        &self.plan
    }

    pub fn mode(&self) -> Mode {
        self.plan.mode
    }

    pub fn points(&self) -> &[Point] {
        &self.points
    }

    pub fn proposals(&self) -> &[Proposal] {
        &self.proposals
    }

    pub fn cursor(&self) -> usize {
        self.cursor
    }

    pub fn acknowledged(&self) -> bool {
        self.acknowledged.is_some()
    }

    fn current(&self) -> Option<&Step> {
        self.plan.steps.get(self.cursor)
    }

    /// What the session waits on now.
    pub fn waiting(&self) -> Waiting {
        if self.finished {
            return Waiting::Finished;
        }
        match self.current() {
            None => Waiting::Finished,
            Some(Step::Acknowledge) => Waiting::Acknowledgment {
                statements: ACKNOWLEDGMENT.iter().map(|s| (*s).to_owned()).collect(),
            },
            Some(Step::EnterLimits { product }) => Waiting::Limits {
                product: product.clone(),
            },
            Some(Step::Connect {
                text,
                outputs,
                inputs,
            }) => Waiting::Connection {
                text: text.clone(),
                outputs: outputs.clone(),
                inputs: inputs.clone(),
            },
            Some(Step::Review { .. }) => Waiting::Review {
                proposals: self.pending.clone(),
            },
            Some(Step::Measure(_)) => Waiting::Nothing,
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

    pub fn waiting_name(&self) -> &'static str {
        match self.waiting() {
            Waiting::Acknowledgment { .. } => "the acknowledgment",
            Waiting::Limits { .. } => "limits for a device",
            Waiting::Connection { .. } => "a connection",
            Waiting::Review { .. } => "a review of corrections",
            Waiting::Nothing => "a measurement",
            Waiting::Finished => "its end",
        }
    }

    /// A person confirms the two statements. The caller (the control service) makes
    /// sure the confirmation comes from a person, never an agent.
    pub fn acknowledge(&mut self, by: &str, at: &str, statements: &[String]) -> Result<(), String> {
        self.refuse_unless(
            "the acknowledgment",
            matches!(self.current(), Some(Step::Acknowledge)),
        )?;
        if statements.len() != ACKNOWLEDGMENT.len()
            || statements.iter().zip(ACKNOWLEDGMENT).any(|(a, b)| a != b)
        {
            return Err(format!(
                "the acknowledgment confirms both statements, word for word: \"{}\" and \"{}\"",
                ACKNOWLEDGMENT[0], ACKNOWLEDGMENT[1]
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
        self.cursor += 1;
        Ok(())
    }

    /// The limits of a device with no specification file, as percentages of the
    /// reading and of the range, for DC and AC alike.
    pub fn enter_limits(
        &mut self,
        product: &str,
        pct_reading: f64,
        pct_range: f64,
    ) -> Result<(), String> {
        let want = match self.current() {
            Some(Step::EnterLimits { product }) => product.clone(),
            _ => return self.refuse_unless("limits for a device", false),
        };
        if want != product {
            return Err(format!(
                "the procedure waits on limits for {want}, not {product}"
            ));
        }
        let ranges: Vec<f64> = self
            .input
            .outputs
            .iter()
            .chain(&self.input.inputs)
            .filter(|c| c.product == product)
            .map(|c| c.range_v)
            .collect();
        let role = if self.input.outputs.iter().any(|c| c.product == product) {
            Role::Output
        } else {
            Role::Input
        };
        let mut lines = Vec::new();
        for r in ranges {
            if lines
                .iter()
                .any(|l: &SpecLine| (l.range_v - r).abs() < 1e-9)
            {
                continue;
            }
            for (function, band) in [
                (Function::DcVoltage, None),
                (Function::AcVoltage, Some((10.0, 20_000.0))),
            ] {
                lines.push(SpecLine {
                    function,
                    range_v: r,
                    range_basis_v: None,
                    coupling: None,
                    f_lo_hz: band.map(|b: (f64, f64)| b.0),
                    f_hi_hz: band.map(|b: (f64, f64)| b.1),
                    pct_reading,
                    pct_range,
                });
            }
        }
        let spec = Spec {
            format: SPEC_FORMAT.into(),
            model: product.to_owned(),
            role,
            source: "entered by the operator".into(),
            interval_days: 365,
            conditions: String::new(),
            lines,
            matching: None,
            input_impedance_ohm: None,
            gain_per_hz: None,
            output_current_a: None,
        };
        spec.check()?;
        self.entered.push(spec);
        self.cursor += 1;
        Ok(())
    }

    /// The operator has made the connection the step asks for.
    pub fn confirm(&mut self) -> Result<(), String> {
        self.refuse_unless(
            "a connection",
            matches!(self.current(), Some(Step::Connect { .. })),
        )?;
        self.cursor += 1;
        Ok(())
    }

    /// The operator accepts or declines the corrections proposed.
    pub fn review(&mut self, accept: bool) -> Result<Vec<Proposal>, String> {
        self.refuse_unless(
            "a review of corrections",
            matches!(self.current(), Some(Step::Review { .. })),
        )?;
        let mut out = Vec::new();
        for mut p in std::mem::take(&mut self.pending) {
            match (accept, p.correction) {
                (true, Some(c)) => self.new.push(InForce {
                    channel: p.channel.clone(),
                    range_v: p.range_v,
                    coupling: p.coupling,
                    correction: c,
                }),
                (false, Some(_)) => {
                    p.reason = format!("declined by the operator; {}", p.reason);
                    p.correction = None;
                }
                _ => {}
            }
            out.push(p.clone());
            self.proposals.push(p);
        }
        self.cursor += 1;
        Ok(out)
    }

    /// A stop, an abort or a failure: the drive goes to zero, the session goes back
    /// to the start of the channel or group it was on, and it needs the
    /// acknowledgment again before it drives.
    pub fn interrupt(&mut self, station: &mut dyn StationIo) -> Result<(), String> {
        let zeroed = station.zero();
        if self.finished {
            return zeroed;
        }
        // Back to this group's connection step, dropping what it measured there.
        let back = self.plan.steps[..self.cursor.min(self.plan.steps.len())]
            .iter()
            .rposition(|s| matches!(s, Step::Connect { .. }));
        if let Some(b) = back {
            let (outputs, inputs) = match &self.plan.steps[b] {
                Step::Connect {
                    outputs, inputs, ..
                } => (outputs.clone(), inputs.clone()),
                _ => unreachable!(),
            };
            let group: Vec<ChannelRef> = if inputs.is_empty() { outputs } else { inputs };
            self.points.retain(|p| !group.contains(&p.channel));
            self.new.retain(|c| !group.contains(&c.channel));
            self.proposals.retain(|c| !group.contains(&c.channel));
            self.raw.retain(|r| !group.contains(&r.channel));
            self.pending.clear();
            self.cursor = b;
        }
        if self.mode().needs_acknowledgment() {
            self.acknowledged = None;
            self.plan.steps.insert(self.cursor, Step::Acknowledge);
        }
        zeroed
    }

    fn spec_for(&self, ch: &PlanChannel) -> Option<&Spec> {
        let direction = ch.channel.direction;
        spec_for(&self.input.specs, &ch.product, direction)
            .or_else(|| spec_for(&self.entered, &ch.product, direction))
    }

    fn channel(&self, c: &ChannelRef) -> Option<&PlanChannel> {
        self.input
            .outputs
            .iter()
            .chain(&self.input.inputs)
            .find(|p| same_channel(&p.channel, c))
    }

    fn channel_on(&self, c: &ChannelRef, range_v: f64) -> Option<&PlanChannel> {
        self.input
            .outputs
            .iter()
            .chain(&self.input.inputs)
            .find(|p| same_channel(&p.channel, c) && same_range(p.range_v, range_v))
    }

    /// The range of every input at `level`: the level's own for the inputs it judges, the
    /// largest for the rest, so a level meant for others does not overload them.
    fn ranges(&self, level: &Level) -> Vec<(ChannelRef, f64)> {
        let mut out: Vec<(ChannelRef, f64)> = Vec::new();
        for i in &self.input.inputs {
            let r = if level.targets.contains(&i.channel) {
                level.range_v
            } else {
                i.range_v
            };
            match out.iter_mut().find(|(c, _)| *c == i.channel) {
                Some(o) => o.1 = o.1.max(r),
                None => out.push((i.channel.clone(), r)),
            }
        }
        out
    }

    fn correction(&self, pass: Pass, c: &PlanChannel) -> Correction {
        let find = |list: &[InForce]| {
            list.iter()
                .find(|f| {
                    f.channel == c.channel
                        && (f.range_v - c.range_v).abs() < 1e-9
                        && (c.channel.direction == Direction::Output || f.coupling == c.coupling)
                })
                .map(|f| f.correction)
        };
        let old = find(&self.old);
        match pass {
            Pass::AsFound => old.unwrap_or(Correction::IDENTITY),
            Pass::AsLeft => find(&self.new).or(old).unwrap_or(Correction::IDENTITY),
        }
    }

    /// The corrections that were in force on channels measured now and stay so: the as-left
    /// was measured with them, and only the newest record corrects a run.
    fn kept(&self) -> impl Iterator<Item = &InForce> {
        let same = |a: &InForce, c: &ChannelRef, range_v: f64| {
            &a.channel == c && same_range(a.range_v, range_v)
        };
        self.old.iter().filter(move |o| {
            !self.new.iter().any(|n| same(o, &n.channel, n.range_v))
                && self.points.iter().any(|p| same(o, &p.channel, p.range_v))
        })
    }

    /// The source output's correction for driving the inputs: as left where the
    /// session has one, else the one in force.
    fn source_correction(&self, source: &ChannelRef) -> Correction {
        match self.channel(source) {
            Some(c) => self.correction(Pass::AsLeft, c),
            None => Correction::IDENTITY,
        }
    }

    /// Run the next step if it measures; a step that waits on a person is refused.
    pub fn run_next(
        &mut self,
        station: &mut dyn StationIo,
        meter: &mut dyn MeterIo,
    ) -> Result<Progress, String> {
        let level = match self.current() {
            Some(Step::Measure(l)) => l.clone(),
            None => {
                self.finished = true;
                return Err("the procedure has finished".into());
            }
            Some(_) => {
                return self
                    .refuse_unless("a measurement", false)
                    .map(|_| unreachable!())
            }
        };
        if self.mode().needs_acknowledgment() && self.acknowledged.is_none() {
            return Err("nothing is driven before the acknowledgment".into());
        }
        let r = self.measure(&level, station, meter);
        match r {
            Ok(n) => {
                self.cursor += 1;
                self.after_measure();
                Ok(Progress {
                    step: self.cursor,
                    of: self.plan.steps.len(),
                    points: n,
                })
            }
            Err(e) => {
                let _ = self.interrupt(station);
                Err(e)
            }
        }
    }

    /// At the end of a group's as-found: propose its corrections. At the end of
    /// the plan: finish.
    fn after_measure(&mut self) {
        if let Some(Step::Review { channels, range_v }) = self.current().cloned() {
            self.pending = channels
                .iter()
                .filter_map(|c| self.propose(c, range_v))
                .collect();
        }
        if self.cursor >= self.plan.steps.len() {
            self.finished = true;
        }
    }

    fn measure(
        &mut self,
        level: &Level,
        station: &mut dyn StationIo,
        meter: &mut dyn MeterIo,
    ) -> Result<usize, String> {
        let mode = self.mode();
        let source = self
            .channel(&level.source)
            .cloned()
            .ok_or("the source output is not in the plan")?;
        let is_output = level.targets == [level.source.clone()];
        let ac = level.quantity == Quantity::AcVoltage;
        let peak = if ac {
            level.nominal * std::f64::consts::SQRT_2
        } else {
            level.nominal
        };
        // The command: the node wanted, through the output's correction (for the
        // output's own points, the one this pass judges; for inputs, the source's best).
        let corr = if is_output {
            self.correction(level.pass, &source)
        } else {
            self.source_correction(&level.source)
        };
        let command = if ac {
            peak / corr.gain
        } else {
            corr.invert(peak)
        };
        if mode == Mode::QuickCheck && command.abs() > QUICK_LIMIT_V + 1e-12 {
            return Err(format!(
                "a quick check drives no more than {QUICK_LIMIT_V} V; this level asks {command:.4} V"
            ));
        }
        if command.abs() > source.range_v {
            return Err(format!(
                "the level {command:.4} V is past output {}/{}'s {} V range",
                source.channel.device_id, source.channel.channel, source.range_v
            ));
        }
        let drive = if ac {
            Drive::Sine {
                peak_v: command,
                hz: level.hz.unwrap_or(AC_HZ),
            }
        } else {
            Drive::Dc { volts: command }
        };
        let settle = if ac {
            self.timing.settle_s.max(1.0)
        } else {
            self.timing.settle_s
        };
        station.set_ranges(&self.ranges(level))?;
        station.drive(&level.source, drive, settle)?;
        let function = if ac {
            Function::AcVoltage
        } else {
            Function::DcVoltage
        };
        let meter_range = self
            .input
            .meter_spec
            .as_ref()
            .and_then(|s| s.smallest_range_for(function, level.nominal));
        meter.configure(function, meter_range)?;
        let inputs: Vec<ChannelRef> = if is_output {
            Vec::new()
        } else {
            level.targets.clone()
        };
        let stats = if inputs.is_empty() {
            Vec::new()
        } else {
            station.read_inputs(&inputs, self.timing.window_s)?
        };
        let accuracy = self
            .input
            .meter_spec
            .as_ref()
            .zip(meter_range)
            .and_then(|(s, r)| s.line(function, r, None, level.hz))
            .map_or(0.0, |l| l.half_width(level.nominal));
        let readings = settled(
            meter,
            self.timing.readings.max(1),
            accuracy
                .max(SETTLED_SHARE * level.nominal.abs())
                .max(SETTLED_V),
        )?;
        let reference = readings.iter().sum::<f64>() / readings.len() as f64;
        let mut meter_terms = Vec::new();
        if let (Some(spec), Some(r)) = (&self.input.meter_spec, meter_range) {
            if let Some(line) = spec.line(function, r, None, level.hz) {
                meter_terms.push(Term::rectangular(
                    "reference meter, specification",
                    line.half_width(reference),
                ));
            }
        }
        if let Some(t) = Term::spread_of_mean("reference meter, spread of readings", &readings) {
            meter_terms.push(t);
        }
        let mut made = 0;
        if is_output {
            let m = self.judge_one(
                &source,
                level,
                reference,
                level.nominal,
                reference - level.nominal,
                meter_terms.clone(),
            )?;
            self.put(&source, level, m);
            made += 1;
        } else {
            for (c, s) in level.targets.iter().zip(&stats) {
                let ch = self
                    .channel_on(c, level.range_v)
                    .cloned()
                    .ok_or("an input is not in the plan")?;
                let corr = self.correction(level.pass, &ch);
                let raw = if ac { s.rms_ac } else { s.mean };
                let station_v = if ac {
                    raw / corr.gain
                } else {
                    corr.invert(raw)
                };
                let mut terms = meter_terms.clone();
                let blocks: Vec<f64> = if ac {
                    s.block_rms.iter().map(|b| b / corr.gain).collect()
                } else {
                    s.block_means.iter().map(|b| corr.invert(*b)).collect()
                };
                if let Some(t) =
                    Term::spread_of_mean("station input, spread of block means", &blocks)
                {
                    terms.push(t);
                }
                let m = self.judge_one(
                    &ch,
                    level,
                    reference,
                    station_v,
                    station_v - reference,
                    terms,
                )?;
                // The raw value, for the fit.
                self.raw.push(Raw {
                    channel: ch.channel.clone(),
                    range_v: ch.range_v,
                    pass: level.pass,
                    quantity: level.quantity,
                    x: reference,
                    y: raw,
                });
                self.put(&ch, level, m);
                made += 1;
            }
        }
        if is_output {
            self.raw.push(Raw {
                channel: source.channel.clone(),
                range_v: source.range_v,
                pass: level.pass,
                quantity: level.quantity,
                x: command,
                y: reference,
            });
        }
        Ok(made)
    }

    fn tolerance(&self, ch: &PlanChannel, level: &Level) -> Option<Tolerance> {
        if self.mode() == Mode::QuickCheck {
            return None;
        }
        let function = level.quantity.function()?;
        let spec = self.spec_for(ch)?;
        let line = spec.line(function, ch.range_v, ch.coupling, level.hz)?;
        Some(Tolerance::symmetric(
            line.half_width(level.nominal),
            &format!(
                "{} specification ({}), {}, {} V range",
                ch.product,
                spec.source,
                match function {
                    Function::DcVoltage => "dc_voltage",
                    Function::AcVoltage => "ac_voltage",
                    Function::Frequency => "frequency",
                    Function::DcCurrent => "dc_current",
                },
                ch.range_v
            ),
        ))
    }

    fn judge_one(
        &self,
        ch: &PlanChannel,
        level: &Level,
        reference: f64,
        station: f64,
        error: f64,
        terms: Vec<Term>,
    ) -> Result<Measurement, String> {
        let tol = self.tolerance(ch, level);
        let expanded = self.rule.expanded(&terms);
        let (verdict, tur) = judge(error, tol.as_ref(), expanded, &self.rule)?;
        Ok(Measurement {
            reference: Some(reference),
            station,
            error,
            terms,
            expanded,
            tur,
            verdict,
        })
    }

    fn put(&mut self, ch: &PlanChannel, level: &Level, m: Measurement) {
        let tol = self.tolerance(ch, level);
        let same = |p: &Point| {
            p.channel == ch.channel
                && same_range(p.range_v, ch.range_v)
                && p.quantity == level.quantity
                && (p.nominal - level.nominal).abs() < 1e-12
                && p.hz == level.hz
        };
        match level.pass {
            Pass::AsFound => self.points.push(Point {
                channel: ch.channel.clone(),
                quantity: level.quantity,
                range_v: ch.range_v,
                coupling: if ch.channel.direction == Direction::Input {
                    ch.coupling.or(Some(Coupling::Dc))
                } else {
                    None
                },
                hz: level.hz,
                nominal: level.nominal,
                tolerance: tol,
                as_found: m,
                as_left: None,
            }),
            Pass::AsLeft => {
                if let Some(p) = self.points.iter_mut().find(|p| same(p)) {
                    p.as_left = Some(m);
                }
            }
        }
    }

    /// The correction proposed for a channel from its as-found raw values.
    fn propose(&self, c: &ChannelRef, range_v: f64) -> Option<Proposal> {
        let ch = self.channel_on(c, range_v)?.clone();
        let raw: Vec<(f64, f64, Quantity)> = self
            .raw
            .iter()
            .filter(|r| {
                &r.channel == c && same_range(r.range_v, range_v) && r.pass == Pass::AsFound
            })
            .map(|r| (r.x, r.y, r.quantity))
            .collect();
        let old = self.correction(Pass::AsFound, &ch);
        let coupling = if c.direction == Direction::Input {
            ch.coupling.or(Some(Coupling::Dc))
        } else {
            None
        };
        let base = Proposal {
            channel: c.clone(),
            range_v: ch.range_v,
            coupling,
            correction: None,
            replaces: Some(old).filter(|o| *o != Correction::IDENTITY),
            reason: String::new(),
        };
        // Is any as-found error past the share of its tolerance?
        let worst = self
            .points
            .iter()
            .filter(|p| &p.channel == c && same_range(p.range_v, range_v))
            .filter_map(|p| {
                p.tolerance
                    .as_ref()
                    .map(|t| p.as_found.error.abs() / ((t.upper - t.lower) / 2.0))
            })
            .fold(0.0f64, f64::max);
        if worst <= PROPOSE_SHARE {
            return Some(Proposal {
                reason: format!(
                    "no correction proposed: the largest as-found error is {:.0} % of its \
                     tolerance, under {:.0} %",
                    worst * 100.0,
                    PROPOSE_SHARE * 100.0
                ),
                ..base
            });
        }
        let dc: Vec<(f64, f64)> = raw
            .iter()
            .filter(|r| r.2 == Quantity::DcVoltage)
            .map(|r| (r.0, r.1))
            .collect();
        let result = if !dc.is_empty() {
            fit(&dc, &self.bounds).map(|f| f.correction)
        } else {
            // AC only: the gain, from the ratio of the station's RMS to the meter's.
            let ratios: Vec<f64> = raw
                .iter()
                .filter(|r| r.2 == Quantity::AcVoltage && r.0 > 0.0)
                .map(|r| r.1 / r.0)
                .collect();
            if ratios.is_empty() {
                Err("no level to fit".into())
            } else {
                let gain = ratios.iter().sum::<f64>() / ratios.len() as f64;
                let c = Correction {
                    gain,
                    offset_v: 0.0,
                };
                if (gain - 1.0).abs() > self.bounds.max_gain_deviation {
                    Err(format!(
                        "the channel's gain is {gain:.6}, more than {:.2} % from 1: it is not \
                         corrected; check the channel and the wiring",
                        self.bounds.max_gain_deviation * 100.0
                    ))
                } else {
                    c.check().map(|_| c)
                }
            }
        };
        Some(match result {
            Ok(c) => Proposal {
                correction: Some(c),
                reason: format!(
                    "the largest as-found error is {:.0} % of its tolerance",
                    worst * 100.0
                ),
                ..base
            },
            Err(why) => Proposal {
                reason: why,
                ..base
            },
        })
    }

    /// The results as a record (Calibrate and Verify only).
    pub fn record(&self, meta: RecordMeta) -> Result<Record, String> {
        if self.mode() == Mode::QuickCheck {
            return Err("a quick check writes no record".into());
        }
        if !self.finished {
            return Err(format!(
                "the procedure has not finished; it waits on {}",
                self.waiting_name()
            ));
        }
        let kind = match self.mode() {
            Mode::Calibrate => Kind::Calibration,
            _ => Kind::Verification,
        };
        let corrections = if kind == Kind::Calibration {
            self.new
                .iter()
                .chain(self.kept())
                .map(|c| ChannelCorrection {
                    channel: c.channel.clone(),
                    range_v: c.range_v,
                    coupling: c.coupling,
                    correction: c.correction,
                    rate_hz: self.input.rate_hz,
                    gain_per_hz: self
                        .input
                        .rate_hz
                        .and(self.channel_on(&c.channel, c.range_v))
                        .and_then(|ch| self.spec_for(ch))
                        .and_then(|s| s.gain_per_hz),
                    replaces: self
                        .old
                        .iter()
                        .find(|o| o.channel == c.channel && (o.range_v - c.range_v).abs() < 1e-9)
                        .map(|o| o.correction)
                        .filter(|o| *o != c.correction),
                })
                .collect()
        } else {
            Vec::new()
        };
        let due_on =
            (kind == Kind::Calibration).then(|| meta.date.add_days(i64::from(meta.interval_days)));
        let mut statements = vec!["Traceable through the reference instrument named.".to_owned()];
        if meta.reference.calibrated_on.is_none() {
            statements.push("Reference calibration not entered: this record is not traceable until the meter's calibration date is entered.".into());
        }
        statements.push(
            "Not an accredited certificate unless issued by an accredited laboratory.".into(),
        );
        if !self.entered.is_empty() {
            let names: Vec<&str> = self.entered.iter().map(|s| s.model.as_str()).collect();
            statements.push(format!(
                "Limits entered by the operator for {}, which have no specification file.",
                names.join(", ")
            ));
        }
        let r = Record {
            format: RECORD_FORMAT.into(),
            record_id: meta.record_id,
            kind,
            date: meta.date,
            written_at: meta.written_at,
            operator: meta.operator,
            ambient_c: meta.ambient_c,
            warm_up_min: meta.warm_up_min,
            procedure: Procedure {
                name: "station calibration".into(),
                version: "1".into(),
                software: meta.software,
            },
            station: Station {
                rate_hz: self.input.rate_hz.or(meta.station.rate_hz),
                ..meta.station
            },
            references: vec![meta.reference],
            acknowledgment: self.acknowledgment.clone(),
            decision_rule: self.rule,
            points: self.points.clone(),
            corrections,
            interval_days: meta.interval_days,
            due_on,
            statements,
        };
        r.check()?;
        Ok(r)
    }
}

/// What the record needs that the session does not know.
#[derive(Debug, Clone)]
pub struct RecordMeta {
    pub record_id: String,
    pub date: Date,
    pub written_at: String,
    pub operator: String,
    pub ambient_c: Option<f64>,
    pub warm_up_min: Option<f64>,
    pub software: String,
    pub station: Station,
    pub reference: Reference,
    pub interval_days: u32,
}

/// Whether every point that has a tolerance stands as a pass.
pub fn all_pass(points: &[Point]) -> bool {
    points
        .iter()
        .all(|p| p.tolerance.is_none() || p.verdict().is_pass())
}

/// A point's standing result.
pub fn verdict_of(p: &Point) -> Verdict {
    p.verdict()
}
