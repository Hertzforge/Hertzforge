//! Whole runs on the simulator.

mod common;

use common::{
    changed, run, with_memory, Aborting, Case, Changing, Family, Grid, Overloading, Recipe, Target,
};
use hertzforge_article_model::check::Verdict as CheckVerdict;
use hertzforge_article_model::header::{
    ClimbClosing, ClimbEnd, ClimbOutcome, ClimbPart, ClimbStep, Design, MadeBy, Run, Software,
    Source, Station, Time,
};
use hertzforge_article_model::ArticleModel;
use hertzforge_channel_table::{Channel, ChannelRole};
use hertzforge_model_finder::config::at_level;
use hertzforge_model_finder::shape::Shaper;
use hertzforge_model_finder::{
    Burst, BurstKind, BurstLaw, BurstOutcome, BurstRefusal, CutOn, Ending, FinderConfig,
    FinderError, FinderState, Hold, ModelFinder, PlanPart, ProtectionSet, Reason, Refusal,
    RepeatLevel, Stated, Trip, Verdict,
};
use hertzforge_module_abi::StationClass;
use hertzforge_shaker_db::{RatingValue, ShakerRecord};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

fn recipe(family: Family) -> Recipe {
    Recipe {
        family,
        target: Target::Own,
        controls: 1,
        drives: 1,
        limit_gauge: false,
        modes: 4,
        seed: 21,
    }
}

fn case(family: Family) -> Case {
    Case::new(recipe(family), Grid::quick())
}

fn stated() -> Stated {
    Stated {
        design: Design {
            name: "Equipment Bracket".into(),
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
            run_uid: "3f2b8c1e-0f0a-4c52-9d5e-7d1f8a6b2c33".into(),
            test: "model_finder".into(),
            folder: None,
        }),
        software: Software {
            version: "0.0.0".into(),
            commit: None,
            dirty: None,
        },
        parent_model: None,
        simulated_structure: None,
        typed: None,
    }
}

/// A folder of its own for one test, removed when it goes.
struct Folder(PathBuf);

impl Folder {
    fn new(tag: &str) -> Self {
        let name = format!("model-finder-{tag}-{}", std::process::id());
        let dir = std::env::temp_dir().join(name);
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        Folder(dir)
    }
}

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn stored(f: &ModelFinder, tag: &str) -> (ArticleModel, Folder) {
    let folder = Folder::new(tag);
    let dir = folder.0.join("model");
    f.store(&dir, &stated()).unwrap();
    (ArticleModel::read(&dir).unwrap(), folder)
}

fn done(f: &ModelFinder) {
    assert_eq!(
        *f.state(),
        FinderState::Done(Ending::Completed),
        "{:?}",
        f.notes()
    );
}

#[test]
fn a_structure_that_does_not_change_is_as_predicted_and_the_model_is_its_response() {
    let c = Case::new(
        Recipe {
            controls: 3,
            drives: 2,
            ..recipe(Family::Unchanged)
        },
        // Fine enough that a frame's width does not blunt the peaks.
        Grid::study(),
    );
    let mut f = c.finder(c.config());
    run(&mut f);
    done(&f);
    assert_eq!(f.bursts().len(), 6);
    for b in f.bursts() {
        assert_eq!(b.outcome, BurstOutcome::Completed);
        assert_eq!(b.verdict.as_ref().unwrap().verdict, Verdict::AsPredicted);
    }
    let (lo, hi) = c.grid.band();
    let freqs: Vec<f64> = (0..c.grid.lines())
        .map(|l| l as f64 * c.grid.df())
        .collect();
    let truth = c
        .structure
        .frf_at_reference_ratio(&freqs, c.grid.fs_hz, 0.0);
    let last = &f.levels().last().unwrap().response.response;
    // Relative to each path's own size, so an anti-resonance does not count as more.
    for g in 0..3 {
        for d in 0..2 {
            let lines = lo..hi;
            let miss = lines
                .clone()
                .map(|l| (last.get(l, g, d).norm() - truth.get(l, g, d).norm()).powi(2));
            let size = lines.map(|l| truth.get(l, g, d).norm_sqr()).sum::<f64>();
            let relative = (miss.sum::<f64>() / size).sqrt();
            assert!(relative < 0.03, "gauge {g} drive {d}: {relative}");
        }
    }
    assert!(f.notes().is_empty(), "{:?}", f.notes());
    assert!(f.closing().is_some());
}

/// The run, and the first resonance over its bursts, Hz. The survey is left out: its
/// even drive loads each mode in another proportion than the bursts do.
fn track(family: Family, band_db: f64) -> (ModelFinder, Vec<f64>) {
    let c = case(family);
    let mut cfg = c.config();
    // Narrow enough that a step of these structures is not inside the band.
    cfg.bands.as_predicted_db = band_db;
    let mut f = c.finder(cfg);
    run(&mut f);
    done(&f);
    let first = f.resonances()[0].mode;
    let at = |l: &hertzforge_model_finder::LevelRecord| {
        let r = l.response.resonances.iter().find(|r| r.mode == first);
        r.expect("the first resonance is followed").f_hz
    };
    let track = f.levels()[1..].iter().map(at).collect();
    (f, track)
}

#[test]
fn a_softening_structure_climbs_smoothly_and_its_resonance_is_followed_down() {
    let (f, track) = track(Family::PowerLaw, 0.4);
    let smooth = |b: &&hertzforge_model_finder::Burst| {
        b.verdict
            .as_ref()
            .is_some_and(|v| v.verdict == Verdict::Smooth)
    };
    assert!(f.bursts().iter().filter(smooth).count() >= 2);
    assert!(track.windows(2).all(|w| w[1] < 1.002 * w[0]), "{track:?}");
    assert!(*track.last().unwrap() < 0.975 * track[0], "{track:?}");
}

#[test]
fn a_hardening_structure_climbs_smoothly_and_its_resonance_is_followed_up() {
    let (f, track) = track(Family::Hardening, 0.5);
    let smooth = |b: &&hertzforge_model_finder::Burst| {
        b.verdict
            .as_ref()
            .is_some_and(|v| v.verdict == Verdict::Smooth)
    };
    assert!(f.bursts().iter().any(|b| smooth(&b)));
    assert!(track.windows(2).all(|w| w[1] > 0.998 * w[0]), "{track:?}");
    assert!(*track.last().unwrap() > 1.01 * track[0], "{track:?}");
}

/// The levels of a run on which a resonance reads as moved from the survey, by its number.
fn told(f: &ModelFinder) -> Vec<(f64, u32)> {
    let survey = f.levels()[0].resonances();
    let mut out = Vec::new();
    for level in &f.levels()[1..] {
        for x in level.resonances() {
            let r = survey.iter().find(|r| r.mode == x.mode);
            let r = r.expect("a resonance of a level is the survey's");
            if (x.f_hz - r.f_hz).abs() >= x.told_from_hz(r) {
                out.push((level.asked_db.unwrap(), x.mode));
            }
        }
    }
    out
}

/// A resonance a line wide reads elsewhere under a burst's shaped and correlated drives than
/// under the survey's, on a structure on which nothing depends on the level.
#[test]
fn a_linear_structure_with_a_narrow_resonance_is_not_said_to_move() {
    for (modes, f_hz, lines, seed, drives) in [
        (4, 45.0, 1.2, 3, 2),
        (5, 45.0, 1.2, 2, 2),
        (5, 45.0, 1.2, 3, 2),
        (5, 45.0, 0.6, 1, 2),
    ] {
        let mut c = Case::new(
            Recipe {
                family: Family::Unchanged,
                target: Target::Service,
                controls: drives,
                drives,
                limit_gauge: false,
                modes,
                seed,
            },
            Grid::quick(),
        );
        c.structure.modes[0].f_hz = f_hz;
        c.structure.modes[0].zeta = lines * c.grid.df() / (2.0 * f_hz);
        let mut f = c.finder(c.config());
        run(&mut f);
        done(&f);
        assert_eq!(told(&f), [], "{modes} modes, seed {seed}");
        let abrupt = |b: &Burst| {
            b.verdict
                .as_ref()
                .is_some_and(|v| v.verdict == Verdict::Abrupt)
        };
        assert!(!f.bursts().iter().any(abrupt));
        // What is not told is said beside the survey, with the frame that would tell it.
        let narrow =
            |n: &String| n.contains("lines wide at half power") && n.contains("A frame of");
        assert!(f.notes().iter().any(narrow), "{:?}", f.notes());
    }
}

/// A level's burst read the same resonance over two lines wide, by its scatter. What the frame can
/// tell of it still goes by the survey, and the climb is not held.
#[test]
fn a_narrow_resonance_a_level_read_as_wide_does_not_hold_the_climb() {
    let mut c = Case::new(
        Recipe {
            family: Family::Unchanged,
            target: Target::Service,
            controls: 2,
            drives: 2,
            limit_gauge: false,
            modes: 4,
            seed: 19,
        },
        Grid::quick(),
    );
    c.structure.modes[0].f_hz = 45.0;
    c.structure.modes[0].zeta = 1.2 * c.grid.df() / (2.0 * 45.0);
    let mut cfg = c.config();
    // The step read as 1.04 percent.
    cfg.bands.smooth_shift = 0.01;
    let mut f = c.finder(cfg);
    run(&mut f);
    done(&f);
}

/// The run of a structure of four resonances with one drive, whose first resonance goes `percent` down in one step of the climb and the others
/// half of it.
fn softening(percent: f64, grid: Grid) -> ModelFinder {
    let mut c = Case::new(recipe(Family::PowerLaw), grid);
    for (k, m) in c.structure.modes.iter_mut().enumerate() {
        let r = m.level.as_mut().unwrap();
        // As the square root of the level, 3 dB is 16 percent of what full level has.
        r.drop = if k == 0 { 1.0 } else { 0.5 } * percent / 100.0 / 0.16;
        r.damping_gain = 0.0;
    }
    let mut f = c.finder(c.config());
    run(&mut f);
    f
}

/// The other side of the rule above: a structure that does change is still said to.
#[test]
fn a_resolved_resonance_that_moves_with_level_is_still_told() {
    for percent in [0.5, 1.0, 2.0] {
        let f = softening(percent, Grid::study());
        done(&f);
        let first = f.resonances()[0].mode;
        let last = f.levels().last().unwrap().asked_db.unwrap();
        let told = told(&f);
        assert!(told.contains(&(last, first)), "{percent} percent: {told:?}");
    }
    // At 3 percent a step the climb holds.
    let f = softening(3.0, Grid::study());
    let FinderState::Held(Hold::Abrupt(reasons)) = f.state() else {
        panic!("{:?}", f.state());
    };
    let moved = |r: &Reason| matches!(r, Reason::ShiftOverBound { mode: 1, .. });
    assert!(reasons.iter().any(moved), "{reasons:?}");
}

#[test]
fn a_large_smooth_step_is_followed_by_a_half_step() {
    let c = case(Family::PowerLaw);
    let mut cfg = c.config();
    cfg.bands.as_predicted_db = 0.5;
    let mut f = c.finder(cfg);
    run(&mut f);
    done(&f);
    let b = f.bursts();
    let at = b
        .iter()
        .position(|b| b.kind == BurstKind::HalfStep)
        .unwrap();
    assert!(b[at - 1].verdict.as_ref().unwrap().half_step);
    assert_eq!(
        b[at].asked_db,
        0.5 * (b[at - 1].asked_db + b[at + 1].asked_db)
    );
}

/// The run up to the climb, or to the hold before it. With `gain`, the response of the
/// first control changes by that much between the opening surveys.
fn opened(c: &Case, gain: f64) -> ModelFinder {
    let mut after = c.structure.clone();
    for m in &mut after.modes {
        m.output_shape[0] *= gain;
    }
    let both = Changing::new(c.sim(&c.structure), c.sim(&after), f64::INFINITY);
    let changed = both.switch.clone();
    let mut f = c.finder_on(c.config(), Box::new(both));
    while !f.idle() && *f.state() != FinderState::Climb {
        if *f.state() == FinderState::OpeningSurvey(2) {
            changed.store(true, Ordering::Relaxed);
        }
        f.step(1.7e9).unwrap();
    }
    f
}

#[test]
fn opening_surveys_that_differ_by_their_scatter_alone_do_not_hold_the_run() {
    // A built-up structure on six drives: the worst band of two surveys of 39 frames
    // reads over the gate with nothing changed.
    let c = Case::new(
        Recipe {
            family: Family::KinkLow,
            target: Target::Service,
            controls: 6,
            drives: 6,
            limit_gauge: false,
            modes: 48,
            seed: 3011,
        },
        Grid::study(),
    );
    let f = opened(&c, 1.0);
    let reading = f.repeat_reading().unwrap();
    let noisy = reading.bands_not_judged.as_ref().unwrap();
    let worst = noisy.iter().filter(|b| b.whole).map(|b| b.value);
    assert!(worst.fold(0.0, f64::max) > 0.2, "{reading:?}");
    assert_eq!(*f.state(), FinderState::Climb, "{}", f.repeat_noise());
}

#[test]
fn a_change_between_the_opening_surveys_holds_the_run() {
    let c = Case::new(
        Recipe {
            controls: 3,
            drives: 2,
            ..recipe(Family::Unchanged)
        },
        Grid::quick(),
    );
    let f = opened(&c, 0.5);
    assert_eq!(*f.state(), FinderState::Held(Hold::NotRepeatable));
    // And one that is too small for the worst band of all three gauges together.
    let f = opened(&c, 0.8);
    assert_eq!(*f.state(), FinderState::Held(Hold::NotRepeatable));
    let worst = f.repeat_reading().unwrap().worst_third_octave.value;
    assert!(worst < 0.2, "{worst}");
}

