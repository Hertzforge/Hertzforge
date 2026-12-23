//! How often a limit's measured check trips when the level is not over the limit.
//!
//! The check compares one loop's own Welch estimate (`frames_per_loop` overlapped,
//! windowed frames, no memory from earlier loops) with the ceiling plus the abort margin.
//! That estimate scatters about the true level, so a line that sits exactly at its
//! ceiling, where the prediction holds it, reads past the margin in some loops.
//!
//! **The distribution.** Each frame's spectrum of a Gaussian signal is a complex normal
//! variate, and overlapped frames are correlated: two frames `k` steps apart have the
//! correlation (up to a phase, which does not change the result)
//!
//! `r_k = sum_n w(n) w(n + k S) / sum_n w(n)^2`
//!
//! for frames a step `S` apart through the window `w`. With `R` the `K` by `K` matrix of
//! them, the sum of the `K` squared magnitudes over the true level has the moment
//! generating function `1 / det(I - s R)`, and the average reads `M` dB over with the
//! chance
//!
//! `P = 1/(2 pi i) int exp(-s x) / (s det(I - s R)) ds`, `x = K 10^(M/10)`,
//!
//! along a path that crosses the real axis between 0 and the first pole. It is the same
//! for one channel and for a combination of channels, which is one Gaussian signal too.
//! The integral is taken numerically with no approximation of the distribution: a
//! chi-square of the same mean and variance reads low in the tail, and frames or a margin
//! chosen by it miss the chance they are chosen for. The tests check it against closed
//! forms and against the estimator on noise.
//!
//! Lines are combined as if independent. Neighbors through a Hann window are not, so
//! for the same chance per line, any of several trips a little less often than that.
//!
//! References: P. D. Welch, IEEE Transactions on Audio and Electroacoustics 15 (1967);
//! J. S. Bendat and A. G. Piersol, "Random Data: Analysis and Measurement Procedures",
//! 4th ed., Wiley (2010); L. N. Trefethen and J. A. C. Weideman, "The Exponentially
//! Convergent Trapezoidal Rule", SIAM Review 56 (2014), for the integral.

use crate::config::EstimationWindow;
use hertzforge_dsp::window;
use hertzforge_sdm::C64;

/// The scatter of one loop's estimate on this estimation's window and overlap.
#[derive(Debug, Clone)]
pub struct Scatter {
    /// `r_k` for `k = 1..`, up to the last lag at which two frames share samples.
    r: Vec<f64>,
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
        let r = (step..nfft)
            .step_by(step)
            .map(|lag| {
                let c: f64 = w[lag..].iter().zip(&w).map(|(a, b)| a * b).sum();
                c / s2
            })
            .collect();
        Scatter { r }
    }

    /// The chance that one line of one loop reads more than `margin_db` over a true
    /// level exactly at the ceiling.
    pub fn trip_chance(&self, frames: usize, margin_db: f64) -> f64 {
        let k = frames.max(1);
        let x = k as f64 * 10f64.powf(margin_db / 10.0);
        if x.is_nan() {
            return f64::NAN;
        }
        if x.is_infinite() {
            return 0.0;
        }
        let r = &self.r[..self.r.len().min(k - 1)];
        // The logarithm of the integrand. No eigenvalue of R is over the largest row
        // sum, so its first pole is not under one over that.
        let ln_f = |s: C64| -s * x - ln_det(s, r, k) - s.ln();
        let edge = 1.0 / (1.0 + 2.0 * r.iter().sum::<f64>());
        // The path crosses where the integrand is least on the real axis (it is convex
        // there), so nothing on the path is larger and nothing cancels.
        let (mut lo, mut hi) = (0.0, edge);
        for _ in 0..40 {
            let third = (hi - lo) / 3.0;
            let at = |c: f64| ln_f(C64::new(c, 0.0)).re;
            if at(lo + third) < at(hi - third) {
                hi -= third;
            } else {
                lo += third;
            }
        }
        let c = 0.5 * (lo + hi);
        let top = ln_f(C64::new(c, 0.0)).re;
        // It bends to the right as it leaves the axis, where exp(-s x) falls away, and
        // so gently that it passes no pole nearer than the crossing is.
        let bend = 1.0 / (3.0 * edge);
        let on_path = |u: f64| {
            let s = C64::new(c + bend * u * u, u);
            ((ln_f(s) - top).exp() * C64::new(2.0 * bend * u, 1.0)).im
        };
        // The trapezoidal rule, its step halved until the sum stands still.
        let sum = |h: f64| {
            let (mut total, mut n) = (0.5, 1.0);
            loop {
                let u = n * h;
                total += on_path(u);
                if x * bend * u * u > 40.0 {
                    return total * h;
                }
                n += 1.0;
            }
        };
        let mut h = c / 4.0;
        let mut last = sum(h);
        for _ in 0..12 {
            h *= 0.5;
            let next = sum(h);
            let done = (next - last).abs() <= 1e-10 * next.abs();
            last = next;
            if done {
                break;
            }
        }
        (top.exp() * last / std::f64::consts::PI).clamp(0.0, 1.0)
    }
}

