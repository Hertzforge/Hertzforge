//! `tempered` beside `matrix`: on its first play at a rung it is `matrix`,
//! and on the identified structure it stays near it; the identification's
//! coherence tempers the gain, to nothing at the trust floor; a band whose
//! error rose more than the step back over its best gets its best drive
//! back; the gain falls where a line's error grew; a new rung starts the
//! rule again; under a segmented call each segment keeps its own rule; it
//! refuses its parameters, a coherence of the wrong size and a setup it
//! could not hold; and on structures near and far from their identification
//! it is run beside `matrix` for eight plays and the errors printed.

mod common;

use common::*;
use hertzforge_mimo_twr_law_math::clamp::GrowthLimits;
use hertzforge_mimo_twr_law_math::followed::Span;
use hertzforge_mimo_twr_law_math::inverse::Regularization;
use hertzforge_mimo_twr_law_math::matrix::{MatrixLaw, MatrixParams};
use hertzforge_mimo_twr_law_math::segment::SegmentPlan;
use hertzforge_mimo_twr_law_math::spectrum::channels_rfft;
use hertzforge_mimo_twr_law_math::tempered::{
    check_hold, held_bytes, TemperedLaw, TemperedParams, DEFAULT_TRUST_FLOOR, HOLD_BUDGET_BYTES,
};
use hertzforge_mimo_twr_law_math::{Context, Model, RecordLaw};

const FS: f64 = 2048.0;
const NR: usize = 16_384;
const BAND: (f64, f64) = (20.0, 900.0);
const LINES: usize = 1025;

fn ctx(n: usize) -> Context {
    Context {
        fs_hz: FS,
        band_hz: BAND,
        weights: vec![1.0; n],
    }
}

fn nominal() -> Structure {
    Structure::seeded(41, 4, 4, 6, 40.0, 700.0, 0.0)
}

/// Every mode `factor` times where it was identified.
fn moved(factor: f64) -> Structure {
    let mut s = nominal();
    for md in &mut s.modes {
        md.f_hz *= factor;
    }
    s
}

fn model() -> Model {
    nominal().model(1.0, LINES)
}

/// Growth limits wide enough that no clamp acts in these tests.
fn loose() -> GrowthLimits {
    GrowthLimits {
        max_db_per_play: 9.0,
        max_peak_db_per_play: 12.0,
        floor_db: 120.0,
    }
}

fn params(limits: GrowthLimits) -> TemperedParams {
    TemperedParams {
        limits,
        ..TemperedParams::default()
    }
}

fn matrix_params(p: TemperedParams) -> MatrixParams {
    MatrixParams {
        gain: p.gain,
        regularization: Regularization::Tikhonov { floor: p.floor },
        start_scale_db: p.start_scale_db,
        limits: p.limits,
    }
}

fn max_diff(a: &[f64], b: &[f64]) -> f64 {
    a.iter()
        .zip(b)
        .fold(0.0f64, |m, (x, y)| m.max((x - y).abs()))
}

fn peak(a: &[f64]) -> f64 {
    a.iter().fold(0.0f64, |m, x| m.max(x.abs()))
}

#[test]
fn mimo_twr_tempered_is_matrix_on_its_first_play_at_a_rung() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(5, 4, NR, FS, (30.0, 800.0), 256, 512);
    let p = TemperedParams::default();
    let matrix = MatrixLaw::new(&model, &ctx, matrix_params(p)).unwrap();
    let mut law = TemperedLaw::new(&model, &ctx, None, p).unwrap();
    let d0 = law.seed(&r, Span::WHOLE).unwrap();
    assert_eq!(d0, matrix.seed(&r).unwrap(), "the seed is matrix's");
    // The first play at a rung has nothing to compare with: it is matrix's
    // step, clamps included, on any structure.
    let y = moved(0.9).respond(FS, &d0.drive, NR);
    let t = law.iterate(&r, &y, &d0.drive, -6.0, Span::WHOLE).unwrap();
    let m = matrix.iterate(&r, &y, &d0.drive).unwrap();
    assert_eq!(t.rule.step_back_bands, 0);
    assert_eq!(t.rule.mean_gain, 0.25);
    assert_eq!(t.step, m, "the first play at a rung");
    // On the identified structure the error falls on most lines; the rule
    // acts only where a line's error is at the level the identification's
    // fit allows, so the drives stay near matrix's.
    let s = nominal();
    let (mut a, mut b) = (t.step.drive, m.drive);
    let mut worst = 0.0f64;
    let mut gains = Vec::new();
    let mut backs = Vec::new();
    for _ in 0..4 {
        let ya = s.respond(FS, &a, NR);
        let yb = s.respond(FS, &b, NR);
        let t = law.iterate(&r, &ya, &a, -6.0, Span::WHOLE).unwrap();
        let m = matrix.iterate(&r, &yb, &b).unwrap();
        gains.push(t.rule.mean_gain);
        backs.push(t.rule.step_back_bands);
        worst = worst.max(max_diff(&t.step.drive, &m.drive) / peak(&m.drive));
        a = t.step.drive;
        b = m.drive;
    }
    println!(
        "four more plays on the identified structure: mean gain {gains:?}; bands stepped \
         back {backs:?}; tempered against matrix {worst:e} of the drive's peak"
    );
    assert!(backs.iter().all(|b| *b == 0), "{backs:?}");
}

