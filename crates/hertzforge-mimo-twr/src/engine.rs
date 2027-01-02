//! The run engine's public surface: the configuration a run is given, its
//! states, the prediction and its hold, the report of each play with its
//! verdict and readings, and the trips, each naming the channel at fault.
//!
//! The engine itself is [`crate::run::MimoTwrEngine`]. The types are what
//! the service and the shell are written against; `schema/PROTOCOL.md`
//! ("MIMO TWR") gives their wire names.

use crate::law::LawError;
use crate::limits::{
    DEFAULT_ENVELOPE_POINTS_OUT, DEFAULT_GATE_PCT, DEFAULT_LEVEL_RULE, DEFAULT_RUNG_RULE,
};
use crate::play::{ControlVerdict, PlayKind, PlayVerdict};
use crate::setup::{LimitBound, SetupError};
use hertzforge_channel_table::level_bands::LevelSwitches;
use serde::{Deserialize, Serialize};
use std::fmt;

/// What a channel of the station's table does in the run.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ChannelRole {
    /// Controlled to its reference column.
    Control,
    /// Measured and recorded; read against its reference column if given
    /// one, never controlled.
    Monitor,
    /// Watched against its bounds; trips the run.
    Limit,
    /// A drive output.
    Drive,
}

impl ChannelRole {
    /// The stable wire name.
    pub fn as_str(self) -> &'static str {
        match self {
            ChannelRole::Control => "control",
            ChannelRole::Monitor => "monitor",
            ChannelRole::Limit => "limit",
            ChannelRole::Drive => "drive",
        }
    }
}

/// One channel's part in the run.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChannelUse {
    /// The channel's id in the station's table.
    pub channel: String,
    pub role: ChannelRole,
    /// A control's weight in the law's sense of error (default 1).
    pub weight: Option<f64>,
    /// A control's gate, percent rms error about the mean (default the
    /// run's).
    pub gate_pct: Option<f64>,
    /// A drive's ceiling at full level, volts peak.
    pub ceiling_vpk: Option<f64>,
    /// A limit channel's bounds.
    pub limit: Option<LimitBound>,
}

/// One column of the reference set assigned to a control or a monitor, or to
/// nothing.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ColumnAssignment {
    /// The column's name in the set.
    pub column: String,
    /// The control or monitor channel it is the reference of; `None` for
    /// nothing.
    pub channel: Option<String>,
}

/// The reference set a run uses, by its SHA-256, and its columns' use.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ReferenceSelection {
    pub sha256: String,
    pub columns: Vec<ColumnAssignment>,
}

/// What is done to every assigned column before arming.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Conditioning {
    /// Remove each column's mean.
    pub remove_mean: bool,
    /// A high-pass's corner, Hz; `None` for none.
    pub highpass_hz: Option<f64>,
    /// Fix the ends so the column, its integral and its second integral all
    /// start and end at rest.
    pub fix_ends: bool,
    /// The quiet lead-in and lead-out around the section, seconds; the
    /// record is then padded to a power of two.
    pub lead_in_s: f64,
    pub lead_out_s: f64,
}

/// How identification's level is chosen. The default is
/// [`crate::limits::DEFAULT_LEVEL_RULE`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LevelRule {
    /// The design's rule: every drive at one level, the level at which the
    /// first control to get there sits [`IdentificationSettings::level_db`]
    /// under its reference's rms (by the probe, which is linear in level).
    UnderReference,
    /// The drive the first rung would use: each drive at the rms of the
    /// first drive the prediction gives from the probe's model, scaled to
    /// the first rung.
    FirstRungDrive,
}

impl LevelRule {
    /// The stable wire name.
    pub fn as_str(self) -> &'static str {
        match self {
            LevelRule::UnderReference => "under_reference",
            LevelRule::FirstRungDrive => "first_rung_drive",
        }
    }
}

fn default_level_rule() -> LevelRule {
    DEFAULT_LEVEL_RULE
}

