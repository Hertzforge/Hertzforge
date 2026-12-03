//! `matrix`: the fixed-model regularized inverse iteration, the default law.
//!
//! ```text
//! D_0     = s Z R                    s = 10^(start_scale_db / 20)
//! D_{k+1} = D_k + g Z (R - Y_k)      on trusted lines inside the band
//! ```
//!
//! `Z` is the per-line inverse by shape of [`crate::inverse`], with the
//! control weights, and with an untrusted control's weight set to zero on
//! that line (the mask across a matrix: a square line with one untrusted
//! control is solved least-norm over the others). A line with no trusted
//! control, and every line outside the band, keeps the drive in force, and so
//! does a line whose matrix gives no inverse ([`crate::inverse::Dropped`]),
//! counted in the step's `dropped_lines`. Then the growth clamps of
//! [`crate::clamp`].
//!
//! With the model's eigenvalue `lambda = rho e^{j phi}` (structure over
//! model) the error on a line falls as `|1 - g lambda|` per play, which is
//! under 1 only for `0 < g < 2 cos(phi) / rho`: no gain converges where the
//! model's phase is 90 degrees or more out (`mimo_twr_gain_limit_*`).

use crate::clamp::GrowthLimits;
use crate::inverse::{mat_vec, tikhonov_mu, try_line_inverse, Regularization};
use crate::law::{check_gain, iterate_with, seed_with, Context, Prepared, RecordLaw, Step};
use crate::model::{Model, ModelGrid};
use crate::refusal::Refusal;
use crate::C64;

/// The law's id.
pub const ID: &str = "matrix";

/// `matrix`'s parameters.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct MatrixParams {
    /// `g`, 0.05 to 1.
    pub gain: f64,
    /// Truncation or Tikhonov.
    pub regularization: Regularization,
    /// The first drive's back-off, -12 to 0 dB.
    pub start_scale_db: f64,
    /// The growth clamps.
    pub limits: GrowthLimits,
}

impl Default for MatrixParams {
    fn default() -> Self {
        MatrixParams {
            gain: 0.5,
            regularization: Regularization::Tikhonov { floor: 0.05 },
            start_scale_db: 0.0,
            limits: GrowthLimits::default(),
        }
    }
}

/// `matrix` built for one setup.
#[derive(Clone, Debug)]
pub struct MatrixLaw {
    p: Prepared,
    params: MatrixParams,
    mu: f64,
}

impl MatrixLaw {
    /// Build the law, refusing a parameter, a model or a context by name.
    pub fn new(model: &Model, ctx: &Context, params: MatrixParams) -> Result<Self, Refusal> {
        check_gain(params.gain, params.start_scale_db)?;
        params.regularization.check()?;
        params.limits.check()?;
        let p = Prepared::new(model, ctx)?;
        let mu = tikhonov_mu(&p.grid, p.band_hz, &p.sqrt_w, params.regularization)?;
        Ok(MatrixLaw { p, params, mu })
    }

    /// The model it inverts.
    pub fn model_grid(&self) -> &ModelGrid {
        &self.p.grid
    }

    /// Put new values on the model's grid lines from `first` (see
    /// [`ModelGrid::replace_lines`]) and set the Tikhonov floor again from
    /// the model, as [`MatrixLaw::new`] sets it. The grid is changed in
    /// place (no second copy is made); values of the wrong size or not
    /// finite are refused before anything changes.
    pub fn replace_model_lines(&mut self, first: usize, values: &[C64]) -> Result<(), Refusal> {
        self.p.grid.replace_lines(first, values)?;
        self.mu = tikhonov_mu(
            &self.p.grid,
            self.p.band_hz,
            &self.p.sqrt_w,
            self.params.regularization,
        )?;
        Ok(())
    }

    /// The step on one line, `Z x`; `false`, and the line counted in
    /// `dropped`, where the line gives no inverse.
    fn line(
        &self,
        h: &[C64],
        w: &[f64],
        x: &[C64],
        out: &mut [C64],
        dropped: &mut usize,
    ) -> Result<bool, Refusal> {
        let (n, m) = (self.p.n(), self.p.m());
        match try_line_inverse(h, n, m, w, self.params.regularization, self.mu)? {
            Ok(inv) => {
                mat_vec(&inv.z, m, n, x, out);
                Ok(true)
            }
            Err(_) => {
                *dropped += 1;
                Ok(false)
            }
        }
    }
}

impl RecordLaw for MatrixLaw {
    fn id(&self) -> &'static str {
        ID
    }

    fn controls(&self) -> usize {
        self.p.n()
    }

    fn drives(&self) -> usize {
        self.p.m()
    }

    fn seed(&self, reference: &[f64]) -> Result<Step, Refusal> {
        let scale = 10f64.powf(self.params.start_scale_db / 20.0);
        let mut dropped = 0;
        let mut step = seed_with(&self.p, reference, scale, &mut |_, h, w, r, d| {
            self.line(h, w, r, d, &mut dropped)
        })?;
        step.dropped_lines = dropped;
        Ok(step)
    }

    fn iterate(&self, reference: &[f64], response: &[f64], drive: &[f64]) -> Result<Step, Refusal> {
        let g = self.params.gain;
        let mut dropped = 0;
        let mut step = iterate_with(
            &self.p,
            &self.params.limits,
            reference,
            response,
            drive,
            &mut |_, h, w, e, d| {
                if !self.line(h, w, e, d, &mut dropped)? {
                    return Ok(false);
                }
                for v in d.iter_mut() {
                    *v *= g;
                }
                Ok(true)
            },
        )?;
        step.dropped_lines = dropped;
        Ok(step)
    }
}
