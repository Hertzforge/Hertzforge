//! `gradient`: the drive moves along the model's adjoint of the error; no
//! inverse is formed, so nothing is amplified on an ill-conditioned line.
//!
//! ```text
//! D_0     = s a H^H W R
//! D_{k+1} = D_k + g a H^H W (R - Y_k)      a = 1 / s_max(W^(1/2) H)^2 per line
//! ```
//!
//! `W` holds the control weights, zero for a control untrusted on the line
//! (with unit weights and every control trusted this is the published
//! `D + g a H^H (R - Y)`). Only the largest singular value of the line is
//! used, to scale the step, so the strongest direction moves by `g` of its
//! error per play and a weaker direction by `g (s_i / s_max)^2`: slow in weak
//! directions, never amplified. The first drive is the same step from zero
//! at gain 1, so it reaches the reference in the strongest direction and
//! falls short in the others; that is the safe first drive with no inverse.

use crate::clamp::GrowthLimits;
use crate::inverse::{mat_h_vec, try_singular_values};
use crate::law::{check_gain, iterate_with, seed_with, Context, Prepared, RecordLaw, Step};
use crate::model::Model;
use crate::refusal::Refusal;
use crate::C64;

/// The law's id.
pub const ID: &str = "gradient";

/// `gradient`'s parameters.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct GradientParams {
    /// `g`, 0.05 to 1.
    pub gain: f64,
    /// The first drive's back-off, -12 to 0 dB.
    pub start_scale_db: f64,
    /// The growth clamps.
    pub limits: GrowthLimits,
}

impl Default for GradientParams {
    fn default() -> Self {
        GradientParams {
            gain: 0.5,
            start_scale_db: 0.0,
            limits: GrowthLimits::default(),
        }
    }
}

/// `gradient` built for one setup.
#[derive(Clone, Debug)]
pub struct GradientLaw {
    p: Prepared,
    params: GradientParams,
}

impl GradientLaw {
    /// Build the law, refusing a parameter, a model or a context by name.
    pub fn new(model: &Model, ctx: &Context, params: GradientParams) -> Result<Self, Refusal> {
        check_gain(params.gain, params.start_scale_db)?;
        params.limits.check()?;
        Ok(GradientLaw {
            p: Prepared::new(model, ctx)?,
            params,
        })
    }

    /// `scale x a H^H W x` on one line; `false`, and the line counted in
    /// `dropped`, where the line has no largest singular value above zero
    /// ([`crate::inverse::Dropped`]).
    fn line(
        &self,
        h: &[C64],
        w: &[f64],
        x: &[C64],
        scale: f64,
        out: &mut [C64],
        dropped: &mut usize,
    ) -> Result<bool, Refusal> {
        let (n, m) = (self.p.n(), self.p.m());
        let smax = match try_singular_values(h, n, m, w)? {
            Ok(s) => s.first().copied().unwrap_or(0.0),
            Err(_) => {
                *dropped += 1;
                return Ok(false);
            }
        };
        let wx: Vec<C64> = x.iter().zip(w).map(|(v, s)| v * (s * s)).collect();
        mat_h_vec(h, n, m, &wx, out);
        let a = scale / (smax * smax);
        for v in out.iter_mut() {
            *v *= a;
        }
        Ok(true)
    }
}

impl RecordLaw for GradientLaw {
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
            self.line(h, w, r, 1.0, d, &mut dropped)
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
            &mut |_, h, w, e, d| self.line(h, w, e, g, d, &mut dropped),
        )?;
        step.dropped_lines = dropped;
        Ok(step)
    }
}
