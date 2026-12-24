//! What is done to a burst's drive after the law and before it is played.
//!
//! Every step scales a whole line: all drives alike, so the balance between them, on
//! which the response of a structure with several drives rests, stays as the law made
//! it. No step raises a line. Each says which lines it acted on.

use crate::config::{NeighborBound, WidenedDips};
use crate::level::median;
use crate::watch::WorstLine;
use hertzforge_mimo_random::guards;
use hertzforge_mimo_random::pool;
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

/// A line is counted as acted on when it was lowered by more than this ratio of power
/// (0.01 dB), which is over rounding.
const ACTED: f64 = 0.9977;

/// What lowered a line of a burst's drive.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Shaper {
    NeighborBound,
    WidenedDips,
    GrowthCap,
    ResponseLimit,
}

impl Shaper {
    pub const ALL: [Shaper; 4] = [
        Shaper::NeighborBound,
        Shaper::WidenedDips,
        Shaper::GrowthCap,
        Shaper::ResponseLimit,
    ];
}

/// The factor on each line's drive power from each shaper.
#[derive(Debug, Clone, PartialEq)]
pub struct Shaping {
    /// `[shaper in the order of Shaper::ALL][line]`, 1 where it did nothing.
    pub factors: [Vec<f64>; 4],
    /// Which watched gauge's limit the drive was lowered for, by line: by the response
    /// limit, or by the widened dips where a limit gauge asked for it.
    pub limited_by: Vec<Option<usize>>,
}

impl Shaping {
    fn none(lines: usize) -> Self {
        Shaping {
            factors: std::array::from_fn(|_| vec![1.0; lines]),
            limited_by: vec![None; lines],
        }
    }

    /// The lines a shaper acted on.
    pub fn lines(&self, s: Shaper) -> Vec<usize> {
        let f = &self.factors[s as usize];
        (0..f.len()).filter(|&l| f[l] < ACTED).collect()
    }
}

/// Everything the shapers go by.
pub struct ShapeInput<'a> {
    /// The response in hand, `[line, gauge, drive]`, the watched gauges first.
    pub response: &'a MatrixStack,
    /// The response the burst asks for at each control, `[line, control]`.
    pub target: &'a [f64],
    pub controls: usize,
    /// The full-level limit, `[line, watched gauge]`.
    pub limit: &'a [f64],
    pub watched: usize,
    pub band: (usize, usize),
    pub neighbor_bound: Option<NeighborBound>,
    pub widened_dips: Option<WidenedDips>,
    /// Each line's own share of the shift, in place of the one of the dips.
    pub dip_widths: Option<&'a [f64]>,
    /// The last burst's drive at the level it reached, and how far one line may grow
    /// from it, dB. `None` for the first burst, which has no burst before it.
    pub last: Option<(&'a HermitianStack, f64)>,
    /// The most drive power of each line, all drives together: what a burst that was cut
    /// had there, less the drop.
    pub most: Option<&'a [f64]>,
}

/// Lower the drive `g` where a shaper says so.
pub fn shape(g: &mut HermitianStack, input: &ShapeInput<'_>) -> Shaping {
    let mut out = Shaping::none(g.lines());
    let mut limited_by = vec![None; g.lines()];
    let mut act = |g: &mut HermitianStack, s: Shaper, factors: Vec<f64>| {
        g.scale_lines(&factors).expect("one factor per line");
        out.factors[s as usize] = factors;
    };
    if let Some(n) = input.neighbor_bound {
        let f = neighbor_factors(g, n, input.band);
        act(g, Shaper::NeighborBound, f);
    }
    if let Some(w) = input.widened_dips {
        let (f, by) = dip_factors(g, w, input);
        act(g, Shaper::WidenedDips, f);
        limited_by = by;
    }
    if input.last.is_some() || input.most.is_some() {
        let mut f = vec![1.0; g.lines()];
        if let Some((last, up_db)) = input.last {
            f = growth_factors(g, last, up_db, input.band);
        }
        if let Some(most) = input.most {
            for line in input.band.0..input.band.1 {
                let now = g.trace(line);
                if now > most[line] {
                    f[line] = f[line].min(most[line] / now);
                }
            }
        }
        act(g, Shaper::GrowthCap, f);
    }
    out.limited_by = limited_by;
    let watched = hertzforge_mimo_random::estimate::rows(input.response, 0..input.watched);
    let before = guards::predict_limits(&watched, g, input.band);
    let limit = |i: usize, line: usize| input.limit[line * input.watched + i];
    let (f, _) = guards::limit_responses(g, &watched, &limit, input.band);
    for line in input.band.0..input.band.1 {
        if f[line] < ACTED {
            let over = |i: &usize| before[line * input.watched + i] / limit(*i, line);
            out.limited_by[line] = (0..input.watched).max_by(|a, b| over(a).total_cmp(&over(b)));
        }
    }
    out.factors[Shaper::ResponseLimit as usize] = f;
    out
}

