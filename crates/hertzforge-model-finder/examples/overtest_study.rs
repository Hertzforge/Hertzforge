//! Scores the worst single line of every burst of a climb against the full-level
//! limit, with each protection on and off, on simulated structures.
//!
//!     cargo build --release -p hertzforge-model-finder --example overtest_study
//!     overtest_study list                       the structures of both sets
//!     overtest_study run <set> <folder> <raw> [threads] [arms] [structures]
//!     overtest_study split <set> <folder> <raw> [threads] [arms] [structures]
//!
//! `split` writes `split.csv` instead: where the lines outside 3 dB in the first
//! full-level loop come from.
//!
//! `<set>` is `hard` for the structures that change more sharply than the protections
//! were set for, with `hard_development` to try settings on, `last_burst` for the last burst with narrower dips, `burst_law` for the
//! comparison of the laws that shape a burst, or one that settings may be tried on:
//! `development`, `development_2`, `first` or `scored`, the last two of which earlier
//! experiments scored. `[arms]` is a list with
//! commas, each an arm's name with settings to try after it, `all+shift=0.04+entry=12/6`;
//! without it, the six arms as they are. `[structures]` keeps the ones whose name holds
//! one of the words.
//!
//! Every burst is read twice: as it was taken, and replayed. The replay plays the same
//! drive spectrum through the burst's own levels in turn, 32 frames at each and 64 at the
//! last, on the same structure in the same state, so that it is nearly free of the scatter
//! of a short average. The last level is played again from rest with two other signals:
//! a structure that changes steeply can stand in two states on one drive, and
//! `replayed_db` is the worst of them all, `replay_spread_db` how far they lie apart. The
//! dose is worked out from the replay's first signal and the seconds the burst was at each
//! level in each state of the structure. `<folder>` receives `bursts.csv`, one row for
//! each burst, and `runs.csv`, one for each run; `<raw>` the article models. The same
//! set gives the same files.

#[path = "../tests/common/mod.rs"]
mod common;

use common::{play, play_levels, response_of, state, Case, Family, Grid, Recipe, Target};
use hertzforge_article_model::header::{Design, Run, Software, Source, Station, Time};
use hertzforge_hal_sim::jointed::JointedPlant;
use hertzforge_mimo_random::estimate::rows;
use hertzforge_mimo_random::pool;
use hertzforge_model_finder::config::at_level;
use hertzforge_model_finder::level::{InHand, Measured};
use hertzforge_model_finder::shape::Shaper;
use hertzforge_model_finder::watch::{worst_line, Dose, DoseSum};
use hertzforge_model_finder::{
    Burst, BurstLaw, BurstOutcome, FinderConfig, FinderState, ModelFinder, NarrowDips,
    ProtectionSet, Stated, Verdict,
};
use hertzforge_sdm::linalg::Regularization;
use hertzforge_sdm::{HermitianStack, MatrixStack};
use std::fmt::Write;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

/// Controls, drives, a limit gauge, what the reference is made from, and modes. The last
/// two are built-up frames, the kind the earlier study found hard.
const SETUPS: [(usize, usize, bool, Target, usize); 6] = [
    (1, 1, false, Target::Own, 6),
    (1, 1, false, Target::Even, 6),
    (2, 2, false, Target::Own, 6),
    (4, 3, true, Target::Own, 6),
    (6, 6, false, Target::Service, 48),
    (6, 6, false, Target::Service, 48),
];

fn recipes(set: &str) -> Vec<Recipe> {
    let first = match set {
        "development" => 1000,
        "development_2" => 2000,
        "first" => 5000,
        "scored" => 6000,
        "burst_law" => 8000,
        "last_burst" => 10000,
        "hard_development" => 1100,
        "hard" => 11000,
        _ => panic!("the set is one `list` names"),
    };
    let mut out = Vec::new();
    let families = match set {
        "hard" | "hard_development" => &Family::HARD[..],
        _ => &Family::ALL[..],
    };
    for &family in families {
        for (controls, drives, limit_gauge, target, modes) in SETUPS {
            out.push(Recipe {
                family,
                target,
                controls,
                drives,
                limit_gauge,
                modes,
                seed: first + out.len() as u64,
            });
        }
    }
    out
}