/// How a rung of the ladder is left. The default is
/// [`crate::limits::DEFAULT_RUNG_RULE`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RungRule {
    /// The design's rule: on a pass only (every control inside its gate);
    /// a rung that spends its plays without one ends the run
    /// `not_converged`.
    OnPass,
    /// On a pass, or on a plateau: at least
    /// [`crate::limits::PLATEAU_MIN_PLAYS`] plays at the rung and the worst
    /// control's error on the last within
    /// [`crate::limits::SETTLED_IMPROVEMENT_FRACTION`] of the rung's best,
    /// with no guard on the last play; or, at the rung's last allowed play,
    /// still improving, when the last is the best. The next rung starts
    /// from the drive of the rung's best play. The lower rungs are an
    /// approach and only full level is judged: there a plateau over the
    /// gate plays on to the rung's last allowed play and ends the run
    /// `not_converged`, keeping the best full-level play's drive. Under
    /// either rule, growth ends the run as diverged where it starts
    /// ([`crate::limits::DIVERGED_RISES`] rises in a row, each over
    /// [`crate::limits::SETTLED_IMPROVEMENT_FRACTION`] play over play, so
    /// noise on a flat error does not count; or
    /// [`crate::limits::DIVERGED_FACTOR`] times the rung's best), judged
    /// inside a rung only.
    WhenSettled,
}

impl RungRule {
    /// The stable wire name.
    pub fn as_str(self) -> &'static str {
        match self {
            RungRule::OnPass => "on_pass",
            RungRule::WhenSettled => "when_settled",
        }
    }
}

fn default_rung_rule() -> RungRule {
    DEFAULT_RUNG_RULE
}

/// The identification before the run.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct IdentificationSettings {
    /// Points on the grid, a power of two up to
    /// [`crate::limits::MAX_GRID_POINTS`]; `None` for the smallest giving a
    /// spacing of 1 Hz or finer.
    pub grid_points: Option<usize>,
    /// The multiple coherence under which a control's line is not trusted.
    pub coherence_floor: f64,
    /// Under [`LevelRule::UnderReference`], a control's rms this far under
    /// its reference's rms, dB. At most the first rung's level: a setup
    /// over it is refused.
    pub level_db: f64,
    /// The highest drive identification may use, volts rms.
    pub max_drive_vrms: f64,
    /// How the level is chosen.
    #[serde(default = "default_level_rule")]
    pub level_rule: LevelRule,
}

/// The prediction before the first play.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PredictionSettings {
    /// For more controls than drives: judge each control against the
    /// reachable reference rather than its reference, and say so on the
    /// record. Off by default.
    pub judge_reachable: bool,
    /// Per control, the velocity and displacement the reference may ask for
    /// at full level; `None` for no check.
    pub peak_velocity: Option<f64>,
    pub displacement_pkpk: Option<f64>,
}

/// How the ladder moves.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LadderMode {
    /// Each rung left on a pass.
    Auto,
    /// Each play and each rung on the operator's verb.
    Manual,
}

/// The plays after full level passes.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Repeats {
    Once,
    Count { count: u32 },
    Duration { duration_s: f64 },
}

/// The level ladder and the repeats.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LadderSettings {
    /// Rungs, dB, ascending to 0.
    pub rungs_db: Vec<f64>,
    pub mode: LadderMode,
    /// The most plays at one rung.
    pub max_plays_per_rung: u32,
    pub repeats: Repeats,
    /// Whether the law keeps correcting between repeats (off holds the
    /// passed drive).
    pub correct_between_repeats: bool,
    /// Whether a repeat that misses the gate ends the run (off raises the
    /// alarm and goes on under the abort bands).
    pub end_on_repeat_miss: bool,
    /// How a rung is left.
    #[serde(default = "default_rung_rule")]
    pub rung_rule: RungRule,
    /// The rungs, dB, whose envelope alarms are switched off.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub alarms_off_db: Vec<f64>,
    /// The rungs, dB, whose envelope aborts are switched off.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub aborts_off_db: Vec<f64>,
}

