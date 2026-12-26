//! The limit on the measured response at every line.
//!
//! A running spectrum is an average, and a short average of a random signal reads
//! far from its mean on some of its many lines. Two readings are therefore taken
//! after every frame length of drive.
//!
//! **The running spectrum itself.** With `n` averages a line's reading is the mean
//! times a chi-square variable of `2 n` degrees of freedom over `2 n`. The burst is
//! cut when any line at any control or limit gauge reads over its limit by more than
//! the value such a variable passes with the chance `false_cut`, shared over the
//! lines, the gauges and the looks of the burst. One frame must read about 12 dB
//! over, eight frames about 6 dB, thirty-two about 3 dB. It works from the first
//! frame, on a gross excess only.
//!
//! **The response to the drive's expected spectrum.** The drive is known exactly, so
//! the scatter it brings can be taken out: the response the frames give per unit of
//! drive, applied to the spectrum the drive was made from, with what the drive does
//! not explain added. It needs more frames than there are drives (twice as many and
//! four more here), and then reads within a decibel or so on lines that are coherent.
//! It cuts at a small fixed margin, and it can be moved up to the next level before
//! the drive goes there.
//!
//! Both are taken over the whole of a level and over its latest frames alone, one frame
//! length, two, four and so on, each with the margin its own frames need, so that an
//! excess that starts late is not hidden by the frames before it.
//!
//! No reading of a random signal acts before there is something to read, so an article
//! that changes at once can pass its limit by any amount for the length of a frame. What a
//! burst put on the article over the limit is therefore told as a [`Dose`] as well.

use crate::level::Measured;
use hertzforge_sdm::{HermitianStack, C64};

/// The number of independent averages `frames` half-overlapped Hann frames are worth.
pub fn averages(frames: usize) -> f64 {
    let n = frames as f64;
    if frames < 2 {
        n
    } else {
        n / (1.0 + 2.0 / 36.0 * (n - 1.0) / n)
    }
}

/// The standard normal deviate passed with the chance `p` (Abramowitz and Stegun
/// 26.2.23, within 0.0005).
fn normal_upper(p: f64) -> f64 {
    let t = (-2.0 * p.clamp(1e-300, 0.5).ln()).sqrt();
    t - (2.515517 + t * (0.802853 + t * 0.010328))
        / (1.0 + t * (1.432788 + t * (0.189269 + t * 0.001308)))
}

/// How far over its mean, as a ratio, the average of `frames` frames reads with the
/// chance `p` (the Wilson-Hilferty form of the chi-square quantile).
pub fn scatter_ratio(frames: usize, p: f64) -> f64 {
    scatter_of(averages(frames), p)
}

/// The same for a number of independent averages.
pub fn scatter_of(averages: f64, p: f64) -> f64 {
    if averages <= 0.0 {
        return f64::INFINITY;
    }
    let a = 1.0 / (9.0 * averages);
    (1.0 - a + normal_upper(p) * a.sqrt()).powi(3)
}

/// The exponents on the response's amplitude a dose is told for.
pub const DOSE_EXPONENTS: [f64; 2] = [4.0, 8.0];

/// What a burst put on its worst line over the full-level limit.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Dose {
    /// The longest any line was over its limit, seconds.
    pub over_s: f64,
    /// The most of any line, as seconds at the limit: the time over it, each part
    /// weighted by the amplitude over the limit to the power of [`DOSE_EXPONENTS`].
    pub equivalent_s: [f64; 2],
}

/// A dose summed over the parts of a burst, line by line.
#[derive(Debug, Clone, Default)]
pub struct DoseSum(Vec<[f64; 3]>);

impl DoseSum {
    /// Add `seconds` at the mean power `ratio(k)` of each of `lines` lines and gauges to
    /// its limit. `frames` averages scatter, and the mean of a power of a scattered
    /// reading is over that power of the mean: it is taken out, and a reading counts as
    /// over the limit only past what scatter passes with the chance `p` on a line. `None`
    /// takes the ratios as they are.
    pub fn add(
        &mut self,
        lines: usize,
        ratio: impl Fn(usize) -> f64,
        seconds: f64,
        frames: Option<(usize, f64)>,
    ) {
        self.0.resize(lines, [0.0; 3]);
        let least = frames.map_or(1.0, |(n, p)| scatter_ratio(n, p));
        let moment = |half: f64| {
            frames.map_or(1.0, |(n, _)| {
                let n = averages(n);
                (0..half as usize).map(|j| 1.0 + j as f64 / n).product()
            })
        };
        let moments = DOSE_EXPONENTS.map(|m| moment(0.5 * m));
        for (k, sum) in self.0.iter_mut().enumerate() {
            let r = ratio(k);
            if r > least {
                sum[0] += seconds;
                for ((s, m), by) in sum[1..].iter_mut().zip(DOSE_EXPONENTS).zip(moments) {
                    *s += seconds * r.powf(0.5 * m) / by;
                }
            }
        }
    }

