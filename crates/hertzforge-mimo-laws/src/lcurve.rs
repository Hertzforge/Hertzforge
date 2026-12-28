//! Law 10: Tikhonov regularization with its parameter at the corner of the
//! L-curve on each line: designed once and held, or designed again every loop
//! from the plant estimate.
//!
//! Sources: A. N. Tikhonov, "Solution of incorrectly formulated problems and
//! the regularization method", Soviet Math. Dokl. 4 (1963); P. C. Hansen,
//! "Analysis of discrete ill-posed problems by means of the L-curve", SIAM
//! Review 34 (1992); P. C. Hansen and D. P. O'Leary, "The use of the L-curve
//! in the regularization of discrete ill-posed problems", SIAM J. Sci.
//! Comput. 14 (1993); P. C. Hansen, "The L-curve and its use in the numerical
//! treatment of inverse problems", in Computational Inverse Problems in
//! Electrocardiology, WIT Press (2001). The buzz-test reference is
//! [`crate::buzz_reference`].
//!
//! On each line the drive is
//!
//! ```text
//! G_uu = H_l+ G H_l+^H,   H_l+ = V diag(s / (s^2 + l^2)) U^H
//! ```
//!
//! with `H = U diag(s) V^H` the plant estimate and `G` the reference the law
//! fits: the reference's own spectral matrix, or the buzz-test reference.
//! Writing `G = L L^H`, the drive's two norms on the L-curve are the squared
//! Frobenius norms of the regularized solution `H_l+ L` and of the residual
//! `H H_l+ L - L`. With filter factors `f_i = s_i^2 / (s_i^2 + l^2)` and
//! `beta_i = u_i^H G u_i`,
//!
//! ```text
//! eta(l) = sum f_i^2 beta_i / s_i^2,   rho(l) = sum (1 - f_i)^2 beta_i + r0
//! ```
//!
//! where `r0` is the part of `G` outside the plant's column space, which no
//! drive reaches. The parameter is the point of greatest curvature of
//! `(log sqrt rho, log sqrt eta)` over a log-spaced grid of `l` between the
//! smallest and largest singular value, the curvature taken in closed form
//! from the derivatives of the filter factors (`f' = -2 f (1 - f) / l`). A
//! line whose curve has no point of positive curvature is concave, has no
//! corner, and is not regularized.
//!
//! The L-curve criterion reads the error in the right-hand side: its corner
//! separates the solutions dominated by regularization from those dominated by
//! noise in the data (Hansen 2001, section 7). Here the right-hand side is the
//! reference, which carries no noise, and the error is in the plant estimate,
//! which the curve does not see. On a plant whose singular values spread over
//! several decades the curve can have more than one corner, and the greatest
//! curvature can fall at a small parameter that inverts directions the
//! estimate does not hold accurately.
//!
//! By default the drive is designed once, at the seed, from the identification,
//! and returned unchanged on every later loop. With `redesign` it is designed
//! again every loop from the plant estimate the core hands it, so with the FRF
//! updated it follows the plant. Either way the law has no error correction.

use crate::pinv::ALL_SHAPES;
use crate::spec::{DiagDecl, DiagKind, LawSpec, ParamDecl, ParamKindDecl, ParamVal};
use crate::{buzz_reference, BuiltinMimoLaw};
use hertzforge_sdm::law::{
    DiagnosticData, DiagnosticValue, LawError, MimoControlLaw, MimoInput, MimoLoopInputs,
    MimoLoopOutputs, MimoSetup, MimoShape,
};
use hertzforge_sdm::linalg;
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

/// Points on the grid of the regularization parameter.
const GRID: usize = 200;

/// The settings of [`LCurveTikhonovLaw`].
#[derive(Clone, Debug, PartialEq)]
pub struct LCurveConfig {
    /// `reference` or `buzz`.
    pub cross_terms: String,
    /// With buzz cross terms, pairs under this identification coherence are
    /// left independent.
    pub coherence_floor: f64,
    /// Design again every loop from the plant estimate, so with the FRF updated
    /// the drive follows the plant. Off: designed once and held.
    pub redesign: bool,
}

