//! Whole runs on the simulator.

mod common;

use common::{changed, run, Case, Changing, Family, Grid, Recipe, Target};
use hertzforge_article_model::header::{
    ClimbEnd, ClimbOutcome, ClimbStep, Design, MadeBy, Run, Software, Source, Station, Time,
};
use hertzforge_article_model::ArticleModel;
use hertzforge_channel_table::{Channel, ChannelRole};
use hertzforge_model_finder::shape::Shaper;
use hertzforge_model_finder::{
    Burst, BurstKind, BurstLaw, BurstOutcome, Ending, FinderConfig, FinderError, FinderState, Hold,
    ModelFinder, NarrowDips, PlanPart, ProtectionSet, Reason, Stated, Verdict,
};
use hertzforge_module_abi::StationClass;
use hertzforge_shaker_db::{RatingValue, ShakerRecord};
use std::path::PathBuf;
use std::sync::atomic::Ordering;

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
    let worst = &f.repeat_reading().unwrap().worst_third_octave;
    assert!(worst.value > 0.2, "{worst:?}");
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
    assert_eq!(*f.state(), FinderState::Done(Ending::Stopped));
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
fn refused(cfg: FinderConfig, c: &Case) -> String {
    let mut f = c.finder(cfg);
    run(&mut f);
    let FinderState::Done(Ending::Refused(why)) = f.state().clone() else {
        panic!("{:?}", f.state());
    };
    let b = f.bursts().last().unwrap();
    assert_eq!(b.outcome, BurstOutcome::Refused(why.clone()));
    assert_eq!((b.time_s, b.level), (0.0, None));
    assert!(f.closing().is_some(), "the closing survey still runs");
    let (m, _folder) = stored(&f, &format!("refused-{}", why[0].len()));
    let climb = m.header().climb.as_ref().unwrap();
    assert_eq!(climb.ended, ClimbEnd::Refused);
    assert_eq!(climb.bursts.last().unwrap().outcome, ClimbOutcome::Refused);
    why.join(" ")
}

#[test]
fn a_burst_predicted_past_a_shakers_rating_is_not_played() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    let mut shaker = ShakerRecord::new("Small Shaker");
    shaker.force_random = Some(RatingValue::rms(1e-4));
    cfg.drives[0].shaker = Some(shaker);
    cfg.drives[0].moving_mass.armature_lb = 1.0;
    assert!(refused(cfg, &c).contains("past its rating"));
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
    assert!(refused(cfg, &c).contains("its ceiling is"));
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
    assert_eq!(*f.state(), FinderState::Done(Ending::Budget));
    assert!(f.bursts().last().unwrap().asked_db < 0.0);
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
    let c = jumps(20.0, 2.0);
    let cfg = c.config();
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
    let c = jumps(3.0, 1.6);
    let with = |early_db: f64| {
        let mut cfg = c.config();
        let m = cfg.protections.measured_limit.as_mut().unwrap();
        m.early_db = early_db;
        // Only the running spectrum may cut.
        m.cut_db = 100.0;
        m.hold_db = 100.0;
        let bursts = bursts_past_holds(&c, cfg);
        bursts[first_cut(&bursts)].time_s
    };
    let early = c.config().protections.measured_limit.unwrap().early_db;
    let (now, before) = (with(early), with(0.0));
    assert!(now < before, "{now} s against {before} s");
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
    // Up by 9 dB from the first entry level of the last burst on: within the reference
    // there, and over it at the level asked for.
    let c = jumps(2.8, 1.7);
    let mut f = c.finder(c.config());
    run(&mut f);
    let held = f
        .bursts()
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
    assert_eq!(h.format_minor, 1);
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

fn narrow() -> NarrowDips {
    NarrowDips {
        least_shift: 0.01,
        carried_share: 1.0,
        growth_cap_db: 12.0,
    }
}

/// The drive's power within 4 percent of the last level's resonances, all drives together.
fn at_resonances(f: &ModelFinder, b: &Burst, df: f64) -> f64 {
    let list = &f.levels().last().unwrap().response.resonances;
    list.iter()
        .flat_map(|r| {
            let line = |by: f64| (by * r.f_hz / df).round() as usize;
            line(0.96)..=line(1.04)
        })
        .map(|l| b.drive.trace(l))
        .sum()
}

#[test]
fn the_last_burst_puts_drive_back_at_the_resonances_under_the_limits() {
    let c = case(Family::PowerLaw);
    let mut cfg = c.config();
    let plain = {
        let mut f = c.finder(cfg.clone());
        run(&mut f);
        f
    };
    let is_last = |b: &&Burst| b.kind == BurstKind::NarrowDips;
    assert_eq!(plain.bursts().iter().filter(is_last).count(), 0);
    cfg.narrow_dips = Some(narrow());
    let mut f = c.finder(cfg);
    let rows = &f.plan().rows;
    assert_eq!(rows[rows.len() - 2].what, PlanPart::NarrowDips(0.0));
    run(&mut f);
    done(&f);
    let (last, before) = match f.bursts() {
        [.., before, last] => (last, before),
        _ => panic!("no bursts"),
    };
    assert_eq!(last.kind, BurstKind::NarrowDips);
    assert_eq!(last.outcome, BurstOutcome::Completed);
    assert_eq!(last.asked_db, before.asked_db);
    assert_eq!(f.levels().len(), plain.levels().len() + 1);
    // The structure softens, so no resonance is put above where it was found.
    assert!(!f.placed().is_empty());
    for p in f.placed() {
        assert!(p.to_hz < 1.002 * p.from_hz, "{p:?}");
        assert!((0.01..=0.04).contains(&p.shift), "{p:?}");
    }
    let df = c.grid.df();
    let (now, then) = (at_resonances(&f, last, df), at_resonances(&f, before, df));
    assert!(now > 1.15 * then, "{now} against {then}");
    assert!(!last.shaping.lines(Shaper::WidenedDips).is_empty());
    assert!(last.worst_expected.unwrap().over_db <= 0.0);
    let (m, _folder) = stored(&f, "narrow");
    let climb = m.header().climb.as_ref().unwrap();
    let kind = climb.bursts.last().unwrap().kind;
    assert_eq!(
        kind,
        hertzforge_article_model::header::ClimbBurstKind::NarrowDips
    );
}

