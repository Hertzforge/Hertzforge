//! What the engine holds, as the protocol says it (schema/PROTOCOL.md, "Model Finder
//! Plan", "Model Finder Run State" and "Model Finder Spectra"). Nothing here drives or
//! waits: every function reads the engine and returns.

use super::config::{sentence, Ready, WireFinder};
use crate::protocol::num;
use crate::stored_model::Signed;
use crate::table::unit_name;
use hertzforge_article_model::check::{Check, Pattern};
use hertzforge_article_model::header::Gates;
use hertzforge_article_model::ledger::Verdict as Judged;
use hertzforge_channel_table::ChannelTable;
use hertzforge_mimo_random::{guards, ReferenceSpec};
use hertzforge_model_finder::config::at_level;
use hertzforge_model_finder::engine::{GaugeAside, GaugeFell, SurveyRecord};
use hertzforge_model_finder::level::{three_digits, InHand, Measured};
use hertzforge_model_finder::refusal;
use hertzforge_model_finder::shape::{Notch, Shaper};
use hertzforge_model_finder::watch::{referred, worst_line};
use hertzforge_model_finder::words;
use hertzforge_model_finder::{
    Burst, BurstKind, BurstOutcome, Closing, Hold, ModelFinder, NowPlaying, PlanPart, Prediction,
    StepVerdict, SurveyAgain, Verdict, WorstLine, WorstMeasured, DOSE_EXPONENTS,
};
use hertzforge_sdm::{linalg, MatrixStack, C64};
use serde_json::{json, Map, Value};

/// The most points a spectrum is sent with.
pub const POINTS: usize = 1024;
/// A line whose measured response is under this many times the noise floor's says
/// nothing about the prediction (10 dB, as the engine judges).
const CLEAR_OF_NOISE: f64 = 10.0;

/// `x` as a number the schema takes: a value that is not finite is held at 999.
fn fin(x: f64) -> Value {
    num(if x.is_nan() {
        999.0
    } else {
        x.clamp(-999.0, 999.0)
    })
}

/// A level in dB without the last digits of the arithmetic it came from.
pub fn rounded(db: f64) -> Value {
    num((db * 1e9).round() / 1e9)
}

/// How far under `what` a level is, in words: to the tenth of a dB, and at it when that
/// is nothing.
fn under(db: f64, what: &str) -> String {
    let tenths = (-10.0 * db).round() / 10.0;
    if tenths > 0.0 {
        format!("{tenths:.1} dB under {what}")
    } else {
        format!("at {what}")
    }
}

/// [`under`] the ceiling.
pub fn under_ceiling(db: f64) -> String {
    under(db, "the ceiling")
}

fn nums(v: &[f64]) -> Value {
    Value::Array(v.iter().map(|x| fin(*x)).collect())
}

fn amplitude(db: f64) -> f64 {
    10f64.powf(db / 20.0)
}

/// The facts of a run that do not change as it goes.
#[derive(Debug, Clone)]
pub struct Facts {
    /// Every gauge in the engine's order, with its unit.
    pub gauges: Vec<(u32, String)>,
    pub drives: Vec<(u32, f64)>,
    pub controls: usize,
    /// The controls and the limit gauges, the first of `gauges`.
    pub watched: usize,
    pub band: (usize, usize),
    pub df_hz: f64,
    pub ceiling_db: f64,
    pub ladder_db: Vec<f64>,
    /// The most the run may come to, seconds at the ceiling.
    pub budget_s: f64,
    /// `(time_s of one survey, time_s of one burst)`, as planned.
    pub planned_s: (f64, f64),
    /// Seconds a closing survey takes on its way up to its level, as planned.
    pub entry_s: f64,
    /// The most closing surveys the time allowance covers.
    pub most_closings: usize,
}

impl Facts {
    pub fn of(r: &Ready, table: &ChannelTable) -> Facts {
        let c = &r.finder;
        let unit = |i: u32| {
            let row = table.channels.iter().find(|r| r.index == i);
            row.map_or(String::new(), |r| unit_name(&r.units))
        };
        let spec = &c.shape_reference().spec;
        let time = |part: fn(&PlanPart) -> bool| {
            let row = r.plan.rows.iter().find(|x| part(&x.what));
            row.map_or(0.0, |x| x.time_s)
        };
        Facts {
            gauges: c.gauges().into_iter().map(|i| (i, unit(i))).collect(),
            drives: c
                .drives
                .iter()
                .map(|d| (d.channel_index, d.ceiling_vrms))
                .collect(),
            controls: c.controls.len(),
            watched: c.n_watched(),
            band: spec.band,
            df_hz: spec.df_hz,
            ceiling_db: c.ceiling_db(),
            ladder_db: c.ladder_db.clone(),
            budget_s: r.plan.budget_s,
            most_closings: {
                let survey_s = time(|p| matches!(p, PlanPart::OpeningSurvey(1)));
                let closing_s = time(|p| matches!(p, PlanPart::ClosingSurvey));
                c.survey.most_closings(survey_s, closing_s - survey_s)
            },
            entry_s: time(|p| matches!(p, PlanPart::ClosingSurvey))
                - time(|p| matches!(p, PlanPart::OpeningSurvey(1))),
            planned_s: (
                time(|p| matches!(p, PlanPart::OpeningSurvey(1))),
                time(|p| matches!(p, PlanPart::Level(_))),
            ),
        }
    }

    pub fn hz(&self, line: usize) -> f64 {
        line as f64 * self.df_hz
    }

    pub fn band_hz(&self) -> [f64; 2] {
        [self.hz(self.band.0), self.hz(self.band.1 - 1)]
    }

    fn channel(&self, gauge: usize) -> u32 {
        self.gauges.get(gauge).map_or(0, |g| g.0)
    }

    fn worst(&self, w: &WorstLine) -> Value {
        json!({"over_db": fin(w.over_db), "channel": self.channel(w.gauge), "hz": num(self.hz(w.line))})
    }

    fn worst_measured(&self, w: &WorstMeasured) -> Value {
        let mut v = self.worst(&w.at);
        v["frames"] = Value::from(w.frames);
        v["stage_db"] = rounded(w.stage_db);
        v
    }

    /// The lines a spectrum is sent on: every k-th, k the smallest whole step that
    /// leaves [`POINTS`] or fewer.
    pub fn lines(&self) -> Vec<usize> {
        let n = self.band.1 - self.band.0;
        let step = n.div_ceil(POINTS).max(1);
        (self.band.0..self.band.1).step_by(step).collect()
    }

    fn rms(&self, power: &[f64], width: usize, at: usize) -> f64 {
        let p = (self.band.0..self.band.1).map(|l| power[l * width + at]);
        (p.sum::<f64>() * self.df_hz).sqrt()
    }
}

/// The rms of each control over the band of `spec`.
fn reference_rms(spec: &ReferenceSpec) -> Vec<f64> {
    (0..spec.sdm.n())
        .map(|i| {
            let p = (spec.band.0..spec.band.1).map(|l| spec.sdm.get(l, i, i).re);
            (p.sum::<f64>() * spec.df_hz).sqrt()
        })
        .collect()
}

fn per_channel(channels: &[u32], rms: impl IntoIterator<Item = f64>) -> Value {
    let row = |(c, x): (&u32, f64)| json!({"channel": c, "rms": fin(x)});
    Value::Array(channels.iter().zip(rms).map(row).collect())
}

