//! What the engine holds, as the protocol says it (schema/PROTOCOL.md, "Model Finder
//! Plan", "Model Finder Run State" and "Model Finder Spectra"). Nothing here drives or
//! waits: every function reads the engine and returns.

use super::config::{sentence, Ready, WireFinder};
use crate::protocol::num;
use crate::table::unit_name;
use hertzforge_article_model::check::Check;
use hertzforge_article_model::header::Gates;
use hertzforge_article_model::ledger::Verdict as Judged;
use hertzforge_channel_table::ChannelTable;
use hertzforge_mimo_random::{guards, ReferenceSpec};
use hertzforge_model_finder::config::at_level;
use hertzforge_model_finder::engine::SurveyRecord;
use hertzforge_model_finder::level::Measured;
use hertzforge_model_finder::shape::Shaper;
use hertzforge_model_finder::watch::{referred, worst_line};
use hertzforge_model_finder::{
    Burst, BurstKind, BurstOutcome, Hold, ModelFinder, PlanPart, StepVerdict, Verdict, WorstLine,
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
fn rounded(db: f64) -> Value {
    num((db * 1e9).round() / 1e9)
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
    pub budget_s: Option<f64>,
    /// `(time_s of one survey, time_s of one burst)`, as planned.
    pub planned_s: (f64, f64),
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
            budget_s: c.exposure_budget_s,
            planned_s: (
                time(|p| !matches!(p, PlanPart::Level(_) | PlanPart::NarrowDips(_))),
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
                PlanPart::NarrowDips(db) => ("narrow_dips", Some(db)),
                PlanPart::ClosingSurvey => ("closing_survey", None),
            };
            let at = start;
            start += row.time_s;
            json!({"part": part, "level_db": level.map(rounded), "response_db": fin(row.response_db),
                   "response_percent": fin(row.response_percent),
                   "control_rms": per_channel(&c.controls, row.control_rms.iter().copied()),
                   "start_s": num(at), "time_s": num(row.time_s),
                   "full_level_s": num(row.full_level_s),
                   "ceiling_s": num(row.full_level_s * to_ceiling)})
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
        "growth_cap_db": num(c.growth_cap_db), "budget_s": c.exposure_budget_s.map(num),
        "rows": rows,
        "time_s": num(plan.time_s), "full_level_s": num(plan.full_level_s),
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
                "It stayed {:.1} dB under its level: the next step was predicted {:.1} dB over \
                 the limit at gauge {}, {:.2} Hz.",
                -stage_db,
                projected.over_db,
                f.channel(projected.gauge),
                f.hz(projected.line)
            ),
            Some(projected),
        ),
        BurstOutcome::Cut { stage_db, on, .. } => (
            "cut",
            format!(
                "It was cut {:.1} dB under its level: gauge {} read {:.1} dB over its limit at \
                 {:.2} Hz.",
                -stage_db,
                f.channel(on.gauge),
                on.over_db,
                f.hz(on.line)
            ),
            Some(on),
        ),
        BurstOutcome::Refused(why) => ("refused", why.join(" "), None),
        BurstOutcome::Overloaded(c) => ("overloaded", overloaded_words(c), None),
        BurstOutcome::Stopped => (
            "stopped",
            "It was stopped before its level was measured.".to_owned(),
            None,
        ),
    };
    json!({"what": what, "message": message, "worst": worst.map(|w| f.worst(w))})
}