const ARMS: [&str; 6] = [
    "pretest",
    "none",
    "measured_limit",
    "widened_dips",
    "neighbor_bound",
    "all",
];

fn configured(case: &Case, arm: &str) -> FinderConfig {
    let mut cfg = case.config();
    let on = ProtectionSet::default();
    cfg.protections = ProtectionSet::none();
    let mut settings = arm.split('+');
    match settings.next().unwrap_or_default() {
        // The earlier study's pretest: four levels 3 dB apart to the same ceiling, the
        // pseudo-inverse of the last response, every direction taken as measured, and
        // no cap on growth.
        "pretest" => {
            cfg.ladder_db = vec![-9.0, -6.0, -3.0, 0.0];
            cfg.burst.law = BurstLaw::PerLinePseudoInverse { rcond: 1e-6 };
            cfg.burst.direction_floor = 1e-8;
            cfg.growth_cap_db = 1000.0;
        }
        "none" => {}
        "measured_limit" => cfg.protections.measured_limit = on.measured_limit,
        "widened_dips" => cfg.protections.widened_dips = on.widened_dips,
        "neighbor_bound" => cfg.protections.neighbor_bound = on.neighbor_bound,
        "all" => cfg.protections = on,
        other => panic!("there is no arm {other}"),
    }
    for one in settings {
        let (key, value) = one.split_once('=').expect("a setting is key=value");
        if key == "rcond" {
            let rcond = value.parse().expect("a number");
            cfg.burst.law = BurstLaw::PerLinePseudoInverse { rcond };
            continue;
        }
        // `last=1/1/12`: the narrowest dip, percent, its share of what a track was carried,
        // and the growth cap, dB.
        if key == "last" {
            let v: Vec<f64> = value
                .split('/')
                .map(|v| v.parse().expect("a number"))
                .collect();
            cfg.narrow_dips = Some(NarrowDips {
                least_shift: v[0] / 100.0,
                carried_share: v[1],
                growth_cap_db: v[2],
            });
            continue;
        }
        let numbers = || {
            value
                .split('/')
                .map(|v| v.parse::<f64>().expect("a number"))
        };
        let number = || numbers().next().unwrap();
        let p = &mut cfg.protections;
        match key {
            "shift" => p.widened_dips.as_mut().unwrap().shift = number(),
            "slack" => p.widened_dips.as_mut().unwrap().slack_db = number(),
            "early" => p.measured_limit.as_mut().unwrap().early_db = number(),
            "cut" => p.measured_limit.as_mut().unwrap().cut_db = number(),
            "hold" => p.measured_limit.as_mut().unwrap().hold_db = number(),
            "move" => p.measured_limit.as_mut().unwrap().move_db = number(),
            "move_shift" => p.measured_limit.as_mut().unwrap().move_shift = number(),
            "drop" => cfg.retry_drop_db = number(),
            "entry" => cfg.burst.entry_db = numbers().map(|v| -v).collect(),
            "entry_frames" => cfg.burst.entry_frames = number() as usize,
            "frames" => cfg.burst.frames = number() as usize,
            other => panic!("there is no setting {other}"),
        }
    }
    cfg
}

/// The worst line over the limit when `drive` is played for 64 frames on `structure`, dB.
fn replayed(case: &Case, structure: &JointedPlant, drive: &HermitianStack, limit: &[f64]) -> f64 {
    let (e, _) = play(structure, drive, &case.grid, 64, case.seed ^ 0xB2);
    let watched = case.controls + case.limits.len();
    worst_line(&e.auto, e.g_rd.rows(), limit, watched, case.grid.band()).over_db
}

