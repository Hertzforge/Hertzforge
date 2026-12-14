//! The conventions the law math carries: the sign of the transform with an
//! off-diagonal delay, the interpolation, full level, the tall and wide
//! settled points, the gain limit, the mask and the clamps.

mod common;

use common::*;
use hertzforge_mimo_twr_law_math::clamp::GrowthLimits;
use hertzforge_mimo_twr_law_math::gradient::{GradientLaw, GradientParams};
use hertzforge_mimo_twr_law_math::inverse::{line_inverse, mat_vec, Regularization};
use hertzforge_mimo_twr_law_math::matrix::{MatrixLaw, MatrixParams};
use hertzforge_mimo_twr_law_math::model::ModelGrid;
use hertzforge_mimo_twr_law_math::paired::{PairedLaw, PairedParams};
use hertzforge_mimo_twr_law_math::predict::predict;
use hertzforge_mimo_twr_law_math::spectrum::{channels_irfft, channels_rfft, rfft};
use hertzforge_mimo_twr_law_math::{Context, Model, RecordLaw, C64};
use std::f64::consts::TAU;

fn ctx(fs_hz: f64, band: (f64, f64), n: usize) -> Context {
    Context {
        fs_hz,
        band_hz: band,
        weights: vec![1.0; n],
    }
}

fn exact() -> Regularization {
    Regularization::Truncate {
        condition_limit: 10_000.0,
    }
}

/// The 2 by 2 structure `[[1, 0.5 exp(-j w tau)], [0.3, 1]]` on a grid.
fn cross_delay_model(df: f64, lines: usize, tau: f64, sign: f64) -> Model {
    let mut response = Vec::new();
    for k in 0..lines {
        let w = TAU * k as f64 * df;
        response.extend([
            C64::new(1.0, 0.0),
            C64::from_polar(0.5, -sign * w * tau),
            C64::new(0.3, 0.0),
            C64::new(1.0, 0.0),
        ]);
    }
    Model {
        df_hz: df,
        lines,
        controls: 2,
        drives: 2,
        response,
        trusted: vec![true; 2 * lines],
    }
}

/// The same structure played in the time domain: a linear delay of `k`
/// frames on the path from drive 1 to control 0.
fn cross_delay_play(drive: &[f64], nr: usize, k: usize) -> Vec<f64> {
    let (d0, d1) = (&drive[..nr], &drive[nr..]);
    let mut y = vec![0.0; 2 * nr];
    for n in 0..nr {
        let late = if n >= k { d1[n - k] } else { 0.0 };
        y[n] = d0[n] + 0.5 * late;
        y[nr + n] = 0.3 * d0[n] + d1[n];
    }
    y
}

#[test]
fn mimo_twr_sign_delay_on_a_cross_path_comes_out_as_that_delay() {
    let (fs, nr, k) = (1024.0, 2048usize, 37usize);
    let tau = k as f64 / fs;
    // 1. The transform: a record delayed by k frames has the spectrum
    //    exp(-j 2 pi f tau) times the original's, so the cross path's response
    //    over drive comes out with the delay, not its negative.
    let mut rng = Rng::new(7);
    let d1: Vec<f64> = (0..nr).map(|_| rng.normal()).collect();
    let y0: Vec<f64> = (0..nr).map(|n| 0.5 * d1[(n + nr - k) % nr]).collect();
    let (sd, sy) = (rfft(&d1).unwrap(), rfft(&y0).unwrap());
    let mut worst = 0.0f64;
    for line in 1..nr / 2 {
        let f = line as f64 * fs / nr as f64;
        let h = sy[line] / sd[line];
        let want = C64::from_polar(0.5, -TAU * f * tau);
        worst = worst.max((h - want).norm());
    }
    assert!(worst < 1e-9, "cross path response off by {worst}");
    let h1 = sy[1] / sd[1];
    assert!(h1.im < 0.0, "a delay must lag: phase {}", h1.arg());

    // 2. The law: the first drive through a model carrying that delay, played
    //    through the time-domain structure, lands on the reference.
    let reference = reference(3, 2, nr, fs, (1.0, 500.0), 512, 64);
    let band = (0.0, fs / 2.0);
    let play = |model: &Model| {
        let law = MatrixLaw::new(
            model,
            &ctx(fs, band, 2),
            MatrixParams {
                regularization: exact(),
                ..MatrixParams::default()
            },
        )
        .unwrap();
        let d = law.seed(&reference).unwrap().drive;
        error_pct(&reference, &cross_delay_play(&d, nr, k), 2)
    };
    let right = play(&cross_delay_model(fs / 128.0, 65, tau, 1.0));
    let wrong = play(&cross_delay_model(fs / 128.0, 65, tau, -1.0));
    eprintln!("first drive error, delay as given {right:?}, delay negated {wrong:?}");
    assert!(right.iter().all(|e| *e < 1e-6), "{right:?}");
    assert!(wrong[0] > 5.0, "{wrong:?}");
}