/// Each drive's power on a line against the median of its neighborhood; the line is
/// lowered until no drive stands further over than the bound.
fn neighbor_factors(g: &HermitianStack, n: NeighborBound, band: (usize, usize)) -> Vec<f64> {
    let over = 10f64.powf(n.over_db / 10.0);
    let half = 2f64.powf(0.5 * n.octaves);
    let mut out = vec![1.0; g.lines()];
    for k in 0..g.n() {
        let p: Vec<f64> = (0..g.lines()).map(|l| g.get(l, k, k).re.max(0.0)).collect();
        for line in band.0..band.1 {
            let from = ((line as f64 / half).floor() as usize).clamp(band.0, line.max(band.0));
            let to = ((line as f64 * half).ceil() as usize + 1).min(band.1);
            // At least four lines a side where the band has them, at the low end.
            let from = from.min(line.saturating_sub(4).max(band.0));
            let to = to.max((line + 5).min(band.1));
            let bound = over * median(p[from..to].to_vec());
            if p[line] > bound {
                out[line] = f64::min(out[line], bound / p[line]);
            }
        }
    }
    out
}

/// The response each line's drive gives with the response of the lines beside it, up
/// to the shift a step may bring: what a resonance that moved there would do.
/// Also the limit gauge the line was lowered for, where it was one.
fn dip_factors(
    g: &HermitianStack,
    w: WidenedDips,
    input: &ShapeInput<'_>,
) -> (Vec<f64>, Vec<Option<usize>>) {
    let slack = 10f64.powf(w.slack_db / 10.0);
    let (lo, hi) = input.band;
    let d = g.n();
    let parts = pool::par_map(input.band, |range| {
        let mut part = Vec::with_capacity(range.len());
        for line in range {
            let reach =
                (line as f64 * input.dip_widths.map_or(w.shift, |s| s[line])).ceil() as usize;
            let (mut factor, mut by) = (1.0f64, None);
            for beside in line.saturating_sub(reach).max(lo)..(line + reach + 1).min(hi) {
                let h = input.response.line(beside);
                for i in 0..input.watched {
                    let full = input.limit[line * input.watched + i];
                    let allowed = if i < input.controls {
                        full.min(slack * input.target[line * input.controls + i])
                    } else {
                        full
                    };
                    let power = quadratic(&h[i * d..(i + 1) * d], g, line);
                    if power * factor > allowed {
                        factor = allowed / power;
                        by = (i >= input.controls).then_some(i);
                    }
                }
            }
            part.push((factor, by.filter(|_| factor < ACTED)));
        }
        part
    });
    let mut out = (vec![1.0; g.lines()], vec![None; g.lines()]);
    for (line, (f, by)) in (lo..hi).zip(parts.into_iter().flatten()) {
        out.0[line] = f;
        out.1[line] = by;
    }
    out
}

/// The worst line of the response `g` gives where every resonance may have moved by up to
/// `shift` from where `response` has it.
pub fn moved_worst(
    response: &MatrixStack,
    g: &HermitianStack,
    limit: &[f64],
    watched: usize,
    band: (usize, usize),
    shift: f64,
) -> WorstLine {
    let d = g.n();
    let parts = pool::par_map(band, |range| {
        let mut worst = (0.0f64, 0, range.start);
        for line in range {
            let reach = (line as f64 * shift).ceil() as usize;
            for beside in line.saturating_sub(reach).max(band.0)..(line + reach + 1).min(band.1) {
                let h = response.line(beside);
                for i in 0..watched {
                    let full = limit[line * watched + i];
                    let ratio = quadratic(&h[i * d..(i + 1) * d], g, line) / full;
                    if ratio > worst.0 {
                        worst = (ratio, i, line);
                    }
                }
            }
        }
        worst
    });
    let first = (0.0, 0, band.0);
    let worst = parts
        .into_iter()
        .fold(first, |a, b| if b.0 > a.0 { b } else { a });
    WorstLine {
        over_db: 10.0 * worst.0.log10(),
        gauge: worst.1,
        line: worst.2,
    }
}

/// `h G h^H` for one row.
fn quadratic(h: &[C64], g: &HermitianStack, line: usize) -> f64 {
    let d = h.len();
    let mut sum = 0.0;
    for a in 0..d {
        for b in 0..d {
            sum += (h[a] * g.get(line, a, b) * h[b].conj()).re;
        }
    }
    sum.max(0.0)
}

