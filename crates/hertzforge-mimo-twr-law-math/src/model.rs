//! The identification's model on its own grid, and its interpolation to a
//! record line.
//!
//! # Interpolation: magnitude and unwrapped phase
//!
//! Each element of the model is interpolated linearly in magnitude and in
//! phase unwrapped along the grid, between the two grid lines around the
//! record line. Why this and not linear in the real and imaginary parts: a
//! transport delay `tau` is a phase that falls linearly with frequency,
//! `exp(-j 2 pi f tau)`, and every path from a shaker to a control carries
//! one (the station's output lag at the least). Magnitude and unwrapped
//! phase reproduce a delay exactly at every record line as long as the phase
//! moves less than half a turn per grid line (`tau < 1 / (2 df)`, 0.5 s on a
//! 1 Hz grid); linear complex interpolation cuts the chord of the circle and
//! loses magnitude, by `1 - cos(pi df tau)` at the midpoint
//! (`mimo_twr_interpolation_reproduces_a_known_delay` measures both). The
//! price is the phase of an element whose magnitude passes through zero
//! between two grid lines, which unwrapping cannot place; a line there has a
//! magnitude near zero in both forms.
//!
//! The model is held once, on its grid (`lines x controls x drives`); a
//! record line's matrix is formed by [`ModelGrid::response_at`] into a buffer
//! the caller owns and reuses, so no matrix is ever held per record line.

use crate::refusal::Refusal;
use crate::C64;
use std::f64::consts::TAU;

/// The identification's model as the controller gives it to a law.
#[derive(Clone, Debug, PartialEq)]
pub struct Model {
    /// Grid spacing, Hz. Grid line `k` is at `k * df_hz`, from 0 Hz.
    pub df_hz: f64,
    /// Grid lines.
    pub lines: usize,
    /// Controls (rows).
    pub controls: usize,
    /// Drives (columns).
    pub drives: usize,
    /// Response over drive, `lines x controls x drives`, row-major per line:
    /// line `k`, control `i`, drive `j` at `[(k * controls + i) * drives + j]`.
    pub response: Vec<C64>,
    /// Whether each control is trusted on each grid line (its multiple
    /// coherence above the floor): control `c`, line `k` at
    /// `[c * lines + k]`.
    pub trusted: Vec<bool>,
}

impl Model {
    /// Check the model's shape and values.
    pub fn check(&self) -> Result<(), Refusal> {
        if !(self.df_hz.is_finite() && self.df_hz > 0.0) {
            return Err(Refusal::Model(format!(
                "grid spacing {} Hz is not finite and positive",
                self.df_hz
            )));
        }
        if self.lines < 2 {
            return Err(Refusal::Model(format!(
                "{} grid lines; at least 2 are needed",
                self.lines
            )));
        }
        if self.controls == 0 || self.drives == 0 {
            return Err(Refusal::Model(format!(
                "{} controls by {} drives",
                self.controls, self.drives
            )));
        }
        let size = self.lines * self.controls * self.drives;
        if self.response.len() != size {
            return Err(Refusal::Model(format!(
                "response holds {} values, {size} expected",
                self.response.len()
            )));
        }
        if self.trusted.len() != self.lines * self.controls {
            return Err(Refusal::Model(format!(
                "trust mask holds {} values, {} expected",
                self.trusted.len(),
                self.lines * self.controls
            )));
        }
        if !self
            .response
            .iter()
            .all(|v| v.re.is_finite() && v.im.is_finite())
        {
            return Err(Refusal::NonFinite { what: "model" });
        }
        Ok(())
    }

    /// The highest frequency on the grid, Hz.
    pub fn top_hz(&self) -> f64 {
        (self.lines - 1) as f64 * self.df_hz
    }
}

/// The model prepared for interpolation: magnitude and unwrapped phase per
/// element on the grid, and the trust mask.
#[derive(Clone, Debug)]
pub struct ModelGrid {
    df_hz: f64,
    lines: usize,
    controls: usize,
    drives: usize,
    mag: Vec<f64>,
    phase: Vec<f64>,
    trusted: Vec<bool>,
}