#[test]
fn mimo_twr_interpolation_reproduces_a_known_delay() {
    // Delays of 1.1 and 3.7 ms on a coarse 8 Hz grid, read at every 1 Hz
    // record line from 0 to 4 kHz.
    let (df, lines, taus) = (8.0, 513, [0.0011, 0.0037, 0.0037, 0.0011]);
    let gains = [1.0, 0.5, 0.5, 1.0];
    let at = |f: f64| -> Vec<C64> {
        (0..4)
            .map(|e| C64::from_polar(gains[e], -TAU * f * taus[e]))
            .collect()
    };
    let mut response = Vec::new();
    for k in 0..lines {
        response.extend(at(k as f64 * df));
    }
    let model = Model {
        df_hz: df,
        lines,
        controls: 2,
        drives: 2,
        response: response.clone(),
        trusted: vec![true; 2 * lines],
    };
    let grid = ModelGrid::new(&model).unwrap();
    let mut h = vec![ZERO; 4];
    let (mut worst_polar, mut worst_linear) = (0.0f64, 0.0f64);
    for line in 0..=4096 {
        let f = line as f64;
        grid.response_at(f, &mut h);
        let want = at(f);
        let (lo, hi, t) = grid.bracket(f);
        for e in 0..4 {
            worst_polar = worst_polar.max((h[e] - want[e]).norm());
            let lin = response[lo * 4 + e] * (1.0 - t) + response[hi * 4 + e] * t;
            worst_linear = worst_linear.max((lin - want[e]).norm());
        }
    }
    eprintln!(
        "largest interpolation error over 4097 lines: magnitude and phase {worst_polar:.3e}, \
         linear complex {worst_linear:.3e}"
    );
    assert!(worst_polar < 1e-12, "{worst_polar}");
    // Linear complex interpolation loses magnitude on the chord: the test
    // shows the choice matters at this delay and spacing.
    assert!(worst_linear > 1e-3, "{worst_linear}");
}

#[test]
fn mimo_twr_full_level_the_seed_meets_the_reference_and_the_law_has_no_level() {
    let (fs, nr) = (1024.0, 1024usize);
    let s = Structure::seeded(21, 3, 3, 4, 40.0, 300.0, 0.002);
    let model = s.model(fs / 256.0, 129);
    let band = (20.0, 400.0);
    let reference = reference_in_band(22, 3, nr, fs, band);
    let law = MatrixLaw::new(
        &model,
        &ctx(fs, band, 3),
        MatrixParams {
            regularization: exact(),
            ..MatrixParams::default()
        },
    )
    .unwrap();
    let d0 = law.seed(&reference).unwrap().drive;
    let y0 = respond_as_model(&model, fs, &d0, nr, C64::new(1.0, 0.0));
    let e0 = error_pct(&reference, &y0, 3);
    assert!(e0.iter().all(|e| *e < 1e-8), "{e0:?}");
    // The law is homogeneous: the same records at any level give the same
    // drive at that level, so it applies no level-dependent rule of its own.
    let y = respond_as_model(&model, fs, &d0, nr, C64::from_polar(1.2, 0.3));
    let base = law.iterate(&reference, &y, &d0).unwrap().drive;
    for a in [0.25, 4.0] {
        let sc = |x: &[f64]| x.iter().map(|v| v * a).collect::<Vec<_>>();
        let got = law
            .iterate(&sc(&reference), &sc(&y), &sc(&d0))
            .unwrap()
            .drive;
        let rel = rms_diff(&got, &sc(&base)) / rms(&sc(&base));
        assert!(rel < 1e-12, "level {a}: {rel}");
    }
}

