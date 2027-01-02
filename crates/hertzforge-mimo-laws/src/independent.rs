//! Laws 7 and 8: independent drives, and nearly independent drives.
//!
//! **Independent drives** ([`IndependentDrivesLaw`]): the drive matrix is
//! diagonal on every line. With uncorrelated drives each control's
//! autospectrum is the sum of the drive autospectra weighted by the squared
//! magnitudes of the frequency response, `y = A g` with `A_kd = |H_kd|^2`, a
//! real system. The seed solves it for the drive autospectra `g` from the
//! reference autospectra; each loop then adds the solve of the error between
//! the reference and the measured autospectra to the levels last played, with
//! a limit on the change per loop.
//!
//! **Nearly independent drives** ([`NearlyIndependentLaw`]): the reference
//! keeps its specified autospectra and takes every pair's coherence and phase
//! from the response the independent drives would produce through the
//! frequency response. The default law's closed loop ([`crate::factor`]) then
//! holds that reference, as `buzz_match` and `min_drive` hold theirs.
//!
//! # Sources
//!
//! - R. L. Mayes and D. P. Rohe, "Physical Vibration Simulation of an Acoustic
//!   Environment with Six Shakers on an Industrial Structure", IMAC XXXIV
//!   (2016), DOI 10.1007/978-3-319-30087-0_4: the real system of squared
//!   magnitudes for uncorrelated drives (Eqs. 2 and 3), its Tikhonov
//!   pseudo-inverse `S+ = (S^T S + c I)^-1 S^T` (Eq. 4) with `c` 0.01 times the
//!   largest diagonal element of `S^T S` (section 7.2), the first solve (Eq. 5),
//!   the feedback iteration `|v_d|^2 = |v_i|^2 + S+ (|x_d|^2 - |x_i|^2)` (Eq. 6)
//!   and its limit of +100 and -67 percent per iteration (section 7.4).
//! - R. Schultz, "A Demonstration of Force Estimation and Regularization
//!   Methods for Multi-Shaker Testing", IMAC XXXVII (2019), DOI
//!   10.1007/978-3-030-12676-6_21, section 6.3: independent drives from the
//!   target autospectra (Eq. 15, read as the element-wise product with a
//!   pseudo-inverse, as Mayes and Rohe state it), negative levels set to zero,
//!   and the rescale of the target from the estimated responses followed by a
//!   second solve, credited to D. O. Smallwood.
//! - J. S. Cap, S. Norman and D. O. Smallwood, "The Derivation of
//!   Multiple-Input-Multiple Output (MIMO) Acoustic Test Specifications to
//!   Simulate a Missile Flight", 86th Shock and Vibration Symposium (2015),
//!   Appendix A, the independent drive algorithm: the independent-drive
//!   response `S_YYI = H S_XXI H'` (Eq. 4), its rescale to the target
//!   autospectra keeping its phase and coherence (prose, p. 12), and the drive
//!   that produces the rescaled response by a regularized pseudo-inverse
//!   (Eq. 5). They credit the method to D. O. Smallwood, "A Revised Algorithm
//!   for Minimum Input Trace to a Multiple-Input / Multiple-Output System
//!   (MIMO) to Match the Output Autospectral Densities", 85th Shock and
//!   Vibration Symposium (2014), which was not available to read.
//! - N. Hunter, K. Cross and G. Nelson, "The Cross Spectrum in Multiple Input
//!   Multiple Response Vibration Testing", IMAC XXXVI (2018), DOI
//!   10.1007/978-3-319-74700-2_10: the name "nearly independent drive
//!   algorithm", the diagonal solve (Eq. 11) and the rule that a drive whose
//!   solved autospectrum is negative is set to zero (p. 6).
//!
//! Hunter, Cross and Nelson print the second stage for a single spectrum
//! vector (Eqs. 12 to 15). As printed those equations scale by the trial over
//! the desired autospectra, apply the scale twice, and give a rank-one response
//! of unit coherence; they are not built here. The spectral-density form of the
//! same idea, Cap, Norman and Smallwood's rescale of the whole response
//! matrix, is the one implemented.
//!
//! # Refinements
//!
//! Four additions to the published methods, each with a setting; with all of them off both laws
//! are the published ones. The ideas are N. Hunter's. They are written here from a description of
//! the mathematics and from the literature, not from N. Hunter's code.
//!
//! - **Relative fit** (`relative_fit`, both laws). Each control's equation is divided by its
//!   reference, so the solve makes errors small relative to each control and a quiet one counts as
//!   much as a loud one. Each drive is then damped in proportion to its own column of the divided
//!   matrix (D. W. Marquardt, "An Algorithm for Least-Squares Estimation of Nonlinear Parameters",
//!   J. SIAM 11, 1963); one constant for all, set by the largest, would suppress exactly the drives
//!   that need the most level. It is off in `independent`, where the damping then starts every
//!   level low, and where a reference out of reach is missed from below.
//! - **Constrained levels** (`constrained_levels`, both laws). On a line where a level is solved
//!   below zero, the least-squares problem is solved again with no level allowed below zero
//!   ([`crate::nonneg`]), instead of setting that level to zero and leaving the others, which had
//!   been solved to be offset by it. Every other line keeps the published solve to the last bit.
//! - **Lines met** (`met_tolerance`, nearly independent only). Where uncorrelated drives meet
//!   the reference autospectra within the tolerance, solved with no damping, nothing is better,
//!   and their response is the reference and they are the drive. The damped levels would never
//!   pass, so the test has its own solve.
//! - **Level match** (`match_level`, nearly independent only). Where the regularized inverse does
//!   not reach the whole reference, its first drive is multiplied by the one factor that brings the
//!   predicted total over the controls to the specified total.
//!
//! `closed_loop` off runs the nearly independent law with no feedback: the drive comes from the
//! frequency response alone, and is worked out again only when that changes.
//!
//! # Choices This Implementation Makes
//!
//! Where the sources leave a step open, it is decided by Hertzforge's own
//! conventions:
//!
//! 1. **The solve.** `S+` is formed per line from the singular value
//!    decomposition of `A = |H|^2`, `S+ = V diag(s / (s^2 + c)) U^T`, which is
//!    Mayes and Rohe's Eq. 4 exactly for `c > 0`. Singular values at or below
//!    `max(rows, cols) * eps * s_max` are dropped first, the numerical floor of
//!    `hertzforge_sdm::linalg::pinv`, so with `c = 0` it is the minimum-norm
//!    least-squares pseudo-inverse and a rank-deficient or all-zero system has a
//!    defined result. A control no drive reaches (a zero row) adds nothing; a
//!    drive that reaches no control (a zero column) gets level zero, to
//!    rounding (under 1e-12 of the line's largest level).
//! 2. **The constant per line.** `c` is the parameter times the largest
//!    diagonal element of `A^T A` on each line, each line solved on its own as
//!    Mayes and Rohe process each line separately.
//! 3. **The negative rule.** A negative solved level is set to zero, the rule
//!    of Hunter, Cross and Nelson and of Schultz. Mayes and Rohe set it to "a
//!    small positive value" and give no value; `negative_floor` sets it to that
//!    fraction of the line's largest solved level, 0 by default. The rule is
//!    applied once, with no second solve over the remaining drives.
//! 4. **The levels last played.** The loop starts each step from the diagonal
//!    of the drive the core played last loop (the `last_drive` input), after the
//!    core's change cap, ceilings and limit channels, as `band_average` does:
//!    Eq. 6's "last voltage autospectrum" is what was played, and a level the
//!    core scaled down is not assumed to have been played at the law's value.
//! 5. **The change limit.** Mayes and Rohe "did not let the voltage at a
//!    specific line change more than +100 percent, -67 percent" (7.4). The
//!    page's word is voltage; the limit is applied here to the autospectrum,
//!    the quantity Eq. 6 updates: +100 / -67 percent of the autospectrum is
//!    +3.0 / -4.8 dB. Read as amplitude it would be +300 / -89 percent of the
//!    autospectrum (+6.0 / -9.6 dB), looser than the controller's own per-loop
//!    cap of +3.5 / -6 dB, so the core's cap would govern. Either reading can
//!    be set: `limit_up_percent` 300 and `limit_down_percent` 89 are inside
//!    their ranges. Each drive's autospectrum on each line may rise by at most
//!    `limit_up_percent` and fall by at most `limit_down_percent` from its level
//!    played last loop, applied after the negative rule, on every loop but the
//!    seed ("on subsequent iterations"). A rise is measured from at least
//!    60 dB below that drive's in-band mean as played, the floor of the
//!    controller's own change cap; with no floor a level played at zero would
//!    have no base to measure a rise from and would rise unlimited. So a level
//!    zeroed on one line while its drive is non-zero elsewhere comes back by
//!    doubling once a loop from the floor, about 19 loops for 60 dB, at the
//!    default limit; with `constrained_levels` off, `negative_floor` above zero
//!    (Mayes and Rohe's "small positive value") shortens this. A drive that is zero on every in-band
//!    line has no level to measure a rise from: the law applies no rise limit
//!    to it, and the core's change cap governs what is played.
//! 6. **The step.** The default, `convergence` 1, is Eq. 6 whole, the
//!    published step. The factor `e` in `g + e S+ (r - x)` is a Hertzforge
//!    addition, declared as every other built-in law declares one; no source
//!    gives one. The whole step passes measurement noise to the drive on any
//!    structure, because `A = |H|^2` has only non-negative entries and is
//!    often badly conditioned where `H` is not. On a feasible, well-conditioned
//!    3 x 3 structure with the test harness's 1 percent noise, over loops 10 to
//!    30 the drive changed 1.70 dB a loop on average and up to 3.01 dB (the
//!    rise limit) while the worst control moved 0.11 dB; with `convergence`
//!    0.5 the drive changed 0.74 dB on average and up to 1.25 dB
//!    (`tests/independent.rs`).
//! 7. **The frequency response.** Both laws use the frequency response the
//!    core hands them on each call. `S+` is formed again when it changes (the
//!    FRF updated during the run). The nearly independent reference is formed
//!    once, at the seed, from the frequency response handed then; later updates
//!    reach the closed loop, as for `min_drive`.
//! 8. **The reference.** Both laws read the specified reference's autospectra
//!    only; its cross terms are not used.
//! 9. **The trial response.** For the nearly independent reference the levels
//!    are solved with the published negative rule (zero) and the trial response
//!    `H diag(g) H^H` is formed as the Gram matrix of `H diag(sqrt(g))`, so it
//!    is positive semi-definite by construction, and so is its rescale, a
//!    congruence by a non-negative diagonal.
//! 10. **A zero trial autospectrum.** A control whose trial autospectrum is
//!     zero (no drive with a level reaches it) has no coherence to take: it
//!     keeps its specified autospectrum and is left independent of the others,
//!     as `buzz_match` treats a pair with no identification response. The
//!     result stays positive semi-definite.
//! 11. **The second solve and the loop.** Cap, Norman and Smallwood's Eq. 5 is
//!     the closed loop's seed, `H^+ G H^+^H`, with the default law's truncated
//!     pseudo-inverse (1e-3), its caps (+3.5 / -6 dB) and its rank rule (1e-6);
//!     they name a Tikhonov pseudo-inverse with no parameter, and no source
//!     says how to close the loop on the method.
//! 12. **Shapes.** Both laws take all three shapes: with more controls than
//!     drives the solve is least squares, with fewer it is regularized minimum
//!     norm; nothing in either method needs a square system.
//! 13. **Outside the band** every drive is zero and nothing is counted.
//! 14. **When a line is met.** Levels are solved with no damping, negative ones become zero, and
//!     the response they give is compared with the reference over all controls at once. Rounding can
//!     put a zero level slightly under zero, so the comparison comes after the zeroing. A control
//!     with no reference takes part: were it moved, the loop would still have an error to correct.
//! 15. **Lines met, in the closed loop.** The loop remembers a response, not a drive, and forms its
//!     drive by its own inverse. With more drives than controls, or with a direction cut off by the
//!     truncation, that is a smaller drive than the uncorrelated one that gives the same response.
//!     The first drive on such a line is then already the loop's, to avoid a jump on the second
//!     call. `met_lines_replaced` counts them.
//! 16. **A constrained solve with no answer** leaves its line to the published rule for negative
//!     levels, and is counted.
//! 17. **A value that is not a finite number**, in a reading or in the frequency response, is
//!     refused by name on a line in the band, and nothing the law remembers changes. It would
//!     otherwise spread to every drive on its line.