impl LadderSettings {
    /// Each rung and what is judged there.
    pub fn switches(&self) -> LevelSwitches {
        LevelSwitches::from_lists(&self.rungs_db, &self.alarms_off_db, &self.aborts_off_db)
    }
}

/// The law a run uses: a built-in's id or a law file's catalog id, with its
/// declared parameters.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LawChoice {
    pub id: String,
    pub params: serde_json::Value,
}

/// The gates and the envelope.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Tolerances {
    /// Every control's gate unless it has its own, percent.
    pub gate_pct: f64,
    /// The envelope's alarm and abort bands, a fraction of each control's
    /// reference peak at the rung.
    pub envelope_alarm_frac: f64,
    pub envelope_abort_frac: f64,
    /// Samples in a row outside the abort band that abort.
    pub envelope_points_out: u32,
}

impl Default for Tolerances {
    fn default() -> Self {
        Tolerances {
            gate_pct: DEFAULT_GATE_PCT,
            envelope_alarm_frac: 0.25,
            envelope_abort_frac: 0.5,
            envelope_points_out: DEFAULT_ENVELOPE_POINTS_OUT,
        }
    }
}

/// The guards on the drive the core applies to any law. Each rise and the
/// ratio must be finite and above 0, each rise at most
/// [`crate::limits::MAX_RISE_DB`], the ratio at most
/// [`crate::limits::MAX_FIRST_DRIVE_RATIO`], and each count at least 1: a
/// setup otherwise is refused, naming the field.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DriveLimits {
    /// The most the drive's peak may rise from one call to the next, dB.
    pub max_peak_rise_db: f64,
    /// The most a line of the drive may rise from one call to the next, dB.
    pub max_line_rise_db: f64,
    /// Each control's first drive's predicted response peak about the mean,
    /// at most this times its reference's peak about the mean, both at full
    /// level (the ratio is the same at the first rung), the model read as
    /// the law reads it. The protocol's default is
    /// [`crate::limits::DEFAULT_FIRST_DRIVE_RATIO`].
    pub first_drive_ratio: f64,
    /// Plays in a row at one rung, each with the worst control's error more
    /// than [`crate::limits::SETTLED_IMPROVEMENT_FRACTION`] over the play
    /// before, that end the run (a smaller rise is noise on a flat error,
    /// not growth).
    pub divergence_plays: u32,
    /// Unusable law calls in a row that end the run `law_fault`.
    pub law_misses: u32,
    /// The unseen drive's limits, judged before every play on every setup:
    /// with more drives than controls on the in-band drive the controls do
    /// not see and all drive outside the band, with as many controls as
    /// drives or more on the drive outside the band alone (nothing in band
    /// is judged there). Its share of the whole drive's energy, percent, and its peak on
    /// any drive as a share of that drive's ceiling, percent, each with an
    /// alarm (shown and recorded) and a stop (the play is not sent). `None`
    /// is off. A value given must be finite, above 0 and at most
    /// [`crate::limits::MAX_UNSEEN_LIMIT_PCT`], and an alarm at most its
    /// stop. Missing from a setup: the defaults of [`crate::limits`].
    #[serde(default = "default_unseen_share_alarm")]
    pub unseen_share_alarm_pct: Option<f64>,
    #[serde(default = "default_unseen_share_stop")]
    pub unseen_share_stop_pct: Option<f64>,
    #[serde(default = "default_unseen_peak_alarm")]
    pub unseen_peak_alarm_pct: Option<f64>,
    #[serde(default = "default_unseen_peak_stop")]
    pub unseen_peak_stop_pct: Option<f64>,
}

fn default_unseen_share_alarm() -> Option<f64> {
    Some(crate::limits::DEFAULT_UNSEEN_SHARE_ALARM_PCT)
}

fn default_unseen_share_stop() -> Option<f64> {
    Some(crate::limits::DEFAULT_UNSEEN_SHARE_STOP_PCT)
}

fn default_unseen_peak_alarm() -> Option<f64> {
    Some(crate::limits::DEFAULT_UNSEEN_PEAK_ALARM_PCT)
}

