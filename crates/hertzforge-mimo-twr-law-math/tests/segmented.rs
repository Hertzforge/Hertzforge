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
use hertzforge_mimo_twr_law_math::segment::{
    iterate_segmented, keep_band, seed_segmented, SegmentPlan,
};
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
    // The joined drive carries nothing at DC, whatever the band's lower
    // edge: the split reproduces the whole-record call on every other line,
    // and DC is zero.
    let kept = |x: &[f64]| keep_band(x, 3, nr, fs, ctx.band_hz).unwrap();
    let dc = |x: &[f64]| {
        x.chunks(nr)
            .map(|c| c.iter().sum::<f64>().abs() / nr as f64)
            .fold(0.0f64, f64::max)
    };
    for l in [256usize, 1024] {
        let plan = SegmentPlan::new(nr, l).unwrap();
        let ws = seed_segmented(&law, &ctx, &plan, &reference).unwrap().drive;
        assert!(rms_diff(&ws, &kept(&d)) / rms(&d) < 1e-10, "seed {l}");
        assert!(dc(&ws) / rms(&d) < 1e-12, "seed {l}: DC");
        let whole = law.iterate(&reference, &y, &d).unwrap().drive;
        let seg = iterate_segmented(&law, &ctx, &plan, &reference, &y, &d)
            .unwrap()
            .drive;
        assert!(
            rms_diff(&seg, &kept(&whole)) / rms(&whole) < 1e-10,
            "iterate {l}"
        );
        assert!(dc(&seg) / rms(&whole) < 1e-12, "iterate {l}: DC");
    }
}

struct Bench {
    s: Structure,
    ctx: Context,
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
        ctx,
        fs,
        nr,
        reference,
        laws,
    }
}