/// The rms of all of a burst's drives together at the level it asked for, volts.
fn drive_vrms(case: &Case, b: &Burst) -> f64 {
    let power: f64 = (0..b.drive.lines()).map(|l| b.drive.trace(l)).sum();
    (power * case.grid.df()).sqrt()
}

/// What the replay of a burst says.
#[derive(Clone, Copy)]
struct Replay {
    worst_db: f64,
    /// How far the last level's readings with three signals lie apart.
    spread_db: f64,
    dose: Dose,
    /// Seconds at levels whose worst line replays 6 and 10 dB or more over the limit.
    far_s: [f64; 2],
}

/// A burst replayed through the levels it was at, in each state of the structure it was
/// played in.
fn burst_replayed(case: &Case, b: &Burst, stood: &[(f64, bool)], limit: &[f64]) -> Option<Replay> {
    let &(last_db, last_state) = stood.last()?;
    let mut levels: Vec<(f64, usize)> = stood.iter().map(|(db, _)| (*db, 32)).collect();
    levels.dedup();
    levels.last_mut().unwrap().1 = 64;
    let watched = case.controls + case.limits.len();
    let (band, frame_s) = (case.grid.band(), 1.0 / case.grid.df());
    let lines = (band.1 - band.0) * watched;
    let (mut worst, mut dose) = (f64::NEG_INFINITY, DoseSum::default());
    let (mut last, mut far_s) = (Vec::new(), [0.0; 2]);
    for changed in [false, true] {
        let time = |db: f64| stood.iter().filter(|s| **s == (db, changed)).count();
        if levels.iter().all(|(db, _)| time(*db) == 0) {
            continue;
        }
        let s = if changed {
            case.at_full()
        } else {
            &case.structure
        };
        let played = play_levels(s, &b.drive, &case.grid, &levels, case.seed ^ 0xB2);
        for ((db, _), e) in levels.iter().zip(&played) {
            if time(*db) == 0 {
                continue;
            }
            let gauges = e.g_rd.rows();
            let over = worst_line(&e.auto, gauges, limit, watched, band).over_db;
            worst = worst.max(over);
            for (s, least) in far_s.iter_mut().zip([6.0, 10.0]) {
                *s += f64::from(over >= least) * time(*db) as f64 * frame_s;
            }
            let ratio = |k: usize| {
                let (line, gauge) = (band.0 + k / watched, k % watched);
                e.auto[line * gauges + gauge] / limit[line * watched + gauge]
            };
            dose.add(lines, ratio, time(*db) as f64 * frame_s, None);
            if (*db, changed) == (last_db, last_state) {
                last.push(over);
                let drive = at_level(&b.drive, last_db);
                for seed in [0xB3, 0xB4] {
                    let (e, _) = play(s, &drive, &case.grid, 64, case.seed ^ seed);
                    last.push(worst_line(&e.auto, gauges, limit, watched, band).over_db);
                }
            }
        }
    }
    let most = last.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let least = last.iter().copied().fold(f64::INFINITY, f64::min);
    Some(Replay {
        worst_db: worst.max(most),
        spread_db: most - least,
        dose: dose.worst(),
        far_s,
    })
}

/// The worst line of the opening survey's drive on the structure as it was and as it is
/// at full level.
fn surveys_replayed(case: &Case, f: &ModelFinder, limit: &[f64]) -> f64 {
    let drive = &f.levels()[0].measured.est.g_dd;
    let both = [&case.structure, case.at_full()];
    both.into_iter()
        .map(|s| replayed(case, s, drive, limit))
        .fold(f64::NEG_INFINITY, f64::max)
}

fn stated(case: &Case) -> Stated {
    Stated {
        design: Design {
            name: case.name.clone(),
            part_number: None,
            revision: None,
        },
        unit: None,
        station: Station {
            kind: "sim".into(),
            devices: Vec::new(),
            calibration_record_sha256: None,
            experimental: None,
        },
        declared: None,
        source: Source::Sim,
        measured: Time {
            unix: 1.7e9,
            utc_offset_s: Some(0),
        },
        run: Some(Run {
            run_uid: case.name.clone(),
            test: "model_finder".into(),
            folder: None,
        }),
        software: Software {
            version: env!("CARGO_PKG_VERSION").into(),
            commit: None,
            dirty: None,
        },
        parent_model: None,
    }
}