#[test]
fn an_abrupt_change_stops_the_climb_until_a_person_decides() {
    let c = case(Family::BreakIn);
    let mut f = c.finder(c.config());
    run(&mut f);
    let FinderState::Held(Hold::Abrupt(reasons)) = f.state().clone() else {
        panic!("{:?}", f.state());
    };
    assert!(!reasons.is_empty());
    let played = f.bursts().len();
    assert!(played < 6, "the climb stopped short of the ceiling");
    assert!(f.step(0.0).is_err(), "no step is taken while it is held");
    assert!(f.continue_with(" ").is_err(), "a reason is needed");
    f.end_climb().unwrap();
    run(&mut f);
    assert_eq!(*f.state(), FinderState::Done(Ending::EndedAtHold));
    assert_eq!(f.bursts().len(), played);
    assert!(
        f.notes().iter().any(|n| n.contains("does not match")),
        "{:?}",
        f.notes()
    );
    let (m, _folder) = stored(&f, "abrupt");
    let climb = m.header().climb.as_ref().unwrap();
    assert_eq!(climb.ended, ClimbEnd::Stopped);
    let last = climb.bursts.last().unwrap();
    assert_eq!(last.verdict.as_ref().unwrap().step, ClimbStep::Abrupt);
    assert_eq!(last.reasons.as_ref().unwrap().len(), reasons.len());
    assert!(m.header().surveys.closing_reading.is_some());
}

#[test]
fn a_person_may_go_on_after_an_abrupt_step_and_the_reason_is_kept() {
    let c = case(Family::BreakIn);
    let mut f = c.finder(c.config());
    run(&mut f);
    assert!(matches!(f.state(), FinderState::Held(Hold::Abrupt(_))));
    f.continue_with("the joint has settled").unwrap();
    run(&mut f);
    done(&f);
    assert!(f.notes()[0].contains("the joint has settled"));
    assert_eq!(f.bursts().last().unwrap().asked_db, 0.0);
}

#[test]
fn a_limit_gauge_notches_the_drive_and_is_held() {
    let mut c = Case::new(
        Recipe {
            limit_gauge: true,
            ..recipe(Family::PowerLaw)
        },
        Grid::quick(),
    );
    // Half the power of the full-level peak, lowered to a tenth.
    c.limits[0].ceiling_psd[0] *= 0.2;
    let mut f = c.finder(c.config());
    run(&mut f);
    done(&f);
    let b = f.bursts().last().unwrap();
    let (lo, hi) = c.grid.band();
    let lines: Vec<usize> = (lo..hi)
        .filter(|&l| b.shaping.limited_by[l] == Some(1))
        .collect();
    assert!(!lines.is_empty());
    for b in f.bursts() {
        let w = b.worst_expected.unwrap();
        assert!(w.over_db < 1.5, "{w:?}");
    }
    let (m, _folder) = stored(&f, "limit");
    let h = m.header();
    let level = h.levels.last().unwrap();
    let mask = m.u8s(level.limit_mask.as_ref().unwrap()).unwrap();
    // One control, one limit gauge, one drive.
    let marked: Vec<usize> = (0..mask.len() / 3)
        .filter(|l| mask[l * 3 + 1] == 1)
        .collect();
    let band = h.grid.band[0];
    assert_eq!(marked, lines.iter().map(|l| l - band).collect::<Vec<_>>());
}

#[test]
fn a_limit_is_held_by_the_prediction_alone_when_the_protections_are_off() {
    let mut c = Case::new(
        Recipe {
            limit_gauge: true,
            ..recipe(Family::Unchanged)
        },
        Grid::quick(),
    );
    c.limits[0].ceiling_psd[0] *= 0.2;
    let mut cfg = c.config();
    cfg.protections = ProtectionSet::none();
    let mut f = c.finder(cfg);
    run(&mut f);
    done(&f);
    let b = f.bursts().last().unwrap();
    let lines = b.shaping.lines(Shaper::ResponseLimit);
    assert!(!lines.is_empty());
    assert!(lines.iter().all(|&l| b.shaping.limited_by[l] == Some(1)));
    let w = b.worst_expected.unwrap();
    // A frame reads a little of a peak on the lines beside it.
    assert!(w.over_db < 1.5, "{w:?}");
}

/// The run on a setup that must be refused before its first burst.
fn refused(cfg: FinderConfig, c: &Case, tag: &str) -> BurstRefusal {
    let mut f = c.finder(cfg);
    run(&mut f);
    let FinderState::Done(Ending::Refused(why)) = f.state().clone() else {
        panic!("{:?}", f.state());
    };
    let b = f.bursts().last().unwrap();
    assert_eq!(b.outcome, BurstOutcome::Refused(why.clone()));
    assert_eq!((b.time_s, b.level), (0.0, None));
    assert!(f.closing().is_some(), "the closing survey still runs");
    let (m, _folder) = stored(&f, &format!("refused-{tag}"));
    let climb = m.header().climb.as_ref().unwrap();
    assert_eq!(climb.ended, ClimbEnd::Refused);
    let last = climb.bursts.last().unwrap();
    assert_eq!(last.outcome, ClimbOutcome::Refused);
    // The model keeps the reasons in words.
    let kept: Vec<String> = why.iter().map(ToString::to_string).collect();
    assert_eq!(last.reasons, Some(kept));
    why[0].clone()
}

#[test]
fn a_burst_predicted_past_a_shakers_rating_is_not_played() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    let mut shaker = ShakerRecord::new("Small Shaker");
    shaker.force_random = Some(RatingValue::rms(1e-4));
    cfg.drives[0].shaker = Some(shaker);
    cfg.drives[0].moving_mass.armature_lb = 1.0;
    let why = refused(cfg, &c, "rating");
    assert!(
        matches!(why, BurstRefusal::ShakerRating { channel: 101, .. }),
        "{why}"
    );
}

/// What a shaker is predicted to do is said with the unit it and its rating are in.
#[test]
fn a_shakers_ratings_are_said_with_their_units() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    let mut shaker = ShakerRecord::new("Large Shaker");
    shaker.force_random = Some(RatingValue::rms(1e9));
    shaker.max_velocity_ips = Some(RatingValue::peak(1e9));
    shaker.max_displacement_in_pp = Some(RatingValue::peak(1e9));
    cfg.drives[0].shaker = Some(shaker);
    cfg.drives[0].moving_mass.armature_lb = 1.0;
    let mut f = c.finder(cfg);
    let next = loop {
        if let Some(next) = f.next_burst().unwrap() {
            break next;
        }
        f.step(0.0).unwrap();
    };
    let said: Vec<_> = next.ratings.iter().map(|r| (r.rating, r.unit)).collect();
    // The last is the force rating over the moving mass of 1 lb.
    let units = ["lbf", "in/s", "in", "g"];
    assert_eq!(said, units.map(|unit| (1e9, unit)));
}

#[test]
fn a_burst_predicted_over_a_drives_ceiling_is_not_played() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    // The full-level drive is 1 V rms, so the first level asks for about 0.09.
    cfg.drives[0].ceiling_vrms = 0.02;
    cfg.drives[0].peak_v = 1.0;
    cfg.drives[0].pretest_max_vrms = 0.1;
    // The survey itself stands under the abort level.
    cfg.survey.below_ceiling_db = 34.0;
    let why = refused(cfg, &c, "ceiling");
    assert!(
        matches!(why, BurstRefusal::DriveCeiling { channel: 101, vrms, ceiling_vrms }
            if vrms > ceiling_vrms),
        "{why}"
    );
}

#[test]
fn the_budget_ends_the_climb_before_a_burst_would_pass_it() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    let whole = c.finder(cfg.clone()).plan().clone();
    cfg.exposure_budget_s = Some(0.6 * whole.ceiling_s);
    let mut f = c.finder(cfg);
    assert!(f
        .plan()
        .warnings
        .iter()
        .any(|w| w.contains("the budget is")));
    run(&mut f);
    let FinderState::Done(Ending::Budget { asked_db, would_s }) = *f.state() else {
        panic!("{:?}", f.state());
    };
    assert!(would_s > f.budget_s());
    assert!(f.bursts().last().unwrap().asked_db < asked_db);
    assert!(
        f.exposure_s() <= 0.6 * whole.ceiling_s,
        "{}",
        f.exposure_s()
    );
    let (m, _folder) = stored(&f, "budget");
    let climb = m.header().climb.as_ref().unwrap();
    assert_eq!(climb.ended, ClimbEnd::Budget);
    let counted: f64 = climb.exposure.iter().map(|e| e.ceiling_s).sum();
    assert!((counted - f.exposure_s()).abs() < 1e-9 * counted);
}

/// The bursts of a run on a structure that jumps, the holds passed.
fn bursts_past_holds(c: &Case, cfg: FinderConfig) -> Vec<Burst> {
    let mut f = c.finder(cfg);
    run(&mut f);
    for _ in 0..20 {
        if !matches!(f.state(), FinderState::Held(_)) {
            break;
        }
        f.continue_with("the test looks at every burst").unwrap();
        run(&mut f);
    }
    f.bursts().to_vec()
}

fn first_cut(bursts: &[Burst]) -> usize {
    let cut = |b: &Burst| matches!(b.outcome, BurstOutcome::Cut { .. });
    bursts.iter().position(cut).expect("a burst was cut")
}

#[test]
fn no_burst_asks_for_a_level_one_was_cut_at() {
    // By no more: a burst cut far over a limit ends the climb.
    let c = jumps(1.8, 2.0);
    let mut cfg = c.config();
    // The exposure is counted from the response, more than was planned.
    cfg.exposure_budget_s = Some(1e4);
    let bursts = bursts_past_holds(&c, cfg.clone());
    let at = first_cut(&bursts);
    let BurstOutcome::Cut { stage_db, .. } = bursts[at].outcome else {
        unreachable!()
    };
    let top = bursts[at].asked_db + stage_db - cfg.retry_drop_db;
    assert!(bursts.len() > at + 1, "the climb went on");
    for b in &bursts[at + 1..] {
        assert!(b.asked_db <= top + 1e-9, "{} after a cut", b.asked_db);
    }
}

#[test]
fn the_running_spectrum_cuts_before_it_reads_its_whole_scatter_over_the_limit() {
    // Up to about 5 dB over the reference: under the margins of the other readings.
    let c = jumps(2.5, 1.6);
    let with = |early_db: f64| {
        let mut cfg = c.config();
        let m = cfg.protections.measured_limit.as_mut().unwrap();
        m.early_db = early_db;
        // Only the running spectrum may cut.
        m.cut_db = 6.0;
        m.hold_db = 6.0;
        m.move_db = 12.0;
        (m.quick_db, m.frame_db) = (None, None);
        let bursts = bursts_past_holds(&c, cfg);
        bursts[first_cut(&bursts)].time_s
    };
    let early = c.config().protections.measured_limit.unwrap().early_db;
    let (now, before) = (with(early), with(0.0));
    assert!(now < before, "{now} s against {before} s");
}

#[test]
fn a_cut_far_over_a_limit_ends_the_climb() {
    let c = jumps(20.0, 2.0);
    let mut cfg = c.config();
    cfg.exposure_budget_s = Some(1e4);
    let mut f = c.finder(cfg);
    run(&mut f);
    let FinderState::Held(Hold::FarOver(at)) = f.state().clone() else {
        panic!("{:?}", f.state());
    };
    assert!(at.at.over_db > 10.0 && at.frames <= 2, "{at:?}");
    let played = f.bursts().len();
    f.continue_with("take the closing survey").unwrap();
    run(&mut f);
    // Whatever the closing survey finds, no burst follows.
    assert_eq!(f.bursts().len(), played);
    assert_eq!(f.ending(), Some(&Ending::FarOver(at)));
}

/// A structure whose response jumps by `gain` when the drive first passes a voltage.
fn jumps(gain: f64, peak_v: f64) -> Case {
    let mut c = case(Family::Unchanged);
    let mut after = changed(&c.structure, 0.0, 0.0);
    for (m, before) in after.modes.iter_mut().zip(&c.structure.modes) {
        m.zeta = before.zeta;
        m.output_shape.iter_mut().for_each(|s| *s *= gain);
    }
    c.after = Some((after, peak_v));
    c
}

/// Every resonance of this lightly damped structure goes 5 percent up at once near the top,
/// and with it 11.5 dB of the power at its one gauge, which a few lines carry.
#[test]
fn a_resonance_that_jumps_at_a_lone_gauge_is_not_called_a_gauge_that_fell() {
    let r = Recipe {
        modes: 6,
        seed: 15130,
        ..recipe(Family::JumpUpLight)
    };
    let c = Case::new(r, Grid::study());
    let mut cfg = c.config();
    let watch = cfg.protections.measured_limit.as_mut().unwrap();
    (watch.quick_db, watch.frame_db) = (Some(3.0), Some(5.0));
    let mut f = c.finder(cfg);
    run(&mut f);
    let mut holds = Vec::new();
    while let FinderState::Held(hold) = f.state().clone() {
        holds.push(hold);
        if f.ending().is_some() {
            break;
        }
        f.continue_with("the change is real").unwrap();
        run(&mut f);
    }
    let abrupt = |h: &Hold| matches!(h, Hold::Abrupt(_));
    assert!(holds.iter().any(abrupt), "{holds:?}");
    let fell = |h: &Hold| matches!(h, Hold::GaugeFell(_));
    assert!(!holds.iter().any(fell), "{holds:?}");
}

