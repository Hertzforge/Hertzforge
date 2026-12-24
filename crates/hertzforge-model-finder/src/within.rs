//! Whether the article changed while a burst was at its level.
//!
//! A burst's averages mix what came before a change with what came after, and a change
//! near the end hardly shows in them. So the parts of the burst are held against each
//! other. At every frame length the level is divided in two. The response is worked out
//! from the longer part, and what the shorter part leaves unexplained by it is compared
//! with what the longer part leaves unexplained itself. Nothing is worked out from the
//! shorter part, so it may be as short as two frames.

use crate::level::Measured;
use crate::player::merge;
use crate::watch::{averages, scatter_of};
use hertzforge_mimo_random::estimate::Estimate;
use hertzforge_sdm::linalg::LinalgError;
use hertzforge_sdm::C64;

/// The parts of a burst against each other, where they differ most.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Within {
    /// The unexplained share of the shorter part over the most its own scatter and the
    /// longer part's allow. Over 1 is a change.
    pub ratio: f64,
    /// What the shorter part leaves unexplained, as a share of the response's power: of the
    /// smaller of what it is and what the longer part leads one to expect.
    pub share: f64,
    /// The gauge's place in the run's gauge order.
    pub gauge: usize,
    /// The middle of the third of an octave it was read in.
    pub center_hz: f64,
    /// The frames at the level before the division, and all of them. The change came near
    /// the division, not always at it.
    pub frames: (usize, usize),
}

/// How far the parts of a burst may differ.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WithinBounds {
    /// The unexplained share of the response's power that is no change, however little
    /// the longer part leaves unexplained.
    pub share: f64,
    /// The chance that scatter alone calls a burst changed, shared over the divisions,
    /// the gauges and the bands looked at.
    pub false_change: f64,
}

/// One gauge's sums over a third of an octave.
#[derive(Debug, Clone, Copy, Default)]
struct Sums {
    rest: f64,
    squares: f64,
    whole: f64,
    explains: f64,
}

impl Sums {
    fn add(&mut self, (rest, explains): (f64, f64), whole: f64) {
        self.explains += explains;
        self.rest += rest;
        self.squares += rest * rest;
        self.whole += whole;
    }
    fn share(&self) -> f64 {
        self.rest / self.whole.max(f64::MIN_POSITIVE)
    }
    /// The relative variance of the unexplained power over `averages` averages: the
    /// lines count by how evenly they share it.
    fn variance(&self, averages: f64) -> f64 {
        self.squares / (self.rest * self.rest).max(f64::MIN_POSITIVE) / averages.max(1.0)
    }
}

/// Divide the frame lengths `parts` of one level everywhere they can be, and give the
/// division, gauge and band that differ most. `None` with too few frames to divide.
pub fn compare(
    parts: &[Estimate],
    band: (usize, usize),
    df_hz: f64,
    bounds: WithinBounds,
) -> Result<Option<Within>, LinalgError> {
    let Some(first) = parts.first() else {
        return Ok(None);
    };
    let (gauges, d) = (first.g_rd.rows(), first.g_dd.n());
    let sums = |list: Vec<&Estimate>| {
        list.into_iter()
            .fold(Vec::new(), |mut out: Vec<Estimate>, e| {
                out.push(merge(out.last().cloned(), e.clone()));
                out
            })
    };
    let ahead = sums(parts.iter().collect());
    let behind = sums(parts.iter().rev().collect());
    let thirds = thirds(band);
    let total = ahead.last().map_or(0, |e| e.frames);
    let looks = ((parts.len() - 1).max(1) * gauges * thirds.len()) as f64;
    let mut worst: Option<Within> = None;
    for at in 1..parts.len() {
        let (before, after) = (&ahead[at - 1], &behind[parts.len() - at - 1]);
        let (long, short) = if before.frames >= after.frames {
            (before, after)
        } else {
            (after, before)
        };
        // One frame alone is the first at the level, where the article is still settling.
        if short.frames < 2 || long.frames < 2 * d + 4 {
            continue;
        }
        let m = Measured::new(long.clone(), band)?;
        let (n, n_short) = (averages(long.frames), averages(short.frames));
        // A response fitted to a part explains too much of that part and too little of
        // the other.
        let fitted = (n / (n - d as f64)).powi(2);
        for &(from, to) in &thirds {
            for g in 0..gauges {
                let (mut own, mut other) = (Sums::default(), Sums::default());
                for line in from..to {
                    own.add(rest(&m, &m.est, line, g), m.est.auto[line * gauges + g]);
                    other.add(rest(&m, short, line, g), short.auto[line * gauges + g]);
                }
                let expected = fitted * own.share();
                let independent = 1.0 / (own.variance(n) + other.variance(n_short));
                let scatter = scatter_of(independent, bounds.false_change / looks);
                // Scatter goes with the power that is there. What counts as a change goes with
                // the smaller of that and what the longer part leads one to expect, so a
                // response that fell counts as much as one that rose.
                let expects = other.explains * own.whole / own.explains.max(f64::MIN_POSITIVE);
                let smaller = other.whole.min(expects).max(f64::MIN_POSITIVE);
                let most = expected * scatter * other.whole + bounds.share * smaller;
                let ratio = other.rest / most.max(f64::MIN_POSITIVE);
                let share = other.rest / smaller;
                if worst.is_none_or(|w| ratio > w.ratio) {
                    worst = Some(Within {
                        ratio,
                        share,
                        gauge: g,
                        center_hz: ((from * to) as f64).sqrt() * df_hz,
                        frames: (before.frames, total),
                    });
                }
            }
        }
    }
    Ok(worst)
}