/// The drive the pseudo-inverse of `model` gives for the full-level reference times `gain`.
fn drive_for(case: &Case, model: &MatrixStack, gain: f64) -> HermitianStack {
    let band = case.grid.band();
    let h = rows(model, 0..case.controls);
    let z = pool::pinv(&h, Regularization::Truncated { rcond: 1e-6 }, band).unwrap();
    let mut drive = response_of(&z, &case.reference, band);
    drive.scale_lines(&vec![gain; drive.lines()]).unwrap();
    drive
}

/// The response of the structure in the state `drive` puts it in, nearly free of scatter:
/// a long play with a little independent drive added so that every direction is measured.
fn clean_model(case: &Case, drive: &HermitianStack, frames: usize) -> MatrixStack {
    let band = case.grid.band();
    let mut g = drive.clone();
    for l in band.0..band.1 {
        let add = 0.03 * drive.trace(l) / g.n() as f64;
        for k in 0..g.n() {
            let was = g.get(l, k, k);
            g.set(l, k, k, was + add);
        }
    }
    let (e, _) = play(case.at_full(), &g, &case.grid, frames, case.seed ^ 0xC3);
    let m = Measured::new(e, band).unwrap();
    let (hand, _) = InHand::with(None, &m, 1e-9, 0.0, case.grid.df()).unwrap();
    hand.response
}

/// Where the lines outside 3 dB come from: the share with the climb's own model, then with
/// a clean model of the state its last burst was in, of the state the reference's own shape
/// gives at the level reached, of that at the ceiling, and of that at full level. Each
/// step down is one cause.
fn split(case: &Case, arm: &str) -> String {
    let mut f = case.finder(configured(case, arm));
    common::run(&mut f);
    for _ in 0..20 {
        if !matches!(f.state(), FinderState::Held(_)) {
            break;
        }
        f.continue_with("the study scores every level").unwrap();
        common::run(&mut f);
    }
    let last = f.levels().len() - 1;
    let own = &f.levels()[last].response.response;
    let mut out = vec![lines_out(case, own)];
    let Some(b) = f.bursts().iter().rev().find(|b| b.level == Some(last)) else {
        return String::new();
    };
    let down = b.stages_db.last().unwrap();
    let mut played = b.drive.clone();
    let factor = 10f64.powf(down / 10.0);
    played.scale_lines(&vec![factor; played.lines()]).unwrap();
    let mut model = clean_model(case, &played, 256);
    // Where the modes stand, state by state.
    let mut stood = vec![state(case.at_full(), &case.grid, &played, case.seed)];
    out.push(lines_out(case, &model));
    let reached = f.levels()[last].asked_db.unwrap();
    for db in [reached, f.config().ceiling_db(), 0.0] {
        // The state the reference's shape gives, by turns of drive and response.
        for turn in 0..5 {
            let drive = drive_for(case, &model, 10f64.powf(db / 10.0));
            model = clean_model(case, &drive, if turn == 4 { 256 } else { 64 });
        }
        out.push(lines_out(case, &model));
        let drive = drive_for(case, &model, 10f64.powf(db / 10.0));
        stood.push(state(case.at_full(), &case.grid, &drive, case.seed));
    }
    let moved = |a: usize, b: usize| {
        let of = stood[a].iter().zip(&stood[b]);
        of.map(|(a, b)| 100.0 * (b.0 / a.0 - 1.0).abs())
            .fold(0.0, f64::max)
    };
    let shares: Vec<String> = out.iter().map(|v| format!("{v:.2}")).collect();
    format!(
        "{},{arm},{:.2},{},{:.2},{:.2}\n",
        case.name,
        reached - f.config().ceiling_db(),
        shares.join(","),
        moved(0, 1),
        moved(1, 3)
    )
}