impl Default for LCurveConfig {
    fn default() -> Self {
        LCurveConfig {
            cross_terms: "reference".into(),
            coherence_floor: 0.0,
            redesign: false,
        }
    }
}

impl LCurveConfig {
    /// Set the parameter `key`.
    pub fn set(&mut self, key: &str, v: &ParamVal) -> Result<(), LawError> {
        match key {
            "cross_terms" => self.cross_terms = v.choice(key)?.to_string(),
            "coherence_floor" => self.coherence_floor = v.number(key)?,
            "redesign" => self.redesign = v.toggle(key)?,
            other => return Err(LawError(format!("parameter `{other}` is not declared"))),
        }
        Ok(())
    }
}

/// The L-curve Tikhonov law for one run.
pub struct LCurveTikhonovLaw {
    band: (usize, usize),
    buzz: Option<f64>,
    redesign: bool,
    designed: Option<MimoLoopOutputs>,
    /// The buzz reference from the seed, kept when the law designs again.
    buzzed: Option<HermitianStack>,
}

impl LCurveTikhonovLaw {
    /// The law for `setup` with `cfg`.
    pub fn new(setup: &MimoSetup, cfg: &LCurveConfig) -> Result<Self, LawError> {
        setup.check()?;
        let buzz = match cfg.cross_terms.as_str() {
            "reference" => None,
            "buzz" => Some(cfg.coherence_floor),
            other => {
                return Err(LawError(format!(
                    "cross_terms `{other}` is not reference or buzz"
                )))
            }
        };
        Ok(LCurveTikhonovLaw {
            band: setup.band,
            buzz,
            redesign: cfg.redesign,
            designed: None,
            buzzed: None,
        })
    }

    fn design(&self, g: &HermitianStack, frf: &MatrixStack) -> Result<MimoLoopOutputs, LawError> {
        let (lines, nc, nd) = frf.dims();
        let mut drive = HermitianStack::zeros(lines, nd);
        let mut lambda_rel = vec![0.0; lines];
        let (start, stop) = self.band;
        for (line, lam_rel) in lambda_rel.iter_mut().enumerate().take(stop).skip(start) {
            let trace: f64 = (0..nc).map(|j| g.get(line, j, j).re).sum();
            if trace <= 0.0 || trace.is_nan() {
                continue;
            }
            let h = MatrixStack::from_vec(1, nc, nd, frf.line(line).to_vec())?;
            let svd = linalg::svd(&h)?;
            let k = svd.k();
            let s = &svd.s;
            if s[0] <= 0.0 || s[0].is_nan() {
                continue;
            }
            let floor = nc.max(nd) as f64 * f64::EPSILON * s[0];
            let used = s.iter().take_while(|&&x| x > floor).count();
            let u = svd.u.line(0);
            // B = U^H G U on the used singular directions; beta_i is its diagonal.
            let mut gu = vec![C64::new(0.0, 0.0); nc * used];
            for r in 0..nc {
                for c in 0..nc {
                    let grc = g.get(line, r, c);
                    for j in 0..used {
                        gu[r * used + j] += grc * u[c * k + j];
                    }
                }
            }
            let mut b = HermitianStack::zeros(1, used);
            for i in 0..used {
                for j in i..used {
                    let bij: C64 = (0..nc)
                        .map(|r| u[r * k + i].conj() * gu[r * used + j])
                        .sum();
                    b.set(0, i, j, bij);
                }
            }
            let beta: Vec<f64> = (0..used).map(|i| b.get(0, i, i).re.max(0.0)).collect();
            let r0 = (trace - beta.iter().sum::<f64>()).max(0.0);
            let lam = corner(&s[..used], &beta, r0);
            *lam_rel = lam / s[0];
            // B = L L^H and the drive (V F L)(V F L)^H with F = diag(s / (s^2 + l^2)):
            // H_l+ G H_l+^H, positive semi-definite by construction, where forming the
            // congruence directly would carry G's rounding into the weak directions
            // the inverse amplifies.
            let l = linalg::sqrt_factor(&b)?;
            let (v, lf) = (svd.v.line(0), l.line(0));
            let filt: Vec<f64> = (0..used)
                .map(|i| s[i] / (s[i] * s[i] + lam * lam))
                .collect();
            let mut m = vec![C64::new(0.0, 0.0); nd * used];
            for a in 0..nd {
                for j in 0..used {
                    m[a * used + j] = (0..used)
                        .map(|i| v[a * k + i] * (filt[i] * lf[i * used + j]))
                        .sum();
                }
            }
            for r in 0..nd {
                for c in r..nd {
                    let x: C64 = (0..used)
                        .map(|j| m[r * used + j] * m[c * used + j].conj())
                        .sum();
                    drive.set(line, r, c, x);
                }
            }
        }
        Ok(MimoLoopOutputs {
            drive,
            diagnostics: vec![DiagnosticValue {
                key: "lambda_rel".into(),
                data: DiagnosticData::PerLine(lambda_rel),
            }],
        })
    }
}