fn default_unseen_peak_stop() -> Option<f64> {
    Some(crate::limits::DEFAULT_UNSEEN_PEAK_STOP_PCT)
}

impl DriveLimits {
    /// Both of the unseen drive's stops have a number under
    /// [`crate::limits::MAX_UNSEEN_LIMIT_PCT`]: the guard is on. A stop at
    /// 100 percent is off in effect (a share never passes the whole, and a
    /// peak at the ceiling is the ceiling's own limit), so it counts as off.
    pub fn unseen_guard_stated(&self) -> bool {
        self.unseen_stops_off().is_empty()
    }

    /// The keys of the unseen drive's stops that are off, or at 100 percent
    /// or more, which is off in effect, in the order share, peak.
    pub fn unseen_stops_off(&self) -> Vec<&'static str> {
        [
            ("unseen_share_stop_pct", self.unseen_share_stop_pct),
            ("unseen_peak_stop_pct", self.unseen_peak_stop_pct),
        ]
        .into_iter()
        .filter(|(_, v)| v.is_none_or(|v| v.is_nan() || v >= crate::limits::MAX_UNSEEN_LIMIT_PCT))
        .map(|(k, _)| k)
        .collect()
    }
}

/// What the law check changes in a run, beyond its structure and its
/// station, where only the engine can make the change. The other cases'
/// changes are the simulator's (its noise and its transport delay) or the
/// run's own setup. A run with any change plays on the simulator only: it
/// is refused on a hardware station, and its record says what was changed.
#[derive(Debug, Clone, Copy, PartialEq, Default, Serialize, Deserialize)]
pub struct CheckPerturbation {
    /// The model the law is built with, scaled on every path (the controls'
    /// and the limit channels' responses), dB. The engine's own prediction
    /// and guards keep the model as identified.
    pub model_gain_db: f64,
    /// Each play's drive delayed by this much on its way to the station, s:
    /// a delay on every path after identification that the model does not
    /// have. At least 0 and at most the conditioning's lead-out.
    pub play_delay_s: f64,
}

impl CheckPerturbation {
    /// Nothing is changed.
    pub fn is_none(&self) -> bool {
        self.model_gain_db == 0.0 && self.play_delay_s == 0.0
    }
}

/// A MIMO TWR run's configuration.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MimoTwrConfig {
    /// The run's name.
    pub title: String,
    /// The station's rate, Hz: always stated.
    pub fs_hz: f64,
    pub channels: Vec<ChannelUse>,
    pub reference: ReferenceSelection,
    pub conditioning: Conditioning,
    pub identification: IdentificationSettings,
    pub prediction: PredictionSettings,
    pub ladder: LadderSettings,
    pub law: LawChoice,
    pub tolerances: Tolerances,
    pub limits: DriveLimits,
    /// The band the law corrects in and the verdict's spectral error reads,
    /// Hz. `None`: from the conditioning's high-pass (or 0) to `fs / 2.56`.
    #[serde(default)]
    pub band_hz: Option<[f64; 2]>,
}

/// The run's state.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RunState {
    Unconfigured,
    Configured,
    /// A check before arming failed; arming needs an acknowledgement.
    Blocked,
    Armed,
    Running,
    Review,
    Held,
    Stopping,
    Finished,
}

/// What the run is doing within its state.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Phase {
    Idle,
    FeasibilityBlocked,
    Armed,
    /// Identification.
    Sysid,
    /// The prediction is being formed from the model.
    Predicting,
    /// Identification did not reach its coherence: nothing drives until a
    /// reset.
    CoherenceHold,
    /// A control's unreachable part is over its gate: nothing plays until
    /// each such control has a choice.
    PredictionHold,
    /// The prediction is shown: nothing plays until the operator proceeds.
    AwaitingReview,
    /// A play on the ladder.
    Iterating,
    /// A repeat after full level passed.
    Playing,
    /// Between plays.
    Waiting,
    /// A rung that did not pass, held for a verb.
    Holding,
    /// The unseen drive's stop refused the next play on a manual ladder:
    /// nothing plays until the operator answers (replay the last drive
    /// played, a rung down, or end).
    UnseenDriveHold,
    Stopping,
    Stopped,
    Aborted,
}

