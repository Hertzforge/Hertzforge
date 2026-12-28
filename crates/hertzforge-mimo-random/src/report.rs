//! States, events, trips, the live status and the end-of-run report data.
//!
//! The shapes follow the single-output module's `report` (an event log of every
//! state change, trip and note; a trip record with the level and loop it fired
//! at; a serde status and report), with the states, trips and readouts a
//! multiple-output run has.

use crate::guards::{OutputFault, OutputRepair};
use serde::{Deserialize, Serialize};

/// The run's state. `Idle -> Feasibility -> NoiseFloor -> SysId -> Gate -> Predict
/// -> Engaged -> FullLevel -> Stopped`, `Aborted` from any running state.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MimoState {
    /// Nothing started.
    Idle,
    /// Feasibility assessed and the run held: a drive's shaker would be exceeded.
    /// `override_with` releases it.
    Feasibility,
    /// Armed; the noise floor (drives off) is next.
    NoiseFloor,
    /// The noise floor is measured; system identification is next.
    SysId,
    /// Identification done; the gates are on screen. `proceed` (or an override
    /// when a gate failed) goes on to the prediction.
    Gate,
    /// The law's first drive is predicted; `proceed` (or an override when a
    /// prediction breaches a ceiling) engages.
    Predict,
    /// The loop runs and the level schedule climbs.
    Engaged,
    /// At full level.
    FullLevel,
    /// Stopped cleanly (operator, duration, or a law fault).
    Stopped,
    /// A protection tripped; the drive went to zero at once.
    Aborted,
}

impl MimoState {
    /// True while something may be driving.
    pub fn is_running(self) -> bool {
        matches!(
            self,
            MimoState::NoiseFloor
                | MimoState::SysId
                | MimoState::Gate
                | MimoState::Predict
                | MimoState::Engaged
                | MimoState::FullLevel
        )
    }

    /// True once the run has ended.
    pub fn is_terminal(self) -> bool {
        matches!(self, MimoState::Stopped | MimoState::Aborted)
    }
}

/// Why the core did not use one law call's output.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MimoFaultReason {
    /// The law reported an error.
    Error,
    /// The law panicked; the core caught it.
    Panicked,
    /// The call took longer than its budget.
    OverBudget,
    /// The drive broke an output rule.
    BadOutput(OutputFault),
}

impl MimoFaultReason {
    /// In plain words, said of the law.
    pub fn words(self) -> &'static str {
        match self {
            MimoFaultReason::Error => "it reported an error",
            MimoFaultReason::Panicked => "it failed while computing",
            MimoFaultReason::OverBudget => "it took longer than its time budget",
            MimoFaultReason::BadOutput(f) => f.words(),
        }
    }
}

/// The error the core's divergence judgement counted.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DivergenceMeasure {
    /// The rms over the band's lines of each line's dB error: a law that controls
    /// every line. A record written before the measure was recorded reads as this.
    #[default]
    Lines,
    /// The rms over the law's bands of each band's dB error, the band's response
    /// summed over its lines before the dB: a law that declares its bands.
    Bands,
}

/// The protection that ended a run, or the law fault that stopped it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MimoTripKind {
    /// A control's PSD left its abort lines on too many lines.
    Envelope {
        /// Index in the control space.
        control: usize,
        /// Lines, or bands when `bands` is set, outside the abort lines.
        abort_lines: usize,
        /// Lines (or bands) on the control judged against an abort limit.
        #[serde(default)]
        judged: usize,
        worst_db: f64,
        /// The bands to the octave the envelope was judged on; absent when it was
        /// judged line by line.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        bands: Option<usize>,
    },
    /// The core's own judgement: a control's in-band error grew loop after loop.
    Divergence {
        control: usize,
        consecutive_loops: u32,
        error_db: f64,
        /// The error that was judged: line by line, or in the law's bands.
        #[serde(default)]
        measure: DivergenceMeasure,
    },
    /// The change cap held a drive back on `lines` lines for
    /// `consecutive_loops` loops running: the law asks for more change than the
    /// core allows, loop after loop.
    CapDivergence {
        drive: usize,
        lines: usize,
        consecutive_loops: u32,
    },
    /// A tri-field kinematic abort on an input channel.
    Kinematic {
        channel_index: u32,
        axis: String,
        value: f64,
        limit: f64,
    },
    /// A drive's realized rms reached its abort level.
    DriveVrms {
        /// Index among the drives.
        drive: usize,
        channel_index: u32,
        realized_vrms: f64,
        limit_vrms: f64,
    },
    /// A limit channel's measured PSD went past its ceiling plus the abort margin.
    Limit {
        channel_index: u32,
        line: usize,
        over_db: f64,
    },
    /// A virtual limit's measured PSD went past its ceiling plus the abort margin.
    VirtualLimit {
        label: String,
        line: usize,
        over_db: f64,
    },
    /// The law stopped producing a usable drive; the run took its controlled
    /// stop (not an abort: the drive in force was sound).
    LawFault {
        reason: MimoFaultReason,
        consecutive: u32,
    },
    /// The plant loop faulted (a stalled input, a lost link, an underrun).
    Plant { message: String },
}

