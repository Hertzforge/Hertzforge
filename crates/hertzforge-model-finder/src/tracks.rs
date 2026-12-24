//! Where the climb's own resonance tracks put each resonance at a level.
//!
//! The dips of a burst take drive away at the resonances, so there the article answers
//! at a lower amplitude than the test will ask of it, and a resonance that moves with
//! level stands where it stands at that lower amplitude. Each level of the climb gives
//! one point: the frequency found and the amplitude of the response there. The track
//! through the points is read at the amplitude the reference asks for.

use crate::engine::LevelRecord;
use crate::level::InHand;
use hertzforge_article_model::check::Resonance;
use hertzforge_sdm::{MatrixStack, C64};

/// The last burst's settings: the dips narrowed to what the tracks support.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct NarrowDips {
    /// The narrowest a dip may be, half its width, as a fraction of the frequency.
    pub least_shift: f64,
    /// A dip reaches this many times as far as its track had to be carried on past the
    /// last point measured, when that is more.
    pub carried_share: f64,
    /// On any line the drive's power may grow by this much over the burst before it, dB.
    pub growth_cap_db: f64,
}

/// One resonance at the level asked for.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Placed {
    pub mode: u32,
    /// Where the newest level found it, and where its track puts it.
    pub from_hz: f64,
    pub to_hz: f64,
    /// Half the width of its dip, as a fraction of the frequency.
    pub shift: f64,
}

/// What an amplitude is read from: a power per line at each control.
pub struct Power<'a> {
    pub of: &'a dyn Fn(usize, usize) -> f64,
    /// Each control's reference power over the band.
    pub whole: &'a [f64],
}

/// The amplitude of a response around a resonance, all controls counted alike.
fn amplitude(p: &Power<'_>, r: &Resonance, f_hz: f64, band: (usize, usize), df_hz: f64) -> f64 {
    let reach = (3.0 * r.damping_ratio * f_hz).max(2.0 * df_hz);
    let line = |f: f64| ((f / df_hz).round().max(0.0) as usize).clamp(band.0, band.1 - 1);
    let sum = (line(f_hz - reach)..=line(f_hz + reach))
        .flat_map(|l| {
            p.whole
                .iter()
                .enumerate()
                .map(move |(c, w)| (p.of)(l, c) / w)
        })
        .sum::<f64>();
    sum.max(0.0).sqrt()
}

/// The slope and the value at zero of the straight line nearest to the points.
fn line_through(points: &[(f64, f64)]) -> Option<(f64, f64)> {
    let n = points.len() as f64;
    let mean = |f: &dyn Fn(&(f64, f64)) -> f64| points.iter().map(f).sum::<f64>() / n;
    let (x, y) = (mean(&|p| p.0), mean(&|p| p.1));
    let var = mean(&|p| (p.0 - x).powi(2));
    // The points must lie apart for a slope to mean anything.
    if points.len() < 2 || var.sqrt() < 0.05 * x {
        return None;
    }
    let slope = mean(&|p| (p.0 - x) * (p.1 - y)) / var;
    Some((slope, y - slope * x))
}

/// Half the width of a dip whose track was `carried` so far on, as a fraction of the
/// frequency. A resonance without a track that can be carried on keeps its wide dip.
fn half_width(carried: Option<f64>, set: NarrowDips, widest: f64) -> f64 {
    carried.map_or(widest, |c| {
        (set.carried_share * c).max(set.least_shift).min(widest)
    })
}

/// Each resonance of the newest level at the amplitude `target` asks for. `widest` is
/// the dips' own width, which no dip passes.
pub fn placed(
    levels: &[LevelRecord],
    target: &Power<'_>,
    band: (usize, usize),
    df_hz: f64,
    set: NarrowDips,
    widest: f64,
) -> Vec<Placed> {
    let Some(newest) = levels.last() else {
        return Vec::new();
    };
    let mut out = Vec::new();
    for r in &newest.response.resonances {
        let points: Vec<(f64, f64)> = levels
            .iter()
            .filter_map(|l| {
                let at = l.response.resonances.iter().find(|x| x.mode == r.mode)?;
                let gauges = l.measured.gauges();
                let of = |line: usize, c: usize| l.measured.est.auto[line * gauges + c];
                let p = Power {
                    of: &of,
                    whole: target.whole,
                };
                Some((amplitude(&p, at, at.f_hz, band, df_hz), at.f_hz))
            })
            .collect();
        let last = points.last().expect("the newest level has it").0;
        // The upper half of the track says most about where it goes on to.
        let upper: Vec<(f64, f64)> = {
            let mut p = points.clone();
            p.sort_by(|a, b| a.0.total_cmp(&b.0));
            p.split_off(p.len().saturating_sub(3))
        };
        let mut to = r.f_hz;
        let track = line_through(&upper);
        if let Some((slope, _)) = track {
            for _ in 0..4 {
                let asked = amplitude(target, r, to, band, df_hz);
                let moved = slope * (asked - last) / r.f_hz;
                to = r.f_hz * (1.0 + moved.clamp(-widest, widest));
            }
        }
        let carried = track.map(|_| (to / r.f_hz - 1.0).abs());
        out.push(Placed {
            mode: r.mode,
            from_hz: r.f_hz,
            to_hz: to,
            shift: half_width(carried, set, widest),
        });
    }
    out
}