#[test]
fn a_burst_is_cut_when_the_measured_response_passes_the_reference() {
    // The last level's entry is played at up to 0.53 V rms and its level at 0.75, so the
    // change comes within a few frame lengths of the level.
    let c = jumps(20.0, 1.6);
    let mut cfg = c.config();
    let frame_s = c.grid.nfft as f64 / c.grid.fs_hz;
    let mut f = c.finder(cfg.clone());
    run(&mut f);
    let cut = f
        .bursts()
        .iter()
        .find(|b| matches!(b.outcome, BurstOutcome::Cut { .. }));
    let cut = cut.expect("a burst was cut").clone();
    // Six frame lengths at each entry level, and well short of the 18 at its own.
    let at_most = 6.0 * cfg.burst.entry_db.len() as f64 + 14.0;
    assert!(cut.time_s < at_most * frame_s, "{}", cut.time_s);
    let short = cut.worst.unwrap().frames < cfg.burst.least_frames;
    assert_eq!(cut.level.is_none(), short, "few frames leave no level");
    // With the protection off the same burst is played to its end.
    cfg.protections.measured_limit = None;
    let mut open = c.finder(cfg);
    run(&mut open);
    let b = open.bursts().last().unwrap();
    assert_eq!(b.outcome, BurstOutcome::Completed);
    assert!(b.worst.unwrap().at.over_db > 10.0);
    let (m, _folder) = stored(&f, "cut");
    let climb = m.header().climb.as_ref().unwrap();
    assert!(climb.bursts.iter().any(|b| b.outcome == ClimbOutcome::Cut));
}

#[test]
fn a_burst_stays_at_its_entry_level_when_the_next_would_pass_the_reference() {
    // Up by 6 dB within the burst at the top. The one after it is within the reference at
    // its entry levels, and over it at the level asked for.
    let c = jumps(1.9, 1.6);
    let bursts = bursts_past_holds(&c, c.config());
    let held = bursts
        .iter()
        .find(|b| matches!(b.outcome, BurstOutcome::Held { .. }));
    let held = held.expect("a burst was held");
    let BurstOutcome::Held {
        stage_db,
        projected,
    } = held.outcome.clone()
    else {
        unreachable!()
    };
    assert!(stage_db < 0.0 && projected.over_db > 1.0);
    assert!(held.level.is_some(), "it measured its level in full");
    assert!(held.worst_expected.unwrap().over_db < 2.0);
}

#[test]
fn a_direction_the_bursts_do_not_drive_is_carried_from_the_survey() {
    // Two drives and a reference one drive alone would give.
    let mut c = Case::new(
        Recipe {
            controls: 2,
            drives: 2,
            ..recipe(Family::Unchanged)
        },
        Grid::quick(),
    );
    let (lo, hi) = c.grid.band();
    let freqs: Vec<f64> = (0..c.grid.lines())
        .map(|l| l as f64 * c.grid.df())
        .collect();
    let h = c
        .structure
        .frf_at_reference_ratio(&freqs, c.grid.fs_hz, 0.0);
    let per_hz = 1.0 / ((hi - lo) as f64 * c.grid.df());
    for l in lo..hi {
        for i in 0..2 {
            for j in i..2 {
                c.reference
                    .set(l, i, j, h.get(l, i, 0) * h.get(l, j, 0).conj() * per_hz);
            }
        }
    }
    let mut cfg = c.config();
    cfg.burst.law = BurstLaw::PerLinePseudoInverse { rcond: 1e-6 };
    let mut f = c.finder(cfg);
    run(&mut f);
    done(&f);
    let last = f.levels().last().unwrap();
    let weak = last
        .directions
        .iter()
        .skip(1)
        .step_by(2)
        .filter(|own| !**own)
        .count();
    assert!(
        weak > (hi - lo) / 2,
        "{weak} of {} lines carry a direction",
        hi - lo
    );
    let (m, _folder) = stored(&f, "carried");
    let r = m.random(m.header().levels.len() - 1).unwrap();
    let source = m
        .i32s(r.matrices.direction_source.as_ref().unwrap())
        .unwrap();
    let own = m.header().levels.len() as i32 - 1;
    assert_eq!(source.iter().filter(|s| **s != own).count(), weak);
}

#[test]
fn the_stored_model_holds_the_whole_run() {
    let mut c = Case::new(
        Recipe {
            controls: 2,
            drives: 2,
            ..recipe(Family::PowerLaw)
        },
        Grid::quick(),
    );
    c.name = "stored".into();
    let mut f = c.finder(c.config());
    run(&mut f);
    done(&f);
    let (m, _folder) = stored(&f, "whole");
    let h = m.header();
    assert_eq!(h.provenance.made_by, MadeBy::ModelFinder);
    // Its repeated survey names bands that noise alone could make.
    let repeat = h.surveys.repeat_reading.as_ref().unwrap();
    assert!(repeat.bands_not_judged.is_some());
    assert_eq!(h.format_minor, 2);
    assert_eq!(h.levels.len(), 7, "the survey and six levels");
    let reached: Vec<f64> = h
        .levels
        .iter()
        .map(|l| l.reached.overall_db.unwrap())
        .collect();
    // The first burst may stand under the survey: its dips take up to 3 dB off it.
    assert!(reached[1..].windows(2).all(|w| w[0] < w[1]), "{reached:?}");
    let short = h.levels[6].asked_db.unwrap() - reached[6];
    assert!((-0.5..2.0).contains(&short), "{reached:?}");
    let climb = h.climb.as_ref().unwrap();
    assert_eq!(climb.ended, ClimbEnd::Completed);
    assert_eq!(climb.bursts.len(), 6);
    assert!(climb
        .bursts
        .iter()
        .all(|b| b.verdict.is_some() && b.worst.is_some()));
    assert_eq!(climb.exposure.len(), 9, "two surveys, six bursts, a survey");
    assert!(climb.protections.measured_limit.is_some());
    assert_eq!(h.limits.as_ref().unwrap().response.len(), 2);
    assert!(h
        .levels
        .iter()
        .all(|l| l.resonances.is_some() && l.limit_mask.is_some()));
}

#[test]
fn the_same_seed_gives_the_same_model() {
    let c = case(Family::KinkLow);
    let once = |tag: &str| {
        let mut f = c.finder(c.config());
        run(&mut f);
        stored(&f, tag).0.content_hash().to_owned()
    };
    assert_eq!(once("first"), once("second"));
}

#[test]
fn a_stop_asked_for_ends_the_run_with_what_it_measured() {
    let c = case(Family::Unchanged);
    let mut f = c.finder(c.config());
    while f.levels().len() < 3 {
        f.step(0.0).unwrap();
    }
    for _ in 0..4 {
        f.step(0.0).unwrap();
    }
    let ramp = f.drive_ramp().unwrap();
    ramp.request_stop();
    f.step(0.0).unwrap();
    assert!(!ramp.moving(), "the drives came down on the ramp");
    assert_eq!(*f.state(), FinderState::Done(Ending::Stopped));
    assert_eq!(f.bursts().last().unwrap().outcome, BurstOutcome::Stopped);
    let (m, _folder) = stored(&f, "stopped");
    assert_eq!(m.header().levels.len(), 3);
    assert!(m.header().surveys.closing.is_none());
}

#[test]
fn the_plan_is_ready_before_anything_is_driven() {
    let c = case(Family::Unchanged);
    let mut table = c.table();
    let mut monitor = Channel::new(9);
    monitor.role = ChannelRole::Monitor;
    table.channels.insert(1, monitor);
    let mut cfg = c.config();
    cfg.monitors = vec![9];
    cfg.protections = ProtectionSet::none();
    let f = ModelFinder::new(
        cfg,
        table,
        c.grid.loop_config(),
        c.backend(),
        StationClass::HertzforgeSim,
    );
    let f = f.unwrap();
    assert_eq!(*f.state(), FinderState::Planned);
    let p = f.plan();
    assert_eq!(p.monitors_without_limit, vec![9]);
    assert!(p.warnings.iter().any(|w| w.contains("Monitor gauge 9")));
    assert!((p.ceiling_db + 2.499).abs() < 1e-3);
    let one = p.rows.last().unwrap().time_s;
    let wait = p.closing_extra_s + one;
    assert!(
        wait <= 300.0 && wait + one > 300.0,
        "{wait}: all the time allowed"
    );
    let levels: Vec<f64> = p
        .rows
        .iter()
        .filter_map(|r| match r.what {
            PlanPart::Level(db) => Some(db),
            _ => None,
        })
        .collect();
    assert_eq!(levels, [-18.0, -12.0, -9.0, -6.0, -3.0, 0.0]);
    let top = p
        .rows
        .iter()
        .find(|r| r.what == PlanPart::Level(0.0))
        .unwrap();
    assert!((top.response_percent - 75.0).abs() < 1e-9);
    assert!((top.full_level_s / top.time_s - 0.5625).abs() < 0.05);
}

/// Step a run of `c` on until `due`, then make its change.
fn changed_when(c: &Case, cfg: FinderConfig, due: impl Fn(&ModelFinder) -> bool) -> ModelFinder {
    let (backend, switch) = c.watched_backend();
    let mut f = c.finder_on(cfg, backend);
    while !f.idle() {
        if due(&f) {
            switch.store(true, Ordering::Relaxed);
        }
        f.step(1.7e9).unwrap();
    }
    f
}

#[test]
fn a_change_late_in_a_burst_is_called_abrupt_in_that_burst() {
    let mut c = case(Family::Unchanged);
    // Only the switch makes the change: a resonance lower by 5 percent.
    c.after = Some((changed(&c.structure, 0.05, 0.0), f64::INFINITY));
    let f = changed_when(&c, c.config(), |f| {
        f.bursts().len() == 3
            && f.playing_at()
                .is_some_and(|(db, frames)| db == 0.0 && frames >= 26)
    });
    assert!(
        matches!(f.state(), FinderState::Held(Hold::Abrupt(_))),
        "{:?}",
        f.state()
    );
    assert_eq!(f.bursts().len(), 4, "no burst was played after it");
    let b = f.bursts().last().unwrap();
    assert_eq!(b.outcome, BurstOutcome::Completed);
    let within = b.within.unwrap();
    assert!(within.ratio > 1.0, "{within:?}");
    let reasons = &b.verdict.as_ref().unwrap().reasons;
    let during = |r: &Reason| matches!(r, Reason::ChangedDuring { .. });
    assert!(reasons.iter().any(during), "{reasons:?}");
}

/// The frames that cut a burst are the ones that show the change, so they are compared too.
#[test]
fn a_change_that_cuts_the_burst_is_called_abrupt_in_that_burst() {
    // By either way of cutting. The cut inside a frame leaves less of the change to compare.
    for frame_db in [None, Some(5.0)] {
        called_abrupt_when_cut(frame_db);
    }
}

fn called_abrupt_when_cut(frame_db: Option<f64>) {
    let mut c = case(Family::Unchanged);
    let mut after = c.structure.clone();
    let shapes = after.modes.iter_mut().flat_map(|m| &mut m.output_shape);
    shapes.for_each(|v| *v *= 4.0);
    c.after = Some((after, f64::INFINITY));
    let mut cfg = c.config();
    let set = cfg.protections.measured_limit.as_mut().unwrap();
    set.frame_db = frame_db;
    let f = changed_when(&c, cfg, |f| {
        f.bursts().len() == 3
            && f.playing_at()
                .is_some_and(|(db, frames)| db == 0.0 && frames >= 16)
    });
    let b = &f.bursts()[3];
    assert!(
        matches!(b.outcome, BurstOutcome::Cut { .. }),
        "{:?}",
        b.outcome
    );
    let reasons = &b.verdict.as_ref().unwrap().reasons;
    let during = |r: &Reason| matches!(r, Reason::ChangedDuring { .. });
    assert!(reasons.iter().any(during), "{reasons:?}");
    assert_eq!(f.bursts().len(), 4, "no burst was played after it");
}

#[test]
fn no_line_grows_past_the_step_and_the_cap() {
    // A hardening structure leaves its dips behind, and their lines want more drive.
    let c = case(Family::Hardening);
    let mut cfg = c.config();
    cfg.growth_cap_db = 0.5;
    let mut f = c.finder(cfg);
    run(&mut f);
    let bursts: Vec<&Burst> = f.bursts().iter().filter(|b| b.level.is_some()).collect();
    assert!(bursts.len() > 4);
    let (from, to) = c.grid.band();
    let mut acted = 0;
    for two in bursts.windows(2) {
        let [a, b] = two else { unreachable!() };
        let (stood, now) = (a.stages_db.last().unwrap(), &b.drive);
        let was = at_level(&a.drive, *stood);
        let step = (b.asked_db - a.asked_db - stood).max(0.0);
        let mean = (from..to).map(|l| was.trace(l)).sum::<f64>() / (to - from) as f64;
        for l in from..to {
            // A line far under the mean may grow from a floor.
            if was.trace(l) > 0.1 * mean {
                let grew = 10.0 * (now.trace(l) / was.trace(l)).log10();
                assert!(grew < step + 0.5 + 1e-6, "{grew} dB in a step of {step}");
            }
        }
        acted += b.shaping.lines(Shaper::GrowthCap).len();
    }
    assert!(acted > 0, "the cap was needed");
}

#[test]
fn no_line_of_a_burst_stands_over_its_neighbors_by_more_than_the_bound() {
    // A flat reference on a structure with deep anti-resonances.
    let c = Case::new(
        Recipe {
            target: Target::Even,
            ..recipe(Family::Unchanged)
        },
        Grid::quick(),
    );
    let mut cfg = c.config();
    let bound = cfg.protections.neighbor_bound.as_mut().unwrap();
    bound.over_db = 3.0;
    let octaves = bound.octaves;
    let mut f = c.finder(cfg);
    run(&mut f);
    let (lo, hi) = c.grid.band();
    let half = 2f64.powf(0.5 * octaves);
    let mut acted = 0;
    for b in f.bursts() {
        acted += b.shaping.lines(Shaper::NeighborBound).len();
        // The highest line of the band and those about it.
        let top = (lo..hi).max_by(|a, z| b.drive.trace(*a).total_cmp(&b.drive.trace(*z)));
        let top = top.unwrap();
        let from = (top as f64 / half).floor() as usize;
        let to = (top as f64 * half).ceil() as usize + 1;
        let mut near: Vec<f64> = (from.max(lo)..to.min(hi))
            .map(|l| b.drive.trace(l))
            .collect();
        near.sort_by(f64::total_cmp);
        let over = 10.0 * (b.drive.trace(top) / near[near.len() / 2]).log10();
        // The other shapers lower lines after the bound, the median's among them.
        assert!(over < 3.0 + 3.0, "{over} dB");
    }
    assert!(acted > 0, "the bound was needed");
}