/// Parameters that reach the settled point in the plays a test can afford.
/// The settled point does not depend on the gain or the floor on a
/// structure equal to the model (the inverse's filter factors are all
/// positive); how fast a weak line gets there does, as `g s^2 / (s^2 +
/// mu^2)` per play.
fn settle() -> MatrixParams {
    MatrixParams {
        gain: 1.0,
        regularization: Regularization::Tikhonov { floor: 0.01 },
        ..MatrixParams::default()
    }
}

#[test]
fn mimo_twr_tall_settled_error_equals_unreachable_part() {
    let (fs, nr) = (1024.0, 1024usize);
    let s = Structure::seeded(31, 6, 3, 4, 40.0, 300.0, 0.002);
    let model = s.model(fs / 256.0, 129);
    let band = (20.0, 400.0);
    let c = ctx(fs, band, 6);
    let reference = reference(32, 6, nr, fs, band, 32, 32);
    let pred = predict(&model, &c, settle(), &reference).unwrap();
    let law = MatrixLaw::new(&model, &c, settle()).unwrap();
    let mut d = law.seed(&reference).unwrap().drive;
    let one = C64::new(1.0, 0.0);
    for _ in 0..200 {
        let y = respond_as_model(&model, fs, &d, nr, one);
        d = law.iterate(&reference, &y, &d).unwrap().drive;
    }
    let settled = error_pct(&reference, &respond_as_model(&model, fs, &d, nr, one), 6);
    eprintln!(
        "settled error {settled:?}\npredicted unreachable {:?}",
        pred.unreachable_pct
    );
    for (e, u) in settled.iter().zip(&pred.unreachable_pct) {
        assert!(*u > 10.0, "the case must leave a part out of reach: {u}");
        assert!((e - u).abs() < 0.01, "settled {e} against unreachable {u}");
    }
}

#[test]
fn mimo_twr_tall_weights_steer_the_least_squares() {
    // A control weighted far above the others is fitted nearly exactly by
    // the weighted least squares, and its part out of reach moves to the
    // others; with equal weights it is not.
    let (fs, nr) = (1024.0, 1024usize);
    let s = Structure::seeded(31, 6, 3, 4, 40.0, 300.0, 0.002);
    let model = s.model(fs / 256.0, 129);
    let band = (20.0, 400.0);
    let reference = reference_in_band(33, 6, nr, fs, band);
    let even = predict(&model, &ctx(fs, band, 6), settle(), &reference).unwrap();
    let mut c = ctx(fs, band, 6);
    c.weights[5] = 1e4;
    let steered = predict(&model, &c, settle(), &reference).unwrap();
    eprintln!(
        "equal weights {:?}\ncontrol 5 weighted 1e4 {:?}",
        even.unreachable_pct, steered.unreachable_pct
    );
    assert!(even.unreachable_pct[5] > 10.0, "{:?}", even.unreachable_pct);
    assert!(
        steered.unreachable_pct[5] < 0.1,
        "{:?}",
        steered.unreachable_pct
    );
    // The law settles there too.
    let law = MatrixLaw::new(&model, &c, settle()).unwrap();
    let mut d = law.seed(&reference).unwrap().drive;
    let one = C64::new(1.0, 0.0);
    for _ in 0..100 {
        let y = respond_as_model(&model, fs, &d, nr, one);
        d = law.iterate(&reference, &y, &d).unwrap().drive;
    }
    let settled = error_pct(&reference, &respond_as_model(&model, fs, &d, nr, one), 6);
    eprintln!("after 100 plays {settled:?}");
    assert!(settled[5] < 0.1, "{settled:?}");
}