use crate::factor::{FactorLoop, LoopSettings, Step};
use crate::nonneg::nonneg_least_squares;
use crate::pareto;
use crate::pinv::ALL_SHAPES;
use crate::spec::{DiagDecl, DiagKind, LawSpec, ParamDecl, ParamKindDecl, ParamVal};
use crate::support::{
    band_matrix, convergence_param, diag_clamped, diag_condition, diag_correction, diag_held,
    diag_kept, gram_packed, largest_change_db, over_line_chunks, ZERO,
};
use crate::BuiltinMimoLaw;
use hertzforge_sdm::law::{
    DiagnosticData, DiagnosticValue, LawError, MimoControlLaw, MimoInput, MimoLoopInputs,
    MimoLoopOutputs, MimoSetup, MimoShape,
};
use hertzforge_sdm::linalg;
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

const NEEDS: [MimoInput; 1] = [MimoInput::LastDrive];

/// A rise is measured from at least this fraction of the drive's in-band mean
/// (-60 dB), the floor of the controller's own per-loop change cap.
const LIMIT_FLOOR: f64 = 1e-6;

// ---------------------------------------------------------------------------
// The mathematics
// ---------------------------------------------------------------------------

/// How the levels are solved: the published solve and the two refinements of it.
#[derive(Clone, Copy, Debug, PartialEq)]
struct LevelRules {
    /// The Tikhonov constant.
    constant: f64,
    /// Divide each control's equation by its reference.
    relative: bool,
    /// Solve again with no level below zero where one came out below.
    constrained: bool,
    /// What the published rule sets a negative level to, relative to the line's largest.
    negative_floor: f64,
}

impl LevelRules {
    /// The published solve, a negative level set to zero.
    fn tikhonov(constant: f64) -> Self {
        LevelRules {
            constant,
            relative: false,
            constrained: false,
            negative_floor: 0.0,
        }
    }
}

/// The system that gives the levels from the autospectra on every in-band line, and its
/// regularized inverse.
#[derive(Clone, Debug)]
struct LevelSystem {
    nc: usize,
    nd: usize,
    /// `A_kd = |H_kd|^2`, controls by drives per line.
    a: Vec<f64>,
    /// What each control's equation is multiplied by, controls per line: 1, or for the relative
    /// fit the line's largest reference over the control's own. 0 leaves the equation out.
    weights: Vec<f64>,
    /// The damping of each drive, drives per line.
    damping: Vec<f64>,
    /// The regularized inverse, drives by controls per line; the weights are in it.
    plus: Vec<f64>,
}

