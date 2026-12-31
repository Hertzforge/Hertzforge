//! The Broyden congruence law, number 9. Only the reference's autospectra are controlled: the drive
//! is corrected from the measured ones, with sensitivities that are revised as the run goes on.
//!
//! # The method
//!
//! On every line the drive's spectral density matrix `S` (drives by drives) is multiplied on both
//! sides by a diagonal matrix, `D S D^H` with `D_i = exp(e_i + j p_i)`: a gain and a phase for
//! each drive. No such product (it is called a congruence) can give a drive that cannot be played,
//! and it changes no coherence between two drives, so a correction never needs repair.
//!
//! The gains and phases come from a least-squares fit of the logarithmic errors of the controls,
//! `ln(specified / measured)`, through a matrix of sensitivities: how much the logarithm of each
//! control's autospectrum moves with each gain and phase. The frequency response gives them at
//! the start. After each correction, the change that followed is compared with the change that was
//! expected, and the matrix is revised by Broyden's formula (C. G. Broyden, "A class of methods
//! for solving nonlinear simultaneous equations", Mathematics of Computation 19, 1965). A share of
//! the matrix is taken from the frequency response again on each loop, because a loop teaches
//! only about the direction the drive has just moved in.
//!
//! The first drive is the regularized inverse of the whole specified matrix, cross terms included.
//! Those cross terms are not read again.
//!
//! # Credit
//!
//! The method is N. Hunter's. This implementation was written from a description of the
//! mathematics and from the literature, not from N. Hunter's code. The settings, the constants and
//! the way it is worked out are Hertzforge's. The defaults are fitted to the drives N. Hunter's
//! program gives on synthetic cases (see [`BroydenConfig::default`]).
//!
//! # Choices This Implementation Makes
//!
//! 1. **The order on a loop.** Learn from the last correction, take the share of the frequency
//!    response's sensitivities, hold the result inside its physical limits, fit, shorten, apply,
//!    then the ceiling, then the floor. The floor is last because it must win: a sensor stuck high
//!    would otherwise turn its line down until nothing could be measured on it again.
//! 2. **Which drive is corrected.** The law's own last drive, not the measured one, which holds
//!    estimation noise that would build up. Where the controller played something else, by more
//!    than a tolerance, the drive it played is corrected instead: on the whole band when the
//!    median line says so, and on single lines otherwise. Without the second rule a line the
//!    controller holds down for a limit would be asked for more on every loop, and would come up
//!    far too loud when the limit is lifted.
//! 3. **The limit on correlation** acts on a drive the law did not make: its first one, a played
//!    one, and one handed to it. Corrections cannot raise a coherence, so its own drives are not
//!    limited a second time.
//! 4. **The change limit is met exactly.** The fit is linear and the response is not. A correction
//!    whose predicted change is over the limit is shortened by the ratio and predicted again, and
//!    halved if that does not settle, so no correction is applied that breaks it.
//! 5. **The floor** is a small fraction of the drive a truncated inverse would need, found once
//!    with the first drive. It is a drive power, so the sensors' units do not enter, and with the
//!    truncation fixed ([`FLOOR_CUTOFF`]) the response it can cause is bounded.
//! 6. **An error changes nothing.** Everything is checked, and the new state is complete, before it
//!    replaces the old.
//! 7. **No drive is raised blind.** The gain common to all drives also reaches one whose controls
//!    give no reading, and nothing would show what it does there. A drive of whose effect on the
//!    specified controls less than [`ENOUGH_READ`] is read is therefore given only a part of a
//!    common rise, down to none where nothing is read. The other drives get all of it: with one
//!    dead sensor among several they rise together, and the control without a reading comes to
//!    its reference with the rest. A common fall is applied whole. A drive that moves
//!    no control that is read has no sensitivities on those that are: scatter could give it some, and
//!    raise it.
//! 8. **The same steps everywhere.** Logarithms, exponentials, sines and cosines are from
//!    [`crate::detmath`], and no random numbers are used.

use crate::detmath;
use crate::pareto::eigh_jacobi;
use crate::pinv::ALL_SHAPES;
use crate::spec::{DiagDecl, DiagKind, LawSpec, ParamDecl, ParamKindDecl, ParamVal};
use crate::support::{
    band_hermitian, band_matrix, convergence_param, diag_correction, inverse, largest_change_db,
    matmul_adj_into, matmul_into, over_line_chunks, regularization, regularization_params,
    InverseRule, Weighting, ZERO,
};
use crate::BuiltinMimoLaw;
use hertzforge_sdm::law::{
    DiagnosticData, DiagnosticValue, LawError, MimoControlLaw, MimoInput, MimoLoopInputs,
    MimoLoopOutputs, MimoSetup, MimoShape,
};
use hertzforge_sdm::linalg::Regularization;
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

const NEEDS: [MimoInput; 1] = [MimoInput::LastDrive];

/// Decibels of a power ratio per natural log unit.
const DB: f64 = 10.0 / detmath::LN10;

/// No sensitivity may be larger than this, or than [`MODEL_MULTIPLE`] times the frequency
/// response's own, whichever is more. The gain sensitivities of a control add up to 2, so 4 leaves
/// room for drives that partly cancel (3 and -1, say). Much more would let one wild reading spoil
/// the matrix for many loops.
const SENSITIVITY_LIMIT: f64 = 4.0;
/// See [`SENSITIVITY_LIMIT`]. A factor of 2 is a structure 6 dB from its frequency response.
const MODEL_MULTIPLE: f64 = 2.0;
/// Sums of sensitivities this close to their limits are not corrected: it is rounding.
const SUM_ROUNDING: f64 = 1e-12;
/// A correction whose squared length is under this teaches nothing. The logarithms it is made of
/// are only good to about 1e-15 each, and the update divides by it.
const SHORTEST_STEP2: f64 = 1e-24;

/// The floor on a line's drive power, as a fraction of the reference power of choice 5: -60 dB,
/// the depth the controller's own change cap measures a rise from.
const FLOOR_SHARE: f64 = 1e-6;
/// The truncation of the inverse behind the reference power, relative to the largest singular
/// value. A drive at the floor causes at most `FLOOR_SHARE / FLOOR_CUTOFF^2`, a hundredth (-20 dB),
/// of the specified total, however badly conditioned the line is.
const FLOOR_CUTOFF: f64 = 1e-2;

/// How far the ceiling's check by the frequency response alone lies above the ceiling: 6 dB. It
/// guards a control whose sensor gives no reading. The frequency response is trusted to a factor
/// of two, so that its errors do not turn down lines that read right.
const MODEL_ALLOWANCE_DB: f64 = 6.0;

/// The least number of lines on each side for a comparison at a resonance. With three, a peak up
/// to three lines wide is still a minority of the seven.
const FEWEST_BESIDE: usize = 3;

/// The part of a drive's effect, in squared sensitivities, that must be read for it to rise with the
/// others. A tenth is a drive that moves the levels read about a third as much as all the levels it
/// moves. Under that a rise would mostly land where no sensor shows it.
const ENOUGH_READ: f64 = 0.1;

/// How often a correction over the change limit is shortened by its ratio before it is halved. The
/// ratio settles in two or three on ordinary lines.
const BY_RATIO: usize = 8;
/// How often it is then halved before the line is left alone.
const BY_HALF: usize = 40;
/// A change this close to its limit is at it.
const AT_LIMIT: f64 = 1.0 + 1e-10;

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------

/// Which drive the law corrects.
const CORRECTED: &[&str] = &["commanded", "played"];

