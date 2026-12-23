//! How often a limit's measured check trips when the level is not over the limit.
//!
//! The check compares one loop's own Welch estimate (`frames_per_loop` overlapped,
//! windowed frames, no memory from earlier loops) with the ceiling plus the abort margin.
//! That estimate scatters about the true level, so a line that sits exactly at its
//! ceiling, where the prediction holds it, reads past the margin in some loops.
//!
//! **The distribution.** Each frame's spectrum of a Gaussian signal is a complex normal
//! variate, and overlapped frames are correlated. The average of their squared
//! magnitudes is taken as `G chi^2_nu / nu`, the chi-square with the same mean and
//! variance:
//!
//! `nu = 2 K / (1 + 2 sum_{k=1}^{K-1} (1 - k/K) rho_k)`,
//! `rho_k = (sum_n w(n) w(n + k S) / sum_n w(n)^2)^2`
//!
//! for `K` frames a step `S` apart through the window `w`. The chance of reading `M` dB
//! over is then `Q(nu/2, (nu/2) 10^(M/10))`, `Q` the regularized upper incomplete gamma
//! function. It is the same for one channel and for a combination of channels, which is
//! one Gaussian signal too. The tests check it against the estimator on noise.
//!
//! The approximation reads low far out in the tail: with half-overlapped Hann frames by
//! 3 % at 8 frames and 3 dB, 10 % at 16 frames and a quarter at 32, and by up to twice
//! or more where the chance is under one in a million.
//!
//! Lines are combined as if independent. Neighbors through a Hann window are not, so
//! for the same chance per line, any of several trips a little less often than that.
//!
//! References: P. D. Welch, IEEE Transactions on Audio and Electroacoustics 15 (1967);
//! J. S. Bendat and A. G. Piersol, "Random Data: Analysis and Measurement Procedures",
//! 4th ed., Wiley (2010); W. H. Press et al., "Numerical Recipes", 3rd ed., Cambridge
//! University Press (2007), section 6.2 (the series and the continued fraction of `Q`).

use crate::config::EstimationWindow;
use hertzforge_dsp::window;

/// The scatter of one loop's estimate on this estimation's window and overlap.
#[derive(Debug, Clone)]
pub struct Scatter {
    /// `rho_k` for `k = 1..`, up to the last lag at which two frames share samples.
    rho: Vec<f64>,
}

impl Scatter {
    /// `overlap` as [`crate::estimate::SdmEstimator::with_window`] takes it.
    pub fn new(nfft: usize, overlap: f64, kind: EstimationWindow) -> Self {
        let w = match kind {
            EstimationWindow::Hann => window::hann(nfft),
            EstimationWindow::Rectangular => vec![1.0; nfft],
        };
        let step = ((nfft as f64) * (1.0 - overlap.clamp(0.0, 0.95)))
            .round()
            .max(1.0) as usize;
        let s2: f64 = w.iter().map(|v| v * v).sum();
        let rho = (step..nfft)
            .step_by(step)
            .map(|lag| {
                let c: f64 = w[lag..].iter().zip(&w).map(|(a, b)| a * b).sum();
                (c / s2).powi(2)
            })
            .collect();
        Scatter { rho }
    }

    /// The degrees of freedom of an average of `frames` frames.
    pub fn dof(&self, frames: usize) -> f64 {
        let k = frames.max(1) as f64;
        let shared: f64 = self
            .rho
            .iter()
            .zip(1..frames.max(1))
            .map(|(r, lag)| (1.0 - lag as f64 / k) * r)
            .sum();
        2.0 * k / (1.0 + 2.0 * shared)
    }

    /// The chance that one line of one loop reads more than `margin_db` over a true
    /// level exactly at the ceiling.
    pub fn trip_chance(&self, frames: usize, margin_db: f64) -> f64 {
        let half = self.dof(frames) / 2.0;
        gamma_q(half, half * 10f64.powf(margin_db / 10.0))
    }
}

