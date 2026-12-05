//! A line whose matrix the shared decomposition did not take on the first
//! try: the regular 24 x 12 model of the laws crate's largest setup, taken
//! at 1317.75 Hz (and 14.875 Hz) by the law's own interpolation. The matrix
//! is finite and well scaled (entries 0.2 to 1 in magnitude, condition about
//! 3.2), and seven of its twelve singular values are equal (0.8 sqrt 2 to
//! the last few bits). Its singular values are checked against a one-sided
//! Jacobi written here, a route that shares nothing with the law's.

use hertzforge_mimo_twr_law_math::gradient::{GradientLaw, GradientParams};
use hertzforge_mimo_twr_law_math::inverse::singular_values;
use hertzforge_mimo_twr_law_math::matrix::{MatrixLaw, MatrixParams};
use hertzforge_mimo_twr_law_math::model::{Model, ModelGrid};
use hertzforge_mimo_twr_law_math::predict::predict;
use hertzforge_mimo_twr_law_math::spectrum::channels_rfft;
use hertzforge_mimo_twr_law_math::{Context, RecordLaw, C64};
use hertzforge_sdm::linalg::svd;
use hertzforge_sdm::MatrixStack;

const N: usize = 24;
const M: usize = 12;
const LINES: usize = 8193;
const FS: f64 = 8192.0;

/// The regular model's element (control `i`, drive `j`) at `f` Hz.
fn elem(f: f64, i: usize, j: usize) -> C64 {
    let near = if i % M == j { 1.0 } else { 0.2 };
    let ph = -2.0 * std::f64::consts::PI * f * 1e-3 * (1 + (i + j) % 5) as f64;
    C64::from_polar(near, ph)
}

/// The regular model on its 0.5 Hz grid, every control trusted.
fn regular_model() -> Model {
    let df = FS / (2 * (LINES - 1)) as f64;
    let mut response = Vec::with_capacity(LINES * N * M);
    for k in 0..LINES {
        for i in 0..N {
            for j in 0..M {
                response.push(elem(k as f64 * df, i, j));
            }
        }
    }
    Model {
        df_hz: df,
        lines: LINES,
        controls: N,
        drives: M,
        response,
        trusted: vec![true; N * LINES],
    }
}

/// The singular values of `a` (`rows x cols`, row-major, `rows >= cols`),
/// descending, by one-sided Jacobi: column pairs are rotated until every
/// pair is orthogonal to `tol`, then the singular values are the column
/// norms.
fn jacobi_singular_values(a: &[C64], rows: usize, cols: usize) -> Vec<f64> {
    let mut c: Vec<Vec<C64>> = (0..cols)
        .map(|j| (0..rows).map(|i| a[i * cols + j]).collect())
        .collect();
    let tol = 1e-15;
    for _sweep in 0..60 {
        let mut rotated = false;
        for p in 0..cols {
            for q in p + 1..cols {
                let alpha: f64 = c[p].iter().map(|z| z.norm_sqr()).sum();
                let beta: f64 = c[q].iter().map(|z| z.norm_sqr()).sum();
                let gamma: C64 = c[p].iter().zip(&c[q]).map(|(x, y)| x.conj() * y).sum();
                let g = gamma.norm();
                if g <= tol * (alpha * beta).sqrt() || g == 0.0 {
                    continue;
                }
                rotated = true;
                // Turn column q so the inner product is real, then a real
                // rotation that zeroes it.
                let phase = gamma / g;
                let zeta = (beta - alpha) / (2.0 * g);
                let t = zeta.signum() / (zeta.abs() + (1.0 + zeta * zeta).sqrt());
                let cs = 1.0 / (1.0 + t * t).sqrt();
                let sn = cs * t;
                for i in 0..rows {
                    let x = c[p][i];
                    let y = c[q][i] * phase.conj();
                    c[p][i] = x * cs - y * sn;
                    c[q][i] = (x * sn + y * cs) * phase;
                }
            }
        }
        if !rotated {
            break;
        }
    }
    let mut s: Vec<f64> = c
        .iter()
        .map(|col| col.iter().map(|z| z.norm_sqr()).sum::<f64>().sqrt())
        .collect();
    s.sort_by(|x, y| y.total_cmp(x));
    s
}

/// The largest difference between two lists of singular values, relative to
/// the largest.
fn worst_relative(a: &[f64], b: &[f64]) -> f64 {
    let scale = a[0].max(b[0]);
    a.iter()
        .zip(b)
        .map(|(x, y)| (x - y).abs() / scale)
        .fold(0.0, f64::max)
}

