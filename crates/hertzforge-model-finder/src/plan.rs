//! What a run will put on the article, worked out before anything is driven.

use crate::config::FinderConfig;
use hertzforge_random::LoopConfig;

/// One row of the plan: a survey or a level of the climb.
#[derive(Debug, Clone, PartialEq)]
pub struct PlanRow {
    pub what: PlanPart,
    /// The response asked for, dB against the highest reference of the series.
    pub response_db: f64,
    /// The same as a share of it in amplitude, percent.
    pub response_percent: f64,
    /// Each control gauge's rms asked for, in its unit. A survey is flat in drive, so
    /// its rms at one gauge is not known before it is measured and the figures are
    /// the reference's at that level.
    pub control_rms: Vec<f64>,
    /// Seconds the drives are on, ramps and entry levels included.
    pub time_s: f64,
    /// Those seconds as seconds at full level, counted by power.
    pub full_level_s: f64,
}

/// Which part of the run a row is.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum PlanPart {
    OpeningSurvey(u8),
    /// A level of the climb, dB under the ceiling.
    Level(f64),
    ClosingSurvey,
}

/// The table shown before a run, with what a person should know first.
#[derive(Debug, Clone, PartialEq)]
pub struct Plan {
    /// The ceiling against the highest reference of the series, dB.
    pub ceiling_db: f64,
    /// The reference the bursts are shaped to.
    pub shaped_to: String,
    pub rows: Vec<PlanRow>,
    pub time_s: f64,
    /// Seconds at full level, by power.
    pub full_level_s: f64,
    /// The same exposure as seconds at the ceiling, which a budget is stated in.
    pub ceiling_s: f64,
    /// The most the closing survey may add to `time_s` when the article needs time to come
    /// back and the budget allows it.
    pub closing_extra_s: f64,
    /// The most the run may come to, in the same seconds.
    pub budget_s: f64,
    /// Monitor gauges with no response limit.
    pub monitors_without_limit: Vec<u32>,
    pub warnings: Vec<String>,
}

/// The exposure budget of a run that names none, over what its plan comes to.
const BUDGET_OF_PLAN: f64 = 3.0;

/// Seconds `frames` half-overlapped frames take.
pub(crate) fn frames_s(frames: usize, frame_s: f64) -> f64 {
    (frames + 1) as f64 / 2.0 * frame_s
}

/// Frames measured at each entry level.
pub(crate) fn entry_frames(cfg: &FinderConfig) -> usize {
    cfg.burst.entry_frames.max(2 * cfg.drives.len() + 4)
}

/// A burst's time and its exposure as seconds at its own level, by power: whole
/// frames, since the drive is looked at once a frame.
pub(crate) fn burst_s(cfg: &FinderConfig, frame_s: f64) -> (f64, f64) {
    let whole = |frames: usize| (frames_s(frames, frame_s) / frame_s).ceil() * frame_s;
    let at_level = frame_s + whole(cfg.burst.frames);
    let (mut time, mut dose) = (at_level + frame_s, at_level);
    if cfg.protections.measured_limit.is_some() {
        for db in &cfg.burst.entry_db {
            let t = frame_s + whole(entry_frames(cfg));
            time += t;
            dose += t * 10f64.powf(db / 10.0);
        }
    }
    let Some(r) = cfg.trial.repeat else {
        return (time, dose);
    };
    // Each repeat goes through the entry levels again.
    let less = whole(cfg.burst.frames) - whole(r.frames);
    let n = r.signals as f64;
    (time + n * (time - less), dose + n * (dose - less))
}

/// The time the entry levels of a survey after the climb take, and their exposure as
/// seconds at the survey's level.
pub(crate) fn survey_entry_s(cfg: &FinderConfig, frame_s: f64) -> (f64, f64) {
    if cfg.protections.measured_limit.is_none() {
        return (0.0, 0.0);
    }
    let one = frame_s + (frames_s(entry_frames(cfg), frame_s) / frame_s).ceil() * frame_s;
    let power = cfg.survey.entry_db.map(|db| 10f64.powf(db / 10.0));
    (2.0 * one, one * power.iter().sum::<f64>())
}