/// The regularization parameter at the L-curve corner, from the singular
/// values `s` (descending, all positive), the reference's weights `beta` on
/// their directions and `r0`, the part no drive reaches.
///
/// The corner is the greatest positive curvature. Where the curve bends
/// nowhere toward the origin it is concave and has no corner (Hansen 2001,
/// section 6: the curve of an exact right-hand side), and the line is not
/// regularized: 0.
pub fn corner(s: &[f64], beta: &[f64], r0: f64) -> f64 {
    let (smax, smin) = (s[0], s[s.len() - 1]);
    if smin <= 0.0 || smin.is_nan() || smin >= smax {
        return smin;
    }
    let mut best = (f64::NEG_INFINITY, smin);
    for p in 1..GRID - 1 {
        let lam = smin * (smax / smin).powf(p as f64 / (GRID - 1) as f64);
        if let Some(kappa) = curvature(s, beta, r0, lam) {
            if kappa > best.0 {
                best = (kappa, lam);
            }
        }
    }
    if best.0 > 0.0 {
        best.1
    } else {
        0.0
    }
}

/// The signed curvature of `(log sqrt rho, log sqrt eta)` at `lam`, positive
/// where the curve bends toward the origin; `None` where it is not defined.
///
/// It is Hansen's (2001) Eq. (14) with `eta'` from his Eq. (15) and
/// `rho' = -lam^2 eta'` from his Eq. (16) (`r0` is constant), under which the
/// second derivatives cancel:
///
/// ```text
/// kappa = 2 eta rho (lam^2 eta' rho + 2 lam eta rho + lam^4 eta eta')
///         / (|eta'| (lam^4 eta^2 + rho^2)^(3/2))
/// ```
///
/// His Eq. (18), the same simplification as printed, has `lam^2 eta^2` in the
/// denominator and divides by `eta'` rather than `|eta'|`; both disagree with
/// his Eq. (14), which `curvature_matches_finite_differences_along_the_curve`
/// checks this form against.
pub fn curvature(s: &[f64], beta: &[f64], r0: f64, lam: f64) -> Option<f64> {
    let (mut eta, mut rho, mut a) = (0.0, r0, 0.0);
    for (si, bi) in s.iter().zip(beta) {
        let f = si * si / (si * si + lam * lam);
        let w = bi / (si * si);
        eta += f * f * w;
        rho += (1.0 - f) * (1.0 - f) * bi;
        a += f * f * (1.0 - f) * w;
    }
    // eta' from f' = -2 f (1 - f) / lam.
    let e1 = -4.0 / lam * a;
    if !(eta > 0.0 && rho > 0.0 && e1 < 0.0) {
        return None;
    }
    let l2 = lam * lam;
    let num = 2.0 * eta * rho * (l2 * e1 * rho + 2.0 * lam * eta * rho + l2 * l2 * eta * e1);
    Some(num / (-e1 * (l2 * l2 * eta * eta + rho * rho).powf(1.5)))
}

