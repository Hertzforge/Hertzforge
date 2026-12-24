//! Scores the step verdicts and the opening survey's repeat on simulated structures: how
//! often a real change is not called abrupt, and how often a step or a pair of surveys
//! without one is.
//!
//!     verdict_study run <set> <folder> [threads] [structures] [changes] [hair]
//!
//! `<set>` is `within` for the comparison of a burst's parts, or one that settings may be
//! tried on: `development`, `breaks`, which holds only structures that break in, or
//! `scored`, which an earlier experiment scored. `<folder>` receives `steps.csv`, one row for each
//! step judged, and `surveys.csv`, one for each pair of opening surveys, `stopped` where the run ended before it had them. The same set
//! gives the same files. `[structures]` keeps the ones whose name holds one of the words, and
//! `[changes]` the changes named, `none` among them; `drop_3@` keeps only those made during
//! a burst. An empty word keeps all. `[hair]` puts each line of the reference off by up to four
//! times its last bit times the number, to show what another processor's rounding may do.
//!
//! What a step really was comes from the simulator: where each mode stood in the burst and
//! in the level before it, played again from the drives as they were measured.

#[path = "../tests/common/mod.rs"]
mod common;

use common::{changed, state, Case, Changing, Family, Grid, Recipe, State, Target};
use hertzforge_hal_sim::jointed::JointedPlant;
use hertzforge_model_finder::{FinderState, Hold, LevelRecord, ModelFinder};
use hertzforge_sdm::HermitianStack;
use std::fmt::Write;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

const SETUPS: [(usize, usize, bool, Target, usize); 4] = [
    (1, 1, false, Target::Own, 6),
    (2, 2, false, Target::Own, 6),
    (4, 3, true, Target::Own, 6),
    (6, 6, false, Target::Service, 48),
];

/// What is changed on purpose, for good.
const CHANGES: [&str; 6] = [
    "none",
    "drop_1",
    "drop_3",
    "drop_8",
    "gauge_3db",
    "gauge_6db",
];

/// Where a change is made: between the opening surveys, or at the start of the first
/// burst or of one half way up.
const AT: [Option<usize>; 3] = [None, Some(0), Some(3)];

/// The changes also made during a burst, the one half way up, and the frames measured at
/// its level by then, of 32.
const DURING: [&str; 3] = ["drop_3", "drop_8", "gauge_3db"];
const FRAMES: [usize; 4] = [8, 16, 24, 29];

fn apply(change: &str, s: &JointedPlant) -> Option<JointedPlant> {
    // A drop of the first mode with the others at half of it; the damping as it was.
    let drop = |by: f64| {
        let mut out = changed(s, by, 0.5 * by);
        for (m, before) in out.modes.iter_mut().zip(&s.modes) {
            m.zeta = before.zeta;
        }
        out
    };
    // The first control gauge reads low: it came loose or its cable was changed.
    let gauge = |db: f64| {
        let mut out = s.clone();
        for m in &mut out.modes {
            m.output_shape[0] *= 10f64.powf(-db / 20.0);
        }
        out
    };
    match change {
        "none" => None,
        "drop_1" => Some(drop(0.01)),
        "drop_3" => Some(drop(0.03)),
        "drop_8" => Some(drop(0.08)),
        "gauge_3db" => Some(gauge(3.0)),
        "gauge_6db" => Some(gauge(6.0)),
        _ => unreachable!(),
    }
}