/// Reading 1: (seed, step, drive) relative differences of one call.
fn one_call(b: &Bench, law: &dyn RecordLaw, plan: &SegmentPlan) -> (f64, f64, f64) {
    let seed_whole = law.seed(&b.reference).unwrap().drive;
    let seed_seg = seed_segmented(law, &b.ctx, plan, &b.reference)
        .unwrap()
        .drive;
    let y = b.s.respond(b.fs, &seed_whole, b.nr);
    let whole = law.iterate(&b.reference, &y, &seed_whole).unwrap().drive;
    let seg = iterate_segmented(law, &b.ctx, plan, &b.reference, &y, &seed_whole)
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
    let mut ds = seed_segmented(law, &b.ctx, plan, &b.reference)
        .unwrap()
        .drive;
    for _ in 1..plays {
        let yw = b.s.respond(b.fs, &dw, b.nr);
        dw = law.iterate(&b.reference, &yw, &dw).unwrap().drive;
        let ys = b.s.respond(b.fs, &ds, b.nr);
        ds = iterate_segmented(law, &b.ctx, plan, &b.reference, &ys, &ds)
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
    // percent, so its points are of a growing error). With the join keeping
    // the band (2026-12-02): matrix 2.291e-2, 1.968e-2, 0.0112; gradient
    // 1.753e-2, 2.571e-2, 0.0072; truncated matrix 1.166e-1, 5.553e-1,
    // 0.2374; paired 2.331e-2, 7.998e-2, 2.4158. The bounds keep a margin
    // over those for platform differences.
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

/// `x` (`channels x n`) split into its part on the band's lines and its part
/// on every other line and DC.
fn by_band(x: &[f64], channels: usize, n: usize, fs: f64, band: (f64, f64)) -> [Vec<f64>; 2] {
    let inside = keep_band(x, channels, n, fs, band).unwrap();
    let outside = x.iter().zip(&inside).map(|(a, b)| a - b).collect();
    [inside, outside]
}

fn worst(x: &[f64]) -> f64 {
    x.iter().fold(0.0f64, |m, v| m.max(v.abs()))
}

/// The segments of one call joined by the plain cross-fade, as the join was
/// before it kept the band: read beside the join, for the record.
fn plain_join(
    law: &dyn RecordLaw,
    plan: &SegmentPlan,
    r: &[f64],
    played: Option<(&[f64], &[f64])>,
) -> Vec<f64> {
    let (n, m) = (law.controls(), law.drives());
    let segs: Vec<Vec<f64>> = (0..plan.count())
        .map(|s| {
            let rs = plan.split(r, n, s).unwrap();
            match played {
                None => law.seed(&rs).unwrap().drive,
                Some((y, d)) => {
                    let (ys, ds) = (plan.split(y, n, s).unwrap(), plan.split(d, m, s).unwrap());
                    law.iterate(&rs, &ys, &ds).unwrap().drive
                }
            }
        })
        .collect();
    plan.join(&segs, m).unwrap()
}

/// The segmented drive against the whole-record drive, each in percent of
/// the whole-record drive's rms: off the band (rms); in the band, its rms,
/// its worst sample away from the record's first and last half-segment, and
/// its worst sample anywhere.
fn seam(b: &Bench, plan: &SegmentPlan, seg: &[f64], whole: &[f64]) -> [f64; 4] {
    let d: Vec<f64> = seg.iter().zip(whole).map(|(a, c)| a - c).collect();
    let [inside, outside] = by_band(&d, 4, b.nr, b.fs, b.ctx.band_hz);
    let (n, h) = (b.nr, plan.hop());
    let away = inside
        .chunks(n)
        .map(|c| worst(&c[h..n - h]))
        .fold(0.0f64, f64::max);
    let r = rms(whole);
    [
        100.0 * rms(&outside) / r,
        100.0 * rms(&inside) / r,
        100.0 * away / r,
        100.0 * worst(&inside) / r,
    ]
}

/// A segmented call's drive differs from the whole-record call's only in the
/// band, for the seed and for one iterate, for each law, at 8 192-frame
/// segments. Off the band (and at DC) the difference is rounding, since both
/// carry nothing there; the plain cross-fade, printed beside, left 0.07 to
/// 0.8 percent of the drive's rms there. In the band it is held to a stated
/// bound on its rms and on its worst sample away from the record's first and
/// last half-segment. At those two ends the segmented drive carries each
/// outer segment's own wrap where the whole-record drive carries the
/// record's (the outer halves are not cross-faded); the worst sample there
/// is printed (60 to 260 percent of the drive's rms on this bench) and not
/// bounded here: the ends are read against the unsplit drive's in the
/// engine's evidence.
#[test]
fn mimo_twr_a_segmented_drive_differs_from_the_whole_record_drive_only_in_the_band() {
    let b = bench();
    let plan = SegmentPlan::new(b.nr, 8192).unwrap();
    // (law, rms bound, bound on the worst sample away from the ends), in
    // percent of the whole-record drive's rms, over the seed and the
    // iterate. Measured on 2026-12-02 (seed / iterate): matrix rms 2.29 /
    // 0.52, worst 1.95 / 0.41; matrix with truncation rms 11.7 / 0.33, worst
    // 51.5 / 0.82 (its seed's inverse rings longest); gradient rms 1.75 /
    // 0.45, worst 0.50 / 0.08; paired rms 2.33 / 2.64, worst 2.75 / 15.0.
    // The bounds keep a margin over those for platform differences.
    let bounds = [
        ("matrix", 3.0, 3.0),
        ("matrix", 15.0, 75.0),
        ("gradient", 3.0, 1.0),
        ("paired", 4.0, 22.0),
    ];
    for (law, bound) in b.laws.iter().zip(bounds) {
        let law = law.as_ref();
        assert_eq!(law.id(), bound.0);
        let seed_whole = law.seed(&b.reference).unwrap().drive;
        let y = b.s.respond(b.fs, &seed_whole, b.nr);
        let whole = law.iterate(&b.reference, &y, &seed_whole).unwrap().drive;
        let seed_seg = seed_segmented(law, &b.ctx, &plan, &b.reference)
            .unwrap()
            .drive;
        let seg = iterate_segmented(law, &b.ctx, &plan, &b.reference, &y, &seed_whole)
            .unwrap()
            .drive;
        let plain_seed = plain_join(law, &plan, &b.reference, None);
        let plain = plain_join(law, &plan, &b.reference, Some((&y, &seed_whole)));
        for (call, s, w, p) in [
            ("seed", &seed_seg, &seed_whole, &plain_seed),
            ("iterate", &seg, &whole, &plain),
        ] {
            let [off, rms_in, away, ends] = seam(&b, &plan, s, w);
            let [p_off, p_rms_in, p_away, p_ends] = seam(&b, &plan, p, w);
            eprintln!(
                "{} {call}: off the band {off:.3e} %; in the band rms {rms_in:.3e} %, worst \
                 away from the ends {away:.3e} %, worst {ends:.3e} %. The plain join: off the \
                 band {p_off:.3e} %; in the band rms {p_rms_in:.3e} %, worst away from the ends \
                 {p_away:.3e} %, worst {p_ends:.3e} %",
                law.id()
            );
            assert!(off <= 1e-10, "{} {call}: off the band {off:e} %", law.id());
            assert!(rms_in <= bound.1, "{} {call}: rms {rms_in} %", law.id());
            assert!(away <= bound.2, "{} {call}: worst {away} %", law.id());
        }
    }
}