/// The chance that any of `n` independent trials of chance `p` happens.
pub fn any_of(p: f64, n: u32) -> f64 {
    -(f64::from(n) * (-p).ln_1p()).exp_m1()
}

/// `ln Gamma(x)`, `x > 0`: Stirling's series after the recurrence has carried the
/// argument to 10 or more, where its terms left out are under 1e-13.
fn ln_gamma(x: f64) -> f64 {
    let (mut x, mut shift) = (x, 0.0);
    while x < 10.0 {
        shift += x.ln();
        x += 1.0;
    }
    let y = 1.0 / (x * x);
    let series =
        (1.0 / 12.0 - y * (1.0 / 360.0 - y * (1.0 / 1260.0 - y * (1.0 / 1680.0 - y / 1188.0)))) / x;
    (x - 0.5) * x.ln() - x + 0.5 * (2.0 * std::f64::consts::PI).ln() + series - shift
}

/// The regularized upper incomplete gamma function `Q(a, x)`, `a > 0`.
fn gamma_q(a: f64, x: f64) -> f64 {
    const TERMS: usize = 10_000;
    if x.is_nan() || a.is_nan() || a <= 0.0 {
        return f64::NAN;
    }
    if x <= 0.0 {
        return 1.0;
    }
    if x.is_infinite() {
        return 0.0;
    }
    let front = (a * x.ln() - x - ln_gamma(a)).exp();
    if x < a + 1.0 {
        let (mut term, mut sum) = (1.0 / a, 1.0 / a);
        for n in 1..TERMS {
            term *= x / (a + n as f64);
            sum += term;
            if term < sum * 1e-16 {
                break;
            }
        }
        return (1.0 - front * sum).clamp(0.0, 1.0);
    }
    // The continued fraction, by the modified Lentz method.
    let tiny = 1e-300;
    let mut b = x + 1.0 - a;
    let mut c = 1.0 / tiny;
    let mut d = 1.0 / b;
    let mut h = d;
    for n in 1..TERMS {
        let k = n as f64;
        let an = -k * (k - a);
        b += 2.0;
        d = an * d + b;
        d = 1.0 / if d.abs() < tiny { tiny } else { d };
        c = b + an / c;
        c = if c.abs() < tiny { tiny } else { c };
        h *= d * c;
        if (d * c - 1.0).abs() < 1e-15 {
            break;
        }
    }
    (front * h).clamp(0.0, 1.0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::estimate::SdmEstimator;

    /// For a whole `a`, `Q(a, x) = e^-x sum_{k<a} x^k / k!`; for a half,
    /// `Q(1/2, x) = erfc(sqrt x)`.
    #[test]
    fn the_incomplete_gamma_function_is_its_closed_forms() {
        for a in [1u32, 2, 8, 16, 60] {
            for x in [0.1, 1.0, 7.5, 16.0, 40.0, 130.0] {
                let (mut term, mut sum) = (1.0f64, 1.0f64);
                for k in 1..a {
                    term *= x / f64::from(k);
                    sum += term;
                }
                let want = (-x).exp() * sum;
                let got = gamma_q(f64::from(a), x);
                assert!(
                    (got - want).abs() <= 1e-11 * want.max(1e-3),
                    "Q({a}, {x}): {got} {want}"
                );
            }
        }
        // erfc(1) and erfc(2).
        assert!((gamma_q(0.5, 1.0) - 0.157_299_207_050_285_13).abs() < 1e-12);
        assert!((gamma_q(0.5, 4.0) - 0.004_677_734_981_047_266).abs() < 1e-13);
    }

    #[test]
    fn the_degrees_of_freedom_of_half_overlapped_hann_frames() {
        let s = Scatter::new(2048, 0.5, EstimationWindow::Hann);
        // rho_1 = 1/36 for a Hann window at half overlap.
        for k in [1usize, 2, 8, 64] {
            let n = k as f64;
            let want = 2.0 * n / (1.0 + 2.0 * (1.0 - 1.0 / n) / 36.0);
            assert!((s.dof(k) - want).abs() < 1e-6, "{k}: {}", s.dof(k));
        }
        // No overlap: two for each frame.
        let s = Scatter::new(2048, 0.0, EstimationWindow::Hann);
        assert_eq!(s.dof(8), 16.0);
    }

    #[test]
    fn any_of_several_is_none_of_none() {
        assert_eq!(any_of(0.3, 1), 0.3);
        assert!((any_of(0.5, 3) - 0.875).abs() < 1e-15);
        assert!((any_of(1e-12, 1000) - 1e-9).abs() < 1e-17);
    }

    /// Gaussian noise of a known level through the estimator the loop uses: the share of
    /// lines reading past the margin, and of loops with any of 21 neighbors past it.
    /// 3 dB with 8, 16 and 64 frames, and 6 dB with 8, are the settings a limit held at
    /// its ceiling was seen to abort or not abort at.
    #[test]
    fn the_formula_is_what_the_estimator_does_on_noise() {
        const N: usize = 256;
        let noise = |seed: u64, len: usize| -> Vec<f64> {
            let mut s = seed;
            let mut unit = move || {
                s = s.wrapping_add(0x9E37_79B9_7F4A_7C15);
                let mut z = s;
                z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
                z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
                ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64
            };
            (0..len)
                .map(|_| {
                    let r = (-2.0 * (1.0 - unit()).ln()).sqrt();
                    r * (2.0 * std::f64::consts::PI * unit()).cos()
                })
                .collect()
        };
        // Unit variance at fs = 1: a one-sided density of 2. Lines 4 to 123.
        let (lo, hi, level) = (4usize, 124usize, 2.0);
        let hann = EstimationWindow::Hann;
        for (kind, overlap, frames, loops, margins) in [
            (hann, 0.5, 8usize, 6000u64, &[3.0, 6.0][..]),
            (hann, 0.5, 16, 6000, &[3.0]),
            (hann, 0.5, 64, 1000, &[1.5, 3.0]),
            (hann, 0.75, 16, 4000, &[3.0]),
            (EstimationWindow::Rectangular, 0.5, 8, 4000, &[3.0]),
        ] {
            let est = SdmEstimator::with_window(N, 1.0, overlap, kind, (lo, hi));
            let step = (N as f64 * (1.0 - overlap)) as usize;
            let len = N + (frames - 1) * step;
            let mut over = vec![(0u64, 0u64); margins.len()];
            for l in 0..loops {
                let x = noise(l * 1_000_003 + frames as u64, len);
                let e = est.estimate(&[&x], 1, &[&x]);
                assert_eq!(e.frames, frames);
                for (m, n) in margins.iter().zip(&mut over) {
                    let trip = level * 10f64.powf(m / 10.0);
                    n.0 += e.auto[lo..hi].iter().filter(|v| **v > trip).count() as u64;
                    n.1 += u64::from(e.auto[50..71].iter().any(|v| *v > trip));
                }
            }
            let s = Scatter::new(N, overlap, kind);
            for (m, n) in margins.iter().zip(over) {
                let lines = (loops * (hi - lo) as u64) as f64;
                let (seen, p) = (n.0 as f64 / lines, s.trip_chance(frames, *m));
                let (any, bound) = (n.1 as f64 / loops as f64, any_of(p, 21));
                eprintln!(
                    "{kind:?} {overlap} {frames} frames {m} dB: a line {seen:.3e} seen, \
                     {p:.3e} by the formula; any of 21 {any:.4} seen, {bound:.4} by it"
                );
                // Neighboring lines move together, so their count scatters by more than
                // independent ones would: four times that, and 15 % for the
                // approximation in the tail.
                let slack = 4.0 * (3.0 * p / lines).sqrt() + 0.15 * p;
                assert!((seen - p).abs() < slack, "{frames} {m}: {seen} {p}");
                let slack = 4.0 * (bound / loops as f64).sqrt();
                assert!(any < bound * 1.15 + slack, "{frames} {m}: {any} {bound}");
                assert!(any > bound * 0.6 - slack, "{frames} {m}: {any} {bound}");
            }
        }
    }
}