#[test]
fn a_last_burst_that_is_cut_leaves_nothing_and_is_not_tried_again() {
    let mut c = jumps(3.0, f64::INFINITY);
    c.name = "last cut".into();
    let mut cfg = c.config();
    cfg.narrow_dips = Some(narrow());
    let f = changed_when(&c, cfg, |f| {
        f.bursts().len() == 6
            && f.playing_at()
                .is_some_and(|(db, frames)| db == 0.0 && frames >= 18)
    });
    done(&f);
    let last = f.bursts().last().unwrap();
    assert_eq!(f.bursts().len(), 7);
    assert_eq!(last.kind, BurstKind::NarrowDips);
    assert!(matches!(last.outcome, BurstOutcome::Cut { .. }));
    assert!(last.level.is_none(), "it is not in the model");
    assert_eq!(f.levels().len(), 7, "the survey and the six levels");
    assert!(f.closing().is_some());
}

#[test]
fn there_is_no_last_burst_after_an_abrupt_step() {
    let c = case(Family::BreakIn);
    let mut cfg = c.config();
    cfg.narrow_dips = Some(narrow());
    let mut f = c.finder(cfg);
    run(&mut f);
    while matches!(f.state(), FinderState::Held(_)) {
        f.continue_with("the joint has settled").unwrap();
        run(&mut f);
    }
    done(&f);
    let last = f.bursts().last().unwrap();
    assert_eq!((last.kind, last.asked_db), (BurstKind::Ladder, 0.0));
}

#[test]
fn the_budget_leaves_the_last_burst_out_and_the_climb_stays_complete() {
    let c = case(Family::Unchanged);
    let mut cfg = c.config();
    let mut f = c.finder(cfg.clone());
    run(&mut f);
    let spent = f.exposure_s();
    cfg.narrow_dips = Some(narrow());
    cfg.exposure_budget_s = Some(1.15 * spent);
    let mut f = c.finder(cfg);
    run(&mut f);
    done(&f);
    assert_eq!(f.bursts().len(), 6);
    assert!(f.notes().iter().any(|n| n.contains("exposure budget")));
}

#[test]
fn the_last_burst_needs_every_protection() {
    let c = case(Family::Unchanged);
    for off in 0..3 {
        let mut cfg = c.config();
        cfg.narrow_dips = Some(narrow());
        match off {
            0 => cfg.protections.measured_limit = None,
            1 => cfg.protections.widened_dips = None,
            _ => cfg.protections.neighbor_bound = None,
        }
        assert!(cfg.validate(&c.grid.loop_config(), &c.table()).is_err());
    }
}

/// A run on a structure whose first control reads `gain` of what it should, beside a
/// healthy limit gauge. Returns the run, what its steps ended with, and the largest
/// reading of each input and of the drive.
fn with_a_low_control(gain: f64) -> (ModelFinder, Result<(), FinderError>, Vec<f32>) {
    let c = Case::new(
        Recipe {
            limit_gauge: true,
            ..recipe(Family::Unchanged)
        },
        Grid::quick(),
    );
    let mut low = c.structure.clone();
    low.modes.iter_mut().for_each(|m| m.output_shape[0] *= gain);
    let backend = Changing::new(c.sim(&low), c.sim(&low), f64::INFINITY);
    let peaks = backend.peaks.clone();
    let mut f = c.finder_on(c.config(), Box::new(backend));
    let ended = f.run(|| 1.7e9).map(|_| ());
    let peaks = peaks.lock().unwrap().clone();
    (f, ended, peaks)
}

#[test]
fn the_survey_search_stops_for_a_limit_gauge_when_a_control_reads_low() {
    let (_, sound, normal) = with_a_low_control(1.0);
    assert!(sound.is_ok());
    let (f, ended, peaks) = with_a_low_control(0.001);
    let words = ended.expect_err("the search stops").to_string();
    assert!(words.contains("Control gauge 1"), "{words}");
    assert_eq!(*f.state(), FinderState::Done(Ending::Stopped));
    assert!(f.opening().is_empty(), "no survey is taken");
    // The whole of a sound run, its climb included, is the most it may read.
    assert!(peaks[1] < normal[1], "{peaks:?} against {normal:?}");
    assert!(peaks[2] < normal[2], "{peaks:?} against {normal:?}");
}

#[test]
fn a_control_that_does_not_answer_stops_the_survey_search_by_name() {
    let (f, ended, peaks) = with_a_low_control(0.0);
    let words = ended.expect_err("the search stops").to_string();
    assert!(words.contains("Control gauge 1 does not"), "{words}");
    assert!(f.opening().is_empty());
    let (_, _, normal) = with_a_low_control(1.0);
    assert!(peaks[1] < normal[1], "{peaks:?} against {normal:?}");
}