/// `plan`: what will be played, before anything is.
pub fn plan_json(w: &WireFinder, r: &Ready, table: &ChannelTable) -> Value {
    let (c, lc, plan) = (&r.finder, &r.loop_cfg, &r.plan);
    let f = Facts::of(r, table);
    let label = |i: u32, what: &str| {
        let row = table.channels.iter().find(|r| r.index == i);
        row.map(|r| r.description.trim())
            .filter(|d| !d.is_empty())
            .map_or(format!("{what} {i}"), str::to_owned)
    };
    let role = |k: usize| match k {
        k if k < f.controls => "control",
        k if k < f.watched => "limit",
        _ => "monitor",
    };
    let shaped = reference_rms(&c.shape_reference().spec);
    let series: Vec<Value> = c
        .series
        .iter()
        .map(|s| {
            let rms = reference_rms(&s.spec);
            // By power against the highest test, the mean over the controls.
            let share: f64 = rms.iter().zip(&shaped).map(|(a, b)| (a / b).powi(2)).sum();
            let below = -10.0 * (share / rms.len() as f64).log10();
            json!({"name": s.name, "below_highest_db": fin(below.max(0.0)),
                   "control_rms": per_channel(&c.controls, rms),
                   "shaped_to": s.name == plan.shaped_to})
        })
        .collect();
    let to_ceiling = 10f64.powf(-plan.ceiling_db / 10.0);
    let mut start = 0.0;
    let rows: Vec<Value> = plan
        .rows
        .iter()
        .map(|row| {
            let (part, level) = match row.what {
                PlanPart::OpeningSurvey(n) => (survey_part(n), None),
                PlanPart::Level(db) => ("level", Some(db)),
                PlanPart::ClosingSurvey => ("closing_survey", None),
            };
            let at = start;
            start += row.time_s;
            json!({"part": part, "level_db": level.map(rounded), "response_db": fin(row.response_db),
                   "response_percent": fin(row.response_percent),
                   "control_rms": per_channel(&c.controls, row.control_rms.iter().copied()),
                   "start_s": num(at), "time_s": num(row.time_s),
                   "full_level_s": num(row.full_level_s),
                   "ceiling_s": num(row.full_level_s * to_ceiling), "predicted": null})
        })
        .collect();
    let entry: &[f64] = match c.protections.measured_limit {
        Some(_) => &c.burst.entry_db,
        None => &[],
    };
    json!({
        "grid": {"fs_hz": num(lc.fs_hz), "n_pts": lc.nfft, "df_hz": num(lc.df()),
                 "band_hz": f.band_hz().map(num), "frame_s": num(lc.nfft as f64 / lc.fs_hz)},
        "gauges": f.gauges.iter().enumerate().map(|(k, (i, unit))| {
            json!({"channel": i, "label": label(*i, "Channel"), "unit": unit, "role": role(k)})
        }).collect::<Vec<_>>(),
        "drives": w.first().drives.iter().map(|d| {
            json!({"channel": d.channel, "label": label(d.channel, "Drive"),
                   "ceiling_vrms": num(d.ceiling_vrms), "peak_v": num(d.peak_v)})
        }).collect::<Vec<_>>(),
        "series": series,
        "ceiling_percent": num(100.0 * c.ceiling_share), "ceiling_db": num(plan.ceiling_db),
        "burst": {"frames": c.burst.frames, "time_s": num(f.planned_s.1), "entry_db": nums(entry)},
        "growth_cap_db": num(c.growth_cap_db),
        "gauge_drop_db": num(c.gauge_drop_db),
        "limit_gauge_drop_db": num(c.gauge_drop_db),
        "budget_s": num(plan.budget_s),
        "budget_from": if c.exposure_budget_s.is_some() { "configuration" } else { "plan" },
        "rows": rows,
        "time_s": num(plan.time_s), "full_level_s": num(plan.full_level_s),
        "longest_s": num(plan.time_s + plan.closing_extra_s),
        "ceiling_s": num(plan.ceiling_s),
        "monitors_without_limit": plan.monitors_without_limit,
    })
}

pub fn survey_part(n: u8) -> &'static str {
    if n == 1 {
        "opening_survey_1"
    } else {
        "opening_survey_2"
    }
}

/// The reading of a burst that came nearest to a cut, against its gauge's limit.
pub fn highest_words(f: &Facts, w: &WorstMeasured) -> String {
    let side = if w.at.over_db < 0.0 { "under" } else { "over" };
    format!(
        "The reading nearest to a cut was gauge {}, {:.1} dB {side} its limit at {:.2} Hz.",
        f.channel(w.at.gauge),
        w.at.over_db.abs(),
        f.hz(w.at.line)
    )
}

/// The level each burst was predicted from and the one it left, by place in the
/// engine's levels.
pub fn hands(bursts: &[Burst]) -> Vec<(usize, Option<usize>)> {
    let mut hand = 0;
    bursts
        .iter()
        .map(|b| {
            let from = hand;
            hand = b.level.unwrap_or(hand);
            (from, b.level)
        })
        .collect()
}

/// A burst's level reached, dB under the one it asked for. The last stage it was at.
fn stage(b: &Burst) -> Option<f64> {
    b.stages_db.last().copied()
}

/// The response the model in hand before the burst gives for its drive: as played
/// where it left a level, else as meant at the level it reached.
fn predicted(m: &ModelFinder, f: &Facts, b: &Burst, from: usize) -> Vec<f64> {
    let Some(hand) = m.levels().get(from) else {
        return vec![0.0; b.drive.lines() * f.gauges.len()];
    };
    match b.level.and_then(|i| m.levels().get(i)) {
        Some(l) => guards::predict_limits(&hand.response.response, &l.measured.est.g_dd, f.band),
        None => {
            let drive = at_level(&b.drive, stage(b).unwrap_or(0.0));
            guards::predict_limits(&hand.response.response, &drive, f.band)
        }
    }
}

fn outcome_json(f: &Facts, b: &Burst) -> Value {
    let (what, message, worst) = match &b.outcome {
        BurstOutcome::Completed => ("completed", "Played to its level.".to_owned(), None),
        BurstOutcome::Held {
            stage_db,
            projected,
        } => (
            "held",
            format!(
                "It stayed {}: the next step was predicted {:.1} dB over the limit at gauge {}, \
                 {:.2} Hz.",
                under(*stage_db, "its level"),
                projected.over_db,
                f.channel(projected.gauge),
                f.hz(projected.line)
            ),
            Some(projected),
        ),
        BurstOutcome::Cut { stage_db, on, .. } => (
            "cut",
            format!(
                "It was cut {}: gauge {} read {:.1} dB over its limit at {:.2} Hz.",
                under(*stage_db, "its level"),
                f.channel(on.gauge),
                on.over_db,
                f.hz(on.line)
            ),
            Some(on),
        ),
        BurstOutcome::Refused(why) => ("refused", refusal::words(why), None),
        BurstOutcome::Overloaded(c) => ("overloaded", overloaded_words(c), None),
        BurstOutcome::Lowered { stage_db } => (
            "lowered",
            format!(
                "It was taken down {}: a person lowered the ceiling under it.",
                under(*stage_db, "its level")
            ),
            None,
        ),
        BurstOutcome::Stopped => (
            "stopped",
            "It was stopped before its level was measured.".to_owned(),
            None,
        ),
    };
    json!({"what": what, "message": message, "worst": worst.map(|w| f.worst(w))})
}

fn overloaded_words(channels: &[u32]) -> String {
    let (input, it) = if channels.len() == 1 {
        ("input", "it")
    } else {
        ("inputs", "they")
    };
    format!(
        "The {input} of {} overloaded, so what {it} measured cannot be used.",
        words::channels("channel", channels)
    )
}

pub fn verdict_json(f: &Facts, v: &StepVerdict) -> Value {
    let (what, label, message) = match v.verdict {
        Verdict::AsPredicted => (
            "as_predicted",
            "As Predicted",
            "Every control responded as the model in hand predicted.",
        ),
        Verdict::Smooth => (
            "level_dependent",
            "Level Dependent and Smooth",
            "The response changed with level, smoothly and within its bounds.",
        ),
        Verdict::Abrupt => (
            "abrupt",
            "Abrupt",
            "The response changed by more than a smooth change with level explains.",
        ),
        Verdict::NotJudged => (
            "not_judged",
            "Not Judged",
            "The averages scattered too much to tell a smooth change with level from an abrupt one.",
        ),
    };
    json!({"what": what, "label": label, "message": message, "reasons": reasons(f, &v.reasons),
           "error_rms_db": nums(&v.error_rms_db), "away_rms_db": nums(&v.away_rms_db),
           "share_of_bound": fin(v.share_of_bound), "half_step": v.half_step})
}

fn reasons(f: &Facts, r: &[hertzforge_model_finder::Reason]) -> Vec<String> {
    let channels: Vec<u32> = f.gauges.iter().map(|g| g.0).collect();
    r.iter().map(|r| r.words(&channels)).collect()
}

fn kind_name(k: BurstKind) -> &'static str {
    match k {
        BurstKind::Ladder => "ladder",
        BurstKind::HalfStep => "half_step",
        BurstKind::Retry => "retry",
    }
}

/// The lines each shaper lowers.
fn lowered_json(lines: [usize; 4]) -> Value {
    let on = |s: Shaper| lines[s as usize];
    json!({"neighbor_bound": on(Shaper::NeighborBound), "widened_dips": on(Shaper::WidenedDips),
           "growth_cap": on(Shaper::GrowthCap), "response_limits": on(Shaper::ResponseLimit)})
}

fn notch_json(f: &Facts, n: &Notch) -> Value {
    let by = match n.by {
        Shaper::NeighborBound => "neighbor_bound",
        Shaper::WidenedDips => "widened_dips",
        Shaper::GrowthCap => "growth_cap",
        Shaper::ResponseLimit => "response_limits",
    };
    json!({"from_hz": num(f.hz(n.from)), "to_hz": num(f.hz(n.to)), "hz": num(f.hz(n.line)),
           "depth_db": num(n.depth_db), "by": by, "channel": n.gauge.map(|g| f.channel(g))})
}

/// Put each level's prediction in its row of the plan. A level that is not among `coming`
/// keeps the one it had.
pub fn predict_rows(plan: &mut Value, f: &Facts, coming: &[Prediction]) {
    let rows = plan["rows"].as_array_mut().into_iter().flatten();
    for row in rows {
        let Some(level) = row["level_db"].as_f64() else {
            continue;
        };
        let its = |p: &&Prediction| (p.asked_db - level).abs() < 0.05;
        if let Some(p) = coming.iter().find(its) {
            row["predicted"] = prediction_json(f, p);
        }
    }
}