#[test]
fn the_response_to_the_expected_drive_cuts_before_the_running_spectrum_can() {
    // About 3 dB over at the level: under the scatter of a few frames.
    let c = jumps(1.9, 1.6);
    let mut cfg = c.config();
    let m = cfg.protections.measured_limit.as_mut().unwrap();
    (m.early_db, m.hold_db, m.move_db) = (0.0, 6.0, 12.0);
    (m.quick_db, m.frame_db) = (None, None);
    let bursts = bursts_past_holds(&c, cfg);
    let cut = &bursts[first_cut(&bursts)];
    let BurstOutcome::Cut { on, from, .. } = cut.outcome else {
        unreachable!()
    };
    assert_eq!(from, CutOn::ExpectedDrive);
    assert!(on.over_db > 2.0, "{on:?}");
}

#[test]
fn a_gross_excess_cuts_in_the_frame_length_it_comes_in() {
    // Twenty times the response from the moment the last entry level starts to settle,
    // then from well into the level.
    for (level, after) in [(-1.5, 0), (0.0, 20)] {
        let c = jumps(20.0, f64::INFINITY);
        let due = |f: &ModelFinder| {
            f.bursts().len() == 2
                && f.playing_at()
                    .is_some_and(|(db, frames)| db == level && frames >= after)
        };
        let (backend, switch) = c.watched_backend();
        let mut f = c.finder_on(c.config(), backend);
        let mut played = 0;
        while f.bursts().len() < 3 {
            if due(&f) {
                switch.store(true, Ordering::Relaxed);
                played += 1;
            }
            f.step(1.7e9).unwrap();
        }
        let b = &f.bursts()[2];
        assert!(matches!(b.outcome, BurstOutcome::Cut { .. }));
        assert_eq!(played, 1, "at {level} dB after {after} frames");
        assert!(b.highest.unwrap().frames <= 2, "{:?}", b.highest);
        let dose = b.dose.unwrap();
        let frame_s = c.grid.nfft as f64 / c.grid.fs_hz;
        assert!(dose.over_s > 0.0 && dose.over_s < 3.0 * frame_s, "{dose:?}");
        assert!(dose.equivalent_s[1] > dose.equivalent_s[0]);
        assert!(dose.equivalent_s[0] > dose.over_s);
    }
}

#[test]
fn a_burst_waits_at_its_entry_level_when_its_dips_no_longer_cover_the_resonances() {
    // Every resonance is 10 percent lower from the first entry level of the fifth burst on.
    let mut c = case(Family::Unchanged);
    c.after = Some((changed(&c.structure, 0.10, 0.0), f64::INFINITY));
    let mut cfg = c.config();
    let m = cfg.protections.measured_limit.as_mut().unwrap();
    // The other reading that may hold it is set as loose as it goes.
    m.hold_db = 6.0;
    let f = changed_when(&c, cfg, |f| {
        f.bursts().len() == 5 && f.playing_at().is_some_and(|(db, _)| db == -12.0)
    });
    let b = &f.bursts()[5];
    let BurstOutcome::Held {
        stage_db,
        projected,
    } = &b.outcome
    else {
        panic!("{:?}", b.outcome);
    };
    assert!(
        *stage_db < -1.5 && projected.over_db > 3.0,
        "{stage_db} {projected:?}"
    );
}

#[test]
fn after_a_cut_the_article_rings_down_before_the_next_burst() {
    let mut c = jumps(3.0, f64::INFINITY);
    // Ten times lighter damping rings on for longer than the engine's own pause.
    for s in [&mut c.structure, &mut c.after.as_mut().unwrap().0] {
        s.modes.iter_mut().for_each(|m| m.zeta *= 0.1);
    }
    let (backend, switch) = c.watched_backend();
    let mut cfg = c.config();
    cfg.exposure_budget_s = Some(1e4);
    let mut f = c.finder_on(cfg, backend);
    let mut waited = 0;
    while f.bursts().len() < 4 && !f.idle() {
        let at = f.playing_at();
        let burst = f.bursts().len();
        if burst == 2 && at.is_some_and(|(db, n)| db == 0.0 && n >= 4) {
            switch.store(true, Ordering::Relaxed);
        }
        f.step(1.7e9).unwrap();
        waited += usize::from(burst == 3 && at.is_none());
        if burst == 3 && at.is_some() {
            break;
        }
    }
    assert!(matches!(f.bursts()[2].outcome, BurstOutcome::Cut { .. }));
    // One step works the next burst out; the others wait.
    assert!(waited > 2, "{waited}");
}

#[test]
fn a_drive_over_its_abort_level_ends_the_run_at_once() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    // The survey starts at 0.01 V rms.
    cfg.drives[0].abort_vrms = Some(0.004);
    let mut f = c.finder(cfg);
    run(&mut f);
    assert!(
        matches!(f.state(), FinderState::Aborted(Trip::DriveRms { .. })),
        "{:?}",
        f.state()
    );
    // The frame it was read over is one the article was driven for.
    assert!(f.exposure_s() > 0.0);
}

/// The survey started at 0.01 V rms whatever the drive's own ceiling was.
#[test]
fn a_survey_starts_no_higher_than_the_drive_may_go() {
    for (ceiling, pretest) in [(0.002, 0.1), (1.0, 0.002)] {
        let c = case(Family::Unchanged);
        let mut cfg = c.config();
        cfg.drives[0].ceiling_vrms = ceiling;
        cfg.drives[0].pretest_max_vrms = pretest;
        // Loud enough to pass if it is asked for.
        cfg.drives[0].peak_v = 1.0;
        cfg.drives[0].abort_vrms = Some(0.004);
        let mut f = c.finder(cfg);
        while !f.idle() {
            if let Err(why) = f.step(0.0) {
                assert!(matches!(why, FinderError::Refused(_)), "{why}");
            }
        }
        assert!(f.driven_s() > 0.0);
        assert!(
            !matches!(f.state(), FinderState::Aborted(_)),
            "{:?}",
            f.state()
        );
    }
}

#[test]
fn going_on_from_a_level_not_reached_ends_the_climb() {
    let c = jumps(2.8, 1.7);
    let mut cfg = c.config();
    cfg.retries = 0;
    let mut f = c.finder(cfg);
    run(&mut f);
    let mut holds = 0;
    while !matches!(f.state(), FinderState::Held(Hold::NotReached { .. })) {
        holds += 1;
        assert!(holds < 5 && !f.idle() || matches!(f.state(), FinderState::Held(_)));
        f.continue_with("the test wants a level out of reach")
            .unwrap();
        run(&mut f);
    }
    let FinderState::Held(Hold::NotReached { asked_db }) = *f.state() else {
        unreachable!()
    };
    let bursts = f.bursts().len();
    f.continue_with("the levels so far will do").unwrap();
    run(&mut f);
    assert_eq!(f.bursts().len(), bursts, "no burst was played after it");
    assert_eq!(f.ending(), Some(&Ending::NotReached { asked_db }));
    assert!(f.closing().is_some());
}

#[test]
fn after_a_cut_no_line_is_driven_as_hard_as_it_was() {
    let c = jumps(1.8, 2.0);
    let cfg = c.config();
    let drop = cfg.retry_drop_db;
    let bursts = bursts_past_holds(&c, cfg);
    let at = first_cut(&bursts);
    let BurstOutcome::Cut { stage_db, .. } = bursts[at].outcome else {
        unreachable!()
    };
    let most = at_level(&bursts[at].drive, stage_db - drop);
    assert!(bursts.len() > at + 1);
    for b in &bursts[at + 1..] {
        for l in c.grid.band().0..c.grid.band().1 {
            assert!(b.drive.trace(l) <= most.trace(l) * (1.0 + 1e-9), "line {l}");
        }
    }
}

#[test]
fn a_climb_ends_at_its_most_bursts() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    cfg.most_bursts = 3;
    let mut f = c.finder(cfg);
    run(&mut f);
    assert_eq!(f.bursts().len(), 3);
    let ended = Ending::MostBursts {
        asked_db: -6.0,
        bursts: 3,
    };
    assert_eq!(*f.state(), FinderState::Done(ended));
}

#[test]
fn a_run_with_no_budget_named_has_three_times_its_plan() {
    let c = case(Family::Unchanged);
    let f = c.finder(c.config());
    assert_eq!(f.budget_s(), 3.0 * f.plan().ceiling_s);
}

/// What the engine says of a changed setup: the first problem, or the plan's warnings.
fn said(change: impl Fn(&mut FinderConfig)) -> Result<Vec<String>, String> {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    change(&mut cfg);
    let (sim, table, lc) = (c.sim(&c.structure), c.table(), c.grid.loop_config());
    ModelFinder::new(cfg, table, lc, sim, StationClass::HertzforgeSim)
        .map(|f| f.plan().warnings.clone())
        .map_err(|e| e.to_string())
}

#[test]
fn a_setting_that_takes_a_protection_away_is_refused_or_named() {
    type Change = fn(&mut FinderConfig);
    let refused: [Change; 19] = [
        |c| c.protections.measured_limit.as_mut().unwrap().early_db = f64::NAN,
        |c| c.protections.measured_limit.as_mut().unwrap().early_db = -100.0,
        |c| c.protections.measured_limit.as_mut().unwrap().cut_db = f64::INFINITY,
        |c| c.protections.measured_limit.as_mut().unwrap().hold_db = 50.0,
        |c| c.protections.measured_limit.as_mut().unwrap().move_db = f64::NAN,
        |c| c.protections.widened_dips.as_mut().unwrap().slack_db = f64::INFINITY,
        |c| c.protections.widened_dips.as_mut().unwrap().shift = 1e-6,
        |c| c.protections.neighbor_bound.as_mut().unwrap().over_db = 500.0,
        |c| c.growth_cap_db = f64::INFINITY,
        |c| c.burst.entry_db.clear(),
        |c| c.retry_drop_db = -20.0,
        |c| c.bands.most_widening = f64::INFINITY,
        |c| c.survey.most_rise_db = f64::NAN,
        |c| c.ceiling_share = 1e-160,
        |c| c.ceiling_share = 1e-302,
        |c| c.survey.entry_db = [-1.0, -0.5],
        |c| c.survey.entry_db = [-6.0, 0.0],
        |c| c.survey.entry_db = [f64::NAN, -6.0],
        |c| c.protections.measured_limit.as_mut().unwrap().frame_db = Some(60.0),
    ];
    for (i, change) in refused.into_iter().enumerate() {
        assert!(said(change).is_err(), "setting {i}");
    }
    let usual = said(|_| {}).unwrap();
    let named: [(Change, &str); 7] = [
        (|c| c.growth_cap_db = 1000.0, "growth cap"),
        (
            |c| c.protections.measured_limit.as_mut().unwrap().cut_db = 5.0,
            "margin to cut",
        ),
        (
            |c| c.protections.widened_dips.as_mut().unwrap().shift = 0.01,
            "width of the dips",
        ),
        (
            |c| c.protections.neighbor_bound.as_mut().unwrap().over_db = 20.0,
            "bound on a line",
        ),
        (|c| c.burst.entry_db = vec![-12.0], "last entry level"),
        (|c| c.bands.smooth_shift = 0.05, "resonance may move"),
        (|c| c.exposure_budget_s = Some(0.3), "the budget is 0.3:"),
    ];
    for (change, words) in named {
        let now = said(change).unwrap();
        assert_eq!(now.len(), usual.len() + 1, "{now:?}");
        assert!(now.iter().any(|w| w.contains(words)), "{words}: {now:?}");
    }
}

/// A run on a structure whose first control reads `gain` of what it should, beside a
/// healthy limit gauge. Returns the run, what its steps ended with, and the largest
/// reading of each input and of the drive.
fn with_a_low_control(gain: f64, limit: f64) -> (ModelFinder, Result<(), FinderError>, Vec<f32>) {
    let mut c = Case::new(
        Recipe {
            limit_gauge: true,
            ..recipe(Family::Unchanged)
        },
        Grid::quick(),
    );
    c.limits[0].ceiling_psd[0] *= limit;
    let mut low = c.structure.clone();
    low.modes.iter_mut().for_each(|m| m.output_shape[0] *= gain);
    let backend = Changing::new(c.sim(&low), c.sim(&low), f64::INFINITY);
    let (peaks, running) = (backend.peaks.clone(), backend.running.clone());
    let mut f = c.finder_on(c.config(), Box::new(backend));
    let ended = f.run(|| 1.7e9).map(|_| ());
    assert!(!running.load(Ordering::Relaxed), "the drives are off");
    let peaks = peaks.lock().unwrap().clone();
    (f, ended, peaks)
}

