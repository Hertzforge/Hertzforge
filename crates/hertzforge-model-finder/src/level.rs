//! What a level measured, and the model in hand it is worked into.

use crate::player::merge;
use crate::watch::averages;
use hertzforge_article_model::check::{
    check, read_poles, scaled, unit_scales, Check, CheckError, CheckInput, Gates, GaugeCondition,
    PoleReading, Resonance, Uncertainty, TOLD_ERRORS,
};
use hertzforge_article_model::header::{ChannelRow, Reading};
use hertzforge_article_model::ledger::SetupState;
use hertzforge_mimo_random::estimate::Estimate;
use hertzforge_mimo_random::pool;
use hertzforge_sdm::linalg::{self, LinalgError};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};
use std::f64::consts::SQRT_2;

const ZERO: C64 = C64::new(0.0, 0.0);
/// The share of a line's strongest drive direction under which a direction was not
/// driven at all.
const DRIVEN: f64 = 1e-10;
/// The most resonances the opening survey lists.
const MOST_RESONANCES: usize = 40;
/// How far a peak must stand over the low ground on both sides, dB.
const PROMINENCE_DB: f64 = 6.0;

/// The averages of the frames gathered at one level, with the drive's own
/// directions worked out on every line of the band.
#[derive(Debug, Clone)]
pub struct Measured {
    pub est: Estimate,
    pub band: (usize, usize),
    drives: usize,
    gauges: usize,
    /// `[band line, drive, direction]`, strongest first.
    pub vectors: Vec<C64>,
    /// The drive power in each direction, `[band line, direction]`.
    pub power: Vec<f64>,
    /// The response per unit of drive in the directions that were driven, `[band line,
    /// gauge, drive]`.
    row: Vec<C64>,
    coherence: Vec<f64>,
}

impl Measured {
    pub fn new(est: Estimate, band: (usize, usize)) -> Result<Self, LinalgError> {
        let g_dd = band_of(&est.g_dd, band);
        let (b, d) = (g_dd.lines(), g_dd.n());
        let gauges = est.g_rd.rows();
        let e = linalg::eigh(&g_dd)?;
        let mut m = Measured {
            band,
            drives: d,
            gauges,
            vectors: vec![ZERO; b * d * d],
            power: vec![0.0; b * d],
            row: vec![ZERO; b * gauges * d],
            coherence: vec![0.0; b * gauges],
            est,
        };
        for l in 0..b {
            for j in 0..d {
                let from = d - 1 - j;
                m.power[l * d + j] = e.values[l * d + from].max(0.0);
                for r in 0..d {
                    m.vectors[(l * d + r) * d + j] = e.vectors.get(l, r, from);
                }
            }
            let most = m.power[l * d];
            for g in 0..gauges {
                let mut explained = 0.0;
                for j in 0..d {
                    let p = m.power[l * d + j];
                    if p <= 0.0 || p < DRIVEN * most {
                        continue;
                    }
                    let along = m.along(l, g, j);
                    explained += along.norm_sqr() / p;
                    for r in 0..d {
                        let v = m.vectors[(l * d + r) * d + j];
                        m.row[(l * gauges + g) * d + r] += along * v.conj() / p;
                    }
                }
                let auto = m.est.auto[(band.0 + l) * gauges + g];
                m.coherence[l * gauges + g] = if auto > 0.0 {
                    (explained / auto).clamp(0.0, 1.0)
                } else {
                    0.0
                };
            }
        }
        Ok(m)
    }

    /// `G_rd v_j` at one gauge.
    fn along(&self, l: usize, gauge: usize, j: usize) -> C64 {
        let d = self.drives;
        (0..d)
            .map(|r| {
                self.est.g_rd.get(self.band.0 + l, gauge, r) * self.vectors[(l * d + r) * d + j]
            })
            .sum()
    }

    pub fn gauges(&self) -> usize {
        self.gauges
    }

    pub fn frames(&self) -> usize {
        self.est.frames
    }

    /// The multiple coherence of a gauge with the drives on a line of the grid.
    pub fn coherence(&self, line: usize, gauge: usize) -> f64 {
        self.coherence[(line - self.band.0) * self.gauges + gauge]
    }

    /// The multiple coherence over the band, `[band line, gauge]`.
    pub fn coherences(&self) -> &[f64] {
        &self.coherence
    }

    /// One gauge's response per unit of drive on a line of the grid.
    pub(crate) fn row(&self, line: usize, gauge: usize) -> &[C64] {
        let at = ((line - self.band.0) * self.gauges + gauge) * self.drives;
        &self.row[at..at + self.drives]
    }