#[test]
fn mimo_twr_tempered_takes_no_step_where_the_coherence_is_at_the_trust_floor() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(6, 4, NR, FS, (30.0, 800.0), 256, 512);
    // Grid lines 100 to 199 Hz at the floor, 300 to 399 Hz half way to full.
    let mut coh = vec![0.99; 4 * LINES];
    for c in 0..4 {
        for k in 100..200 {
            coh[c * LINES + k] = 0.8;
        }
        for k in 300..400 {
            coh[c * LINES + k] = 0.875;
        }
    }
    let p = params(loose());
    let mut law = TemperedLaw::new(&model, &ctx, Some(&coh), p).unwrap();
    let matrix = MatrixLaw::new(&model, &ctx, matrix_params(p)).unwrap();
    let d0 = law.seed(&r, Span::WHOLE).unwrap().drive;
    let y = moved(0.97).respond(FS, &d0, NR);
    let t = law.iterate(&r, &y, &d0, -6.0, Span::WHOLE).unwrap();
    let m = matrix.iterate(&r, &y, &d0).unwrap();
    assert!(t.step.peak_scale.iter().all(|s| *s == 1.0));
    assert!(m.peak_scale.iter().all(|s| *s == 1.0));
    // Lines that start near nothing (outside the reference's band) are
    // clamped alike by both; none of them is in the bands compared here.
    assert_eq!(t.step.clamped_lines, m.clamped_lines);
    let (old, ours, theirs) = (
        channels_rfft(&d0, 4, NR).unwrap(),
        channels_rfft(&t.step.drive, 4, NR).unwrap(),
        channels_rfft(&m.drive, 4, NR).unwrap(),
    );
    let lines = NR / 2 + 1;
    let df = FS / NR as f64;
    let scale = old.iter().fold(0.0f64, |a, v| a.max(v.norm()));
    let (mut held, mut halved, mut full) = (0.0f64, 0.0f64, 0.0f64);
    for k in 0..lines {
        let f = k as f64 * df;
        for j in 0..4 {
            let i = j * lines + k;
            let (step, want) = (ours[i] - old[i], theirs[i] - old[i]);
            if (100.0..=198.5).contains(&f) {
                held = held.max(step.norm() / scale);
            } else if (300.0..=398.5).contains(&f) {
                halved = halved.max((step - want * 0.5).norm() / scale);
            } else if (500.0..=800.0).contains(&f) {
                full = full.max((step - want).norm() / scale);
            }
        }
    }
    println!(
        "relative to the drive's largest line: at the floor, the largest step {held:e}; at \
         half margin, {halved:e} from half of matrix's step; at full margin, {full:e} from it"
    );
    // Two transforms of the drive, there and back, differ in their last
    // bits; nothing else may.
    assert!(held < 1e-12, "{held:e}");
    assert!(halved < 1e-12, "{halved:e}");
    assert!(full < 1e-12, "{full:e}");
}