/// `next`, and `predicted` of the burst that is playing: a burst at the level it asks
/// for, as the model it is shaped from predicts it.
pub fn prediction_json(f: &Facts, p: &Prediction) -> Value {
    let channels: Vec<u32> = f.gauges.iter().map(|g| g.0).collect();
    let rms = (0..p.gauges).map(|g| f.rms(&p.response, p.gauges, g));
    let drives = f
        .drives
        .iter()
        .zip(p.drive_vrms.iter().zip(&p.ceiling_share));
    json!({
        "asked_db": rounded(p.asked_db), "response_db": num(f.ceiling_db + p.asked_db),
        "kind": kind_name(p.kind), "gauges": per_channel(&channels, rms),
        "drives": drives.map(|((c, _), (v, share))| {
            json!({"channel": c, "rms_v": fin(*v), "ceiling_percent": fin(100.0 * share)})
        }).collect::<Vec<_>>(),
        "ratings": p.ratings.iter().map(|r| {
            json!({"channel": r.channel, "label": r.label, "unit": r.unit,
                   "predicted": num(r.predicted), "rating": num(r.rating),
                   "percent": fin(100.0 * r.share)})
        }).collect::<Vec<_>>(),
        "lowered_lines": lowered_json(p.lowered),
        "notches": p.notches.iter().map(|n| notch_json(f, n)).collect::<Vec<_>>(),
        "refused": p.refused.iter().map(ToString::to_string).collect::<Vec<_>>(),
    })
}

/// `playing`: the burst in progress.
fn playing_json(f: &Facts, p: &NowPlaying) -> Value {
    json!({
        "asked_db": rounded(p.asked_db), "response_db": num(f.ceiling_db + p.asked_db),
        "kind": kind_name(p.kind),
        "stages_db": nums(&p.stages_db), "stage": p.stage,
        "level_db": rounded(p.asked_db + p.stages_db.get(p.stage).copied().unwrap_or(0.0)),
        "settling": p.settling, "frames": p.frames, "frames_planned": p.frames_planned,
        "burst_frames": p.burst_frames, "burst_frames_planned": p.burst_frames_planned,
        "held": p.held.map(|w| f.worst(&w)),
        "time_s": num(p.time_s), "ceiling_s": num(p.ceiling_s),
        "highest": p.highest.map(|w| f.worst_measured(&w)),
        "predicted": prediction_json(f, &p.predicted),
    })
}

/// `bursts[k]`: one burst that has ended.
pub fn burst_json(m: &ModelFinder, f: &Facts, k: usize, from: usize) -> Value {
    let b = &m.bursts()[k];
    let gauges = f.gauges.len();
    let reached = stage(b).map(|s| b.asked_db + s);
    let at = f.ceiling_db + reached.unwrap_or(b.asked_db);
    let reference = reference_rms(&m.config().shape_reference().spec);
    let said = predicted(m, f, b, from);
    let level = b.level.and_then(|i| m.levels().get(i));
    let found = level.map(|l| &l.measured.est.auto);
    // Against the highest test, over the controls, as the stored model states its levels.
    let measured_db = found.map(|a| {
        let shares = (0..f.controls).map(|i| (f.rms(a, gauges, i) / reference[i]).powi(2));
        10.0 * (shares.sum::<f64>() / f.controls as f64).log10()
    });
    let controls: Vec<Value> = (0..f.controls)
        .map(|i| {
            let worst = found.and_then(|found| largest_error(m, f, &said, found, i));
            json!({
                "channel": f.channel(i), "asked_rms": fin(reference[i] * amplitude(at)),
                "predicted_rms": fin(f.rms(&said, gauges, i)),
                "measured_rms": found.map(|a| fin(f.rms(a, gauges, i))),
                "error_rms_db": b.verdict.as_ref().and_then(|v| v.error_rms_db.get(i)).map(|x| fin(*x)),
                "largest_error_db": worst.map(|w| fin(w.0)),
                "largest_error_hz": worst.map(|w| num(w.1)),
            })
        })
        .collect();
    let rms = guards::drive_rms(&b.drive, f.band, f.df_hz);
    let down = amplitude(stage(b).unwrap_or(0.0));
    let drives: Vec<Value> = f
        .drives
        .iter()
        .zip(&rms)
        .map(|((c, ceiling), v)| {
            json!({"channel": c, "rms_v": fin(v * down), "ceiling_percent": fin(100.0 * v * down / ceiling)})
        })
        .collect();
    let headroom = level.map_or(Vec::new(), |l| headroom(m, f, b, &l.measured));
    json!({
        "n": k + 1, "asked_db": rounded(b.asked_db), "response_db": num(f.ceiling_db + b.asked_db),
        "kind": kind_name(b.kind),
        "outcome": outcome_json(f, b),
        "reached_db": reached.map(rounded), "stages_db": nums(&b.stages_db),
        "level": b.level, "measured_db": measured_db.map(fin),
        "time_s": num(b.time_s), "ceiling_s": num(b.ceiling_s),
        "controls": controls, "drives": drives, "headroom": headroom,
        "worst_measured": b.worst.map(|w| f.worst_measured(&w)),
        "highest": b.highest.map(|w| f.worst_measured(&w)),
        "worst_expected": b.worst_expected.map(|w| f.worst(&w)),
        "over_limit": b.dose.map(|d| {
            let each = DOSE_EXPONENTS.iter().zip(d.equivalent_s);
            json!({"time_s": num(d.over_s), "equivalents": each.map(|(m, s)| {
                json!({"exponent": num(*m), "seconds": num(s)})
            }).collect::<Vec<_>>()})
        }),
        "lowered_lines": lowered_json(Shaper::ALL.map(|s| b.shaping.lines(s).len())),
        "verdict": b.verdict.as_ref().map(|v| verdict_json(f, v)),
    })
}

/// The largest of measured over predicted at control `i`, `(dB, Hz)`, on the lines
/// clear of the noise floor.
fn largest_error(
    m: &ModelFinder,
    f: &Facts,
    said: &[f64],
    found: &[f64],
    i: usize,
) -> Option<(f64, f64)> {
    let noise = m.noise().map(|e| &e.auto);
    let mut worst: Option<(f64, f64)> = None;
    for line in f.band.0..f.band.1 {
        let at = line * f.gauges.len() + i;
        let floor = noise.map_or(0.0, |n| n[at]);
        if found[at] <= CLEAR_OF_NOISE * floor || said[at] <= 0.0 {
            continue;
        }
        let db = 10.0 * (found[at] / said[at]).log10();
        if worst.is_none_or(|w| db.abs() > w.0.abs()) {
            worst = Some((db, f.hz(line)));
        }
    }
    worst
}

/// How far each watched gauge's worst line stayed under the full-level limit, read as
/// the response to the drive's expected spectrum, which scatter does not lift.
fn headroom(m: &ModelFinder, f: &Facts, b: &Burst, measured: &Measured) -> Vec<Value> {
    let drive = at_level(&b.drive, stage(b).unwrap_or(0.0));
    let power = referred(measured, &drive);
    let (gauges, limit) = (f.gauges.len(), m.full_level_limit());
    (0..f.watched)
        .map(|g| {
            let one: Vec<f64> = power.iter().skip(g).step_by(gauges).copied().collect();
            let own: Vec<f64> = limit.iter().skip(g).step_by(f.watched).copied().collect();
            let w = worst_line(&one, 1, &own, 1, f.band);
            json!({"channel": f.channel(g), "headroom_db": fin(-w.over_db), "hz": num(f.hz(w.line))})
        })
        .collect()
}

pub fn survey_json(part: &str, s: &SurveyRecord) -> Value {
    json!({"part": part, "started_unix": num(s.started_unix), "time_s": num(s.time_s),
           "ceiling_s": num(s.ceiling_s), "stage_db": rounded(s.stage_db)})
}

/// Say of a survey after the climb that it was taken under the opening one's level.
fn say_stage(v: &mut Value, s: &SurveyRecord) {
    v["stage_db"] = rounded(s.stage_db);
    if s.stage_db < 0.0 {
        let said = v["message"].as_str().unwrap_or_default();
        v["message"] = format!(
            "{said} It was taken {:.0} dB under the opening survey's level: the next level up would \
             have passed a response limit.",
            -s.stage_db
        )
        .into();
    }
}

/// The highest level a burst was measured at, dB under the ceiling, as it was asked for;
/// none before the first burst's.
pub fn highest_db(m: &ModelFinder, f: &Facts) -> Option<f64> {
    m.levels()
        .iter()
        .filter_map(|l| l.asked_db)
        .reduce(f64::max)
        .map(|db| db - f.ceiling_db)
}

/// Seconds of the surveys to come: one closing survey until one did not match, and from
/// then on the most the wait for the article may still take.
fn surveys_left_s(m: &ModelFinder, f: &Facts) -> f64 {
    match m.closings().len() {
        0 => 3usize.saturating_sub(m.opening().len()) as f64 * f.planned_s.0 + f.entry_s,
        n => f.most_closings.saturating_sub(n) as f64 * f.planned_s.0,
    }
}