#[test]
fn mimo_twr_svd_the_regular_model_decomposes_at_1317_75_and_14_875_hz() {
    let grid = ModelGrid::new(&regular_model()).unwrap();
    for f in [1317.75, 14.875] {
        let mut h = vec![C64::new(0.0, 0.0); N * M];
        grid.response_at(f, &mut h);
        let mags: Vec<f64> = h.iter().map(|z| z.norm()).collect();
        let largest = mags.iter().copied().fold(0.0, f64::max);
        let smallest = mags.iter().copied().fold(f64::INFINITY, f64::min);
        let independent = jacobi_singular_values(&h, N, M);
        println!(
            "{f} Hz: entries {smallest:e} to {largest:e} in magnitude, all finite: {}",
            h.iter().all(|z| z.re.is_finite() && z.im.is_finite())
        );
        println!("{f} Hz: one-sided Jacobi singular values {independent:?}");
        let s = singular_values(&h, N, M, &[1.0; N])
            .unwrap_or_else(|r| panic!("{f} Hz: the law's singular values: {r}"));
        let worst = worst_relative(&s, &independent);
        println!(
            "{f} Hz: the law's singular values {s:?}; worst difference {worst:e} of the largest"
        );
        assert!(worst <= 1e-13, "{f} Hz: {worst:e}");
        // Which try the law's values came from: the shared routine on the
        // matrix itself when it converges there, else on the matrix halved.
        let direct = svd(&MatrixStack::from_vec(1, N, M, h.clone()).unwrap());
        let half: Vec<C64> = h.iter().map(|v| v * 0.5).collect();
        let halved = svd(&MatrixStack::from_vec(1, N, M, half).unwrap());
        match direct {
            Ok(d) => {
                println!("{f} Hz: the shared routine converged on the first try");
                assert_eq!(s, d.s);
            }
            Err(e) => {
                println!("{f} Hz: the first try: {e}; the values are the halved matrix's, doubled");
                let doubled: Vec<f64> = halved.unwrap().s.iter().map(|x| x * 2.0).collect();
                assert_eq!(s, doubled);
            }
        }
    }
}

#[test]
fn mimo_twr_svd_matrix_seeds_the_regular_model_through_1317_75_hz() {
    let model = regular_model();
    let ctx = Context {
        fs_hz: FS,
        band_hz: (1310.0, 1320.0),
        weights: vec![1.0; N],
    };
    let law = MatrixLaw::new(&model, &ctx, MatrixParams::default()).unwrap();
    // 32 768 frames: 0.25 Hz lines, so 1317.75 Hz is a record line.
    let len = 32_768;
    let reference: Vec<f64> = (0..N * len)
        .map(|x| {
            let (c, k) = (x / len, x % len);
            (2.0 * std::f64::consts::PI * (1317.75 + c as f64 * 0.25) * k as f64 / FS).sin()
        })
        .collect();
    let step = law
        .seed(&reference)
        .unwrap_or_else(|r| panic!("the seed: {r}"));
    // 1310 to 1320 Hz on 0.25 Hz lines: 41 lines, all corrected.
    assert_eq!(step.corrected_lines, 41);
    assert!(step.drive.iter().all(|x| x.is_finite()));
}

/// A 4 x 2 model on a 1 Hz grid whose matrix is zero on grid lines 10 to 12
/// and has an entry whose magnitude overflows on grid line 20 (finite, so
/// the model is accepted, but its interpolated matrix is not finite there,
/// and not on grid line 19 either: its weight of 0 on line 20's infinite
/// magnitude gives 0 x inf).
fn holed_model() -> Model {
    let (lines, n, m) = (65, 4, 2);
    let mut response = Vec::with_capacity(lines * n * m);
    for k in 0..lines {
        for i in 0..n {
            for j in 0..m {
                let v = if (10..=12).contains(&k) {
                    C64::new(0.0, 0.0)
                } else if k == 20 && i == 0 && j == 0 {
                    C64::new(1.5e308, 1.5e308)
                } else {
                    let near = if i % m == j { 1.0 } else { 0.3 };
                    C64::from_polar(near, -0.05 * k as f64 * (1 + i + j) as f64)
                };
                response.push(v);
            }
        }
    }
    Model {
        df_hz: 1.0,
        lines,
        controls: n,
        drives: m,
        response,
        trusted: vec![true; n * lines],
    }
}

fn record(channels: usize, len: usize, amp: f64, seed: u64) -> Vec<f64> {
    let mut x = seed;
    (0..channels * len)
        .map(|_| {
            x = x
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            amp * (((x >> 11) as f64 / (1u64 << 53) as f64) - 0.5)
        })
        .collect()
}

