//! The segment split, and how far a law run segmented is from the same law
//! run whole, for each of the three laws, on a simulated structure with
//! delay.
//!
//! # How the bound is taken
//!
//! The structure: 4 controls by 4 drives, six modes between 30 and 800 Hz
//! with 2 to 4 percent damping, a direct term, a transport delay of 2 ms on
//! every path and 8 ms on the path from drive 1 to control 0, played as a
//! linear convolution. The model is the structure itself on the design's
//! default grid (1 Hz at 8 192 Hz, 4 097 lines), every control trusted.
//! The record is 65 536 frames (8 s at 8 192 Hz) of band-limited random,
//! 20 to 1 000 Hz, with 2 048 frames of rest and a 512-frame fade at each
//! end; the laws correct from 20 to 2 000 Hz with their default parameters
//! (`paired` with control i on drive i), and `matrix` is run a second time
//! with truncation at a condition limit of 1 000, because at its default
//! Tikhonov floor it falls only about 5 percent per play on this lightly
//! damped structure and is far from settled after eight plays. The
//! segments are 8 192 frames (1 s, 15 segments).
//!
//! A law that is local in time is reproduced to rounding by the split
//! (`mimo_twr_segmented_call_is_exact_for_a_law_local_in_time`); what the
//! readings below measure is the inverse's impulse response running past a
//! segment's edges, which on this structure is longer than any segment tried
//! (up to 4 s).
//!
//! 1. **One call.** From the whole-record seed `D0` and the structure's
//!    response to it, the law's iterate is called once on the whole record
//!    and once per segment (joined). The reading is the rms over every drive
//!    and frame of the difference, over the rms of the whole-record call's
//!    change to the drive (`step`) and over the rms of its drive (`drive`).
//!    The seed is read the same way against the whole-record seed.
//! 2. **Eight plays.** The whole loop (seed and seven iterates whole) and
//!    the segmented loop (every call segmented) are run side by side on the
//!    structure; the reading is each control's rms error about the mean
//!    after the last play, in percent of its reference, for both, and the
//!    largest difference in percentage points.
//!
//! The test asserts bounds on reading 1 (seed and step, per law) and
//! reading 2 (percentage points, per law) at 8 192-frame segments and prints
//! the readings for 4 096 and 16 384 frames beside them.

mod common;

use common::*;
use hertzforge_mimo_twr_law_math::gradient::{GradientLaw, GradientParams};
use hertzforge_mimo_twr_law_math::inverse::Regularization;
use hertzforge_mimo_twr_law_math::matrix::{MatrixLaw, MatrixParams};
use hertzforge_mimo_twr_law_math::paired::{PairedLaw, PairedParams};
use hertzforge_mimo_twr_law_math::segment::{iterate_segmented, seed_segmented, SegmentPlan};
use hertzforge_mimo_twr_law_math::{Context, Model, RecordLaw, C64};

#[test]
fn mimo_twr_segment_windows_sum_to_one_and_pass_a_drive_through() {
    let mut rng = Rng::new(5);
    for (n, l) in [(16usize, 4usize), (1024, 256), (4096, 4096), (65536, 8192)] {
        let plan = SegmentPlan::new(n, l).unwrap();
        assert_eq!(plan.count(), if n == l { 1 } else { 2 * n / l - 1 });
        let mut sum = vec![0.0; n];
        for s in 0..plan.count() {
            for (i, w) in plan.window(s).iter().enumerate() {
                sum[plan.start(s) + i] += w;
            }
        }
        let worst = sum.iter().fold(0.0f64, |m, v| m.max((v - 1.0).abs()));
        assert!(worst < 1e-12, "{n} {l}: {worst}");
        assert_eq!(plan.start(plan.count() - 1) + l, n);
        let x: Vec<f64> = (0..3 * n).map(|_| rng.normal()).collect();
        let segs: Vec<Vec<f64>> = (0..plan.count())
            .map(|s| plan.split(&x, 3, s).unwrap())
            .collect();
        let back = plan.join(&segs, 3).unwrap();
        assert!(rms_diff(&x, &back) < 1e-14, "{n} {l}");
    }
}