/// The members of the state that are read from the engine.
pub fn measured_json(
    m: &ModelFinder,
    f: &Facts,
    bursts: &[Value],
    over: bool,
) -> Map<String, Value> {
    let mut out = Map::new();
    let mut surveys: Vec<Value> = m
        .opening()
        .iter()
        .enumerate()
        .map(|(i, s)| survey_json(survey_part(i as u8 + 1), s))
        .collect();
    if let Some(c) = m.closing() {
        surveys.push(survey_json("closing_survey", &c.last().0));
    }
    let again = m.surveys_again().iter();
    surveys.extend(again.map(|a| survey_json(SURVEY_AGAIN, &a.survey)));
    let highest = highest_db(m, f);
    let to_come: Vec<f64> = f
        .ladder_db
        .iter()
        .copied()
        .filter(|db| highest.is_none_or(|h| *db > h + 1e-6))
        .collect();
    let climbing = !over && m.ending().is_none();
    let left = if over {
        0.0
    } else {
        let levels_left = if climbing { to_come.len() } else { 0 } as f64;
        surveys_left_s(m, f) + levels_left * f.planned_s.1
    };
    out.insert(
        "progress".into(),
        json!({"next_db": to_come.first().filter(|_| climbing).map(|x| rounded(*x)),
               "levels_done": f.ladder_db.len() - to_come.len(), "levels_planned": f.ladder_db.len(),
               "driven_s": num(m.driven_s() - m.playing_s()), "left_s": num(left)}),
    );
    let playing = m.playing().filter(|_| !over);
    let coming = if over { Vec::new() } else { m.upcoming() };
    let rest = playing
        .as_ref()
        .map_or(0.0, |p| (f.planned_s.1 - p.time_s).max(0.0));
    let surveys_left = match over {
        true => 0.0,
        // What is playing and is no burst is a survey, and its time is behind it.
        false if playing.is_none() => (surveys_left_s(m, f) - m.playing_s()).max(0.0),
        false => surveys_left_s(m, f),
    };
    out.insert(
        "clock".into(),
        json!({"driven_s": num(m.driven_s()),
               "left_s": num(surveys_left + rest + coming.len() as f64 * f.planned_s.1)}),
    );
    out.insert(
        "playing".into(),
        playing.map_or(Value::Null, |p| playing_json(f, &p)),
    );
    let coming = coming.iter().map(|u| upcoming_json(f, u.asked_db, u.kind));
    out.insert("upcoming".into(), coming.collect());
    out.insert("surveys".into(), Value::Array(surveys));
    out.insert(
        "repeat".into(),
        m.repeat_reading().map_or(Value::Null, |r| {
            let (below, above) = gates(&m.gates());
            json!({"reading": fin(100.0 * r.worst_third_octave.value),
                   "noise": fin(100.0 * m.repeat_noise()),
                   "current_below": below, "changed_above": above})
        }),
    );
    out.insert("bursts".into(), Value::Array(bursts.to_vec()));
    out.insert("resonances".into(), resonances_json(m, f));
    let mut most = vec![0.0f64; f.gauges.len()];
    for l in m.levels() {
        for (a, b) in most.iter_mut().zip(l.measured.rms(f.df_hz)) {
            *a = a.max(b);
        }
    }
    let channels: Vec<u32> = f.gauges.iter().map(|g| g.0).collect();
    out.insert(
        "exposure".into(),
        json!({"driven_s": num(m.driven_s()), "ceiling_s": num(m.exposure_s()),
               "budget_s": num(f.budget_s),
               "left_s": num((f.budget_s - m.exposure_s()).max(0.0)),
               "highest": if m.levels().is_empty() { json!([]) } else { per_channel(&channels, most) }}),
    );
    out.insert(
        "closing".into(),
        m.closing()
            .map_or(Value::Null, |c| closing_json(f, c, m.may_survey_again())),
    );
    out
}

fn upcoming_json(f: &Facts, asked_db: f64, kind: BurstKind) -> Value {
    json!({"asked_db": rounded(asked_db), "response_db": num(f.ceiling_db + asked_db),
           "kind": kind_name(kind)})
}

/// The members [`measured_json`] gives, before anything is measured.
pub fn unmeasured_json(f: &Facts) -> Map<String, Value> {
    let levels = f.ladder_db.len();
    let left = 3.0 * f.planned_s.0 + f.entry_s + levels as f64 * f.planned_s.1;
    let ladder = f.ladder_db.iter();
    let coming: Vec<Value> = ladder
        .map(|db| upcoming_json(f, *db, BurstKind::Ladder))
        .collect();
    let v = json!({
        "clock": {"started_unix": null, "elapsed_s": 0.0, "driven_s": 0.0,
                  "left_s": num(left)},
        "playing": null, "next": null, "upcoming": coming,
        "progress": {"next_db": f.ladder_db.first().map(|x| rounded(*x)), "levels_done": 0,
                     "levels_planned": levels, "driven_s": 0.0, "left_s": num(left)},
        "surveys": [], "repeat": null, "bursts": [], "resonances": [],
        "exposure": {"driven_s": 0.0, "ceiling_s": 0.0, "budget_s": num(f.budget_s),
                     "left_s": num(f.budget_s), "highest": []},
        "closing": null,
    });
    match v {
        Value::Object(m) => m,
        _ => Map::new(),
    }
}

fn gates(g: &Gates) -> (Value, Value) {
    (fin(100.0 * g.current_below), fin(100.0 * g.changed_above))
}

fn resonances_json(m: &ModelFinder, f: &Facts) -> Value {
    let survey = m.levels().first().map_or(&[][..], |l| l.resonances());
    let rows = survey.iter().map(|r| {
        let mut by = vec![(None, *r)];
        for l in m.levels().iter().filter(|l| l.asked_db.is_some()) {
            let found = l.resonances().iter().find(|x| x.mode == r.mode);
            if let (Some(x), Some(db)) = (found, l.asked_db) {
                by.push((Some(db - f.ceiling_db), *x));
            }
        }
        // The highest level it was found at: levels are not always played in order.
        let top = by
            .iter()
            .copied()
            .reduce(|a, b| if b.0 >= a.0 { b } else { a })
            .unwrap_or((None, *r));
        // How fine the reading was: no smaller change is one.
        let told = top
            .0
            .map(|_| three_digits(100.0 * top.1.told_from_hz(r) / r.f_hz));
        json!({"mode": r.mode, "survey_hz": num(r.f_hz), "hz": num(top.1.f_hz),
               "level_db": top.0.map(rounded),
               "change_percent": fin(100.0 * (top.1.f_hz / r.f_hz - 1.0)),
               "told_percent": told.map(fin),
               "survey_damping_percent": fin(100.0 * r.damping_ratio),
               "damping_percent": fin(100.0 * top.1.damping_ratio),
               "by_level": by.iter().map(|(db, x)| {
                   json!({"level_db": db.map(rounded), "hz": num(x.f_hz),
                          "damping_percent": fin(100.0 * x.damping_ratio)})
               }).collect::<Vec<_>>()})
    });
    Value::Array(rows.collect())
}

/// `closing`: what the closing surveys measured. An article that is slow to come back and one
/// that is changed for good can read alike, so no verdict here names a cause.
fn closing_json(f: &Facts, c: &Closing, may_survey_again: bool) -> Value {
    let mut v = check_json(f, &c.last().1, "The closing survey");
    others_match(f, &mut v, "The closing survey", &c.last().1, &c.set_aside);
    let after = words::seconds(c.after_s());
    if c.coming_back {
        v["verdict"] = "coming_back".into();
        v["label"] = "Not Back Within the Time Allowed".into();
        v["message"] = format!(
            "The article was not back within the time allowed: no closing survey up to {after} \
             after the climb matched the opening one. {} Let it rest and survey it again.",
            size_words(f, &c.last().1)
        )
        .into();
    } else if c.taken.len() > 1 && v["verdict"] == "current" {
        v["message"] = format!(
            "The closing survey taken {after} after the climb matches the opening \
                 one. The article needed that time to come back."
        )
        .into();
    } else if matches!(c.last().1.verdict, Judged::Drifted | Judged::Changed) {
        let said = v["message"].as_str().unwrap_or_default();
        v["message"] = format!(
            "{said} The closing surveys ran for {:.0} s and did not see it coming back; a \
             low-level survey later will show whether it recovers.",
            c.driven_s()
        )
        .into();
    }
    if c.taken.len() > 1 {
        let said = v["message"].as_str().unwrap_or_default();
        let sum = |of: fn(&SurveyRecord) -> f64| c.taken.iter().map(|(r, _)| of(r)).sum::<f64>();
        v["message"] = format!(
            "{said} The {} closing surveys were {:.0} seconds of low-level drive, {:.1} seconds at \
             the ceiling by power.",
            c.taken.len(),
            sum(|r| r.time_s),
            sum(|r| r.ceiling_s)
        )
        .into();
    }
    say_aside(&mut v, &c.set_aside);
    say_stage(&mut v, &c.last().0);
    v["surveys"] = c.taken.len().into();
    v["after_s"] = num(c.after_s());
    v["original"] = Value::Null;
    v["again"] = json!([]);
    v["may_survey_again"] = may_survey_again.into();
    v
}

