//! What a MIMO TWR run shows: `mimo_twr.state` (schema/PROTOCOL.md, "MIMO TWR
//! Run State"), the play rows of `mimo_twr.plays`, and `mimo_twr.live`.

use crate::protocol::num;
use crate::shock::view::StationRef;
use hertzforge_mimo_twr::{Phase, PlayReport, Prediction, Trip};
use serde_json::{json, Value};

/// A run's state on the wire.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MtState {
    Configured,
    Blocked,
    Armed,
    Running,
    Held,
    Review,
    Stopping,
    Finished,
}

impl MtState {
    pub fn name(self) -> &'static str {
        match self {
            MtState::Configured => "configured",
            MtState::Blocked => "blocked",
            MtState::Armed => "armed",
            MtState::Running => "running",
            MtState::Held => "held",
            MtState::Review => "review",
            MtState::Stopping => "stopping",
            MtState::Finished => "finished",
        }
    }

    /// Live: armed, running, held, in review or stopping.
    pub fn is_live(self) -> bool {
        matches!(
            self,
            MtState::Armed | MtState::Running | MtState::Held | MtState::Review | MtState::Stopping
        )
    }

    /// Past arming: no second arm.
    pub fn is_busy(self) -> bool {
        matches!(
            self,
            MtState::Running | MtState::Held | MtState::Review | MtState::Stopping
        )
    }
}

/// The wire name of an engine phase.
pub fn phase_name(p: Phase) -> &'static str {
    match p {
        Phase::Idle => "idle",
        Phase::FeasibilityBlocked => "feasibility_blocked",
        Phase::Armed => "armed",
        Phase::Sysid => "sysid",
        Phase::Predicting => "predicting",
        Phase::CoherenceHold => "coherence_hold",
        Phase::PredictionHold => "prediction_hold",
        Phase::UnseenDriveHold => "unseen_drive_hold",
        Phase::AwaitingReview => "awaiting_review",
        Phase::Iterating => "iterating",
        Phase::Playing => "playing",
        Phase::Waiting => "waiting",
        Phase::Holding => "holding",
        Phase::Stopping => "stopping",
        Phase::Stopped => "stopped",
        Phase::Aborted => "aborted",
    }
}

/// How the run ended.
#[derive(Debug, Clone, PartialEq)]
pub struct End {
    pub outcome: &'static str,
    pub reason: String,
    pub message: String,
    pub trip: Option<Trip>,
    pub at_s: Option<f64>,
}

impl End {
    pub fn to_json(&self) -> Value {
        json!({"outcome": self.outcome, "reason": self.reason, "message": self.message,
               "trip": self.trip.as_ref().map_or(Value::Null, trip_json),
               "at_s": self.at_s.map(num)})
    }
}

pub fn trip_json(t: &Trip) -> Value {
    let mut v = json!({"kind": t.kind.as_str(), "channel": t.channel, "value": num(t.value),
                       "bound": num(t.bound), "at_frame": t.at_frame});
    // An envelope trip carries the play's worst excursion, which may be
    // another control's, judged to the end of the record.
    if let Some(w) = &t.worst {
        v["worst"] = json!({"channel": w.channel, "value": num(w.value),
                            "bound": num(w.bound), "at_frame": w.at_frame});
    }
    v
}

/// The play counts.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Plays {
    pub done: u64,
    pub at_rung: u32,
    pub of_rung: u32,
    pub repeats: u64,
    /// `None` for repeats by duration.
    pub of_repeats: Option<u64>,
}