    /// The power of a gauge that the drives do not explain on a line of the grid, for one
    /// average, made up for the directions fitted to it.
    pub(crate) fn unexplained(&self, line: usize, gauge: usize) -> f64 {
        let n = averages(self.frames());
        let left = 1.0 - self.coherence(line, gauge);
        let auto = self.est.auto[line * self.gauges + gauge];
        auto * left / (n - self.drives as f64).max(1.0)
    }

    /// The drive `g` has on the line `at` over what this measurement had on `line`, summed
    /// over the directions that were driven: times [`Self::unexplained`], it is the mean
    /// square error of the response worked out for `g`.
    pub(crate) fn spread(&self, line: usize, g: &HermitianStack, at: usize) -> f64 {
        let (d, l) = (self.drives, line - self.band.0);
        let most = self.power[l * d];
        let mut sum = 0.0;
        for j in 0..d {
            let p = self.power[l * d + j];
            if p <= 0.0 || p < DRIVEN * most {
                continue;
            }
            let v = |r: usize| self.vectors[(l * d + r) * d + j];
            let mut has = 0.0;
            for a in 0..d {
                for b in 0..d {
                    has += (v(a).conj() * g.get(at, a, b) * v(b)).re;
                }
            }
            sum += has.max(0.0) / p;
        }
        sum
    }

    /// One gauge's response per unit of drive on a line of the grid, over the
    /// directions that were driven.
    pub(crate) fn driven_row(&self, line: usize, gauge: usize, out: &mut [C64]) {
        out.copy_from_slice(self.row(line, gauge));
    }

    /// Each gauge's rms over the band.
    pub fn rms(&self, df_hz: f64) -> Vec<f64> {
        rms(&self.est.auto, self.gauges, self.band, df_hz)
    }

    /// The median coherence of each gauge over the band.
    pub fn median_coherence(&self) -> Vec<f64> {
        (0..self.gauges)
            .map(|g| {
                let one = self.coherence.iter().skip(g).step_by(self.gauges);
                median(one.copied().collect())
            })
            .collect()
    }
}

/// Each column's rms over the band of a `[line, column]` autospectrum.
pub(crate) fn rms(power: &[f64], columns: usize, band: (usize, usize), df_hz: f64) -> Vec<f64> {
    (0..columns)
        .map(|c| {
            let sum: f64 = (band.0..band.1).map(|l| power[l * columns + c]).sum();
            (sum * df_hz).sqrt()
        })
        .collect()
}

pub(crate) fn median(mut v: Vec<f64>) -> f64 {
    if v.is_empty() {
        return 0.0;
    }
    v.sort_by(f64::total_cmp);
    let m = v.len() / 2;
    if v.len() % 2 == 1 {
        v[m]
    } else {
        0.5 * (v[m - 1] + v[m])
    }
}

/// The lines of the band of a Hermitian stack, its diagonal real.
pub(crate) fn band_of(g: &HermitianStack, band: (usize, usize)) -> HermitianStack {
    let mut out = HermitianStack::zeros(band.1 - band.0, g.n());
    for l in band.0..band.1 {
        for r in 0..g.n() {
            for c in r..g.n() {
                let v = g.get(l, r, c);
                let im = if r == c { 0.0 } else { v.im };
                out.set(l - band.0, r, c, C64::new(v.re, im));
            }
        }
    }
    out
}

/// The response in hand, over the whole grid, and what it rests on.
#[derive(Debug, Clone)]
pub struct InHand {
    /// `[line, gauge, drive]`, each gauge's unit per volt; zero out of the band.
    pub response: MatrixStack,
    /// The coherence and averages of the newest measurement in it.
    pub coherence: Vec<f64>,
    pub averages: f64,
    /// The resonances as they were last found.
    pub resonances: Vec<Resonance>,
}

/// Which directions a level measured and which it carried, `[band line, direction]`.
pub type DirectionsMeasured = Vec<bool>;