#[test]
fn the_survey_search_stops_for_a_limit_gauge_when_a_control_reads_low() {
    let (_, sound, normal) = with_a_low_control(1.0, 1.0);
    assert!(sound.is_ok());
    let (mut f, ended, peaks) = with_a_low_control(0.02, 0.1);
    let why = ended.expect_err("the search stops");
    let FinderError::Refused(Refusal::ControlUnderLimit { control: 1, .. }) = why else {
        panic!("{why}");
    };
    let said = why.to_string();
    assert!(said.contains("near its limit"), "{said}");
    assert!(said.contains("Check the control's sensitivity"), "{said}");
    let over = FinderState::Done(Ending::Failed(why));
    assert_eq!(*f.state(), over);
    assert!(f.opening().is_empty(), "no survey is taken");
    assert!(matches!(f.step(1.7e9), Err(FinderError::BadState(_))));
    assert_eq!(*f.state(), over);
    // The whole of a sound run, its climb included, is the most it may read.
    assert!(peaks[1] < normal[1], "{peaks:?} against {normal:?}");
    assert!(peaks[2] < normal[2], "{peaks:?} against {normal:?}");
}

#[test]
fn a_limit_under_a_gauges_noise_stops_the_run_before_any_drive() {
    let recipe = Recipe {
        limit_gauge: true,
        ..recipe(Family::Unchanged)
    };
    let mut c = Case::new(recipe, Grid::quick());
    let df = c.grid.df();
    c.limits[0].ceiling_psd = vec![c.noise_rms.powi(2) / (df * c.reference.lines() as f64)];
    let mut f = c.finder(c.config());
    let why = f.run(|| 1.7e9).expect_err("under the noise");
    assert!(
        matches!(
            why,
            FinderError::Refused(Refusal::LimitInNoise { channel: 2, .. })
        ),
        "{why}"
    );
    assert_eq!((f.survey_steps(), f.exposure_s() < 1e-3), (0, true));
}

#[test]
fn a_survey_search_that_starts_over_a_limit_stops_and_does_not_come_down() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    cfg.survey.start_vrms = 20.0;
    let mut f = c.finder(cfg);
    let why = f.run(|| 1.7e9).expect_err("over the limit");
    let words = why.to_string();
    let FinderError::Refused(Refusal::SurveyLineOver {
        channel: 1,
        over_db,
        level_db,
        ceiling_db,
        ..
    }) = why
    else {
        panic!("{words}");
    };
    assert!(over_db > 0.0 && level_db >= ceiling_db, "{words}");
    assert!(words.contains("over its full-level limit"), "{words}");
    assert!(
        words.contains("starts over the climb's own ceiling"),
        "{words}"
    );
    assert!(!words.contains("sharp resonance"), "{words}");
    assert_eq!(f.survey_steps(), 1);
}

#[test]
fn a_weak_control_is_named_though_the_others_bring_the_survey_to_its_level() {
    let mut c = Case::new(
        Recipe {
            controls: 2,
            drives: 2,
            ..recipe(Family::Unchanged)
        },
        Grid::quick(),
    );
    let modes = &mut c.structure.modes;
    modes.iter_mut().for_each(|m| m.output_shape[0] *= 1e-3);
    let mut cfg = c.config();
    cfg.survey.start_vrms = 20.0;
    let why = c.finder(cfg).run(|| 1.7e9).expect_err("over the limit");
    assert!(
        matches!(
            why,
            FinderError::Refused(Refusal::ControlUnderLimit { control: 1, .. })
        ),
        "{why}"
    );
}

#[test]
fn the_survey_search_rises_by_no_more_than_its_step() {
    // Started low, the search has more than its largest step to go.
    let c = case(Family::Unchanged);
    let backend = Changing::new(c.sim(&c.structure), c.sim(&c.structure), f64::INFINITY);
    let peaks = backend.peaks.clone();
    let mut cfg = c.config();
    cfg.survey.start_vrms = 2e-3;
    let most_step = cfg.survey.most_step_db;
    let mut f = c.finder_on(cfg, Box::new(backend));
    let (mut last, mut largest) = (0.0f32, 0.0f32);
    while f.opening().is_empty() {
        f.step(1.7e9).unwrap();
        let now = peaks.lock().unwrap()[1];
        if last > 0.0 {
            largest = largest.max(now / last);
        }
        last = now;
    }
    let rose = 20.0 * f64::from(largest).log10();
    // The peak of a random drive over a frame length is itself 3 dB or so uncertain.
    assert!(
        rose > 6.0 && rose < most_step + 4.0,
        "{rose} dB in one step"
    );
}

#[test]
fn a_step_that_can_not_be_judged_holds_the_climb() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    // No widening at all, so that the scatter every average has is too much.
    cfg.bands.most_widening = 1.0;
    let mut f = c.finder(cfg);
    run(&mut f);
    let FinderState::Held(Hold::NotJudged(reasons)) = f.state().clone() else {
        panic!("{:?}", f.state());
    };
    assert!(matches!(reasons[..], [Reason::TooMuchScatter { .. }]));
    assert_eq!(f.bursts().len(), 1);
    let (m, _folder) = stored(&f, "not judged");
    let step = m.header().climb.as_ref().unwrap().bursts[0]
        .verdict
        .as_ref()
        .unwrap()
        .step;
    assert_eq!(step, ClimbStep::NotJudged);
    f.continue_with("the average is good enough here").unwrap();
    run(&mut f);
    assert_eq!(f.bursts().len(), 2);
}

#[test]
fn a_control_that_does_not_answer_stops_the_survey_search_by_name() {
    let (f, ended, peaks) = with_a_low_control(0.0, 1.0);
    let why = ended.expect_err("the search stops");
    assert!(
        matches!(
            why,
            FinderError::Refused(Refusal::ControlSilent { control: 1, .. })
        ),
        "{why}"
    );
    assert!(f.opening().is_empty());
    let (_, _, normal) = with_a_low_control(1.0, 1.0);
    assert!(peaks[1] < normal[1], "{peaks:?} against {normal:?}");
}

/// A run on an unchanged structure with frames of `nfft` samples on a station that plays
/// `block` samples at a time. Its resonances are damped well enough for lines 4 Hz apart: the
/// narrowest is two lines wide.
fn framed(nfft: usize, fs_hz: f64, block: usize, drives: usize) -> ModelFinder {
    framed_with((nfft, fs_hz), block, drives, 2, 3.0)
}

fn framed_with(
    (nfft, fs_hz): (usize, f64),
    block: usize,
    drives: usize,
    seed: u64,
    damping: f64,
) -> ModelFinder {
    let grid = Grid {
        fs_hz,
        nfft,
        band_hz: (40.0, 400.0),
    };
    let recipe = Recipe {
        family: Family::Unchanged,
        target: Target::Own,
        controls: drives,
        drives,
        limit_gauge: false,
        modes: 3,
        seed,
    };
    let mut c = Case::new(recipe, grid);
    c.structure.modes.iter_mut().for_each(|m| m.zeta *= damping);
    let mut lc = c.grid.loop_config();
    lc.block_frames = block;
    let mut cfg = c.config();
    cfg.burst.stop_ramp_s = cfg.burst.stop_ramp_s.min(0.5 * nfft as f64 / fs_hz);
    let station = StationClass::HertzforgeSim;
    ModelFinder::new(cfg, c.table(), lc, c.backend(), station).unwrap()
}

/// The station's delay is a number of samples, so a short frame may be shorter than it.
/// Every frame here has lines 4 Hz apart.
#[test]
fn a_frame_shorter_than_the_stations_delay_finds_the_same_model() {
    for (nfft, fs_hz, block, drives) in [
        (256, 1024.0, 256, 1),
        (256, 1024.0, 256, 2),
        (256, 1024.0, 128, 2),
        (512, 2048.0, 256, 1),
        (1024, 4096.0, 512, 2),
    ] {
        let what = format!("{nfft} samples in blocks of {block}, {drives} drives");
        let mut f = framed(nfft, fs_hz, block, drives);
        f.start().unwrap();
        f.run(|| 1.7e9).unwrap();
        assert_eq!(f.state(), &FinderState::Done(Ending::Completed), "{what}");
        for b in f.bursts() {
            let v = b.verdict.as_ref().expect("judged");
            assert_eq!(v.verdict, Verdict::AsPredicted, "{what}: {v:?}");
        }
        for l in f.levels() {
            let c = l.measured.median_coherence();
            assert!(c.iter().all(|c| *c > 0.95), "{what}: {c:?}");
        }
    }
}

/// Lines 4 Hz apart cannot follow a resonance 1.2 Hz wide, whatever the station's block is: the
/// model reads its peak low and the top level is not reached. Lines 1 Hz apart can.
#[test]
fn a_resonance_too_sharp_for_the_lines_is_named_and_a_longer_frame_measures_it() {
    let climbed = |nfft: usize, block: usize| {
        let mut f = framed_with((nfft, 1024.0), block, 1, 310, 1.0);
        f.start().unwrap();
        f.run(|| 1.7e9).unwrap();
        let mut top = f.bursts().iter().filter(|b| b.asked_db == 0.0);
        let reached = top.any(|b| b.outcome == BurstOutcome::Completed);
        let named = f
            .notes()
            .iter()
            .any(|n| n.contains("lines wide at half power"));
        (reached, named)
    };
    assert_eq!(climbed(256, 128), (false, true));
    assert_eq!(climbed(256, 256), (false, true));
    assert_eq!(climbed(1024, 128), (true, false));
}

#[test]
fn a_delay_too_long_to_find_stops_the_run_before_the_climb() {
    let mut f = framed(2048, 2048.0, 8192, 1);
    f.start().unwrap();
    let why = f.run(|| 1.7e9).map(|_| ()).unwrap_err();
    assert!(
        matches!(why, FinderError::Refused(Refusal::PoorCoherence { median }) if median < 0.5),
        "{why}"
    );
    assert!(f.bursts().is_empty() && f.levels().is_empty());
    assert!(f.idle());
}

fn recipe_that_comes_back() -> Recipe {
    Recipe {
        family: Family::Unchanged,
        target: Target::Own,
        controls: 1,
        drives: 1,
        limit_gauge: false,
        modes: 3,
        seed: 21,
    }
}

/// A structure that softens and comes back in `memory_s`, climbed to the end.
fn that_comes_back(memory_s: f64, from: f64, allowance_s: f64) -> ModelFinder {
    let mut c = Case::new(recipe_that_comes_back(), Grid::quick());
    let backend = with_memory(&mut c, 0.08, memory_s, from);
    let mut cfg = c.config();
    cfg.survey.closing_allowance_s = allowance_s;
    let mut f = c.finder_on(cfg, backend);
    run(&mut f);
    f
}

#[test]
fn a_structure_that_takes_time_to_come_back_is_not_called_changed() {
    let f = that_comes_back(20.0, 1.0, 300.0);
    done(&f);
    let c = f.closing().expect("surveyed");
    let verdicts: Vec<_> = c.taken.iter().map(|(_, c)| c.verdict).collect();
    assert_ne!(
        verdicts[0],
        CheckVerdict::Current,
        "too soon after the climb"
    );
    assert_eq!(c.last().1.verdict, CheckVerdict::Current, "{verdicts:?}");
    assert!(!c.coming_back && c.after_s() > 0.0);
    assert!(f.notes().iter().any(|n| n.contains("came back")));
    let (m, _folder) = stored(&f, "comes-back");
    let h = m.header();
    let closings =
        |p: &&hertzforge_article_model::header::ClimbExposure| p.part == ClimbPart::ClosingSurvey;
    let exposure = &h.climb.as_ref().unwrap().exposure;
    assert_eq!(exposure.iter().filter(closings).count(), c.taken.len());
    assert_eq!(
        h.surveys.closing.as_ref().unwrap().started.unix,
        c.last().0.started_unix
    );
}

#[test]
fn a_structure_still_on_its_way_back_is_said_to_be() {
    let f = that_comes_back(50.0, 1.0, 1.0);
    done(&f);
    let c = f.closing().expect("surveyed");
    assert_ne!(c.last().1.verdict, CheckVerdict::Current);
    assert_eq!(c.taken.len(), 3, "however short the time");
    assert!(c.coming_back);
    let said = |f: &ModelFinder| {
        let has = |n: &&String| n.contains("not back within the time allowed");
        f.notes().iter().filter(has).count()
    };
    assert_eq!(said(&f), 1);
}

/// Softened far past where its frequency still moves with level, it reads about the same
/// at first, and the survey itself keeps it a little soft.
#[test]
fn a_structure_that_starts_back_late_is_waited_for_and_not_called_changed() {
    let f = that_comes_back(100.0, 0.1, 300.0);
    done(&f);
    let c = f.closing().expect("surveyed");
    let read = |i: usize| c.taken[i].1.reading.as_ref().unwrap();
    let share = read(1).worst_third_octave.value / read(0).worst_third_octave.value;
    assert!(share > 0.9, "the second is hardly nearer: {share}");
    let back = c.last().1.verdict == CheckVerdict::Current;
    assert!(c.taken.len() > 2 && (back || c.coming_back));
    let driven: f64 = c.taken.iter().map(|(s, _)| s.time_s).sum();
    assert!(driven <= 300.0, "{driven}");
    let again = f.notes().iter().filter(|n| n.contains("It is taken again"));
    assert_eq!(again.count(), 1, "said once");
}

/// Each closing survey of a structure whose first resonance falls by 4 percent at the top
/// of the climb and stays there.
fn changed_for_good(budget: Option<f64>, allowance_s: f64) -> ModelFinder {
    let c = case(Family::Unchanged);
    let after = changed(&c.structure, 0.04, 0.0);
    let both = Changing::new(c.sim(&c.structure), c.sim(&after), 1e9);
    let switch = both.switch.clone();
    let mut cfg = c.config();
    cfg.exposure_budget_s = budget;
    cfg.survey.closing_allowance_s = allowance_s;
    let mut f = c.finder_on(cfg, Box::new(both));
    let mut t = 1.7e9;
    while !matches!(f.state(), FinderState::Done(_)) {
        if matches!(f.state(), FinderState::ClosingSurvey) {
            switch.store(true, std::sync::atomic::Ordering::Relaxed);
        }
        t += 1.0;
        f.step(t).unwrap();
    }
    f
}