impl MimoControlLaw for LCurveTikhonovLaw {
    fn needs(&self) -> &[MimoInput] {
        &[]
    }

    fn shapes(&self) -> &[MimoShape] {
        &ALL_SHAPES
    }

    fn seed(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        // At the seed the measured response is the identification's: the buzz
        // reference takes only its coherence and phase.
        let out = match self.buzz {
            Some(floor) => {
                let buzzed = buzz_reference(inputs.reference, inputs.response, self.band, floor)?;
                let out = self.design(&buzzed, inputs.frf)?;
                if self.redesign {
                    self.buzzed = Some(buzzed);
                }
                out
            }
            None => self.design(inputs.reference, inputs.frf)?,
        };
        if !self.redesign {
            self.designed = Some(out.clone());
        }
        Ok(out)
    }

    fn iterate(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        if self.redesign {
            let g = self.buzzed.as_ref().unwrap_or(inputs.reference);
            return self.design(g, inputs.frf);
        }
        self.designed
            .clone()
            .ok_or_else(|| LawError("iterate was called before seed".into()))
    }
}

impl BuiltinMimoLaw for LCurveTikhonovLaw {
    fn spec() -> LawSpec {
        LawSpec {
            name: "Tikhonov at the L-curve corner",
            version: "1.0.0",
            author: "Brandon Zwink",
            summary: "Tikhonov regularization with its parameter at the corner of the L-curve \
                      on each line (Hansen 1992; Hansen and O'Leary 1993), applied to the \
                      reference's own spectral matrix or to the buzz-test reference. Designed \
                      once from the identification and held, or, with redesign on, designed \
                      again every loop from the system estimate, so with the FRF updated it \
                      follows the system. No error correction either way.",
            params: vec![
                ParamDecl {
                    key: "cross_terms",
                    label: "Cross terms",
                    help: "reference: the reference's own cross terms. buzz: the reference's \
                           autospectra with the identification's coherence and phase.",
                    kind: ParamKindDecl::Choice {
                        options: &["reference", "buzz"],
                        default: "reference",
                    },
                },
                ParamDecl {
                    key: "coherence_floor",
                    label: "Coherence floor",
                    help: "With buzz cross terms, pairs whose identification coherence is below \
                           this are left independent. 0 keeps every pair.",
                    kind: ParamKindDecl::Number {
                        unit: "",
                        min: 0.0,
                        max: 1.0,
                        step: 0.01,
                        default: 0.0,
                    },
                },
                ParamDecl {
                    key: "redesign",
                    label: "Redesign every loop",
                    help: "Design again every loop from the system estimate. With the FRF \
                           updated the drive follows the system (closed loop); with it held each \
                           loop gives the same drive. Off: designed once and held.",
                    kind: ParamKindDecl::Toggle(false),
                },
            ],
            diagnostics: vec![DiagDecl {
                key: "lambda_rel",
                label: "Regularization parameter",
                unit: "",
                help: "The L-curve corner's lambda over the line's largest singular value. 0 out \
                       of band.",
                kind: DiagKind::PerLine,
            }],
            shapes: ALL_SHAPES.to_vec(),
            needs: Vec::new(),
        }
    }

    fn build(setup: &MimoSetup, params: &[(String, ParamVal)]) -> Result<Self, LawError> {
        let mut cfg = LCurveConfig::default();
        for (k, v) in params {
            cfg.set(k, v)?;
        }
        Self::new(setup, &cfg)
    }
}

#[cfg(test)]
mod tests {
    use super::{corner, curvature, GRID};

    /// A curve with no positive curvature anywhere is concave and has no
    /// corner: the line is not regularized.
    #[test]
    fn a_concave_curve_has_no_corner_and_is_not_regularized() {
        let s: [f64; 4] = [2.0, 1.0, 0.5, 0.25];
        let beta = [4.0, 1.0, 0.25, 0.0625];
        let worst = (1..GRID - 1)
            .map(|p| s[3] * (s[0] / s[3]).powf(p as f64 / (GRID - 1) as f64))
            .filter_map(|lam| curvature(&s, &beta, 0.0, lam))
            .fold(f64::NEG_INFINITY, f64::max);
        assert!(worst < 0.0, "the curve bends toward the origin ({worst})");
        assert_eq!(corner(&s, &beta, 0.0), 0.0);
    }