/// `matrix` and `gradient` on the holed model: the five record lines whose
/// matrix gives no inverse (three zero, two not finite) are not corrected,
/// keep the drive in force, and are counted; the call does not fail.
#[test]
fn mimo_twr_svd_a_line_with_no_inverse_is_held_and_counted_not_a_failed_call() {
    let model = holed_model();
    let (n, m, len, fs) = (4, 2, 128, 128.0);
    let ctx = Context {
        fs_hz: fs,
        band_hz: (5.0, 40.0),
        weights: vec![1.0; n],
    };
    let laws: Vec<(&str, Box<dyn RecordLaw>)> = vec![
        (
            "matrix",
            Box::new(MatrixLaw::new(&model, &ctx, MatrixParams::default()).unwrap()),
        ),
        (
            "gradient",
            Box::new(GradientLaw::new(&model, &ctx, GradientParams::default()).unwrap()),
        ),
    ];
    let reference = record(n, len, 1.0, 1);
    let response = record(n, len, 0.9, 2);
    let drive = record(m, len, 1.0, 3);
    let held = [10usize, 11, 12, 19, 20];
    for (id, law) in laws {
        let seed = law
            .seed(&reference)
            .unwrap_or_else(|r| panic!("{id} seed: {r}"));
        // 5 to 40 Hz on 1 Hz lines: 36 lines, 5 of them dropped.
        assert_eq!((seed.corrected_lines, seed.dropped_lines), (31, 5), "{id}");
        let d0 = channels_rfft(&seed.drive, m, len).unwrap();
        let lines = len / 2 + 1;
        for k in held {
            for j in 0..m {
                assert!(d0[j * lines + k].norm() < 1e-12, "{id} seed line {k}");
            }
        }
        let step = law
            .iterate(&reference, &response, &drive)
            .unwrap_or_else(|r| panic!("{id} iterate: {r}"));
        assert_eq!((step.corrected_lines, step.dropped_lines), (31, 5), "{id}");
        assert!(step.peak_scale.iter().all(|p| *p == 1.0), "{id}");
        let before = channels_rfft(&drive, m, len).unwrap();
        let after = channels_rfft(&step.drive, m, len).unwrap();
        for k in held {
            for j in 0..m {
                let (a, b) = (after[j * lines + k], before[j * lines + k]);
                assert!((a - b).norm() <= 1e-12 * b.norm().max(1.0), "{id} line {k}");
            }
        }
        // The lines either side of the hole are corrected.
        assert!((after[9] - before[9]).norm() > 1e-6, "{id}");
    }
}

/// The prediction on the holed model: the five record lines the law drops
/// (three zero, two around the overflow) do not fail it. They are counted,
/// claim no reach, and their reference content is the untrusted share: with
/// every control trusted elsewhere, the share is exactly the reference's
/// content on those lines. The grid lines the decomposition cannot take have
/// an infinite condition number.
#[test]
fn mimo_twr_prediction_counts_a_dropped_line_as_untrusted() {
    let model = holed_model();
    let (n, len, fs) = (4, 128, 128.0);
    let ctx = Context {
        fs_hz: fs,
        band_hz: (5.0, 40.0),
        weights: vec![1.0; n],
    };
    let reference = record(n, len, 1.0, 1);
    let p = predict(&model, &ctx, MatrixParams::default(), &reference)
        .unwrap_or_else(|r| panic!("predict: {r}"));
    assert_eq!(p.dropped_lines, 5);
    let lines = len / 2 + 1;
    let r = channels_rfft(&reference, n, len).unwrap();
    let held = [10usize, 11, 12, 19, 20];
    for c in 0..n {
        let rc = &reference[c * len..(c + 1) * len];
        let mean = rc.iter().sum::<f64>() / len as f64;
        let base = (rc.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / len as f64).sqrt();
        let energy: f64 = held
            .iter()
            .map(|&k| 2.0 * r[c * lines + k].norm_sqr())
            .sum();
        let want = 100.0 * (energy / (len * len) as f64).sqrt() / base;
        assert!(want > 1.0, "control {c}: {want}");
        assert!(
            (p.not_judged_pct[c] - want).abs() <= 1e-9 * want,
            "control {c}: {} against {want}",
            p.not_judged_pct[c]
        );
        let y = channels_rfft(&p.reachable, n, len).unwrap();
        for &k in &held {
            assert!(y[c * lines + k].norm() < 1e-9, "control {c} line {k}");
        }
    }
    for k in [10usize, 11, 12, 20] {
        assert!(
            p.condition[k].is_infinite(),
            "grid line {k}: {}",
            p.condition[k]
        );
    }
    assert!(p.condition[9].is_finite());
}