/// The run as the service shows it.
#[derive(Debug, Clone)]
pub struct MtView {
    pub run_id: String,
    pub title: String,
    pub state: MtState,
    pub phase: &'static str,
    pub source: Option<&'static str>,
    pub station: StationRef,
    /// The simulator structure, on the simulator.
    pub structure: Option<String>,
    pub fs_hz: f64,
    pub record_len: usize,
    pub section_start: usize,
    pub section_len: usize,
    pub actual: bool,
    pub shape: &'static str,
    pub controls: usize,
    pub drives: usize,
    pub limits: usize,
    pub monitors: usize,
    pub mode: &'static str,
    pub levels_db: Vec<f64>,
    /// The levels whose alarms or aborts are switched off.
    pub levels_off: crate::level_switches::LevelsOff,
    pub level_db: Option<f64>,
    pub rung: Option<usize>,
    pub plays: Plays,
    pub t_s: Option<f64>,
    pub alarm: bool,
    pub identification: Option<Value>,
    pub prediction: Option<Value>,
    pub segmenting: Value,
    pub last_play: Option<Value>,
    pub law: Value,
    pub misses: u32,
    pub end: Option<End>,
    /// From arm until the run has finished and been published once more.
    pub streaming: bool,
    pub record: Option<Value>,
    /// Frames the station has delivered in the play in flight, and of how many.
    pub progress: Option<(u64, u64)>,
    /// The unseen drive's hold in force: the play it refused, why, and the
    /// choices it offers.
    pub unseen_hold: Option<Value>,
}

/// `mimo_twr.state`: the run's view, or the unconfigured state, which carries
/// every member of a run's, empty, as TWR's does.
pub fn state_json(v: Option<&MtView>) -> Value {
    let Some(v) = v else {
        return json!({
            "run_id": null, "state": "unconfigured", "phase": "idle", "title": "",
            "source": null, "station": null, "structure": null, "grid": null,
            "clock": "unknown", "shape": null, "controls": 0, "drives": 0, "limits": 0,
            "monitors": 0, "mode": "auto", "levels_db": [], "level_db": null, "rung": null,
            "plays": plays_json(&Plays::default()), "progress": null, "t_s": null,
            "alarm": false, "identification": null, "prediction": null, "segmenting": null,
            "last_play": null, "law": null, "misses": 0, "record": null, "end": null,
            "unseen_hold": null,
        });
    };
    v.levels_off.described(json!({
        "run_id": v.run_id, "state": v.state.name(), "phase": v.phase, "title": v.title,
        "source": v.source, "station": {"kind": v.station.kind, "class": v.station.class,
            "devices": v.station.devices.iter().map(|(id, sn)| json!({"id": id, "serial": sn}))
                .collect::<Vec<_>>()},
        "structure": v.structure,
        "grid": {"fs_hz": num(v.fs_hz), "record_len": v.record_len,
                 "df_hz": num(v.fs_hz / v.record_len.max(1) as f64),
                 "record_s": num(v.record_len as f64 / v.fs_hz),
                 "section_start": v.section_start, "section_len": v.section_len,
                 "actual": v.actual},
        "clock": "shared",
        "shape": v.shape, "controls": v.controls, "drives": v.drives, "limits": v.limits,
        "monitors": v.monitors, "mode": v.mode,
        "levels_db": v.levels_db.iter().map(|x| num(*x)).collect::<Vec<_>>(),
        "level_db": v.level_db.map(num), "rung": v.rung,
        "plays": plays_json(&v.plays),
        "progress": v.progress.map(|(d, o)| json!({"frames": d, "of": o})),
        "t_s": v.t_s.map(num), "alarm": v.alarm,
        "identification": v.identification, "prediction": v.prediction,
        "segmenting": v.segmenting, "last_play": v.last_play, "law": v.law,
        "misses": v.misses,
        "record": v.record,
        "end": v.end.as_ref().map_or(Value::Null, End::to_json),
        "unseen_hold": v.unseen_hold,
    }))
}

/// The unseen drive's readings of one drive: its share of the drive's
/// energy in band, percent, and each drive's peak, in volts and percent of
/// its ceiling.
pub fn unseen_json(u: &hertzforge_mimo_twr::UnseenDrive) -> Value {
    json!({"share_pct": num(u.share_pct),
           "peak_v": u.peak_v.iter().map(|x| num(*x)).collect::<Vec<_>>(),
           "peak_pct": u.peak_pct.iter().map(|x| num(*x)).collect::<Vec<_>>()})
}

/// The unseen drive's hold: the play it refused (`play`, its index had it
/// been sent, at `level_db`), the limit it broke (`trip`), the reading of the
/// refused drive (`reading`, null when it could not be taken), the reason in
/// words and the choices it offers, in the order offered.
pub fn unseen_hold_json(h: &hertzforge_mimo_twr::UnseenHold, message: String) -> Value {
    json!({"play": h.play_index, "level_db": num(h.rung_db), "trip": trip_json(&h.trip),
           "reading": h.reading.as_ref().map_or(Value::Null, unseen_json),
           "message": message,
           "choices": h.choices.iter().map(|c| c.as_str()).collect::<Vec<_>>()})
}