/// The largest shift of a mode that shows in the response: one that alone makes half of
/// a control's response to `drive` where the mode stands afterwards.
fn largest_shift(
    case: &Case,
    s: &JointedPlant,
    before: &State,
    after: &State,
    drive: &HermitianStack,
) -> f64 {
    let fixed = |keep: Option<usize>| {
        let mut out = s.clone();
        let modes = out.modes.iter_mut().zip(after);
        modes.for_each(|(m, (f, z))| (m.f_hz, m.zeta, m.level) = (*f, *z, None));
        if let Some(k) = keep {
            out.modes = vec![out.modes[k].clone()];
        }
        out
    };
    let whole = fixed(None);
    let band = case.grid.band();
    let mut most = 0.0f64;
    for (k, ((from, _), (to, _))) in before.iter().zip(after).enumerate() {
        let line = (to / case.grid.df()).round() as usize;
        if line < band.0 || line >= band.1 {
            continue;
        }
        let power = |s: &JointedPlant| -> Vec<f64> {
            let h = s.frf_at_reference_ratio(&[*to], case.grid.fs_hz, 0.0);
            (0..case.controls)
                .map(|c| {
                    let of = |i: usize| h.get(0, c, i);
                    let mut sum = 0.0;
                    for i in 0..case.drives {
                        for j in 0..case.drives {
                            sum += (of(i) * drive.get(line, i, j) * of(j).conj()).re;
                        }
                    }
                    sum
                })
                .collect()
        };
        let (alone, all) = (power(&fixed(Some(k))), power(&whole));
        if alone.iter().zip(&all).any(|(a, b)| *a >= 0.5 * b) {
            most = most.max((to / from - 1.0).abs());
        }
    }
    most
}