#[test]
fn mimo_twr_tempered_lowers_the_lines_under_the_setup_s_coherence_floor() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(6, 4, NR, FS, (30.0, 800.0), 256, 512);
    // Grid lines 100 to 199 Hz at 0.8, 300 to 399 Hz at 0.875, the rest 0.99.
    let mut coh = vec![0.99; 4 * LINES];
    for c in 0..4 {
        for k in 100..200 {
            coh[c * LINES + k] = 0.8;
        }
        for k in 300..400 {
            coh[c * LINES + k] = 0.875;
        }
    }
    let p = params(loose());
    let matrix = MatrixLaw::new(&model, &ctx, matrix_params(p)).unwrap();
    let lines = NR / 2 + 1;
    let df = FS / NR as f64;
    // For each group of lines (at 0.8, at 0.875, at 0.99): how far the step
    // is from its share of matrix's step at `floor`, and the largest step,
    // both relative to the drive's largest line.
    let run = |floor: Option<f64>| {
        let law = TemperedLaw::new(&model, &ctx, Some(&coh), p).unwrap();
        let mut law = match floor {
            Some(f) => law.with_trust_floor(f).unwrap(),
            None => law,
        };
        let d0 = law.seed(&r, Span::WHOLE).unwrap().drive;
        let y = moved(0.97).respond(FS, &d0, NR);
        let t = law.iterate(&r, &y, &d0, -6.0, Span::WHOLE).unwrap();
        let m = matrix.iterate(&r, &y, &d0).unwrap();
        let (old, ours, theirs) = (
            channels_rfft(&d0, 4, NR).unwrap(),
            channels_rfft(&t.step.drive, 4, NR).unwrap(),
            channels_rfft(&m.drive, 4, NR).unwrap(),
        );
        let scale = old.iter().fold(0.0f64, |a, v| a.max(v.norm()));
        let f0 = floor.unwrap_or(DEFAULT_TRUST_FLOOR);
        let share = |c: f64| ((c - f0) / (p.margin_full - f0)).clamp(0.0, 1.0);
        let (mut off, mut step_at) = ([0.0f64; 3], [0.0f64; 3]);
        for k in 0..lines {
            let f = k as f64 * df;
            let (g, c) = if (100.0..=198.5).contains(&f) {
                (0, 0.8)
            } else if (300.0..=398.5).contains(&f) {
                (1, 0.875)
            } else if (500.0..=800.0).contains(&f) {
                (2, 0.99)
            } else {
                continue;
            };
            for j in 0..4 {
                let i = j * lines + k;
                let (step, want) = (ours[i] - old[i], theirs[i] - old[i]);
                off[g] = off[g].max((step - want * share(c)).norm() / scale);
                step_at[g] = step_at[g].max(step.norm() / scale);
            }
        }
        println!("floor {floor:?}: off its share {off:?}, largest step {step_at:?}");
        assert!(off.iter().all(|o| *o < 1e-12), "{floor:?}: {off:?}");
        step_at
    };
    // Unstated, the floor is 0.8: the lines at 0.8 take no step, those at
    // 0.875 half of matrix's.
    let at = run(None);
    assert!(at[0] < 1e-12 && at[1] > 1e-6 && at[2] > 1e-6, "{at:?}");
    // At 0.875 the lines at 0.875 take none either.
    let at = run(Some(0.875));
    assert!(at[0] < 1e-12 && at[1] < 1e-12 && at[2] > 1e-6, "{at:?}");
    // At 0.7 the lines at 0.8 are stepped, by 0.4 of matrix's step.
    let at = run(Some(0.7));
    assert!(at[0] > 1e-6 && at[1] > 1e-6 && at[2] > 1e-6, "{at:?}");
    // A floor not under margin_full, or not a number of 0 or more, is
    // refused by name.
    for bad in [p.margin_full, 0.99, -0.1, f64::NAN] {
        let e = TemperedLaw::new(&model, &ctx, Some(&coh), p)
            .unwrap()
            .with_trust_floor(bad)
            .unwrap_err();
        assert_eq!(e.name(), "model", "{bad}");
    }
}

#[test]
fn mimo_twr_tempered_steps_a_band_back_to_the_drive_of_its_best_play() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(8, 4, NR, FS, (30.0, 800.0), 256, 512);
    let mut law = TemperedLaw::new(&model, &ctx, None, params(loose())).unwrap();
    let s = nominal();
    let d0 = law.seed(&r, Span::WHOLE).unwrap().drive;
    // Play 1: the seed; its error is every band's best.
    let y0 = s.respond(FS, &d0, NR);
    law.iterate(&r, &y0, &d0, 0.0, Span::WHOLE).unwrap();
    // Play 2: twice the seed, so every band's error is far over its best;
    // every band steps back to the seed's drive on its lines.
    let worse: Vec<f64> = d0.iter().map(|v| 2.0 * v).collect();
    let y1 = s.respond(FS, &worse, NR);
    let t = law.iterate(&r, &y1, &worse, 0.0, Span::WHOLE).unwrap();
    let (back, seed) = (
        channels_rfft(&t.step.drive, 4, NR).unwrap(),
        channels_rfft(&d0, 4, NR).unwrap(),
    );
    let lines = NR / 2 + 1;
    let df = FS / NR as f64;
    let scale = seed.iter().fold(0.0f64, |a, v| a.max(v.norm()));
    // Inside the reference's band the error doubled on every line: every
    // line there is the seed's again.
    let mut worst = 0.0f64;
    for k in 0..lines {
        let f = k as f64 * df;
        if !(30.0..=800.0).contains(&f) {
            continue;
        }
        for j in 0..4 {
            let i = j * lines + k;
            worst = worst.max((back[i] - seed[i]).norm() / scale);
        }
    }
    println!(
        "bands stepped back {}; the band's lines from the seed's {worst:e} of its largest",
        t.rule.step_back_bands
    );
    assert!(t.rule.step_back_bands >= 17, "{}", t.rule.step_back_bands);
    assert!(worst < 1e-12, "{worst:e}");
}