#[test]
fn a_structure_changed_for_good_is_called_changed_when_the_time_allowed_is_over() {
    let f = changed_for_good(None, 300.0);
    let c = f.closing().expect("surveyed");
    assert_eq!(c.last().1.verdict, CheckVerdict::Changed);
    assert!(!c.coming_back, "it never moved");
    let one = c.taken[0].0.time_s - c.taken[0].0.entry_s;
    let driven = c.after_s() + c.last().0.time_s;
    assert!(driven <= 300.0 && driven + one > 300.0, "{driven}");
    let notes = f.notes().join(" ");
    assert!(
        notes.contains("different at the end of the run")
            && notes.contains("did not see it coming back")
            && !notes.contains("the climb changed"),
        "{notes}"
    );
}

/// What a run was, to be the same after a survey was taken again.
fn as_it_ended(f: &ModelFinder) -> (String, usize, usize, Vec<String>) {
    let c = f.closing().unwrap();
    let state = format!("{:?} {:?} {}", f.state(), c.last().1.verdict, c.coming_back);
    (state, c.taken.len(), f.bursts().len(), f.notes().to_vec())
}

/// Play the survey that was begun, and say what it came to.
fn surveyed_again(f: &mut ModelFinder) -> Result<CheckVerdict, String> {
    assert!(matches!(f.state(), FinderState::SurveyAgain));
    run(f);
    let last = f.surveys_again().last().unwrap();
    last.outcome
        .as_ref()
        .map(|c| c.verdict)
        .map_err(Clone::clone)
}

#[test]
fn a_survey_taken_again_shows_an_article_that_came_back_and_leaves_the_run_as_it_was() {
    let mut f = that_comes_back(50.0, 1.0, 1.0);
    let (m, _folder) = stored(&f, "not-back");
    let climb = m.header().climb.as_ref().unwrap();
    assert_eq!(climb.closing_state, Some(ClimbClosing::NotBack));
    let (was, spent) = (as_it_ended(&f), f.exposure_s());
    f.release_station();
    assert!(f.may_survey_again());
    // The same structure after a rest.
    let mut c = Case::new(recipe_that_comes_back(), Grid::quick());
    let mut rested = || with_memory(&mut c, 0.08, 50.0, 1.0);
    f.survey_again(rested(), 1.8e9).unwrap();
    assert_eq!(surveyed_again(&mut f), Ok(CheckVerdict::Current));
    assert_eq!(as_it_ended(&f), was, "the run itself is as it ended");
    let survey = f.surveys_again()[0].survey;
    assert_eq!(survey.started_unix, 1.8e9);
    let opening = f.opening()[1];
    assert!(survey.time_s >= opening.time_s && survey.ceiling_s < 2.0 * opening.ceiling_s);
    assert!((f.exposure_s() - spent - survey.ceiling_s).abs() < 1e-9);
    // It matched: there is nothing left to look for.
    assert!(!f.may_survey_again());
    let again = f.survey_again(rested(), 1.9e9);
    assert!(matches!(again, Err(FinderError::BadState(_))));
}

#[test]
fn a_survey_taken_again_still_reads_a_lasting_change_and_may_be_stopped() {
    let mut f = changed_for_good(None, 1.0);
    let (m, _folder) = stored(&f, "different");
    let climb = m.header().climb.as_ref().unwrap();
    assert_eq!(climb.closing_state, Some(ClimbClosing::Different));
    let was = as_it_ended(&f);
    let c = case(Family::Unchanged);
    let after = changed(&c.structure, 0.04, 0.0);
    f.survey_again(Box::new(c.sim(&after)), 1.8e9).unwrap();
    assert_eq!(surveyed_again(&mut f), Ok(CheckVerdict::Changed));
    assert!(f.may_survey_again());
    // Stopped by a person, by the ramp and at once: what was driven is counted.
    for abort in [false, true] {
        let spent = f.exposure_s();
        f.survey_again(Box::new(c.sim(&after)), 1.8e9).unwrap();
        for _ in 0..4 {
            f.step(1.8e9).unwrap();
        }
        if abort {
            f.abort("abort asked");
        } else {
            f.drive_ramp().unwrap().request_stop();
            f.step(1.8e9).unwrap();
        }
        assert!(
            f.idle() && f.drive_ramp().is_none(),
            "the station is let go of"
        );
        let last = f.surveys_again().last().unwrap();
        assert!(last.outcome.is_err() && last.survey.time_s > 0.0);
        assert!((f.exposure_s() - spent - last.survey.ceiling_s).abs() < 1e-9);
        assert_eq!(as_it_ended(&f), was);
        assert!(f.may_survey_again());
    }
}

#[test]
fn an_article_that_matched_is_not_surveyed_again() {
    let mut f = that_comes_back(20.0, 1.0, 300.0);
    let (m, _folder) = stored(&f, "matched");
    let climb = m.header().climb.as_ref().unwrap();
    assert_eq!(climb.closing_state, Some(ClimbClosing::Unchanged));
    assert!(!f.may_survey_again());
    let c = case(Family::Unchanged);
    let again = f.survey_again(Box::new(c.sim(&c.structure)), 1.8e9);
    assert!(matches!(again, Err(FinderError::BadState(_))));
}

#[test]
fn the_wait_for_an_article_stays_inside_the_exposure_budget() {
    let short = changed_for_good(None, 1.0);
    let each = short.closing().unwrap().last().0.ceiling_s;
    let budget = short.exposure_s() + 10.0 * each;
    let f = changed_for_good(Some(budget), 1e6);
    let c = f.closing().unwrap();
    assert!(c.taken.len() > 3);
    let (spent, more) = (f.exposure_s(), 2.0 * each);
    assert!(spent <= budget && spent + more > budget, "{spent} {budget}");
    assert_ne!(c.last().1.verdict, CheckVerdict::Current);
    assert!(c.coming_back, "not waited for long enough to say changed");
}

/// A softening structure's climb, read at every step as a screen reads it.
#[test]
fn a_climb_is_shown_as_it_happens_and_showing_it_changes_nothing() {
    let c = case(Family::PowerLaw);
    let mut cfg = c.config();
    cfg.bands.as_predicted_db = 0.5;
    let mut plain = c.finder(cfg.clone());
    run(&mut plain);
    let mut f = c.finder(cfg.clone());
    assert!(f.playing().is_none() && f.running_spectrum().is_none());
    assert_eq!(f.upcoming().len(), cfg.ladder_db.len());
    let (mut shown, mut spectra, mut halves) = (Vec::new(), 0, 0);
    let mut next = None;
    while !matches!(f.state(), FinderState::Done(_)) {
        f.step(0.0).unwrap();
        let coming = f.upcoming();
        halves += coming
            .iter()
            .filter(|u| u.kind == BurstKind::HalfStep)
            .count();
        if let Some(now) = f.playing() {
            assert_eq!(now.stages_db.len(), cfg.burst.entry_db.len() + 1);
            assert!(now.frames <= now.burst_frames);
            assert!(now.burst_frames_planned > cfg.burst.frames);
            assert!(!now.settling || now.frames == 0);
            assert!(coming.iter().all(|u| u.asked_db > now.asked_db), "{now:?}");
            if let Some(said) = next.take() {
                assert_eq!(said, now.predicted, "it is played as it was shown");
                shown.push(now.asked_db);
            }
            assert!(f.next_burst().unwrap().is_none(), "it depends on this one");
            if let Some(r) = f.running_spectrum() {
                assert_eq!(
                    (r.frames, r.stage_db),
                    (now.frames, now.stages_db[now.stage])
                );
                assert_eq!(r.power.len(), c.grid.lines() * r.gauges);
                spectra += 1;
            }
        } else if let Some(said) = f.next_burst().unwrap() {
            assert_eq!(said.asked_db, coming[0].asked_db);
            assert!(said.refused.is_empty());
            assert!(said.drive_vrms[0] > 0.0 && said.ceiling_share[0] < 1.0);
            next = Some(said);
        }
    }
    done(&f);
    assert!(f.upcoming().is_empty() && f.playing().is_none());
    assert!(halves > 0 && spectra > shown.len());
    let asked = |f: &ModelFinder| f.bursts().iter().map(|b| b.asked_db).collect::<Vec<_>>();
    assert_eq!(shown, asked(&f));
    assert_eq!(asked(&f), asked(&plain));
    for (a, b) in f.levels().iter().zip(plain.levels()) {
        assert_eq!(a.measured.est.auto, b.measured.est.auto);
    }
    // What the reached frames of the last burst came to.
    let kinds = f.bursts().iter().map(|b| b.kind);
    assert!(kinds.into_iter().any(|k| k == BurstKind::HalfStep));
}

/// On a structure that does not change with level the whole climb is known once the survey
/// is measured.
#[test]
fn every_level_is_predicted_before_the_first_burst() {
    let c = case(Family::Unchanged);
    let mut f = c.finder(c.config());
    let mut first = Vec::new();
    while !matches!(f.state(), FinderState::Done(_)) {
        let between = *f.state() == FinderState::Climb && f.playing().is_none();
        let next = f.next_burst().unwrap();
        let all = f.outlook().unwrap();
        assert_eq!(all.len(), if between { f.upcoming().len() } else { 0 });
        assert_eq!(all.first(), next.as_ref(), "the next one is one of them");
        if first.is_empty() {
            first = all;
        }
        f.step(0.0).unwrap();
    }
    done(&f);
    assert_eq!(first.len(), f.bursts().len());
    for (said, b) in first.iter().zip(f.bursts()) {
        assert_eq!(said.asked_db, b.asked_db);
        assert!(said.refused.is_empty());
        let level = &f.levels()[b.level.unwrap()];
        let (lines, df) = (c.grid.band(), c.grid.df());
        let played: f64 = (lines.0..lines.1)
            .map(|l| level.measured.est.g_dd.get(l, 0, 0).re * df)
            .sum();
        let off = 20.0 * (said.drive_vrms[0] / played.sqrt()).log10();
        assert!(off.abs() < 1.0, "{} dB: {off}", b.asked_db);
    }
    // The dips are wide, so the drive is lowered around every resonance.
    let notches = &first[0].notches;
    assert!(!notches.is_empty());
    assert!(notches.iter().any(|n| n.by == Shaper::WidenedDips));
    assert!(first[0].lowered[Shaper::WidenedDips as usize] > 0);
    // A higher level takes more of a drive's ceiling.
    let shares: Vec<f64> = first.iter().map(|p| p.ceiling_share[0]).collect();
    assert!(shares.windows(2).all(|w| w[1] > w[0]), "{shares:?}");
}

#[test]
fn a_smooth_verdict_says_what_changed() {
    let (f, _) = track(Family::PowerLaw, 0.4);
    let verdicts = f.bursts().iter().filter_map(|b| b.verdict.as_ref());
    let smooth: Vec<_> = verdicts.filter(|v| v.verdict == Verdict::Smooth).collect();
    assert!(!smooth.is_empty());
    for v in &smooth {
        assert!(!v.reasons.is_empty(), "{v:?}");
        assert!(v.reasons.iter().all(|r| !r.words(&[7]).is_empty()));
    }
    let moved = |r: &Reason| matches!(r, Reason::Moved { mode: 1, percent, .. } if *percent < 0.0);
    assert!(smooth.iter().any(|v| v.reasons.iter().any(moved)));
    for v in f.bursts().iter().filter_map(|b| b.verdict.as_ref()) {
        assert!(v.verdict != Verdict::AsPredicted || v.reasons.is_empty());
    }
    let (m, _folder) = stored(&f, "smooth");
    let climb = m.header().climb.as_ref().unwrap();
    let smooth = |b: &&hertzforge_article_model::header::ClimbBurst| {
        b.verdict
            .as_ref()
            .is_some_and(|v| v.step == ClimbStep::Smooth)
    };
    let mut kept = climb.bursts.iter().filter(smooth);
    assert!(kept.all(|b| b.reasons.is_some()));
}

#[test]
fn every_survey_keeps_what_it_measured() {
    let c = case(Family::Unchanged);
    let mut f = c.finder(c.config());
    run(&mut f);
    done(&f);
    let rms = |m: &hertzforge_model_finder::level::Measured| m.rms(c.grid.df());
    let first = rms(&f.levels()[0].measured);
    for later in [f.second_survey().unwrap(), f.closing_survey().unwrap()] {
        for (a, b) in first.iter().zip(rms(later)) {
            assert!((b / a - 1.0).abs() < 0.1, "{a} {b}");
        }
        assert_ne!(rms(later), first);
    }
}

#[test]
fn a_climb_ended_with_a_reason_keeps_it_in_the_model() {
    let c = case(Family::BreakIn);
    let mut f = c.finder(c.config());
    assert!(f.end_climb_because("too early").is_err());
    run(&mut f);
    assert!(matches!(f.state(), FinderState::Held(Hold::Abrupt(_))));
    assert!(f.end_climb_because("  ").is_err(), "a reason is needed");
    f.end_climb_because("the joint has to be looked at")
        .unwrap();
    run(&mut f);
    let (m, _folder) = stored(&f, "ended");
    let notes = m.header().climb.as_ref().unwrap().notes.clone().unwrap();
    assert!(notes
        .iter()
        .any(|n| n.contains("the joint has to be looked at")));
}