fn overloaded_words(channels: &[u32]) -> String {
    let list: Vec<String> = channels.iter().map(u32::to_string).collect();
    format!(
        "The input of channel {} was overloaded, so what it measured cannot be used.",
        list.join(", ")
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
    let lowered = |s: Shaper| b.shaping.lines(s).len();
    json!({
        "n": k + 1, "asked_db": rounded(b.asked_db), "response_db": num(f.ceiling_db + b.asked_db),
        "kind": match b.kind {
            BurstKind::Ladder => "ladder",
            BurstKind::HalfStep => "half_step",
            BurstKind::Retry => "retry",
            BurstKind::NarrowDips => "narrow_dips",
        },
        "outcome": outcome_json(f, b),
        "reached_db": reached.map(rounded), "stages_db": nums(&b.stages_db),
        "time_s": num(b.time_s), "ceiling_s": num(b.ceiling_s),
        "controls": controls, "drives": drives, "headroom": headroom,
        "worst_measured": b.worst.map(|w| {
            let mut v = f.worst(&w.at);
            v["frames"] = Value::from(w.frames);
            v["stage_db"] = rounded(w.stage_db);
            v
        }),
        "worst_expected": b.worst_expected.map(|w| f.worst(&w)),
        "lowered_lines": {"neighbor_bound": lowered(Shaper::NeighborBound),
                          "widened_dips": lowered(Shaper::WidenedDips),
                          "growth_cap": lowered(Shaper::GrowthCap),
                          "response_limits": lowered(Shaper::ResponseLimit)},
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
           "ceiling_s": num(s.ceiling_s)})
}

/// The highest level measured, dB under the ceiling; none before the first burst's.
pub fn highest_db(m: &ModelFinder, f: &Facts) -> Option<f64> {
    m.levels()
        .iter()
        .filter_map(|l| l.asked_db)
        .reduce(f64::max)
        .map(|db| db - f.ceiling_db)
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
    let mut driven: f64 = m.opening().iter().map(|s| s.time_s).sum();
    driven += m.bursts().iter().map(|b| b.time_s).sum::<f64>();
    if let Some((s, _)) = m.closing() {
        surveys.push(survey_json("closing_survey", s));
        driven += s.time_s;
    }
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
        let surveys_left = 3usize.saturating_sub(surveys.len()) as f64;
        let levels_left = if climbing { to_come.len() } else { 0 } as f64;
        surveys_left * f.planned_s.0 + levels_left * f.planned_s.1
    };
    out.insert(
        "progress".into(),
        json!({"next_db": to_come.first().filter(|_| climbing).map(|x| rounded(*x)),
               "levels_done": f.ladder_db.len() - to_come.len(), "levels_planned": f.ladder_db.len(),
               "driven_s": num(driven), "left_s": num(left)}),
    );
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
        json!({"driven_s": num(driven), "ceiling_s": num(m.exposure_s()),
               "budget_s": f.budget_s.map(num),
               "left_s": f.budget_s.map(|b| num((b - m.exposure_s()).max(0.0))),
               "highest": if m.levels().is_empty() { json!([]) } else { per_channel(&channels, most) }}),
    );
    out.insert("closing".into(), closing_json(f, m));
    out
}