/// The settings of the Broyden congruence law.
#[derive(Clone, Debug, PartialEq)]
pub struct BroydenConfig {
    /// How the first drive's inverse treats weak directions: `truncated`, `tikhonov` or `none`.
    pub regularization: String,
    /// The amount, relative to the largest singular value.
    pub regularization_amount: f64,
    /// How far under the specified total the first drive is predicted to respond, dB; 0 for no
    /// reduction.
    pub first_drive_cut_db: f64,
    /// The fraction of what Broyden's formula asks for that is taken.
    pub learning_rate: f64,
    /// The share of the sensitivities taken from the frequency response on each loop.
    pub model_share: f64,
    /// The most averages a reading is credited with.
    pub most_averages: f64,
    /// A line learns when a drive has moved by more than this, dB.
    pub least_change_db: f64,
    /// The power of the multiple coherence a control is weighted by.
    pub coherence_weighting: f64,
    /// Correct the error common to all controls apart from the rest.
    pub level_apart: bool,
    /// The penalty on the size of a correction.
    pub damping: f64,
    /// The fraction of each correction applied.
    pub convergence: f64,
    /// The largest change of any level in one loop, dB.
    pub level_step_db: f64,
    /// Correct phases as well as gains.
    pub turn_phases: bool,
    /// The largest turn of any drive in one loop, degrees.
    pub phase_step_deg: f64,
    /// How strongly corrections are slowed at a resonance.
    pub peak_slowing: f64,
    /// How far to each side a line is compared, octaves.
    pub peak_reach_oct: f64,
    /// The least part of a correction applied at a resonance.
    pub peak_least: f64,
    /// A line expected to be further over the specified level than this is turned down at once, dB.
    pub ceiling_db: f64,
    /// The most correlation of any two drives.
    pub most_correlation: f64,
    /// `commanded`, or `played` to correct the played drive on every loop.
    pub corrected_drive: String,
    /// How far the played power may be from the commanded before the played drive is corrected, dB.
    pub played_tolerance_db: f64,
}

impl Default for BroydenConfig {
    /// The values with which this law's drives come closest to those recorded from N. Hunter's
    /// program on synthetic cases, with three exceptions. The ceiling stays at 6 dB although 12
    /// comes closer: at 12 a control with a dead sensor could be driven to 18 dB over its reference.
    /// `played_tolerance_db` stays at 1 although 2 and more come a little closer: from 1.75 on, on
    /// some structures a line the controller holds down is commanded more than 4 dB over what is
    /// played. And the settings the recordings hardly depend on (`least_change_db`, `most_averages`,
    /// `peak_reach_oct`, `peak_least`) keep the values reasoned from what they do.
    fn default() -> Self {
        BroydenConfig {
            regularization: "truncated".into(),
            regularization_amount: 1e-3,
            first_drive_cut_db: 9.0,
            learning_rate: 0.6,
            model_share: 0.05,
            most_averages: 1000.0,
            least_change_db: 0.1,
            coherence_weighting: 1.0,
            level_apart: true,
            damping: 0.1,
            convergence: 0.5,
            level_step_db: 3.0,
            turn_phases: true,
            phase_step_deg: 15.0,
            peak_slowing: 1.0,
            peak_reach_oct: 1.0 / 6.0,
            peak_least: 0.25,
            ceiling_db: 6.0,
            most_correlation: 0.95,
            corrected_drive: "commanded".into(),
            played_tolerance_db: 1.0,
        }
    }
}

impl BroydenConfig {
    /// Set the parameter `key`.
    pub fn set(&mut self, key: &str, v: &ParamVal) -> Result<(), LawError> {
        match key {
            "regularization" => self.regularization = v.choice(key)?.into(),
            "regularization_amount" => self.regularization_amount = v.number(key)?,
            "first_drive_cut_db" => self.first_drive_cut_db = v.number(key)?,
            "learning_rate" => self.learning_rate = v.number(key)?,
            "model_share" => self.model_share = v.number(key)?,
            "most_averages" => self.most_averages = v.number(key)?,
            "least_change_db" => self.least_change_db = v.number(key)?,
            "coherence_weighting" => self.coherence_weighting = v.number(key)?,
            "level_apart" => self.level_apart = v.toggle(key)?,
            "damping" => self.damping = v.number(key)?,
            "convergence" => self.convergence = v.number(key)?,
            "level_step_db" => self.level_step_db = v.number(key)?,
            "turn_phases" => self.turn_phases = v.toggle(key)?,
            "phase_step_deg" => self.phase_step_deg = v.number(key)?,
            "peak_slowing" => self.peak_slowing = v.number(key)?,
            "peak_reach_oct" => self.peak_reach_oct = v.number(key)?,
            "peak_least" => self.peak_least = v.number(key)?,
            "ceiling_db" => self.ceiling_db = v.number(key)?,
            "most_correlation" => self.most_correlation = v.number(key)?,
            "corrected_drive" => self.corrected_drive = v.choice(key)?.into(),
            "played_tolerance_db" => self.played_tolerance_db = v.number(key)?,
            other => return Err(LawError(format!("parameter `{other}` is not declared"))),
        }
        Ok(())
    }

    fn values(&self) -> Vec<(&'static str, ParamVal)> {
        let n = ParamVal::Number;
        vec![
            (
                "regularization",
                ParamVal::Choice(self.regularization.clone()),
            ),
            ("regularization_amount", n(self.regularization_amount)),
            ("first_drive_cut_db", n(self.first_drive_cut_db)),
            ("learning_rate", n(self.learning_rate)),
            ("model_share", n(self.model_share)),
            ("most_averages", n(self.most_averages)),
            ("least_change_db", n(self.least_change_db)),
            ("coherence_weighting", n(self.coherence_weighting)),
            ("level_apart", ParamVal::Toggle(self.level_apart)),
            ("damping", n(self.damping)),
            ("convergence", n(self.convergence)),
            ("level_step_db", n(self.level_step_db)),
            ("turn_phases", ParamVal::Toggle(self.turn_phases)),
            ("phase_step_deg", n(self.phase_step_deg)),
            ("peak_slowing", n(self.peak_slowing)),
            ("peak_reach_oct", n(self.peak_reach_oct)),
            ("peak_least", n(self.peak_least)),
            ("ceiling_db", n(self.ceiling_db)),
            ("most_correlation", n(self.most_correlation)),
            (
                "corrected_drive",
                ParamVal::Choice(self.corrected_drive.clone()),
            ),
            ("played_tolerance_db", n(self.played_tolerance_db)),
        ]
    }

    /// Every setting inside its declared range.
    fn check(&self) -> Result<(), LawError> {
        let declared = params();
        for (key, v) in self.values() {
            let p = declared
                .iter()
                .find(|p| p.key == key)
                .expect("every setting is declared");
            p.check(&v)?;
        }
        Ok(())
    }
}

// ---------------------------------------------------------------------------
// One line's mathematics
// ---------------------------------------------------------------------------

/// The response autospectra `h` (controls by drives) gives for the drive `s`, and each drive's
/// part in each, `h_ki (s h^H)_ik` (controls by drives, complex, their sum over the drives real).
fn parts(h: &[C64], s: &[C64], nc: usize, nd: usize) -> (Vec<f64>, Vec<C64>) {
    let mut sh = vec![ZERO; nd * nc];
    matmul_adj_into(s, h, nd, nd, nc, &mut sh);
    let mut part = vec![ZERO; nc * nd];
    let mut level = vec![0.0; nc];
    for k in 0..nc {
        for i in 0..nd {
            let p = h[k * nd + i] * sh[i * nc + k];
            part[k * nd + i] = p;
            level[k] += p.re;
        }
    }
    (level, part)
}

fn power(s: &[C64], nd: usize) -> f64 {
    (0..nd).map(|i| s[i * nd + i].re).sum()
}

fn autospectra(s: &[C64], nd: usize) -> Vec<f64> {
    (0..nd).map(|i| s[i * nd + i].re).collect()
}

/// `D s D^H` for the gains and phases `x` (gains first, then the phases if there are any).
fn moved(s: &[C64], x: &[f64], nd: usize) -> Vec<C64> {
    let d: Vec<C64> = (0..nd)
        .map(|i| {
            let (sin, cos) = x.get(nd + i).map_or((0.0, 1.0), |&p| detmath::sin_cos(p));
            C64::new(cos, sin) * detmath::exp(x[i])
        })
        .collect();
    let mut out = vec![ZERO; nd * nd];
    for i in 0..nd {
        out[i * nd + i] = C64::new(s[i * nd + i].re * detmath::exp(2.0 * x[i]), 0.0);
        for l in (i + 1)..nd {
            let v = s[i * nd + l] * d[i] * d[l].conj();
            out[i * nd + l] = v;
            out[l * nd + i] = v.conj();
        }
    }
    out
}