impl Plan {
    /// The plan of a setup that [`FinderConfig::validate`] accepts.
    pub fn new(cfg: &FinderConfig, lc: &LoopConfig) -> Plan {
        let reference = cfg.shape_reference();
        let (band, df) = (reference.spec.band, reference.spec.df_hz);
        let rms: Vec<f64> = (0..cfg.controls.len())
            .map(|i| {
                let power = (band.0..band.1).map(|l| reference.spec.sdm.get(l, i, i).re);
                (power.sum::<f64>() * df).sqrt()
            })
            .collect();
        let ceiling_db = cfg.ceiling_db();
        let frame_s = lc.nfft as f64 / lc.fs_hz;
        let row = |what, db: f64, time_s: f64, dose_s: f64| PlanRow {
            what,
            response_db: db,
            response_percent: 100.0 * 10f64.powf(db / 20.0),
            control_rms: rms.iter().map(|r| r * 10f64.powf(db / 20.0)).collect(),
            time_s,
            full_level_s: dose_s * 10f64.powf(db / 10.0),
        };
        let survey_s = frames_s(cfg.survey.frames, frame_s) + 2.0 * frame_s;
        let survey = |what, (time, dose): (f64, f64)| {
            let db = ceiling_db - cfg.survey.below_ceiling_db;
            row(what, db, survey_s + time, survey_s + dose)
        };
        let mut rows = vec![
            survey(PlanPart::OpeningSurvey(1), (0.0, 0.0)),
            survey(PlanPart::OpeningSurvey(2), (0.0, 0.0)),
        ];
        let (time, dose) = burst_s(cfg, frame_s);
        for &db in &cfg.ladder_db {
            rows.push(row(PlanPart::Level(db), ceiling_db + db, time, dose));
        }
        let entry = survey_entry_s(cfg, frame_s);
        rows.push(survey(PlanPart::ClosingSurvey, entry));
        let more = cfg.survey.most_closings(survey_s, entry.0) - 1;
        let closing_extra_s = more as f64 * survey_s;
        let full_level_s: f64 = rows.iter().map(|r| r.full_level_s).sum();
        let ceiling_s = full_level_s * 10f64.powf(-ceiling_db / 10.0);

        let limited = |c: &u32| cfg.limits.iter().any(|l| l.channel_index == *c);
        let bare: Vec<u32> = cfg
            .monitors
            .iter()
            .copied()
            .filter(|c| !limited(c))
            .collect();
        let mut warnings: Vec<String> = bare
            .iter()
            .map(|c| {
                format!(
                    "Monitor gauge {c} has no response limit. The run records it and nothing \
                     stops a burst for what it reads."
                )
            })
            .collect();
        for (on, words) in [
            (
                cfg.protections.measured_limit.is_some(),
                "The limit on the measured response is off: a burst that passes the full-level \
                 reference at a line is not cut.",
            ),
            (
                cfg.protections.widened_dips.is_some(),
                "The widened dips are off: a resonance that moves may leave the dip made for it.",
            ),
            (
                cfg.protections.neighbor_bound.is_some(),
                "The bound on each line's drive is off: a deep anti-resonance may call for a spike.",
            ),
        ] {
            if !on {
                warnings.push(words.into());
            }
        }
        warnings.extend(weakened(cfg));
        if let Some(budget) = cfg.exposure_budget_s {
            if ceiling_s > budget {
                warnings.push(format!(
                    "The plan is {ceiling_s:.1} seconds at the ceiling and the budget is \
                     {budget:.1}: the climb will stop before its last level.",
                ));
            }
        }
        if cfg.drives.iter().any(|d| d.shaker.is_none()) {
            warnings.push(
                "A drive has no shaker record: its force, velocity and stroke are not checked."
                    .into(),
            );
        }
        Plan {
            ceiling_db,
            shaped_to: reference.name.clone(),
            time_s: rows.iter().map(|r| r.time_s).sum(),
            rows,
            full_level_s,
            ceiling_s,
            closing_extra_s,
            budget_s: cfg.exposure_budget_s.unwrap_or(BUDGET_OF_PLAN * ceiling_s),
            monitors_without_limit: bare,
            warnings,
        }
    }
}