/// The members [`measured_json`] gives, before anything is measured.
pub fn unmeasured_json(f: &Facts) -> Map<String, Value> {
    let levels = f.ladder_db.len();
    let left = 3.0 * f.planned_s.0 + levels as f64 * f.planned_s.1;
    let v = json!({
        "progress": {"next_db": f.ladder_db.first().map(|x| rounded(*x)), "levels_done": 0,
                     "levels_planned": levels, "driven_s": 0.0, "left_s": num(left)},
        "surveys": [], "repeat": null, "bursts": [], "resonances": [],
        "exposure": {"driven_s": 0.0, "ceiling_s": 0.0, "budget_s": f.budget_s.map(num),
                     "left_s": f.budget_s.map(num), "highest": []},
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
    let rows = m.resonances().iter().map(|r| {
        let mut by = vec![(None, r.f_hz, r.damping_ratio)];
        for l in m.levels().iter().filter(|l| l.asked_db.is_some()) {
            let found = l.response.resonances.iter().find(|x| x.mode == r.mode);
            if let (Some(x), Some(db)) = (found, l.asked_db) {
                by.push((Some(db - f.ceiling_db), x.f_hz, x.damping_ratio));
            }
        }
        // The highest level it was found at: levels are not always played in order.
        let top = by
            .iter()
            .copied()
            .reduce(|a, b| if b.0 >= a.0 { b } else { a })
            .unwrap_or((None, r.f_hz, r.damping_ratio));
        json!({"mode": r.mode, "survey_hz": num(r.f_hz), "hz": num(top.1),
               "level_db": top.0.map(rounded),
               "change_percent": fin(100.0 * (top.1 / r.f_hz - 1.0)),
               "survey_damping_percent": fin(100.0 * r.damping_ratio),
               "damping_percent": fin(100.0 * top.2),
               "by_level": by.iter().map(|(db, hz, z)| {
                   json!({"level_db": db.map(rounded), "hz": num(*hz), "damping_percent": fin(100.0 * z)})
               }).collect::<Vec<_>>()})
    });
    Value::Array(rows.collect())
}

fn closing_json(f: &Facts, m: &ModelFinder) -> Value {
    m.closing().map_or(Value::Null, |(_, c)| check_json(f, c))
}

fn check_json(f: &Facts, c: &Check) -> Value {
    let (verdict, label, message) = match c.verdict {
        Judged::Current => (
            "current",
            "Unchanged by This Run",
            "The closing survey matches the opening one.",
        ),
        Judged::Drifted => (
            "drifted",
            "Drifted",
            "The closing survey is close to the opening one and does not match it.",
        ),
        Judged::Changed => (
            "changed",
            "Changed by This Run",
            "The closing survey does not match the opening one: the climb changed the article or \
             its setup.",
        ),
        Judged::NotJudgedSetup => (
            "not_judged_setup",
            "Not Judged",
            "The closing survey could not be judged: an input or a drive changed.",
        ),
        Judged::NotJudgedBurst => (
            "not_judged_burst",
            "Not Judged",
            "The closing survey could not be judged: its measurement was too poor.",
        ),
        Judged::ComparedOnly => (
            "compared_only",
            "Compared Only",
            "The closing survey was compared with the opening one and not judged.",
        ),
    };
    let (below, above) = gates(&c.gates);
    let reading = c
        .reading
        .as_ref()
        .map(|r| fin(100.0 * r.worst_third_octave.value));
    let message = match gauge_alone(f, c) {
        Some(gauge) => format!("{message} {gauge}"),
        None => message.into(),
    };
    json!({"verdict": verdict, "label": label, "message": message, "reading": reading,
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
                "Gauge {} read {:.1} dB over its limit at {:.2} Hz, over {} frames {:.1} dB under \
                 the level asked for.",
                f.channel(w.at.gauge),
                w.at.over_db,
                f.hz(w.at.line),
                w.frames,
                -w.stage_db
            )],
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
                "Each burst at {:.1} dB under the ceiling was held or cut below it.",
                -asked_db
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
    /// `[band line, watched gauge]`.
    pub limit: Vec<f64>,
}

pub fn level_spectra(m: &ModelFinder, f: &Facts, k: usize) -> LevelSpectra {
    let l = &m.levels()[k];
    let lines = f.lines();
    let (_, gauges, drives) = l.response.response.dims();
    let mut response = MatrixStack::zeros(lines.len(), gauges, drives);
    let mut controls = MatrixStack::zeros(lines.len(), f.controls, drives);
    let mut coherence = Vec::with_capacity(lines.len() * gauges);
    for (to, line) in lines.iter().enumerate() {
        for g in 0..gauges {
            coherence.push(l.measured.coherence(*line, g));
            for d in 0..drives {
                let h: C64 = l.response.response.get(*line, g, d);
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
        level_db: l.asked_db.map(|db| db - f.ceiling_db),
        response,
        coherence,
        singular,
        singulars,
    }
}

pub fn burst_spectra(m: &ModelFinder, f: &Facts, k: usize, from: usize) -> BurstSpectra {
    let b = &m.bursts()[k];
    let gauges = f.gauges.len();
    let at = f.ceiling_db + b.asked_db + stage(b).unwrap_or(0.0);
    let power = 10f64.powf(at / 10.0);
    let sdm = &m.config().shape_reference().spec.sdm;
    let down = 10f64.powf(stage(b).unwrap_or(0.0) / 10.0);
    let band = f.band.0..f.band.1;
    let over = |p: &[f64]| p[f.band.0 * gauges..f.band.1 * gauges].to_vec();
    BurstSpectra {
        asked: band
            .clone()
            .flat_map(|l| (0..f.controls).map(move |i| power * sdm.get(l, i, i).re))
            .collect(),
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
    let levels: Vec<Value> = s
        .levels
        .iter()
        .enumerate()
        .map(|(k, l)| {
            let h = |i: usize| l.response.get(i, gauge, drive);
            let n = lines.len();
            let gauges = f.gauges.len();
            json!({
                "level": k, "level_db": l.level_db.map(rounded),
                "magnitude": (0..n).map(|i| num(h(i).norm())).collect::<Vec<_>>(),
                "phase_deg": (0..n).map(|i| num(h(i).arg().to_degrees())).collect::<Vec<_>>(),
                "coherence": (0..n).map(|i| num(l.coherence[i * gauges + gauge])).collect::<Vec<_>>(),
                "singular_values": (0..l.singular.len().min(l.singulars)).map(|j| {
                    l.singular.iter().skip(j).step_by(l.singulars).map(|x| num(*x)).collect::<Vec<_>>()
                }).collect::<Vec<_>>(),
            })
        })
        .collect();
    json!({"gauge": f.gauges[gauge].0, "drive": f.drives[drive].0,
           "unit": format!("{}/V", f.gauges[gauge].1),
           "frequency_hz": lines.iter().map(|l| num(f.hz(*l))).collect::<Vec<_>>(),
           "levels": levels})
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

    fn closing(verdict: Judged, whole: f64, gauge: f64) -> Value {
        let f = Facts {
            gauges: vec![(3, "g".into()), (7, "g".into())],
            drives: vec![(1, 1.0)],
            controls: 2,
            watched: 2,
            band: (1, 2),
            df_hz: 1.0,
            ceiling_db: 0.0,
            ladder_db: Vec::new(),
            budget_s: None,
            planned_s: (0.0, 0.0),
        };
        let gauges = [(0, 0.01), (1, gauge)].map(|(gauge, value)| GaugeReading {
            gauge,
            worst: Some(at(value)),
            judged: 1.0,
            is_change: value > 0.1,
        });
        check_json(
            &f,
            &Check {
                verdict,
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
                }),
                gauges: gauges.into(),
                alarms: Alarms::default(),
                gates: Gates::default(),
                sorting: Vec::new(),
                extent: Extent::Nowhere,
                delay: None,
                worst_band_noise: None,
            },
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
}