impl InHand {
    /// Work a measurement into the model. In a direction whose drive power is at least
    /// `floor` of the line's strongest, the measurement replaces what is held; in the
    /// others the held response stays. `delay_s` is taken out of the measurement.
    /// Without a model to carry from, a direction that was not driven is an error.
    pub fn with(
        held: Option<&InHand>,
        m: &Measured,
        floor: f64,
        delay_s: f64,
        df_hz: f64,
    ) -> Result<(InHand, DirectionsMeasured), String> {
        let (d, gauges) = (m.drives, m.gauges);
        let (lines, _, _) = m.est.g_rd.dims();
        let mut response = MatrixStack::zeros(lines, gauges, d);
        let mut measured = Vec::with_capacity((m.band.1 - m.band.0) * d);
        for l in 0..m.band.1 - m.band.0 {
            let line = m.band.0 + l;
            let turn = C64::from_polar(1.0, std::f64::consts::TAU * line as f64 * df_hz * delay_s);
            let most = m.power[l * d];
            for j in 0..d {
                let p = m.power[l * d + j];
                let own = p > 0.0 && p >= floor * most;
                if !own && held.is_none() {
                    return Err(format!(
                        "the drives were not independent of each other at {:.2} Hz, so the \
                         response to each is not known there",
                        line as f64 * df_hz
                    ));
                }
                measured.push(own);
                for g in 0..gauges {
                    let along = if own {
                        m.along(l, g, j) * turn / p
                    } else {
                        let held = held.map(|h| &h.response).expect("checked above");
                        (0..d)
                            .map(|r| held.get(line, g, r) * m.vectors[(l * d + r) * d + j])
                            .sum()
                    };
                    for r in 0..d {
                        let v = m.vectors[(l * d + r) * d + j].conj();
                        let was = response.get(line, g, r);
                        response.set(line, g, r, was + along * v);
                    }
                }
            }
        }
        let next = InHand {
            response,
            coherence: m.coherence.clone(),
            averages: averages(m.frames()),
            resonances: held.map(|h| h.resonances.clone()).unwrap_or_default(),
        };
        Ok((next, measured))
    }

    /// The response over the band, line-major.
    pub fn over(&self, band: (usize, usize)) -> &[C64] {
        let (_, g, d) = self.response.dims();
        &self.response.data()[band.0 * g * d..band.1 * g * d]
    }
}

/// `new` against `old` with the article model's own check. The gauges are scaled by
/// their units as the format asks.
pub fn compare(
    rows: &[ChannelRow],
    band: (usize, usize),
    df_hz: f64,
    old: &InHand,
    new: &InHand,
    gates: Gates,
    conditions: Option<&[GaugeCondition]>,
) -> Result<Check, String> {
    let input = |c: &CheckInput<'_>| {
        check(&CheckInput {
            conditions,
            gates,
            ..*c
        })
    };
    side_by_side(rows, band, df_hz, old, new, input)
}

/// How wide a resonance is at half power, in lines.
pub fn width_lines(f_hz: f64, damping_ratio: f64, df_hz: f64) -> f64 {
    2.0 * damping_ratio * f_hz / df_hz
}

/// How far the window alone can move the frequency read for one resonance between two drives of
/// different spectral shape and mutual correlation, Hz: `8/3` of a line, over the resonance's
/// width at half power in lines.
///
/// A windowed estimate is not `H` but `H` averaged over the drive,
/// `[int H S K] [int S K]^-1`, with `S` the drive's spectral matrix and `K` the power of the
/// window's transform. For the Hann window the mean square width of `K` is `1/3` of a line
/// squared (`int w'^2 / (2 pi)^2 int w^2`, exactly). To that order a drive that is not flat adds
/// `(1/3) df^2 H' S' S^-1` to the estimate, and `H' x` is `H` with its pole moved by `x`: so the
/// frequency read moves by the real part of `(1/3) df^2 S' S^-1` along the resonance, and half
/// its bandwidth by the imaginary part. A drive shaped to give the responses `R` is
/// `S = H^-1 R H^-H`, with `R` itself made of a response like `H` on both sides. That is four
/// factors, and near a resonance of half-power bandwidth `B` none changes faster than
/// `|H'/H| = 2/B`. `(1/3) df^2 * 4 * 2/B` is the figure given.
///
/// It holds where the one resonance makes the response. Between resonances close to each other,
/// drives that are nearly one signal can turn faster: [`read`] measures that.
///
/// The width a level reads is never much under the window's own 1.4 lines. So under
/// [`LEAST_WIDTH_LINES`] neither the width nor this figure means much.
pub fn resolution_hz(f_hz: f64, damping_ratio: f64, df_hz: f64) -> f64 {
    let lines = width_lines(f_hz, damping_ratio, df_hz);
    8.0 / 3.0 * df_hz / lines.max(f64::MIN_POSITIVE)
}