impl LevelSystem {
    /// The system of the in-band frequency response `frf_band`; `reference` holds the in-band
    /// reference autospectra, controls per line.
    ///
    /// `A_kd = |H_kd|^2` (Mayes and Rohe, Eq. 3); `S+ = (A^T A + c I)^-1 A^T` (their Eq. 4) with
    /// `c = constant * max_d (A^T A)_dd` (their section 7.2), formed as
    /// `V diag(s / (s^2 + c)) U^T` from the singular value decomposition after dropping singular
    /// values at or below the numerical floor.
    ///
    /// For the relative fit `A` is the weighted matrix and the damping of drive `d` is
    /// `constant * (A^T A)_dd`. With each column divided by its length that is one constant for all
    /// again, so the same form serves. With no damping the columns are left as they are, so that a
    /// system with many solutions gives the smallest levels.
    fn new(
        frf_band: &MatrixStack,
        reference: &[f64],
        rules: &LevelRules,
    ) -> Result<Self, LawError> {
        let (nb, nc, nd) = frf_band.dims();
        let a: Vec<f64> = frf_band.data().iter().map(|h| h.norm_sqr()).collect();
        let mut weights = vec![1.0; nb * nc];
        if rules.relative {
            for (w, t) in weights.chunks_mut(nc).zip(reference.chunks(nc)) {
                let top = t.iter().copied().fold(0.0f64, f64::max);
                for (w, t) in w.iter_mut().zip(t) {
                    let over = top / t;
                    *w = if *t > 0.0 && over.is_finite() {
                        over
                    } else {
                        0.0
                    };
                }
            }
        }
        let mut m = MatrixStack::zeros(nb, nc, nd);
        for (i, x) in m.data_mut().iter_mut().enumerate() {
            *x = C64::new(a[i] * weights[i / nd], 0.0);
        }
        let mut length = vec![1.0; nb * nd];
        if rules.relative && rules.constant > 0.0 {
            for i in 0..nb {
                let line = m.line_mut(i);
                for d in 0..nd {
                    let l = (0..nc)
                        .map(|r| line[r * nd + d].re.powi(2))
                        .sum::<f64>()
                        .sqrt();
                    length[i * nd + d] = l;
                    if l > 0.0 {
                        for r in 0..nc {
                            line[r * nd + d] /= l;
                        }
                    }
                }
            }
        }
        let svd = linalg::svd(&m)?;
        let k = svd.k();
        let mut plus = vec![0.0; nb * nd * nc];
        let mut damping = vec![0.0; nb * nd];
        for i in 0..nb {
            let line = m.line(i);
            let normal_max = (0..nd)
                .map(|d| (0..nc).map(|r| line[r * nd + d].re.powi(2)).sum::<f64>())
                .fold(0.0f64, f64::max);
            let c = rules.constant * normal_max;
            let s = &svd.s[i * k..(i + 1) * k];
            let smax = s.first().copied().unwrap_or(0.0);
            let floor = nc.max(nd) as f64 * f64::EPSILON * smax;
            let (u, v) = (svd.u.line(i), svd.v.line(i));
            let out = &mut plus[i * nd * nc..(i + 1) * nd * nc];
            for j in 0..k {
                if s[j] <= floor || s[j] <= 0.0 {
                    continue;
                }
                let f = s[j] / (s[j] * s[j] + c);
                for d in 0..nd {
                    let vd = v[d * k + j] * f;
                    for r in 0..nc {
                        // A is real, so U diag V^T is real up to rounding.
                        out[d * nc + r] += (vd * u[r * k + j].conj()).re;
                    }
                }
            }
            for d in 0..nd {
                let l = length[i * nd + d];
                damping[i * nd + d] = c * l * l;
                if rules.relative {
                    for r in 0..nc {
                        let x = &mut out[d * nc + r];
                        *x = if l > 0.0 {
                            *x * weights[i * nc + r] / l
                        } else {
                            0.0
                        };
                    }
                }
            }
        }
        Ok(LevelSystem {
            nc,
            nd,
            a,
            weights,
            damping,
            plus,
        })
    }

    /// `S+ y` on in-band line `i`.
    fn apply(&self, i: usize, y: &[f64], out: &mut [f64]) {
        let per = self.nd * self.nc;
        apply(&self.plus[i * per..(i + 1) * per], y, self.nd, self.nc, out);
    }

    /// The levels at or above zero that make the damped error least on in-band line `i`: from the
    /// levels `from`, the change whose response is `change`. `unbounded` is the answer without the
    /// bound.
    fn constrained(
        &self,
        i: usize,
        from: &[f64],
        change: &[f64],
        unbounded: &[f64],
    ) -> Option<Vec<f64>> {
        let (nc, nd) = (self.nc, self.nd);
        let a = &self.a[i * nc * nd..(i + 1) * nc * nd];
        let weights = &self.weights[i * nc..(i + 1) * nc];
        let damping = &self.damping[i * nd..(i + 1) * nd];
        // The damping as rows of its own below the equations.
        let rows = nc + nd;
        let mut columns = vec![0.0; rows * nd];
        let mut rhs = vec![0.0; rows];
        for r in 0..nc {
            let now: f64 = (0..nd).map(|d| a[r * nd + d] * from[d]).sum();
            rhs[r] = weights[r] * (now + change[r]);
        }
        for d in 0..nd {
            for r in 0..nc {
                columns[d * rows + r] = weights[r] * a[r * nd + d];
            }
            columns[d * rows + nc + d] = damping[d].sqrt();
            rhs[nc + d] = damping[d].sqrt() * from[d];
        }
        nonneg_least_squares(&columns, &rhs, unbounded)
            .ok()
            .map(|s| s.x)
    }
}

/// What was done about negative levels on one line.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
struct Negatives {
    /// Levels below zero in the solve without the bound.
    solved: usize,
    /// Levels the constrained solve left at zero.
    at_zero: usize,
    /// The constrained solve had no answer.
    failed: bool,
}

/// Bring the solved levels `g` of in-band line `i` to zero or above: by the constrained solve when
/// it is on and any is below, else by the published rule. `from` and `change` are what `g` was
/// solved from (see [`LevelSystem::constrained`]).
fn bound_levels(
    system: &LevelSystem,
    rules: &LevelRules,
    i: usize,
    from: &[f64],
    change: &[f64],
    g: &mut [f64],
) -> Negatives {
    let mut out = Negatives {
        solved: g.iter().filter(|v| **v < 0.0).count(),
        ..Negatives::default()
    };
    if out.solved == 0 {
        return out;
    }
    if rules.constrained {
        if let Some(x) = system.constrained(i, from, change, g) {
            out.at_zero = x.iter().filter(|v| **v == 0.0).count();
            g.copy_from_slice(&x);
            return out;
        }
        out.failed = true;
    }
    negative_rule(g, rules.negative_floor);
    out
}

/// The reference autospectra of the in-band lines, negatives read as zero, controls per line.
fn band_autospectra(reference: &HermitianStack, band: (usize, usize)) -> Vec<f64> {
    (band.0..band.1)
        .flat_map(|l| autospectra(reference, l))
        .collect()
}

/// `S+ y` on one line: `plus` is `nd` by `nc`.
fn apply(plus: &[f64], y: &[f64], nd: usize, nc: usize, out: &mut [f64]) {
    for d in 0..nd {
        out[d] = (0..nc).map(|r| plus[d * nc + r] * y[r]).sum();
    }
}

/// The published rule for negative levels, on one line: each negative level
/// is set to `floor_rel` times the line's largest level (0: set to zero, as
/// Hunter, Cross and Nelson, p. 6, and Schultz, section 6.3, state it).
/// Returns how many were negative.
fn negative_rule(levels: &mut [f64], floor_rel: f64) -> usize {
    let top = levels.iter().copied().fold(0.0f64, f64::max);
    let mut count = 0;
    for g in levels.iter_mut() {
        if *g < 0.0 {
            *g = floor_rel * top;
            count += 1;
        }
    }
    count
}

/// The reference's autospectra on one line, negatives read as zero.
fn autospectra(reference: &HermitianStack, line: usize) -> Vec<f64> {
    reference
        .diagonal(line)
        .into_iter()
        .map(|v| v.max(0.0))
        .collect()
}

fn check_dims(
    frf: &MatrixStack,
    reference: &HermitianStack,
    band: (usize, usize),
) -> Result<(), LawError> {
    let (lines, nc, _) = frf.dims();
    if reference.lines() != lines || reference.n() != nc {
        return Err(LawError(format!(
            "the reference is {} lines by {}, the frequency response {lines} lines by {nc} \
             controls",
            reference.lines(),
            reference.n()
        )));
    }
    if band.0 >= band.1 || band.1 > lines {
        return Err(LawError(format!(
            "band [{}, {}) is not inside 0..{lines}",
            band.0, band.1
        )));
    }
    Ok(())
}

/// Independent drive levels over the whole grid.
#[derive(Clone, Debug, PartialEq)]
pub struct IndependentLevels {
    /// Drive autospectra, `lines * drives`, line-major; zero outside the band.
    pub levels: Vec<f64>,
    /// Per line, how many drives' solved levels were negative and were set by
    /// the negative rule; zero outside the band.
    pub negative: Vec<f64>,
}

/// The independent drive levels for `reference` through `frf` on the lines
/// of `band`: per line `g = S+ r` with `r` the reference autospectra and `S+`
/// the regularized inverse of the squared magnitudes of `frf` (Mayes and
/// Rohe, Eqs. 3 to 5), each negative level set to `negative_floor` times the
/// line's largest (0: zero).
pub fn independent_levels(
    frf: &MatrixStack,
    reference: &HermitianStack,
    band: (usize, usize),
    regularization_constant: f64,
    negative_floor: f64,
) -> Result<IndependentLevels, LawError> {
    check_dims(frf, reference, band)?;
    let rules = LevelRules {
        negative_floor,
        ..LevelRules::tikhonov(regularization_constant)
    };
    let specified = band_autospectra(reference, band);
    let system = LevelSystem::new(&band_matrix(frf, band), &specified, &rules)?;
    let (levels, negatives) = first_levels(&system, &specified, &rules);
    let (lines, _, nd) = frf.dims();
    let mut out = IndependentLevels {
        levels: vec![0.0; lines * nd],
        negative: vec![0.0; lines],
    };
    out.levels[band.0 * nd..band.1 * nd].copy_from_slice(&levels);
    for (o, n) in out.negative[band.0..].iter_mut().zip(&negatives) {
        *o = n.solved as f64;
    }
    Ok(out)
}