fn scale(s: &mut [C64], by: f64) {
    for v in s {
        *v *= by;
    }
}

/// Shorten every cross term of `s` whose correlation is over `most`, at its own phase. More than
/// two drives can then need the nearest positive semi-definite matrix, which has the same
/// eigenvectors and no negative eigenvalue.
fn limit_correlation(s: &mut [C64], nd: usize, most: f64) {
    let mut changed = false;
    for i in 0..nd {
        for l in (i + 1)..nd {
            let v = s[i * nd + l];
            let allowed = most * (s[i * nd + i].re.max(0.0) * s[l * nd + l].re.max(0.0)).sqrt();
            let size = v.norm();
            if size > allowed * (1.0 + 1e-12) {
                let v = v * (allowed / size);
                s[i * nd + l] = v;
                s[l * nd + i] = v.conj();
                changed = true;
            }
        }
    }
    if !changed || nd < 3 {
        return;
    }
    let (values, vectors) = eigh_jacobi(s, nd);
    let top = values.iter().copied().fold(0.0f64, f64::max);
    if values.iter().all(|&v| v >= -f64::EPSILON * top) {
        return;
    }
    for i in 0..nd {
        for l in i..nd {
            let mut sum = ZERO;
            for (j, &e) in values.iter().enumerate().filter(|(_, e)| **e > 0.0) {
                sum += vectors[i * nd + j] * e * vectors[l * nd + j].conj();
            }
            s[i * nd + l] = sum;
            s[l * nd + i] = sum.conj();
        }
        s[i * nd + i] = C64::new(s[i * nd + i].re, 0.0);
    }
}

/// Solve `a x = b` for the symmetric `a` (`n` by `n`, its lower triangle read and overwritten) by
/// Cholesky's method. `None` when `a` is not positive definite.
fn solve_symmetric(a: &mut [f64], b: &mut [f64]) -> Option<()> {
    let n = b.len();
    for j in 0..n {
        for i in j..n {
            let mut v = a[i * n + j];
            for t in 0..j {
                v -= a[i * n + t] * a[j * n + t];
            }
            if i == j {
                if !(v > 0.0 && v.is_finite()) {
                    return None;
                }
                a[j * n + j] = v.sqrt();
            } else {
                a[i * n + j] = v / a[j * n + j];
            }
        }
    }
    for i in 0..n {
        for t in 0..i {
            b[i] -= a[i * n + t] * b[t];
        }
        b[i] /= a[i * n + i];
    }
    for i in (0..n).rev() {
        for t in (i + 1)..n {
            b[i] -= a[t * n + i] * b[t];
        }
        b[i] /= a[i * n + i];
    }
    Some(())
}

// ---------------------------------------------------------------------------
// Sensitivities
// ---------------------------------------------------------------------------

/// The sensitivities of one line: controls by unknowns, the drives' gains first and then, when
/// phases are turned, their phases. A row of zeros is a control nothing is known about.
type Sensitivities = Vec<f64>;

/// The frequency response's sensitivities at a drive, from its response `level` and `part`s.
fn from_model(level: &[f64], part: &[C64], nd: usize, unknowns: usize) -> Sensitivities {
    let mut b = vec![0.0; level.len() * unknowns];
    for (k, &y) in level.iter().enumerate() {
        if !(y > 0.0 && y.is_finite()) {
            continue;
        }
        for i in 0..nd {
            let p = part[k * nd + i] * (2.0 / y);
            b[k * unknowns + i] = p.re;
            if unknowns > nd {
                b[k * unknowns + nd + i] = -p.im;
            }
        }
    }
    b
}

/// What the last correction was and what was read before it.
#[derive(Clone, Debug)]
struct Past {
    /// The drives' autospectra in the command before the last.
    drives: Vec<f64>,
    /// The phases last applied, none when phases are not turned.
    phases: Vec<f64>,
    /// The logarithm of each control's reading before the last correction took effect, not a
    /// number where there was none to use.
    readings: Vec<f64>,
    b: Sensitivities,
}

/// Revise `b` by Broyden's formula from the correction `moved` and the change of each control's
/// log reading that followed (not a number where there is none). Each control's share is what its
/// expected change is of that change and the scatter two readings have by chance.
fn learn(b: &mut [f64], moved: &[f64], change: &[f64], averages: f64, rate: f64) {
    let length2: f64 = moved.iter().map(|v| v * v).sum();
    if length2 <= SHORTEST_STEP2 {
        return;
    }
    let scatter = 2.0 / averages;
    for (row, &change) in b.chunks_mut(moved.len()).zip(change) {
        if change.is_nan() {
            continue;
        }
        let expected: f64 = row.iter().zip(moved).map(|(b, m)| b * m).sum();
        let trust = expected * expected / (expected * expected + scatter);
        let step = rate * trust * (change - expected) / length2;
        for (b, m) in row.iter_mut().zip(moved) {
            *b += step * m;
        }
    }
}

