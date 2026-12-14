//! The walk over a record's lines that every frequency-domain MIMO TWR law
//! shares, so a law is written as what it does on one line.
//!
//! [`LineWalk::seed`] transforms the reference, and on each record line in
//! the band where at least one control is trusted it interpolates the model
//! to that line's frequency, hands the law the line's controls-by-drives
//! matrix, the square roots of the control weights (zero for a control not
//! trusted there) and the controls' spectra, and takes back the drives'
//! spectra; it transforms the drive back. [`LineWalk::iterate`] does the same
//! with the error `R - Y`, adds the law's step to the drive in force line by
//! line, and applies the growth clamps per line and on each drive's peak.
//! The matrix of a line is formed, used and dropped: nothing is held per
//! record line but one spectrum per channel.
//!
//! This is the walk the built-in laws use, step for step, so a law written
//! on it and a built-in law that does the same on a line give the same
//! drive.

use super::math::clamp::{clamp_line, clamp_peak};
use super::math::spectrum::{channels_irfft, channels_rfft, valid_len};
use super::{Context, GrowthLimits, Model, ModelGrid, Refusal, Step, C64};

const ZERO: C64 = C64::new(0.0, 0.0);

/// The model on its grid with the rate, the band and the weights, checked
/// once for the run.
#[derive(Debug, Clone)]
pub struct LineWalk {
    grid: ModelGrid,
    fs_hz: f64,
    band_hz: (f64, f64),
    sqrt_w: Vec<f64>,
}

fn record_len(what: &'static str, x: &[f64], channels: usize) -> Result<usize, Refusal> {
    if channels == 0 || !x.len().is_multiple_of(channels) || !valid_len(x.len() / channels) {
        return Err(Refusal::RecordLength { what, len: x.len() });
    }
    if !x.iter().all(|v| v.is_finite()) {
        return Err(Refusal::NonFinite { what });
    }
    Ok(x.len() / channels)
}

impl LineWalk {
    /// Check the model and the context: the grid, a rate above 0, a band
    /// inside the rate's half that the grid covers, and one weight per
    /// control (0 or more, not all 0).
    pub fn new(model: &Model, ctx: &Context) -> Result<Self, Refusal> {
        let grid = ModelGrid::new(model)?;
        if !(ctx.fs_hz.is_finite() && ctx.fs_hz > 0.0) {
            return Err(Refusal::Rate(ctx.fs_hz));
        }
        let (lo, hi) = ctx.band_hz;
        if !(lo.is_finite() && hi.is_finite() && lo >= 0.0 && hi > lo && hi <= ctx.fs_hz / 2.0) {
            return Err(Refusal::Band {
                lo_hz: lo,
                hi_hz: hi,
            });
        }
        if model.top_hz() < hi.min(ctx.fs_hz / 2.0) - model.df_hz {
            return Err(Refusal::Model(format!(
                "the grid ends at {} Hz, under the band's top {hi} Hz",
                model.top_hz()
            )));
        }
        if ctx.weights.len() != model.controls {
            return Err(Refusal::Weights(format!(
                "{} weights for {} controls",
                ctx.weights.len(),
                model.controls
            )));
        }
        if ctx.weights.iter().any(|w| !w.is_finite() || *w < 0.0) {
            return Err(Refusal::Weights(
                "a weight is negative or not finite".into(),
            ));
        }
        if ctx.weights.iter().all(|w| *w == 0.0) {
            return Err(Refusal::Weights("every weight is zero".into()));
        }
        Ok(LineWalk {
            grid,
            fs_hz: ctx.fs_hz,
            band_hz: ctx.band_hz,
            sqrt_w: ctx.weights.iter().map(|w| w.sqrt()).collect(),
        })
    }

    /// The model on its grid: its interpolation and its grid lines.
    pub fn grid(&self) -> &ModelGrid {
        &self.grid
    }

    /// Control channels.
    pub fn controls(&self) -> usize {
        self.grid.controls()
    }

    /// Drives.
    pub fn drives(&self) -> usize {
        self.grid.drives()
    }

    /// The square roots of the control weights.
    pub fn sqrt_weights(&self) -> &[f64] {
        &self.sqrt_w
    }

    /// Whether `f_hz` is inside the band.
    pub fn in_band(&self, f_hz: f64) -> bool {
        f_hz >= self.band_hz.0 && f_hz <= self.band_hz.1
    }

