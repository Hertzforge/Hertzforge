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
    /// The top level once more, with narrower dips.
    NarrowDips(f64),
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
    /// Monitor gauges with no response limit.
    pub monitors_without_limit: Vec<u32>,
    pub warnings: Vec<String>,
}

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
    (time, dose)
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
        let survey = |what| {
            let t = frames_s(cfg.survey.frames, frame_s) + 2.0 * frame_s;
            row(what, ceiling_db - cfg.survey.below_ceiling_db, t, t)
        };
        let mut rows = vec![
            survey(PlanPart::OpeningSurvey(1)),
            survey(PlanPart::OpeningSurvey(2)),
        ];
        let (time, dose) = burst_s(cfg, frame_s);
        for &db in &cfg.ladder_db {
            rows.push(row(PlanPart::Level(db), ceiling_db + db, time, dose));
        }
        if let (Some(_), Some(&db)) = (cfg.narrow_dips, cfg.ladder_db.last()) {
            rows.push(row(PlanPart::NarrowDips(db), ceiling_db + db, time, dose));
        }
        rows.push(survey(PlanPart::ClosingSurvey));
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
        if let Some(budget) = cfg.exposure_budget_s {
            if ceiling_s > budget {
                warnings.push(format!(
                    "The plan is {ceiling_s:.0} seconds at the ceiling and the budget is \
                     {budget:.0}: the climb will stop before its last level."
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
            monitors_without_limit: bare,
            warnings,
        }
    }
}