/// The part of a survey taken again on a run that is over.
pub const SURVEY_AGAIN: &str = "survey_again";

/// A survey taken again, begun `since_run_s` after the run's end: an entry of
/// `closing.again` and of the run folder's log. `ended` says who ended it early.
pub fn again_json(
    f: &Facts,
    a: &SurveyAgain,
    since_run_s: f64,
    by: &Signed,
    ended: Option<String>,
) -> Value {
    let when = minutes(since_run_s);
    let mut v = match &a.outcome {
        Ok(c) => {
            let mut v = check_json(f, c, &format!("A survey taken {when} after the run"));
            match c.verdict {
                Judged::Current => v["label"] = format!("Came Back After {when}").into(),
                Judged::Drifted | Judged::Changed => {
                    v["label"] = format!("Still Different After {when}").into();
                }
                _ => {}
            }
            others_match(
                f,
                &mut v,
                &format!("A survey taken {when} after the run"),
                c,
                &a.set_aside,
            );
            v
        }
        Err(why) => json!({"verdict": "not_measured", "size": null, "label": "Not Measured",
            "message": format!("The survey {when} after the run was not measured. {}",
                               ended.as_deref().unwrap_or(why)),
            "reading": null}),
    };
    if let Some(o) = v.as_object_mut() {
        o.remove("current_below");
        o.remove("changed_above");
    }
    say_aside(&mut v, &a.set_aside);
    say_stage(&mut v, &a.survey);
    v["started_unix"] = num(a.survey.started_unix);
    v["since_run_s"] = num(since_run_s.max(0.0));
    v["time_s"] = num(a.survey.time_s);
    v["ceiling_s"] = num(a.survey.ceiling_s);
    v["by"] = by.name.as_str().into();
    v["seat"] = by.seat.as_str().into();
    v
}

/// Whole minutes, rounded up: a survey read matching by then.
fn minutes(s: f64) -> String {
    format!("{:.0} min", (s / 60.0).ceil().max(1.0))
}

/// Put the surveys taken `again` into `closing`. One that matches moves the reading to it,
/// and the reading at the run's end is kept as `original`.
pub fn add_again(closing: &mut Value, again: &[Value]) {
    closing["again"] = again.into();
    let Some(last) = again.last() else { return };
    if last["verdict"] != "current" {
        return;
    }
    const READ: [&str; 7] = [
        "stage_db",
        "verdict",
        "size",
        "label",
        "message",
        "reading",
        "set_aside",
    ];
    let was = READ.map(|k| (k.to_owned(), closing[k].clone()));
    closing["original"] = Value::Object(was.into_iter().collect());
    for k in READ {
        closing[k] = last[k].clone();
    }
    closing["verdict"] = "came_back".into();
    closing["may_survey_again"] = false.into();
}

/// The survey was not judged only because gauges were set aside: say what the others read.
fn others_match(f: &Facts, v: &mut Value, survey: &str, c: &Check, aside: &[GaugeAside]) {
    let out = |g: &usize| {
        let channel = f.gauges.get(*g).map(|g| g.0);
        aside.iter().any(|a| Some(a.channel) == channel)
    };
    // Anything else that was found is of the gauges that were counted.
    let only_those = c
        .sorting
        .iter()
        .all(|x| x.pattern == Pattern::GaugeMissing && x.gauges.iter().all(out));
    if aside.is_empty() || c.verdict != Judged::NotJudgedSetup || !only_those {
        return;
    }
    v["message"] = format!(
        "{survey} matches the opening one on the other gauges. It is not judged as a whole."
    )
    .into();
}

/// The gauges a survey did not count, as a member and in the message.
fn say_aside(v: &mut Value, aside: &[GaugeAside]) {
    let mut said = v["message"].as_str().unwrap_or_default().to_owned();
    for g in aside {
        let only = if g.silent {
            ", no more than its noise floor"
        } else {
            ""
        };
        said += &format!(
            " Gauge {} is not counted: it read {:.0} dB under what the opening survey predicts\
             {only}, and the other gauges did not fall with it. Check the gauge, its cable and its \
             input.",
            g.channel, g.under_db
        );
    }
    v["message"] = said.into();
    let each = |g: &GaugeAside| {
        json!({"channel": g.channel, "under_db": rounded(g.under_db),
               "others_db": rounded(g.others_db), "silent": g.silent})
    };
    v["set_aside"] = aside.iter().map(each).collect();
}

/// How far a survey differs, and what that is against the gates.
fn size_words(f: &Facts, c: &Check) -> String {
    let class = match c.verdict {
        Judged::Drifted => "Drifted",
        Judged::Changed => "Changed",
        _ => return String::new(),
    };
    let Some(r) = &c.reading else {
        return String::new();
    };
    let mut said = format!(
        "It differs by {:.1}% in the worst third octave, {class} against the gates of {:.1}% and \
         {:.1}%.",
        100.0 * r.worst_third_octave.value,
        100.0 * c.gates.current_below,
        100.0 * c.gates.changed_above
    );
    if !(r.resonances_appeared.is_empty() && r.resonances_gone.is_empty()) {
        said += " A resonance appeared or went.";
    }
    if let Some(gauge) = gauge_alone(f, c) {
        said = format!("{said} {gauge}");
    }
    said
}

/// `survey` names it at the start of a sentence.
fn check_json(f: &Facts, c: &Check, survey: &str) -> Value {
    let differs = || {
        format!(
            "{survey} does not match the opening one. {}",
            size_words(f, c)
        )
    };
    const DIFFERENT: &str = "Different at the End of the Run";
    let (verdict, size, label, message) = match c.verdict {
        Judged::Current => (
            "current",
            None,
            "Unchanged by This Run",
            format!("{survey} matches the opening one."),
        ),
        Judged::Drifted => ("different", Some("drifted"), DIFFERENT, differs()),
        Judged::Changed => ("different", Some("changed"), DIFFERENT, differs()),
        Judged::NotJudgedSetup => (
            "not_judged_setup",
            None,
            "Not Judged",
            format!("{survey} could not be judged: an input or a drive changed."),
        ),
        Judged::NotJudgedBurst => (
            "not_judged_burst",
            None,
            "Not Judged",
            format!(
                "{survey} could not be judged: its averages scatter as much as the difference it \
                 read."
            ),
        ),
        Judged::ComparedOnly => (
            "compared_only",
            None,
            "Compared Only",
            format!("{survey} was compared with the opening one and not judged."),
        ),
    };
    // The verdict is of the bands that could be judged, so the others are named beside it.
    let aside = c.reading.as_ref().and_then(|r| r.bands_words());
    let message = match aside {
        Some(bands) if c.verdict == Judged::NotJudgedBurst => {
            format!("{survey} could not be judged: {bands}.")
        }
        Some(bands) => format!("{message} But {bands}."),
        None => message,
    };
    let (below, above) = gates(&c.gates);
    let reading = c
        .reading
        .as_ref()
        .map(|r| fin(100.0 * r.worst_third_octave.value));
    json!({"verdict": verdict, "size": size, "label": label, "message": message, "reading": reading,
           "current_below": below, "changed_above": above})
}

/// The worst gauge in words, when a gauge by itself makes the verdict and not the reading of all
/// of them.
fn gauge_alone(f: &Facts, c: &Check) -> Option<String> {
    let gate = match c.verdict {
        Judged::Drifted => c.gates.current_below,
        Judged::Changed => c.gates.changed_above,
        _ => return None,
    };
    if c.reading.as_ref()?.worst_third_octave.value >= gate {
        return None;
    }
    let read = c.gauges.iter().filter(|g| g.is_change);
    let (gauge, worst) = read
        .filter_map(|g| Some((g.gauge, g.worst.as_ref()?)))
        .max_by(|a, b| a.1.value.total_cmp(&b.1.value))?;
    Some(format!(
        "Channel {} by itself reads {:.1}% near {:.0} Hz.",
        f.gauges.get(gauge)?.0,
        100.0 * worst.value,
        worst.center_hz
    ))
}

/// How a gauge that fell reads under its prediction.
pub fn fell_words(g: &GaugeFell) -> String {
    let only = if g.silent {
        ", no more than its noise floor"
    } else {
        ""
    };
    let by = match g.since_survey {
        true => "the opening survey predicts",
        false => "the levels before predict",
    };
    let kind = if g.limited { "Limit" } else { "Control" };
    format!(
        "{kind} gauge {} read {:.0} dB under what {by}{only}.",
        g.channel, g.under_db
    )
}