    /// The band's grid lines, in order: what a law that sets a scale from
    /// the band's largest response (a Tikhonov floor) reads.
    pub fn band_grid_lines(&self) -> impl Iterator<Item = (usize, f64)> + '_ {
        (0..self.grid.lines())
            .map(|k| (k, k as f64 * self.grid.df_hz()))
            .filter(|(_, f)| self.in_band(*f))
    }

    fn line_weights(&self, f: f64, out: &mut [f64]) -> bool {
        let mut any = false;
        for (c, o) in out.iter_mut().enumerate() {
            *o = if self.grid.trusted_at(f, c) {
                self.sqrt_w[c]
            } else {
                0.0
            };
            any |= *o > 0.0;
        }
        any
    }

    /// The first drive: `scale x step(R)` on each line in the band with a
    /// trusted control, zero elsewhere. `step(f_hz, h, sqrt_w, r, d)` is
    /// given the line's frequency, its `controls x drives` matrix (row-major),
    /// the weights' square roots (0 where a control is not trusted) and the
    /// controls' reference spectra; it writes the drives' spectra into `d`
    /// (zeroed) and returns whether it changed the line.
    pub fn seed<F>(&self, reference: &[f64], scale: f64, mut step: F) -> Result<Step, Refusal>
    where
        F: FnMut(f64, &[C64], &[f64], &[C64], &mut [C64]) -> Result<bool, Refusal>,
    {
        let (n, m) = (self.controls(), self.drives());
        let nr = record_len("reference", reference, n)?;
        let lines = nr / 2 + 1;
        let r = channels_rfft(reference, n, nr)?;
        let mut d = vec![ZERO; m * lines];
        let mut h = vec![ZERO; n * m];
        let mut w = vec![0.0; n];
        let mut rv = vec![ZERO; n];
        let mut dv = vec![ZERO; m];
        let mut corrected = 0;
        for k in 0..lines {
            let f = k as f64 * self.fs_hz / nr as f64;
            if !self.in_band(f) || !self.line_weights(f, &mut w) {
                continue;
            }
            self.grid.response_at(f, &mut h);
            for c in 0..n {
                rv[c] = r[c * lines + k];
            }
            dv.fill(ZERO);
            if step(f, &h, &w, &rv, &mut dv)? {
                corrected += 1;
                for j in 0..m {
                    d[j * lines + k] = dv[j] * scale;
                }
            }
        }
        Ok(Step {
            drive: channels_irfft(&d, m, nr)?,
            corrected_lines: corrected,
            clamped_lines: 0,
            dropped_lines: 0,
            peak_scale: vec![1.0; m],
        })
    }

    /// The next drive: `D+ = D + step(R - Y)` on each line in the band with
    /// a trusted control, the drive in force held elsewhere, then the growth
    /// clamps of `limits`. `step` is as for [`LineWalk::seed`], given the
    /// error's spectra in place of the reference's; it writes the change.
    pub fn iterate<F>(
        &self,
        limits: &GrowthLimits,
        reference: &[f64],
        response: &[f64],
        drive: &[f64],
        mut step: F,
    ) -> Result<Step, Refusal>
    where
        F: FnMut(f64, &[C64], &[f64], &[C64], &mut [C64]) -> Result<bool, Refusal>,
    {
        let (n, m) = (self.controls(), self.drives());
        let nr = record_len("reference", reference, n)?;
        if record_len("response", response, n)? != nr {
            return Err(Refusal::RecordLength {
                what: "response",
                len: response.len(),
            });
        }
        if record_len("drive", drive, m)? != nr {
            return Err(Refusal::RecordLength {
                what: "drive",
                len: drive.len(),
            });
        }
        let lines = nr / 2 + 1;
        let err: Vec<f64> = reference.iter().zip(response).map(|(r, y)| r - y).collect();
        let e = channels_rfft(&err, n, nr)?;
        drop(err);
        let mut d = channels_rfft(drive, m, nr)?;
        let mut largest = 0.0f64;
        for k in 0..lines {
            let f = k as f64 * self.fs_hz / nr as f64;
            if self.in_band(f) {
                let s: f64 = (0..m).map(|j| d[j * lines + k].norm_sqr()).sum();
                largest = largest.max(s.sqrt());
            }
        }
        let base = largest * 10f64.powf(-limits.floor_db / 20.0);
        let mut h = vec![ZERO; n * m];
        let mut w = vec![0.0; n];
        let mut ev = vec![ZERO; n];
        let mut dv = vec![ZERO; m];
        let mut old = vec![ZERO; m];
        let (mut corrected, mut clamped) = (0, 0);
        for k in 0..lines {
            let f = k as f64 * self.fs_hz / nr as f64;
            if !self.in_band(f) || !self.line_weights(f, &mut w) {
                continue;
            }
            self.grid.response_at(f, &mut h);
            for c in 0..n {
                ev[c] = e[c * lines + k];
            }
            dv.fill(ZERO);
            if !step(f, &h, &w, &ev, &mut dv)? {
                continue;
            }
            corrected += 1;
            for j in 0..m {
                old[j] = d[j * lines + k];
                dv[j] += old[j];
            }
            if clamp_line(&old, &mut dv, limits.max_db_per_play, base) {
                clamped += 1;
            }
            for j in 0..m {
                d[j * lines + k] = dv[j];
            }
        }
        let mut next = channels_irfft(&d, m, nr)?;
        drop(d);
        let peak_scale = (0..m)
            .map(|j| {
                clamp_peak(
                    &drive[j * nr..(j + 1) * nr],
                    &mut next[j * nr..(j + 1) * nr],
                    limits.max_peak_db_per_play,
                )
            })
            .collect();
        Ok(Step {
            drive: next,
            corrected_lines: corrected,
            clamped_lines: clamped,
            dropped_lines: 0,
            peak_scale,
        })
    }
}