#[test]
fn mimo_twr_wide_case_gives_the_least_norm_drive() {
    let (fs, nr) = (1024.0, 1024usize);
    let s = Structure::seeded(41, 3, 6, 4, 40.0, 300.0, 0.002);
    let model = s.model(fs / 256.0, 129);
    let band = (20.0, 400.0);
    let c = ctx(fs, band, 3);
    let reference = reference_in_band(42, 3, nr, fs, band);
    let law = MatrixLaw::new(&model, &c, settle()).unwrap();
    let mut d = law.seed(&reference).unwrap().drive;
    let one = C64::new(1.0, 0.0);
    for _ in 0..200 {
        let y = respond_as_model(&model, fs, &d, nr, one);
        d = law.iterate(&reference, &y, &d).unwrap().drive;
    }
    let e = error_pct(&reference, &respond_as_model(&model, fs, &d, nr, one), 3);
    assert!(e.iter().all(|v| *v < 0.01), "{e:?}");
    // The least-norm drive, line by line through the Moore-Penrose inverse.
    let grid = ModelGrid::new(&model).unwrap();
    let lines = nr / 2 + 1;
    let r = channels_rfft(&reference, 3, nr).unwrap();
    let mut dl = vec![ZERO; 6 * lines];
    let (mut h, mut rv, mut dv) = (vec![ZERO; 18], vec![ZERO; 3], vec![ZERO; 6]);
    let mp = Regularization::Truncate {
        condition_limit: f64::INFINITY,
    };
    for k in 0..lines {
        let f = k as f64 * fs / nr as f64;
        if f < band.0 || f > band.1 {
            continue;
        }
        grid.response_at(f, &mut h);
        for i in 0..3 {
            rv[i] = r[i * lines + k];
        }
        let inv = line_inverse(&h, 3, 6, &[1.0; 3], mp, 0.0).unwrap();
        mat_vec(&inv.z, 6, 3, &rv, &mut dv);
        for j in 0..6 {
            dl[j * lines + k] = dv[j];
        }
    }
    let least = channels_irfft(&dl, 6, nr).unwrap();
    let rel = rms_diff(&d, &least) / rms(&least);
    eprintln!("wide: error {e:?}, drive against least norm {rel:.3e}");
    assert!(rel < 1e-4, "{rel}");
}

/// Plays of `matrix` with an exact inverse on a structure that is the model
/// times `lambda` on every line; returns the error after the plays over the
/// first drive's error.
fn gain_run(lambda: C64, gain: f64, plays: usize) -> f64 {
    let (fs, nr) = (1024.0, 256usize);
    let s = Structure::seeded(51, 2, 2, 2, 60.0, 250.0, 0.001);
    let model = s.model(fs / 64.0, 33);
    let band = (20.0, 400.0);
    let reference = reference_in_band(52, 2, nr, fs, band);
    let law = MatrixLaw::new(
        &model,
        &ctx(fs, band, 2),
        MatrixParams {
            gain,
            regularization: exact(),
            start_scale_db: 0.0,
            limits: GrowthLimits {
                max_db_per_play: 9.0,
                max_peak_db_per_play: 12.0,
                floor_db: 40.0,
            },
        },
    )
    .unwrap();
    let mut d = law.seed(&reference).unwrap().drive;
    let err = |d: &[f64]| {
        let y = respond_as_model(&model, fs, d, nr, lambda);
        let r: Vec<f64> = reference.iter().zip(&y).map(|(a, b)| a - b).collect();
        (rms(&r), y)
    };
    let (e0, _) = err(&d);
    for _ in 0..plays {
        let (_, y) = err(&d);
        d = law.iterate(&reference, &y, &d).unwrap().drive;
    }
    err(&d).0 / e0
}

#[test]
fn mimo_twr_gain_limit_under_90_degrees_converges_under_the_bound_only() {
    // (phase, ratio, a gain under 2 cos(phase) / ratio, a gain over it)
    for (deg, rho, under, over) in [(60.0f64, 1.5, 0.6, 0.75), (30.0, 2.0, 0.8, 0.95)] {
        let bound = 2.0 * deg.to_radians().cos() / rho;
        assert!(under < bound && over > bound);
        let lambda = C64::from_polar(rho, deg.to_radians());
        let a = gain_run(lambda, under, 250);
        let b = gain_run(lambda, over, 60);
        eprintln!("phase {deg} ratio {rho} bound {bound:.3}: gain {under} -> {a:.2e}, gain {over} -> {b:.2e}");
        assert!(
            a < 1e-3,
            "gain {under} under the bound {bound} must converge: {a}"
        );
        assert!(b > 1.0, "gain {over} over the bound {bound} must not: {b}");
    }
}