/// The power at a gauge that the response of `m` does not explain in `e`, and the power it
/// gives for the drive of `e`.
fn rest(m: &Measured, e: &Estimate, line: usize, gauge: usize) -> (f64, f64) {
    let d = e.g_dd.n();
    let mut row = vec![C64::new(0.0, 0.0); d];
    m.driven_row(line, gauge, &mut row);
    let mut out = e.auto[line * e.g_rd.rows() + gauge];
    let mut explains = 0.0;
    for a in 0..d {
        out -= 2.0 * (row[a].conj() * e.g_rd.get(line, gauge, a)).re;
        for b in 0..d {
            explains += (row[a] * e.g_dd.get(line, a, b) * row[b].conj()).re;
        }
    }
    ((out + explains).max(0.0), explains.max(0.0))
}

/// The band in thirds of an octave, of eight lines or more each.
fn thirds(band: (usize, usize)) -> Vec<(usize, usize)> {
    let mut out: Vec<(usize, usize)> = Vec::new();
    let mut from = band.0;
    while from < band.1 {
        let to = ((from as f64 * 2f64.powf(1.0 / 3.0)).round() as usize)
            .max(from + 8)
            .min(band.1);
        out.push((from, to));
        from = to;
    }
    if let [.., (start, _), (last, end)] = out[..] {
        if end - last < 8 {
            out.pop();
            *out.last_mut().expect("two bands") = (start, end);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    const LINES: usize = 64;

    /// `count` parts of two frames each from one drive, with scatter of its own on each
    /// line. From part `at` on the response is `gain` times as large.
    fn parts(count: usize, at: usize, gain: f64) -> Vec<Estimate> {
        let mut seed = 7u64;
        let mut draw = move || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (seed >> 11) as f64 / (1u64 << 53) as f64 - 0.5
        };
        (0..count)
            .map(|k| {
                let mut e = Estimate::zeros(LINES, 1, 1, 1);
                e.frames = 2;
                for l in 0..LINES {
                    let h = if k < at { 1.0 } else { gain };
                    let noise = C64::new(0.1 * draw(), 0.1 * draw());
                    let r = C64::new(h, 0.0) + noise;
                    e.g_dd.set(l, 0, 0, C64::new(1.0, 0.0));
                    e.g_rd.set(l, 0, 0, r);
                    e.auto[l] = r.norm_sqr() + 0.001;
                }
                e
            })
            .collect()
    }

    const BOUNDS: WithinBounds = WithinBounds {
        share: 0.02,
        false_change: 0.01,
    };

    #[test]
    fn a_change_is_found_where_it_came_even_in_the_last_part() {
        for at in [3, 8, 15] {
            let w = compare(&parts(16, at, 1.5), (8, LINES), 1.0, BOUNDS);
            let w = w.unwrap().unwrap();
            assert!(w.ratio > 1.0, "at part {at}: {w:?}");
            // Scatter may put the division one part to either side.
            assert!(w.frames.0.abs_diff(2 * at) <= 2, "at part {at}: {w:?}");
        }
    }

    /// 3 dB, up or down, early in the burst or late.
    #[test]
    fn a_response_that_fell_counts_as_much_as_one_that_rose() {
        for gain in [0.7, 1.4] {
            for at in [3, 13] {
                let w = compare(&parts(16, at, gain), (8, LINES), 1.0, BOUNDS);
                let share = w.unwrap().unwrap().share;
                assert!((0.13..0.25).contains(&share), "{gain} at {at}: {share}");
            }
        }
    }

    #[test]
    fn scatter_alone_is_no_change() {
        let w = compare(&parts(16, 16, 1.0), (8, LINES), 1.0, BOUNDS);
        let w = w.unwrap().unwrap();
        assert!(w.ratio < 1.0, "{w:?}");
    }

    #[test]
    fn too_few_frames_are_not_compared() {
        let w = compare(&parts(2, 1, 1.5), (8, LINES), 1.0, BOUNDS);
        assert_eq!(w.unwrap(), None);
    }
}