/// The structure is far from its identification (modes 15 percent lower),
/// so near its modes the model is more than 90 degrees out and the error
/// grows there whatever the gain.
#[test]
fn mimo_twr_tempered_lowers_the_gain_where_the_error_grew_and_starts_again_at_a_new_rung() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(7, 4, NR, FS, (30.0, 800.0), 256, 512);
    let s = moved(0.85);
    let mut law = TemperedLaw::new(&model, &ctx, None, TemperedParams::default()).unwrap();
    let mut d = law.seed(&r, Span::WHOLE).unwrap().drive;
    let mut gains = Vec::new();
    let mut backs = Vec::new();
    for _ in 0..6 {
        let y = s.respond(FS, &d, NR);
        let t = law.iterate(&r, &y, &d, -6.0, Span::WHOLE).unwrap();
        gains.push(t.rule.mean_gain);
        backs.push(t.rule.step_back_bands);
        d = t.step.drive;
    }
    println!("at -6 dB: mean gain {gains:?}; bands stepped back {backs:?}");
    assert_eq!(
        gains[0], 0.25,
        "nothing to compare on the first play at a rung"
    );
    assert_eq!(backs[0], 0);
    assert!(
        gains[1..].iter().any(|g| *g < 0.25),
        "some line's error grew"
    );
    assert!(backs.iter().any(|b| *b > 0), "some band stepped back");
    assert!(gains.iter().all(|g| *g > 0.0 && *g <= 0.25));
    // A new rung: the rule starts again.
    let y = s.respond(FS, &d, NR);
    let t = law.iterate(&r, &y, &d, 0.0, Span::WHOLE).unwrap();
    assert_eq!(t.rule.mean_gain, 0.25);
    assert_eq!(t.rule.step_back_bands, 0);
}

#[test]
fn mimo_twr_tempered_keeps_a_rule_per_segment() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(9, 4, NR, FS, (30.0, 800.0), 256, 512);
    let plan = SegmentPlan::new(NR, 4096).unwrap();
    let count = plan.count();
    let s = moved(0.85);
    // `every` is called for every segment of each play; `alone` only for
    // segment 2, with the same inputs. Segment 2's answers must be the same:
    // each segment's rule is its own.
    let mut every = TemperedLaw::new(&model, &ctx, None, TemperedParams::default()).unwrap();
    let mut alone = every.clone();
    let mut parts = Vec::new();
    for i in 0..count {
        let span = Span { index: i, count };
        parts.push(
            every
                .seed(&plan.split(&r, 4, i).unwrap(), span)
                .unwrap()
                .drive,
        );
    }
    let mut d = plan.join(&parts, 4).unwrap();
    let r2 = plan.split(&r, 4, 2).unwrap();
    let mut acted = false;
    for play in 0..5 {
        let y = s.respond(FS, &d, NR);
        let mut parts = Vec::new();
        for i in 0..count {
            let span = Span { index: i, count };
            let (rs, ys, ds) = (
                plan.split(&r, 4, i).unwrap(),
                plan.split(&y, 4, i).unwrap(),
                plan.split(&d, 4, i).unwrap(),
            );
            let t = every.iterate(&rs, &ys, &ds, -6.0, span).unwrap();
            if i == 2 {
                let a = alone.iterate(&r2, &ys, &ds, -6.0, span).unwrap();
                assert_eq!(a, t, "play {play}");
                acted |= t.rule.mean_gain < 0.25 || t.rule.step_back_bands > 0;
                println!("play {play}, segment 2 of {count}: {:?}", t.rule);
            }
            parts.push(t.step.drive);
        }
        d = plan.join(&parts, 4).unwrap();
    }
    assert!(acted, "the rule acted on segment 2");
}