#[test]
fn mimo_twr_gain_limit_at_or_over_90_degrees_no_gain_converges() {
    for deg in [90.0f64, 120.0] {
        let lambda = C64::from_polar(1.0, deg.to_radians());
        for gain in [0.05, 0.3, 1.0] {
            let r = gain_run(lambda, gain, 60);
            eprintln!("phase {deg}: gain {gain} -> {r:.3}");
            assert!(r > 1.0, "phase {deg} gain {gain}: {r}");
        }
    }
}

#[test]
fn mimo_twr_mask_untrusted_control_and_out_of_band_lines_are_held() {
    let (fs, nr) = (1024.0, 512usize);
    let s = Structure::seeded(61, 2, 2, 2, 60.0, 250.0, 0.001);
    let mut model = s.model(fs / 64.0, 33);
    // Control 0 untrusted everywhere.
    model.trusted[..33].fill(false);
    let band = (50.0, 300.0);
    let reference = reference_in_band(62, 2, nr, fs, (20.0, 400.0));
    let mut rng = Rng::new(63);
    let drive: Vec<f64> = (0..2 * nr).map(|_| rng.normal()).collect();
    let y = s.respond(fs, &drive, nr);
    let mut y_other = y.clone();
    for v in &mut y_other[..nr] {
        *v += rng.normal();
    }
    let laws: Vec<Box<dyn RecordLaw>> = vec![
        Box::new(MatrixLaw::new(&model, &ctx(fs, band, 2), MatrixParams::default()).unwrap()),
        Box::new(GradientLaw::new(&model, &ctx(fs, band, 2), GradientParams::default()).unwrap()),
        Box::new(
            PairedLaw::new(
                &model,
                &ctx(fs, band, 2),
                PairedParams::with_pairing(vec![0, 1]),
            )
            .unwrap(),
        ),
    ];
    let d_old = channels_rfft(&drive, 2, nr).unwrap();
    let lines = nr / 2 + 1;
    for law in &laws {
        let a = law.iterate(&reference, &y, &drive).unwrap();
        let b = law.iterate(&reference, &y_other, &drive).unwrap();
        // The untrusted control's response does not move the drive.
        assert!(rms_diff(&a.drive, &b.drive) < 1e-12, "{}", law.id());
        assert!(a.corrected_lines > 0, "{}", law.id());
        // Lines outside the band keep the drive in force.
        let d_new = channels_rfft(&a.drive, 2, nr).unwrap();
        for k in 0..lines {
            let f = k as f64 * fs / nr as f64;
            if f < band.0 || f > band.1 {
                for j in 0..2 {
                    let dd = (d_new[j * lines + k] - d_old[j * lines + k]).norm();
                    assert!(dd < 1e-9, "{} line {k}: {dd}", law.id());
                }
            }
        }
    }
}