impl ModelGrid {
    /// Prepare a checked model: magnitude and phase per element, the phase
    /// unwrapped along the grid so that it moves less than half a turn from
    /// one grid line to the next.
    pub fn new(model: &Model) -> Result<Self, Refusal> {
        model.check()?;
        let (l, n, m) = (model.lines, model.controls, model.drives);
        let size = n * m;
        let mut mag = vec![0.0; l * size];
        let mut phase = vec![0.0; l * size];
        for e in 0..size {
            let mut prev = 0.0f64;
            for k in 0..l {
                let h = model.response[k * size + e];
                mag[k * size + e] = h.norm();
                let mut p = h.im.atan2(h.re);
                if k > 0 {
                    p += TAU * ((prev - p) / TAU).round();
                }
                phase[k * size + e] = p;
                prev = p;
            }
        }
        Ok(ModelGrid {
            df_hz: model.df_hz,
            lines: l,
            controls: n,
            drives: m,
            mag,
            phase,
            trusted: model.trusted.clone(),
        })
    }

    /// Controls (rows).
    pub fn controls(&self) -> usize {
        self.controls
    }

    /// Drives (columns).
    pub fn drives(&self) -> usize {
        self.drives
    }

    /// Grid spacing, Hz.
    pub fn df_hz(&self) -> f64 {
        self.df_hz
    }

    /// Grid lines.
    pub fn lines(&self) -> usize {
        self.lines
    }

    /// The two grid lines around `f_hz` and the weight of the upper one. A
    /// frequency past the last grid line is held at the last.
    pub fn bracket(&self, f_hz: f64) -> (usize, usize, f64) {
        let pos = (f_hz / self.df_hz).max(0.0);
        let lo = (pos.floor() as usize).min(self.lines - 1);
        if lo >= self.lines - 1 {
            return (self.lines - 1, self.lines - 1, 0.0);
        }
        (lo, lo + 1, pos - lo as f64)
    }

    /// The model's matrix at `f_hz` into `out` (`controls x drives`,
    /// row-major): magnitude and unwrapped phase interpolated linearly.
    pub fn response_at(&self, f_hz: f64, out: &mut [C64]) {
        let (lo, hi, t) = self.bracket(f_hz);
        let size = self.controls * self.drives;
        for (e, o) in out.iter_mut().enumerate().take(size) {
            let a = lo * size + e;
            let b = hi * size + e;
            let mag = self.mag[a] + t * (self.mag[b] - self.mag[a]);
            let ph = self.phase[a] + t * (self.phase[b] - self.phase[a]);
            *o = C64::from_polar(mag, ph);
        }
    }

    /// The model's matrix on grid line `k` (no interpolation).
    pub fn response_on_grid(&self, k: usize, out: &mut [C64]) {
        self.response_at(k as f64 * self.df_hz, out);
    }

    /// Put `values` (`count x controls x drives`, row-major per line) on the
    /// grid lines from `first`: magnitude and phase, the phase unwrapped
    /// against the line before, and every later line's phase moved by whole
    /// turns so it stays within half a turn of the line before it. The
    /// values must be finite.
    pub fn replace_lines(&mut self, first: usize, values: &[C64]) -> Result<(), Refusal> {
        let size = self.controls * self.drives;
        if size == 0
            || !values.len().is_multiple_of(size)
            || first + values.len() / size > self.lines
        {
            return Err(Refusal::Model(format!(
                "{} values from grid line {first} on a grid of {} lines of {size}",
                values.len(),
                self.lines
            )));
        }
        if values
            .iter()
            .any(|v| !(v.re.is_finite() && v.im.is_finite()))
        {
            return Err(Refusal::NonFinite { what: "model" });
        }
        let count = values.len() / size;
        for e in 0..size {
            for k in first..self.lines {
                let a = k * size + e;
                let prev = if k > 0 {
                    Some(self.phase[a - size])
                } else {
                    None
                };
                if k < first + count {
                    let h = values[(k - first) * size + e];
                    self.mag[a] = h.norm();
                    let mut p = h.im.atan2(h.re);
                    if let Some(prev) = prev {
                        p += TAU * ((prev - p) / TAU).round();
                    }
                    self.phase[a] = p;
                } else if let Some(prev) = prev {
                    let p = self.phase[a];
                    self.phase[a] = p + TAU * ((prev - p) / TAU).round();
                }
            }
        }
        Ok(())
    }

    /// Whether control `c` is trusted at `f_hz`: both grid lines around it
    /// are trusted (a record line between a trusted and an untrusted grid
    /// line is not).
    pub fn trusted_at(&self, f_hz: f64, c: usize) -> bool {
        let (lo, hi, _) = self.bracket(f_hz);
        self.trusted[c * self.lines + lo] && self.trusted[c * self.lines + hi]
    }
}