/// The two ways past a prediction hold, per held control.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "choice", rename_all = "snake_case")]
pub enum HoldChoice {
    /// Judge the control against the part of its reference the drives can
    /// reach.
    JudgeReachable,
    /// Widen the control's gate to `gate_pct`.
    WidenTolerance { gate_pct: f64 },
}

/// The three ways past the unseen drive's hold.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum UnseenHoldChoice {
    /// Play the last drive that was played again, at the rung in force.
    ReplayLast,
    /// Go down one rung with the last drive that was played; the rung
    /// starts afresh.
    RungDown,
    /// End the run safe.
    End,
}

impl UnseenHoldChoice {
    /// The stable wire name.
    pub fn as_str(self) -> &'static str {
        match self {
            UnseenHoldChoice::ReplayLast => "replay_last",
            UnseenHoldChoice::RungDown => "rung_down",
            UnseenHoldChoice::End => "end",
        }
    }
}

/// The unseen drive's hold: what stopped the play and what may follow.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct UnseenHold {
    /// The play that was not sent, from 1.
    pub play_index: u64,
    /// The rung it would have played at, dB.
    pub rung_db: f64,
    /// The limit it broke: `unseen_share` (the share, no channel) or
    /// `unseen_peak` (the drive named), with the reading and the stop.
    pub trip: Trip,
    /// The drive's whole reading.
    pub reading: Option<UnseenDrive>,
    /// What the operator may choose now.
    pub choices: Vec<UnseenHoldChoice>,
    /// What the operator chose, once answered.
    pub answer: Option<UnseenHoldChoice>,
}

/// One held control's answer.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HoldAnswer {
    pub channel: String,
    #[serde(flatten)]
    pub choice: HoldChoice,
}

/// The prediction for one control.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ControlPrediction {
    pub channel: String,
    /// The part of the reference the drives cannot reach by the model on
    /// the lines it trusts for this control (and outside the band), percent
    /// of the reference's rms. The hold and a widened gate are judged on it
    /// with the untrusted share ([`ControlPrediction::out_of_reach_pct`]).
    pub unreachable_pct: f64,
    /// The untrusted share: the part of the reference on lines of the band
    /// where the model does not trust this control, percent of the
    /// reference's rms: what the identification cannot see. The reachable
    /// reference there is the model's response to the drive the trusted
    /// controls ask for, held to the reference's magnitude on each line, or
    /// zero where no control is trusted.
    #[serde(default)]
    pub not_judged_pct: f64,
    /// The total the reachable reference leaves out, percent of the
    /// reference's rms: the reference less the reachable reference over
    /// every line.
    #[serde(default)]
    pub unreachable_total_pct: f64,
    /// The control's gate, percent.
    pub gate_pct: f64,
    /// What is out of reach (the unreachable part and the untrusted share
    /// together) is over the gate, or the velocity or displacement asked for
    /// is over its limit: the control holds the run.
    pub held: bool,
    /// The velocity and displacement the reference asks for at full level;
    /// `None` where the units do not allow it.
    pub peak_velocity: Option<f64>,
    pub displacement_pkpk: Option<f64>,
    /// Why the numbers read as they do where it needs saying: how many of
    /// the band's lines the model does not trust for this control.
    pub note: Option<String>,
    /// The velocity or displacement asked for is over the limit entered:
    /// the run holds and no hold choice clears it.
    pub kinematics_over: bool,
    /// How the control is judged once a hold is answered: `None` until one
    /// is.
    pub choice: Option<HoldChoice>,
}

impl ControlPrediction {
    /// What the run cannot be shown to reach for this control, percent of
    /// the reference's rms: the part unreachable on the trusted lines and
    /// the untrusted share together (root of the sum of their squares, as
    /// the two lie on different lines). The hold and a widened gate are
    /// judged on it.
    pub fn out_of_reach_pct(&self) -> f64 {
        self.unreachable_pct.hypot(self.not_judged_pct)
    }
}