    /// The most of any line, each figure by itself.
    pub fn worst(&self) -> Dose {
        let most = |k: usize| self.0.iter().map(|s| s[k]).fold(0.0, f64::max);
        Dose {
            over_s: most(0),
            equivalent_s: [most(1), most(2)],
        }
    }
}

/// The worst line of a reading against the limits.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WorstLine {
    /// Over the limit, dB. Under zero when every line is under it.
    pub over_db: f64,
    /// The gauge's place in the run's gauge order.
    pub gauge: usize,
    /// The line of the whole grid.
    pub line: usize,
}

/// The worst of the watched gauges over the band. `power` has `gauges` values per
/// line; `limit` has one per watched gauge. Both are over the whole grid.
pub fn worst_line(
    power: &[f64],
    gauges: usize,
    limit: &[f64],
    watched: usize,
    band: (usize, usize),
) -> WorstLine {
    let mut worst = WorstLine {
        over_db: f64::NEG_INFINITY,
        gauge: 0,
        line: band.0,
    };
    let mut most = 0.0;
    for line in band.0..band.1 {
        for gauge in 0..watched {
            let ratio = power[line * gauges + gauge] / limit[line * watched + gauge];
            // A reading that is not a number is taken as over everything.
            if ratio > most || ratio.is_nan() {
                most = if ratio.is_nan() { f64::INFINITY } else { ratio };
                worst = WorstLine {
                    over_db: 10.0 * most.log10(),
                    gauge,
                    line,
                };
            }
        }
    }
    worst
}

/// The response the frames of `m` say the drive spectrum `drive` gives at every
/// gauge, over the whole grid, with what the drive does not explain added in the
/// proportion the drives were played.
pub fn referred(m: &Measured, drive: &HermitianStack) -> Vec<f64> {
    let (gauges, d) = (m.gauges(), drive.n());
    let mut out = vec![0.0; drive.lines() * gauges];
    let mut row = vec![C64::new(0.0, 0.0); d];
    for line in m.band.0..m.band.1 {
        let played = m.est.g_dd.trace(line);
        let gain = if played > 0.0 {
            drive.trace(line) / played
        } else {
            0.0
        };
        for g in 0..gauges {
            m.driven_row(line, g, &mut row);
            let mut coherent = 0.0;
            for a in 0..d {
                for b in 0..d {
                    coherent += (row[a] * drive.get(line, a, b) * row[b].conj()).re;
                }
            }
            let rest = m.est.auto[line * gauges + g] * (1.0 - m.coherence(line, g));
            out[line * gauges + g] = coherent.max(0.0) + gain * rest.max(0.0);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_margin_is_the_chi_square_quantile_and_shrinks_with_averages() {
        // Exact upper quantiles over the degrees of freedom: for 2 degrees -ln(p), and
        // from tables for 20 (45.31 at 0.001) and 60 (99.61 at 0.001).
        for (frames, p, exact) in [(1usize, 1e-3f64, 6.908), (1, 1e-6, 13.816)] {
            let got = scatter_ratio(frames, p);
            assert!((got / exact - 1.0).abs() < 0.12, "{frames} {p}: {got}");
        }
        let at = |n: usize| 10.0 * scatter_ratio(n, 1e-6).log10();
        assert!(
            at(1) > 11.0 && at(8) < 7.0 && at(32) < 3.5,
            "{} {} {}",
            at(1),
            at(8),
            at(32)
        );
        assert!((1..64).all(|n| at(n) > at(n + 1)));
    }

    #[test]
    fn a_dose_is_the_time_over_the_limit_weighted_by_how_far() {
        let mut d = DoseSum::default();
        d.add(2, |k| [0.9, 4.0][k], 3.0, None);
        d.add(2, |k| [1.0, 2.0][k], 1.0, None);
        let w = d.worst();
        assert!((w.over_s - 4.0).abs() < 1e-12);
        assert!((w.equivalent_s[0] - (3.0 * 16.0 + 4.0)).abs() < 1e-9);
        assert!((w.equivalent_s[1] - (3.0 * 256.0 + 16.0)).abs() < 1e-9);
        // One frame twice over its limit is within its scatter.
        let mut d = DoseSum::default();
        d.add(1, |_| 2.0, 1.0, Some((1, 1e-3)));
        assert_eq!(d.worst(), Dose::default());
        d.add(1, |_| 10.0, 1.0, Some((1, 1e-3)));
        assert!((d.worst().equivalent_s[0] - 50.0).abs() < 1e-9);
    }

    #[test]
    fn a_reading_that_is_not_a_number_is_over_the_limit() {
        let w = worst_line(&[0.1, 0.1, f64::NAN, 0.1], 1, &[1.0; 4], 1, (0, 4));
        assert_eq!((w.line, w.over_db), (2, f64::INFINITY));
    }

    #[test]
    fn a_monitor_beside_the_watched_gauges_is_not_judged() {
        let w = worst_line(&[0.5, 100.0, 0.25, 100.0], 2, &[1.0, 1.0], 1, (0, 2));
        assert_eq!((w.line, w.gauge), (0, 0));
        assert!((w.over_db + 3.0103).abs() < 1e-3);
    }
}