/// The response in hand with each resonance moved to its place: the lines between two
/// resonances are drawn out or together, and the ends of the band stay.
pub fn moved(hand: &InHand, places: &[Placed], band: (usize, usize), df_hz: f64) -> InHand {
    // Where each line's value is taken from, by points that rise on both sides.
    let mut points = vec![(band.0 as f64, band.0 as f64)];
    let mut sorted: Vec<&Placed> = places.iter().collect();
    sorted.sort_by(|a, b| a.from_hz.total_cmp(&b.from_hz));
    let end = (band.1 - 1) as f64;
    for p in sorted {
        let (to, from) = (p.to_hz / df_hz, p.from_hz / df_hz);
        let last = points.last().expect("the band's start");
        if to > last.0 + 1.0 && from > last.1 + 1.0 && to < end - 1.0 && from < end - 1.0 {
            points.push((to, from));
        }
    }
    points.push((end, end));
    let (_, rows, cols) = hand.response.dims();
    let mut response = MatrixStack::zeros(hand.response.lines(), rows, cols);
    let mut k = 0;
    for line in band.0..band.1 {
        let x = line as f64;
        while k + 2 < points.len() && points[k + 1].0 < x {
            k += 1;
        }
        let ((x0, y0), (x1, y1)) = (points[k], points[k + 1]);
        let y = (y0 + (x - x0) * (y1 - y0) / (x1 - x0)).clamp(band.0 as f64, end);
        let low = (y.floor() as usize).min(band.1 - 2);
        let part = y - low as f64;
        for r in 0..rows {
            for c in 0..cols {
                let (a, b): (C64, C64) = (
                    hand.response.get(low, r, c),
                    hand.response.get(low + 1, r, c),
                );
                response.set(line, r, c, a * (1.0 - part) + b * part);
            }
        }
    }
    let resonances = hand.resonances.iter().map(|r| Resonance {
        f_hz: places
            .iter()
            .find(|p| p.mode == r.mode)
            .map_or(r.f_hz, |p| p.to_hz),
        ..*r
    });
    InHand {
        response,
        coherence: hand.coherence.clone(),
        averages: hand.averages,
        resonances: resonances.collect(),
    }
}

/// Half the width of the dips on each line, as a fraction of its frequency: a
/// resonance's own on the ground it may reach, and the usual one elsewhere, where a
/// peak may stand that the tracks do not hold.
pub fn widths(places: &[Placed], lines: usize, df_hz: f64, widest: f64) -> Vec<f64> {
    (0..lines)
        .map(|l| {
            let f = l as f64 * df_hz;
            let near = |p: &&Placed| (f / p.to_hz - 1.0).abs() <= widest;
            let by = |a: &&Placed, b: &&Placed| {
                (f / a.to_hz - 1.0)
                    .abs()
                    .total_cmp(&(f / b.to_hz - 1.0).abs())
            };
            places
                .iter()
                .filter(near)
                .min_by(by)
                .map_or(widest, |p| p.shift)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_track_is_a_straight_line_and_needs_points_that_lie_apart() {
        let (slope, at_zero) = line_through(&[(1.0, 99.0), (2.0, 98.0), (3.0, 97.0)]).unwrap();
        assert!((slope + 1.0).abs() < 1e-9 && (at_zero - 100.0).abs() < 1e-9);
        assert!(line_through(&[(1.0, 99.0)]).is_none());
        assert!(line_through(&[(1.0, 99.0), (1.01, 90.0)]).is_none());
    }

    #[test]
    fn a_dip_is_narrowed_only_as_far_as_its_track_supports() {
        let set = NarrowDips {
            least_shift: 0.01,
            carried_share: 1.0,
            growth_cap_db: 12.0,
        };
        let of = |carried| half_width(carried, set, 0.04);
        assert_eq!(of(None), 0.04);
        assert_eq!(of(Some(0.001)), 0.01);
        assert_eq!(of(Some(0.025)), 0.025);
        assert_eq!(of(Some(0.09)), 0.04);
    }

    #[test]
    fn a_peak_is_moved_to_its_place_and_the_ends_stay() {
        let lines = 200;
        let mut response = MatrixStack::zeros(lines, 1, 1);
        for l in 10..190 {
            let peak = 1.0 / (1.0 + ((l as f64 - 100.0) / 3.0).powi(2));
            response.set(l, 0, 0, C64::new(peak, 0.0));
        }
        let hand = InHand {
            response,
            coherence: vec![1.0; lines],
            averages: 10.0,
            resonances: vec![Resonance {
                mode: 1,
                f_hz: 100.0,
                damping_ratio: 0.02,
            }],
        };
        let place = Placed {
            mode: 1,
            from_hz: 100.0,
            to_hz: 96.0,
            shift: 0.01,
        };
        let out = moved(&hand, &[place], (10, 190), 1.0);
        let size = |m: &InHand, l: usize| m.response.get(l, 0, 0).norm();
        let peak = (10..190).max_by(|a, b| size(&out, *a).total_cmp(&size(&out, *b)));
        assert_eq!(peak, Some(96));
        assert!((size(&out, 10) - size(&hand, 10)).abs() < 1e-12);
        assert!((size(&out, 189) - size(&hand, 189)).abs() < 1e-12);
        assert_eq!(out.resonances[0].f_hz, 96.0);
        let widths = widths(&[place], lines, 1.0, 0.04);
        assert_eq!((widths[96], widths[93], widths[150]), (0.01, 0.01, 0.04));
    }
}