/// What decides whether `mimo_twr.state` is sent again: everything but the clock.
pub fn state_key(v: Option<&MtView>) -> String {
    let mut s = state_json(v);
    if let Value::Object(m) = &mut s {
        m.remove("t_s");
        m.remove("progress");
    }
    s.to_string()
}

fn plays_json(p: &Plays) -> Value {
    json!({"done": p.done, "at_rung": p.at_rung, "of_rung": p.of_rung,
           "repeats": p.repeats, "of_repeats": p.of_repeats})
}

/// The play in flight: its index, its kind and the frames the station has
/// delivered of it; null between plays.
fn in_flight_json(v: &MtView) -> Value {
    v.progress.map_or(Value::Null, |(d, o)| {
        json!({"index": v.plays.done,
               "kind": if v.phase == "playing" { "repeat" } else { "play" },
               "frames_done": d, "frames": o})
    })
}

/// `mimo_twr.live` with its `views`: the first control's scope while a play
/// is in flight, else none.
pub fn live_json(v: &MtView, views: Vec<Value>) -> Value {
    json!({"run_id": v.run_id, "source": v.source, "state": v.state.name(), "phase": v.phase,
           "mode": v.mode, "t_s": v.t_s.map(num), "level_db": v.level_db.map(num),
           "rung": v.rung,
           "plays": plays_json(&v.plays),
           "play": in_flight_json(v),
           "last": v.last_play.as_ref().map_or(Value::Null, |p| p["verdict"].clone()),
           "views": views})
}

fn readings_json(r: &hertzforge_mimo_twr::ChannelReadings) -> Value {
    json!({"channel": r.channel, "passed": r.verdict.passed,
           "rms_error_pct": num(r.verdict.rms_error_pct),
           "peak_error_pct": num(r.verdict.peak_error_pct),
           "spectral_error_db": num(r.verdict.spectral_error_db),
           "short_time_rms_db": num(r.short_time_rms_db), "correlation": num(r.correlation)})
}

/// What the service knows of a play beyond the engine's report of it: what it
/// drove, where it started on the station's clock and how long it was.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct PlayFacts {
    /// Each drive's peak as played, volts.
    pub drive_vpk: Vec<f64>,
    /// Each limit channel's measured peak about its mean; `None` while the
    /// engine does not report it.
    pub limit_peak: Vec<Option<f64>>,
    /// The station frame the play started at, when the station counts them.
    pub start_frame: Option<u64>,
    /// The play's record, frames.
    pub frames: usize,
    pub fs_hz: f64,
    /// The law calls behind the play's drive: the segments a law file is
    /// called in, else 1.
    pub segments: usize,
}

/// Each drive's peak, volts, of a drive `drives * record_len` at full level
/// played `rung_db` under it.
pub fn drive_peaks(drive_full: &[f64], drives: usize, rung_db: f64) -> Vec<f64> {
    let s = 10f64.powf(rung_db / 20.0);
    let n = drive_full.len().checked_div(drives).unwrap_or(0);
    (0..drives)
        .map(|d| {
            drive_full[d * n..(d + 1) * n]
                .iter()
                .fold(0.0f64, |m, v| m.max(v.abs()))
                * s
        })
        .collect()
}

/// Each of `count` channels' peak in `data` (`count * frames`): its largest
/// magnitude, or about its mean when `about_mean`.
pub fn record_peaks(data: &[f64], count: usize, about_mean: bool) -> Vec<f64> {
    let n = data.len().checked_div(count).unwrap_or(0);
    (0..count)
        .map(|k| {
            let x = &data[k * n..(k + 1) * n];
            let m = if about_mean {
                x.iter().sum::<f64>() / n.max(1) as f64
            } else {
                0.0
            };
            x.iter().fold(0.0f64, |a, v| a.max((v - m).abs()))
        })
        .collect()
}