/// Every setting that protects less than the default does, in words.
fn weakened(cfg: &FinderConfig) -> Vec<String> {
    let usual = FinderConfig::new(Vec::new(), Vec::new(), Vec::new());
    let mut out = Vec::new();
    let mut weaker = |is: bool, name: &str, unit: &str, now: f64, was: f64| {
        if is {
            out.push(format!(
                "{name} is {now}{unit} and {was}{unit} by default: it protects less than was \
                 tested."
            ));
        }
    };
    let mut over = |name: &str, unit: &str, now: f64, was: f64| {
        weaker(now > was, name, unit, now, was);
    };
    let (now, was) = (&cfg.protections, &usual.protections);
    if let (Some(n), Some(w)) = (now.measured_limit, was.measured_limit) {
        over(
            "The measured limit's margin to cut",
            " dB",
            n.cut_db,
            w.cut_db,
        );
        over(
            "The measured limit's margin to hold",
            " dB",
            n.hold_db,
            w.hold_db,
        );
        over(
            "The margin for a resonance that moves on",
            " dB",
            n.move_db,
            w.move_db,
        );
        let off = |x: Option<f64>| x.unwrap_or(f64::INFINITY);
        over("The quick cut", " dB", off(n.quick_db), off(w.quick_db));
        over(
            "The cut inside a frame",
            " dB",
            off(n.frame_db),
            off(w.frame_db),
        );
    }
    if let (Some(n), Some(w)) = (now.widened_dips, was.widened_dips) {
        over("The slack of the dips", " dB", n.slack_db, w.slack_db);
    }
    if let (Some(n), Some(w)) = (now.neighbor_bound, was.neighbor_bound) {
        over("The bound on a line's drive", " dB", n.over_db, w.over_db);
    }
    over(
        "The growth cap",
        " dB",
        cfg.growth_cap_db,
        usual.growth_cap_db,
    );
    over(
        "The drop a limit gauge may show",
        " dB",
        cfg.limit_gauge_drop_db,
        usual.limit_gauge_drop_db,
    );
    over("The ceiling", "", cfg.ceiling_share, usual.ceiling_share);
    let (n, w) = (&cfg.bands, &usual.bands);
    over(
        "The band as predicted",
        " dB",
        n.as_predicted_db,
        w.as_predicted_db,
    );
    over("The band of a broad change", " dB", n.broad_db, w.broad_db);
    over(
        "The most a resonance may move",
        "",
        n.smooth_shift,
        w.smooth_shift,
    );
    over(
        "The most a peak may change",
        " dB",
        n.smooth_peak_db,
        w.smooth_peak_db,
    );
    over(
        "The first burst's multiple",
        "",
        n.first_multiple,
        w.first_multiple,
    );
    over(
        "The most widening for scatter",
        "",
        n.most_widening,
        w.most_widening,
    );
    over(
        "The most a coherence may fall",
        "",
        n.coherence_drop,
        w.coherence_drop,
    );
    over(
        "The change allowed in a burst",
        "",
        n.within.share,
        w.within.share,
    );
    // Weaker when smaller.
    let mut under = |name: &str, unit: &str, now: f64, was: f64| {
        weaker(now < was, name, unit, now, was);
    };
    if let (Some(n), Some(w)) = (now.measured_limit, was.measured_limit) {
        under(
            "The measured limit's room for scatter",
            " dB",
            n.early_db,
            w.early_db,
        );
        under(
            "How far a resonance may move on",
            "",
            n.move_shift,
            w.move_shift,
        );
        // A smaller chance of a false cut makes for a larger margin.
        under("The chance of a false cut", "", n.false_cut, w.false_cut);
        let last = |c: &FinderConfig| c.burst.entry_db.last().copied().unwrap_or(-60.0);
        under("The last entry level", " dB", last(cfg), last(&usual));
    }
    if let (Some(n), Some(w)) = (now.widened_dips, was.widened_dips) {
        under("The width of the dips", "", n.shift, w.shift);
    }
    under(
        "The drop after a cut",
        " dB",
        cfg.retry_drop_db,
        usual.retry_drop_db,
    );
    let (n, w) = (cfg.survey.line_margin_db, usual.survey.line_margin_db);
    under("The survey's margin", " dB", n, w);
    out
}