/// A hold's `what`, `message` and `reasons`.
pub fn hold_words(f: &Facts, h: &Hold) -> (&'static str, String, Vec<String>) {
    const WAITS: &str = "The drives are at zero until a person releases the run.";
    match h {
        Hold::Abrupt(r) => (
            "abrupt",
            format!("The last step was abrupt. {WAITS}"),
            reasons(f, r),
        ),
        Hold::NotJudged(r) => (
            "not_judged",
            format!("The last step could not be judged. {WAITS}"),
            reasons(f, r),
        ),
        Hold::FarOver(w) => (
            "far_over",
            format!("A burst read far over a response limit. {WAITS}"),
            vec![format!(
                "Gauge {} read {:.1} dB over its limit at {:.2} Hz, over {} {}.",
                f.channel(w.at.gauge),
                w.at.over_db,
                f.hz(w.at.line),
                words::count(w.frames, "frame"),
                under(w.stage_db, "the level asked for")
            )],
        ),
        Hold::GaugeFell(g) if !g.limited => (
            "control_gauge",
            format!("A control gauge fell far under its prediction. {WAITS}"),
            vec![
                fell_words(g),
                "Every level is shaped to what the control gauges read, so the next would drive \
                 the article harder to make up for this one. No higher level is played, and \
                 the model does not take this one. Check the gauge, its cable and its input."
                    .into(),
            ],
        ),
        Hold::GaugeFell(g) => (
            "limit_gauge",
            format!("A limit gauge fell far under its prediction. {WAITS}"),
            vec![
                fell_words(g),
                "Its limit can not protect anything while it reads low, so no higher level is \
                 played. Check the gauge, its cable and its input. This is a check on the gauge; \
                 the verdict and the closing survey judge the article."
                    .into(),
            ],
        ),
        Hold::NotRepeatable => (
            "not_repeatable",
            format!("The two opening surveys differ. {WAITS}"),
            vec![
                "The second survey does not match the first, so a change with level could not be \
                 told from a change with time."
                    .into(),
            ],
        ),
        Hold::NotReached { asked_db } => (
            "not_reached",
            format!("A level was tried as often as allowed and not reached. {WAITS}"),
            vec![format!(
                "Each burst for the level {} was held or cut.",
                under_ceiling(*asked_db)
            )],
        ),
        Hold::Overloaded(c) => (
            "overloaded",
            format!("An input was overloaded. {WAITS}"),
            vec![overloaded_words(c)],
        ),
        Hold::SurveyOverLimit(w) => (
            "survey_over_limit",
            format!("A survey ran into a response limit. {WAITS}"),
            vec![sentence(&format!(
                "gauge {} read {:.1} dB over its limit at {:.2} Hz",
                f.channel(w.gauge),
                w.over_db,
                f.hz(w.line)
            ))],
        ),
        Hold::BurstOverLimit(w) => (
            "burst_over_limit",
            format!("A burst was cut on a response limit and the run ended there. {WAITS}"),
            vec![sentence(&format!(
                "gauge {} read {:.1} dB over its limit at {:.2} Hz",
                f.channel(w.gauge),
                w.over_db,
                f.hz(w.line)
            ))],
        ),
    }
}

// ---- spectra ----------------------------------------------------------------------------

/// One level's response on the lines a spectrum is sent on.
#[derive(Debug, Clone)]
pub struct LevelSpectra {
    /// dB under the ceiling; none for the survey.
    pub level_db: Option<f64>,
    /// `[line, gauge, drive]`.
    pub response: MatrixStack,
    /// `[line, gauge]`.
    pub coherence: Vec<f64>,
    /// `[line, singular value]`, of the drives to the controls, the largest first.
    pub singular: Vec<f64>,
    pub singulars: usize,
}

/// One burst's PSDs on the band's lines.
#[derive(Debug, Clone)]
pub struct BurstSpectra {
    /// `[band line, control]`.
    pub asked: Vec<f64>,
    /// `[band line, gauge]`.
    pub predicted: Vec<f64>,
    pub measured: Option<Vec<f64>>,
    /// `[band line, drive]`.
    pub drives: Vec<f64>,
}