/// The prediction for one drive.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DrivePrediction {
    pub channel: String,
    /// The predicted full-level drive, volts peak and rms.
    pub peak_v: f64,
    pub rms_v: f64,
    /// Its ceiling, volts peak.
    pub ceiling_v: f64,
    /// The predicted peak is over the ceiling (the first drive is then
    /// refused at the seed's guard).
    pub over_ceiling: bool,
}

/// The prediction before the first play, shown and recorded.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Prediction {
    pub controls: Vec<ControlPrediction>,
    pub drives: Vec<DrivePrediction>,
    /// The model's grid spacing, Hz, and its condition number by line.
    pub grid_df_hz: f64,
    pub condition: Vec<f64>,
    /// Some control holds the run.
    pub held: bool,
    /// The share of the band's lines with every control trusted, percent.
    pub trusted_pct: f64,
}

/// One channel's readings on a play, against its reference.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChannelReadings {
    pub channel: String,
    /// The core's judgement (a monitor's is shown, never judged).
    #[serde(flatten)]
    pub verdict: ControlVerdict,
    /// The worst short-time rms of the channel against its reference's, dB.
    pub short_time_rms_db: f64,
    /// The correlation of the channel with its reference, about the means.
    pub correlation: f64,
}

/// The readings of a play, shown and recorded, not judged unless the setup
/// says so.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Readings {
    /// Each control's, in control order.
    pub controls: Vec<ChannelReadings>,
    /// Each monitor's with a reference, in channel order.
    pub monitors: Vec<ChannelReadings>,
    /// The energy-weighted global rms error, percent.
    pub global_rms_error_pct: f64,
    /// The drives' opposition ratio, and the largest share of the drive one
    /// shaker carried, percent.
    pub opposition_ratio: f64,
    pub max_drive_share_pct: f64,
    /// The worst condition number in the band.
    pub condition_max: f64,
}

/// The unseen drive of a play: all of the drive outside the band, DC
/// included, and, on a setup with more drives than controls, the part of the
/// drive on each line of the band that the identified model says no control
/// sees (the drive less its projection onto what the controls see,
/// `(I - H^+ H) D`, each record line on its nearest grid line, as the
/// opposition ratio splits it). On a setup with as many controls as drives or
/// more nothing in band is read: there it is the drive outside the band
/// alone. Read before the play on the drive as it is played, at the rung.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct UnseenDrive {
    /// The unseen drive's energy over the whole drive's, percent (0 when
    /// there is no drive); all drive outside the band counts as unseen.
    pub share_pct: f64,
    /// Each drive's unseen peak, volts: the largest magnitude of the unseen
    /// drive's time record on that drive.
    pub peak_v: Vec<f64>,
    /// Each drive's unseen peak as a share of its ceiling, percent.
    pub peak_pct: Vec<f64>,
}

impl UnseenDrive {
    /// The largest unseen peak as a share of its drive's ceiling, percent,
    /// and that drive's index.
    pub fn worst_peak(&self) -> (f64, usize) {
        self.peak_pct.iter().enumerate().fold(
            (0.0f64, 0),
            |(m, i), (d, p)| if *p > m { (*p, d) } else { (m, i) },
        )
    }
}

