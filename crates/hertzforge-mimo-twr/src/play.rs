//! What a MIMO TWR law sees on one call ([`PlayInputs`]) and returns
//! ([`PlayOutputs`]), the checks the core makes of both, and why a call was
//! not used ([`LawFault`]).
//!
//! Mirrors `mimo-twr-inputs` and `mimo-twr-outputs` of
//! `wit/control-law/twr-mimo.wit`. A call covers the record, or one segment of
//! it when the setup splits the record: its records, the reference among them,
//! are then that segment's span. A call of the whole record is the one-segment
//! case.

use crate::limits::MAX_LAW_VALUES;
use crate::setup::Setup;
use hertzforge_shock_common::law_guard::LawValue;
use serde::{Deserialize, Serialize};
use std::fmt;

/// What the call follows.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PlayKind {
    /// No play yet: the first drive.
    Seed,
    /// A play on the ladder.
    Play,
    /// A repeat after full level passed.
    Repeat,
}

impl PlayKind {
    /// The stable wire name.
    pub fn as_str(self) -> &'static str {
        match self {
            PlayKind::Seed => "seed",
            PlayKind::Play => "play",
            PlayKind::Repeat => "repeat",
        }
    }
}

/// The core's judgement of one control on a play.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ControlVerdict {
    /// At or under the control's gate.
    pub passed: bool,
    /// 100 ||y - r|| / ||r|| over the record, each about its mean.
    pub rms_error_pct: f64,
    /// 100 max|y - r| / max|r|, each about its mean.
    pub peak_error_pct: f64,
    /// Mean |20 log10(|Y| / |R|)| over the control's trusted lines in the
    /// band, dB.
    pub spectral_error_db: f64,
}

/// The core's judgement of a play.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlayVerdict {
    /// Every control passed.
    pub passed: bool,
    /// The energy-weighted global rms error over the controls, percent.
    pub global_rms_error_pct: f64,
    /// Each control's judgement, in control order.
    pub controls: Vec<ControlVerdict>,
}

/// Everything a law sees on one call. Borrows the core's buffers.
#[derive(Debug, Clone, Copy)]
pub struct PlayInputs<'a> {
    /// Plays judged so far, the identification not counted: 0 at the seed.
    pub play_index: u64,
    /// The rung the last play was played at, dB (the first rung at the
    /// seed).
    pub rung_db: f64,
    /// Plays judged at that rung, 0 at the seed.
    pub plays_at_rung: u32,
    pub kind: PlayKind,
    /// The segment the call covers, from 0; 0 when the record is not split.
    pub segment_index: usize,
    /// The full-level reference of every control over the call's span, EU:
    /// `controls * len` values, at the seed too.
    pub reference: &'a [f64],
    /// The last play's control responses referred to full level, EU:
    /// `controls * len` values, empty at the seed.
    pub response: &'a [f64],
    /// The last play's limit channels referred to full level: `limits * len`
    /// values, empty at the seed.
    pub limits: &'a [f64],
    /// The drive the last play played, referred to full level, volts, after
    /// every guard: `drives * len` values, empty at the seed.
    pub drive_in_force: &'a [f64],
    /// A guard changed the drive the law last returned before it played.
    pub limited: bool,
    /// The core's judgement of the last play; `None` at the seed.
    pub verdict: Option<&'a PlayVerdict>,
}

/// The rule a call's inputs broke. The core checks its own inputs before
/// each call, so a broken one is the core's fault, never the law's.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum InputRule {
    /// The segment index is not under the setup's count.
    SegmentOutOfRange,
    /// A record is not its channels times the call's length.
    WrongLength,
    /// The reference holds a value that is not finite.
    NonFinite,
    /// A seed that carries a measurement or a verdict, or a play that
    /// carries none.
    KindMismatch,
    /// The verdict is not one per control.
    VerdictWrongCount,
}

impl InputRule {
    /// The stable name.
    pub fn as_str(self) -> &'static str {
        match self {
            InputRule::SegmentOutOfRange => "segment_out_of_range",
            InputRule::WrongLength => "wrong_length",
            InputRule::NonFinite => "non_finite",
            InputRule::KindMismatch => "kind_mismatch",
            InputRule::VerdictWrongCount => "verdict_wrong_count",
        }
    }
}