/// A run that is aborted `after` samples into a frame of its first burst, the most that was
/// driven after that, and the seconds of the frame its burst counts.
fn aborted_inside(after: usize) -> (ModelFinder, f32, f64) {
    let c = case(Family::Unchanged);
    let (ask, driven) = (Arc::new(AtomicBool::new(false)), Arc::new(Mutex::new(0.0)));
    let station = Aborting {
        inner: c.backend(),
        ask: ask.clone(),
        after,
        driven_after: driven.clone(),
        stopped: Arc::default(),
        ramp: Arc::default(),
    };
    let mut f = c.finder_on(c.config(), Box::new(station));
    while f.playing().is_none_or(|p| p.frames == 0) {
        f.step(0.0).unwrap();
    }
    assert!(f.stopped_at().is_none());
    let (time_s, exposure_s) = (f.playing().unwrap().time_s, f.exposure_s());
    ask.store(true, Ordering::SeqCst);
    f.step(0.0).unwrap();
    let most = *driven.lock().unwrap();
    assert!(f.exposure_s() > exposure_s, "what it drove is counted");
    let more_s = f.bursts().last().unwrap().time_s - time_s;
    (f, most, more_s)
}

#[test]
fn an_abort_inside_a_frame_stops_the_drives_there() {
    for after in [256, 1024] {
        let (f, driven, more_s) = aborted_inside(after);
        assert!(matches!(f.state(), FinderState::Aborted(Trip::Station(_))));
        let at = f.stopped_at().expect("a frame was playing");
        assert!(at.inside_a_frame(), "{at:?}");
        assert_eq!((at.samples, at.of), (after, 2048));
        assert_eq!(more_s, after as f64 / 2048.0, "the part it played counts");
        assert_eq!(driven, 0.0, "nothing is driven after the stop");
        assert!(f.idle());
        assert_eq!(f.bursts().last().unwrap().outcome, BurstOutcome::Stopped);
    }
}

/// The most a level of `f` is from the same one of `whole`, dB, at any gauge and drive on the
/// lines of the band.
fn furthest_from(f: &ModelFinder, whole: &ModelFinder) -> f64 {
    let (lo, hi) = whole.config().series[0].spec.band;
    let mut most = 0.0f64;
    for (a, b) in f.levels().iter().zip(whole.levels()) {
        let (a, b) = (&a.measured.est.auto, &b.measured.est.auto);
        let gauges = a.len() / whole.loop_config().nbins();
        for (x, y) in a.iter().zip(b).take(hi * gauges).skip(lo * gauges) {
            most = most.max((10.0 * (x / y).log10()).abs());
        }
    }
    most
}

/// A stop asked for inside the last frame length of a survey or a burst takes the drives down
/// in it. That frame would read the article low by as much, so what was playing is left out.
#[test]
fn a_stop_in_the_last_frame_length_leaves_no_reading_behind() {
    let c = case(Family::Unchanged);
    type Done = fn(&ModelFinder) -> bool;
    let ended: [(&str, Done); 4] = [
        ("first survey", |f| f.opening().len() == 1),
        ("second survey", |f| f.opening().len() == 2),
        ("burst", |f| f.levels().len() == 2),
        ("closing survey", |f| f.closing().is_some()),
    ];
    for (name, done) in ended {
        let mut whole = c.finder(c.config());
        let mut steps = 0;
        while !done(&whole) {
            whole.step(1.7e9).unwrap();
            steps += 1;
        }
        for after in [128, 1024] {
            let (ask, ramp) = (Arc::new(AtomicBool::new(false)), Arc::default());
            let station = Aborting {
                inner: c.backend(),
                ask: ask.clone(),
                after,
                driven_after: Arc::default(),
                stopped: Arc::default(),
                ramp: Arc::clone(&ramp),
            };
            let mut f = c.finder_on(c.config(), Box::new(station));
            for _ in 1..steps {
                f.step(1.7e9).unwrap();
            }
            assert!(!done(&f), "{name}");
            let (time_s, surveys) = (f.playing_s(), f.unfinished().len());
            assert!(time_s > 0.0, "{name}");
            *ramp.lock().unwrap() = f.drive_ramp();
            ask.store(true, Ordering::SeqCst);
            while !f.idle() {
                f.step(1.7e9).unwrap();
            }
            let off = furthest_from(&f, &whole);
            assert!(!done(&f) && off == 0.0, "{name}: stored {off:.1} dB off");
            assert_eq!(*f.state(), FinderState::Done(Ending::Stopped), "{name}");
            if name == "burst" {
                let b = f.bursts().last().unwrap();
                assert_eq!((&b.outcome, b.level), (&BurstOutcome::Stopped, None));
                // As long as it was played: the frames before, the last and its ramp.
                assert!(b.time_s > time_s, "{} after {time_s}", b.time_s);
                assert!(f.broken_off().is_none());
            } else {
                let (_, s) = f.broken_off().expect("a survey was playing");
                assert!(s > time_s, "{name}: {s} after {time_s}");
                let first = usize::from(name != "first survey");
                assert_eq!(f.unfinished().len(), surveys + first, "{name}");
            }
        }
    }
}

/// The same in the search for the survey's level: the frame reads low, and that is no reason
/// to end the run as one whose survey does not reach its level.
#[test]
fn a_stop_in_the_search_for_the_surveys_level_ends_the_run_as_stopped() {
    let c = case(Family::Unchanged);
    let searching = |f: &ModelFinder| f.playing_s() > 0.0 || f.survey_steps() > 0;
    for more in 0..6 {
        let (ask, ramp) = (Arc::new(AtomicBool::new(false)), Arc::default());
        let station = Aborting {
            inner: c.backend(),
            ask: ask.clone(),
            after: 0,
            driven_after: Arc::default(),
            stopped: Arc::default(),
            ramp: Arc::clone(&ramp),
        };
        let mut f = c.finder_on(c.config(), Box::new(station));
        until(&mut f, searching);
        for _ in 0..more {
            f.step(1.7e9).unwrap();
        }
        let (steps, rows) = (f.survey_steps(), f.levels().len());
        assert_eq!(rows, 0);
        *ramp.lock().unwrap() = f.drive_ramp();
        ask.store(true, Ordering::SeqCst);
        f.step(1.7e9).unwrap();
        assert_eq!(
            f.survey_steps(),
            steps,
            "{more}: a ramp was read as a level"
        );
        run(&mut f);
        assert_eq!(*f.state(), FinderState::Done(Ending::Stopped), "{more}");
    }
}

/// A burst that is aborted keeps its true length and the highest reading there was, up to the
/// last sample of it. One past the margin leaves its hold.
#[test]
fn an_aborted_burst_keeps_its_highest_reading_and_a_reading_over_the_limit_its_hold() {
    let c = jumps(20.0, f64::INFINITY);
    let mut cfg = c.config();
    cfg.protections.measured_limit.as_mut().unwrap().frame_db = Some(5.0);
    let (mut held, mut not_held, mut last) = (0, 0, f64::NEG_INFINITY);
    // As the article jumps, and later and later after that.
    for after in (256..=1792).step_by(256) {
        let (backend, switch) = c.watched_backend();
        let ask = Arc::new(AtomicBool::new(false));
        let station = Aborting {
            inner: backend,
            ask: ask.clone(),
            after,
            driven_after: Arc::default(),
            stopped: Arc::default(),
            ramp: Arc::default(),
        };
        let mut f = c.finder_on(cfg.clone(), Box::new(station));
        until(&mut f, |f| {
            f.bursts().len() == 2 && f.playing().is_some_and(|p| p.frames > 0)
        });
        let time_s = f.playing_s();
        switch.store(true, Ordering::SeqCst);
        ask.store(true, Ordering::SeqCst);
        f.step(1.7e9).unwrap();
        assert!(matches!(f.state(), FinderState::Aborted(_)), "{after}");
        let b = f.bursts().last().unwrap();
        let played = b.time_s - time_s;
        assert!((played - after as f64 / 2048.0).abs() < 1e-9, "{played}");
        assert_eq!(b.level, None);
        let over = b.highest.expect("it was read").at.over_db;
        match f.decided().map(|d| &d.hold) {
            Some(Hold::BurstOverLimit(at)) => {
                held += 1;
                assert!(
                    over >= at.over_db - 1e-9 && at.over_db > 0.0,
                    "{after}: {over}"
                );
                assert!(matches!(b.outcome, BurstOutcome::Cut { .. }));
            }
            None => {
                not_held += 1;
                assert_eq!(b.outcome, BurstOutcome::Stopped);
                // Far enough over for one frame alone is over.
                assert!(over < 10.0, "{after}: {over:.1} dB over and no hold");
                assert!(over >= last - 1e-9, "{after}: {over} after {last}");
                last = over;
            }
            other => panic!("{after}: {other:?}"),
        }
    }
    assert!(held > 0 && not_held > 0, "{held} held, {not_held} not");
}

#[test]
fn an_abort_between_two_frames_says_so() {
    let c = case(Family::Unchanged);
    let mut f = c.finder(c.config());
    while f.playing().is_none() {
        f.step(0.0).unwrap();
    }
    f.abort("asked");
    let at = f.stopped_at().expect("a burst was playing");
    assert!(!at.inside_a_frame(), "{at:?}");
}
#[test]
fn a_survey_that_stays_under_its_level_ends_the_run_by_name() {
    let (f, ended, _) = with_a_low_control(0.02, 1.0);
    let why = ended.expect_err("the search stops");
    let FinderError::Refused(Refusal::SurveyTooLow {
        level_db,
        target_db,
        ..
    }) = why
    else {
        panic!("{why}");
    };
    assert!(level_db < target_db - 1.0);
    assert!(f.opening().is_empty());
}

/// The bursts and the levels of a climb do not turn on the last bit of what it is asked:
/// the drive's signal is worked out so that a hair's difference stays one.
#[test]
fn the_last_bit_of_the_reference_changes_nothing() {
    let climbed = |bits: i32| {
        let case = Case::new(several(6, 24, 22), Grid::quick());
        let mut cfg = case.config();
        let sdm = &mut cfg.series[0].spec.sdm;
        let hair = |l: usize| 1.0 + f64::from(bits) * (l % 3) as f64 * f64::EPSILON;
        let hairs: Vec<f64> = (0..sdm.lines()).map(hair).collect();
        sdm.scale_lines(&hairs).unwrap();
        let mut f = case.finder(cfg);
        run(&mut f);
        f
    };
    let (a, b) = (climbed(0), climbed(4));
    assert!(!a.bursts().is_empty());
    assert_eq!(a.levels().len(), b.levels().len());
    for (a, b) in a.levels().iter().zip(b.levels()) {
        let (a, b) = (a.response.response.data(), b.response.response.data());
        let apart: f64 = a.iter().zip(b).map(|(a, b)| (a - b).norm_sqr()).sum();
        let whole: f64 = a.iter().map(|a| a.norm_sqr()).sum();
        assert!((apart / whole).sqrt() < 1e-4, "{}", (apart / whole).sqrt());
    }
}

/// `n` controls and drives on a structure of `modes` modes that does not change.
fn several(n: usize, modes: usize, seed: u64) -> Recipe {
    Recipe {
        target: Target::Service,
        controls: n,
        drives: n,
        modes,
        seed,
        ..recipe(Family::Unchanged)
    }
}

/// The scatter of a few frames of several drives is not taken for resonances that moved. At
/// these short frames some other seeds do wait or stop for scatter; these two run to their
/// end, and wait everywhere when the scatter is not taken off.
#[test]
fn a_structure_that_does_not_change_is_not_held_for_scatter() {
    for (n, modes, seed) in [(4, 24, 24), (6, 48, 22)] {
        let case = Case::new(several(n, modes, seed), Grid::quick());
        let mut f = case.finder(case.config());
        run(&mut f);
        assert!(f.bursts().len() > 3);
        for b in f.bursts() {
            let held = matches!(b.outcome, BurstOutcome::Held { .. });
            assert!(!held, "{seed}: {:?}", b.outcome);
        }
    }
}

/// `c` with the change of its structure made once, where `when` says so of the level the
/// burst is at and the one before it.
fn with_change(
    c: &Case,
    cfg: FinderConfig,
    mut when: impl FnMut(&ModelFinder, f64, f64) -> bool,
) -> ModelFinder {
    let (backend, switch) = c.watched_backend();
    let mut f = c.finder_on(cfg, backend);
    let (mut last, mut burst) = (f64::NEG_INFINITY, 0);
    while !f.idle() {
        if f.bursts().len() > burst {
            (last, burst) = (f64::NEG_INFINITY, f.bursts().len());
        }
        if let Some((db, _)) = f.playing_at() {
            if when(&f, last, db) {
                switch.store(true, Ordering::Relaxed);
            }
            last = db;
        }
        f.step(1.7e9).unwrap();
    }
    f
}

#[test]
fn a_level_played_again_with_other_signals_gives_the_same_model() {
    let c = case(Family::Hardening);
    let mut cfg = c.config();
    let mut once = c.finder(cfg.clone());
    run(&mut once);
    cfg.trial.repeat = Some(RepeatLevel {
        signals: 2,
        from_db: -6.0,
        frames: 16,
    });
    let mut f = c.finder(cfg);
    run(&mut f);
    assert_eq!(f.state(), once.state());
    for b in f.bursts() {
        let asked = b.asked_db + b.stages_db.last().unwrap();
        assert_eq!(b.signals, if asked < -6.0 { 1 } else { 3 }, "{asked}");
    }
    assert!(f.exposure_s() > 1.5 * once.exposure_s());
    // The first level played again is still measured from its first signal alone.
    let at = |f: &ModelFinder| {
        let b = f.bursts().iter().find(|b| b.asked_db >= -6.0).unwrap();
        f.levels()[b.level.unwrap()].measured.est.auto.clone()
    };
    assert_eq!(at(&f), at(&once));
}