/// The levels for the autospectra `specified` (Mayes and Rohe, Eq. 5: `|v|^2 = S+ |x|^2`), drives
/// per in-band line, and what was done about negative ones.
fn first_levels(
    system: &LevelSystem,
    specified: &[f64],
    rules: &LevelRules,
) -> (Vec<f64>, Vec<Negatives>) {
    let (nc, nd) = (system.nc, system.nd);
    let nb = specified.len() / nc;
    let mut levels = vec![0.0; nb * nd];
    let none = vec![0.0; nd];
    let negatives = over_line_chunks(&mut levels, nd, nb, |first, chunk| {
        let mut out = Vec::new();
        for (k, g) in chunk.chunks_mut(nd).enumerate() {
            let i = first + k;
            let t = &specified[i * nc..(i + 1) * nc];
            system.apply(i, t, g);
            out.push(bound_levels(system, rules, i, &none, t, g));
        }
        out
    });
    (levels, negatives.concat())
}

/// The diagonal drive of `levels` (`lines * drives`).
fn diagonal_drive(levels: &[f64], lines: usize, nd: usize) -> HermitianStack {
    let mut g = HermitianStack::zeros(lines, nd);
    for line in 0..lines {
        for d in 0..nd {
            let v = levels[line * nd + d];
            if v != 0.0 {
                g.set(line, d, d, C64::new(v, 0.0));
            }
        }
    }
    g
}

/// The nearly independent reference for `reference` through `frf` on the lines
/// of `band` (zero outside), and the independent levels it was formed from.
///
/// Per line: the independent levels `g` (with negative levels set to zero),
/// the trial response `S_YYI = H diag(g) H^H` (Cap, Norman and Smallwood,
/// Eq. 4), and its rescale `S_YYIC(i,j) = S_YYI(i,j) sqrt(r_i r_j) /
/// sqrt(S_YYI(i,i) S_YYI(j,j))` to the reference autospectra `r` (their
/// Appendix A, p. 12), which keeps every pair's coherence and phase. A control
/// with no trial autospectrum keeps its specified one and is left independent.
/// Positive semi-definite by construction.
pub fn nearly_independent_reference(
    frf: &MatrixStack,
    reference: &HermitianStack,
    band: (usize, usize),
    regularization_constant: f64,
) -> Result<(HermitianStack, IndependentLevels), LawError> {
    let levels = independent_levels(frf, reference, band, regularization_constant, 0.0)?;
    let nd = frf.cols();
    let target = rescaled_response(
        frf,
        reference,
        band,
        &levels.levels[band.0 * nd..band.1 * nd],
    );
    Ok((target, levels))
}

/// The response that the independent levels `levels` (drives per in-band line) would produce, with
/// its autospectra brought to the reference's.
fn rescaled_response(
    frf: &MatrixStack,
    reference: &HermitianStack,
    band: (usize, usize),
    levels: &[f64],
) -> HermitianStack {
    let (lines, nc, nd) = frf.dims();
    let mut target = HermitianStack::zeros(lines, nc);
    let per = HermitianStack::packed_len(nc);
    let mut b = vec![ZERO; nc * nd];
    let mut trial = vec![ZERO; per];
    for line in band.0..band.1 {
        let h = frf.line(line);
        let g = &levels[(line - band.0) * nd..(line - band.0 + 1) * nd];
        for r in 0..nc {
            for d in 0..nd {
                b[r * nd + d] = h[r * nd + d] * g[d].sqrt();
            }
        }
        // S_YYI = (H diag(sqrt g)) (H diag(sqrt g))^H = H diag(g) H^H.
        gram_packed(&b, nc, nd, &mut trial);
        let at = |r: usize, c: usize| trial[HermitianStack::packed_index(nc, r, c)];
        let want = autospectra(reference, line);
        let scale: Vec<f64> = (0..nc)
            .map(|i| {
                let t = at(i, i).re;
                if t > 0.0 {
                    (want[i] / t).sqrt()
                } else {
                    0.0
                }
            })
            .collect();
        for r in 0..nc {
            target.set(line, r, r, C64::new(want[r], 0.0));
            for c in (r + 1)..nc {
                target.set(line, r, c, at(r, c) * (scale[r] * scale[c]));
            }
        }
    }
    target
}

// ---------------------------------------------------------------------------
// Declarations
// ---------------------------------------------------------------------------

fn regularization_constant_param() -> ParamDecl {
    ParamDecl {
        key: "regularization_constant",
        label: "Regularization constant",
        help: "The Tikhonov constant of the independent-drive solve, relative to the largest \
               diagonal element of the normal matrix of squared frequency-response \
               magnitudes on each line, or to each drive's own element when errors are fitted \
               relative to the reference. 0.01 is the published value; 0 solves by the plain \
               pseudo-inverse.",
        kind: ParamKindDecl::Number {
            unit: "",
            min: 0.0,
            max: 1.0,
            step: 1e-3,
            default: 0.01,
        },
    }
}

/// The shared convergence factor, defaulting to 1: Eq. 6 whole.
fn independent_convergence_param() -> ParamDecl {
    let shared = convergence_param();
    let kind = match shared.kind {
        ParamKindDecl::Number {
            unit,
            min,
            max,
            step,
            ..
        } => ParamKindDecl::Number {
            unit,
            min,
            max,
            step,
            default: 1.0,
        },
        other => other,
    };
    ParamDecl {
        help: "The fraction of each loop's step applied. 1, the default, is the published \
               whole step, which passes measurement noise to the drive; smaller values \
               converge more slowly and average the noise.",
        kind,
        ..shared
    }
}

fn relative_fit_param(default: bool, help: &'static str) -> ParamDecl {
    ParamDecl {
        key: "relative_fit",
        label: "Fit relative to the reference",
        help,
        kind: ParamKindDecl::Toggle(default),
    }
}

fn constrained_levels_param(default: bool) -> ParamDecl {
    ParamDecl {
        key: "constrained_levels",
        label: "Solve with no level below zero",
        help: "Where a drive level is solved below zero, solves the line again with every level \
               held at zero or above, so the others make up for it. Off, the level is set and \
               the others stay as they were solved, as published.",
        kind: ParamKindDecl::Toggle(default),
    }
}

fn diag_negative() -> DiagDecl {
    DiagDecl {
        key: "negative_levels",
        label: "Negative drive levels",
        unit: "",
        help: "How many drives' solved autospectra were below zero on each line, counted \
               before the constrained solve or the published rule, and before the change limit. At \
               the seed a count marks a line where independent drives cannot meet the reference \
               autospectra. On later loops it also counts a step that overshoots below zero, and a \
               counted level may still be played above zero where the fall limit holds it. 0 out \
               of band.",
        kind: DiagKind::PerLine,
    }
}

fn diag_at_zero() -> DiagDecl {
    DiagDecl {
        key: "levels_at_zero",
        label: "Drives off after the solve",
        unit: "",
        help: "How many drives the constrained solve left at zero on each line. On such a line \
               independent drives cannot meet the reference autospectra.",
        kind: DiagKind::PerLine,
    }
}

fn diag_unsolved() -> DiagDecl {
    DiagDecl {
        key: "unsolved_lines",
        label: "Lines the constrained solve gave up",
        unit: "",
        help: "Counts the lines with numbers too large or too ill-placed for that solve. A \
               negative level on them became zero, or the negative level floor.",
        kind: DiagKind::Scalar,
    }
}

fn value(key: &str, data: DiagnosticData) -> DiagnosticValue {
    DiagnosticValue {
        key: key.into(),
        data,
    }
}

/// The in-band values `v` on the whole grid, `outside` elsewhere.
fn on_grid(
    lines: usize,
    band: (usize, usize),
    outside: f64,
    v: impl Iterator<Item = f64>,
) -> DiagnosticData {
    let mut out = vec![outside; lines];
    for (o, v) in out[band.0..band.1].iter_mut().zip(v) {
        *o = v;
    }
    DiagnosticData::PerLine(out)
}