impl PlayInputs<'_> {
    /// Check the inputs against `setup`; the first rule broken is named.
    pub fn check(&self, setup: &Setup) -> Result<(), InputRule> {
        if self.segment_index >= setup.segment_count() {
            return Err(InputRule::SegmentOutOfRange);
        }
        let len = setup.call_len();
        if self.reference.len() != setup.controls * len {
            return Err(InputRule::WrongLength);
        }
        if !self.reference.iter().all(|x| x.is_finite()) {
            return Err(InputRule::NonFinite);
        }
        let seed = self.kind == PlayKind::Seed;
        if seed != self.verdict.is_none() {
            return Err(InputRule::KindMismatch);
        }
        if seed {
            if !(self.response.is_empty()
                && self.limits.is_empty()
                && self.drive_in_force.is_empty())
            {
                return Err(InputRule::KindMismatch);
            }
            return Ok(());
        }
        if self.response.len() != setup.controls * len
            || self.limits.len() != setup.limits * len
            || self.drive_in_force.len() != setup.drives * len
        {
            return Err(InputRule::WrongLength);
        }
        if self
            .verdict
            .is_some_and(|v| v.controls.len() != setup.controls)
        {
            return Err(InputRule::VerdictWrongCount);
        }
        Ok(())
    }
}

/// One line on which a law moved its model.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ModelChange {
    /// The line on the model's grid.
    pub line: usize,
    /// ||new - old|| / ||old|| of the line's controls-by-drives matrix
    /// (Frobenius norms), 0 or more.
    pub relative_change: f64,
}

/// One call's answer: a buffer the core sizes for the call and resets before
/// it ([`PlayOutputs::reset`]).
#[derive(Debug, Clone, PartialEq, Default)]
pub struct PlayOutputs {
    /// The next drive at full level, volts: `drives * len` values, drive
    /// after drive.
    pub drive: Vec<f64>,
    /// The law's own judgement that it is faulted. Shown and recorded; the
    /// core never relies on it.
    pub fault: bool,
    /// At most [`MAX_LAW_VALUES`] values, each under a declared key, once.
    pub values: Vec<LawValue>,
    /// The lines on which the law changed its model on this call, each once,
    /// or `None`. Recorded; the core never uses it.
    pub model_report: Option<Vec<ModelChange>>,
}

impl PlayOutputs {
    /// A buffer for `drives` drives over `len` frames, zero throughout.
    pub fn new(drives: usize, len: usize) -> Self {
        PlayOutputs {
            drive: vec![0.0; drives * len],
            ..PlayOutputs::default()
        }
    }

    /// Clear everything but the drive's length, before a call.
    pub fn reset(&mut self) {
        self.drive.fill(0.0);
        self.fault = false;
        self.values.clear();
        self.model_report = None;
    }
}

/// Which rule a refused answer broke. Each is a miss with the drive in force
/// held. The first six are [`check_outputs`]'s; the rest are the core's
/// guards on the joined drive, named here so every package uses one name.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OutputRule {
    /// The drive is whole records of the call's length, but not one per
    /// drive.
    WrongDriveCount,
    /// The drive is not a whole number of records of the call's length.
    WrongLength,
    /// A drive sample, a value or a model change that is not finite.
    NonFinite,
    /// More values than [`MAX_LAW_VALUES`].
    TooManyValues,
    /// A value under a key the manifest does not declare.
    UndeclaredValue,
    /// A key reported twice on one call.
    RepeatedValue,
    /// A model report with a line off the grid, a line twice, or a change
    /// under 0.
    BadModelReport,
    /// A drive's peak at full level over its ceiling.
    OverCeiling,
    /// The drive's peak rose more than the per-call cap.
    PeakRise,
    /// A line of the drive rose more than the per-call cap.
    BinRise,
    /// The seed's predicted response was over the first-drive bound.
    FirstDrive,
}

impl OutputRule {
    /// The stable wire and record name.
    pub fn as_str(self) -> &'static str {
        match self {
            OutputRule::WrongDriveCount => "wrong_drive_count",
            OutputRule::WrongLength => "wrong_length",
            OutputRule::NonFinite => "non_finite",
            OutputRule::TooManyValues => "too_many_values",
            OutputRule::UndeclaredValue => "undeclared_value",
            OutputRule::RepeatedValue => "repeated_value",
            OutputRule::BadModelReport => "bad_model_report",
            OutputRule::OverCeiling => "over_ceiling",
            OutputRule::PeakRise => "peak_rise",
            OutputRule::BinRise => "bin_rise",
            OutputRule::FirstDrive => "first_drive",
        }
    }
}

impl fmt::Display for OutputRule {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            OutputRule::WrongDriveCount => "the drive was not one record per drive",
            OutputRule::WrongLength => {
                "the drive was not a whole number of records of the call's length"
            }
            OutputRule::NonFinite => "the answer held a value that is not a finite number",
            OutputRule::TooManyValues => "the law reported more values than allowed",
            OutputRule::UndeclaredValue => "the law reported a value its manifest does not declare",
            OutputRule::RepeatedValue => "the law reported a value twice",
            OutputRule::BadModelReport => {
                "the model report named a line off the grid or twice, or a change under 0"
            }
            OutputRule::OverCeiling => "a drive's peak was over its ceiling",
            OutputRule::PeakRise => "the drive's peak rose more than the per-call cap",
            OutputRule::BinRise => "a line of the drive rose more than the per-call cap",
            OutputRule::FirstDrive => {
                "the first drive's predicted response was over the first-drive bound"
            }
        })
    }
}

