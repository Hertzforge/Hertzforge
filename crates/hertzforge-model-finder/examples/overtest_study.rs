//! Scores the worst single line of every burst of a climb against the full-level
//! limit, with each protection on and off, on simulated structures.
//!
//!     cargo build --release -p hertzforge-model-finder --example overtest_study
//!     overtest_study list                       the structures of both sets
//!     overtest_study run <set> <folder> <raw> [threads] [arms] [structures]
//!     overtest_study split <set> <folder> <raw> [threads] [arms] [structures]
//!
//!     overtest_study make <set> <file>          the structures of a set, for every machine
//!     overtest_study arrays <set> <structure> <burst> <folder> [arm] [from=<file>]
//!
//! `make` writes what a set's structures and references are made of, to the last bit, and
//! `from=<file>` anywhere in a command takes them from there: a structure is made by playing
//! it, so two processors that each make their own may not test the same one. `arrays` plays
//! one run again and writes what the gauges read in one burst, with the limit, so that
//! another program can work out the reading of the burst as it was played.
//!
//! `split` writes `split.csv` instead: where the lines outside 3 dB in the first
//! full-level loop come from.
//!
//! `<set>` is `generated`, or `hard` for the structures that change more sharply than the
//! protections were set for, with `hard_development` to try settings on, `burst_law` for the
//! comparison of the laws that shape a burst, or one that settings may be tried on:
//! `development`, `development_2`, `first` or `scored`, the last two of which earlier
//! experiments scored. `[arms]` is a list with
//! commas, each an arm's name with settings to try after it, `all+shift=0.04+entry=12/6`;
//! `all+hair=1` shows what another processor's rounding may do, and `all+signal=1` what
//! another random signal does;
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
//! level in each state of the structure. The columns that begin with `played` are neither:
//! they are worked out from the samples of the gauges alone, from the burst's first to
//! its last and on through the article's ring-down after a cut, with the cut as it came
//! ([`as_played`]). `runs.csv` has the same figures of every survey, the worst one's and
//! the sum. `<folder>` receives `bursts.csv`, one row for each burst, and `runs.csv`, one
//! for each run; `<raw>` the article models. The same
//! set gives the same files.

#[path = "../tests/common/mod.rs"]
mod common;

use common::{play, play_levels, response_of, state, Case, Family, Grid, Recipe, Target};
use hertzforge_article_model::header::{Design, Run, Software, Source, Station, Time};
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::jointed::JointedPlant;
use hertzforge_mimo_random::estimate::rows;
use hertzforge_mimo_random::estimate::SdmEstimator;
use hertzforge_mimo_random::pool;
use hertzforge_model_finder::config::at_level;
use hertzforge_model_finder::level::{InHand, Measured};
use hertzforge_model_finder::shape::Shaper;
use hertzforge_model_finder::watch::{worst_line, Dose, DoseSum};
use hertzforge_model_finder::RepeatLevel;
use hertzforge_model_finder::{
    Burst, BurstLaw, BurstOutcome, FinderConfig, FinderState, ModelFinder, ProtectionSet, Stated,
    Verdict,
};
use hertzforge_sdm::linalg::Regularization;
use hertzforge_sdm::{HermitianStack, MatrixStack};
use std::fmt::Write;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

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
        "hard_development" => 1100,
        "generated" => 15000,
        "hard" => 15100,
        "generated_e" => 21000,
        "hard_e" => 21100,
        _ => panic!("the set is one `list` names"),
    };
    let mut out = Vec::new();
    let families = match set {
        "hard" | "hard_development" | "hard_e" => &Family::HARD[..],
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
            // Each line of the reference off by up to four times its last bit, as another
            // processor would have it.
            "hair" => {
                let sdm = &mut cfg.series[0].spec.sdm;
                let off = |l: usize| 1.0 + number() * (l * 7919 % 5) as f64 * f64::EPSILON;
                let off: Vec<f64> = (0..sdm.lines()).map(off).collect();
                sdm.scale_lines(&off).unwrap();
            }
            // Other random signals on the same structure.
            "signal" => cfg.seed = cfg.seed.wrapping_add((number() as u64) << 32),
            "entry" => cfg.burst.entry_db = numbers().map(|v| -v).collect(),
            "entry_frames" => cfg.burst.entry_frames = number() as usize,
            "frames" => cfg.burst.frames = number() as usize,
            "repeat" => {
                cfg.trial.repeat = Some(RepeatLevel {
                    signals: number() as usize,
                    from_db: -6.0,
                    frames: cfg.burst.frames,
                })
            }
            "repeat_frames" => cfg.trial.repeat.as_mut().unwrap().frames = number() as usize,
            // 0 turns either off. What ships has both on.
            "inside" => {
                p.measured_limit.as_mut().unwrap().frame_db = Some(number()).filter(|x| *x > 0.0)
            }
            "quick" => {
                p.measured_limit.as_mut().unwrap().quick_db = Some(number()).filter(|x| *x > 0.0)
            }
            other => panic!("there is no setting {other}"),
        }
    }
    cfg
}