/// `negative_levels`, `levels_at_zero` and `unsolved_lines`.
fn negative_values(
    lines: usize,
    band: (usize, usize),
    negatives: &[Negatives],
) -> [DiagnosticValue; 3] {
    let count = |f: &dyn Fn(&Negatives) -> usize| {
        on_grid(lines, band, 0.0, negatives.iter().map(|n| f(n) as f64))
    };
    let unsolved = negatives.iter().filter(|n| n.failed).count();
    [
        value("negative_levels", count(&|n| n.solved)),
        value("levels_at_zero", count(&|n| n.at_zero)),
        value("unsolved_lines", DiagnosticData::Scalar(unsolved as f64)),
    ]
}

fn check_range(key: &str, v: f64, lo: f64, hi: f64) -> Result<(), LawError> {
    if v.is_finite() && v >= lo && v <= hi {
        Ok(())
    } else {
        Err(LawError(format!(
            "parameter `{key}` must be in [{lo}, {hi}], got {v}"
        )))
    }
}

/// Refuse a frequency response of the wrong size, and one with a value in the band that is not
/// finite.
fn check_frf(setup: &MimoSetup, frf: &MatrixStack) -> Result<(), LawError> {
    let (lines, nc, nd) = (setup.lines, setup.controls, setup.drives);
    if frf.dims() != (lines, nc, nd) {
        return Err(LawError(format!(
            "the frequency response is {:?}, expected ({lines}, {nc}, {nd})",
            frf.dims()
        )));
    }
    let bad = in_band(setup, frf)
        .iter()
        .position(|h| !(h.re.is_finite() && h.im.is_finite()));
    if let Some(i) = bad {
        return Err(LawError(format!(
            "the frequency response has a value that is not finite on line {}",
            setup.band.0 + i / (nc * nd)
        )));
    }
    Ok(())
}

/// The in-band lines of `frf`.
fn in_band<'a>(setup: &MimoSetup, frf: &'a MatrixStack) -> &'a [C64] {
    let per = setup.controls * setup.drives;
    &frf.data()[setup.band.0 * per..setup.band.1 * per]
}

