//! Identification on the grid: the excitation, the pipeline lag measured on
//! the first record, and the model from the map's spectral estimator
//! (`hertzforge_mimo_random::estimate::SdmEstimator`) and linear algebra
//! (`hertzforge_sdm::linalg`): H1, multiple coherence, the trusted mask and
//! the condition number by line.

use crate::limits::MAX_GRID_POINTS;
use crate::setup::Model;
use hertzforge_mimo_random::estimate::{lag_scores, SdmEstimator};
use hertzforge_mimo_twr_law_math::spectrum::irfft;
use hertzforge_sdm::linalg::{condition_numbers, h1_frf, multiple_coherence, Regularization};
use hertzforge_sdm::{MatrixStack, C64};

/// The excitation's ends fade in and out over this many seconds.
pub const EXCITATION_FADE_S: f64 = 0.05;

/// The grid's points: the setting, or the smallest power of two whose
/// spacing at `fs_hz` is 1 Hz or finer, at most [`MAX_GRID_POINTS`].
pub fn grid_points(setting: Option<usize>, fs_hz: f64) -> Result<usize, String> {
    match setting {
        Some(n) if n >= 16 && n.is_power_of_two() && n <= MAX_GRID_POINTS => Ok(n),
        Some(n) => Err(format!(
            "the grid has {n} points; a power of two from 16 to {MAX_GRID_POINTS} is needed"
        )),
        None => {
            let n = (fs_hz.ceil() as usize).next_power_of_two();
            Ok(n.clamp(16, MAX_GRID_POINTS))
        }
    }
}

/// The grid's lines inside the band `lo..=hi` Hz, first and last.
pub fn band_lines(nfft: usize, fs_hz: f64, lo_hz: f64, hi_hz: f64) -> (usize, usize) {
    let df = fs_hz / nfft as f64;
    let first = ((lo_hz / df).ceil() as usize).max(1);
    let last = ((hi_hz / df).floor() as usize).min(nfft / 2);
    (first, last.max(first))
}

/// A small, fixed generator: the excitation is the same on every run of the
/// same setup.
struct XorShift(u64);

impl XorShift {
    fn next_f64(&mut self) -> f64 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.0 = x;
        ((x >> 11) as f64 + 0.5) / (1u64 << 53) as f64
    }

    fn gauss(&mut self) -> f64 {
        let (u, v) = (self.next_f64(), self.next_f64());
        (-2.0 * u.ln()).sqrt() * (2.0 * std::f64::consts::PI * v).cos()
    }
}

/// Independent band-limited random on each drive: `len` frames (a power of
/// two), Gaussian lines inside `lo..=hi` Hz and nothing outside, the ends
/// faded over [`EXCITATION_FADE_S`], drive `d` at `rms[d]` volts rms.
pub fn excitation(
    len: usize,
    fs_hz: f64,
    band_hz: (f64, f64),
    rms: &[f64],
    seed: u64,
) -> Vec<Vec<f64>> {
    let (lo, hi) = band_lines(len, fs_hz, band_hz.0, band_hz.1);
    let fade = ((EXCITATION_FADE_S * fs_hz) as usize).clamp(1, len / 4);
    rms.iter()
        .enumerate()
        .map(|(d, &level)| {
            let mut g = XorShift(seed ^ (0x9e37_79b9_7f4a_7c15u64.wrapping_mul(d as u64 + 1)) | 1);
            let mut half = vec![C64::new(0.0, 0.0); len / 2 + 1];
            for v in half.iter_mut().take(hi + 1).skip(lo) {
                *v = C64::new(g.gauss(), g.gauss());
            }
            let mut x = irfft(&half, len).unwrap_or_else(|_| vec![0.0; len]);
            for i in 0..fade {
                let w = 0.5 - 0.5 * (std::f64::consts::PI * i as f64 / fade as f64).cos();
                x[i] *= w;
                x[len - 1 - i] *= w;
            }
            let r = rms_about_mean(&x);
            let k = if r > 0.0 { level / r } else { 0.0 };
            x.iter_mut().for_each(|v| *v *= k);
            x
        })
        .collect()
}

/// The rms of `x` about its mean.
pub fn rms_about_mean(x: &[f64]) -> f64 {
    if x.is_empty() {
        return 0.0;
    }
    let n = x.len() as f64;
    let m = x.iter().sum::<f64>() / n;
    (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / n).sqrt()
}

/// The pipeline lag, measured on a broadband record: the lag in
/// `0..=max_lag` whose cross-correlation of every response row with every
/// drive, summed (each drive scored by `lag_scores` over every response), is
/// highest. `rows` are the raw input rows with the quiet lead-in of `quiet`
/// frames before the record; `drives` the records played. `None` when no
/// score is above zero or the record is too short to search.
pub fn measure_lag(
    rows: &[&[f64]],
    drives: &[&[f64]],
    quiet: usize,
    max_lag: usize,
) -> Option<usize> {
    let len = drives.first()?.len();
    if len <= 2 * max_lag {
        return None;
    }
    let w = len - max_lag;
    let windows: Vec<&[f64]> = rows
        .iter()
        .filter(|r| r.len() >= quiet + max_lag + w)
        .map(|r| &r[quiet + max_lag..quiet + max_lag + w])
        .collect();
    if windows.is_empty() {
        return None;
    }
    let mut total = vec![0.0; max_lag + 1];
    for d in drives {
        for (t, s) in total
            .iter_mut()
            .zip(lag_scores(&windows, &d[..w + max_lag], max_lag))
        {
            *t += s;
        }
    }
    let (best, score) = total
        .iter()
        .enumerate()
        .fold((0, 0.0), |b, (i, &s)| if s > b.1 { (i, s) } else { b });
    (score > 0.0).then_some(best)
}

