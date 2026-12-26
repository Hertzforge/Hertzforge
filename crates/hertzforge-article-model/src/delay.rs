//! The delay between two measurements of one article: the one fit the format has (Delay in
//! `docs/article-model.md`), for a level against the timing level and for a check against the
//! stored response.

use crate::{ArticleModel, ModelError, C64};
use std::f64::consts::PI;

/// A better fit by less than this is rounding.
const ROUNDING: f64 = 1e-12;

/// One delay common to every gauge and drive.
///
/// With `P` the reference and `G` the other on a line, `c = sum conj(P) G` over their elements and
/// `w = |c| / (|P| |G|)`, `fitted_s` is the `d` that maximizes
/// `|sum w (c / |c|) e^(+j 2 pi f d)| / sum w`, and `strength` is that maximum.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct DelayFit {
    /// Seconds, positive when the other is later than the reference.
    pub fitted_s: f64,
    /// How well one delay explains the lines, 0 to 1.
    pub strength: f64,
}

/// How far from zero a delay is sought on lines `df_hz` apart: the sum repeats every
/// `1 / df_hz`, and a quarter of that either way leaves no doubt of the turn.
pub fn limit_s(df_hz: f64) -> f64 {
    1.0 / (4.0 * df_hz)
}

/// Fits the delay of `other` against `reference`, each `per_line` values for every one of
/// `freqs_hz`, within [`limit_s`] of zero. A line where either is zero, where they have nothing in
/// common, or where a value is not a number is left out. `None` when no line is left, or when the
/// lengths do not agree.
pub fn fit(
    freqs_hz: &[f64],
    df_hz: f64,
    reference: &[C64],
    other: &[C64],
    per_line: usize,
) -> Option<DelayFit> {
    let length = freqs_hz.len().checked_mul(per_line)?;
    if length == 0 || reference.len() != length || other.len() != length {
        return None;
    }
    let pairs = reference
        .chunks_exact(per_line)
        .zip(other.chunks_exact(per_line));
    let lines: Vec<(f64, C64)> = freqs_hz
        .iter()
        .zip(pairs)
        .filter_map(|(&f, (p, g))| Some((f, term(p.iter().zip(g))?)))
        .collect();
    search(&lines, limit_s(df_hz))
}

/// One line's `w c / |c|`, which is `c / (|P| |G|)`.
pub(crate) fn term<'a>(pairs: impl Iterator<Item = (&'a C64, &'a C64)>) -> Option<C64> {
    let (mut c, mut p2, mut g2) = (C64::new(0.0, 0.0), 0.0, 0.0);
    for (p, g) in pairs {
        c += p.conj() * g;
        p2 += p.norm_sqr();
        g2 += g.norm_sqr();
    }
    let w = c / (p2 * g2).sqrt();
    (w.is_finite() && w.norm_sqr() > 0.0).then_some(w)
}

impl ArticleModel {
    /// Fits the delay of level `level` against the timing level: what its `fitted_s` and
    /// `strength` are to be. `None` for the timing level itself and when no line is left.
    pub fn fit_delay(&self, level: usize) -> Result<Option<DelayFit>, ModelError> {
        let header = self.header();
        let l = self.level(level)?;
        let timing = header.storage.timing_level;
        if level == timing {
            return Ok(None);
        }
        let reference = self.response(timing)?;
        let (df, [lo, hi]) = (header.grid.df_hz, header.grid.band);
        let mut lines = Vec::new();
        if l.random.is_some() {
            let (drive, cross) = (self.drive_matrix(level)?, self.cross_matrix(level)?);
            let d = drive.n();
            for (b, f) in header.grid.frequencies().into_iter().enumerate() {
                let predicted: Vec<C64> = reference
                    .frf
                    .line(b)
                    .chunks_exact(d)
                    .flat_map(|h| {
                        let drive = &drive;
                        (0..d).map(move |j| (0..d).map(|k| h[k] * drive.get(b, k, j)).sum())
                    })
                    .collect();
                lines.extend(term(predicted.iter().zip(cross.line(b))).map(|c| (f, c)));
            }
            return Ok(search(&lines, limit_s(df)));
        }
        // A point of a sine window or a pulse's line, with the drives' spectrum there.
        let d = header.drives().len();
        let mut point = |f: f64, drive: &[C64], response: &[C64]| {
            // The nearest line, the lower of two as near.
            let k = (f / df - 0.5).ceil();
            if f < lo as f64 * df || f > (hi - 1) as f64 * df {
                return;
            }
            let h = reference.frf.line(k as usize - lo);
            let predicted: Vec<C64> = h
                .chunks_exact(d)
                .map(|h| h.iter().zip(drive).map(|(h, x)| h * x).sum())
                .collect();
            lines.extend(term(predicted.iter().zip(response)).map(|c| (f, c)));
        };
        let g = header.gauges().len();
        for w in l.sine_windows.iter().flatten() {
            let column = header.drives().iter().position(|r| r.channel == w.drive);
            let (f, volts) = (self.f64s(&w.frequency)?, self.c64s(&w.drive_voltage)?);
            let response = self.c64s(&w.response)?;
            for ((f, volts), response) in f.iter().zip(volts).zip(response.chunks_exact(g)) {
                let mut drive = vec![C64::new(0.0, 0.0); d];
                drive[column.unwrap_or(0)] = volts;
                point(*f, &drive, response);
            }
        }
        if let Some(p) = &l.pulse {
            let (response, drive) = (
                self.c64s(&p.response_spectra)?,
                self.c64s(&p.drive_spectra)?,
            );
            let points = p.response_spectra.shape[1];
            for (k, (drive, response)) in
                (drive.chunks_exact(d).zip(response.chunks_exact(g))).enumerate()
            {
                point((k % points) as f64 * p.df_hz, drive, response);
            }
        }
        Ok(search(&lines, limit_s(df)))
    }
}