/// The least width of a resonance at half power, lines, for its peak to be read.
pub const LEAST_WIDTH_LINES: f64 = 2.0;

/// A resonance as a level itself reads it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ResonanceReading {
    pub mode: u32,
    pub f_hz: f64,
    pub damping_ratio: f64,
    /// One standard error of the frequency: the scatter's, and what the window alone may do to
    /// it ([`resolution_hz`]). Over the frequency it is the damping ratio's too: both are one
    /// complex pole.
    pub error_hz: f64,
}

impl ResonanceReading {
    /// The smallest change of frequency from `other` that the two readings can tell, Hz.
    pub fn told_from_hz(&self, other: &ResonanceReading) -> f64 {
        TOLD_ERRORS * self.error_hz.hypot(other.error_hz)
    }
}

/// `x` to three significant digits, more than an error drawn from eight parts has.
pub fn three_digits(x: f64) -> f64 {
    format!("{x:.2e}").parse().unwrap_or(x)
}

/// The parts a level's frames are left out by, one after another, to see how far they carry
/// what is read from the rest.
const LEFT_OUT: usize = 8;

/// The survey's resonances as a level reads them.
///
/// Every level is read the same way against the one survey, so that levels alike read alike. The
/// figures in `new.resonances` go from level to level, each from where the last left off; they
/// say only where to look.
///
/// The error of each is the larger of what the fit leaves and what the level's own frames say:
/// it is read again with an eighth of `parts`, the level frame length by frame length, left out
/// in turn (a delete-a-group jackknife). That has in it what the lines share, which the
/// coherence does not show. `again` works averages into a response as `new` was.
///
/// What the window does to every frame alike is in neither, so it is added: the larger of
/// [`resolution_hz`], for the narrower of the survey's reading and the level's own, and what the
/// level's averages say of it themselves. [`coarser`] averages have the same window error two and
/// a half times, so a frequency read from them is off by one and a half times it more. A
/// resonance that is not found in them is known to half its bandwidth.
///
/// Over 90 climbs of structures that do not change with level (two to four gauges and drives,
/// five to twelve resonances, lines of 1 Hz), a change was told without this for 963 of the 3529
/// readings of resonances two lines wide or wider, and with it for 2. The median of the
/// smallest change told went from 0.09 to 0.41 percent.
pub fn read(
    grid: (&[ChannelRow], (usize, usize), f64),
    survey: &InHand,
    new: &InHand,
    parts: &[Estimate],
    again: impl Fn(&Measured) -> Result<InHand, String> + Sync,
) -> Result<Vec<ResonanceReading>, String> {
    let (rows, band, df_hz) = grid;
    let from: Vec<f64> = survey.resonances.iter().map(|r| r.f_hz).collect();
    if from.is_empty() {
        return Ok(Vec::new());
    }
    let last = |r: &Resonance| {
        let same = new.resonances.iter().find(|n| n.mode == r.mode);
        same.unwrap_or(r).f_hz
    };
    let last: Vec<f64> = survey.resonances.iter().map(last).collect();
    let of = |h: &InHand, from: &[f64], last: &[f64]| {
        side_by_side(rows, band, df_hz, survey, h, |c| read_poles(c, from, last))
    };
    let whole = of(new, &from, &last)?;
    let groups = LEFT_OUT.min(parts.len());
    let one_out = |out: usize| {
        let rest = parts
            .iter()
            .enumerate()
            .filter(|(k, _)| k * groups / parts.len() != out)
            .fold(None, |sum, (_, e)| Some(merge(sum, e.clone())))?;
        // What is left can be too little for as many drives. Then this part says nothing.
        let hand = again(&Measured::new(rest, band).ok()?).ok()?;
        of(&hand, &from, &last).ok()
    };
    let read = pool::par_map((0, groups), |some| {
        some.filter_map(one_out).collect::<Vec<_>>()
    });
    let all = parts
        .iter()
        .fold(None, |sum, e| Some(merge(sum, e.clone())));
    let poles = |e: Estimate| of(&again(&Measured::new(e, band).ok()?).ok()?, &from, &last).ok();
    let fine_and_coarse = all.and_then(|e| {
        let coarse = coarser(&e, band);
        poles(e).zip(poles(coarse))
    });
    let by_window = |k: usize| -> Option<f64> {
        let (fine, coarse) = fine_and_coarse.as_ref()?;
        Some((coarse[k]?.f_hz - fine[k]?.f_hz).abs() / COARSER_ADDS)
    };
    let mut without = vec![Vec::with_capacity(groups); from.len()];
    for poles in read.iter().flatten() {
        for (list, p) in without.iter_mut().zip(poles) {
            list.extend(p.map(|p| p.f_hz));
        }
    }
    let named =
        |(k, ((r, p), without)): (usize, ((&Resonance, &Option<PoleReading>), &Vec<f64>))| {
            // Too fragile to say how good it is.
            let p = p.filter(|_| without.len() > 1)?;
            let n = without.len() as f64;
            let mean = without.iter().sum::<f64>() / n;
            let squares = without.iter().map(|f| (f - mean).powi(2)).sum::<f64>();
            let scatter = p.fit_error_hz.max((squares * (n - 1.0) / n).sqrt());
            let narrower = p.damping_ratio.min(r.damping_ratio);
            // The figure is of a change between two readings: each has the share of it that makes the
            // smallest change two such readings can tell no less.
            let window = (resolution_hz(p.f_hz, narrower, df_hz) / (TOLD_ERRORS * SQRT_2))
                .max(by_window(k).unwrap_or(p.damping_ratio * p.f_hz));
            Some(ResonanceReading {
                mode: r.mode,
                f_hz: p.f_hz,
                damping_ratio: p.damping_ratio.max(1e-5),
                error_hz: three_digits(scatter.hypot(window)),
            })
        };
    let list = survey.resonances.iter().zip(&whole).zip(&without);
    Ok(list.enumerate().filter_map(named).collect())
}