/// Refuse a response of the wrong size, and one with an autospectrum in the band that is not a
/// finite number.
fn check_response(setup: &MimoSetup, response: &HermitianStack) -> Result<(), LawError> {
    let (lines, nc) = (setup.lines, setup.controls);
    if (response.lines(), response.n()) != (lines, nc) {
        return Err(LawError(format!(
            "the response is {} lines by {}, expected {lines} by {nc}",
            response.lines(),
            response.n()
        )));
    }
    for line in setup.band.0..setup.band.1 {
        for c in 0..nc {
            if !response.get(line, c, c).re.is_finite() {
                return Err(LawError(format!(
                    "the response of control {} is not a finite number on line {line}",
                    c + 1
                )));
            }
        }
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Independent drives
// ---------------------------------------------------------------------------

/// The settings of [`IndependentDrivesLaw`].
#[derive(Clone, Debug, PartialEq)]
pub struct IndependentConfig {
    /// The Tikhonov constant relative to the largest diagonal of `A^T A`.
    pub regularization_constant: f64,
    /// A negative level is set to this fraction of the line's largest.
    pub negative_floor: f64,
    /// The largest rise per loop of a drive autospectrum, percent.
    pub limit_up_percent: f64,
    /// The largest fall per loop of a drive autospectrum, percent.
    pub limit_down_percent: f64,
    /// The fraction of the Eq. 6 step applied: 1, the default, is the
    /// published whole step.
    pub convergence: f64,
    /// Divide each control's equation by its reference.
    pub relative_fit: bool,
    /// Solve again with no level below zero where one came out below.
    pub constrained_levels: bool,
}

impl Default for IndependentConfig {
    fn default() -> Self {
        IndependentConfig {
            regularization_constant: 0.01,
            negative_floor: 0.0,
            limit_up_percent: 100.0,
            limit_down_percent: 67.0,
            convergence: 1.0,
            relative_fit: false,
            constrained_levels: true,
        }
    }
}

impl IndependentConfig {
    /// Set the parameter `key`.
    pub fn set(&mut self, key: &str, v: &ParamVal) -> Result<(), LawError> {
        match key {
            "regularization_constant" => self.regularization_constant = v.number(key)?,
            "negative_floor" => self.negative_floor = v.number(key)?,
            "limit_up_percent" => self.limit_up_percent = v.number(key)?,
            "limit_down_percent" => self.limit_down_percent = v.number(key)?,
            "convergence" => self.convergence = v.number(key)?,
            "relative_fit" => self.relative_fit = v.toggle(key)?,
            "constrained_levels" => self.constrained_levels = v.toggle(key)?,
            other => return Err(LawError(format!("parameter `{other}` is not declared"))),
        }
        Ok(())
    }

    fn check(&self) -> Result<(), LawError> {
        check_range(
            "regularization_constant",
            self.regularization_constant,
            0.0,
            1.0,
        )?;
        check_range("negative_floor", self.negative_floor, 0.0, 0.1)?;
        check_range("limit_up_percent", self.limit_up_percent, 1.0, 1000.0)?;
        check_range("limit_down_percent", self.limit_down_percent, 1.0, 99.0)?;
        check_range("convergence", self.convergence, 0.1, 1.0)
    }

    fn rules(&self) -> LevelRules {
        LevelRules {
            constant: self.regularization_constant,
            relative: self.relative_fit,
            constrained: self.constrained_levels,
            negative_floor: self.negative_floor,
        }
    }
}

/// The independent-drives law for one run.
pub struct IndependentDrivesLaw {
    setup: MimoSetup,
    cfg: IndependentConfig,
    /// The reference autospectra of the in-band lines, controls per line.
    specified: Vec<f64>,
    /// The in-band frequency response the system was formed from, and the system.
    system: Option<(Vec<C64>, LevelSystem)>,
    last: Option<HermitianStack>,
}

impl IndependentDrivesLaw {
    /// The law for `setup` with `cfg`.
    pub fn new(setup: &MimoSetup, cfg: &IndependentConfig) -> Result<Self, LawError> {
        setup.check()?;
        cfg.check()?;
        Ok(IndependentDrivesLaw {
            specified: band_autospectra(&setup.reference, setup.band),
            setup: setup.clone(),
            cfg: cfg.clone(),
            system: None,
            last: None,
        })
    }

    /// The level system for `frf`, formed again only when its in-band lines changed.
    fn refresh(&mut self, frf: &MatrixStack) -> Result<(), LawError> {
        check_frf(&self.setup, frf)?;
        let band = self.setup.band;
        let inband = in_band(&self.setup, frf);
        if self.system.as_ref().is_none_or(|(key, _)| key != inband) {
            let system =
                LevelSystem::new(&band_matrix(frf, band), &self.specified, &self.cfg.rules())?;
            self.system = Some((inband.to_vec(), system));
        }
        Ok(())
    }

    /// The drive of the in-band `levels`, and the loop's report.
    fn outputs(
        &mut self,
        levels: &[f64],
        negatives: &[Negatives],
        limited: usize,
        first: bool,
    ) -> Result<MimoLoopOutputs, LawError> {
        let (lines, nd, band) = (self.setup.lines, self.setup.drives, self.setup.band);
        if let Some(i) = levels.iter().position(|v| !v.is_finite()) {
            return Err(LawError(format!(
                "the level of drive {} is not a finite number on line {}",
                i % nd + 1,
                band.0 + i / nd
            )));
        }
        let mut grid = vec![0.0; lines * nd];
        grid[band.0 * nd..band.1 * nd].copy_from_slice(levels);
        let drive = diagonal_drive(&grid, lines, nd);
        let correction_db = match &self.last {
            Some(last) if !first => largest_change_db(last, &drive, band),
            _ => 0.0,
        };
        self.last = Some(drive.clone());
        let [negative, at_zero, unsolved] = negative_values(lines, band, negatives);
        Ok(MimoLoopOutputs {
            drive,
            diagnostics: vec![
                value("correction_db", DiagnosticData::Scalar(correction_db)),
                negative,
                value("limited", DiagnosticData::Scalar(limited as f64)),
                at_zero,
                unsolved,
            ],
        })
    }
}

impl MimoControlLaw for IndependentDrivesLaw {
    fn needs(&self) -> &[MimoInput] {
        &NEEDS
    }

    fn shapes(&self) -> &[MimoShape] {
        &ALL_SHAPES
    }

    fn seed(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.refresh(inputs.frf)?;
        let (_, system) = self.system.as_ref().expect("formed above");
        let (levels, negatives) = first_levels(system, &self.specified, &self.cfg.rules());
        self.outputs(&levels, &negatives, 0, true)
    }

    fn iterate(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        if self.last.is_none() {
            return Err(LawError("iterate was called before seed".into()));
        }
        let played = inputs
            .last_drive
            .ok_or_else(|| LawError("the core did not pass the last drive".into()))?;
        let (lines, nc, nd, band) = (
            self.setup.lines,
            self.setup.controls,
            self.setup.drives,
            self.setup.band,
        );
        if played.lines() != lines || played.n() != nd {
            return Err(LawError(format!(
                "the last drive is {} lines by {}, expected {lines} by {nd}",
                played.lines(),
                played.n()
            )));
        }
        check_response(&self.setup, inputs.response)?;
        self.refresh(inputs.frf)?;
        let (_, system) = self.system.as_ref().expect("formed above");
        let rules = self.cfg.rules();
        let step = self.cfg.convergence;
        let up = 1.0 + self.cfg.limit_up_percent / 100.0;
        let down = 1.0 - self.cfg.limit_down_percent / 100.0;
        // Each drive's in-band mean as played: the base a rise from zero is
        // measured from.
        let means: Vec<f64> = (0..nd)
            .map(|d| {
                let s: f64 = (band.0..band.1)
                    .map(|l| played.get(l, d, d).re.max(0.0))
                    .sum();
                s / (band.1 - band.0) as f64
            })
            .collect();
        let nb = band.1 - band.0;
        let specified = &self.specified;
        let mut levels = vec![0.0; nb * nd];
        let done = over_line_chunks(&mut levels, nd, nb, |first, chunk| {
            let mut negatives = Vec::new();
            let mut limited = 0usize;
            let mut err = vec![0.0; nc];
            let mut change = vec![0.0; nd];
            for (k, g) in chunk.chunks_mut(nd).enumerate() {
                let i = first + k;
                let line = band.0 + i;
                let want = &specified[i * nc..(i + 1) * nc];
                // Nothing is specified: nothing is played, whatever the sensors read.
                if want.iter().all(|t| *t == 0.0) {
                    negatives.push(Negatives::default());
                    continue;
                }
                let got = inputs.response.diagonal(line);
                for c in 0..nc {
                    err[c] = want[c] - got[c];
                }
                // Mayes and Rohe, Eq. 6: |v_d|^2 = |v_i|^2 + S+ (|x_d|^2 - |x_i|^2),
                // times the convergence factor (1: the whole step).
                system.apply(i, &err, &mut change);
                let last: Vec<f64> = played
                    .diagonal(line)
                    .into_iter()
                    .map(|v| v.max(0.0))
                    .collect();
                for d in 0..nd {
                    g[d] = last[d] + step * change[d];
                }
                err.iter_mut().for_each(|e| *e *= step);
                negatives.push(bound_levels(system, &rules, i, &last, &err, g));
                // Mayes and Rohe, section 7.4: at most +100 and -67 percent a loop.
                for d in 0..nd {
                    let base = last[d].max(LIMIT_FLOOR * means[d]);
                    if base > 0.0 && g[d] > base * up {
                        g[d] = base * up;
                        limited += 1;
                    } else if last[d] > 0.0 && g[d] < last[d] * down {
                        g[d] = last[d] * down;
                        limited += 1;
                    }
                }
            }
            (negatives, limited)
        });
        let limited = done.iter().map(|(_, l)| l).sum();
        let negatives: Vec<Negatives> = done.into_iter().flat_map(|(n, _)| n).collect();
        self.outputs(&levels, &negatives, limited, false)
    }
}

impl BuiltinMimoLaw for IndependentDrivesLaw {
    fn spec() -> LawSpec {
        LawSpec {
            name: "independent drives",
            version: "2.0.0",
            author: "Hertzforge",
            summary: "Uncorrelated drives, a diagonal drive matrix on every line. The seed solves \
                      the real system of squared frequency-response magnitudes for the drive \
                      autospectra that produce the reference autospectra, by a Tikhonov \
                      pseudo-inverse (Mayes and Rohe; Schultz; Hunter, Cross and Nelson). A line \
                      with a level below zero is solved again with none allowed below it. Each \
                      loop adds the same solve of the \
                      autospectrum error to the levels last played, each drive limited to \
                      +100 / -67 percent a loop (Mayes and Rohe); a convergence factor below \
                      1 takes part of the step. It matches autospectra only: \
                      the cross terms are whatever the structure makes of uncorrelated drives.",
            params: vec![
                regularization_constant_param(),
                ParamDecl {
                    key: "negative_floor",
                    label: "Negative level floor",
                    help: "A solved drive autospectrum below zero is set to this fraction of \
                           the line's largest solved level. 0 sets it to zero, the published \
                           rule. Used where the solve with no level below zero is off or finds \
                           no answer.",
                    kind: ParamKindDecl::Number {
                        unit: "",
                        min: 0.0,
                        max: 0.1,
                        step: 1e-3,
                        default: 0.0,
                    },
                },
                ParamDecl {
                    key: "limit_up_percent",
                    label: "Largest rise per loop",
                    help: "The most a drive's autospectrum may rise on a line in one loop, \
                           percent of its level played last loop. The controller's own cap \
                           still applies.",
                    kind: ParamKindDecl::Number {
                        unit: "%",
                        min: 1.0,
                        max: 1000.0,
                        step: 1.0,
                        default: 100.0,
                    },
                },
                ParamDecl {
                    key: "limit_down_percent",
                    label: "Largest fall per loop",
                    help: "The most a drive's autospectrum may fall on a line in one loop, \
                           percent of its level played last loop. The controller's own cap \
                           still applies.",
                    kind: ParamKindDecl::Number {
                        unit: "%",
                        min: 1.0,
                        max: 99.0,
                        step: 1.0,
                        default: 67.0,
                    },
                },
                independent_convergence_param(),
                relative_fit_param(
                    false,
                    "Makes each control's error small relative to its own reference, so a quiet \
                     control counts as much as a loud one. The test then starts low by the \
                     regularization constant and comes up over a few loops, and a reference out \
                     of reach is missed from below. Off, errors count in the units of the \
                     spectrum, as published.",
                ),
                constrained_levels_param(true),
            ],
            diagnostics: vec![
                diag_correction(),
                diag_negative(),
                DiagDecl {
                    key: "limited",
                    label: "Limited drive levels",
                    unit: "",
                    help: "Drive autospectra, over all lines, held to the per-loop change \
                           limit this loop. 0 at the seed.",
                    kind: DiagKind::Scalar,
                },
                diag_at_zero(),
                diag_unsolved(),
            ],
            shapes: ALL_SHAPES.to_vec(),
            needs: NEEDS.to_vec(),
        }
    }

    fn build(setup: &MimoSetup, params: &[(String, ParamVal)]) -> Result<Self, LawError> {
        let mut cfg = IndependentConfig::default();
        for (k, v) in params {
            cfg.set(k, v)?;
        }
        Self::new(setup, &cfg)
    }
}

// ---------------------------------------------------------------------------
// Nearly independent drives
// ---------------------------------------------------------------------------

/// The settings of [`NearlyIndependentLaw`].
#[derive(Clone, Debug, PartialEq)]
pub struct NearlyIndependentConfig {
    /// The Tikhonov constant of the independent-drive solve.
    pub regularization_constant: f64,
    /// The convergence factor `e` of the closed loop.
    pub convergence: f64,
    /// Divide each control's equation by its reference.
    pub relative_fit: bool,
    /// Solve again with no level below zero where one came out below.
    pub constrained_levels: bool,
    /// The largest error of undamped independent levels, relative to the reference, on a line
    /// that keeps them; 0 for no such lines.
    pub met_tolerance: f64,
    /// Bring the first drive's predicted total to the specified total.
    pub match_level: bool,
    /// Correct the drive from the measured response.
    pub closed_loop: bool,
}

impl Default for NearlyIndependentConfig {
    fn default() -> Self {
        NearlyIndependentConfig {
            regularization_constant: 0.01,
            convergence: 0.5,
            relative_fit: true,
            constrained_levels: true,
            met_tolerance: 1e-9,
            match_level: true,
            closed_loop: true,
        }
    }
}

/// The largest tolerance for calling a line met. A ten-thousandth is 0.0004 dB, some hundred times
/// less than the scatter of a reading of 1000 averages, so a line called met reads as met.
const LARGEST_TOLERANCE: f64 = 1e-4;

impl NearlyIndependentConfig {
    /// Set the parameter `key`.
    pub fn set(&mut self, key: &str, v: &ParamVal) -> Result<(), LawError> {
        match key {
            "regularization_constant" => self.regularization_constant = v.number(key)?,
            "convergence" => self.convergence = v.number(key)?,
            "relative_fit" => self.relative_fit = v.toggle(key)?,
            "constrained_levels" => self.constrained_levels = v.toggle(key)?,
            "met_tolerance" => self.met_tolerance = v.number(key)?,
            "match_level" => self.match_level = v.toggle(key)?,
            "closed_loop" => self.closed_loop = v.toggle(key)?,
            other => return Err(LawError(format!("parameter `{other}` is not declared"))),
        }
        Ok(())
    }
}

/// The nearly-independent-drives law for one run. In the closed loop the reference is formed at
/// the seed, from the frequency response the core hands the law; with no feedback it is formed
/// again whenever that changes.
pub struct NearlyIndependentLaw {
    setup: MimoSetup,
    cfg: NearlyIndependentConfig,
    /// The reference autospectra of the in-band lines, controls per line.
    specified: Vec<f64>,
    running: Option<Running>,
}

/// What the law holds once it has a first drive.
struct Running {
    inner: FactorLoop,
    /// How the reference was formed: this law's own reports, the same on every loop until it is
    /// formed again.
    formed: Vec<DiagnosticValue>,
    /// With no feedback, the in-band frequency response the drive came from and the drive's own
    /// report.
    open: Option<(Vec<C64>, MimoLoopOutputs)>,
}

/// Which in-band lines independent drives meet the reference on, by the undamped solve, and their
/// levels (drives per line, only those lines' set).
fn lines_met(
    frf_band: &MatrixStack,
    specified: &[f64],
    relative: bool,
    tolerance: f64,
) -> Result<(Vec<bool>, Vec<f64>), LawError> {
    let (nb, nc, nd) = frf_band.dims();
    let mut exact = vec![false; nb];
    let mut levels = vec![0.0; nb * nd];
    if tolerance <= 0.0 {
        return Ok((exact, levels));
    }
    let rules = LevelRules {
        relative,
        ..LevelRules::tikhonov(0.0)
    };
    let system = LevelSystem::new(frf_band, specified, &rules)?;
    let mut g = vec![0.0; nd];
    for i in 0..nb {
        let t = &specified[i * nc..(i + 1) * nc];
        let a = &system.a[i * nc * nd..(i + 1) * nc * nd];
        let weights = &system.weights[i * nc..(i + 1) * nc];
        system.apply(i, t, &mut g);
        g.iter_mut().for_each(|v| *v = v.max(0.0));
        let (mut error, mut size) = (0.0, 0.0);
        for r in 0..nc {
            // A control with no reference has no weight in the solve, but independent drives that
            // move it do not give the loop its reference: here it counts as the loudest does.
            let w = if weights[r] > 0.0 { weights[r] } else { 1.0 };
            let y: f64 = (0..nd).map(|d| a[r * nd + d] * g[d]).sum();
            error += (w * (y - t[r])).powi(2);
            size += (w * t[r]).powi(2);
        }
        if size > 0.0 && error.sqrt() <= tolerance * size.sqrt() {
            exact[i] = true;
            levels[i * nd..(i + 1) * nd].copy_from_slice(&g);
        }
    }
    Ok((exact, levels))
}

impl NearlyIndependentLaw {
    /// The law for `setup` with `cfg`.
    pub fn new(setup: &MimoSetup, cfg: &NearlyIndependentConfig) -> Result<Self, LawError> {
        setup.check()?;
        check_range(
            "regularization_constant",
            cfg.regularization_constant,
            0.0,
            1.0,
        )?;
        check_range("met_tolerance", cfg.met_tolerance, 0.0, LARGEST_TOLERANCE)?;
        Ok(NearlyIndependentLaw {
            specified: band_autospectra(&setup.reference, setup.band),
            setup: setup.clone(),
            cfg: cfg.clone(),
            running: None,
        })
    }

    /// Form the reference from `frf`, and the first drive for it.
    fn start(
        &self,
        frf: &MatrixStack,
    ) -> Result<(FactorLoop, Step, Vec<DiagnosticValue>), LawError> {
        let s = &self.setup;
        check_frf(s, frf)?;
        let (nc, nd, band) = (s.controls, s.drives, s.band);
        let nb = band.1 - band.0;
        let frf_band = band_matrix(frf, band);
        let rules = LevelRules {
            relative: self.cfg.relative_fit,
            constrained: self.cfg.constrained_levels,
            ..LevelRules::tikhonov(self.cfg.regularization_constant)
        };
        let system = LevelSystem::new(&frf_band, &self.specified, &rules)?;
        let (mut levels, mut negatives) = first_levels(&system, &self.specified, &rules);
        let (exact, undamped) = lines_met(
            &frf_band,
            &self.specified,
            self.cfg.relative_fit,
            self.cfg.met_tolerance,
        )?;
        for i in (0..nb).filter(|&i| exact[i]) {
            let at = i * nd..(i + 1) * nd;
            levels[at.clone()].copy_from_slice(&undamped[at]);
            negatives[i] = Negatives::default();
        }
        let target = rescaled_response(frf, &s.reference, band, &levels);
        let settings = LoopSettings {
            convergence: self.cfg.convergence,
            cap_up_db: 3.5,
            cap_down_db: 6.0,
            rank_tol: 1e-6,
        };
        let mut inner = FactorLoop::new(s, &target, pareto::loop_rule(), settings)?;
        let mut step = inner.seed(frf)?;

        // The level match, on every line that is not exact.
        let mut factor = vec![1.0; nb];
        let mut undefined = 0usize;
        if self.cfg.match_level {
            for i in (0..nb).filter(|&i| !exact[i]) {
                let line = band.0 + i;
                // With the whole frequency response: the structure also answers in the directions
                // the inverse left out.
                let predicted = predicted_total(frf.line(line), &step.drive, line);
                let wanted: f64 = self.specified[i * nc..(i + 1) * nc].iter().sum();
                let by = wanted / predicted;
                if by > 0.0 && by.is_finite() {
                    factor[i] = by;
                } else {
                    undefined += 1;
                }
            }
            inner.scale_first(&mut step, &factor)?;
        }

        // The uncorrelated drives themselves, where the loop can keep them or there is none.
        let mut unheld = 0usize;
        for i in (0..nb).filter(|&i| exact[i]) {
            let held = inner.holds_every_drive(i);
            unheld += usize::from(!held);
            if held || !self.cfg.closed_loop {
                for r in 0..nd {
                    for c in r..nd {
                        let v = if r == c { levels[i * nd + r] } else { 0.0 };
                        step.drive.set(band.0 + i, r, c, C64::new(v, 0.0));
                    }
                }
            }
        }

        let mut formed = negative_values(s.lines, band, &negatives).to_vec();
        formed.extend([
            value(
                "lines_met",
                on_grid(s.lines, band, 0.0, exact.iter().map(|e| f64::from(*e))),
            ),
            value(
                "met_lines_replaced",
                DiagnosticData::Scalar(if self.cfg.closed_loop {
                    unheld as f64
                } else {
                    0.0
                }),
            ),
            value(
                "total_gain",
                on_grid(s.lines, band, 1.0, factor.iter().copied()),
            ),
            value(
                "total_gain_skipped",
                DiagnosticData::Scalar(undefined as f64),
            ),
        ]);
        Ok((inner, step, formed))
    }

    /// The first drive, or with no feedback a new one for `frf`, and `last` to measure its change
    /// from.
    fn restart(
        &mut self,
        frf: &MatrixStack,
        last: Option<HermitianStack>,
    ) -> Result<MimoLoopOutputs, LawError> {
        let (inner, mut step, formed) = self.start(frf)?;
        if let Some(last) = last {
            step.correction_db = largest_change_db(&last, &step.drive, self.setup.band);
        }
        let out = step.outputs(true);
        let open =
            (!self.cfg.closed_loop).then(|| (in_band(&self.setup, frf).to_vec(), out.clone()));
        self.running = Some(Running {
            inner,
            formed,
            open,
        });
        Ok(self.with_formed(out))
    }

    fn with_formed(&self, mut out: MimoLoopOutputs) -> MimoLoopOutputs {
        if let Some(r) = &self.running {
            out.diagnostics.extend(r.formed.iter().cloned());
        }
        out
    }
}

/// The total over the controls that `h` (one line, controls by drives) predicts for the drive `s`
/// on `line`: the trace of `H S H^H`.
fn predicted_total(h: &[C64], s: &HermitianStack, line: usize) -> f64 {
    let nd = s.n();
    let mut total = 0.0;
    for row in h.chunks(nd) {
        for c in 0..nd {
            let hs: C64 = (0..nd).map(|i| row[i] * s.get(line, i, c)).sum();
            total += (hs * row[c].conj()).re;
        }
    }
    total
}

impl MimoControlLaw for NearlyIndependentLaw {
    fn needs(&self) -> &[MimoInput] {
        &[]
    }

    fn shapes(&self) -> &[MimoShape] {
        &ALL_SHAPES
    }

    fn seed(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.restart(inputs.frf, None)
    }

    fn iterate(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        check_frf(&self.setup, inputs.frf)?;
        let Some(running) = self.running.as_mut() else {
            return Err(LawError("iterate was called before seed".into()));
        };
        if let Some((key, out)) = &running.open {
            let mut out = out.clone();
            if in_band(&self.setup, inputs.frf) != key {
                return self.restart(inputs.frf, Some(out.drive));
            }
            for d in &mut out.diagnostics {
                if d.key == "correction_db" {
                    d.data = DiagnosticData::Scalar(0.0);
                }
            }
            return Ok(self.with_formed(out));
        }
        check_response(&self.setup, inputs.response)?;
        let out = running
            .inner
            .iterate(inputs.frf, inputs.response, inputs.loop_spectra)?
            .outputs(true);
        Ok(self.with_formed(out))
    }
}

impl BuiltinMimoLaw for NearlyIndependentLaw {
    fn spec() -> LawSpec {
        let d = NearlyIndependentConfig::default();
        LawSpec {
            name: "nearly independent drives",
            version: "2.0.0",
            author: "Hertzforge",
            summary: "Keeps the specified autospectra and takes each pair's coherence and phase \
                      from the response that independent drives would produce: the drive \
                      autospectra solved from the squared frequency-response magnitudes, \
                      their response through the frequency \
                      response, rescaled to the specified autospectra (Smallwood's independent \
                      drive algorithm as Cap, Norman and Smallwood state it; the nearly \
                      independent drive algorithm of Hunter, Cross and Nelson). The drives \
                      are coupled just enough to reach that reference. Lines that independent \
                      drives meet exactly keep them. Then runs the default \
                      law's closed loop on it, or, with the closed loop off, holds the drive the \
                      frequency response gives.",
            params: vec![
                regularization_constant_param(),
                convergence_param(),
                ParamDecl {
                    key: "closed_loop",
                    label: "Correct from the response",
                    help: "Corrects the drive from the measured response on every loop. Off, the \
                           drive comes from the frequency response alone and changes only when \
                           that is updated, so its errors stay in the response; the convergence \
                           factor then does nothing.",
                    kind: ParamKindDecl::Toggle(d.closed_loop),
                },
                relative_fit_param(
                    d.relative_fit,
                    "Makes each control's error small relative to its own reference when the \
                     independent levels are solved, so a quiet control counts as much as a loud \
                     one. Only the coherence and phase of their response are used, so the level \
                     it starts from does not matter. Off, errors count in the units of the \
                     spectrum, as published.",
                ),
                constrained_levels_param(d.constrained_levels),
                ParamDecl {
                    key: "met_tolerance",
                    label: "Tolerance of a line that is met (0: off)",
                    help: "Where independent drives meet the reference within this relative \
                           error, they are the drive on that line and are not coupled. It only \
                           has to tell rounding from a real misfit. 0 treats every line alike, as \
                           published.",
                    kind: ParamKindDecl::Number {
                        unit: "",
                        min: 0.0,
                        max: LARGEST_TOLERANCE,
                        step: 1e-9,
                        default: d.met_tolerance,
                    },
                },
                ParamDecl {
                    key: "match_level",
                    label: "Match the total level",
                    help: "Multiplies the first drive on each line so that the total over the \
                           controls it is predicted to give is the specified total. Matters where \
                           the inverse cannot reach the whole reference, with more controls than \
                           drives. Off, the first drive has the level the inverse gives.",
                    kind: ParamKindDecl::Toggle(d.match_level),
                },
            ],
            diagnostics: vec![
                diag_condition(),
                diag_kept(),
                diag_correction(),
                diag_clamped(),
                diag_held(),
                DiagDecl {
                    help: "How many drives' independent levels were solved below zero on \
                           each line when the reference was formed. 0 out of band.",
                    ..diag_negative()
                },
                diag_at_zero(),
                diag_unsolved(),
                DiagDecl {
                    key: "lines_met",
                    label: "Lines independent drives meet",
                    unit: "",
                    help: "1 on a line where independent drives meet the reference within the \
                           tolerance.",
                    kind: DiagKind::PerLine,
                },
                DiagDecl {
                    key: "met_lines_replaced",
                    label: "Lines met but driven by the loop's inverse",
                    unit: "",
                    help: "Independent drives would meet these lines, but the closed loop's \
                           inverse gives a smaller drive for the same response and would switch to \
                           it. They start with that drive.",
                    kind: DiagKind::Scalar,
                },
                DiagDecl {
                    key: "total_gain",
                    label: "Gain to match the total",
                    unit: "",
                    help: "What the first drive's power was multiplied by on each line to give \
                           the specified total. 1 where nothing was changed.",
                    kind: DiagKind::PerLine,
                },
                DiagDecl {
                    key: "total_gain_skipped",
                    label: "Lines with no total to match",
                    unit: "",
                    help: "Lines in the band whose specified or predicted total is zero, so that \
                           their drive was left as it was.",
                    kind: DiagKind::Scalar,
                },
            ],
            shapes: ALL_SHAPES.to_vec(),
            needs: Vec::new(),
        }
    }

    fn build(setup: &MimoSetup, params: &[(String, ParamVal)]) -> Result<Self, LawError> {
        let mut cfg = NearlyIndependentConfig::default();
        for (k, v) in params {
            cfg.set(k, v)?;
        }
        Self::new(setup, &cfg)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_the_constrained_solve_gives_up_is_left_to_the_published_rule() {
        // Magnitudes of 1e100 square to 1e200, whose own squares are out of range.
        let big = |v: f64| C64::new(v * 1e100, 0.0);
        let h = MatrixStack::from_vec(1, 2, 2, vec![big(2.0), big(1.0), big(1.0), big(1.0)])
            .expect("dims");
        let ordinary = h.data().iter().map(|v| v * 1e-100).collect();
        let ordinary = MatrixStack::from_vec(1, 2, 2, ordinary).expect("dims");
        let rules = LevelRules {
            constrained: true,
            negative_floor: 0.1,
            ..LevelRules::tikhonov(0.01)
        };
        let mut system = LevelSystem::new(&ordinary, &[1.0, 1.0], &rules).expect("a system");
        let mut g = [2.0, -1.0];
        let none = [0.0; 2];
        let done = bound_levels(&system, &rules, 0, &none, &[1.0, 1.0], &mut g);
        assert_eq!((done.solved, done.failed), (1, false));
        assert!(g.iter().all(|v| *v >= 0.0) && g != [2.0, 0.2]);

        system.a = h.data().iter().map(|v| v.norm_sqr()).collect();
        let mut g = [2.0, -1.0];
        let done = bound_levels(&system, &rules, 0, &none, &[1.0, 1.0], &mut g);
        assert!(done.failed);
        assert_eq!((done.solved, done.at_zero, g), (1, 0, [2.0, 0.2]));
        let reports = negative_values(4, (1, 2), &[done]);
        assert_eq!(reports[2].data, DiagnosticData::Scalar(1.0));
    }
}