/// One play's report.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlayReport {
    /// From 1.
    pub play_index: u64,
    pub kind: PlayKind,
    pub rung_db: f64,
    /// Plays at this rung, this one counted.
    pub plays_at_rung: u32,
    pub verdict: PlayVerdict,
    pub readings: Readings,
    /// A guard changed the law's drive before it played.
    pub limited: bool,
    /// The law's misses in a row after this play's call, and the last miss's
    /// reason.
    pub law_misses: u32,
    pub law_fault: Option<String>,
    /// What ended the play early, if anything did.
    pub trip: Option<Trip>,
    /// The alarms the play raised (an envelope alarm, an input near its
    /// range), each with its channel, frame and value: shown, never ending
    /// the play.
    pub alarms: Vec<Trip>,
    /// The law call after this play: its diagnostics.
    pub law_call: Option<LawCallReport>,
    /// The pipeline lag the play was aligned by, frames.
    pub lag_frames: usize,
    /// The rms over every drive and frame of the drive the play was given,
    /// at full level (before the rung's scale), V: one play's drive against
    /// another's whatever their rungs. `None` for a report from before it was
    /// kept.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub full_level_drive_rms: Option<f64>,
    /// The unseen drive of the drive as played, read before the play (the
    /// drive outside the band alone with as many controls as drives or
    /// more). `None` for a report from before it was kept, or when the
    /// reading could not be made (with more drives than controls, the model
    /// gave no split).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unseen_drive: Option<UnseenDrive>,
}

/// One law call's diagnostics, for the run record.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LawCallReport {
    /// `seed` or `iterate`.
    pub call: String,
    /// Seconds it took on the law clock, and its budget.
    pub took_s: f64,
    pub budget_s: f64,
    /// Whether the answer was used; the miss's reason when it was not.
    pub used: bool,
    pub miss: Option<String>,
    /// The segment that missed, when the call was split.
    pub miss_segment: Option<usize>,
    /// The values the law reported, each segment's in order.
    pub values: Vec<crate::law::LawValue>,
    /// The model report, when the law gave one (the first segment's).
    pub model_report: Option<Vec<crate::play::ModelChange>>,
    /// The law's own fault flag (shown, never relied on).
    pub law_flagged: bool,
    /// Which of the controller's limits changed the answer: `line_rise`,
    /// `peak_rise`.
    pub limited_by: Vec<String>,
    /// The candidate's peak rise against the drive in force, dB, measured
    /// after the rest taper and the line cap, before the peak cap.
    pub peak_rise_db: Option<f64>,
    /// The candidate's largest line rise against the drive in force, dB,
    /// measured on the answer tapered to rest, before the line cap: not the
    /// law's answer as it came ([`crate::rest::LineCap::asked_db`]).
    pub line_rise_db: Option<f64>,
}

/// What tripped.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TripKind {
    /// A control left its abort band.
    Envelope,
    /// A limit channel's peak over its bound.
    LimitPeak,
    /// A limit channel's running rms over its bound.
    LimitRms,
    /// A drive over its ceiling.
    DriveVpk,
    /// An input overloaded.
    InputOverload,
    /// A channel's response was lost.
    ResponseLost,
    /// The play's alignment drifted past its limit.
    Alignment,
    /// Plays in a row at one rung, each worse.
    Divergence,
    /// A rung spent its plays without a pass.
    NotConverged,
    /// The law gave no usable drive too many times in a row.
    LawFault,
    /// The unseen drive's share of the drive's energy over its stop: the
    /// play was not sent.
    UnseenShare,
    /// The unseen drive's peak on a drive over its stop, as a share of the
    /// drive's ceiling: the play was not sent.
    UnseenPeak,
    /// The operator aborted the play.
    Operator,
    /// The station failed or ended the play itself (the run's detail says
    /// how).
    Station,
}

impl TripKind {
    /// The stable wire name.
    pub fn as_str(self) -> &'static str {
        match self {
            TripKind::Envelope => "envelope",
            TripKind::LimitPeak => "limit_peak",
            TripKind::LimitRms => "limit_rms",
            TripKind::DriveVpk => "drive_vpk",
            TripKind::InputOverload => "input_overload",
            TripKind::ResponseLost => "response_lost",
            TripKind::Alignment => "alignment",
            TripKind::Divergence => "divergence",
            TripKind::NotConverged => "not_converged",
            TripKind::LawFault => "law_fault",
            TripKind::UnseenShare => "unseen_share",
            TripKind::UnseenPeak => "unseen_peak",
            TripKind::Operator => "operator",
            TripKind::Station => "station",
        }
    }
}