/// What [`coarser`] adds to the error the window makes, over that error: its weights are half a
/// line squared wide, the Hann window's `1/3` ([`resolution_hz`]).
const COARSER_ADDS: f64 = 1.5;

/// Averages whose lines are each taken together with a quarter of the lines on both sides, as a
/// window that resolves less would.
fn coarser(e: &Estimate, band: (usize, usize)) -> Estimate {
    let mut out = e.clone();
    let (_, gauges, drives) = e.g_rd.dims();
    // An end line of the band has one neighbor, and stays as it is.
    for l in band.0 + 1..band.1.saturating_sub(1) {
        for g in 0..gauges {
            for d in 0..drives {
                let at = |l| e.g_rd.get(l, g, d);
                out.g_rd
                    .set(l, g, d, 0.5 * at(l) + 0.25 * (at(l - 1) + at(l + 1)));
            }
            let at = |l: usize| e.auto[l * gauges + g];
            out.auto[l * gauges + g] = 0.5 * at(l) + 0.25 * (at(l - 1) + at(l + 1));
        }
        for a in 0..drives {
            for b in a..drives {
                let at = |l| e.g_dd.get(l, a, b);
                out.g_dd
                    .set(l, a, b, 0.5 * at(l) + 0.25 * (at(l - 1) + at(l + 1)));
            }
        }
    }
    out
}