/// Hold the growth of each line's drive power, all drives together.
fn growth_factors(
    g: &HermitianStack,
    last: &HermitianStack,
    up_db: f64,
    band: (usize, usize),
) -> Vec<f64> {
    let up = 10f64.powf(up_db / 10.0);
    let floor = 10f64.powf(guards::CAP_FLOOR_DB / 10.0);
    let mean = (band.0..band.1).map(|l| last.trace(l)).sum::<f64>() / (band.1 - band.0) as f64;
    let mut out = vec![1.0; g.lines()];
    for line in band.0..band.1 {
        let most = up * last.trace(line).max(floor * mean);
        let now = g.trace(line);
        if now > most && most > 0.0 {
            out[line] = most / now;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn one_drive(p: &[f64]) -> HermitianStack {
        let data = p.iter().map(|x| C64::new(*x, 0.0)).collect();
        HermitianStack::from_packed(p.len(), 1, data).unwrap()
    }

    fn response(h: &[f64]) -> MatrixStack {
        let data = h.iter().map(|x| C64::new(*x, 0.0)).collect();
        MatrixStack::from_vec(h.len(), 1, 1, data).unwrap()
    }

    fn input<'a>(h: &'a MatrixStack, target: &'a [f64], limit: &'a [f64]) -> ShapeInput<'a> {
        ShapeInput {
            response: h,
            target,
            controls: 1,
            limit,
            watched: 1,
            band: (1, target.len()),
            neighbor_bound: None,
            widened_dips: None,
            dip_widths: None,
            last: None,
            most: None,
        }
    }

    #[test]
    fn a_dip_is_as_wide_as_the_shift_a_step_may_bring() {
        // A resonance ten times its surroundings on line 100, the drive its inverse.
        let mut h = vec![1.0; 200];
        h[100] = 10.0;
        let (target, limit) = (vec![1.0; 200], vec![1e6; 200]);
        let drive: Vec<f64> = h.iter().map(|x| 1.0 / (x * x)).collect();
        let h = response(&h);
        let mut g = one_drive(&drive);
        let mut i = input(&h, &target, &limit);
        i.widened_dips = Some(WidenedDips {
            shift: 0.03,
            slack_db: 0.0,
        });
        let acted = shape(&mut g, &i);
        for line in 1..200usize {
            let near = line.abs_diff(100) <= (line as f64 * 0.03).ceil() as usize;
            let want = if near { 0.01 } else { 1.0 };
            assert!((g.get(line, 0, 0).re - want).abs() < 1e-9, "line {line}");
        }
        assert!(acted.lines(Shaper::WidenedDips).contains(&98));
        assert!(!acted.lines(Shaper::WidenedDips).contains(&100));
    }

    #[test]
    fn a_spike_is_held_to_its_neighbors() {
        let mut p = vec![1.0; 200];
        p[150] = 1e4;
        let h = response(&vec![1e-3; 200]);
        let (target, limit) = (vec![1.0; 200], vec![1e6; 200]);
        let mut g = one_drive(&p);
        let mut i = input(&h, &target, &limit);
        i.neighbor_bound = Some(NeighborBound {
            octaves: 1.0 / 3.0,
            over_db: 10.0,
        });
        let acted = shape(&mut g, &i);
        assert!((g.get(150, 0, 0).re - 10.0).abs() < 1e-9);
        assert_eq!(acted.lines(Shaper::NeighborBound), vec![150]);
    }

    #[test]
    fn a_line_grows_no_further_than_the_cap() {
        let h = response(&vec![1e-3; 200]);
        let (target, limit) = (vec![1.0; 200], vec![1e6; 200]);
        let last = one_drive(&vec![1.0; 200]);
        let mut p = vec![2.0; 200];
        p[50] = 100.0;
        let mut g = one_drive(&p);
        let mut i = input(&h, &target, &limit);
        i.last = Some((&last, 6.0));
        let acted = shape(&mut g, &i);
        assert!((10.0 * g.get(50, 0, 0).re.log10() - 6.0).abs() < 1e-9);
        assert_eq!(acted.lines(Shaper::GrowthCap), vec![50]);
        assert!((g.get(51, 0, 0).re - 2.0).abs() < 1e-12);
    }

    #[test]
    fn a_predicted_response_over_a_limit_is_notched_and_named() {
        let mut h = vec![1.0; 200];
        h[60] = 3.0;
        let h = response(&h);
        let (target, limit) = (vec![1.0; 200], vec![2.0; 200]);
        let mut g = one_drive(&vec![1.0; 200]);
        let acted = shape(&mut g, &input(&h, &target, &limit));
        assert!((9.0 * g.get(60, 0, 0).re - 2.0).abs() < 1e-9);
        assert_eq!(acted.lines(Shaper::ResponseLimit), vec![60]);
        assert_eq!(acted.limited_by[60], Some(0));
    }
}