#[test]
fn mimo_twr_segment_for_cap_gives_the_law_file_segment_at_the_weight_in_force() {
    // 24 controls, 8 limits, 12 drives against the law-file cap, each frame
    // weighing 2 x controls + limits + 2 x drives = 80: 32 768.
    let plan = SegmentPlan::for_cap(1 << 20, 2 * 24 + 8 + 2 * 12, 4_194_304).unwrap();
    assert_eq!(plan.segment_len, 32_768);
    assert_eq!(plan.count(), 63);
    // The function is arithmetic on its arguments: a weight of 56 halves the
    // frame's cost and doubles the segment.
    let plan = SegmentPlan::for_cap(1 << 20, 56, 4_194_304).unwrap();
    assert_eq!(plan.segment_len, 65_536);
    assert_eq!(plan.count(), 31);
    // A record under the cap is not split.
    let plan = SegmentPlan::for_cap(1 << 16, 12 + 2 * 6, 4_194_304).unwrap();
    assert_eq!(plan.count(), 1);
}

#[test]
fn mimo_twr_segmented_call_is_exact_for_a_law_local_in_time() {
    // A real matrix the same on every line, corrected over the whole band:
    // the law is a matrix applied frame by frame, so the split and the
    // cross-fade must reproduce the whole-record call to rounding.
    let (fs, nr) = (1024.0, 8192usize);
    let mut rng = Rng::new(91);
    let h: Vec<C64> = (0..9).map(|_| C64::new(rng.normal(), 0.0)).collect();
    let lines = 65;
    let model = Model {
        df_hz: fs / 128.0,
        lines,
        controls: 3,
        drives: 3,
        response: (0..lines).flat_map(|_| h.clone()).collect(),
        trusted: vec![true; 3 * lines],
    };
    let ctx = Context {
        fs_hz: fs,
        band_hz: (0.0, fs / 2.0),
        weights: vec![1.0; 3],
    };
    let law = MatrixLaw::new(&model, &ctx, MatrixParams::default()).unwrap();
    let reference = reference(92, 3, nr, fs, (5.0, 400.0), 64, 64);
    let d = law.seed(&reference).unwrap().drive;
    let y: Vec<f64> = reference.iter().map(|v| 0.9 * v).collect();
    for l in [256usize, 1024] {
        let plan = SegmentPlan::new(nr, l).unwrap();
        let ws = seed_segmented(&law, &plan, &reference).unwrap().drive;
        assert!(rms_diff(&ws, &d) / rms(&d) < 1e-10, "seed {l}");
        let whole = law.iterate(&reference, &y, &d).unwrap().drive;
        let seg = iterate_segmented(&law, &plan, &reference, &y, &d)
            .unwrap()
            .drive;
        assert!(rms_diff(&seg, &whole) / rms(&whole) < 1e-10, "iterate {l}");
    }
}

struct Bench {
    s: Structure,
    fs: f64,
    nr: usize,
    reference: Vec<f64>,
    laws: Vec<Box<dyn RecordLaw>>,
}

fn bench() -> Bench {
    let (fs, nr) = (8192.0, 65_536usize);
    let mut s = Structure::seeded(81, 4, 4, 6, 30.0, 800.0, 0.002);
    s.delay_s[1] = 0.008;
    let model = s.model(1.0, 4097);
    let ctx = Context {
        fs_hz: fs,
        band_hz: (20.0, 2000.0),
        weights: vec![1.0; 4],
    };
    let laws: Vec<Box<dyn RecordLaw>> = vec![
        Box::new(MatrixLaw::new(&model, &ctx, MatrixParams::default()).unwrap()),
        Box::new(
            MatrixLaw::new(
                &model,
                &ctx,
                MatrixParams {
                    regularization: Regularization::Truncate {
                        condition_limit: 1000.0,
                    },
                    ..MatrixParams::default()
                },
            )
            .unwrap(),
        ),
        Box::new(GradientLaw::new(&model, &ctx, GradientParams::default()).unwrap()),
        Box::new(
            PairedLaw::new(&model, &ctx, PairedParams::with_pairing(vec![0, 1, 2, 3])).unwrap(),
        ),
    ];
    let reference = reference(82, 4, nr, fs, (20.0, 1000.0), 2048, 512);
    Bench {
        s,
        fs,
        nr,
        reference,
        laws,
    }
}