/// A trip, naming the channel at fault where one is.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Trip {
    pub kind: TripKind,
    /// The channel's id in the station's table; `None` for a trip of the
    /// whole run (divergence, not converged, law fault).
    pub channel: Option<String>,
    /// The value that tripped and its bound, in the channel's units.
    pub value: f64,
    pub bound: f64,
    /// The record frame it tripped at, when found during a play.
    pub at_frame: Option<usize>,
    /// On an envelope trip, the play's worst excursion against the abort
    /// band, over every control from the play's start to the end of the
    /// block that tripped; `value` and `bound` above are the sample that
    /// tripped. `None` for any other trip.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub worst: Option<Excursion>,
}

/// One sample's excursion against its band.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Excursion {
    /// The control's id in the station's table.
    pub channel: String,
    /// The error about the mean and the abort band it was judged against,
    /// in the control's units.
    pub value: f64,
    pub bound: f64,
    /// The record frame.
    pub at_frame: usize,
}

impl Excursion {
    /// How far over its band, as a ratio of the band.
    pub fn ratio(&self) -> f64 {
        self.value / self.bound
    }
}

/// How a run ended.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Completed,
    OperatorStop,
    OperatorAbort,
    SafeStop,
    Aborted,
    NotConverged,
    LawFault,
    Fault,
}

/// Why the engine refused.
#[derive(Debug, Clone, PartialEq)]
pub enum EngineError {
    /// The function is not built in this version.
    NotBuilt(&'static str),
    /// The configuration, the reference or the channel table was refused.
    Config(String),
    /// The configuration was refused at one key (its path, `ladder.rungs_db`).
    ConfigAt(String, String),
    /// The call does not fit the run's state.
    WrongState(RunState, Phase),
    /// The station refused or failed.
    Station(String),
    /// A hold answer was refused.
    Hold(String),
    /// The law's setup was refused.
    Setup(SetupError),
    /// The law does not accept the run.
    Law(LawError),
    /// An operator's move on the ladder was refused.
    Ladder(String),
    /// The unseen drive's stop refused the play: it was not sent.
    UnseenDrive(String),
}

impl EngineError {
    /// The stable name: `not_built`, or the broken rule's name.
    pub fn reason(&self) -> &'static str {
        match self {
            EngineError::NotBuilt(_) => "not_built",
            EngineError::Config(_) | EngineError::ConfigAt(..) => "config_invalid",
            EngineError::WrongState(..) => "wrong_state",
            EngineError::Station(_) => "station",
            EngineError::Hold(_) => "hold_answer",
            EngineError::Setup(e) => e.rule.as_str(),
            EngineError::Law(e) => e.rule.as_str(),
            EngineError::Ladder(_) => "ladder_move",
            EngineError::UnseenDrive(_) => "unseen_drive",
        }
    }
}

impl fmt::Display for EngineError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            EngineError::NotBuilt(what) => write!(
                f,
                "the MIMO TWR engine's {what} is not built in this version of the controller"
            ),
            EngineError::Config(m) | EngineError::ConfigAt(_, m) => {
                write!(f, "the run's setup was refused: {m}")
            }
            EngineError::WrongState(s, p) => write!(f, "not possible in state {s:?}, {p:?}"),
            EngineError::Station(m) => write!(f, "the station: {m}"),
            EngineError::Hold(m) => write!(f, "the hold answer was refused: {m}"),
            EngineError::Setup(e) => write!(f, "the setup was refused: {e}"),
            EngineError::Law(e) => write!(f, "the law does not accept the run: {e}"),
            EngineError::Ladder(m) => write!(f, "the ladder move was refused: {m}"),
            EngineError::UnseenDrive(m) => write!(f, "{m}"),
        }
    }
}

impl std::error::Error for EngineError {}

impl From<SetupError> for EngineError {
    fn from(e: SetupError) -> Self {
        EngineError::Setup(e)
    }
}

impl From<LawError> for EngineError {
    fn from(e: LawError) -> Self {
        EngineError::Law(e)
    }
}