/// The fit over lines that are each a frequency and `w c / |c|`, sought within `limit_s` of zero.
/// Lines may come in any order.
pub(crate) fn search(lines: &[(f64, C64)], limit_s: f64) -> Option<DelayFit> {
    let total: f64 = lines.iter().map(|(_, c)| c.norm()).sum();
    if total.is_nan() || total <= 0.0 {
        return None;
    }
    let score = |d: f64| {
        let turned = |(f, c): &(f64, C64)| c * C64::from_polar(1.0, 2.0 * PI * f * d);
        lines.iter().map(turned).sum::<C64>().norm() / total
    };
    let zero = DelayFit {
        fitted_s: 0.0,
        strength: score(0.0).min(1.0),
    };
    let low = lines.iter().map(|l| l.0).fold(f64::INFINITY, f64::min);
    let high = lines.iter().map(|l| l.0).fold(f64::NEG_INFINITY, f64::max);
    if high <= low {
        return Some(zero);
    }
    // The peak in delay is 2 / span wide, so eight steps to 1 / span cannot step over it.
    let step = 1.0 / (8.0 * (high - low));
    let steps = (limit_s / step).floor() as i64;
    // One turn a step for each line: the scan is most of a check's time.
    let turns: Vec<C64> = lines
        .iter()
        .map(|(f, _)| C64::from_polar(1.0, 2.0 * PI * f * step))
        .collect();
    let mut best = (0.0, zero.strength);
    for side in [1.0, -1.0] {
        let mut now: Vec<C64> = lines.iter().map(|(_, c)| *c).collect();
        for k in 1..=steps {
            let mut sum = C64::default();
            for (x, turn) in now.iter_mut().zip(&turns) {
                *x *= C64::new(turn.re, side * turn.im);
                sum += *x;
            }
            let s = sum.norm() / total;
            if s > best.1 + ROUNDING {
                best = (side * k as f64 * step, s);
            }
        }
    }
    // Golden section inside the step on each side.
    let shrink = (5f64.sqrt() - 1.0) / 2.0;
    let (mut lo, mut hi) = ((best.0 - step).max(-limit_s), (best.0 + step).min(limit_s));
    let (mut a, mut b) = (hi - shrink * (hi - lo), lo + shrink * (hi - lo));
    let (mut sa, mut sb) = (score(a), score(b));
    for _ in 0..40 {
        if sa >= sb {
            (hi, b, sb) = (b, a, sa);
            a = hi - shrink * (hi - lo);
            sa = score(a);
        } else {
            (lo, a, sa) = (a, b, sb);
            b = lo + shrink * (hi - lo);
            sb = score(b);
        }
    }
    let d = 0.5 * (lo + hi);
    let s = score(d);
    // Two equal responses have no delay, and rounding must not give them one.
    let (fitted_s, strength) = if s > best.1 + ROUNDING { (d, s) } else { best };
    Some(DelayFit {
        fitted_s,
        strength: strength.min(1.0),
    })
}

/// One standard error of a delay fitted to `lines`, seconds: that of a line through their phases,
/// each weighed as the fit weighs it, from what the fit leaves of each.
pub(crate) fn error_s(lines: &[(f64, C64)], fitted_s: f64) -> f64 {
    let turned = |(f, c): &(f64, C64)| c * C64::from_polar(1.0, 2.0 * PI * f * fitted_s);
    let common = lines.iter().map(turned).sum::<C64>().conj();
    let total: f64 = lines.iter().map(|(_, c)| c.norm()).sum();
    let mean = lines.iter().map(|(f, c)| f * c.norm()).sum::<f64>() / total;
    let (mut spread, mut left) = (0.0, 0.0);
    for line in lines {
        let (w, x) = (line.1.norm(), 2.0 * PI * (line.0 - mean));
        spread += w * x * x;
        left += (w * x * (turned(line) * common).arg()).powi(2);
    }
    // One line alone has no slope, and tells no delay.
    if spread > 0.0 {
        left.sqrt() / spread
    } else {
        f64::INFINITY
    }
}