/// The spectra a reader may ask for, kept beside the engine so that reading them never
/// waits for a step.
#[derive(Debug, Default)]
pub struct Spectra {
    pub levels: Vec<LevelSpectra>,
    pub bursts: Vec<BurstSpectra>,
    /// The later surveys, by part, with no level of their own.
    pub surveys: Vec<(&'static str, LevelSpectra)>,
    /// `[band line, watched gauge]`.
    pub limit: Vec<f64>,
    pub live: Option<LiveSpectra>,
}

/// What `model_finder.live` answers from, as it was at the last status.
#[derive(Debug, Clone)]
pub struct LiveSpectra {
    /// `survey`, `burst` or `next_burst`.
    pub what: &'static str,
    pub part: &'static str,
    /// The burst's level and kind, and the level under it that the spectra are at.
    pub burst: Option<(f64, BurstKind, f64)>,
    pub frames: usize,
    /// `[band line, control]`.
    pub asked: Option<Vec<f64>>,
    /// `[band line, gauge]`.
    pub predicted: Option<Vec<f64>>,
    pub measured: Option<Vec<f64>>,
    pub worst: Option<WorstLine>,
}

/// What plays in `part` now, or the burst that is `next`.
pub fn live_spectra(
    m: &ModelFinder,
    f: &Facts,
    part: &'static str,
    next: Option<&Prediction>,
) -> Option<LiveSpectra> {
    let gauges = f.gauges.len();
    let over = |p: &[f64]| p[f.band.0 * gauges..f.band.1 * gauges].to_vec();
    let now = m.running_spectrum();
    let playing = m.playing();
    let (what, said, stage_db) = match (&playing, next) {
        (Some(p), _) => {
            let stage = p.stages_db.get(p.stage).copied().unwrap_or(0.0);
            ("burst", Some(&p.predicted), stage)
        }
        (None, Some(n)) => ("next_burst", Some(n), 0.0),
        (None, None) => ("survey", None, 0.0),
    };
    if said.is_none() && now.is_none() {
        return None;
    }
    // The prediction is for the level asked for; power is lower by the stage.
    let down = 10f64.powf(stage_db / 10.0);
    Some(LiveSpectra {
        what,
        part,
        burst: said.map(|p| (p.asked_db, p.kind, stage_db)),
        frames: now.as_ref().map_or(0, |n| n.frames),
        asked: said.map(|p| asked_spectrum(m, f, p.asked_db + stage_db)),
        predicted: said.map(|p| over(&p.response).iter().map(|x| down * x).collect()),
        measured: now.as_ref().map(|n| over(&n.power)),
        worst: now.map(|n| n.worst),
    })
}

/// The reference at `db` under the ceiling, `[band line, control]`.
fn asked_spectrum(m: &ModelFinder, f: &Facts, db: f64) -> Vec<f64> {
    let power = 10f64.powf((f.ceiling_db + db) / 10.0);
    let sdm = &m.config().shape_reference().spec.sdm;
    (f.band.0..f.band.1)
        .flat_map(|l| (0..f.controls).map(move |i| power * sdm.get(l, i, i).re))
        .collect()
}

pub fn level_spectra(m: &ModelFinder, f: &Facts, k: usize) -> LevelSpectra {
    let l = &m.levels()[k];
    let level_db = l.asked_db.map(|db| db - f.ceiling_db);
    response_spectra(f, level_db, &l.response, &l.measured)
}

/// The second opening survey or the closing one, once it is measured, its response as it
/// was measured with the station's own delay.
pub fn survey_spectra(m: &ModelFinder, f: &Facts, part: &str) -> Option<LevelSpectra> {
    let measured = match part {
        "opening_survey_2" => m.second_survey()?,
        _ => m.closing_survey()?,
    };
    let floor = m.config().burst.direction_floor;
    let (hand, _) = InHand::with(None, measured, floor, 0.0, f.df_hz).ok()?;
    Some(response_spectra(f, None, &hand, measured))
}

fn response_spectra(
    f: &Facts,
    level_db: Option<f64>,
    hand: &InHand,
    measured: &Measured,
) -> LevelSpectra {
    let lines = f.lines();
    let (_, gauges, drives) = hand.response.dims();
    let mut response = MatrixStack::zeros(lines.len(), gauges, drives);
    let mut controls = MatrixStack::zeros(lines.len(), f.controls, drives);
    let mut coherence = Vec::with_capacity(lines.len() * gauges);
    for (to, line) in lines.iter().enumerate() {
        for g in 0..gauges {
            coherence.push(measured.coherence(*line, g));
            for d in 0..drives {
                let h: C64 = hand.response.get(*line, g, d);
                response.set(to, g, d, h);
                if g < f.controls {
                    controls.set(to, g, d, h);
                }
            }
        }
    }
    let singulars = f.controls.min(drives);
    // A decomposition that fails leaves no singular values and the rest as it is.
    let singular = linalg::svd(&controls).map(|s| s.s).unwrap_or_default();
    LevelSpectra {
        level_db,
        response,
        coherence,
        singular,
        singulars,
    }
}

pub fn burst_spectra(m: &ModelFinder, f: &Facts, k: usize, from: usize) -> BurstSpectra {
    let b = &m.bursts()[k];
    let gauges = f.gauges.len();
    let down = 10f64.powf(stage(b).unwrap_or(0.0) / 10.0);
    let band = f.band.0..f.band.1;
    let over = |p: &[f64]| p[f.band.0 * gauges..f.band.1 * gauges].to_vec();
    BurstSpectra {
        asked: asked_spectrum(m, f, b.asked_db + stage(b).unwrap_or(0.0)),
        predicted: over(&predicted(m, f, b, from)),
        measured: b
            .level
            .and_then(|i| m.levels().get(i))
            .map(|l| over(&l.measured.est.auto)),
        drives: band
            .flat_map(|l| (0..f.drives.len()).map(move |d| down * b.drive.get(l, d, d).re))
            .collect(),
    }
}

/// `model_finder.frf` at `gauge` and `drive`, both by place in the engine's order.
pub fn frf_json(f: &Facts, s: &Spectra, gauge: usize, drive: usize) -> Value {
    let lines = f.lines();
    let one = |l: &LevelSpectra| {
        let h = |i: usize| l.response.get(i, gauge, drive);
        let n = lines.len();
        let gauges = f.gauges.len();
        json!({
            "magnitude": (0..n).map(|i| num(h(i).norm())).collect::<Vec<_>>(),
            "phase_deg": (0..n).map(|i| num(h(i).arg().to_degrees())).collect::<Vec<_>>(),
            "coherence": (0..n).map(|i| num(l.coherence[i * gauges + gauge])).collect::<Vec<_>>(),
            "singular_values": (0..l.singular.len().min(l.singulars)).map(|j| {
                l.singular.iter().skip(j).step_by(l.singulars).map(|x| num(*x)).collect::<Vec<_>>()
            }).collect::<Vec<_>>(),
        })
    };
    let levels = s.levels.iter().enumerate().map(|(k, l)| {
        let mut v = one(l);
        v["level"] = Value::from(k);
        v["level_db"] = l.level_db.map_or(Value::Null, rounded);
        v
    });
    let surveys = s.surveys.iter().map(|(part, l)| {
        let mut v = one(l);
        v["part"] = Value::from(*part);
        v
    });
    json!({"gauge": f.gauges[gauge].0, "drive": f.drives[drive].0,
           "unit": format!("{}/V", f.gauges[gauge].1),
           "frequency_hz": lines.iter().map(|l| num(f.hz(*l))).collect::<Vec<_>>(),
           "levels": levels.collect::<Vec<_>>(), "surveys": surveys.collect::<Vec<_>>()})
}

/// The most values `model_finder.frf_matrix` answers with, over every level, gauge, drive
/// and point: about half a megabyte as text.
const MATRIX_VALUES: usize = 60_000;
/// The most points of one of its curves.
const MATRIX_POINTS: usize = 256;

/// `x` to four figures, as many as a small plot shows.
fn four_figures(x: f64) -> Value {
    if x == 0.0 || !x.is_finite() {
        return num(x);
    }
    let digits = (3 - x.abs().log10().floor() as i32).clamp(0, 300);
    let scale = 10f64.powi(digits);
    num((x * scale).round() / scale)
}

/// `model_finder.frf_matrix` for the levels numbered in `levels`: the magnitude of every
/// pair, each point the largest of the lines it stands for, so that no peak is lost.
pub fn frf_matrix_json(f: &Facts, s: &Spectra, levels: &[usize]) -> Value {
    let (gauges, drives) = (f.gauges.len(), f.drives.len());
    let curves = levels.len().max(1) * gauges * drives;
    let points = (MATRIX_VALUES / curves).clamp(1, MATRIX_POINTS);
    let n = f.band.1 - f.band.0;
    let step = n.div_ceil(points).max(1);
    let groups: Vec<_> = (0..n).step_by(step).map(|a| a..(a + step).min(n)).collect();
    let middle = |r: &std::ops::Range<usize>| f.band.0 + (r.start + r.end - 1) / 2;
    let curve = |l: &LevelSpectra, g: usize, d: usize| -> Vec<Value> {
        let largest = |r: &std::ops::Range<usize>| {
            let all = r.clone().map(|i| l.response.get(i, g, d).norm());
            all.fold(0.0, f64::max)
        };
        groups.iter().map(|r| four_figures(largest(r))).collect()
    };
    let level = |k: &usize| {
        let l = &s.levels[*k];
        let row = |g| (0..drives).map(|d| curve(l, g, d)).collect::<Vec<_>>();
        json!({"level": k, "level_db": l.level_db.map_or(Value::Null, rounded),
               "magnitude": (0..gauges).map(row).collect::<Vec<_>>()})
    };
    json!({
        "gauges": f.gauges.iter().map(|(c, u)| json!({"channel": c, "unit": format!("{u}/V")}))
            .collect::<Vec<_>>(),
        "drives": f.drives.iter().map(|d| d.0).collect::<Vec<_>>(),
        "frequency_hz": groups.iter().map(|r| num(f.hz(middle(r)))).collect::<Vec<_>>(),
        "lines_per_point": step,
        "levels": levels.iter().map(level).collect::<Vec<_>>(),
    })
}

/// `model_finder.live` for the gauge at place `gauge`.
pub fn live_json(f: &Facts, s: &Spectra, gauge: usize) -> Value {
    let lines = f.lines();
    let pick = |v: &[f64], width: usize| -> Vec<Value> {
        let at = lines.iter().map(|l| (l - f.band.0) * width + gauge);
        at.map(|i| num(v[i])).collect()
    };
    let l = s.live.as_ref();
    let burst = l.and_then(|l| l.burst);
    let all = |v: Option<&Vec<f64>>| v.map(|v| pick(v, f.gauges.len()));
    json!({
        "gauge": f.gauges[gauge].0, "unit": format!("{}²/Hz", f.gauges[gauge].1),
        "what": l.map_or("nothing", |l| l.what), "part": l.map(|l| l.part),
        "asked_db": burst.map(|b| rounded(b.0)), "kind": burst.map(|b| kind_name(b.1)),
        "stage_db": burst.map(|b| rounded(b.2)), "frames": l.map_or(0, |l| l.frames),
        "frequency_hz": lines.iter().map(|l| num(f.hz(*l))).collect::<Vec<_>>(),
        "asked": l.and_then(|l| l.asked.as_ref()).filter(|_| gauge < f.controls)
            .map(|v| pick(v, f.controls)),
        "predicted": all(l.and_then(|l| l.predicted.as_ref())),
        "measured": all(l.and_then(|l| l.measured.as_ref())),
        "limit": (gauge < f.watched && !s.limit.is_empty()).then(|| pick(&s.limit, f.watched)),
        "worst": l.and_then(|l| l.worst).map(|w| f.worst(&w)),
    })
}

/// `model_finder.burst` for the burst at place `k` and `gauge` by its place.
pub fn burst_spectra_json(f: &Facts, s: &Spectra, k: usize, gauge: usize) -> Value {
    let b = &s.bursts[k];
    let lines = f.lines();
    let pick = |v: &[f64], width: usize, at: usize| -> Vec<Value> {
        lines
            .iter()
            .map(|l| num(v[(l - f.band.0) * width + at]))
            .collect()
    };
    json!({
        "burst": k + 1, "gauge": f.gauges[gauge].0,
        "unit": format!("{}²/Hz", f.gauges[gauge].1),
        "frequency_hz": lines.iter().map(|l| num(f.hz(*l))).collect::<Vec<_>>(),
        "asked": (gauge < f.controls).then(|| pick(&b.asked, f.controls, gauge)),
        "predicted": pick(&b.predicted, f.gauges.len(), gauge),
        "measured": b.measured.as_ref().map(|m| pick(m, f.gauges.len(), gauge)),
        "limit": (gauge < f.watched).then(|| pick(&s.limit, f.watched, gauge)),
        "drives": f.drives.iter().enumerate().map(|(d, (c, _))| {
            json!({"channel": c, "psd": pick(&b.drives, f.drives.len(), d)})
        }).collect::<Vec<_>>(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_article_model::check::{Alarms, Extent, GaugeReading};
    use hertzforge_article_model::header::{Reading, ThirdOctave};

    fn at(value: f64) -> ThirdOctave {
        ThirdOctave {
            center_hz: 200.0,
            value,
        }
    }

    fn facts() -> Facts {
        Facts {
            gauges: vec![(3, "g".into()), (7, "g".into())],
            drives: vec![(1, 1.0)],
            controls: 2,
            watched: 2,
            band: (1, 2),
            df_hz: 1.0,
            ceiling_db: 0.0,
            ladder_db: Vec::new(),
            budget_s: 1.0,
            planned_s: (0.0, 0.0),
            most_closings: 3,
            entry_s: 0.0,
        }
    }

    fn check(verdict: Judged, whole: f64, gauge: f64) -> Check {
        let gauges = [(0, 0.01), (1, gauge)].map(|(gauge, value)| GaugeReading {
            gauge,
            worst: Some(at(value)),
            judged: 1.0,
            is_change: value > 0.1,
            set_aside: Vec::new(),
            bands: 1,
        });
        Check {
            verdict,
            if_same: verdict,
            reading: Some(Reading {
                method: "test".into(),
                whole_band_median: 0.01,
                worst_third_octave: at(whole),
                resonance_shifts: Vec::new(),
                resonances_appeared: Vec::new(),
                resonances_gone: Vec::new(),
                significant_line_fraction: 0.1,
                worst_gauge: None,
                gauges_not_judged: None,
                bands_not_judged: None,
            }),
            gauges: gauges.into(),
            alarms: Alarms::default(),
            gates: Gates::default(),
            sorting: Vec::new(),
            extent: Extent::Nowhere,
            delay: None,
            worst_band_noise: None,
        }
    }

    fn closing(verdict: Judged, whole: f64, gauge: f64) -> Value {
        check_json(
            &facts(),
            &check(verdict, whole, gauge),
            "The closing survey",
        )
    }

    /// The reading is over all gauges, so a verdict that one gauge makes says which one.
    #[test]
    fn a_closing_verdict_one_gauge_makes_names_the_gauge() {
        let alone = closing(Judged::Changed, 0.05, 0.4);
        assert_eq!(alone["reading"], 5.0);
        let message = alone["message"].as_str().unwrap();
        assert!(
            message.ends_with("Channel 7 by itself reads 40.0% near 200 Hz."),
            "{message}"
        );
        for (verdict, whole) in [(Judged::Changed, 0.5), (Judged::Current, 0.05)] {
            let said = closing(verdict, whole, 0.4);
            let message = said["message"].as_str().unwrap();
            assert!(!message.contains("by itself"), "{message}");
        }
    }

    /// Many channels, levels and lines still make an answer of bounded size, and each point
    /// is the largest of its lines.
    #[test]
    fn the_matrix_of_every_pair_is_bounded_and_keeps_its_peaks() {
        let (gauges, drives, lines) = (24, 8, 5000);
        let mut f = facts();
        f.gauges = (0..gauges as u32).map(|c| (c, "g".into())).collect();
        f.drives = (0..drives as u32).map(|c| (100 + c, 1.0)).collect();
        f.band = (10, 10 + lines);
        let mut response = MatrixStack::zeros(lines, gauges, drives);
        response.set(4321, 5, 3, C64::new(0.0, 1234.56));
        let level = LevelSpectra {
            level_db: None,
            response,
            coherence: Vec::new(),
            singular: Vec::new(),
            singulars: drives,
        };
        let s = Spectra {
            levels: vec![level; 9],
            ..Spectra::default()
        };
        let every: Vec<usize> = (0..9).collect();
        let all = frf_matrix_json(&f, &s, &every);
        let curve = |v: &Value, l: usize| v["levels"][l]["magnitude"][5][3].clone();
        let points = curve(&all, 8).as_array().unwrap().len();
        assert!(points * 9 * gauges * drives <= MATRIX_VALUES, "{points}");
        assert!(all.to_string().len() < 1 << 20);
        let one = frf_matrix_json(&f, &s, &[2]);
        for v in [curve(&all, 8), curve(&one, 0)] {
            assert!(v.as_array().unwrap().contains(&num(1235.0)), "{v}");
        }
        assert_eq!(curve(&one, 0).as_array().unwrap().len(), 250);
        assert_eq!(four_figures(0.000123456), num(0.0001235));
    }

    #[test]
    fn an_overloaded_input_is_named_in_the_singular() {
        assert!(overloaded_words(&[3]).starts_with("The input of channel 3 overloaded"));
        assert!(overloaded_words(&[3, 4]).starts_with("The inputs of channels 3 and 4 overloaded"));
    }

    #[test]
    fn an_article_on_its_way_back_is_said_in_its_own_words() {
        let said = |verdicts: &[Judged], coming_back| {
            let survey = |v: &Judged| {
                let time = SurveyRecord {
                    started_unix: 0.0,
                    time_s: 21.0,
                    ceiling_s: 0.1,
                    entry_s: 0.0,
                    stage_db: 0.0,
                };
                (time, check(*v, 0.3, 0.3))
            };
            let taken = verdicts.iter().map(survey).collect();
            closing_json(
                &facts(),
                &Closing {
                    taken,
                    coming_back,
                    set_aside: Vec::new(),
                },
                true,
            )
        };
        let v = said(&[Judged::Changed, Judged::Drifted], true);
        assert_eq!(v["verdict"], "coming_back");
        assert_eq!(v["label"], "Not Back Within the Time Allowed");
        assert_eq!(v["surveys"], 2);
        assert_eq!(v["after_s"].as_f64(), Some(21.0));
        assert_eq!(v["size"], "drifted");
        let v = said(&[Judged::Changed, Judged::Changed], false);
        assert_eq!(v["verdict"], "different");
        assert_eq!(v["size"], "changed");
        assert_eq!(v["label"], "Different at the End of the Run");
        let message = v["message"].as_str().unwrap();
        for part in [
            "It differs by 30.0% in the worst third octave, Changed against the gates of 5.0% and \
             10.0%.",
            "The closing surveys ran for 42 s and did not see it coming back; a low-level survey \
             later will show whether it recovers.",
        ] {
            assert!(message.contains(part), "{message}");
        }
        assert!(
            message.contains("2 closing surveys were 42 seconds of low-level drive, 0.2 seconds"),
            "{message}"
        );
        let v = said(&[Judged::Changed, Judged::Current], false);
        assert_eq!(v["verdict"], "current");
        let message = v["message"].as_str().unwrap();
        assert!(
            message.contains("needed that time to come back"),
            "{message}"
        );
    }

    /// No closing verdict says what made the article differ.
    #[test]
    fn a_closing_verdict_names_no_cause() {
        for verdict in [Judged::Drifted, Judged::Changed] {
            for coming_back in [false, true] {
                let time = SurveyRecord {
                    started_unix: 0.0,
                    time_s: 21.0,
                    ceiling_s: 0.1,
                    entry_s: 0.0,
                    stage_db: 0.0,
                };
                let taken = vec![(time, check(verdict, 0.3, 0.3)); 3];
                let v = closing_json(
                    &facts(),
                    &Closing {
                        taken,
                        coming_back,
                        set_aside: Vec::new(),
                    },
                    true,
                );
                let said = format!("{} {}", v["label"], v["message"]).to_lowercase();
                for cause in ["the climb changed", "changed by this run", "damage"] {
                    assert!(!said.contains(cause), "{said}");
                }
            }
        }
    }

    #[test]
    fn a_survey_taken_again_moves_the_reading_only_when_it_matches() {
        let survey = SurveyRecord {
            started_unix: 1000.0,
            time_s: 21.0,
            ceiling_s: 0.1,
            entry_s: 0.0,
            stage_db: 0.0,
        };
        let at_end = Closing {
            taken: vec![(survey, check(Judged::Changed, 0.3, 0.3))],
            coming_back: false,
            set_aside: Vec::new(),
        };
        let mut closing = closing_json(&facts(), &at_end, true);
        let was = closing.clone();
        let again = |verdict, whole, after| {
            let outcome = Ok(check(verdict, whole, whole));
            again_json(
                &facts(),
                &SurveyAgain {
                    survey,
                    outcome,
                    set_aside: Vec::new(),
                },
                after,
                &Signed::now("A", "Bench".into()),
                None,
            )
        };
        let outcome = Err("An input was overloaded.".into());
        let failed = SurveyAgain {
            survey,
            outcome,
            set_aside: Vec::new(),
        };
        let failed = again_json(
            &facts(),
            &failed,
            30.0,
            &Signed::now("A", "Bench".into()),
            None,
        );
        assert_eq!(failed["verdict"], "not_measured");
        let still = again(Judged::Drifted, 0.07, 130.0);
        assert_eq!(still["label"], "Still Different After 3 min");
        add_again(&mut closing, &[failed.clone(), still.clone()]);
        for k in ["verdict", "label", "message", "reading", "original"] {
            assert_eq!(closing[k], was[k], "{k}");
        }
        let back = again(Judged::Current, 0.01, 1500.0);
        add_again(&mut closing, &[failed, still, back]);
        assert_eq!(closing["verdict"], "came_back");
        assert_eq!(closing["label"], "Came Back After 25 min");
        assert_eq!(closing["original"]["verdict"], "different");
        assert_eq!(closing["original"]["reading"], was["reading"]);
        assert_eq!(closing["original"]["message"], was["message"]);
        assert_eq!(closing["again"].as_array().unwrap().len(), 3);
        assert_eq!(closing["may_survey_again"], false);
    }

    #[test]
    fn a_level_is_said_to_the_tenth_and_never_as_minus_nothing() {
        for (db, words) in [
            (0.0, "at its level"),
            (-0.0, "at its level"),
            (-0.04, "at its level"),
            (0.04, "at its level"),
            (-0.06, "0.1 dB under its level"),
            (-3.0, "3.0 dB under its level"),
        ] {
            assert_eq!(under(db, "its level"), words, "{db}");
        }
        assert_eq!(under_ceiling(-1e-9), "at the ceiling");
    }
}