/// One play's row.
pub fn play_row(p: &PlayReport, levels_db: &[f64], facts: &PlayFacts) -> Value {
    let kind = match p.kind {
        hertzforge_mimo_twr::PlayKind::Repeat => "repeat",
        _ => "play",
    };
    let rung = levels_db.iter().position(|x| (x - p.rung_db).abs() < 1e-9);
    let law = p.law_call.as_ref().map_or(Value::Null, |c| {
        json!({"used": c.used, "miss": c.miss, "miss_segment": c.miss_segment,
               "call": c.call, "segments": facts.segments, "call_ms": num(c.took_s * 1e3),
               "values": c.values.iter().map(|v| (v.key.clone(), num(v.value)))
                   .collect::<serde_json::Map<_, _>>(),
               "model_changed_lines": c.model_report.as_ref().map(|m| m.len()),
               "law_flagged": c.law_flagged})
    });
    json!({
        "index": p.play_index.saturating_sub(1), "kind": kind, "seed": p.kind == hertzforge_mimo_twr::PlayKind::Seed,
        "rung_db": num(p.rung_db), "rung": rung, "plays_at_rung": p.plays_at_rung,
        "verdict": {"passed": p.verdict.passed,
                    "global_rms_error_pct": num(p.verdict.global_rms_error_pct),
                    "controls": p.readings.controls.iter().map(readings_json).collect::<Vec<_>>()},
        "monitors": p.readings.monitors.iter().map(readings_json).collect::<Vec<_>>(),
        "readings": {"opposition_ratio": num(p.readings.opposition_ratio),
                     "max_drive_share_pct": num(p.readings.max_drive_share_pct),
                     "condition_max": num(p.readings.condition_max)},
        "limited": p.limited,
        "drive_vpk": facts.drive_vpk.iter().map(|x| num(*x)).collect::<Vec<_>>(),
        "limit_peak": facts.limit_peak.iter().map(|x| x.map(num)).collect::<Vec<_>>(),
        "law_misses": p.law_misses, "law_fault": p.law_fault,
        "law": law,
        "trip": p.trip.as_ref().map_or(Value::Null, trip_json),
        "alarms": p.alarms.iter().map(trip_json).collect::<Vec<_>>(),
        "lag_frames": p.lag_frames,
        "full_level_drive_rms": p.full_level_drive_rms.map(num),
        "unseen_drive": p.unseen_drive.as_ref().map_or(Value::Null, unseen_json),
        "start_frame": facts.start_frame,
        "frames": facts.frames,
        "at_s": facts.start_frame.map(|f| num(f as f64 / facts.fs_hz)),
    })
}

/// The prediction as the state shows it, held controls first.
pub fn prediction_json(p: &Prediction) -> Value {
    let mut controls: Vec<&hertzforge_mimo_twr::ControlPrediction> = p.controls.iter().collect();
    controls.sort_by_key(|c| !c.held);
    json!({
        "held": p.held, "grid_df_hz": num(p.grid_df_hz), "trusted_pct": num(p.trusted_pct),
        "condition_max": num(p.condition.iter().copied().filter(|x| x.is_finite())
                                 .fold(f64::NAN, f64::max)),
        "controls": controls.iter().map(|c| {
            let mut row = json!({
                "channel": c.channel, "unreachable_pct": num(c.unreachable_pct),
                "untrusted_pct": num(c.not_judged_pct),
                "unreachable_total_pct": num(c.unreachable_total_pct),
                "gate_pct": num(c.gate_pct), "held": c.held,
                "peak_velocity": c.peak_velocity.map(num),
                "displacement_pkpk": c.displacement_pkpk.map(num), "note": c.note});
            // The hold's answer for this control, once given.
            if let Some(choice) = &c.choice {
                row["choice"] = json!(match choice {
                    hertzforge_mimo_twr::HoldChoice::JudgeReachable => "judge_reachable",
                    hertzforge_mimo_twr::HoldChoice::WidenTolerance { .. } => "widen_tolerance",
                });
            }
            row
        }).collect::<Vec<_>>(),
        "drives": p.drives.iter().map(|d| json!({
            "channel": d.channel, "peak_v": num(d.peak_v), "rms_v": num(d.rms_v),
            "ceiling_v": num(d.ceiling_v), "over_ceiling": d.over_ceiling})).collect::<Vec<_>>(),
    })
}