/// A station that keeps what its gauges read, all in turn, until it is taken.
struct Kept {
    inner: Box<dyn Backend>,
    read: Arc<Mutex<Vec<f32>>>,
    inputs: usize,
}

impl Backend for Kept {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let read = self.inner.read_input(out)?;
        if let InputRead::Frames(n) = read {
            let heard = &out[..n * self.inputs];
            self.read.lock().unwrap().extend_from_slice(heard);
        }
        Ok(read)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.inner.take_stop_drive()
    }
}

/// What a burst put on the article as it was played.
#[derive(Clone, Copy, Default)]
struct Played {
    /// The highest reading of any line in any part, dB over the limit. A part has two
    /// frames, so scatter alone reaches several decibels over a line's mean.
    worst_db: f64,
    /// The longest any one line stood 6 and 10 dB or more over the limit, seconds.
    far_s: [f64; 2],
    /// The time any line at all stood 6 dB or more over it, seconds. Not judged.
    any_6db_s: f64,
    /// The time over the limit of the worst line, and its dose at exponent 4, seconds.
    over_s: f64,
    dose4_s: f64,
    /// The record ended while its last part still read over the limit.
    ended_over: bool,
}

/// The reading of a burst or a survey as it was played, from `read`, the samples of all
/// gauges in turn, with those of the ring-down after a cut.
///
/// The record is taken in parts of one frame length. The spectrum of a part is the mean of
/// two Hann frames, one that begins with it and one half a frame later. On each line of each
/// control and limit gauge the part's ratio is that spectrum over the full-level limit. A part
/// counts as `x` dB or more over when its ratio is, or when it is over the limit itself and one
/// of four parts in a row whose ratios, none taken as more than 3 dB over `x`, have a mean of
/// `x` or more. The second rule is for an excess near `x`, which one part of two frames reads
/// under it half the time. The time is of the line with the most, and nothing is taken off for
/// scatter.
fn as_played(case: &Case, read: &[f32], limit: &[f64]) -> Played {
    let watched = case.controls + case.limits.len();
    let (n, band) = (case.grid.nfft, case.grid.band());
    let gauges: Vec<Vec<f64>> = (0..watched)
        .map(|g| {
            read.iter()
                .skip(g)
                .step_by(watched)
                .map(|v| f64::from(*v))
                .collect()
        })
        .collect();
    let estimator = SdmEstimator::new(n, case.grid.fs_hz, 0.5, band);
    let samples = gauges[0].len();
    let mut parts: Vec<Vec<f64>> = Vec::new();
    for from in (0..samples).step_by(n) {
        // The last part has the one frame that is left, or none.
        let to = (from + n + n / 2).min(samples);
        if to - from < n {
            break;
        }
        let x: Vec<&[f64]> = gauges.iter().map(|x| &x[from..to]).collect();
        let e = estimator.estimate(&x, watched, &x[..1]);
        let ratio = |k: usize| {
            let (line, gauge) = (band.0 + k / watched, k % watched);
            e.auto[line * watched + gauge] / limit[line * watched + gauge]
        };
        parts.push((0..(band.1 - band.0) * watched).map(ratio).collect());
    }
    let part_s = n as f64 / case.grid.fs_hz;
    let mut out = Played {
        worst_db: f64::NEG_INFINITY,
        ..Played::default()
    };
    let mut any = vec![false; parts.len()];
    out.ended_over = parts.last().is_some_and(|p| p.iter().any(|r| *r >= 1.0));
    for k in 0..(band.1 - band.0) * watched {
        let r: Vec<f64> = parts.iter().map(|p| p[k]).collect();
        let most = r.iter().copied().fold(0.0, f64::max);
        out.worst_db = out.worst_db.max(10.0 * most.log10());
        if most < 1.0 {
            continue;
        }
        for (i, x_db) in [6.0, 10.0].into_iter().enumerate() {
            let over = parts_over(&r, x_db);
            let count = over.iter().filter(|o| **o).count();
            out.far_s[i] = out.far_s[i].max(count as f64 * part_s);
            if i == 0 {
                any.iter_mut().zip(over).for_each(|(a, o)| *a |= o);
            }
        }
        let over = r.iter().filter(|v| **v >= 1.0);
        out.over_s = out.over_s.max(over.clone().count() as f64 * part_s);
        out.dose4_s = out.dose4_s.max(over.map(|v| v * v).sum::<f64>() * part_s);
    }
    out.any_6db_s = any.iter().filter(|o| **o).count() as f64 * part_s;
    out
}