/// The rows of `raw` aligned to the record: frame `k` of the record is
/// `raw[quiet + lag + k]`, zero past what was read.
pub fn aligned(raw: &[f64], quiet: usize, lag: usize, len: usize) -> Vec<f64> {
    let start = quiet + lag;
    (0..len)
        .map(|k| raw.get(start + k).copied().unwrap_or(0.0))
        .collect()
}

/// What identification measured beyond the model.
#[derive(Debug, Clone, PartialEq)]
pub struct Identified {
    pub model: Model,
    /// The Welch blocks averaged.
    pub blocks: usize,
    /// Each control's share of the band's lines it trusts, 0 to 1.
    pub trusted_share: Vec<f64>,
}

/// The model of `controls` and `limits` (aligned response records, in that
/// order) on `drives`, on a grid of `nfft` points over the band lines
/// `band`, each control's line trusted where its multiple coherence is at
/// `coherence_floor` or over.
#[allow(clippy::too_many_arguments)]
pub fn model_of(
    responses: &[&[f64]],
    controls: usize,
    drives: &[&[f64]],
    fs_hz: f64,
    nfft: usize,
    overlap: f64,
    band: (usize, usize),
    coherence_floor: f64,
) -> Result<Identified, String> {
    let nr = responses.len();
    let nl = nr - controls;
    let nd = drives.len();
    let est = SdmEstimator::new(nfft, fs_hz, overlap, band).estimate(responses, nr, drives);
    let lines = nfft / 2 + 1;
    let la = |e: hertzforge_sdm::linalg::LinalgError| format!("the identification's algebra: {e}");
    let h = h1_frf(&est.g_rd, &est.g_dd, Regularization::None).map_err(la)?;
    let coh =
        multiple_coherence(&est.g_cc, &est.g_rd, &est.g_dd, Regularization::None).map_err(la)?;
    let mut response = MatrixStack::zeros(lines, controls, nd);
    let mut limit_response = MatrixStack::zeros(if nl == 0 { 0 } else { lines }, nl, nd);
    let mut coherence = vec![0.0; controls * lines];
    let mut limit_coherence = vec![0.0; nl * lines];
    let mut trusted = vec![false; controls * lines];
    for k in band.0..=band.1.min(lines - 1) {
        for r in 0..nr {
            let g = coh[k * nr + r];
            let g = if g.is_finite() {
                g.clamp(0.0, 1.0)
            } else {
                0.0
            };
            for d in 0..nd {
                let v = h.get(k, r, d);
                let v = if v.re.is_finite() && v.im.is_finite() {
                    v
                } else {
                    C64::new(0.0, 0.0)
                };
                if r < controls {
                    response.set(k, r, d, v);
                } else {
                    limit_response.set(k, r - controls, d, v);
                }
            }
            if r < controls {
                coherence[r * lines + k] = g;
                trusted[r * lines + k] = g >= coherence_floor;
            } else {
                limit_coherence[(r - controls) * lines + k] = g;
            }
        }
    }
    let condition: Vec<f64> = condition_numbers(&response)
        .map_err(la)?
        .into_iter()
        .map(|c| {
            if c.is_finite() {
                c.max(1.0)
            } else {
                f64::INFINITY
            }
        })
        .collect();
    let in_band = (band.1.min(lines - 1) + 1 - band.0) as f64;
    let trusted_share = (0..controls)
        .map(|c| {
            (band.0..=band.1.min(lines - 1))
                .filter(|&k| trusted[c * lines + k])
                .count() as f64
                / in_band
        })
        .collect();
    Ok(Identified {
        model: Model {
            grid_df_hz: fs_hz / nfft as f64,
            response,
            limit_response,
            coherence,
            limit_coherence,
            trusted,
            coherence_floor: Some(coherence_floor),
            condition,
        },
        blocks: est.frames,
        trusted_share,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mimo_twr_the_grid_is_the_setting_or_the_first_at_one_hertz() {
        assert_eq!(grid_points(None, 8192.0).unwrap(), 8192);
        assert_eq!(grid_points(None, 12800.0).unwrap(), 16384);
        assert_eq!(grid_points(Some(2048), 8192.0).unwrap(), 2048);
        assert!(grid_points(Some(1000), 8192.0).is_err());
        assert_eq!(band_lines(2048, 8192.0, 10.0, 2000.0), (3, 500));
    }

    #[test]
    fn mimo_twr_the_lag_is_found_on_independent_drives() {
        let (len, quiet, lag) = (16384, 512, 37);
        let d = excitation(len, 8192.0, (10.0, 2000.0), &[1.0, 0.5], 7);
        // Two responses, each a mix of both drives, `lag` frames late.
        let rows: Vec<Vec<f64>> = (0..2)
            .map(|r| {
                let mut row = vec![0.0; quiet + len + quiet];
                for k in 0..len {
                    row[quiet + lag + k] = d[0][k] * (1.0 + r as f64) - 0.7 * d[1][k];
                }
                row
            })
            .collect();
        let rr: Vec<&[f64]> = rows.iter().map(|r| r.as_slice()).collect();
        let dd: Vec<&[f64]> = d.iter().map(|r| r.as_slice()).collect();
        assert_eq!(measure_lag(&rr, &dd, quiet, quiet), Some(lag));
        assert!((rms_about_mean(&d[1]) - 0.5).abs() < 1e-12);
    }
}
