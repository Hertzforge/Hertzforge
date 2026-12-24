//! Scores the closing survey on simulated structures: how often it says that an article
//! changed when the article is what it was, and how often it misses one that did change.
//!
//!     closing_study <set> <file> [threads]
//!
//! `<set>` is `development` or `check`, or `early_development` or `early_check` for structures
//! that soften at a tenth of the amplitude, so that the survey itself softens them. `short` has
//! both kinds on a grid whose surveys take half as long, and `long` memories of 300 and 1,000 s.
//! `<file>` receives a row for each run: the verdict of the first closing survey, which is all
//! there was before surveys were taken again, and that of the last. The same set gives the same
//! file.
//!
//! The structures are the generated ones, and modal ones that soften with a memory: they
//! come back to what they were, in a time of their own.

#[path = "../tests/common/mod.rs"]
mod common;

use common::{changed, with_memory, Case, Changing, Family, Grid, Recipe, Target};
use hertzforge_hal::Backend;
use hertzforge_model_finder::{FinderState, ModelFinder};
use std::fmt::Write;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

const SETUPS: [(usize, usize, bool, Target, usize); 4] = [
    (1, 1, false, Target::Own, 6),
    (2, 2, false, Target::Own, 6),
    (4, 3, true, Target::Own, 6),
    (6, 6, false, Target::Service, 48),
];

/// Seconds in which a structure's memory falls to a third.
const MEMORY_S: [f64; 5] = [1.0, 3.0, 10.0, 30.0, 100.0];
/// The same, longer than the closing surveys go on.
const LONG_S: [f64; 2] = [300.0, 1000.0];
/// The largest share a resonance falls by with level.
const DROPS: [f64; 2] = [0.03, 0.08];
/// The amplitude of an early softening, against the full level's.
const EARLY: f64 = 0.1;
/// Permanent drops of the first resonance as the climb ends, percent.
const GOOD: [f64; 4] = [0.5, 1.0, 2.0, 4.0];

#[derive(Clone, Copy)]
enum What {
    /// As generated.
    Family,
    /// Softens by the share, with a memory of so many seconds, half of it at so many times
    /// the full level's amplitude.
    Memory(f64, f64, f64),
    /// Falls by the percentage for good at the first burst.
    ForGood(f64),
}

fn stepped(f: &mut ModelFinder, mut each: impl FnMut(&ModelFinder)) {
    let mut t = 1.7e9;
    loop {
        match f.state().clone() {
            FinderState::Held(_) => f.continue_with("the study goes on").unwrap(),
            FinderState::Done(_) | FinderState::Aborted(_) => return,
            _ => {}
        }
        t += 1.0;
        if f.step(t).is_err() {
            return;
        }
        each(f);
    }
}

fn scored(recipe: Recipe, what: What, grid: Grid) -> String {
    let mut case = Case::new(recipe, grid);
    let mut good = case.family == Family::BreakIn;
    let (name, backend): (String, Box<dyn Backend>) = match what {
        What::Family => (case.family.name().into(), case.backend()),
        What::Memory(drop, s, from) => {
            let backend = with_memory(&mut case, drop, s, from);
            let early = if from < 1.0 { "early_" } else { "" };
            (format!("{early}memory_{s}s_drop_{}", 100.0 * drop), backend)
        }
        What::ForGood(percent) => {
            good = true;
            let mut after = changed(&case.structure, percent / 100.0, percent / 200.0);
            for (m, was) in after.modes.iter_mut().zip(&case.structure.modes) {
                m.zeta = was.zeta;
            }
            let both = Changing::new(case.sim(&case.structure), case.sim(&after), 1.0);
            (format!("for_good_{percent}"), Box::new(both))
        }
    };
    let mut f = case.finder_on(case.config(), backend);
    let mut last_step = (0, 0.0);
    stepped(&mut f, |f| last_step = (f.bursts().len(), f.exposure_s()));
    let mut row = format!(
        "{name},{},{},{},{good},{:?}",
        case.controls,
        case.drives,
        case.seed,
        f.repeat_noise()
    );
    let steps = f.bursts().iter().filter_map(|b| b.verdict.as_ref());
    let abrupt = steps
        .filter(|v| format!("{:?}", v.verdict) == "Abrupt")
        .count();
    match f.closing() {
        None => write!(row, ",{abrupt},none,none,0,false,0,").unwrap(),
        Some(c) => {
            let words = |i: usize| format!("{:?}", c.taken[i].1.verdict).to_lowercase();
            let read: Vec<String> = c
                .taken
                .iter()
                .map(|(_, c)| {
                    let r = c.reading.as_ref();
                    r.map_or("none".into(), |r| {
                        format!("{:.4}", r.worst_third_octave.value)
                    })
                })
                .collect();
            write!(
                row,
                ",{abrupt},{},{},{},{},{:.1},{}",
                words(0),
                words(c.taken.len() - 1),
                c.taken.len(),
                c.coming_back,
                c.after_s(),
                read.join(" ")
            )
            .unwrap();
        }
    }
    row + "\n"
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (set, file) = (args[0].as_str(), &args[1]);
    let threads: usize = args.get(2).map_or(4, |n| n.parse().expect("a number"));
    let (first, rounds, from) = match set {
        "development" => (13000, 1, &[1.0][..]),
        "check" => (14000, 3, &[1.0][..]),
        "early_development" => (19000, 1, &[EARLY][..]),
        "early_check" => (20000, 2, &[EARLY][..]),
        "short" => (17000, 1, &[1.0, EARLY][..]),
        "long" => (18000, 1, &[1.0, EARLY][..]),
        _ => panic!("the set is not known"),
    };
    let mut kinds: Vec<(Family, What)> = Family::ALL.map(|f| (f, What::Family)).to_vec();
    if from.contains(&EARLY) {
        kinds.clear();
    }
    let memories = if set == "long" {
        &LONG_S[..]
    } else {
        &MEMORY_S[..]
    };
    for &from in from {
        for &s in memories {
            kinds.extend(DROPS.map(|d| (Family::Unchanged, What::Memory(d, s, from))));
        }
    }
    let grid = if set == "short" {
        Grid::quick()
    } else {
        Grid::study()
    };
    kinds.extend(GOOD.map(|p| (Family::Unchanged, What::ForGood(p))));
    let mut tasks = Vec::new();
    for _ in 0..rounds {
        for &(family, what) in &kinds {
            for (controls, drives, limit_gauge, target, modes) in SETUPS {
                let seed = first + tasks.len() as u64;
                tasks.push((
                    Recipe {
                        family,
                        target,
                        controls,
                        drives,
                        limit_gauge,
                        modes,
                        seed,
                    },
                    what,
                ));
            }
        }
    }
    let (next, rows) = (
        AtomicUsize::new(0),
        Mutex::new(vec![String::new(); tasks.len()]),
    );
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                let Some(&(recipe, what)) = tasks.get(i) else {
                    break;
                };
                let row = scored(recipe, what, grid);
                eprint!("{} of {}: {row}", i + 1, tasks.len());
                rows.lock().unwrap()[i] = row;
            });
        }
    });
    let mut out = String::from(
        "structure,controls,drives,seed,changed_for_good,repeat_noise,abrupt_steps,first_verdict,\
         last_verdict,surveys,coming_back,after_s,readings\n",
    );
    rows.into_inner().unwrap().iter().for_each(|r| out += r);
    std::fs::write(file, out).unwrap();
}