/// A count of what the envelope judged, in words: "10 lines", or "3 1/6-octave
/// bands" when it was judged on bands.
pub fn counted(n: usize, bands: Option<usize>) -> String {
    let s = if n == 1 { "" } else { "s" };
    match bands {
        None => format!("{n} line{s}"),
        Some(1) => format!("{n} octave band{s}"),
        Some(per) => format!("{n} 1/{per}-octave band{s}"),
    }
}

/// A controlled quantity by its label, or by its position where it has none.
pub fn control_named(labels: &[String], i: usize) -> String {
    match labels.get(i).filter(|l| !l.trim().is_empty()) {
        Some(label) => label.clone(),
        None => format!("Control {i}"),
    }
}

impl MimoTripKind {
    /// The trip in a sentence for the operator, its control by position.
    pub fn words(&self) -> String {
        self.words_with(&[])
    }

    /// The trip in a sentence for the operator, its control called by its label in
    /// `labels`, the controlled quantities in order.
    pub fn words_with(&self, labels: &[String]) -> String {
        let named = |i: usize| control_named(labels, i);
        match self {
            MimoTripKind::Envelope {
                control,
                abort_lines,
                judged,
                worst_db,
                bands,
            } => format!(
                "{} was outside its abort lines on {abort_lines} of {} \
                 (worst {worst_db:+.1} dB).",
                named(*control),
                counted(*judged, *bands)
            ),
            MimoTripKind::Divergence {
                control,
                consecutive_loops,
                error_db,
                measure,
            } => {
                let error = match measure {
                    DivergenceMeasure::Lines => "error",
                    DivergenceMeasure::Bands => "error in the control law's bands",
                };
                format!(
                    "{}'s {error} did not come down for {consecutive_loops} loops in a row: \
                     {error_db:.1} dB rms over the band in the last loop alone, not averaged \
                     with those before it. How many loops it waits is \"Diverging loops to \
                     abort\", under Divergence Abort.",
                    named(*control)
                )
            }
            MimoTripKind::CapDivergence {
                drive,
                lines,
                consecutive_loops,
            } => format!(
                "The change cap held drive {drive} back on {lines} lines for \
                 {consecutive_loops} loops in a row: the control law asked for more change \
                 than the core allows."
            ),
            MimoTripKind::Kinematic {
                channel_index,
                axis,
                value,
                limit,
            } => format!(
                "Kinematic abort on channel {channel_index}: {axis} {value:.3} against {limit:.3}."
            ),
            MimoTripKind::DriveVrms {
                drive,
                channel_index,
                realized_vrms,
                limit_vrms,
            } => format!(
                "Drive {drive} (channel {channel_index}) reached {realized_vrms:.3} V rms against \
                 its {limit_vrms:.3} V abort."
            ),
            MimoTripKind::Limit {
                channel_index,
                line,
                over_db,
            } => format!(
                "Limit channel {channel_index} was {over_db:.1} dB over its ceiling on line {line}."
            ),
            MimoTripKind::VirtualLimit {
                label,
                line,
                over_db,
            } => format!(
                "Virtual limit \"{label}\" was {over_db:.1} dB over its ceiling on line {line}."
            ),
            MimoTripKind::LawFault {
                reason,
                consecutive,
            } => format!(
                "The control law did not produce a usable drive for {consecutive} loops in a row \
                 ({}); the run stopped.",
                reason.words()
            ),
            MimoTripKind::Plant { message } => format!("The station loop faulted: {message}."),
        }
    }
}

/// A trip with where it happened.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MimoTripRecord {
    pub kind: MimoTripKind,
    pub at_level_db: f64,
    pub at_loop: u64,
}