/// How fast the structure's slowest resonance in the band rings down, dB a second.
fn slowest_decay(case: &Case) -> f64 {
    let after = case.after.iter().map(|(s, _)| s);
    let modes = std::iter::once(&case.structure).chain(after);
    let (lo, hi) = case.grid.band();
    let inside = |hz: f64| (lo..hi).contains(&((hz / case.grid.df()) as usize));
    let modes = modes.flat_map(|s| &s.modes).filter(|m| inside(m.f_hz));
    let decay =
        modes.map(|m| 20.0 * std::f64::consts::LOG10_E * std::f64::consts::TAU * m.f_hz * m.zeta);
    decay.fold(f64::INFINITY, f64::min)
}

/// Which parts count as `x_db` or more over ([`as_played`]).
fn parts_over(ratios: &[f64], x_db: f64) -> Vec<bool> {
    let x = 10f64.powf(x_db / 10.0);
    let mut over: Vec<bool> = ratios.iter().map(|r| *r >= x).collect();
    for (i, four) in ratios.windows(4).enumerate() {
        if four.iter().map(|r| r.min(2.0 * x)).sum::<f64>() >= 4.0 * x {
            for k in i..i + 4 {
                over[k] |= ratios[k] >= 1.0;
            }
        }
    }
    over
}

/// Every number of a case that comes from playing it or from a function the processors may
/// round apart, in a fixed order.
fn numbers(case: &mut Case, f: &mut dyn FnMut(&mut f64)) {
    let after = case.after.as_mut().map(|(s, peak_v)| {
        f(peak_v);
        s
    });
    for s in std::iter::once(&mut case.structure).chain(after) {
        for m in &mut s.modes {
            f(&mut m.f_hz);
            f(&mut m.zeta);
            f(&mut m.reference_amplitude);
            m.input_shape.iter_mut().for_each(&mut *f);
            m.output_shape.iter_mut().for_each(&mut *f);
        }
    }
    let band = case.grid.band();
    for l in band.0..band.1 {
        for i in 0..case.controls {
            for j in i..case.controls {
                let mut v = case.reference.get(l, i, j);
                f(&mut v.re);
                f(&mut v.im);
                case.reference.set(l, i, j, v);
            }
        }
    }
    for l in &mut case.limits {
        l.ceiling_psd.iter_mut().for_each(&mut *f);
    }
    f(&mut case.noise_rms);
}

/// Everything of a case but its reference, each number to its last bit.
fn written_out(case: &Case) -> String {
    let limits: Vec<_> = case.limits.iter().map(|l| &l.ceiling_psd).collect();
    format!(
        "{} {:?} {:?} {limits:?} {:?}",
        case.name, case.structure, case.after, case.noise_rms
    )
}

/// The structures of a set as one file: for each its text, then its numbers.
fn make(set: &str, file: &Path) {
    let mut out = Vec::new();
    for r in recipes(set) {
        let mut case = Case::new(r, Grid::study());
        let text = written_out(&case);
        let mut bits = Vec::new();
        numbers(&mut case, &mut |v| bits.extend(v.to_le_bytes()));
        for part in [text.as_bytes(), &bits] {
            out.extend((part.len() as u64).to_le_bytes());
            out.extend(part);
        }
    }
    std::fs::write(file, out).unwrap();
}