#[test]
fn mimo_twr_growth_clamp_per_line_and_on_the_peak() {
    let (fs, nr) = (1024.0, 512usize);
    let s = Structure::seeded(71, 2, 2, 2, 60.0, 250.0, 0.001);
    let model = s.model(fs / 64.0, 33);
    let band = (20.0, 400.0);
    let reference = reference_in_band(72, 2, nr, fs, band);
    let one = C64::new(1.0, 0.0);
    let limits = GrowthLimits {
        max_db_per_play: 3.0,
        max_peak_db_per_play: 2.0,
        floor_db: 40.0,
    };
    let law = MatrixLaw::new(
        &model,
        &ctx(fs, band, 2),
        MatrixParams {
            gain: 1.0,
            limits,
            ..MatrixParams::default()
        },
    )
    .unwrap();
    // A drive in force far too small: the law wants a large step.
    let d0: Vec<f64> = law
        .seed(&reference)
        .unwrap()
        .drive
        .iter()
        .map(|v| v * 0.01)
        .collect();
    let y = respond_as_model(&model, fs, &d0, nr, one);
    let st = law.iterate(&reference, &y, &d0).unwrap();
    assert!(st.clamped_lines > 0);
    let lines = nr / 2 + 1;
    let (a, b) = (
        channels_rfft(&d0, 2, nr).unwrap(),
        channels_rfft(&st.drive, 2, nr).unwrap(),
    );
    // Every line grew by at most the per-line limit (the peak clamp only
    // scales the step down further).
    let largest = (0..lines)
        .map(|k| (a[k].norm_sqr() + a[lines + k].norm_sqr()).sqrt())
        .fold(0.0f64, f64::max);
    let base = largest * 10f64.powf(-40.0 / 20.0);
    for k in 0..lines {
        let old = (a[k].norm_sqr() + a[lines + k].norm_sqr()).sqrt();
        let new = (b[k].norm_sqr() + b[lines + k].norm_sqr()).sqrt();
        assert!(new <= old.max(base) * 10f64.powf(3.0 / 20.0) * (1.0 + 1e-9) + 1e-12);
    }
    // Each drive's peak grew by at most the peak limit.
    for j in 0..2 {
        let p0 = peak(&d0[j * nr..(j + 1) * nr]);
        let p1 = peak(&st.drive[j * nr..(j + 1) * nr]);
        assert!(
            p1 <= p0 * 10f64.powf(2.0 / 20.0) * (1.0 + 1e-9),
            "{p0} {p1}"
        );
        assert!(st.peak_scale[j] < 1.0);
    }
    // Shrinking is always allowed: an overshoot is corrected without a clamp.
    let d_big: Vec<f64> = law
        .seed(&reference)
        .unwrap()
        .drive
        .iter()
        .map(|v| v * 3.0)
        .collect();
    let y = respond_as_model(&model, fs, &d_big, nr, one);
    let st = law.iterate(&reference, &y, &d_big).unwrap();
    assert_eq!(st.clamped_lines, 0);
    assert!(st.peak_scale.iter().all(|v| *v == 1.0));
    assert!(rms(&st.drive) < rms(&d_big));
}

fn peak(x: &[f64]) -> f64 {
    x.iter().fold(0.0f64, |m, v| m.max(v.abs()))
}