#[test]
fn mimo_twr_tempered_refuses_its_parameters_a_wrong_coherence_and_a_setup_it_could_not_hold() {
    let (model, ctx) = (model(), ctx(4));
    let d = TemperedParams::default();
    for (p, name) in [
        (TemperedParams { gain: 1.5, ..d }, "gain"),
        (TemperedParams { floor: 0.001, ..d }, "floor"),
        (
            TemperedParams {
                margin_full: 0.8,
                ..d
            },
            "margin_full",
        ),
        (
            TemperedParams {
                step_back_db: 10.0,
                ..d
            },
            "step_back_db",
        ),
        (
            TemperedParams {
                start_scale_db: 3.0,
                ..d
            },
            "start_scale_db",
        ),
    ] {
        let e = TemperedLaw::new(&model, &ctx, None, p).unwrap_err();
        assert_eq!(e.name(), "parameter");
        assert!(e.to_string().contains(name), "{e}");
    }
    let short = vec![0.9; 4 * LINES - 1];
    let e = TemperedLaw::new(&model, &ctx, Some(&short), d).unwrap_err();
    assert_eq!(e.name(), "model");
    let mut bad = vec![0.9; 4 * LINES];
    bad[7] = 1.5;
    let e = TemperedLaw::new(&model, &ctx, Some(&bad), d).unwrap_err();
    assert_eq!(e.name(), "model");
    // The largest setup: 12 drives, a 0.5 Hz grid, the band 20 to 2000 Hz
    // at 8192 Hz, the whole record of 1 048 576 frames natively and 63
    // segments of 32 768 frames as a law file.
    let whole = held_bytes(12, 8193, 8192.0, (20.0, 2000.0), 1 << 20, 1);
    let split = held_bytes(12, 8193, 8192.0, (20.0, 2000.0), 1 << 15, 63);
    println!(
        "held at the largest setup: whole {:.1} MiB, 63 segments {:.1} MiB (budget {} MiB)",
        whole as f64 / (1 << 20) as f64,
        split as f64 / (1 << 20) as f64,
        HOLD_BUDGET_BYTES >> 20
    );
    assert!(check_hold(12, 8193, 8192.0, (20.0, 2000.0), 1 << 20, 1).is_ok());
    assert!(check_hold(12, 8193, 8192.0, (20.0, 2000.0), 1 << 15, 63).is_ok());
    let e = check_hold(12, 8193, 8192.0, (0.0, 4096.0), 1 << 21, 2).unwrap_err();
    assert_eq!(e.name(), "segment");
    assert!(e.to_string().contains("tempered"), "{e}");
}

/// One drive from the law: the seed with none, else from the play of a
/// response and a drive.
type Call<'a> = dyn FnMut(Option<(&[f64], &[f64])>) -> Vec<f64> + 'a;

/// The worst control's error after each of eight plays at full level,
/// percent.
fn eight_plays(law: &mut Call, s: &Structure, r: &[f64]) -> Vec<f64> {
    let mut d = law(None);
    let mut worst = Vec::new();
    for _ in 0..8 {
        let y = s.respond(FS, &d, NR);
        worst.push(error_pct(r, &y, 4).into_iter().fold(0.0, f64::max));
        d = law(Some((&y, &d)));
    }
    worst
}

#[test]
fn mimo_twr_tempered_beside_matrix_on_structures_near_and_far_from_identified() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(10, 4, NR, FS, (30.0, 800.0), 256, 512);
    let p = TemperedParams::default();
    for factor in [1.0, 0.98, 0.85] {
        let s = moved(factor);
        let matrix = MatrixLaw::new(&model, &ctx, matrix_params(p)).unwrap();
        let m_err = eight_plays(
            &mut |play| match play {
                None => matrix.seed(&r).unwrap().drive,
                Some((y, d)) => matrix.iterate(&r, y, d).unwrap().drive,
            },
            &s,
            &r,
        );
        let mut law = TemperedLaw::new(&model, &ctx, None, p).unwrap();
        let t_err = eight_plays(
            &mut |play| match play {
                None => law.seed(&r, Span::WHOLE).unwrap().drive,
                Some((y, d)) => law.iterate(&r, y, d, 0.0, Span::WHOLE).unwrap().step.drive,
            },
            &s,
            &r,
        );
        let f = |v: &[f64]| {
            v.iter()
                .map(|x| format!("{x:.2}"))
                .collect::<Vec<_>>()
                .join(" ")
        };
        println!(
            "modes at {factor} of identified, worst control's error per play, percent\n  \
             matrix   {}\n  tempered {}",
            f(&m_err),
            f(&t_err)
        );
        assert!(t_err.iter().all(|e| e.is_finite()));
    }
}