/// The cases of `set`, their numbers from `file` when there is one.
fn cases(set: &str, words: &[&str], file: Option<&str>) -> Vec<Case> {
    let bytes = file.map(|f| std::fs::read(f).expect("the file of structures"));
    let mut left = bytes.as_deref().unwrap_or_default();
    let mut part = || {
        let (size, rest) = left.split_at(8);
        let size = u64::from_le_bytes(size.try_into().unwrap()) as usize;
        let (part, rest) = rest.split_at(size);
        left = rest;
        part
    };
    let mut out = Vec::new();
    for r in recipes(set) {
        let from = bytes.is_some().then(|| (part(), part()));
        let name = format!("{}_{}x{}_{}", r.family.name(), r.controls, r.drives, r.seed);
        if !words.iter().any(|w| name.contains(w)) {
            continue;
        }
        let mut case = Case::new(r, Grid::study());
        if let Some((text, bits)) = from {
            let (bits, []) = bits.as_chunks::<8>() else {
                panic!("{name}: half a number");
            };
            let mut bits = bits.iter();
            numbers(&mut case, &mut |v| {
                *v = f64::from_le_bytes(*bits.next().unwrap());
            });
            assert!(bits.next().is_none(), "{name}: numbers left over");
            assert!(
                written_out(&case).as_bytes() == text,
                "{name} is not the structure the file was made with"
            );
        }
        out.push(case);
    }
    out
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
        simulated_structure: None,
        typed: None,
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
fn scored(case: &Case, arm: &str, raw: &Path, keep: Option<(usize, &Path)>) -> (String, String) {
    let (inner, changed) = case.watched_backend();
    let read: Arc<Mutex<Vec<f32>>> = Arc::default();
    let backend = Box::new(Kept {
        inner,
        read: read.clone(),
        inputs: case.controls + case.limits.len(),
    });
    let mut f = case.finder_on(configured(case, arm), backend);
    // What the gauges read in each burst and in the ring-down after it, and in each survey.
    let mut heard: Vec<Vec<f32>> = Vec::new();
    // Where in it the drives had been taken off: after a burst that is not cut inside a
    // frame length, the fall is the last frame length of its last step.
    let mut off: Vec<usize> = Vec::new();
    let part = (case.controls + case.limits.len()) * case.grid.nfft;
    let mut surveys: Vec<(String, Vec<f32>)> = Vec::new();
    // The burst whose ring-down comes next, if any does.
    let mut cut = None;
    let mut holds = Vec::new();
    // Where each burst was, frame length by frame length: its level and whether the
    // structure had changed for good by the end of it.
    let mut stood: Vec<Vec<(f64, bool)>> = Vec::new();
    let mut run = |f: &mut ModelFinder| {
        while !f.idle() {
            let (burst, at) = (f.bursts().len(), f.playing_at());
            let resting = f.resting();
            // A search step, an opening survey or a closing one.
            let survey = format!(
                "{:?} {} {}",
                f.state(),
                f.survey_steps(),
                f.closings().len()
            );
            // An engine that stops for a cause it names ends the run.
            if let Err(e) = f.step(1.7e9) {
                eprintln!("{} {arm}: stopped: {e}", case.name);
            }
            let new = std::mem::take(&mut *read.lock().unwrap());
            if let Some((db, _)) = at {
                stood.resize(stood.len().max(burst + 1), Vec::new());
                stood[burst].push((db, changed.load(Ordering::Relaxed)));
                heard.resize(heard.len().max(burst + 1), Vec::new());
                off.resize(heard.len(), 0);
                heard[burst].extend(&new);
                off[burst] = heard[burst].len() - if new.len() >= 2 * part { part } else { 0 };
                cut = Some(burst);
            } else if let (true, Some(burst)) = (resting, cut) {
                heard[burst].extend(new);
            } else if !new.is_empty() {
                // A survey that is cut goes on under its own name.
                cut = None;
                if surveys.last().is_none_or(|(name, _)| *name != survey) {
                    surveys.push((survey, Vec::new()));
                }
                surveys.last_mut().unwrap().1.extend(new);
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
    if let Some((burst, folder)) = keep {
        std::fs::create_dir_all(folder).unwrap();
        let bytes: Vec<u8> = heard[burst].iter().flat_map(|v| v.to_le_bytes()).collect();
        std::fs::write(folder.join("gauges.f32"), bytes).unwrap();
        let bytes: Vec<u8> = limit.iter().flat_map(|v| v.to_le_bytes()).collect();
        std::fs::write(folder.join("limit.f64"), bytes).unwrap();
        let about = format!(
            "structure {}\narm {arm}\nburst {burst}\ngauges {}\nfs_hz {}\nframe {}\nband_lines {:?}\noutcome {:?}\n",
            case.name,
            case.controls + case.limits.len(),
            case.grid.fs_hz,
            case.grid.nfft,
            case.grid.band(),
            f.bursts()[burst].outcome
        );
        std::fs::write(folder.join("about.txt"), about).unwrap();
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
            BurstOutcome::Lowered { stage_db } => ("lowered", *stage_db, String::new()),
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
        let empty = Vec::new();
        let all = heard.get(i).unwrap_or(&empty);
        let played = as_played(case, all, &limit);
        let rung = as_played(case, &all[off.get(i).copied().unwrap_or(0)..], &limit);
        let lines = Shaper::ALL.map(|s| b.shaping.lines(s).len());
        writeln!(
            bursts,
            "{},{},{},{},{},{arm},{i},{:?},{:.3},{outcome},{stage},{from},{},{},{},{},{},{},{},{},{},{},{:.3},{:.4},{},{},{:.5},{},{},{:.2},{:.3},{:.3},{:.2},{:.3},{:.3},{:.2},{:.2},{},{},{:.1},{:.1},{:.1},{:.3},{:.1},{},{:.1},{:.1},{:.3}",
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
            b.signals,
            if played.worst_db.is_finite() {
                format!("{:.3}", played.worst_db)
            } else {
                String::new()
            },
            played.far_s[0],
            played.far_s[1],
            played.over_s,
            played.dose4_s,
            played.any_6db_s,
            if played.ended_over { "ended" } else { "back" },
            rung.far_s[0],
            rung.far_s[1],
            rung.dose4_s,
        )
        .unwrap();
    }
    let read: Vec<Played> = surveys
        .iter()
        .map(|(_, read)| as_played(case, read, &limit))
        .collect();
    let most = |of: fn(&Played) -> f64| read.iter().map(of).fold(0.0, f64::max);
    let of_surveys = format!(
        "{},{:.3},{:.1},{:.1},{:.1},{:.3},{:.3}",
        read.len(),
        read.iter()
            .map(|p| p.worst_db)
            .fold(f64::NEG_INFINITY, f64::max),
        most(|p| p.far_s[0]),
        most(|p| p.far_s[1]),
        read.iter().map(|p| p.far_s[0]).sum::<f64>(),
        most(|p| p.dose4_s),
        slowest_decay(case),
    );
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
            "{},{},{},{},{},{arm},0,,0,0,0,0,,{:.2},,,{},NoModel,,,,{of_surveys}",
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
        "{},{},{},{},{},{arm},{},{worst:.3},{},{},{},{},{:.2},{:.2},{:.2},{:.2},{},{},{},{:.1},{:.2},{of_surveys}",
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
            + f.closing()
                .map_or(0.0, |c| c.taken.iter().map(|(s, _)| s.time_s).sum()),
        surveys_replayed(case, &f, &limit),
    )
    .unwrap();
    (bursts, runs)
}

const BURSTS: &str = "structure,family,controls,drives,seed,arm,burst,kind,asked_db,outcome,\
stage_db,cut_from,worst_db,worst_gauge,worst_hz,worst_frames,worst_expected_db,lines_bound,\
lines_dips,lines_growth,lines_limit,verdict,time_s,ceiling_s,\
highest_db,replayed_db,drive_vrms,replay_spread_db,running_db,running_frames,\
taken_over_s,taken_dose4_s,taken_dose8_s,over_s,dose4_s,dose8_s,over_6db_s,over_10db_s,\
signals,played_worst_db,played_6db_s,played_10db_s,played_over_s,played_dose4_s,played_any_6db_s,\
played_record,off_6db_s,off_10db_s,off_dose4_s\n";
const RUNS: &str = "structure,family,controls,drives,seed,arm,bursts,worst_db,held,cut,refused,\
abrupt,reached_db,ceiling_s,first_loop_lines_out_percent,\
survey_model_lines_out_percent,holds,ended,model,time_s,survey_replayed_db,\
surveys,surveys_worst_db,survey_most_6db_s,survey_most_10db_s,surveys_6db_s,survey_most_dose4_s,\
slowest_decay_db_s\n";

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let from = args.iter().find_map(|a| a.strip_prefix("from="));
    let args: Vec<&str> = args
        .iter()
        .map(String::as_str)
        .filter(|a| !a.starts_with("from="))
        .collect();
    let splits = args.first() == Some(&"split");
    let (set, folder, raw, more) = match args[..] {
        ["list"] => {
            for set in [
                "development",
                "development_2",
                "first",
                "scored",
                "burst_law",
                "hard_development",
                "hard",
                "generated_e",
                "hard_e",
            ] {
                for r in recipes(set) {
                    println!("{set},{}", Case::new(r, Grid::study()).name);
                }
            }
            return;
        }
        ["make", set, file] => return make(set, Path::new(file)),
        ["arrays", set, structure, burst, folder, ref arm @ ..] => {
            let burst = burst.parse().expect("the number of a burst");
            let folder = Path::new(folder);
            for case in cases(set, &[structure], from) {
                let arm = arm.first().unwrap_or(&"all");
                let (rows, _) = scored(&case, arm, &folder.join("raw"), Some((burst, folder)));
                std::fs::write(folder.join("bursts.csv"), format!("{BURSTS}{rows}")).unwrap();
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
    let cases = cases(set, &words, from);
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
                    scored(&cases[c], arm, raw, None)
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
