//! The growth clamps a law applies to its own step: per line, across the
//! drives, and on each drive's peak. Shrinking is always allowed.
//!
//! - **Per line.** A line's drive vector (one value per drive) may grow in
//!   norm by at most `max_db_per_play` over the drive in force. The new
//!   vector is scaled back along its own direction, so the balance between
//!   the drives the matrix asked for is kept. A line whose drive is tiny
//!   grows from a base `floor_db` under the drive's largest line, so a line
//!   the mask has just admitted is not held at zero.
//! - **On the peak.** Each drive's new record may have a peak at most
//!   `max_peak_db_per_play` over the peak of the drive in force; where it is
//!   over, the step on that drive (not the whole drive) is scaled back by the
//!   largest factor in (0, 1] that meets the cap.

use crate::refusal::{in_range, Refusal};
use crate::spectrum::peak;
use crate::C64;

/// The clamps' settings.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct GrowthLimits {
    /// Largest growth of a line's drive norm per play, dB (1 to 120).
    pub max_db_per_play: f64,
    /// Largest growth of a drive's peak per play, dB (1 to 120).
    pub max_peak_db_per_play: f64,
    /// How far under the drive's largest line a line may always grow to, dB.
    pub floor_db: f64,
}

impl Default for GrowthLimits {
    fn default() -> Self {
        GrowthLimits {
            max_db_per_play: 6.0,
            max_peak_db_per_play: 6.0,
            floor_db: 40.0,
        }
    }
}

impl GrowthLimits {
    /// Refuse a value outside its range.
    pub fn check(&self) -> Result<(), Refusal> {
        // Up to 120 dB, where the clamp no longer binds: the shipped `matrix`
        // declares that (the law SDK's `MATRIX_GROWTH_LIMITS`, the values its
        // tuning study and screen ran with); this type's own default is 6 dB.
        in_range("max_db_per_play", self.max_db_per_play, 1.0, 120.0)?;
        in_range(
            "max_peak_db_per_play",
            self.max_peak_db_per_play,
            1.0,
            120.0,
        )?;
        in_range("floor_db", self.floor_db, 10.0, 120.0)
    }
}

fn norm(x: &[C64]) -> f64 {
    x.iter().map(|v| v.norm_sqr()).sum::<f64>().sqrt()
}

/// Clamp one line: `new` may not exceed `10^(max_db / 20) x max(|old|,
/// base)` in norm. Returns whether it was clamped.
pub fn clamp_line(old: &[C64], new: &mut [C64], max_db: f64, base: f64) -> bool {
    let cap = norm(old).max(base) * 10f64.powf(max_db / 20.0);
    let nn = norm(new);
    if nn > cap && nn > 0.0 {
        let s = cap / nn;
        for v in new.iter_mut() {
            *v *= s;
        }
        true
    } else {
        false
    }
}

/// Clamp one drive's peak: where `peak(new) > 10^(max_db / 20) x
/// peak(old)`, replace `new` by `old + s (new - old)` with the largest `s` in
/// (0, 1] that meets the cap (found by bisection; the peak is convex in
/// `s`). Returns `s` (1 when nothing was clamped). A drive in force whose
/// peak is zero is not clamped here; the controller bounds a first drive.
pub fn clamp_peak(old: &[f64], new: &mut [f64], max_db: f64) -> f64 {
    let p_old = peak(old);
    if p_old <= 0.0 {
        return 1.0;
    }
    let cap = p_old * 10f64.powf(max_db / 20.0);
    if peak(new) <= cap {
        return 1.0;
    }
    let at = |s: f64| {
        old.iter()
            .zip(new.iter())
            .fold(0.0f64, |m, (o, n)| m.max((o + s * (n - o)).abs()))
    };
    let (mut lo, mut hi) = (0.0f64, 1.0f64);
    for _ in 0..40 {
        let mid = 0.5 * (lo + hi);
        if at(mid) <= cap {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    for (o, n) in old.iter().zip(new.iter_mut()) {
        *n = o + lo * (*n - o);
    }
    lo
}