/// Hold `b` to what physics allows: no sensitivity out of proportion to the frequency response's,
/// `model`; the gain sensitivities of a control adding up to between 0 (its reading is all noise)
/// and 2 (all from the drives); its phase sensitivities adding up to 0, since turning all drives
/// together does nothing. Only the columns of `live` drives move.
///
/// A sum is put right by an equal shift, and what a value at its bound cannot take is shared by
/// the others, so both kinds of limit hold. They always can, because no bound is under
/// [`SENSITIVITY_LIMIT`].
fn hold_physical(b: &mut [f64], model: &[f64], live: &[bool], unknowns: usize) {
    let nd = live.len();
    for (row, model) in b.chunks_mut(unknowns).zip(model.chunks(unknowns)) {
        for (kind, (part, model)) in row.chunks_mut(nd).zip(model.chunks(nd)).enumerate() {
            let most = |i: usize| SENSITIVITY_LIMIT.max(MODEL_MULTIPLE * model[i].abs());
            for (i, v) in part.iter_mut().enumerate() {
                *v = v.clamp(-most(i), most(i));
            }
            let sum: f64 = part.iter().sum();
            let wanted = if kind == 0 { sum.clamp(0.0, 2.0) } else { 0.0 };
            // Each pass puts the sum right or brings one more value to its bound.
            for _ in 0..=nd {
                let left = wanted - part.iter().sum::<f64>();
                if left.abs() <= SUM_ROUNDING {
                    break;
                }
                let free: Vec<usize> = (0..nd)
                    .filter(|&i| live[i] && part[i] * left.signum() < most(i))
                    .collect();
                for &i in &free {
                    part[i] = (part[i] + left / free.len() as f64).clamp(-most(i), most(i));
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// One line's correction
// ---------------------------------------------------------------------------

/// The settings in the units the arithmetic uses, and the loop's averages.
struct Rules {
    nc: usize,
    nd: usize,
    /// Gains, and phases when they are turned.
    unknowns: usize,
    learning_rate: f64,
    model_share: f64,
    /// Averages a reading is credited with, `None` when they are not known.
    averages: Option<f64>,
    least_change: f64,
    coherence_weighting: f64,
    level_apart: bool,
    damping: f64,
    convergence: f64,
    level_step: f64,
    phase_step: f64,
    ceiling: f64,
    model_ceiling: f64,
}

impl Rules {
    fn new(cfg: &BroydenConfig, nc: usize, nd: usize, dof: f64) -> Self {
        let ceiling = detmath::exp(cfg.ceiling_db / DB);
        Rules {
            nc,
            nd,
            unknowns: if cfg.turn_phases { 2 * nd } else { nd },
            learning_rate: cfg.learning_rate,
            model_share: cfg.model_share,
            averages: (dof.is_finite() && dof > 0.0).then(|| (0.5 * dof).min(cfg.most_averages)),
            least_change: cfg.least_change_db / DB,
            coherence_weighting: cfg.coherence_weighting,
            level_apart: cfg.level_apart,
            damping: cfg.damping,
            convergence: cfg.convergence,
            level_step: cfg.level_step_db / DB,
            phase_step: cfg.phase_step_deg.to_radians(),
            ceiling,
            model_ceiling: ceiling * detmath::exp(MODEL_ALLOWANCE_DB / DB),
        }
    }

    /// The weight of a control whose multiple coherence is `c`: none when it is not a number.
    fn weight(&self, c: f64) -> f64 {
        if c.is_nan() {
            return 0.0;
        }
        let c = c.clamp(0.0, 1.0);
        if self.coherence_weighting == 0.0 || c == 1.0 {
            1.0
        } else if c == 0.0 {
            0.0
        } else {
            detmath::exp(self.coherence_weighting * detmath::ln(c))
        }
    }
}

/// What one line's correction reads.
struct AtLine<'a> {
    h: &'a [C64],
    /// The specified and the measured autospectra.
    specified: &'a [f64],
    measured: &'a [f64],
    coherence: &'a [f64],
    /// The part of a correction applied for a resonance.
    peak: f64,
    floor: f64,
}

/// What the law reports about a line.
#[derive(Clone, Copy, Debug, PartialEq)]
struct LineReport {
    /// The part of the correction the change limits left.
    kept_step: f64,
    /// How far the ceiling turned the line down, dB.
    turned_down_db: f64,
    peak: f64,
    at_floor: bool,
    learned: bool,
}

impl LineReport {
    const NOTHING: LineReport = LineReport {
        kept_step: 1.0,
        turned_down_db: 0.0,
        peak: 1.0,
        at_floor: false,
        learned: false,
    };
}

/// One in-band line between loops.
#[derive(Clone, Debug)]
struct Line {
    /// The law's last drive in its final form, drives by drives.
    command: Vec<C64>,
    past: Option<Past>,
}

fn usable(v: f64) -> bool {
    v > 0.0 && v.is_finite()
}

/// The gains and phases that best explain the log errors of the usable controls, before any
/// limit. `None` when the fit has no answer.
fn fit(
    rules: &Rules,
    b: &[f64],
    model: &[f64],
    errors: &[f64],
    weights: &[f64],
    live: &[bool],
    seen: &[f64],
) -> Option<Vec<f64>> {
    let (nd, unknowns) = (rules.nd, rules.unknowns);
    let columns: Vec<usize> = (0..unknowns).filter(|u| live[u % nd]).collect();
    let n = columns.len();
    let rows = || {
        b.chunks(unknowns)
            .zip(errors)
            .zip(weights)
            .filter(|(_, w)| **w > 0.0)
            .map(|((row, e), w)| (row, *e, *w))
    };
    // The gain common to all drives, with no penalty: a penalty would hold it back unevenly and
    // turn an error of level into one of shape.
    let level =
        |row: &[f64], part: &[f64]| -> f64 { row[..nd].iter().zip(part).map(|(b, p)| b * p).sum() };
    let common_to = |part: &[f64]| {
        let (mut top, mut bottom) = (0.0, 0.0);
        for (row, e, w) in rows() {
            let s = level(row, part);
            top += w * s * e;
            bottom += w * s * s;
        }
        if bottom > 0.0 {
            top / bottom
        } else {
            0.0
        }
    };
    let mut common = vec![0.0; nd];
    if rules.level_apart {
        let all = common_to(&vec![1.0; nd]);
        // Down, every drive goes. Up, a drive goes only as far as readings show what it does
        // (choice 7).
        if all > 0.0 {
            let by = common_to(seen);
            common = seen.iter().map(|s| by * s).collect();
        } else {
            common.fill(all);
        }
    }
    let mut normal = vec![0.0; n * n];
    let mut x = vec![0.0; n];
    for (row, e, w) in rows() {
        let left = e - level(row, &common);
        for (i, &u) in columns.iter().enumerate() {
            let v = w * row[u];
            x[i] += v * left;
            for (j, &t) in columns[..=i].iter().enumerate() {
                normal[i * n + j] += v * row[t];
            }
        }
    }
    // The penalty is relative to the mean curvature, the larger of the matrix's own and the
    // frequency response's: a matrix made small by learning must not call for a large correction.
    let trace: f64 = (0..n).map(|i| normal[i * n + i]).sum();
    let nominal: f64 = model
        .chunks(unknowns)
        .zip(weights)
        .map(|(row, w)| w * columns.iter().map(|&u| row[u] * row[u]).sum::<f64>())
        .sum();
    let penalty = rules.damping * trace.max(nominal) / n.max(1) as f64;
    for i in 0..n {
        normal[i * n + i] += penalty;
    }
    if n == 0 {
        return None;
    }
    solve_symmetric(&mut normal, &mut x)?;
    let mut out = vec![0.0; unknowns];
    for (&u, v) in columns.iter().zip(&x) {
        out[u] = if u < nd { v + common[u] } else { *v };
    }
    if unknowns > nd {
        // Only differences of phase do anything. Taking their mean out keeps them small.
        let count = live.iter().filter(|l| **l).count() as f64;
        let mean = out[nd..].iter().sum::<f64>() / count;
        for (p, _) in out[nd..].iter_mut().zip(live).filter(|(_, live)| **live) {
            *p -= mean;
        }
    }
    out.iter().all(|v| v.is_finite()).then_some(out)
}

/// Shorten the correction `x` of the drive `base` until every level's change is within the limit
/// and no phase turns too far. Returns the part of it left and the corrected drive with the levels
/// the frequency response gives it; `None` when no part of it has a usable prediction.
fn within_limits(
    rules: &Rules,
    h: &[C64],
    base: &[C64],
    before: &[f64],
    specified: &[f64],
    x: &[f64],
    expected: &[f64],
) -> Option<(f64, Vec<C64>, Vec<f64>)> {
    let (nc, nd) = (rules.nc, rules.nd);
    let level = x[..nd]
        .iter()
        .map(|g| 2.0 * g.abs())
        .chain(expected.iter().map(|e| e.abs()))
        .fold(0.0f64, f64::max);
    let turn = x[nd..].iter().map(|p| p.abs()).fold(0.0f64, f64::max);
    let mut part = 1.0f64;
    if level > rules.level_step {
        part = rules.level_step / level;
    }
    if turn * part > rules.phase_step {
        part = rules.phase_step / turn;
    }
    for attempt in 0..=BY_RATIO + BY_HALF {
        let step: Vec<f64> = x.iter().map(|v| v * part).collect();
        let drive = moved(base, &step, nd);
        let (after, _) = parts(h, &drive, nc, nd);
        let mut change = 0.0f64;
        for k in (0..nc).filter(|&k| usable(specified[k]) && usable(before[k])) {
            if !usable(after[k]) {
                return None;
            }
            change = change.max(detmath::ln(after[k] / before[k]).abs());
        }
        if change <= rules.level_step * AT_LIMIT {
            return Some((part, drive, after));
        }
        part *= if attempt < BY_RATIO {
            rules.level_step / change
        } else {
            0.5
        };
    }
    None
}

/// Correct one line: the drive `base` in, the new state and the report out.
fn correct(rules: &Rules, at: &AtLine<'_>, line: &Line, base: Vec<C64>) -> (Line, LineReport) {
    let (nc, nd, unknowns) = (rules.nc, rules.nd, rules.unknowns);
    let mut report = LineReport {
        peak: at.peak,
        ..LineReport::NOTHING
    };
    if !at.specified.iter().any(|&t| usable(t)) {
        let line = Line {
            command: vec![ZERO; nd * nd],
            past: None,
        };
        return (line, report);
    }
    let (level, part) = parts(at.h, &base, nc, nd);
    // A drive with no power, or that moves no control, has nothing to correct.
    let reaches: Vec<bool> = (0..nd)
        .map(|i| (0..nc).any(|k| at.h[k * nd + i] != ZERO))
        .collect();
    let live: Vec<bool> = (0..nd)
        .map(|i| reaches[i] && base[i * nd + i].re > 0.0)
        .collect();
    let use_: Vec<bool> = (0..nc)
        .map(|k| usable(at.specified[k]) && usable(level[k]) && usable(at.measured[k]))
        .collect();
    let readings: Vec<f64> = (0..nc)
        .map(|k| {
            if use_[k] {
                detmath::ln(at.measured[k])
            } else {
                f64::NAN
            }
        })
        .collect();

    let weights: Vec<f64> = (0..nc)
        .map(|k| {
            if use_[k] {
                rules.weight(at.coherence[k])
            } else {
                0.0
            }
        })
        .collect();
    // How far each drive may rise with the others, by how much of what it does to the specified
    // controls is done to those that are read.
    let seen: Vec<f64> = (0..nd)
        .map(|i| {
            let (mut read, mut all) = (0.0, 0.0);
            for k in (0..nc).filter(|&k| usable(at.specified[k]) && usable(level[k])) {
                let effect = (part[k * nd + i] / level[k]).norm_sqr();
                all += effect;
                if weights[k] > 0.0 {
                    read += effect;
                }
            }
            if all > 0.0 {
                (read / all / ENOUGH_READ).min(1.0)
            } else {
                0.0
            }
        })
        .collect();
    // The sensitivities: revised from the last correction, drawn toward the frequency response's,
    // held to what is physical.
    let model = from_model(&level, &part, nd, unknowns);
    let b = match &line.past {
        None => model.clone(),
        Some(past) => {
            let mut b = past.b.clone();
            let mut last = vec![0.0; unknowns];
            for i in 0..nd {
                let (now, then) = (line.command[i * nd + i].re, past.drives[i]);
                if usable(now) && usable(then) {
                    last[i] = 0.5 * detmath::ln(now / then);
                }
            }
            let largest = last[..nd].iter().fold(0.0f64, |m, g| m.max(2.0 * g.abs()));
            last[nd..].copy_from_slice(&past.phases);
            if let Some(averages) = rules.averages.filter(|_| largest > rules.least_change) {
                let change: Vec<f64> = readings
                    .iter()
                    .zip(&past.readings)
                    .map(|(now, then)| now - then)
                    .collect();
                report.learned = rules.learning_rate > 0.0 && change.iter().any(|c| !c.is_nan());
                learn(&mut b, &last, &change, averages, rules.learning_rate);
            }
            for (row, m) in b.chunks_mut(unknowns).zip(model.chunks(unknowns)) {
                if row.iter().all(|v| *v == 0.0) || m.iter().all(|v| *v == 0.0) {
                    row.copy_from_slice(m);
                }
                for (b, m) in row.iter_mut().zip(m) {
                    *b = (1.0 - rules.model_share) * *b + rules.model_share * m;
                }
            }
            // A drive that has gone dead since is known to do nothing. Neither does one that moves no
            // control that is read do anything to those that are: a value there would only be
            // scatter, or its share of another drive's, and could raise it.
            for (k, (row, m)) in b
                .chunks_mut(unknowns)
                .zip(model.chunks(unknowns))
                .enumerate()
            {
                let moves: Vec<bool> = (0..nd)
                    .map(|i| live[i] && (weights[k] <= 0.0 || seen[i] > 0.0))
                    .collect();
                for (v, u) in row.iter_mut().zip(0..unknowns) {
                    if !moves[u % nd] {
                        *v = 0.0;
                    }
                }
                hold_physical(row, m, &moves, unknowns);
            }
            b
        }
    };

    // The correction, slowed, then shortened to its limits.
    let errors: Vec<f64> = (0..nc)
        .map(|k| {
            if use_[k] {
                detmath::ln(at.specified[k] / at.measured[k])
            } else {
                0.0
            }
        })
        .collect();
    let share = rules.convergence * at.peak;
    let expected = |x: &[f64]| -> Vec<f64> {
        b.chunks(unknowns)
            .zip(&use_)
            .map(|(row, u)| {
                if *u {
                    row.iter().zip(x).map(|(b, x)| b * x).sum()
                } else {
                    0.0
                }
            })
            .collect()
    };
    let mut x = vec![0.0; unknowns];
    let (mut drive, mut after) = (base, level);
    if let Some(full) = fit(rules, &b, &model, &errors, &weights, &live, &seen) {
        let full: Vec<f64> = full.iter().map(|v| v * share).collect();
        let before = &after;
        match within_limits(
            rules,
            at.h,
            &drive,
            before,
            at.specified,
            &full,
            &expected(&full),
        ) {
            Some((kept, new, levels)) => {
                x = full.iter().map(|v| v * kept).collect();
                (report.kept_step, drive, after) = (kept, new, levels);
            }
            None => report.kept_step = 0.0,
        }
    }

    // The ceiling: what each control is expected to read, and for a control with no reading, what
    // the frequency response gives.
    let mut over = 1.0f64;
    for (k, change) in expected(&x).into_iter().enumerate() {
        if use_[k] {
            let ratio = at.measured[k] * detmath::exp(change) / at.specified[k];
            over = over.max(ratio / rules.ceiling);
        }
        if usable(at.specified[k]) && usable(after[k]) {
            over = over.max(after[k] / at.specified[k] / rules.model_ceiling);
        }
    }
    if over > 1.0 && over.is_finite() {
        scale(&mut drive, 1.0 / over);
        report.turned_down_db = DB * detmath::ln(over);
    }
    report.at_floor = raise_to_floor(&mut drive, at.floor, &reaches);

    let past = Past {
        drives: autospectra(&line.command, nd),
        phases: x[nd..].to_vec(),
        readings,
        b,
    };
    let line = Line {
        command: drive,
        past: Some(past),
    };
    (line, report)
}

/// Bring a line's drive power up to `floor`. A drive that has vanished starts again as equal,
/// uncorrelated drives, on the drives that move a control. Returns whether it was raised.
fn raise_to_floor(s: &mut [C64], floor: f64, reaches: &[bool]) -> bool {
    let nd = reaches.len();
    let now = power(s, nd);
    if floor <= 0.0 || now >= floor * (1.0 - 1e-12) {
        return false;
    }
    if now > 0.0 && usable(floor / now) {
        scale(s, floor / now);
        return true;
    }
    s.fill(ZERO);
    let count = reaches.iter().filter(|r| **r).count();
    for i in (0..nd).filter(|&i| reaches[i]) {
        s[i * nd + i] = C64::new(floor / count as f64, 0.0);
    }
    count > 0
}

// ---------------------------------------------------------------------------
// Resonances
// ---------------------------------------------------------------------------

/// The median of `v` over `half[i]` places to each side of place `i`, for halves whose windows
/// only move forward (each grows or shrinks by at most one from place to place).
fn running_median(v: &[f64], half: &[usize]) -> Vec<f64> {
    let mut sorted: Vec<f64> = Vec::new();
    let find = |sorted: &[f64], x: &f64| match sorted.binary_search_by(|y| y.total_cmp(x)) {
        Ok(at) | Err(at) => at,
    };
    let (mut gone, mut read) = (0, 0);
    half.iter()
        .enumerate()
        .map(|(i, &h)| {
            while read <= i + h {
                let at = find(&sorted, &v[read]);
                sorted.insert(at, v[read]);
                read += 1;
            }
            while gone < i - h {
                sorted.remove(find(&sorted, &v[gone]));
                gone += 1;
            }
            // Always an odd number of values.
            sorted[h]
        })
        .collect()
}

/// How far each in-band line's frequency response stands above that of the lines around it: for
/// each specified control the size of its row over the median size within `reach` octaves, and the
/// largest of them. 1 where the neighborhood is too small to say.
fn peaks(setup: &MimoSetup, frf: &MatrixStack, specified: &[f64], reach: f64) -> Vec<f64> {
    let (nc, nd, (lo, hi)) = (setup.controls, setup.drives, setup.band);
    let nb = hi - lo;
    // As many lines below as above, the fewer of the two an octave fraction holds, so that the
    // median of a steady slope is the line itself.
    let below = 1.0 - detmath::exp(-reach * std::f64::consts::LN_2);
    let half: Vec<usize> = (0..nb)
        .map(|i| {
            ((below * (lo + i) as f64).floor() as usize)
                .min(i)
                .min(nb - 1 - i)
        })
        .collect();
    let mut controls: Vec<Vec<f64>> = vec![Vec::new(); nc];
    // One control's lines are a pass over the band, so the controls are what threads share.
    over_line_chunks(&mut controls, 1, nc, |first, chunk| {
        for (k, out) in chunk.iter_mut().enumerate() {
            let row = (first + k) * nd;
            let size: Vec<f64> = (lo..hi)
                .map(|l| {
                    let h = &frf.line(l)[row..row + nd];
                    h.iter().map(|v| v.norm_sqr()).sum::<f64>().sqrt()
                })
                .collect();
            let typical = running_median(&size, &half);
            *out = size
                .iter()
                .zip(&typical)
                .map(|(s, t)| if *t > 0.0 { s / t } else { 1.0 })
                .collect();
        }
    });
    (0..nb)
        .map(|i| {
            if half[i] < FEWEST_BESIDE {
                return 1.0;
            }
            (0..nc)
                .filter(|&k| usable(specified[i * nc + k]))
                .map(|k| controls[k][i])
                .fold(None, |m: Option<f64>, r| Some(m.map_or(r, |m| m.max(r))))
                .unwrap_or(1.0)
        })
        .collect()
}

// ---------------------------------------------------------------------------
// The law
// ---------------------------------------------------------------------------

/// Everything the law remembers between calls.
struct State {
    lines: Vec<Line>,
    /// The floor on each in-band line's drive power.
    floors: Vec<f64>,
    /// The in-band frequency response `peaks` was found from.
    key: Vec<C64>,
    peaks: Vec<f64>,
    /// The last drive returned.
    last: HermitianStack,
}

/// The in-band lines at the first drive, their floors and their reports.
type FirstDrive = (Vec<Line>, Vec<f64>, Vec<LineReport>);

/// The Broyden congruence law for one run.
pub struct BroydenCongruenceLaw {
    setup: MimoSetup,
    cfg: BroydenConfig,
    /// The specified autospectra of the in-band lines, controls by line.
    specified: Vec<f64>,
    state: Option<State>,
    /// The in-band lines a correction covers; all when `None`.
    only: Option<Vec<bool>>,
}

/// Line `line` of `s` as a full matrix, row-major.
fn full(s: &HermitianStack, line: usize) -> Vec<C64> {
    let n = s.n();
    let mut out = vec![ZERO; n * n];
    for r in 0..n {
        for c in 0..n {
            out[r * n + c] = s.get(line, r, c);
        }
    }
    out
}

/// The in-band lines as the whole grid's drive, zero outside the band.
fn on_grid(setup: &MimoSetup, lines: &[Line]) -> HermitianStack {
    let nd = setup.drives;
    let mut out = HermitianStack::zeros(setup.lines, nd);
    for (i, line) in lines.iter().enumerate() {
        for r in 0..nd {
            for c in r..nd {
                let v = line.command[r * nd + c];
                let v = if r == c { C64::new(v.re, 0.0) } else { v };
                out.set(setup.band.0 + i, r, c, v);
            }
        }
    }
    out
}

fn median(mut v: Vec<f64>) -> Option<f64> {
    v.sort_by(f64::total_cmp);
    let n = v.len();
    (n > 0).then(|| 0.5 * (v[(n - 1) / 2] + v[n / 2]))
}

impl BroydenCongruenceLaw {
    /// The law for `setup` with `cfg`.
    pub fn new(setup: &MimoSetup, cfg: &BroydenConfig) -> Result<Self, LawError> {
        setup.check()?;
        cfg.check()?;
        Ok(BroydenCongruenceLaw {
            specified: (setup.band.0..setup.band.1)
                .flat_map(|l| setup.reference.diagonal(l))
                .collect(),
            setup: setup.clone(),
            cfg: cfg.clone(),
            state: None,
            only: None,
        })
    }

    /// Leave the in-band lines marked false to the caller until this is called again. Their drive is
    /// returned as it stands, nothing learned on them is kept, and they do not count when the law
    /// decides which drive to correct.
    pub(crate) fn step_only(&mut self, lines: Vec<bool>) {
        self.only = Some(lines);
    }

    /// What [`Self::step_only`] was last given.
    #[cfg(test)]
    pub(crate) fn state(&self) -> Option<&[bool]> {
        self.only.as_deref()
    }

    /// Take in-band line `index` of `drives`, a stack of the in-band lines, as this line's last
    /// drive, and forget what was learned on it. Nothing happens before the first drive.
    pub(crate) fn start_from(&mut self, index: usize, drives: &HermitianStack) {
        let nd = self.setup.drives;
        if let Some(line) = self.state.as_mut().and_then(|s| s.lines.get_mut(index)) {
            let mut command = full(drives, index);
            limit_correlation(&mut command, nd, self.cfg.most_correlation);
            *line = Line {
                command,
                past: None,
            };
        }
    }

    fn specified_on(&self, i: usize) -> &[f64] {
        let nc = self.setup.controls;
        &self.specified[i * nc..(i + 1) * nc]
    }

    /// Refuse inputs of the wrong size and a frequency response with a value that is not finite in
    /// the band.
    fn check(&self, inputs: &MimoLoopInputs<'_>) -> Result<(), LawError> {
        let s = &self.setup;
        let (lines, nc, nd) = (s.lines, s.controls, s.drives);
        if inputs.frf.dims() != (lines, nc, nd) {
            return Err(LawError(format!(
                "the frequency response is {:?}, expected ({lines}, {nc}, {nd})",
                inputs.frf.dims()
            )));
        }
        for line in s.band.0..s.band.1 {
            if !finite(inputs.frf.line(line)) {
                return Err(LawError(format!(
                    "the frequency response has a value that is not finite on line {line}"
                )));
            }
        }
        Ok(())
    }

    /// The part of a correction each in-band line gets for a resonance.
    fn slowing(&self, peak: f64) -> f64 {
        (1.0 / (1.0 + self.cfg.peak_slowing * (peak - 1.0).max(0.0))).max(self.cfg.peak_least)
    }

    /// The in-band lines' first drives and floors.
    fn first(&self, frf: &MatrixStack) -> Result<FirstDrive, LawError> {
        let s = &self.setup;
        let (nc, nd, nb) = (s.controls, s.drives, s.band.1 - s.band.0);
        let h = band_matrix(frf, s.band);
        let reference = band_hermitian(&s.reference, s.band);
        let inverse_by = |reg| {
            let rule = InverseRule::Regularized {
                reg,
                weighting: Weighting::None,
            };
            inverse(&h, &reference, rule).map(|i| i.hp)
        };
        let chosen = inverse_by(regularization(
            &self.cfg.regularization,
            self.cfg.regularization_amount,
        )?)?;
        let truncated = inverse_by(Regularization::Truncated {
            rcond: FLOOR_CUTOFF,
        })?;
        let cut = detmath::exp(-self.cfg.first_drive_cut_db / DB);
        let mut out: Vec<Option<(Line, f64, LineReport)>> = vec![None; nb];
        over_line_chunks(&mut out, 1, nb, |start, chunk| {
            let mut half = vec![ZERO; nd * nc];
            let mut through = |hp: &[C64], target: &[C64]| {
                let mut g = vec![ZERO; nd * nd];
                matmul_into(hp, target, nd, nc, nc, &mut half);
                matmul_adj_into(&half, hp, nd, nc, nd, &mut g);
                for i in 0..nd {
                    g[i * nd + i] = C64::new(g[i * nd + i].re.max(0.0), 0.0);
                    for l in (i + 1)..nd {
                        g[l * nd + i] = g[i * nd + l].conj();
                    }
                }
                g
            };
            for (k, slot) in chunk.iter_mut().enumerate() {
                let i = start + k;
                let specified = self.specified_on(i);
                let mut target = full(&reference, i);
                for r in 0..nc {
                    for c in 0..nc {
                        if !(usable(specified[r]) && usable(specified[c])) {
                            target[r * nc + c] = ZERO;
                        }
                    }
                }
                let h = h.line(i);
                let floor = FLOOR_SHARE * power(&through(truncated.line(i), &target), nd);
                let floor = if usable(floor) { floor } else { 0.0 };
                let mut command = through(chosen.line(i), &target);
                limit_correlation(&mut command, nd, self.cfg.most_correlation);
                if self.cfg.first_drive_cut_db > 0.0 {
                    let (level, _) = parts(h, &command, nc, nd);
                    let (mut predicted, mut wanted) = (0.0, 0.0);
                    for (y, t) in level.iter().zip(specified).filter(|(_, t)| usable(**t)) {
                        predicted += y;
                        wanted += t;
                    }
                    if predicted > cut * wanted {
                        scale(&mut command, cut * wanted / predicted);
                    }
                }
                let reaches: Vec<bool> = (0..nd)
                    .map(|d| (0..nc).any(|c| h[c * nd + d] != ZERO))
                    .collect();
                let mut report = LineReport::NOTHING;
                report.at_floor = raise_to_floor(&mut command, floor, &reaches);
                let line = Line {
                    command,
                    past: None,
                };
                *slot = Some((line, floor, report));
            }
        });
        let (mut lines, mut floors, mut reports) = (Vec::new(), Vec::new(), Vec::new());
        for slot in out {
            let (line, floor, report) = slot.expect("every line");
            lines.push(line);
            floors.push(floor);
            reports.push(report);
        }
        Ok((lines, floors, reports))
    }

    fn outputs(
        &self,
        drive: &HermitianStack,
        correction_db: f64,
        reports: &[LineReport],
        band_from_played: bool,
        lines_off_command: usize,
    ) -> MimoLoopOutputs {
        let band = self.setup.band;
        let per_line = |outside: f64, f: &dyn Fn(&LineReport) -> f64| {
            let mut v = vec![outside; self.setup.lines];
            for (o, r) in v[band.0..band.1].iter_mut().zip(reports) {
                *o = f(r);
            }
            DiagnosticData::PerLine(v)
        };
        let values = [
            ("correction_db", DiagnosticData::Scalar(correction_db)),
            ("kept_step", per_line(1.0, &|r| r.kept_step)),
            ("turned_down_db", per_line(0.0, &|r| r.turned_down_db)),
            ("peak_step", per_line(1.0, &|r| r.peak)),
            ("at_floor", per_line(0.0, &|r| f64::from(r.at_floor))),
            ("learned", per_line(0.0, &|r| f64::from(r.learned))),
            (
                "band_from_played",
                DiagnosticData::Scalar(f64::from(band_from_played)),
            ),
            (
                "lines_off_command",
                DiagnosticData::Scalar(lines_off_command as f64),
            ),
        ];
        MimoLoopOutputs {
            drive: drive.clone(),
            diagnostics: values
                .into_iter()
                .map(|(key, data)| DiagnosticValue {
                    key: key.into(),
                    data,
                })
                .collect(),
        }
    }
}

fn finite(v: &[C64]) -> bool {
    v.iter().all(|v| v.re.is_finite() && v.im.is_finite())
}

impl MimoControlLaw for BroydenCongruenceLaw {
    fn needs(&self) -> &[MimoInput] {
        &NEEDS
    }

    fn shapes(&self) -> &[MimoShape] {
        &ALL_SHAPES
    }

    fn seed(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.check(inputs)?;
        let (lines, floors, reports) = self.first(inputs.frf)?;
        let last = on_grid(&self.setup, &lines);
        if !last.is_finite() {
            return Err(LawError(
                "the first drive is not finite: the specified spectra or the frequency response \
                 are out of range"
                    .into(),
            ));
        }
        let out = self.outputs(&last, 0.0, &reports, false, 0);
        self.state = Some(State {
            lines,
            floors,
            key: Vec::new(),
            peaks: Vec::new(),
            last,
        });
        Ok(out)
    }

    fn iterate(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        let Some(state) = self.state.as_ref() else {
            return Err(LawError("iterate was called before seed".into()));
        };
        let played = inputs
            .last_drive
            .ok_or_else(|| LawError("the core did not pass the last drive".into()))?;
        self.check(inputs)?;
        let s = &self.setup;
        let (lines, nc, nd, band) = (s.lines, s.controls, s.drives, s.band);
        let nb = band.1 - band.0;
        for (what, got, n) in [
            ("last drive", (played.lines(), played.n()), nd),
            (
                "response",
                (inputs.response.lines(), inputs.response.n()),
                nc,
            ),
        ] {
            if got != (lines, n) {
                return Err(LawError(format!(
                    "the {what} is {} lines by {}, expected {lines} by {n}",
                    got.0, got.1
                )));
            }
        }
        if inputs.multiple_coherence.len() != lines * nc {
            return Err(LawError(format!(
                "expected a multiple coherence for each of {lines} lines and {nc} controls, not {} \
                 values",
                inputs.multiple_coherence.len()
            )));
        }

        // Which drive each line's correction starts from (choice 2).
        let on = |i: usize| {
            self.only
                .as_ref()
                .is_none_or(|v| v.get(i).copied().unwrap_or(false))
        };
        let apart: Vec<Option<f64>> = (0..nb)
            .map(|i| {
                let (p, c) = (played.trace(band.0 + i), power(&state.lines[i].command, nd));
                (on(i) && usable(p) && usable(c)).then(|| (DB * detmath::ln(p / c)).abs())
            })
            .collect();
        let tolerance = self.cfg.played_tolerance_db;
        let band_from_played = self.cfg.corrected_drive == CORRECTED[1]
            || median(apart.iter().flatten().copied().collect()).is_some_and(|m| m > tolerance);
        let off = |i: usize| apart[i].is_some_and(|a| a > tolerance);
        let lines_off_command = (0..nb).filter(|&i| off(i)).count();
        let takes_played = |i: usize| on(i) && (band_from_played || off(i));
        for i in (0..nb).filter(|&i| takes_played(i)) {
            if !finite(played.line(band.0 + i)) {
                return Err(LawError(format!(
                    "the last drive has a value that is not finite on line {}",
                    band.0 + i
                )));
            }
        }

        let inband = &inputs.frf.data()[band.0 * nc * nd..band.1 * nc * nd];
        let fresh = (state.key != inband).then(|| {
            if self.cfg.peak_slowing > 0.0 {
                peaks(s, inputs.frf, &self.specified, self.cfg.peak_reach_oct)
            } else {
                vec![1.0; nb]
            }
        });
        let heights = fresh.as_ref().unwrap_or(&state.peaks);
        let rules = Rules::new(&self.cfg, nc, nd, inputs.response_dof);
        let mut done: Vec<Option<(Line, LineReport)>> = vec![None; nb];
        over_line_chunks(&mut done, 1, nb, |first, chunk| {
            for (k, slot) in chunk.iter_mut().enumerate() {
                let i = first + k;
                let (line, grid) = (&state.lines[i], band.0 + i);
                if !on(i) {
                    let line = Line {
                        command: line.command.clone(),
                        past: None,
                    };
                    *slot = Some((line, LineReport::NOTHING));
                    continue;
                }
                let base = if takes_played(i) {
                    let mut base = full(played, grid);
                    limit_correlation(&mut base, nd, self.cfg.most_correlation);
                    base
                } else {
                    line.command.clone()
                };
                let at = AtLine {
                    h: inputs.frf.line(grid),
                    specified: self.specified_on(i),
                    measured: &inputs.response.diagonal(grid),
                    coherence: &inputs.multiple_coherence[grid * nc..(grid + 1) * nc],
                    peak: self.slowing(heights[i]),
                    floor: state.floors[i],
                };
                *slot = Some(correct(&rules, &at, line, base));
            }
        });
        let (new, reports): (Vec<Line>, Vec<LineReport>) =
            done.into_iter().map(|d| d.expect("every line")).unzip();
        let drive = on_grid(s, &new);
        if !drive.is_finite() {
            return Err(LawError("the corrected drive is not finite".into()));
        }
        let correction_db = largest_change_db(&state.last, &drive, band);
        let out = self.outputs(
            &drive,
            correction_db,
            &reports,
            band_from_played,
            lines_off_command,
        );
        let state = self.state.as_mut().expect("present above");
        state.lines = new;
        state.last = drive;
        if let Some(peaks) = fresh {
            state.key = inband.to_vec();
            state.peaks = peaks;
        }
        Ok(out)
    }
}

fn params() -> Vec<ParamDecl> {
    let d = BroydenConfig::default();
    let number = |key, label, help, unit, (min, max, step, default)| ParamDecl {
        key,
        label,
        help,
        kind: ParamKindDecl::Number {
            unit,
            min,
            max,
            step,
            default,
        },
    };
    let toggle = |key, label, help, default| ParamDecl {
        key,
        label,
        help,
        kind: ParamKindDecl::Toggle(default),
    };
    let mut out = regularization_params();
    out.extend([
        number(
            "first_drive_cut_db",
            "First drive below reference (0: off)",
            "Starts the test with a drive the frequency response predicts to give this much less \
             than the specified total, in addition to the level schedule. A drive already lower \
             than that stays as it is.",
            "dB",
            (0.0, 20.0, 1.0, d.first_drive_cut_db),
        ),
        convergence_param(),
        number(
            "level_step_db",
            "Largest level change per loop",
            "The most any drive, or any control's expected or predicted level, may change on a \
             line in one loop. A correction over it is shortened as a whole. Only the ceiling \
             lowers a line faster.",
            "dB",
            (0.1, 6.0, 0.1, d.level_step_db),
        ),
        number(
            "damping",
            "Damping",
            "Holds back corrections along weak directions, where small errors ask for large \
             changes of the drives. Relative to the mean strength of the directions. More leaves \
             errors there longer.",
            "",
            (1e-5, 5.0, 0.01, d.damping),
        ),
        toggle(
            "level_apart",
            "Correct the common level apart",
            "Finds the gain common to all drives first and applies it with no damping, so an error \
             of level alone does not change the shape. Off, the damped fit takes the whole error.",
            d.level_apart,
        ),
        number(
            "coherence_weighting",
            "Weight of coherence (0: off)",
            "Each control counts by its multiple coherence raised to this power, so one that reads \
             mostly noise says little about the drives. 0 counts every control alike.",
            "",
            (0.0, 5.0, 0.25, d.coherence_weighting),
        ),
        toggle(
            "turn_phases",
            "Correct phases",
            "Off, only the gains of the drives are corrected. Leave it off when the output \
             channels drift in phase against each other.",
            d.turn_phases,
        ),
        number(
            "phase_step_deg",
            "Largest phase change per loop",
            "Limits how far one loop can turn a drive on a line. When a drive would turn further, \
             the line's whole correction is scaled down, gains too.",
            "deg",
            (0.1, 90.0, 1.0, d.phase_step_deg),
        ),
        number(
            "learning_rate",
            "Learning rate (0: off)",
            "How much of what a loop's measured change says about the sensitivities is taken. \
             More learns faster and takes in more noise.",
            "",
            (0.0, 1.0, 0.05, d.learning_rate),
        ),
        number(
            "model_share",
            "Share from the FRF per loop",
            "The share of the sensitivities taken from the frequency response again on every loop. \
             1 keeps nothing that was learned; 0 never goes back, and the sensitivities drift over \
             a long run.",
            "",
            (0.0, 1.0, 0.01, d.model_share),
        ),
        number(
            "least_change_db",
            "Smallest drive change to learn from",
            "A line learns only when at least one drive's level changed by more than this. Smaller \
             changes are hidden by the scatter of the readings.",
            "dB",
            (0.0, 3.0, 0.05, d.least_change_db),
        ),
        number(
            "most_averages",
            "Most averages counted",
            "A reading is trusted by its number of averages, up to this many. Lower it when \
             readings scatter more than their averages explain.",
            "",
            (1.0, 100_000.0, 10.0, d.most_averages),
        ),
        number(
            "peak_slowing",
            "Slowing at resonances (0: off)",
            "Makes corrections smaller where the frequency response stands above that of the lines \
             around it: at twice their size by a factor of 1 / (1 + this), at three times by \
             1 / (1 + 2 x this).",
            "",
            (0.0, 10.0, 0.05, d.peak_slowing),
        ),
        number(
            "peak_reach_oct",
            "Range a resonance is judged against",
            "How far to each side a line is compared with. It must be wider than a resonance and \
             narrower than the space between them.",
            "oct",
            (0.02, 1.0, 0.01, d.peak_reach_oct),
        ),
        number(
            "peak_least",
            "Smallest part applied at a resonance",
            "The slowing at a resonance never leaves less of a correction than this.",
            "",
            (0.01, 1.0, 0.05, d.peak_least),
        ),
        number(
            "ceiling_db",
            "Ceiling over reference",
            "A line on which a control is expected to read more than this over its reference is \
             turned down at once, past the limit on the change per loop.",
            "dB",
            (0.5, 20.0, 0.5, d.ceiling_db),
        ),
        number(
            "most_correlation",
            "Largest correlation of two drives (1: off)",
            "The first drive's cross terms are shortened so that no two drives are more correlated \
             than this. Later corrections do not change it. Lower is more robust; some references \
             then cannot be reached.",
            "",
            (0.0, 1.0, 0.01, d.most_correlation),
        ),
        ParamDecl {
            key: "corrected_drive",
            label: "Drive to correct",
            help: "Commanded corrects the law's own last drive, and the played one only where the \
                   two differ by more than the tolerance. Played always corrects the drive that \
                   was played.",
            kind: ParamKindDecl::Choice {
                options: CORRECTED,
                default: CORRECTED[0],
            },
        },
        number(
            "played_tolerance_db",
            "Tolerance between commanded and played",
            "Where the played power differs from the commanded by more than this, the played drive \
             is corrected: on every line when the median line does, and otherwise on the lines \
             that do, such as those the controller holds down for a limit.",
            "dB",
            (0.1, 10.0, 0.1, d.played_tolerance_db),
        ),
    ]);
    out
}

fn diagnostics() -> Vec<DiagDecl> {
    let diag = |key, label, unit, help, kind| DiagDecl {
        key,
        label,
        unit,
        help,
        kind,
    };
    vec![
        diag_correction(),
        diag(
            "kept_step",
            "Part of the correction kept",
            "",
            "What the limits on level and phase change left of the correction on each line. 1 is \
             all of it; 0 is a line whose correction had no usable prediction.",
            DiagKind::PerLine,
        ),
        diag(
            "turned_down_db",
            "Turned down by the ceiling",
            "dB",
            "How far each line was lowered because a control was expected over the ceiling.",
            DiagKind::PerLine,
        ),
        diag(
            "peak_step",
            "Part applied at resonances",
            "",
            "The factor on each line's correction for a resonance. 1 away from them.",
            DiagKind::PerLine,
        ),
        diag(
            "at_floor",
            "Raised to the floor",
            "",
            "1 where the correction would have left a line with less power than the floor, and it \
             was brought back up to it.",
            DiagKind::PerLine,
        ),
        diag(
            "learned",
            "Learned",
            "",
            "1 on a line whose sensitivities were revised from the last correction.",
            DiagKind::PerLine,
        ),
        diag(
            "band_from_played",
            "Band corrected from the played drive",
            "",
            "1 when the whole band was corrected from the drive that was played, 0 when from the \
             law's own.",
            DiagKind::Scalar,
        ),
        diag(
            "lines_off_command",
            "Lines not played as commanded",
            "",
            "Lines whose played power differed from the commanded by more than the tolerance. Each \
             was corrected from the played drive.",
            DiagKind::Scalar,
        ),
    ]
}

impl BuiltinMimoLaw for BroydenCongruenceLaw {
    fn spec() -> LawSpec {
        LawSpec {
            name: "Broyden congruence",
            version: "2.0.0",
            author: "Hertzforge; method by N. Hunter",
            summary: "A method of N. Hunter's for references that give autospectra only, \
                      written for Hertzforge from a description of the mathematics. The first drive is the \
                      regularized inverse of the reference, cross terms included. Each loop then \
                      changes the gain and phase of every drive, which leaves the coherence \
                      between drives as it was, by a damped least-squares fit of the controls' \
                      errors in decibels. The sensitivities the fit uses start from the frequency \
                      response and are revised by Broyden's formula from how the response answered \
                      the last correction.",
            params: params(),
            diagnostics: diagnostics(),
            shapes: ALL_SHAPES.to_vec(),
            needs: NEEDS.to_vec(),
        }
    }

    fn build(setup: &MimoSetup, params: &[(String, ParamVal)]) -> Result<Self, LawError> {
        let mut cfg = BroydenConfig::default();
        for (key, v) in params {
            cfg.set(key, v)?;
        }
        Self::new(setup, &cfg)
    }
}

#[cfg(test)]
#[path = "broyden_tests.rs"]
mod tests;