/// Give `then` the two responses as the article model's check takes them, the gauges scaled by
/// their units.
fn side_by_side<T>(
    rows: &[ChannelRow],
    band: (usize, usize),
    df_hz: f64,
    old: &InHand,
    new: &InHand,
    then: impl FnOnce(&CheckInput<'_>) -> Result<T, CheckError>,
) -> Result<T, String> {
    let (lines, gauges, drives) = old.response.dims();
    let freqs: Vec<f64> = (band.0..band.1).map(|k| k as f64 * df_hz).collect();
    let rows: Vec<&ChannelRow> = rows.iter().take(gauges).collect();
    let scales = unit_scales(&rows, drives, old.over(band)).map_err(|e| e.to_string())?;
    let stored = scaled(old.over(band), drives, &scales);
    let measured = scaled(new.over(band), drives, &scales);
    then(&CheckInput {
        gauges,
        drives,
        freqs_hz: &freqs,
        stored: &stored,
        measured: &measured,
        burst: Uncertainty {
            coherence: &new.coherence,
            averages: new.averages,
        },
        stored_uncertainty: Some(Uncertainty {
            coherence: &old.coherence,
            averages: old.averages,
        }),
        directions: None,
        conditions: None,
        resonances: &old.resonances,
        gates: Gates::default(),
        setup: SetupState::Same,
        sample_s: 1.0 / (2.0 * (lines - 1) as f64 * df_hz),
    })
    .map_err(|e| e.to_string())
}

/// The resonances of a response: the peaks of its size over all gauges and drives,
/// each gauge scaled to one size, that stand 6 dB over the low ground on both sides.
/// The damping is the half-power width's. The list is a set of starting values:
/// [`refined`] keeps the ones two measurements agree on.
pub fn peaks(h: &InHand, band: (usize, usize), df_hz: f64) -> Vec<Resonance> {
    let (_, gauges, drives) = h.response.dims();
    let size = |l: usize, g: usize| -> f64 {
        (0..drives)
            .map(|d| h.response.get(l, g, d).norm_sqr())
            .sum()
    };
    let whole: Vec<f64> = (0..gauges)
        .map(|g| {
            (band.0..band.1)
                .map(|l| size(l, g))
                .sum::<f64>()
                .max(f64::MIN_POSITIVE)
        })
        .collect();
    let s: Vec<f64> = (band.0..band.1)
        .map(|l| (0..gauges).map(|g| size(l, g) / whole[g]).sum())
        .collect();
    let stand = 10f64.powf(PROMINENCE_DB / 10.0);
    // How far a peak stands over the lowest point between it and higher ground.
    let falls = |at: usize, step: isize| -> bool {
        let mut k = at as isize + step;
        while k >= 0 && (k as usize) < s.len() {
            if s[k as usize] > s[at] {
                return false;
            }
            if s[k as usize] * stand <= s[at] {
                return true;
            }
            k += step;
        }
        false
    };
    let mut found: Vec<(f64, usize)> = (1..s.len().saturating_sub(1))
        .filter(|&k| s[k] >= s[k - 1] && s[k] > s[k + 1] && falls(k, -1) && falls(k, 1))
        .map(|k| (s[k], k))
        .collect();
    found.sort_by(|a, b| b.0.total_cmp(&a.0));
    found.truncate(MOST_RESONANCES);
    found.sort_by_key(|(_, k)| *k);
    let mut out: Vec<Resonance> = Vec::new();
    for (top, k) in found {
        let half = |step: isize| -> f64 {
            let mut at = k as isize;
            while at + step >= 0 && ((at + step) as usize) < s.len() {
                let (now, next) = (s[at as usize], s[(at + step) as usize]);
                if next <= 0.5 * top {
                    let part = (now - 0.5 * top) / (now - next).max(f64::MIN_POSITIVE);
                    return (at - k as isize).unsigned_abs() as f64 + part;
                }
                at += step;
            }
            1.0
        };
        let f_hz = (band.0 + k) as f64 * df_hz;
        out.push(Resonance {
            mode: out.len() as u32 + 1,
            f_hz,
            damping_ratio: ((half(-1) + half(1)) * df_hz / (2.0 * f_hz)).clamp(1e-4, 0.2),
            error_hz: None,
        });
    }
    out
}

/// The entries of `list` a reading fitted in the first of its two responses, with the
/// fitted frequency and damping.
pub fn refined(list: &[Resonance], reading: &Reading) -> Vec<Resonance> {
    let mut out = Vec::new();
    for r in list {
        let fit = reading.resonance_shifts.iter().find(|s| s.mode == r.mode);
        if let Some(fit) = fit {
            out.push(Resonance {
                mode: out.len() as u32 + 1,
                f_hz: fit.f_before_hz,
                damping_ratio: fit.damping_before.unwrap_or(r.damping_ratio).max(1e-5),
                error_hz: None,
            });
        }
    }
    out
}

/// `list` with the smaller damping of its own and of the `survey`'s. A level's reading of a narrow
/// resonance scatters, so it can come out wide enough to judge where the survey's did not.
pub fn narrowest(list: &[Resonance], survey: &[Resonance]) -> Vec<Resonance> {
    list.iter()
        .map(|r| {
            let first = survey.iter().find(|s| s.mode == r.mode);
            let damping = first.map_or(r.damping_ratio, |s| s.damping_ratio);
            Resonance {
                damping_ratio: r.damping_ratio.min(damping),
                ..*r
            }
        })
        .collect()
}

/// `list` as a reading found it afterwards. A resonance the reading could not fit
/// keeps its last figures.
pub fn followed(list: &[Resonance], reading: &Reading) -> Vec<Resonance> {
    list.iter()
        .map(|r| {
            let fit = reading.resonance_shifts.iter().find(|s| s.mode == r.mode);
            fit.map_or(*r, |s| Resonance {
                mode: r.mode,
                f_hz: s.f_after_hz,
                damping_ratio: s.damping_after.unwrap_or(r.damping_ratio).max(1e-5),
                error_hz: None,
            })
        })
        .collect()
}