#[test]
fn a_level_that_another_signal_finds_unsafe_is_refused_and_ends_the_climb() {
    let c = jumps(20.0, f64::INFINITY);
    let mut cfg = c.config();
    cfg.trial.repeat = Some(RepeatLevel {
        signals: 1,
        from_db: -6.0,
        frames: 32,
    });
    // The other state is there once the level has read well and the drives come up again.
    let f = with_change(&c, cfg, |f, last, now| {
        f.levels().len() > 2 && last == 0.0 && now < last && f.playing().unwrap().asked_db >= -6.0
    });
    let FinderState::Held(Hold::FarOver(_)) = f.state() else {
        panic!("{:?}", f.state());
    };
    let b = f.bursts().last().unwrap();
    assert!(matches!(b.outcome, BurstOutcome::Cut { .. }));
    assert_eq!((b.signals, b.level), (2, None));
    assert!(b.verdict.is_none());
    let highest = f.levels().iter().filter_map(|l| l.asked_db);
    let highest = highest.fold(f64::NEG_INFINITY, f64::max);
    assert!(highest < f.config().ceiling_db() + b.asked_db - 1.0);
    assert!(f.upcoming().is_empty());
}

#[test]
fn a_moderate_excess_is_cut_sooner_with_the_quick_cut() {
    // Up to 4 dB over the limit from the start of the last level on. A larger jump passes
    // the margin of the running spectrum in as few frames.
    let c = jumps(1.4, f64::INFINITY);
    let cut = |quick| {
        let mut cfg = c.config();
        cfg.protections.measured_limit.as_mut().unwrap().quick_db = quick;
        let f = with_change(&c, cfg, |f, last, now| {
            f.playing().unwrap().asked_db == 0.0 && last < 0.0 && now == 0.0
        });
        let b = f.bursts().iter().find(|b| b.asked_db == 0.0).unwrap();
        let BurstOutcome::Cut { from, .. } = b.outcome else {
            panic!("{:?}", b.outcome);
        };
        (b.time_s, from)
    };
    let (slow, quick) = (cut(None), cut(Some(3.0)));
    assert_eq!(quick.1, CutOn::ExpectedDrive);
    assert!(quick.0 <= slow.0 - 2.0, "{quick:?} {slow:?}");
}

/// Go on until `due`, which must come before the run is over.
fn until(f: &mut ModelFinder, due: impl Fn(&ModelFinder) -> bool) {
    while !due(f) {
        assert!(!f.idle(), "{:?}", f.state());
        f.step(1.7e9).unwrap();
    }
}

/// Every second of drive is in the run's record, whatever became of the survey it was for.
#[test]
fn a_survey_that_gives_no_result_is_in_the_exposure() {
    let c = case(Family::Unchanged);
    // In the search for the survey's level, in the second survey and in the closing one.
    let at: [fn(&ModelFinder) -> bool; 3] = [
        |f| f.survey_steps() > 0,
        |f| f.opening().len() == 1 && f.playing_s() > 2.0,
        |f| f.ending().is_some() && f.playing_s() > 2.0,
    ];
    let whole = |f: &ModelFinder| {
        let taken = f
            .opening()
            .iter()
            .chain(f.closings().iter().map(|(s, _)| s));
        let taken = taken.chain(f.unfinished().iter().map(|(_, s)| s));
        let surveys = taken.fold((0.0, 0.0), |a, s| (a.0 + s.time_s, a.1 + s.ceiling_s));
        let bursts = f.bursts().iter();
        bursts.fold(surveys, |a, b| (a.0 + b.time_s, a.1 + b.ceiling_s))
    };
    for (k, due) in at.into_iter().enumerate() {
        let station = Overloading {
            inner: c.backend(),
            now: Arc::default(),
        };
        let now = station.now.clone();
        let mut f = c.finder_on(c.config(), Box::new(station));
        until(&mut f, due);
        now.store(true, Ordering::SeqCst);
        f.step(1.7e9).unwrap();
        assert!(matches!(f.state(), FinderState::Held(Hold::Overloaded(_))));
        now.store(false, Ordering::SeqCst);
        let lost_s = f.driven_s();
        assert!(lost_s > 0.0 && f.playing_s() == 0.0, "{k}");
        f.continue_with("the gauge's range was raised").unwrap();
        run(&mut f);
        done(&f);
        let (time_s, ceiling_s) = whole(&f);
        assert!((time_s - f.driven_s()).abs() < 1e-9, "{k}: {time_s}");
        assert!((ceiling_s / f.exposure_s() - 1.0).abs() < 1e-2, "{k}");
        let (m, _folder) = stored(&f, &format!("overloaded survey {k}"));
        let listed = &m.header().climb.as_ref().unwrap().exposure;
        let listed: f64 = listed.iter().map(|e| e.time_s).sum();
        assert!((listed - f.driven_s()).abs() < 1e-9, "{k}: {listed}");
    }
    // Stopped or aborted in a survey: the seconds stay.
    for abort in [false, true] {
        let mut f = c.finder(c.config());
        until(&mut f, at[1]);
        let before = f.driven_s();
        if abort {
            f.abort("asked");
        } else {
            f.drive_ramp().unwrap().request_stop();
            run(&mut f);
        }
        assert!(f.driven_s() >= before);
        assert!((whole(&f).0 - f.driven_s()).abs() < 1e-9);
    }
}

/// A burst is made ready with the drives at zero. A stop that comes before its first
/// frame leaves them there.
#[test]
fn a_stop_before_a_bursts_first_frame_drives_nothing() {
    let c = case(Family::Unchanged);
    let backend = Changing::new(c.sim(&c.structure), c.sim(&c.structure), f64::INFINITY);
    let (peaks, running) = (backend.peaks.clone(), backend.running.clone());
    let mut f = c.finder_on(c.config(), Box::new(backend));
    until(&mut f, |f| f.playing().is_some());
    assert_eq!(f.playing().unwrap().time_s, 0.0);
    assert!(!running.load(Ordering::Relaxed), "the drives are off");
    *peaks.lock().unwrap().last_mut().unwrap() = 0.0;
    let before = f.driven_s();
    f.drive_ramp().unwrap().request_stop();
    f.step(1.7e9).unwrap();
    assert_eq!(*f.state(), FinderState::Done(Ending::Stopped));
    assert_eq!(*peaks.lock().unwrap().last().unwrap(), 0.0);
    assert_eq!(f.driven_s(), before);
}

/// `c` run until a closing survey has something to say, its response `gain` times what it
/// was from the first closing survey on.
fn surveyed_after(c: &Case, watch: bool) -> ModelFinder {
    let mut cfg = c.config();
    cfg.protections.measured_limit.as_mut().unwrap().frame_db = watch.then_some(5.0);
    let (backend, switch) = c.watched_backend();
    let mut f = c.finder_on(cfg, backend);
    while !f.idle() {
        if matches!(f.state(), FinderState::ClosingSurvey) {
            switch.store(true, Ordering::Relaxed);
        }
        f.step(1.7e9).unwrap();
    }
    f
}

/// A case whose worst line reads about `over_db` over its limit in a survey after the climb.
fn over_in_the_closing_survey(over_db: f64) -> Case {
    let mut f = case(Family::Unchanged).finder(case(Family::Unchanged).config());
    until(&mut f, |f| f.opening().len() == 2);
    let auto = &f.levels()[0].measured.est.auto;
    let (gauges, watched) = (f.levels()[0].measured.gauges(), f.config().n_watched());
    let limit = f.full_level_limit();
    let band = Grid::quick().band();
    let on = |l: usize| (0..watched).map(move |g| auto[l * gauges + g] / limit[l * watched + g]);
    let worst = (band.0..band.1).flat_map(on).fold(0.0, f64::max);
    jumps((10f64.powf(over_db / 10.0) / worst).sqrt(), f64::INFINITY)
}

#[test]
fn a_survey_after_the_climb_enters_at_lower_levels() {
    let c = case(Family::Unchanged);
    let f = surveyed_after(&c, false);
    done(&f);
    let (first, _) = f.closings()[0];
    let frame_s = c.grid.nfft as f64 / c.grid.fs_hz;
    // The change to each level and the least that reads it, twice.
    assert!(first.entry_s >= 4.0 * frame_s, "{first:?}");
    assert!(first.stage_db == 0.0 && f.opening()[1].entry_s == 0.0);
}

/// Its worst line would be over the limit at the survey's own level and is not one level
/// under it: the survey is taken there and says so.
#[test]
fn a_survey_after_the_climb_is_held_under_a_level_that_would_pass_a_limit() {
    let f = surveyed_after(&over_in_the_closing_survey(3.0), false);
    let (first, _) = f.closings()[0];
    assert!(first.stage_db < 0.0, "{first:?}");
    assert!(f.notes().iter().any(|n| n.contains("under")));
}

/// Far over at every level: the first entry level cuts it, and nothing higher is played.
#[test]
fn a_survey_after_the_climb_is_cut_at_its_first_level_when_it_is_far_over() {
    for watch in [false, true] {
        let f = surveyed_after(&over_in_the_closing_survey(30.0), watch);
        let FinderState::Held(Hold::SurveyOverLimit(at)) = f.state() else {
            panic!("{:?}", f.state());
        };
        assert!(at.over_db > 6.0, "{at:?}");
        let entry = f.config().survey.entry_db[0];
        assert!(f.closings().is_empty() && f.unfinished().len() == 1);
        assert_eq!(f.unfinished()[0].1.stage_db, entry);
    }
}

#[test]
fn an_excess_is_cut_inside_the_frame_length_it_comes_in() {
    // The running spectrum cuts both when the frame length is over.
    for gain in [20.0, 2.5] {
        let c = jumps(gain, f64::INFINITY);
        let cut = |watch: Option<f64>| {
            let mut cfg = c.config();
            cfg.protections.measured_limit.as_mut().unwrap().frame_db = watch;
            let f = with_change(&c, cfg, |f, _, now| {
                f.playing().unwrap().asked_db == 0.0 && now == 0.0 && f.playing_at().unwrap().1 >= 8
            });
            let b = f
                .bursts()
                .iter()
                .find(|b| b.asked_db == 0.0)
                .unwrap()
                .clone();
            assert!(matches!(b.outcome, BurstOutcome::Cut { .. }), "{b:?}");
            b
        };
        let (late, soon) = (cut(None), cut(Some(5.0)));
        let (late, soon) = (late.dose.unwrap(), soon.dose.unwrap());
        assert!(
            soon.equivalent_s[0] < 0.85 * late.equivalent_s[0],
            "{gain}: {soon:?} {late:?}"
        );
    }
}

/// A drive that ends in one step leaves a lightly damped article ringing at its resonance
/// with all that it held away from it.
#[test]
fn the_drives_of_a_burst_fall_before_the_outputs_are_stopped() {
    let c = jumps(20.0, f64::INFINITY);
    let (after, _) = c.after.as_ref().unwrap();
    let station = Changing::new(c.sim(&c.structure), c.sim(after), 1e9);
    let (switch, stops) = (station.switch.clone(), station.stops.clone());
    let mut f = c.finder_on(c.config(), Box::new(station));
    // Two that are completed and one that is cut.
    while f.bursts().len() < 3 {
        let due = f.playing_at().is_some_and(|(db, n)| db == 0.0 && n >= 8);
        if f.bursts().len() == 2 && due {
            switch.store(true, Ordering::Relaxed);
        }
        let before = f.bursts().len();
        stops.lock().unwrap().clear();
        f.step(1.7e9).unwrap();
        if f.bursts().len() > before {
            let first = stops.lock().unwrap().first().copied();
            let (last, most) = first.expect("stopped");
            assert!(most > 0.0 && last < 1e-3 * most, "{last} of {most}");
        }
    }
    let outcomes: Vec<_> = f.bursts().iter().map(|b| &b.outcome).collect();
    assert!(matches!(
        outcomes[..],
        [
            BurstOutcome::Completed,
            BurstOutcome::Completed,
            BurstOutcome::Cut { .. }
        ]
    ));
}

/// A burst that was cut with less than half a frame length left is read for one more, and
/// one that was stopped there lost the cut.
#[test]
fn a_stop_right_after_a_cut_in_a_burst_leaves_its_hold() {
    // Where in its frame length a cut comes is the drive's doing: look until one is late.
    let steps_to = |f: &mut ModelFinder, done: &dyn Fn(&ModelFinder) -> bool| {
        let mut steps = 0;
        while !done(f) && !f.idle() {
            f.step(1.7e9).unwrap();
            steps += 1;
        }
        steps
    };
    let cut = |f: &ModelFinder| {
        let last = f.bursts().last();
        last.is_some_and(|b| matches!(b.outcome, BurstOutcome::Cut { .. }))
    };
    for k in 0..40 {
        let c = jumps(20.0, 0.4 + 0.03 * f64::from(k));
        let mut whole = c.finder(c.config());
        let steps = steps_to(&mut whole, &cut);
        if !cut(&whole) {
            continue;
        }
        let mut f = c.finder(c.config());
        for _ in 1..steps {
            f.step(1.7e9).unwrap();
        }
        f.drive_ramp().unwrap().request_stop();
        run(&mut f);
        assert_eq!(*f.state(), FinderState::Done(Ending::Stopped));
        if cut(&f) {
            let hold = f.decided().map(|d| &d.hold);
            assert!(matches!(hold, Some(Hold::BurstOverLimit(_))), "{hold:?}");
            return;
        }
    }
    panic!("no stop came right after a cut");
}

/// A stop or an abort asked for after a trip does not take its place.
#[test]
fn what_ended_the_run_first_stays_what_ended_it() {
    let c = case(Family::Unchanged);
    let mut f = c.finder(c.config());
    while f.bursts().is_empty() || f.playing_at().is_none() {
        f.step(1.7e9).unwrap();
    }
    f.step(1.7e9).unwrap();
    f.abort("a protection");
    let trip = f.state().clone();
    assert!(matches!(trip, FinderState::Aborted(_)));
    f.drive_ramp().unwrap().request_stop();
    f.abort("abort asked");
    assert_eq!(*f.state(), trip, "what ended the run first stays");
}