/// One event.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MimoEventKind {
    StateChange {
        from: MimoState,
        to: MimoState,
    },
    LevelChange {
        from_db: f64,
        to_db: f64,
        auto: bool,
    },
    Override {
        what: String,
        ack: String,
    },
    EnvelopeAlarm {
        control: usize,
        /// Lines, or bands when `bands` is set, outside the alarm lines.
        lines: usize,
        worst_db: f64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        bands: Option<usize>,
    },
    OverloadLatch {
        channel_index: u32,
    },
    LawMiss {
        reason: MimoFaultReason,
        detail: String,
    },
    Trip {
        record: MimoTripRecord,
    },
    Record {
        path: String,
    },
    Note {
        text: String,
    },
    /// The station ended the run because somebody asked for it. Not a trip: nothing
    /// faulted.
    RequestedEnd {
        /// The run's abort, at once; otherwise its stop, ramped.
        abort: bool,
    },
    /// A control taken out of control at the gate (low coherence, say): measured
    /// and recorded as a monitor from then on, the reference reduced to the rest.
    ControlExcluded {
        channel_index: u32,
        ack: String,
    },
}

/// Whether `fault`, a station's error as a loop passed it on, is only the run's own abort
/// (`Some(true)`) or stop (`Some(false)`) reaching it.
pub fn requested_end(fault: &str) -> Option<bool> {
    hertzforge_hal::HalError::is_run_signal(fault).map(|kind| kind == "abort")
}

/// A requested end in words.
pub fn requested_end_words(abort: bool) -> &'static str {
    match abort {
        true => "The run's abort was asked for, and the station stopped the drives at once.",
        false => "The run's stop was asked for, and the station ramped the drives down.",
    }
}

/// A timestamped event.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MimoEvent {
    pub seq: u64,
    pub unix_secs: u64,
    pub kind: MimoEventKind,
}

/// The run's event log.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MimoEventLog {
    events: Vec<MimoEvent>,
}

impl MimoEventLog {
    pub fn push(&mut self, kind: MimoEventKind) {
        let unix_secs = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let seq = self.events.len() as u64;
        self.events.push(MimoEvent {
            seq,
            unix_secs,
            kind,
        });
    }

    pub fn events(&self) -> &[MimoEvent] {
        &self.events
    }
}

/// One drive's feasibility verdict.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DriveFeasibilityRow {
    pub drive: usize,
    pub channel_index: u32,
    /// `Pass`, `Advisory`, `Exceeded` or `NotEvaluated`.
    pub verdict: String,
    pub detail: String,
}

/// The identification gates (design 2 step 5).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GateReport {
    /// Each control's mean multiple coherence over the band (control space).
    pub coherence: Vec<f64>,
    pub coherence_threshold: f64,
    /// Controls below the threshold.
    pub low_coherence: Vec<usize>,
    /// Lines whose condition number is above the threshold.
    pub ill_conditioned_lines: Vec<usize>,
    pub condition_threshold: f64,
    /// Largest condition number in the band.
    pub worst_condition: f64,
    pub passed: bool,
}

/// The prediction before engagement (design 2 step 6).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Prediction {
    /// Predicted rms per physical drive at full level, volts.
    pub drive_rms: Vec<f64>,
    /// Each drive's ceiling, volts rms.
    pub ceilings: Vec<f64>,
    /// Drives whose prediction is over the ceiling.
    pub breaches: Vec<usize>,
    /// Predicted in-band rms error per control (control space), dB.
    pub error_db: Vec<f64>,
    /// Times the prediction was iterated (0: the law's seed alone).
    pub iterations: u32,
    /// True when there are more controls than drives, so the achievable reference
    /// `P G_ref P^H` is shown.
    pub has_achievable: bool,
    /// In-band rms difference between the reference and its achievable part, dB,
    /// per control (0 for a square plant).
    pub unreachable_db: Vec<f64>,
    /// Predicted rms acceleration at each drive's shaker at full level, in the
    /// controls' unit: the response of the physical control that drive moves most
    /// (the largest in-band identification FRF), from the identification FRF and
    /// the predicted drive as played.
    #[serde(default)]
    pub drive_accel_rms: Vec<f64>,
    /// The physical control (position in the setup's control order) each drive's
    /// acceleration is read at.
    #[serde(default)]
    pub accel_control: Vec<usize>,
    /// Each drive's shaker against that predicted acceleration (rather than the
    /// rigid-body estimate the run armed on).
    #[serde(default)]
    pub feasibility: Vec<DriveFeasibilityRow>,
}