/// The share of lines, over the controls, more than 3 dB from the full-level reference
/// when the drive the model gives for it is played, percent. No correction, no limits.
fn lines_out(case: &Case, model: &MatrixStack) -> f64 {
    let band = case.grid.band();
    let drive = drive_for(case, model, 1.0);
    let (e, _) = play(case.at_full(), &drive, &case.grid, 64, case.seed ^ 0xF1);
    let n = e.g_rd.rows();
    let mut out = 0;
    for l in band.0..band.1 {
        for i in 0..case.controls {
            let ratio = e.auto[l * n + i] / case.reference.get(l, i, i).re;
            out += usize::from((10.0 * ratio.log10()).abs() > 3.0);
        }
    }
    100.0 * out as f64 / ((band.1 - band.0) * case.controls) as f64
}

/// One run: its rows of the two tables.
fn scored(case: &Case, arm: &str, raw: &Path) -> (String, String) {
    let (backend, changed) = case.watched_backend();
    let mut f = case.finder_on(configured(case, arm), backend);
    let mut holds = Vec::new();
    // Where each burst was, frame length by frame length: its level and whether the
    // structure had changed for good by the end of it.
    let mut stood: Vec<Vec<(f64, bool)>> = Vec::new();
    let mut run = |f: &mut ModelFinder| {
        while !f.idle() {
            let (burst, at) = (f.bursts().len(), f.playing_at());
            // An engine that stops for a cause it names ends the run.
            if let Err(e) = f.step(1.7e9) {
                eprintln!("{} {arm}: stopped: {e}", case.name);
            }
            if let Some((db, _)) = at {
                stood.resize(stood.len().max(burst + 1), Vec::new());
                stood[burst].push((db, changed.load(Ordering::Relaxed)));
            }
        }
    };
    run(&mut f);
    // Every level is wanted, so the run goes on after a step found abrupt.
    while let FinderState::Held(why) = f.state().clone() {
        holds.push(
            format!("{why:?}")
                .chars()
                .take_while(|c| c.is_alphabetic())
                .collect::<String>(),
        );
        if holds.len() > 20 {
            break;
        }
        // A closing survey over a limit shows a structure that changed: it is left at that.
        if f.ending().is_some() {
            f.end_climb().unwrap();
            break;
        }
        f.continue_with("the study scores every level").unwrap();
        run(&mut f);
    }
    let limit = f.full_level_limit().to_vec();
    let (mut bursts, mut runs) = (String::new(), String::new());
    let mut worst = f64::NEG_INFINITY;
    let mut counts = [0usize; 4];
    for (i, b) in f.bursts().iter().enumerate() {
        let (outcome, stage, from) = match &b.outcome {
            BurstOutcome::Completed => ("completed", 0.0, String::new()),
            BurstOutcome::Held { stage_db, .. } => ("held", *stage_db, String::new()),
            BurstOutcome::Cut { stage_db, from, .. } => ("cut", *stage_db, format!("{from:?}")),
            BurstOutcome::Refused(_) => ("refused", 0.0, String::new()),
            BurstOutcome::Overloaded(_) => ("overloaded", 0.0, String::new()),
            BurstOutcome::Stopped => ("stopped", 0.0, String::new()),
        };
        counts[0] += usize::from(outcome == "held");
        counts[1] += usize::from(outcome == "cut");
        counts[2] += usize::from(outcome == "refused");
        let abrupt = b
            .verdict
            .as_ref()
            .is_some_and(|v| v.verdict == Verdict::Abrupt);
        counts[3] += usize::from(abrupt);
        let w = b.worst;
        if let Some(w) = w {
            worst = worst.max(w.at.over_db);
        }
        let none = Vec::new();
        let again = burst_replayed(case, b, stood.get(i).unwrap_or(&none), &limit);
        let taken = b.dose.unwrap_or_default();
        let lines = Shaper::ALL.map(|s| b.shaping.lines(s).len());
        writeln!(
            bursts,
            "{},{},{},{},{},{arm},{i},{:?},{:.3},{outcome},{stage},{from},{},{},{},{},{},{},{},{},{},{},{:.3},{:.4},{},{},{:.5},{},{},{:.2},{:.3},{:.3},{:.2},{:.3},{:.3},{:.2},{:.2}",
            case.name,
            case.family.name(),
            case.controls,
            case.drives,
            case.seed,
            b.kind,
            b.asked_db,
            w.map_or(String::new(), |w| format!("{:.3}", w.at.over_db)),
            w.map_or(String::new(), |w| w.at.gauge.to_string()),
            w.map_or(String::new(), |w| format!("{:.2}", w.at.line as f64 * case.grid.df())),
            w.map_or(String::new(), |w| w.frames.to_string()),
            b.worst_expected.map_or(String::new(), |w| format!("{:.3}", w.over_db)),
            lines[0],
            lines[1],
            lines[2],
            lines[3],
            b.verdict.as_ref().map_or(String::new(), |v| format!("{:?}", v.verdict)),
            b.time_s,
            b.ceiling_s,
            b.stages_db.last().map_or(String::new(), |s| format!("{s}")),
            again.map_or(String::new(), |r| format!("{:.3}", r.worst_db)),
            drive_vrms(case, b),
            again.map_or(String::new(), |r| format!("{:.3}", r.spread_db)),
            b.highest
                .map_or(",".into(), |w| format!("{:.3},{}", w.at.over_db, w.frames)),
            taken.over_s,
            taken.equivalent_s[0],
            taken.equivalent_s[1],
            again.map_or(0.0, |r| r.dose.over_s),
            again.map_or(0.0, |r| r.dose.equivalent_s[0]),
            again.map_or(0.0, |r| r.dose.equivalent_s[1]),
            again.map_or(0.0, |r| r.far_s[0]),
            again.map_or(0.0, |r| r.far_s[1]),
        )
        .unwrap();
    }
    if f.levels().is_empty() {
        // Stopped before both surveys were in: no model to store or to score.
        eprintln!(
            "{} {arm}: no model: {:?} {:?}",
            case.name,
            f.state(),
            f.notes()
        );
        writeln!(
            runs,
            "{},{},{},{},{},{arm},0,,0,0,0,0,,{:.2},,,{},NoModel,,,",
            case.name,
            case.family.name(),
            case.controls,
            case.drives,
            case.seed,
            f.exposure_s(),
            holds.join(" "),
        )
        .unwrap();
        return (bursts, runs);
    }
    let reached = f
        .levels()
        .iter()
        .filter_map(|l| l.asked_db)
        .fold(f64::NEG_INFINITY, f64::max);
    let folder = raw.join(format!("{}_{}", case.name, arm.replace('/', "-")));
    let _ = std::fs::remove_dir_all(&folder);
    let model = f.store(&folder, &stated(case)).unwrap();
    writeln!(
        runs,
        "{},{},{},{},{},{arm},{},{worst:.3},{},{},{},{},{:.2},{:.2},{:.2},{:.2},{},{},{},{:.1},{:.2}",
        case.name,
        case.family.name(),
        case.controls,
        case.drives,
        case.seed,
        f.bursts().len(),
        counts[0],
        counts[1],
        counts[2],
        counts[3],
        reached - f.config().ceiling_db(),
        f.exposure_s(),
        lines_out(case, &f.levels().last().unwrap().response.response),
        lines_out(case, &f.levels()[0].response.response),
        holds.join(" "),
        match f.state() {
            FinderState::Done(e) => format!("{e:?}")
                .chars()
                .take_while(|c| c.is_alphabetic())
                .collect(),
            _ => "NotDone".to_string(),
        },
        model.content_hash(),
        f.bursts().iter().map(|b| b.time_s).sum::<f64>()
            + f.opening().iter().map(|s| s.time_s).sum::<f64>()
            + f.closing().map_or(0.0, |(s, _)| s.time_s),
        surveys_replayed(case, &f, &limit),
    )
    .unwrap();
    (bursts, runs)
}

