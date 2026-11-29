//! `paired`: each drive corrected from its paired control through that
//! pair's own response, with no cross terms. The contributor's template.
//!
//! ```text
//! D_0,j     = s R_i G_ij
//! D_{k+1,j} = D_k,j + g (R_i - Y_k,i) G_ij       i = pairing[j]
//! G_ij      = conj(H_ij) / (|H_ij|^2 + eps_j)    eps_j = (floor x max over the band |H_ij|)^2
//! ```
//!
//! On a line where the paired control is untrusted the drive is held. It
//! accepts a square setup and a tall one, each with a stated pairing (on a
//! tall setup the unpaired controls are not controlled), and refuses a wide
//! setup by name: two drives would share one control and work against each
//! other. It is expected to fail where the cross-coupling is strong, which
//! is what it is there to show.

use crate::clamp::GrowthLimits;
use crate::law::{
    check_gain, iterate_with, seed_with, Context, Prepared, RecordLaw, Shape, Step,
};
use crate::model::Model;
use crate::refusal::{in_range, Refusal};
use crate::C64;

/// The law's id.
pub const ID: &str = "paired";

/// `paired`'s parameters.
#[derive(Clone, Debug, PartialEq)]
pub struct PairedParams {
    /// `g`, 0.05 to 1.
    pub gain: f64,
    /// Tikhonov's floor per pair, 0.01 to 0.3.
    pub floor: f64,
    /// The first drive's back-off, -12 to 0 dB.
    pub start_scale_db: f64,
    /// The growth clamps.
    pub limits: GrowthLimits,
    /// For each drive, the control it is paired with (distinct controls).
    pub pairing: Vec<usize>,
}

impl PairedParams {
    /// The default parameters with a stated pairing.
    pub fn with_pairing(pairing: Vec<usize>) -> Self {
        PairedParams {
            gain: 0.5,
            floor: 0.05,
            start_scale_db: 0.0,
            limits: GrowthLimits::default(),
            pairing,
        }
    }
}

/// `paired` built for one setup.
#[derive(Clone, Debug)]
pub struct PairedLaw {
    p: Prepared,
    params: PairedParams,
    eps: Vec<f64>,
}

impl PairedLaw {
    /// Build the law, refusing a wide setup, a pairing, a parameter, a model
    /// or a context by name.
    pub fn new(model: &Model, ctx: &Context, params: PairedParams) -> Result<Self, Refusal> {
        if Shape::of(model.controls, model.drives) == Shape::Wide {
            return Err(Refusal::WideSetup { law: ID });
        }
        check_gain(params.gain, params.start_scale_db)?;
        in_range("floor", params.floor, 0.01, 0.3)?;
        params.limits.check()?;
        let p = Prepared::new(model, ctx)?;
        let (n, m) = (p.n(), p.m());
        if params.pairing.len() != m {
            return Err(Refusal::Pairing(format!(
                "{} pairs stated for {m} drives",
                params.pairing.len()
            )));
        }
        let mut seen = vec![false; n];
        for (j, &i) in params.pairing.iter().enumerate() {
            if i >= n {
                return Err(Refusal::Pairing(format!(
                    "drive {j} is paired with control {i}, and there are {n} controls"
                )));
            }
            if seen[i] {
                return Err(Refusal::Pairing(format!(
                    "control {i} is paired with more than one drive"
                )));
            }
            seen[i] = true;
        }
        let mut hmax = vec![0.0f64; m];
        let mut h = vec![C64::new(0.0, 0.0); n * m];
        for k in 0..p.grid.lines() {
            let f = k as f64 * p.grid.df_hz();
            if !p.in_band(f) {
                continue;
            }
            p.grid.response_on_grid(k, &mut h);
            for (j, &i) in params.pairing.iter().enumerate() {
                hmax[j] = hmax[j].max(h[i * m + j].norm());
            }
        }
        if let Some(j) = hmax.iter().position(|v| *v <= 0.0) {
            return Err(Refusal::Model(format!(
                "drive {j} has no response at its paired control inside the band"
            )));
        }
        let eps = hmax
            .iter()
            .map(|v| (params.floor * v) * (params.floor * v))
            .collect();
        Ok(PairedLaw { p, params, eps })
    }

    /// `scale x x_i G_ij` for each drive; `false` where no paired control
    /// is trusted.
    fn line(&self, h: &[C64], w: &[f64], x: &[C64], scale: f64, out: &mut [C64]) -> bool {
        let m = self.p.m();
        let mut any = false;
        for (j, &i) in self.params.pairing.iter().enumerate() {
            if w[i] == 0.0 {
                continue;
            }
            let hij = h[i * m + j];
            out[j] = x[i] * hij.conj() / (hij.norm_sqr() + self.eps[j]) * scale;
            any = true;
        }
        any
    }
}

impl RecordLaw for PairedLaw {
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
        seed_with(&self.p, reference, scale, &mut |_, h, w, r, d| {
            Ok(self.line(h, w, r, 1.0, d))
        })
    }

    fn iterate(
        &self,
        reference: &[f64],
        response: &[f64],
        drive: &[f64],
    ) -> Result<Step, Refusal> {
        let g = self.params.gain;
        iterate_with(
            &self.p,
            &self.params.limits,
            reference,
            response,
            drive,
            &mut |_, h, w, e, d| Ok(self.line(h, w, e, g, d)),
        )
    }
}
