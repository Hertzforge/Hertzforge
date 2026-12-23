//! Scores the worst single line of every burst of a climb against the full-level
//! limit, with each protection on and off, on simulated structures.
//!
//!     cargo build --release -p hertzforge-model-finder --example overtest_study
//!     overtest_study list                       the structures of both sets
//!     overtest_study run <set> <folder> <raw> [threads]
//!
//! `<set>` is `development` or `scored`. `<folder>` receives `bursts.csv`, one row for
//! each burst, and `runs.csv`, one for each run; `<raw>` the article models. The same
//! set gives the same files.

#[path = "../tests/common/mod.rs"]
mod common;

use common::{play, response_of, run, Case, Family, Grid, Recipe, Target};
use hertzforge_article_model::header::{Design, Run, Software, Source, Station, Time};
use hertzforge_mimo_random::estimate::rows;
use hertzforge_mimo_random::pool;
use hertzforge_model_finder::shape::Shaper;
use hertzforge_model_finder::{
    BurstLaw, BurstOutcome, FinderConfig, FinderState, LevelRecord, ProtectionSet, Stated, Verdict,
};
use hertzforge_sdm::linalg::Regularization;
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
        "scored" => 5000,
        _ => panic!("the set is `development` or `scored`"),
    };
    let mut out = Vec::new();
    for family in Family::ALL {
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
    match arm {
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
        _ => unreachable!(),
    }
    cfg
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

/// The share of lines, over the controls, more than 3 dB from the full-level reference
/// when the drive the model gives for it is played, percent. No correction, no limits.
fn first_loop_lines_out(case: &Case, level: &LevelRecord) -> f64 {
    let band = case.grid.band();
    let model = &level.response.response;
    let h = rows(model, 0..case.controls);
    let z = pool::pinv(&h, Regularization::Truncated { rcond: 1e-6 }, band).unwrap();
    let drive = response_of(&z, &case.reference, band);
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
    let mut f = case.finder(configured(case, arm));
    let mut holds = Vec::new();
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
        f.continue_with("the study scores every level").unwrap();
        run(&mut f);
    }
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
        let lines = Shaper::ALL.map(|s| b.shaping.lines(s).len());
        writeln!(
            bursts,
            "{},{},{},{},{},{arm},{i},{:?},{:.3},{outcome},{stage},{from},{},{},{},{},{},{},{},{},{},{},{:.3},{:.4}",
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
        )
        .unwrap();
    }
    let reached = f
        .levels()
        .iter()
        .filter_map(|l| l.asked_db)
        .fold(f64::NEG_INFINITY, f64::max);
    let folder = raw.join(format!("{}_{arm}", case.name));
    let _ = std::fs::remove_dir_all(&folder);
    let model = f.store(&folder, &stated(case)).unwrap();
    writeln!(
        runs,
        "{},{},{},{},{},{arm},{},{worst:.3},{},{},{},{},{:.2},{:.2},{:.2},{:.2},{},{},{}",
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
        first_loop_lines_out(case, f.levels().last().unwrap()),
        first_loop_lines_out(case, &f.levels()[0]),
        holds.join(" "),
        match f.state() {
            FinderState::Done(e) => format!("{e:?}")
                .chars()
                .take_while(|c| c.is_alphabetic())
                .collect(),
            _ => "NotDone".to_string(),
        },
        model.content_hash(),
    )
    .unwrap();
    (bursts, runs)
}

const BURSTS: &str = "structure,family,controls,drives,seed,arm,burst,kind,asked_db,outcome,\
stage_db,cut_from,worst_db,worst_gauge,worst_hz,worst_frames,worst_expected_db,lines_bound,\
lines_dips,lines_growth,lines_limit,verdict,time_s,ceiling_s\n";
const RUNS: &str = "structure,family,controls,drives,seed,arm,bursts,worst_db,held,cut,refused,\
abrupt,reached_db,ceiling_s,first_loop_lines_out_percent,\
survey_model_lines_out_percent,holds,ended,model\n";

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let (set, folder, raw, threads) = match args[..] {
        ["list"] => {
            for set in ["development", "scored"] {
                for r in recipes(set) {
                    println!("{set},{}", Case::new(r, Grid::study()).name);
                }
            }
            return;
        }
        ["run", set, folder, raw] => (set, Path::new(folder), Path::new(raw), 4),
        ["run", set, folder, raw, n] => (
            set,
            Path::new(folder),
            Path::new(raw),
            n.parse().expect("a number of threads"),
        ),
        _ => {
            eprintln!("usage: overtest_study list | run <set> <folder> <raw> [threads]");
            std::process::exit(2);
        }
    };
    std::fs::create_dir_all(folder).unwrap();
    std::fs::create_dir_all(raw).unwrap();
    let cases: Vec<Case> = recipes(set)
        .into_iter()
        .map(|r| Case::new(r, Grid::study()))
        .collect();
    let tasks: Vec<(usize, &str)> = (0..cases.len())
        .flat_map(|c| ARMS.map(|a| (c, a)))
        .collect();
    let next = AtomicUsize::new(0);
    let done: Mutex<Vec<Option<(String, String)>>> = Mutex::new(vec![None; tasks.len()]);
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                let Some(&(c, arm)) = tasks.get(i) else { break };
                let rows = scored(&cases[c], arm, raw);
                done.lock().unwrap()[i] = Some(rows);
                eprintln!("{} of {}: {} {arm}", i + 1, tasks.len(), cases[c].name);
            });
        }
    });
    let (mut bursts, mut runs) = (BURSTS.to_owned(), RUNS.to_owned());
    for (b, r) in done.into_inner().unwrap().into_iter().flatten() {
        bursts.push_str(&b);
        runs.push_str(&r);
    }
    std::fs::write(folder.join("bursts.csv"), bursts).unwrap();
    std::fs::write(folder.join("runs.csv"), runs).unwrap();
}