/// `ln det(I - s R)` (some branch of it), `R` the `k` by `k` symmetric matrix with ones
/// on its diagonal and `r[j - 1]` at `j` places off it: the pivots of its `L D L^T`.
fn ln_det(s: C64, r: &[f64], k: usize) -> C64 {
    let b = r.len();
    let one = C64::new(1.0, 0.0);
    // Row `i` of `L` at `i * b`, the element `j` places left of the diagonal at `j - 1`.
    let mut l = vec![C64::new(0.0, 0.0); k * b];
    let mut d = vec![one; k];
    let mut v = vec![C64::new(0.0, 0.0); b];
    let mut out = C64::new(0.0, 0.0);
    for i in 0..k {
        let first = i.saturating_sub(b);
        let mut pivot = one - s;
        for j in first..i {
            let mut a = -s * r[i - j - 1];
            for m in first..j {
                a -= v[i - m - 1] * l[j * b + (j - m - 1)];
            }
            v[i - j - 1] = a;
            let e = a / d[j];
            l[i * b + (i - j - 1)] = e;
            pivot -= a * e;
        }
        d[i] = pivot;
        out += pivot.ln();
    }
    out
}

/// The chance that any of `n` independent trials of chance `p` happens.
pub fn any_of(p: f64, n: u32) -> f64 {
    -(f64::from(n) * (-p).ln_1p()).exp_m1()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::estimate::SdmEstimator;

    /// Frames that do not overlap are independent: `e^-x sum_{k<K} x^k / k!`.
    #[test]
    fn frames_without_overlap_give_the_closed_form() {
        let s = Scatter::new(2048, 0.0, EstimationWindow::Hann);
        for frames in [1usize, 2, 8, 64, 1024] {
            for margin in [0.1f64, 1.0, 3.0, 6.0, 12.0] {
                let x = frames as f64 * 10f64.powf(margin / 10.0);
                let (mut ln_term, mut want) = (-x, (-x).exp());
                for k in 1..frames {
                    ln_term += (x / k as f64).ln();
                    want += ln_term.exp();
                }
                let got = s.trip_chance(frames, margin);
                assert!(
                    (got - want).abs() <= 1e-9 * want + 1e-300,
                    "{frames} {margin}: {got:e} {want:e}"
                );
            }
        }
    }

    /// Two overlapped frames: eigenvalues `1 + r` and `1 - r`, two exponentials.
    #[test]
    fn two_overlapped_frames_give_the_closed_form() {
        for (kind, overlap, r) in [
            (EstimationWindow::Hann, 0.5, 1.0 / 6.0),
            (EstimationWindow::Rectangular, 0.75, 0.75),
        ] {
            let s = Scatter::new(2048, overlap, kind);
            for margin in [0.1f64, 3.0, 10.0] {
                let x = 2.0 * 10f64.powf(margin / 10.0);
                let (a, b): (f64, f64) = (1.0 + r, 1.0 - r);
                let want = (a * (-x / a).exp() - b * (-x / b).exp()) / (a - b);
                let got = s.trip_chance(2, margin);
                assert!(
                    (got / want - 1.0).abs() < 1e-9,
                    "{r} {margin}: {got} {want}"
                );
            }
        }
        let s = Scatter::new(2048, 0.5, EstimationWindow::Hann);
        assert!(s.trip_chance(8, f64::NAN).is_nan());
        assert_eq!(s.trip_chance(8, 1e5), 0.0);
    }

    /// The chances worked out apart from this code, from the eigenvalues of the
    /// half-overlapped Hann frames' correlation, to the four digits they were stated in.
    #[test]
    fn the_chance_is_that_of_the_exact_distribution() {
        let s = Scatter::new(2048, 0.5, EstimationWindow::Hann);
        for (frames, margin, want) in [
            (8, 3.0, 1.205e-2),
            (16, 3.0, 9.844e-4),
            (64, 3.0, 7.462e-10),
            (8, 6.0, 4.110e-7),
            (16, 6.0, 3.387e-12),
        ] {
            let got = s.trip_chance(frames, margin);
            assert!(
                (got / want - 1.0).abs() < 6e-4,
                "{frames} {margin}: {got:.4e} {want:.4e}"
            );
        }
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
    fn the_chance_is_what_the_estimator_does_on_noise() {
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
                     {p:.3e} worked out; any of 21 {any:.4} seen, {bound:.4} worked out"
                );
                // Neighboring lines move together, so their count scatters by more than
                // independent ones would: four times that.
                let slack = 4.0 * (3.0 * p / lines).sqrt();
                assert!((seen - p).abs() < slack, "{frames} {m}: {seen} {p}");
                let slack = 4.0 * (bound / loops as f64).sqrt();
                assert!(any < bound + slack, "{frames} {m}: {any} {bound}");
                assert!(any > bound * 0.6 - slack, "{frames} {m}: {any} {bound}");
            }
        }
    }
}