/// Why a law call was not used. Every one is a miss.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LawFault {
    /// The law reported that it could not compute an answer (or could not be
    /// built).
    Failed(String),
    /// The law panicked (a native law) or trapped (a law file).
    Crashed(String),
    /// The call took longer than its budget.
    OverBudget {
        /// How long the call took, seconds.
        took_s: f64,
        /// The budget, seconds.
        budget_s: f64,
    },
    /// A law file asked for more memory than its cap.
    OverMemory,
    /// The core refused the answer.
    BadOutput(OutputRule),
}

impl LawFault {
    /// The stable wire and record name: `error`, `panicked`, `over_budget`,
    /// `over_memory`, or the broken [`OutputRule`]'s name.
    pub fn reason(&self) -> &'static str {
        match self {
            LawFault::Failed(_) => "error",
            LawFault::Crashed(_) => "panicked",
            LawFault::OverBudget { .. } => "over_budget",
            LawFault::OverMemory => "over_memory",
            LawFault::BadOutput(r) => r.as_str(),
        }
    }
}

impl fmt::Display for LawFault {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LawFault::Failed(m) => write!(f, "the control law reported an error: {m}"),
            LawFault::Crashed(m) => write!(f, "the control law crashed: {m}"),
            LawFault::OverBudget { took_s, budget_s } => write!(
                f,
                "the control law took {:.1} ms, over its {:.1} ms budget",
                took_s * 1e3,
                budget_s * 1e3
            ),
            LawFault::OverMemory => {
                f.write_str("the control law asked for more memory than its cap")
            }
            LawFault::BadOutput(r) => write!(f, "the control law's output was refused: {r}"),
        }
    }
}

impl std::error::Error for LawFault {}

/// The rule a drive of `samples` samples breaks when the call wants one
/// record of `len` per drive of `drives`, or `None` when it is that long.
/// Whole records but not one per drive is [`OutputRule::WrongDriveCount`];
/// anything else, an empty drive included, is [`OutputRule::WrongLength`].
pub fn drive_len_rule(samples: usize, drives: usize, len: usize) -> Option<OutputRule> {
    if samples == drives * len {
        None
    } else if samples > 0 && len > 0 && samples.is_multiple_of(len) {
        Some(OutputRule::WrongDriveCount)
    } else {
        Some(OutputRule::WrongLength)
    }
}

/// Check one call's answer for `setup`, whose manifest declares the value
/// keys `declared`: the drive one record per drive of the call's length
/// (whole records but not one per drive is the wrong drive count; anything
/// else the wrong length),
/// every sample finite, at most [`MAX_LAW_VALUES`] values each under a
/// declared key and each once, and a model report, when given, naming each
/// line of the grid at most once with a finite change of 0 or more. The
/// first rule broken is named. The ceilings, the growth caps and the
/// first-drive bound are the core's guards on the joined drive, not checked
/// here.
pub fn check_outputs(
    out: &PlayOutputs,
    setup: &Setup,
    declared: &[String],
) -> Result<(), OutputRule> {
    if let Some(rule) = drive_len_rule(out.drive.len(), setup.drives, setup.call_len()) {
        return Err(rule);
    }
    if !out.drive.iter().all(|x| x.is_finite()) {
        return Err(OutputRule::NonFinite);
    }
    if out.values.len() > MAX_LAW_VALUES {
        return Err(OutputRule::TooManyValues);
    }
    for (i, v) in out.values.iter().enumerate() {
        if !v.value.is_finite() {
            return Err(OutputRule::NonFinite);
        }
        if !declared.contains(&v.key) {
            return Err(OutputRule::UndeclaredValue);
        }
        if out.values[..i].iter().any(|w| w.key == v.key) {
            return Err(OutputRule::RepeatedValue);
        }
    }
    if let Some(report) = &out.model_report {
        let lines = setup.lines();
        let mut seen = vec![false; lines];
        for c in report {
            if !c.relative_change.is_finite() {
                return Err(OutputRule::NonFinite);
            }
            if c.line >= lines || seen[c.line] || c.relative_change < 0.0 {
                return Err(OutputRule::BadModelReport);
            }
            seen[c.line] = true;
        }
    }
    Ok(())
}