/// The law's identity line.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LawLine {
    pub id: String,
    pub name: String,
    pub version: String,
    /// The law file's SHA-256; empty for a built-in law.
    pub sha256: String,
    /// `key=value` per parameter.
    pub parameters: Vec<String>,
}

/// Milliseconds one loop spent in each stage.
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct LoopTiming {
    pub estimate_ms: f64,
    pub law_ms: f64,
    pub guards_ms: f64,
    pub synth_ms: f64,
    pub plant_ms: f64,
}

/// What the guards did on the last loop.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct GuardSummary {
    pub repair: OutputRepair,
    /// Drive-lines held by the change cap.
    pub capped: usize,
    /// Drive-lines scaled by a voltage ceiling.
    pub ceiling_bound: usize,
    /// Lines scaled down by response limiting.
    pub limited_lines: usize,
    /// Largest change a drive's PSD asked for, dB.
    pub peak_change_db: f64,
    /// The virtual limits whose prediction was over its ceiling; absent when none
    /// was.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub virtual_limits: Vec<VirtualLimitActed>,
}

/// Where one virtual limit acted on one loop: the lines its predicted PSD was over
/// its ceiling, before the drive was scaled down there.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct VirtualLimitActed {
    pub label: String,
    pub lines: usize,
    pub first_line: usize,
    pub last_line: usize,
    pub worst_line: usize,
    /// The prediction over the ceiling on `worst_line`, dB; `None` when it was not a
    /// finite number.
    pub worst_over_db: Option<f64>,
}

/// Counts the law guards keep over the run.
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct LawStats {
    pub calls: u64,
    pub misses: u64,
    pub capped_drive_lines: u64,
    pub repaired_lines: u64,
}

/// The live status (design 10, `mimo_random.status`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MimoStatus {
    pub state: MimoState,
    pub level_db: f64,
    pub target_level_db: f64,
    pub loop_index: u64,
    /// In-band rms error per control (control space), dB; empty before the loop.
    pub error_db: Vec<f64>,
    pub gate: Option<GateReport>,
    pub prediction: Option<Prediction>,
    pub guards: GuardSummary,
    pub law: Option<LawLine>,
    pub law_stats: LawStats,
    pub faults: Vec<String>,
    pub trip: Option<MimoTripRecord>,
    pub timing: LoopTiming,
    /// Each drive's realized rms on the last loop, volts.
    pub drive_rms: Vec<f64>,
    /// Inputs whose overload latched, by channel index.
    pub overloads: Vec<u32>,
}

/// The identification summary in the report.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct IdentSummary {
    /// The rms each drive played, volts.
    pub drive_vrms: Vec<f64>,
    /// The controls' in-band rms relative to the reference, dB.
    pub level_db: f64,
    pub frames: usize,
    pub steps: usize,
    /// The setup hash the set is saved under.
    pub setup_hash: String,
    /// True when the set was loaded from an earlier run rather than measured.
    pub loaded: bool,
}

/// The report data at the end of a run.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MimoReport {
    pub law: Option<LawLine>,
    pub identification: Option<IdentSummary>,
    pub gate: Option<GateReport>,
    pub prediction: Option<Prediction>,
    pub feasibility: Vec<DriveFeasibilityRow>,
    /// Final in-band rms error per control (control space), dB.
    pub final_error_db: Vec<f64>,
    /// Final worst in-band line error per control, dB.
    pub final_worst_db: Vec<f64>,
    pub loops: u64,
    pub loops_at_full_level: u64,
    pub trip: Option<MimoTripRecord>,
    pub law_stats: LawStats,
    pub final_state: MimoState,
    pub seed: u64,
    pub events: Vec<MimoEvent>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_trip_calls_its_control_by_its_label_and_says_which_error_it_read() {
        let trip = MimoTripKind::Divergence {
            control: 1,
            consecutive_loops: 5,
            error_db: 3.41,
            measure: DivergenceMeasure::Lines,
        };
        let labels = ["104Z+".to_owned(), "103Z+".to_owned()];
        let said = trip.words_with(&labels);
        assert!(
            said.starts_with("103Z+'s error did not come down for 5 loops"),
            "{said}"
        );
        assert!(
            said.contains("3.4 dB rms") && said.contains("last loop alone"),
            "{said}"
        );
        assert!(said.contains("Diverging loops to abort"), "{said}");
        assert!(trip.words().starts_with("Control 1's error"));
    }
}