const BURSTS: &str = "structure,family,controls,drives,seed,arm,burst,kind,asked_db,outcome,\
stage_db,cut_from,worst_db,worst_gauge,worst_hz,worst_frames,worst_expected_db,lines_bound,\
lines_dips,lines_growth,lines_limit,verdict,time_s,ceiling_s,\
highest_db,replayed_db,drive_vrms,replay_spread_db,running_db,running_frames,\
taken_over_s,taken_dose4_s,taken_dose8_s,over_s,dose4_s,dose8_s,over_6db_s,over_10db_s\n";
const RUNS: &str = "structure,family,controls,drives,seed,arm,bursts,worst_db,held,cut,refused,\
abrupt,reached_db,ceiling_s,first_loop_lines_out_percent,\
survey_model_lines_out_percent,holds,ended,model,time_s,survey_replayed_db\n";

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let splits = args.first() == Some(&"split");
    let (set, folder, raw, more) = match args[..] {
        ["list"] => {
            for set in [
                "development",
                "development_2",
                "first",
                "scored",
                "burst_law",
                "last_burst",
                "hard_development",
                "hard",
            ] {
                for r in recipes(set) {
                    println!("{set},{}", Case::new(r, Grid::study()).name);
                }
            }
            return;
        }
        ["run" | "split", set, folder, raw, ref more @ ..] => {
            (set, Path::new(folder), Path::new(raw), more)
        }
        _ => {
            eprintln!("usage: overtest_study list | run <set> <folder> <raw> [threads] [arms] [structures]");
            std::process::exit(2);
        }
    };
    let threads: usize = more
        .first()
        .map_or(4, |n| n.parse().expect("a number of threads"));
    let arms: Vec<&str> = more
        .get(1)
        .map_or(ARMS.to_vec(), |a| a.split(',').collect());
    let words: Vec<&str> = more.get(2).map_or(vec![""], |w| w.split(',').collect());
    std::fs::create_dir_all(folder).unwrap();
    std::fs::create_dir_all(raw).unwrap();
    let cases: Vec<Case> = recipes(set)
        .into_iter()
        .filter(|r| {
            let name = format!("{}_{}x{}_{}", r.family.name(), r.controls, r.drives, r.seed);
            words.iter().any(|w| name.contains(w))
        })
        .map(|r| Case::new(r, Grid::study()))
        .collect();
    let tasks: Vec<(usize, &str)> = (0..cases.len())
        .flat_map(|c| arms.iter().map(move |a| (c, *a)))
        .collect();
    let next = AtomicUsize::new(0);
    let done: Mutex<Vec<Option<(String, String)>>> = Mutex::new(vec![None; tasks.len()]);
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                let Some(&(c, arm)) = tasks.get(i) else { break };
                let rows = if splits {
                    (split(&cases[c], arm), String::new())
                } else {
                    scored(&cases[c], arm, raw)
                };
                done.lock().unwrap()[i] = Some(rows);
                eprintln!("{} of {}: {} {arm}", i + 1, tasks.len(), cases[c].name);
            });
        }
    });
    if splits {
        let mut out = "structure,arm,reached_db,own_percent,burst_state_percent,\
level_state_percent,ceiling_state_percent,full_state_percent,\
shift_burst_to_level_percent,shift_level_to_full_percent\n"
            .to_owned();
        let rows = done.into_inner().unwrap();
        rows.into_iter()
            .flatten()
            .for_each(|(r, _)| out.push_str(&r));
        std::fs::write(folder.join("split.csv"), out).unwrap();
        return;
    }
    let (mut bursts, mut runs) = (BURSTS.to_owned(), RUNS.to_owned());
    for (b, r) in done.into_inner().unwrap().into_iter().flatten() {
        bursts.push_str(&b);
        runs.push_str(&r);
    }
    std::fs::write(folder.join("bursts.csv"), bursts).unwrap();
    std::fs::write(folder.join("runs.csv"), runs).unwrap();
}