/// Reading 1: (seed, step, drive) relative differences of one call.
fn one_call(b: &Bench, law: &dyn RecordLaw, plan: &SegmentPlan) -> (f64, f64, f64) {
    let seed_whole = law.seed(&b.reference).unwrap().drive;
    let seed_seg = seed_segmented(law, plan, &b.reference).unwrap().drive;
    let y = b.s.respond(b.fs, &seed_whole, b.nr);
    let whole = law.iterate(&b.reference, &y, &seed_whole).unwrap().drive;
    let seg = iterate_segmented(law, plan, &b.reference, &y, &seed_whole)
        .unwrap()
        .drive;
    let diff = rms_diff(&seg, &whole);
    (
        rms_diff(&seed_seg, &seed_whole) / rms(&seed_whole),
        diff / rms_diff(&whole, &seed_whole),
        diff / rms(&whole),
    )
}

/// Reading 2: each control's error after `plays` plays, whole and
/// segmented.
fn loops(b: &Bench, law: &dyn RecordLaw, plan: &SegmentPlan, plays: usize) -> (Vec<f64>, Vec<f64>) {
    let mut dw = law.seed(&b.reference).unwrap().drive;
    let mut ds = seed_segmented(law, plan, &b.reference).unwrap().drive;
    for _ in 1..plays {
        let yw = b.s.respond(b.fs, &dw, b.nr);
        dw = law.iterate(&b.reference, &yw, &dw).unwrap().drive;
        let ys = b.s.respond(b.fs, &ds, b.nr);
        ds = iterate_segmented(law, plan, &b.reference, &ys, &ds)
            .unwrap()
            .drive;
    }
    (
        error_pct(&b.reference, &b.s.respond(b.fs, &dw, b.nr), 4),
        error_pct(&b.reference, &b.s.respond(b.fs, &ds, b.nr), 4),
    )
}

#[test]
fn mimo_twr_segmented_call_stays_within_its_bound_of_the_whole_record_call() {
    let b = bench();
    // (law, seed bound, step bound, percentage-point bound after eight plays)
    // Measured at 8 192-frame segments on 2026-11-29 (seed, step, points):
    // matrix 2.418e-2, 2.160e-2, 0.0096; gradient 1.779e-2, 2.603e-2, 0.0066;
    // matrix with truncation at a condition limit of 1 000: 1.166e-1, 5.798e-1,
    // 0.3613 (its step is the small step of a nearly settled loop, so only
    // the seed and the points are bounded); paired 2.414e-2, 8.103e-2, 2.35
    // (paired diverges on this coupled structure, its error near 400
    // percent, so its points are of a growing error). The bounds keep a
    // margin over those for platform differences.
    let bounds = [
        ("matrix", 0.03, 0.03, 0.02),
        ("matrix", 0.15, f64::INFINITY, 0.5),
        ("gradient", 0.03, 0.035, 0.02),
        ("paired", 0.03, 0.10, 5.0),
    ];
    for (law, bound) in b.laws.iter().zip(bounds) {
        assert_eq!(law.id(), bound.0);
        for l in [4096usize, 16_384, 8192] {
            let plan = SegmentPlan::new(b.nr, l).unwrap();
            let (seed, step, drive) = one_call(&b, law.as_ref(), &plan);
            let (ew, es) = loops(&b, law.as_ref(), &plan, 8);
            let pp = ew
                .iter()
                .zip(&es)
                .fold(0.0f64, |m, (a, c)| m.max((a - c).abs()));
            eprintln!(
                "{} segments of {l}: one call seed {seed:.3e} step {step:.3e} drive {drive:.3e}; \
                 eight plays whole {ew:.3?} segmented {es:.3?}, largest difference {pp:.4} \
                 points",
                law.id()
            );
            if l == 8192 {
                assert!(seed <= bound.1, "{} seed {seed}", law.id());
                assert!(step <= bound.2, "{} step {step}", law.id());
                assert!(pp <= bound.3, "{} after eight plays {pp}", law.id());
            }
        }
    }
}