#[test]
fn mimo_twr_an_untrusted_control_reaches_the_model_s_response_held_to_its_reference() {
    // Control 0 of a tall 6x3 untrusted on grid lines 20 to 40 (80 to 160
    // Hz) while the other five are trusted there, and every control
    // untrusted on grid lines 60 to 70 (240 to 280 Hz). Where the law drives
    // (the five trusted), control 0's reachable reference is the model's
    // response to the drive the trusted controls ask for, its magnitude held
    // to its reference's own; where no control is trusted it is zero. The
    // untrusted share is the reference's own content on control 0's
    // untrusted lines in either case.
    let (fs, nr) = (1024.0, 1024usize);
    let s = Structure::seeded(31, 6, 3, 4, 40.0, 300.0, 0.002);
    let mut model = s.model(fs / 256.0, 129);
    model.trusted[20..=40].fill(false);
    for c in 0..6 {
        model.trusted[c * 129 + 60..=c * 129 + 70].fill(false);
    }
    let band = (20.0, 400.0);
    let reference = reference_in_band(34, 6, nr, fs, band);
    let pred = predict(&model, &ctx(fs, band, 6), settle(), &reference).unwrap();
    eprintln!(
        "unreachable on trusted lines {:?}\nuntrusted share {:?}\ntotal {:?}",
        pred.unreachable_pct, pred.not_judged_pct, pred.unreachable_total_pct
    );
    let lines = nr / 2 + 1;
    let r = channels_rfft(&reference, 6, nr).unwrap();
    let y = channels_rfft(&pred.reachable, 6, nr).unwrap();
    let u = channels_rfft(&pred.untrusted, 6, nr).unwrap();
    let grid = ModelGrid::new(&model).unwrap();
    let mut h = vec![C64::new(0.0, 0.0); 18];
    let w = [0.0, 1.0, 1.0, 1.0, 1.0, 1.0];
    let exact = Regularization::Truncate {
        condition_limit: f64::INFINITY,
    };
    let (mut driven, mut held, mut none) = (0, 0, 0);
    // The reference on control 0's untrusted lines, for its share.
    let mut on_untrusted = vec![C64::new(0.0, 0.0); lines];
    for k in 0..lines {
        let f = k as f64 * fs / nr as f64;
        let tol = |x: C64| 1e-9 * x.norm().max(1.0);
        let in_band = f >= band.0 && f <= band.1;
        if in_band && !grid.trusted_at(f, 0) {
            on_untrusted[k] = r[k];
        }
        if in_band && !grid.trusted_at(f, 0) && (1..6).all(|c| grid.trusted_at(f, c)) {
            grid.response_at(f, &mut h);
            let rv: Vec<C64> = (0..6).map(|c| r[c * lines + k]).collect();
            let inv = line_inverse(&h, 6, 3, &w, exact, 0.0).unwrap();
            let mut dv = vec![C64::new(0.0, 0.0); 3];
            let mut yv = vec![C64::new(0.0, 0.0); 6];
            mat_vec(&inv.z, 3, 6, &rv, &mut dv);
            mat_vec(&h, 6, 3, &dv, &mut yv);
            let want = if yv[0].norm() > r[k].norm() {
                held += 1;
                yv[0] * (r[k].norm() / yv[0].norm())
            } else {
                yv[0]
            };
            assert!(
                (y[k] - want).norm() <= tol(r[k]),
                "line {k}: {} against {want}",
                y[k]
            );
            assert!(y[k].norm() <= r[k].norm() * (1.0 + 1e-9), "line {k}");
            assert!((u[k] - (r[k] - y[k])).norm() <= tol(r[k]), "line {k}");
            if y[k].norm() > 1e-6 * r[k].norm() {
                driven += 1;
            }
        }
        if in_band && (0..6).all(|c| !grid.trusted_at(f, c)) {
            none += 1;
            for c in 0..6 {
                let i = c * lines + k;
                assert!(y[i].norm() <= tol(r[i]), "control {c} line {k}: {}", y[i]);
                assert!((u[i] - r[i]).norm() <= tol(r[i]), "control {c} line {k}");
            }
        }
    }
    eprintln!("{driven} lines driven for control 0, {held} held to its reference, {none} undriven");
    assert!(driven > 0 && none > 0);
    // The untrusted share is the reference's own content on those lines.
    let share = rms(&hertzforge_mimo_twr_law_math::spectrum::irfft(&on_untrusted, nr).unwrap());
    let want = 100.0 * share / rms(&reference[..nr]);
    assert!(
        (pred.not_judged_pct[0] - want).abs() <= 1e-9 * want.max(1.0),
        "{} against {want}",
        pred.not_judged_pct[0]
    );
    for c in 0..6 {
        // The three numbers: the total's square is the trusted part's and
        // that of the reference less the reachable reference on the
        // untrusted lines; the latter is at most twice the untrusted share.
        let (t, nj, all) = (
            pred.unreachable_pct[c],
            pred.not_judged_pct[c],
            pred.unreachable_total_pct[c],
        );
        let rr = rms(&reference[c * nr..(c + 1) * nr]);
        let uu = 100.0 * rms(&pred.untrusted[c * nr..(c + 1) * nr]) / rr;
        assert!(
            (all * all - (t * t + uu * uu)).abs() <= 1e-6 * all.max(1.0).powi(2),
            "control {c}: {t} and {uu} against {all}"
        );
        assert!(uu <= 2.0 * nj + 1e-9, "control {c}: {uu} against {nj}");
        assert!(nj > 1.0, "control {c}: {nj}");
        let ry = rms(&pred.reachable[c * nr..(c + 1) * nr]);
        assert!(
            ry <= 2.0 * rr,
            "control {c}: reachable rms {ry} against {rr}"
        );
    }
}