    /// The closed-form curvature equals the curvature of the L-curve by central
    /// differences in log lambda, across the whole curve. Where the corner lands
    /// can barely move under an error in the second derivative, so the value
    /// itself is checked.
    #[test]
    fn curvature_matches_finite_differences_along_the_curve() {
        let s = [3.0, 1.0, 0.3, 0.05, 0.004];
        let beta = [2.0, 1.0, 0.8, 0.5, 0.4];
        let r0 = 0.2;
        let point = |t: f64| {
            let lam = t.exp();
            let (mut eta, mut rho) = (0.0, r0);
            for (si, bi) in s.iter().zip(&beta) {
                let f = si * si / (si * si + lam * lam);
                eta += f * f * bi / (si * si);
                rho += (1.0 - f) * (1.0 - f) * bi;
            }
            (0.5 * rho.ln(), 0.5 * eta.ln())
        };
        let h = 1e-3;
        for p in 0..25 {
            let t = s[4].ln() + (s[0] / s[4]).ln() * (p as f64 + 0.5) / 25.0;
            let (a, b, c) = (point(t - h), point(t), point(t + h));
            let (x1, y1) = ((c.0 - a.0) / (2.0 * h), (c.1 - a.1) / (2.0 * h));
            let (x2, y2) = (
                (c.0 - 2.0 * b.0 + a.0) / (h * h),
                (c.1 - 2.0 * b.1 + a.1) / (h * h),
            );
            let fd = (x1 * y2 - x2 * y1) / (x1 * x1 + y1 * y1).powf(1.5);
            let closed = curvature(&s, &beta, r0, t.exp()).expect("defined");
            assert!(
                (closed - fd).abs() <= 1e-4 * (1.0 + fd.abs()),
                "lambda {}: closed form {closed}, finite differences {fd}",
                t.exp()
            );
        }
    }

    /// The closed-form corner lands where finite differences of the L-curve
    /// put the greatest curvature.
    #[test]
    fn corner_matches_finite_differences() {
        let s = [3.0, 1.0, 0.3, 0.05, 0.004];
        let beta = [2.0, 1.0, 0.8, 0.5, 0.4];
        let r0 = 0.2;
        let lam = corner(&s, &beta, r0);
        let n = 4000;
        let (lo, hi) = (s[4], s[0]);
        let pts: Vec<(f64, f64, f64)> = (0..n)
            .map(|p| {
                let lam = lo * (hi / lo).powf(p as f64 / (n - 1) as f64);
                let (mut eta, mut rho) = (0.0, r0);
                for (si, bi) in s.iter().zip(&beta) {
                    let f = si * si / (si * si + lam * lam);
                    eta += f * f * bi / (si * si);
                    rho += (1.0 - f) * (1.0 - f) * bi;
                }
                (lam.ln(), 0.5 * rho.ln(), 0.5 * eta.ln())
            })
            .collect();
        let mut best = (f64::NEG_INFINITY, 0.0);
        for p in 1..n - 1 {
            let h = pts[p + 1].0 - pts[p].0;
            let (x1, y1) = (
                (pts[p + 1].1 - pts[p - 1].1) / (2.0 * h),
                (pts[p + 1].2 - pts[p - 1].2) / (2.0 * h),
            );
            let (x2, y2) = (
                (pts[p + 1].1 - 2.0 * pts[p].1 + pts[p - 1].1) / (h * h),
                (pts[p + 1].2 - 2.0 * pts[p].2 + pts[p - 1].2) / (h * h),
            );
            let k = (x1 * y2 - x2 * y1) / (x1 * x1 + y1 * y1).powf(1.5);
            if k > best.0 {
                best = (k, pts[p].0.exp());
            }
        }
        assert!(
            (lam / best.1).ln().abs() < 0.05,
            "corner {lam} against {}",
            best.1
        );
    }
}