fn scored(
    case: &Case,
    change: &str,
    at: Option<usize>,
    after_frames: Option<usize>,
    hair: f64,
) -> (String, String) {
    let mut cfg = case.config();
    let sdm = &mut cfg.series[0].spec.sdm;
    let off = |l: usize| 1.0 + hair * (l * 7919 % 5) as f64 * f64::EPSILON;
    let off: Vec<f64> = (0..sdm.lines()).map(off).collect();
    sdm.scale_lines(&off).unwrap();
    let bands = cfg.bands;
    let after = match apply(change, &case.structure) {
        Some(s) => s,
        None => case.at_full().clone(),
    };
    let volts = match (change, &case.after) {
        ("none", Some((_, peak_v))) => *peak_v,
        _ => f64::INFINITY,
    };
    let backend = Changing::new(case.sim(&case.structure), case.sim(&after), volts);
    let switch = backend.switch.clone();
    let mut f = case.finder_on(cfg, Box::new(backend));
    let place = match (at, after_frames) {
        (None, _) => "survey".to_owned(),
        (Some(b), None) => b.to_string(),
        (Some(b), Some(n)) => format!("{b}@{n}"),
    };
    let about = format!(
        "{},{},{},{},{},{change},{}",
        case.name,
        case.family.name(),
        case.controls,
        case.drives,
        case.seed,
        if change == "none" { "none" } else { &place },
    );
    // Whether the structure had changed for good when each level was measured.
    let mut switched: Vec<bool> = Vec::new();
    // Where it came: the burst, the level in it, dB under its own, and the frames
    // measured there before the frame length it came in.
    let mut came: Option<(usize, f64, usize)> = None;
    let (mut holds, mut survey) = (0, String::new());
    // An engine that stops for a cause it names ends the run, which its state then says.
    let step = |f: &mut ModelFinder| {
        if let Err(e) = f.step(1.7e9) {
            eprintln!("stopped: {e}");
        }
    };
    loop {
        let judged = f.bursts().len().checked_sub(1);
        let past = at.is_some_and(|at| judged.is_some_and(|b| b >= at));
        if change != "none"
            && past
            && f.bursts()
                .iter()
                .skip(at.unwrap())
                .any(|b| b.verdict.is_some())
        {
            break;
        }
        match f.state() {
            FinderState::Held(h) if holds < 20 => {
                if f.repeat_reading().is_none() || *h == Hold::NotRepeatable {
                    survey = "held".into();
                }
                holds += 1;
                f.continue_with("the study scores every step").unwrap();
            }
            FinderState::Climb => {
                if at.is_none() && change != "none" {
                    break;
                }
                let place = f.playing_at();
                let burst = f.bursts().len();
                let due = after_frames
                    .is_none_or(|n| place.is_some_and(|(db, frames)| db == 0.0 && frames >= n));
                if change != "none" && burst >= at.unwrap() && due {
                    switch.store(true, Ordering::Relaxed);
                    came.get_or_insert((
                        burst,
                        place.map_or(0.0, |p| p.0),
                        place.map_or(0, |p| p.1),
                    ));
                }
                step(&mut f);
                if came.is_none() && switch.load(Ordering::Relaxed) {
                    let now = f.playing_at().or(place).unwrap_or((0.0, 0));
                    let frames = place.filter(|p| p.0 == now.0).map_or(0, |p| p.1);
                    came = Some((burst, now.0, frames));
                }
            }
            FinderState::OpeningSurvey(n) => {
                if *n == 2 && at.is_none() && change != "none" {
                    switch.store(true, Ordering::Relaxed);
                }
                step(&mut f);
            }
            FinderState::Noise => step(&mut f),
            _ => break,
        }
        while switched.len() < f.levels().len() {
            switched.push(switch.load(Ordering::Relaxed));
        }
    }
    // A run may stop for good before its second survey is done: that has no reading.
    let reading = f.repeat_reading().map(|r| r.worst_third_octave.value);
    if reading.is_none() {
        eprintln!(
            "{about}: no second survey, {:?}, {:?}",
            f.state(),
            f.notes()
        );
    }
    let reading = reading.unwrap_or(f64::NAN);
    let surveys = format!(
        "{about},{},{reading:.4},{:.4}\n",
        match (survey.as_str(), f.state()) {
            ("", FinderState::Done(_)) if reading.is_nan() => "stopped",
            ("", _) => "matched",
            (held, _) => held,
        },
        f.repeat_noise(),
    );
    let mut steps = String::new();
    if at.is_none() && change != "none" {
        return (surveys, steps);
    }
    let structure = |after_it: bool| if after_it { &after } else { &case.structure };
    let stood = |l: usize| {
        let level: &LevelRecord = &f.levels()[l];
        state(
            structure(switched[l]),
            &case.grid,
            &level.measured.est.g_dd,
            case.seed,
        )
    };
    let mut before: Option<(usize, State)> = None;
    for (i, b) in f.bursts().iter().enumerate() {
        let (Some(v), Some(l)) = (&b.verdict, b.level) else {
            continue;
        };
        if change != "none" && i < at.unwrap() {
            continue;
        }
        let was = match before.take() {
            Some((k, s)) if k + 1 == l => s,
            _ => stood(l - 1),
        };
        let now = stood(l);
        let drive = &f.levels()[l].measured.est.g_dd;
        let shift = largest_shift(case, structure(switched[l]), &was, &now, drive);
        let first = l == 1;
        let bound = bands.smooth_shift * if first { bands.first_multiple } else { 1.0 };
        let changed_now = switched[l] && !switched[l - 1];
        let gauge = changed_now && change.starts_with("gauge");
        let most = |v: &[f64]| v.iter().copied().fold(0.0, f64::max);
        let name = |r| {
            let all = format!("{r:?}");
            all.chars().take_while(|c| c.is_alphabetic()).collect()
        };
        let reasons: Vec<String> = v.reasons.iter().map(name).collect();
        writeln!(
            steps,
            "{about},{i},{first},{:.3},{:.2},{},{},{:?},{:.3},{:.3},{:.4},{},{},{},{}",
            b.asked_db,
            100.0 * shift,
            u8::from(changed_now),
            u8::from(shift > bound || gauge),
            v.verdict,
            most(&v.error_rms_db),
            most(&v.away_rms_db),
            v.share_of_bound,
            reasons.join(" "),
            came.filter(|c| c.0 == i)
                .map_or(String::new(), |c| format!("{}@{}", c.1, c.2)),
            b.within
                .map_or(String::new(), |w| format!("{:.4}", w.ratio)),
            b.within.map_or(String::new(), |w| {
                format!(
                    "{:.4} {} {:.0} {}/{}",
                    w.share, w.gauge, w.center_hz, w.frames.0, w.frames.1
                )
            }),
        )
        .unwrap();
        before = Some((l, now));
    }
    (surveys, steps)
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let (set, folder, more) = match args[..] {
        ["run", set, folder, ref more @ ..] => (set, Path::new(folder), more),
        _ => {
            eprintln!(
                "usage: verdict_study run <set> <folder> [threads] [structures] [changes] [hair]"
            );
            std::process::exit(2);
        }
    };
    // The first seed, the rounds of every kind, and the rounds of break-ins alone.
    let (first, rounds, breaks) = match set {
        "development" => (3000, 2, 0),
        "breaks" => (1000, 0, 10),
        "scored" => (7000, 2, 0),
        "within" => (16000, 2, 5),
        _ => panic!("there is no set {set}"),
    };
    let threads: usize = more
        .first()
        .map_or(4, |n| n.parse().expect("a number of threads"));
    let words: Vec<&str> = more.get(1).map_or(vec![""], |w| w.split(',').collect());
    std::fs::create_dir_all(folder).unwrap();
    let mut cases = Vec::new();
    let every = Family::ALL.repeat(rounds);
    let all_kinds = every.len() * SETUPS.len();
    for family in every.into_iter().chain(vec![Family::BreakIn; breaks]) {
        for (controls, drives, limit_gauge, target, modes) in SETUPS {
            cases.push(Case::new(
                Recipe {
                    family,
                    target,
                    controls,
                    drives,
                    limit_gauge,
                    modes,
                    seed: first + cases.len() as u64,
                },
                Grid::study(),
            ));
        }
    }
    // The break-ins alone have nothing else changed.
    let only_itself = |c: &Case| c.seed >= first + all_kinds as u64;
    cases.retain(|c: &Case| words.iter().any(|w| c.name.contains(w)));
    let mut tasks = Vec::new();
    for (c, case) in cases.iter().enumerate() {
        tasks.push((c, "none", None, None));
        if only_itself(case) {
            continue;
        }
        for change in &CHANGES[1..] {
            AT.iter().for_each(|&at| tasks.push((c, *change, at, None)));
        }
        for change in DURING {
            FRAMES
                .iter()
                .for_each(|&n| tasks.push((c, change, Some(3), Some(n))));
        }
    }
    let kept: Vec<&str> = more.get(2).map_or(Vec::new(), |w| {
        w.split(',').filter(|w| !w.is_empty()).collect()
    });
    let hair: f64 = more.get(3).map_or(0.0, |n| n.parse().expect("a number"));
    let named = |t: &(usize, &str, Option<usize>, Option<usize>)| {
        let during = |w: &&str| t.3.is_some() && w.strip_suffix('@') == Some(t.1);
        kept.contains(&t.1) || kept.iter().any(during)
    };
    tasks.retain(|t| kept.is_empty() || named(t));
    let next = AtomicUsize::new(0);
    let done = Mutex::new(vec![(String::new(), String::new()); tasks.len()]);
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                let Some(&(c, change, at, frames)) = tasks.get(i) else {
                    break;
                };
                let rows = scored(&cases[c], change, at, frames, hair);
                done.lock().unwrap()[i] = rows;
                eprintln!("{} of {}", i + 1, tasks.len());
            });
        }
    });
    let about = "structure,family,controls,drives,seed,change,at";
    let mut surveys = format!("{about},result,worst_band,noise\n");
    let mut steps = format!(
        "{about},burst,first,asked_db,true_shift_percent,changed_for_good,truly_abrupt,verdict,\
error_rms_db,away_rms_db,share_of_bound,reasons,change_came,within,within_at\n"
    );
    for (survey, step) in done.into_inner().unwrap() {
        surveys.push_str(&survey);
        steps.push_str(&step);
    }
    std::fs::write(folder.join("surveys.csv"), surveys).unwrap();
    std::fs::write(folder.join("steps.csv"), steps).unwrap();
}
