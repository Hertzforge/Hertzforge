//! The Random closed-loop control core: the [`ControlLaw`] trait, the
//! shipped [`HinvLaw`], the control composite, and the notch limiter with the
//! safety arbitration.
//!
//! # The level/shape split - WHY the loop is factored this way
//!
//! A random controller has two orthogonal jobs that MUST NOT fight each other:
//!
//! 1. **Level** - hold the overall in-band RMS on target. This is a scalar servo in
//!    the dB domain ([`hertzforge_dsp::sine::AmplitudeServo`] semantics: velocity-form PI,
//!    rate-clamped, with a fault-hold on a dead measurement and an absolute drive
//!    ceiling). It owns the ONE number that scales the whole drive spectrum.
//! 2. **Shape** - flatten the per-bin response error so the measured PSD matches the
//!    target SHAPE, while PRESERVING the in-band mean (so it never moves the level).
//!    This is the mean-preserving per-bin trim.
//!
//! `hertzforge-demo`'s `RandomController` proved this split converges: the servo owns the
//! mean, the trim owns the shape, and because the trim renormalizes to hold the mean
//! it cannot wind the servo up or down. This crate keeps that split but moves BOTH
//! loops INSIDE a single [`ControlLaw`] ([`HinvLaw`]) that reports the level command
//! separately (the law owns both, level is surfaced). This is what lets a
//! future MIMO law swap in a matrix-valued update without changing the loop boundary.
//!
//! # What this crate adds on top of the demo trim (the production gates)
//!
//! - **Measurement trust gate.** A bin whose coherence OR estimated
//!   plant gain is too low is UNTRUSTED: its shape-trim update is skipped this
//!   iteration (drive shape held there) rather than chased into noise. This is
//!   distinct from Tikhonov regularization, which SOFTENS the inversion (attenuates
//!   low-gain bins) but never "holds" - see [`HinvConfig`] for the reconciliation.
//! - **Per-iteration correction clamp.** Every per-bin trim step is
//!   clamped to `max_correction_db_per_iter`, bounding all transients.
//! - **Divergence accounting.** A bin whose trim clamps at the max for
//!   `divergence_n` consecutive iterations is reported as divergent; the caller aborts
//!   when divergent bins persist for `divergence_loops` consecutive loops.
//! - **Notch exclusion contract.** Notched bins and untrusted bins
//!   are EXCLUDED from the mean-preserving renormalization set, so the shape loop may
//!   not re-inflate a bin the notch is holding down or a bin it does not trust.

use hertzforge_dsp::frf::h_inverse_regularized;
use hertzforge_dsp::sine::AmplitudeServo;
use serde::{Deserialize, Serialize};

/// Errors from constructing or configuring a control law or a notch set. Library
/// paths return these instead of panicking (a real run cannot be aborted by a
/// panic in the control math).
#[derive(Debug, Clone, PartialEq)]
pub enum ControlError {
    /// A config knob was out of its valid range. Carries the knob name and a note.
    BadConfig(String),
    /// A per-loop input vector had the wrong length or an empty grid.
    BadInputs(String),
    /// A composite was requested over zero channels, or with a channel/weight count
    /// mismatch, or ragged channel PSD lengths.
    BadComposite(String),
}

impl std::fmt::Display for ControlError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ControlError::BadConfig(s) => write!(f, "control law config error: {s}"),
            ControlError::BadInputs(s) => write!(f, "control loop input error: {s}"),
            ControlError::BadComposite(s) => write!(f, "control composite error: {s}"),
        }
    }
}

impl std::error::Error for ControlError {}

// =============================================================================
// The loop boundary
// =============================================================================

/// Everything a control law sees on one loop iteration. The REAL loop boundary:
/// the target and the measured composite control PSD on the line grid,
/// the plant estimate, per-bin coherence, and the current overall level.
///
/// Borrowed slices (no allocation to call a law). All spectra share the SAME line
/// grid: length `N` bins spaced `df_hz` apart, `g^2/Hz`, index `k` at frequency
/// `k*df_hz` (the [`hertzforge_breakpoints::LineSpectrum`] convention with `f0 = 0`).
///
/// # Why `h_mag2` and not complex `H`
///
/// For a SISO shape-trim the only thing the update needs from the plant is the
/// per-bin MAGNITUDE: the H-inverse seed is `drive = target / |H|^2` (Tikhonov
/// softens the divide), and the mean-preserving trim compares measured vs target
/// PSD (magnitudes). Phase does not enter the single-output drive-PSD synthesis at
/// all - the COLA synth draws random phase per bin regardless. Passing `|H|^2`
/// (rather than complex `H`) keeps the SISO boundary honest about what it uses.
/// The MIMO generalization is a matrix-valued `H` (cross-channel phase matters
/// there); this boundary is shaped so that becomes a type change on
/// the inputs, not a rewrite of the trait.
pub struct LoopInputs<'a> {
    /// Target control PSD on the line grid, `g^2/Hz`. Zero out-of-band.
    pub target_psd: &'a [f64],
    /// Measured composite control PSD (post-[`composite_psd`]), same grid, `g^2/Hz`.
    pub measured_psd: &'a [f64],
    /// Per-bin plant gain magnitude-squared `|H|^2` estimate (drive->response):
    /// the H1 estimate `|Gxy|^2/Gxx^2`, which response noise does not bias.
    pub h_mag2: &'a [f64],
    /// Per-bin ordinary coherence `gamma^2` in `[0,1]` from
    /// [`hertzforge_dsp::frf::h_estimate_h1_with_coherence`].
    pub coherence: &'a [f64],
    /// The controller's current overall level in dB (0 dB = full shaped target).
    pub current_level_db: f64,
    /// Line-grid bin width (Hz), for RMS integration and level bookkeeping.
    pub df_hz: f64,
    /// Bins the notch limiter is HOLDING DOWN this loop. A law MUST
    /// exclude these from its mean-preserving renormalization set so the shape loop
    /// cannot re-inflate a notch. Empty on the first loop (nothing notched yet); the
    /// caller feeds back the previous loop's [`NotchReport::notched`] mask. Length
    /// `N` or empty (empty = none notched).
    pub notched_bins: &'a [bool],
    /// The half-open in-band window `[lo, hi)` in line-grid bins. The level servo and
    /// the mean-preserving trim operate over this window only; bins outside carry no
    /// control energy. Derived by the caller from the target profile's support.
    pub band: (usize, usize),
    /// Statistical degrees of freedom of the estimate behind `measured_psd`
    /// (0 when there is no measurement, as at the seed). The shipped law does not
    /// use it; a law that weighs a measurement by its confidence does.
    pub dof: f64,
}

impl LoopInputs<'_> {
    /// Number of line-grid bins (from the target).
    pub fn nbins(&self) -> usize {
        self.target_psd.len()
    }

    /// True if a bin index is currently notch-held (safe for an empty mask).
    #[inline]
    fn is_notched(&self, k: usize) -> bool {
        self.notched_bins.get(k).copied().unwrap_or(false)
    }

    /// Validate the per-loop invariants a law relies on. Returns [`ControlError`] on
    /// a ragged grid or a nonsensical band, rather than letting a slice index panic.
    fn validate(&self) -> Result<(), ControlError> {
        let n = self.target_psd.len();
        if n == 0 {
            return Err(ControlError::BadInputs("empty target grid".into()));
        }
        if self.measured_psd.len() != n || self.h_mag2.len() != n || self.coherence.len() != n {
            return Err(ControlError::BadInputs(format!(
                "ragged grid: target {n}, measured {}, h_mag2 {}, coherence {}",
                self.measured_psd.len(),
                self.h_mag2.len(),
                self.coherence.len()
            )));
        }
        if !self.notched_bins.is_empty() && self.notched_bins.len() != n {
            return Err(ControlError::BadInputs(format!(
                "notched mask length {} != grid {n}",
                self.notched_bins.len()
            )));
        }
        let (lo, hi) = self.band;
        if lo >= hi || hi > n {
            return Err(ControlError::BadInputs(format!(
                "bad band [{lo},{hi}) for grid of {n}"
            )));
        }
        // `<= 0.0 || is_nan()` (not `!(x > 0.0)`) so a NaN df is caught without a
        // negated partial-order comparison (clippy neg_cmp_op_on_partial_ord), the
        // hertzforge-breakpoints convention.
        if self.df_hz <= 0.0 || self.df_hz.is_nan() {
            return Err(ControlError::BadInputs(format!(
                "df_hz must be positive (got {})",
                self.df_hz
            )));
        }
        Ok(())
    }
}

/// Per-loop diagnostics a law reports alongside its drive. The caller surfaces these
/// to the UI / run log and uses [`Self::divergent_bins`] for the divergence abort.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct LoopDiagnostics {
    /// Bins skipped this iteration by the measurement trust gate:
    /// coherence below floor OR `|H|` below the floor fraction of peak `|H|`.
    pub untrusted_bins: Vec<usize>,
    /// Bins whose per-iteration trim step was clamped at
    /// `max_correction_db_per_iter` this iteration.
    pub clamped_bins: Vec<usize>,
    /// Bins that have clamped for `divergence_n` CONSECUTIVE iterations: the
    /// per-bin divergence signal. Empty when healthy. The caller counts
    /// consecutive nonempty loops and aborts at `divergence_loops`.
    pub divergent_bins: Vec<usize>,
    /// In-band RMS error (dB) between measured and target on this loop, or `None`
    /// before any valid measurement.
    pub inband_err_db: Option<f64>,
    /// Realized in-band RMS (g) integrated over the band from the measured PSD.
    pub inband_rms_g: Option<f64>,
    /// Whether the level servo latched a fault-hold this loop (dead measurement).
    pub servo_faulted: bool,
}

/// One law's output for a loop: the drive PSD to synthesize (before notch limiting -
/// the caller applies the notch AFTER), the level command in dB the
/// law is holding, and the diagnostics.
#[derive(Debug, Clone, PartialEq)]
pub struct LoopOutputs {
    /// Drive PSD on the line grid, `g^2/Hz`, that the COLA synth should realize
    /// (BEFORE the notch ceiling is applied). Zero out-of-band.
    pub drive_psd: Vec<f64>,
    /// The overall level the law is commanding, in dB (0 dB = full shaped target).
    /// Surfaced separately so a UI shows the servo state distinct from the shape.
    pub level_cmd_db: f64,
    /// Diagnostics for this loop.
    pub diagnostics: LoopDiagnostics,
}

/// Why a law could not produce a drive on one call, in the law's own terms.
///
/// A law returns this from its per-loop calls instead of panicking or making up a
/// drive. The run core treats it like any other unusable output: it holds the drive
/// already in force, counts the miss, and stops the run under control when misses
/// keep coming (see the run service). A law never decides what happens next.
///
/// The last four are what a contained law (one loaded from a law file and run in
/// a sandbox) can come to beyond its own error: its host stopped it, or refused
/// what it returned. A native law returns only the first two.
#[derive(Debug, Clone, PartialEq)]
pub enum LawFault {
    /// The loop inputs failed the law's own checks (a ragged grid, a bad band).
    BadInputs(String),
    /// The law could not compute a drive this call.
    Failed(String),
    /// The law stopped abnormally while computing (a contained law trapped: a
    /// panic, an out-of-bounds access, a stack overflow).
    Crashed(String),
    /// The law ran past its time budget and was stopped.
    OverBudget(String),
    /// The law asked for more memory than its cap and was stopped.
    OverMemory(String),
    /// The law returned output that breaks the output rules, as its host judged
    /// it before the core saw it.
    BadOutput(OutputFault, String),
}

/// Which output rule a law's output broke (see [`LawFault::BadOutput`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OutputFault {
    /// The drive had the wrong number of lines.
    WrongLength,
    /// A drive line was not a finite number.
    NonFinite,
    /// A drive line was negative.
    Negative,
    /// The level command was not a finite number.
    NonFiniteLevel,
    /// The diagnostics broke a rule: a line off the grid, an undeclared or
    /// non-finite value.
    Diagnostics,
}

impl std::fmt::Display for LawFault {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            LawFault::BadInputs(s) => write!(f, "control law input error: {s}"),
            LawFault::Failed(s) => write!(f, "control law failed: {s}"),
            LawFault::Crashed(s) => write!(f, "control law stopped while computing: {s}"),
            LawFault::OverBudget(s) => write!(f, "control law over its time budget: {s}"),
            LawFault::OverMemory(s) => write!(f, "control law over its memory cap: {s}"),
            LawFault::BadOutput(_, s) => write!(f, "control law output refused: {s}"),
        }
    }
}

impl std::error::Error for LawFault {}

/// A commanded level change, handed to a law by [`ControlLaw::retarget_level`].
///
/// The run's SCHEDULE owns the level (the ladder rung, a ramp step, the operator's
/// step); the law owns how it holds the response there. `level_db` is relative to
/// the full shaped target (0 dB = full level); `target_rms` is the in-band RMS the
/// target has at that level, in the control channel's units.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LevelCommand {
    /// The commanded level, dB relative to the full shaped target.
    pub level_db: f64,
    /// The in-band target RMS at `level_db`.
    pub target_rms: f64,
}

impl LevelCommand {
    /// The commanded level as an amplitude scale, `10^(level_db/20)`.
    pub fn scale(&self) -> f64 {
        10f64.powf(self.level_db / 20.0)
    }
}

/// A random control law: the per-loop math that turns a measurement into the next
/// drive spectrum.
///
/// The law owns BOTH the scalar level servo and the per-bin shape trim; it reports
/// the level command separately in [`LoopOutputs::level_cmd_db`]. [`Self::init`]
/// seeds the shape from the plant inverse (the low-level system-ID handoff);
/// [`Self::iterate`] advances one loop given a fresh measurement;
/// [`Self::retarget_level`] moves the level the law works at when the run's
/// schedule commands it.
///
/// # The law proposes, the core disposes
///
/// Every call returns a PROPOSED drive. The run service never takes it on trust: it
/// rejects malformed output (wrong length, non-finite or negative values, a
/// non-finite level), caps how far any line may move per loop, counts its own
/// divergence from that cap, times each call against a budget, catches a panic, and
/// applies every protection (notch, drive ceiling and abort, envelope, kinematic)
/// after the law. A law's own `divergent_bins` report can ADD to the divergence
/// abort, never remove from it. So a law can be wrong without being dangerous.
///
/// # This trait is NOT the frozen plug-in interface
///
/// This is the internal loop boundary, chosen so a MIMO law (matrix-valued `H`,
/// cross-channel drive) can slot in without a signature break. The user-supplied
/// law interface - the stable, versioned boundary a third party compiles against -
/// is separate and versioned on its own; it is adapted onto this trait. Do not
/// treat this trait as that interface; it will move as the internal design learns
/// from MIMO.
pub trait ControlLaw {
    /// Seed the law from the first (low-level, system-ID) measurement: estimate the
    /// plant, seed the drive shape from its regularized inverse so the RESPONSE (not
    /// the drive) matches the target, and return the initial drive at full level
    /// (`inputs.current_level_db` is 0 dB).
    fn init(&mut self, inputs: &LoopInputs) -> Result<LoopOutputs, LawFault>;

    /// Advance one control loop: update the level servo and the shape trim from the
    /// latest measurement, and return the next drive.
    fn iterate(&mut self, inputs: &LoopInputs) -> Result<LoopOutputs, LawFault>;

    /// The run's schedule moved the level to `cmd`: return the drive at the new
    /// level. The core scales its own reference by the commanded change, so a
    /// commanded step is never mistaken for the law moving the drive.
    fn retarget_level(&mut self, cmd: LevelCommand) -> Result<LoopOutputs, LawFault>;

    /// A short stable identifier for the law (for run logs / UI selection).
    fn name(&self) -> &str;
}

// =============================================================================
// Control composite (per-channel weighting, min/max/avg modes)
// =============================================================================

/// How multiple control channels combine into the single composite PSD the law
/// controls to. Weights express RELATIVE emphasis, not absolute scale: the
/// weighted average normalizes them to sum 1, and min/max scale them relative to
/// the largest weight (so equal weights leave the channel PSDs unscaled).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum CompositeMode {
    /// Weighted average per bin: `sum_i w_i * psd_i[k]` (weights normalized). The
    /// standard multi-point average control: the loop drives the weighted MEAN of the
    /// control points to target.
    WeightedAvg,
    /// Per-bin MIN of the weighted channel PSDs: `min_i (w_i / w_max * psd_i[k])`.
    /// Controls so the QUIETEST (weighted) point reaches target - the loop keeps
    /// pushing until the weakest control point is satisfied (drives everything else
    /// higher). The weighting is applied to each channel's PSD BEFORE the min so a
    /// de-emphasized (small weight) channel is less likely to be the binding minimum;
    /// equally weighted channels are compared unscaled.
    Min,
    /// Per-bin MAX of the weighted channel PSDs: `max_i (w_i / w_max * psd_i[k])`.
    /// Controls so the LOUDEST (weighted) point does not exceed target - the
    /// protective mode that backs off as soon as any control point is at target.
    /// Weighting applied before the max, so an up-weighted channel dominates the max
    /// sooner; equally weighted channels are compared unscaled.
    Max,
}

/// Combine `channels` (each a per-bin control PSD on the SAME line grid) into one
/// composite control PSD using `mode` and per-channel `weights`.
///
/// # Semantics (precise)
///
/// A zero-sum or all-negative weight set is rejected. Let `p_i[k]` be channel `i`'s
/// PSD at bin `k`, `W = sum_i w_i` and `w_max = max_i w_i`.
///
/// - [`CompositeMode::WeightedAvg`]: `composite[k] = sum_i (w_i / W) * p_i[k]`.
/// - [`CompositeMode::Min`]: `composite[k] = min_i ((w_i / w_max) * p_i[k])`.
/// - [`CompositeMode::Max`]: `composite[k] = max_i ((w_i / w_max) * p_i[k])`.
///
/// Min/Max operate on the WEIGHTED channel PSDs, scaled relative to the LARGEST
/// weight: equal weights leave every PSD unscaled, so `max` is the loudest control
/// and `min` the quietest, whatever the number of controls. Down-weighting a channel
/// still makes it a less likely binding min and a less likely dominating max.
///
/// Returns [`ControlError::BadComposite`] on zero channels, a channel/weight count
/// mismatch, a ragged grid, or a non-positive normalizer.
pub fn composite_psd(
    channels: &[Vec<f64>],
    weights: &[f64],
    mode: CompositeMode,
) -> Result<Vec<f64>, ControlError> {
    if channels.is_empty() {
        return Err(ControlError::BadComposite("no control channels".into()));
    }
    if channels.len() != weights.len() {
        return Err(ControlError::BadComposite(format!(
            "{} channels but {} weights",
            channels.len(),
            weights.len()
        )));
    }
    let n = channels[0].len();
    if n == 0 {
        return Err(ControlError::BadComposite("empty channel grid".into()));
    }
    for (i, ch) in channels.iter().enumerate() {
        if ch.len() != n {
            return Err(ControlError::BadComposite(format!(
                "channel {i} length {} != channel 0 length {n}",
                ch.len()
            )));
        }
    }
    // Normalize weights (relative emphasis). Reject a non-positive normalizer so a
    // zeroed or all-negative weight set cannot silently produce a zero composite.
    let wsum: f64 = weights.iter().sum();
    if wsum <= 0.0 || wsum.is_nan() {
        return Err(ControlError::BadComposite(format!(
            "weights must sum to a positive value (got {wsum})"
        )));
    }
    let wnorm: Vec<f64> = weights.iter().map(|&w| w / wsum).collect();
    // Min/max scale relative to the largest weight (positive, since the sum is).
    let wmax = weights.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let wrel: Vec<f64> = weights.iter().map(|&w| w / wmax).collect();

    let mut out = vec![0.0f64; n];
    match mode {
        CompositeMode::WeightedAvg => {
            for (ch, &w) in channels.iter().zip(wnorm.iter()) {
                for (o, &p) in out.iter_mut().zip(ch.iter()) {
                    *o += w * p;
                }
            }
        }
        CompositeMode::Min => {
            for (k, o) in out.iter_mut().enumerate() {
                let mut m = f64::INFINITY;
                for (ch, &w) in channels.iter().zip(wrel.iter()) {
                    m = m.min(w * ch[k]);
                }
                *o = m;
            }
        }
        CompositeMode::Max => {
            for (k, o) in out.iter_mut().enumerate() {
                let mut m = f64::NEG_INFINITY;
                for (ch, &w) in channels.iter().zip(wrel.iter()) {
                    m = m.max(w * ch[k]);
                }
                *o = m;
            }
        }
    }
    Ok(out)
}

// =============================================================================
// Notch limiting with the safety arbitration
// =============================================================================

/// A per-bin drive-PSD ceiling set. Built from per-channel limit
/// profiles: an [`hertzforge_breakpoints::Envelope`]-style response ceiling (or a force
/// spec) mapped through the channel's measured-response-to-drive relation into a
/// ceiling on the DRIVE PSD. Applied AFTER the law synthesizes its drive:
/// `drive[k] = min(drive[k], ceiling[k])`. Limit-down ALWAYS beats control-up.
///
/// # Building the ceiling (the response->drive map)
///
/// A limit is authored as a RESPONSE ceiling `resp_max[k]` (`g^2/Hz` for an accel
/// channel, or a force spec for a force channel). To turn it into a drive-PSD ceiling
/// it is divided by the per-bin drive->response power gain `|H|^2`: the drive PSD that
/// would produce exactly the ceiling response is `resp_max[k] / |H|^2[k]`. Where
/// `|H|^2` is unknown or ~0 (a bin that cannot be driven) the ceiling is left at
/// `+inf` (no limit - a bin the drive cannot move cannot breach a response limit
/// through this actuator). Multiple channels contribute the MINIMUM ceiling per bin
/// (the tightest limit wins), which is the safety-monotone choice.
///
/// # Force-channel limiting is the SAME mechanism
///
/// A force-limit profile is just another response ceiling whose `|H|^2` is the
/// drive->force power gain. Random force protection is PREDICTIVE/NOTCH only:
/// this notch, plus the frequency-domain envelope alarm, NOT a reactive force
/// abort axis. Build force ceilings with [`NotchSet::add_channel_ceiling`] exactly
/// like an accel ceiling.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NotchSet {
    /// Per-bin drive-PSD ceiling, `g^2/Hz`. `f64::INFINITY` = no limit at that bin.
    ceiling: Vec<f64>,
}

/// The result of applying a [`NotchSet`] to a drive: which bins were clamped, and the
/// per-bin mask the law needs next loop to exclude notched bins from renormalization.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct NotchReport {
    /// Line-grid bins clamped to their ceiling this loop.
    pub notched_lines: Vec<usize>,
    /// Per-bin boolean: `true` where the drive was clamped. Fed back into
    /// [`LoopInputs::notched_bins`] next loop (the notch exclusion seam).
    pub notched: Vec<bool>,
}

impl NotchSet {
    /// An all-`+inf` (no-limit) notch set over `n` bins.
    pub fn unlimited(n: usize) -> Self {
        NotchSet {
            ceiling: vec![f64::INFINITY; n],
        }
    }

    /// Add a channel's response ceiling, mapping it through the channel's per-bin
    /// drive->response power gain `h_mag2` into a drive-PSD ceiling and taking the
    /// per-bin MINIMUM with the existing ceilings (tightest limit wins).
    ///
    /// `resp_ceiling[k]` is the maximum allowed response PSD at bin `k` (`g^2/Hz`, or
    /// a force spec for a force channel). `h_mag2[k]` is the drive->response power
    /// gain `|H|^2`. Where `h_mag2[k]` is `<= h_floor` (a bin the drive cannot move),
    /// the ceiling contribution is `+inf` (no limit): the response there is not
    /// reachable through this drive, so it cannot be limited through it.
    ///
    /// Lengths must match the set's grid (returns [`ControlError::BadInputs`]).
    pub fn add_channel_ceiling(
        &mut self,
        resp_ceiling: &[f64],
        h_mag2: &[f64],
        h_floor: f64,
    ) -> Result<(), ControlError> {
        let n = self.ceiling.len();
        if resp_ceiling.len() != n || h_mag2.len() != n {
            return Err(ControlError::BadInputs(format!(
                "notch channel grid mismatch: set {n}, ceiling {}, h_mag2 {}",
                resp_ceiling.len(),
                h_mag2.len()
            )));
        }
        let floor = h_floor.max(0.0);
        for k in 0..n {
            let rc = resp_ceiling[k];
            // A non-positive or infinite response ceiling means "no limit" at k.
            let drive_ceiling = if !rc.is_finite() || rc < 0.0 {
                f64::INFINITY
            } else if h_mag2[k] > floor && h_mag2[k] > 0.0 {
                rc / h_mag2[k]
            } else {
                // Un-driveable bin: cannot breach a response limit through this drive.
                f64::INFINITY
            };
            if drive_ceiling < self.ceiling[k] {
                self.ceiling[k] = drive_ceiling;
            }
        }
        Ok(())
    }

    /// Set an explicit per-bin drive-PSD ceiling directly (min with the existing).
    /// For callers that already have the drive-domain ceiling in hand (e.g. a fixed
    /// drive-voltage-derived cap). Length must match the grid.
    pub fn set_drive_ceiling(&mut self, drive_ceiling: &[f64]) -> Result<(), ControlError> {
        let n = self.ceiling.len();
        if drive_ceiling.len() != n {
            return Err(ControlError::BadInputs(format!(
                "notch drive-ceiling length {} != grid {n}",
                drive_ceiling.len()
            )));
        }
        for (c, &d) in self.ceiling.iter_mut().zip(drive_ceiling.iter()) {
            if d < *c {
                *c = d;
            }
        }
        Ok(())
    }

    /// Number of bins in the set.
    pub fn len(&self) -> usize {
        self.ceiling.len()
    }

    pub fn is_empty(&self) -> bool {
        self.ceiling.is_empty()
    }

    /// The per-bin ceiling (for tests / UI display). `+inf` = unlimited.
    pub fn ceiling(&self) -> &[f64] {
        &self.ceiling
    }

    /// Apply the ceiling to a drive PSD in place: `drive[k] = min(drive[k],
    /// ceiling[k])` (limit-down beats control-up ALWAYS). Returns the
    /// [`NotchReport`] with the clamped bins and the per-bin mask to feed back into
    /// [`LoopInputs::notched_bins`] next loop.
    ///
    /// A drive length shorter than the set clamps only the overlapping prefix; the
    /// report mask is sized to the drive. This is the ONE place the notch is applied,
    /// so the arbitration lives in exactly one seam.
    pub fn apply(&self, drive: &mut [f64]) -> NotchReport {
        let mut report = NotchReport {
            notched_lines: Vec::new(),
            notched: vec![false; drive.len()],
        };
        for (k, d) in drive.iter_mut().enumerate() {
            let Some(&c) = self.ceiling.get(k) else {
                break;
            };
            if *d > c {
                *d = c;
                report.notched_lines.push(k);
                report.notched[k] = true;
            }
        }
        report
    }
}

// =============================================================================
// HinvLaw - the one law shipped now
// =============================================================================

/// Knobs for [`HinvLaw`]. Defaults reproduce a conservative, stable loop close to the
/// converged `hertzforge-demo` trim, with the trust/clamp/divergence gates active.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HinvConfig {
    /// Tikhonov epsilon for the H-inverse seed, in `|H|^2` units. `None` (the
    /// default) seeds from the exact inverse on every line with a measured gain
    /// (`|H|^2` finite and above 0). When the operator sets a trust gain floor
    /// ([`Self::trust_h_floor_frac`] above 0), the exact inverse stops at the
    /// floor and the lines below it are seeded from the floor's gain.
    /// `Some(eps)` uses `conj(H)/(|H|^2 + eps)` on every line, as the operator
    /// chose.
    pub lambda: Option<f64>,
    /// Measurement TRUST gate: coherence floor. A bin with coherence
    /// below this SKIPS its shape-trim update this iteration (drive shape held).
    /// Default 0.5.
    pub trust_coherence_floor: f64,
    /// Measurement TRUST gate: optional `|H|` floor as a fraction of the peak
    /// in-band `|H|`. Default 0, which is off: a line is held for low coherence
    /// only, so a coherent line of low plant gain is seeded from its exact
    /// inverse and trimmed like any other. Above 0, a bin whose `|H|` is below
    /// `trust_h_floor_frac * max|H|` also SKIPS its trim update, and a bin
    /// failing EITHER floor is untrusted. A bin with no measured gain (`|H|^2`
    /// zero or not finite) is always untrusted.
    pub trust_h_floor_frac: f64,
    /// Maximum per-bin shape-trim step magnitude, dB per iteration.
    /// Every trim step is clamped to `+/- this`. Default 2.0.
    pub max_correction_db_per_iter: f64,
    /// Truncated-SVD retained-singular-value count. Accepted and validated; MIMO-
    /// future (for SISO this is the rank-1 degenerate case, no behavior
    /// beyond validation). `Some(k)` with `k == 0` is rejected.
    pub svd_keep: Option<usize>,
    /// Correction damping 0..=10 (operator knob, 2026-08-02 spec; default 4).
    ///
    /// The per-bin trim gain is `1 / (1 + damping)`: 0 corrects at full step
    /// every loop, 10 spreads a correction across roughly ten loops. Why it
    /// exists: the loop iterates on a FINITE-DOF Welch estimate. At nAvg 4 a
    /// line has 8 DOF (sigma ~2.2 dB), and a gain-1.0 trim writes the full
    /// inverse of that scatter into the drive shape every loop - measured on
    /// the jumpered cDAQ 2026-08-03 as 114-123 of 991 lines outside a +/-3 dB
    /// alarm at steady level, and an envelope abort at the 10-line budget on a
    /// PERFECT wire. Damping trades convergence speed for immunity to
    /// estimator noise; it works WITH `max_correction_db_per_iter` (the dB cap
    /// bounds one step, the gain sets how much of the observed error a step
    /// takes).
    pub damping: f64,
    /// Consecutive iterations a bin must clamp at the max correction before it is
    /// reported divergent. Default 10. The run core uses the same count for its own
    /// divergence: a line its per-loop change cap holds back this many law outputs
    /// running is divergent whatever the law reports.
    pub divergence_n: u32,
    /// Scalar level servo: maximum drive slew, dB/s
    /// ([`hertzforge_dsp::sine::AmplitudeServo`]). Default 1.0.
    pub servo_rate_db_per_s: f64,
    /// Level-servo fault fraction: a measured in-band RMS below `target *
    /// fault_fraction` is treated as a dead-measurement fault (drive held). Default
    /// 1e-3.
    pub servo_fault_fraction: f64,
    /// Level-servo absolute drive-scale ceiling (safety bound). Default 64.0
    /// (~+36 dB over the 0 dB shaped level), matching hertzforge-demo's headroom.
    pub servo_drive_ceiling: f64,
}

impl Default for HinvConfig {
    fn default() -> Self {
        HinvConfig {
            lambda: None,
            trust_coherence_floor: 0.5,
            trust_h_floor_frac: 0.0,
            max_correction_db_per_iter: 2.0,
            svd_keep: None,
            damping: 4.0,
            divergence_n: 10,
            servo_rate_db_per_s: 1.0,
            servo_fault_fraction: 1e-3,
            servo_drive_ceiling: 64.0,
        }
    }
}

impl HinvConfig {
    /// Validate the knob ranges. Returns [`ControlError::BadConfig`] on any invalid
    /// value so a misconfigured law is rejected up front, not mid-run.
    pub fn validate(&self) -> Result<(), ControlError> {
        // Range checks are written as POSITIVE failure conditions (`x < 0`, not
        // `!(x >= 0)`) with an explicit `is_nan()` guard, so a NaN knob is rejected
        // without a negated partial-order comparison (clippy
        // neg_cmp_op_on_partial_ord) - the hertzforge-breakpoints convention.
        if let Some(l) = self.lambda {
            if l < 0.0 || l.is_nan() {
                return Err(ControlError::BadConfig(format!(
                    "lambda must be >= 0 (got {l})"
                )));
            }
        }
        let in_open01 = |x: f64| x > 0.0 && x < 1.0;
        if self.trust_coherence_floor.is_nan() || !(0.0..=1.0).contains(&self.trust_coherence_floor)
        {
            return Err(ControlError::BadConfig(format!(
                "trust_coherence_floor must be in [0,1] (got {})",
                self.trust_coherence_floor
            )));
        }
        if self.trust_h_floor_frac.is_nan() || !(0.0..1.0).contains(&self.trust_h_floor_frac) {
            return Err(ControlError::BadConfig(format!(
                "trust_h_floor_frac must be in [0,1) (got {})",
                self.trust_h_floor_frac
            )));
        }
        if self.max_correction_db_per_iter <= 0.0 || self.max_correction_db_per_iter.is_nan() {
            return Err(ControlError::BadConfig(format!(
                "max_correction_db_per_iter must be > 0 (got {})",
                self.max_correction_db_per_iter
            )));
        }
        if let Some(k) = self.svd_keep {
            if k == 0 {
                return Err(ControlError::BadConfig(
                    "svd_keep must be >= 1 when set (rank-1 SISO degenerate)".into(),
                ));
            }
        }
        if self.divergence_n == 0 {
            return Err(ControlError::BadConfig("divergence_n must be >= 1".into()));
        }
        if self.servo_rate_db_per_s <= 0.0 || self.servo_rate_db_per_s.is_nan() {
            return Err(ControlError::BadConfig(format!(
                "servo_rate_db_per_s must be > 0 (got {})",
                self.servo_rate_db_per_s
            )));
        }
        if !in_open01(self.servo_fault_fraction) {
            return Err(ControlError::BadConfig(format!(
                "servo_fault_fraction must be in (0,1) (got {})",
                self.servo_fault_fraction
            )));
        }
        if self.servo_drive_ceiling <= 0.0 || self.servo_drive_ceiling.is_nan() {
            return Err(ControlError::BadConfig(format!(
                "servo_drive_ceiling must be > 0 (got {})",
                self.servo_drive_ceiling
            )));
        }
        Ok(())
    }
}

/// What kind of value an operator knob of [`HinvConfig`] takes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KnobKind {
    /// A real number.
    Number,
    /// A whole number (carried as `f64`, always integral).
    Integer,
}

/// One operator knob of [`HinvConfig`]: what a parameter form needs to draw it,
/// and the range [`HinvConfig::set_knob`] accepts. The current value (the default,
/// on [`HinvConfig::default`]) comes from [`HinvConfig::knob`].
///
/// This is the one declaration of the shipped law's parameters. The law catalog
/// turns it into the manifest every law, built in or imported, is described by,
/// and the `hinv` law file declares the same manifest from it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct HinvKnob {
    /// The stable key: the [`HinvConfig`] field it sets.
    pub key: &'static str,
    /// Name shown on the form.
    pub label: &'static str,
    /// Help text for the form.
    pub help: &'static str,
    /// Unit shown next to the box. May be empty.
    pub unit: &'static str,
    /// A real or a whole number.
    pub kind: KnobKind,
    /// Smallest accepted value.
    pub min: f64,
    /// Largest accepted value.
    pub max: f64,
    /// How far one step of the box moves the value (a hint for the form).
    pub step: f64,
}

impl HinvConfig {
    /// The operator knobs, in form order: the [`HinvConfig`] fields an operator
    /// sets today. The rest (the `servo_*` settings) are not
    /// operator knobs, and `svd_keep` has no effect on a single-output law.
    ///
    /// `lambda` is `None` (the floored exact inverse) when its knob is 0.
    pub const KNOBS: &'static [HinvKnob] = &[
        HinvKnob {
            key: "damping",
            label: "Correction damping",
            help: "How many loops a shape correction is spread over: 0 corrects the whole \
                   error every loop, 10 spreads it over about ten. Higher rides through \
                   estimation noise; lower converges faster.",
            unit: "",
            kind: KnobKind::Number,
            min: 0.0,
            max: 10.0,
            step: 1.0,
        },
        HinvKnob {
            key: "max_correction_db_per_iter",
            label: "Largest trim step per loop",
            help: "The most any line's shape may move in one loop.",
            unit: "dB",
            kind: KnobKind::Number,
            min: 0.1,
            max: 12.0,
            step: 0.5,
        },
        HinvKnob {
            key: "trust_coherence_floor",
            label: "Trust coherence floor",
            help: "A line whose coherence is below this holds its shape this loop instead of \
                   chasing a measurement that cannot be trusted.",
            unit: "",
            kind: KnobKind::Number,
            min: 0.0,
            max: 1.0,
            step: 0.05,
        },
        HinvKnob {
            key: "trust_h_floor_frac",
            label: "Trust gain floor",
            help: "Off at 0, the default: a line is held for low coherence only. Above 0, a \
                   line whose system gain is below this fraction of the in-band peak also \
                   holds its shape.",
            unit: "",
            kind: KnobKind::Number,
            min: 0.0,
            max: 0.99,
            step: 0.01,
        },
        HinvKnob {
            key: "lambda",
            label: "Inversion regularization",
            help: "Regularization of the system inverse the starting drive is shaped from, in \
                   the system's power-gain units. 0 inverts the system exactly on every line \
                   with a measured gain. With a trust gain floor set, the exact inverse stops \
                   at the floor and the lines below it are shaped as if their gain were the \
                   floor.",
            unit: "",
            kind: KnobKind::Number,
            min: 0.0,
            max: 1e9,
            step: 0.001,
        },
        HinvKnob {
            key: "divergence_n",
            label: "Clamped loops to divergence",
            help: "A line whose correction is held at the largest step this many loops \
                   running, the same way each time, is divergent. The run core counts its own \
                   divergence with the same number.",
            unit: "loops",
            kind: KnobKind::Integer,
            min: 1.0,
            max: 100.0,
            step: 1.0,
        },
    ];

    /// The current value of the knob `key`, or `None` for a key that is not a
    /// knob. `lambda` reads 0 when it is `None`.
    pub fn knob(&self, key: &str) -> Option<f64> {
        Some(match key {
            "damping" => self.damping,
            "max_correction_db_per_iter" => self.max_correction_db_per_iter,
            "trust_coherence_floor" => self.trust_coherence_floor,
            "trust_h_floor_frac" => self.trust_h_floor_frac,
            "lambda" => self.lambda.unwrap_or(0.0),
            "divergence_n" => f64::from(self.divergence_n),
            _ => return None,
        })
    }

    /// Set the knob `key` to `value`. Rejects a key that is not a knob, a value
    /// outside the knob's range, and a fractional value for a whole-number knob,
    /// leaving the config unchanged. `lambda` 0 is the floored exact inverse (`None`).
    pub fn set_knob(&mut self, key: &str, value: f64) -> Result<(), ControlError> {
        let Some(k) = Self::KNOBS.iter().find(|k| k.key == key) else {
            return Err(ControlError::BadConfig(format!("`{key}` is not a knob")));
        };
        if !value.is_finite() || value < k.min || value > k.max {
            return Err(ControlError::BadConfig(format!(
                "{key} is {value}; it runs from {} to {}",
                k.min, k.max
            )));
        }
        if k.kind == KnobKind::Integer && value.fract() != 0.0 {
            return Err(ControlError::BadConfig(format!(
                "{key} is {value}; it is a whole number"
            )));
        }
        match key {
            "damping" => self.damping = value,
            "max_correction_db_per_iter" => self.max_correction_db_per_iter = value,
            "trust_coherence_floor" => self.trust_coherence_floor = value,
            "trust_h_floor_frac" => self.trust_h_floor_frac = value,
            "lambda" => self.lambda = (value > 0.0).then_some(value),
            // In range [1, 100] and integral: exact as u32.
            "divergence_n" => self.divergence_n = value as u32,
            _ => return Err(ControlError::BadConfig(format!("`{key}` is not a knob"))),
        }
        Ok(())
    }
}

/// The most of the level servo's downward trim a level change carries, as a drive scale
/// (-6 dB). A larger one is no error of the identified gain: the reading is not the drive's.
const CARRIED_TRIM_MIN: f64 = 0.5;

/// SISO H-inverse random control law. The one law shipped now.
///
/// # Structure (the demo trim, hardened)
///
/// - **Seed** ([`Self::init`]): from the low-level system-ID measurement, seed the
///   per-bin drive shape from the plant inverse so the RESPONSE matches the
///   target: `shape[k] = target[k] / |H|^2[k]`, exact on every line with a
///   measured gain (down to the trust gate's gain floor when the operator sets
///   one, with `|H|^2` held at the floor below it), or Tikhonov-regularized when
///   the operator sets `lambda`. Only in-band bins are ever driven.
/// - **Level** ([`Self::iterate`]): a scalar [`hertzforge_dsp::sine::AmplitudeServo`]
///   holds the in-band RMS on target - velocity-form dB PI, rate-clamped, with the
///   fault-hold on a dead measurement and an absolute drive ceiling. It owns the
///   overall level; the level command is surfaced in [`LoopOutputs::level_cmd_db`].
///   It judges the lines the shape loop steers against those lines' own target,
///   and leaves out the ones a limit holds down and the untrusted ones: a limit
///   only ever lowers the overall RMS, and the other lines are never raised over
///   their target to make up for it.
/// - **Shape** ([`Self::iterate`]): the mean-preserving per-bin trim, EXCLUDING
///   notched bins and untrusted bins from the
///   renormalization set, with every step clamped to `max_correction_db_per_iter`
///   and divergence tracked per bin.
///
/// # Seed floor vs trust gate
///
/// These are DIFFERENT mechanisms that share one optional gain floor,
/// `trust_h_floor_frac`, which is off (0) by default:
///
/// - **The seed** is the one-shot INVERSION: every line with a measured gain is
///   seeded exactly, so the starting drive is not short of `target / |H|^2`
///   where the plant gain rolls off. With a gain floor set, a line whose `|H|`
///   is below `trust_h_floor_frac * max|H|` is seeded at the floor's inverse
///   gain instead of its own. An explicit `lambda` replaces this with Tikhonov
///   softening, which attenuates the seed toward zero at a low-`|H|` line.
/// - **The trust gate** (`trust_coherence_floor`, and `trust_h_floor_frac` when
///   set) decides each ITERATION whether a bin's shape-trim UPDATE applies: an
///   untrusted bin's drive shape is HELD (not chased into noise). The scalar
///   servo still owns level with its own fault-hold, so a globally dead
///   measurement still freezes the level.
///
/// # A new gain for a line
///
/// The caller may hand the law a new `|H|^2` for a line during the run: the
/// run service does so when a line the trust gate held at the identification
/// is measured coherent at test level and released. A trusted line whose
/// `|H|^2` differs from the one its shape was last seeded from is seeded
/// again: its shape moves toward the seed rule's inverse of the new gain at
/// the present level, `target * (level / drive scale)^2 / |H|^2`, by at most
/// `max_correction_db_per_iter` a loop (undamped, so a line several dB off
/// arrives in a few loops). While it moves it is outside the mean-preserving
/// set, as a held or notched line is: a low-gain line's shape is many times
/// the others', and its rise shared out would pull the rest of the band down.
/// Once there the trim corrects it like any other line, and the level servo
/// holds the in-band rms throughout. A line whose gain never changes is
/// never seeded again.
///
/// What bounds the drive a coherent low-gain line takes is the run's overall
/// drive rms ceiling, which scales the whole drive down uniformly, and the
/// trim's per-loop step clamp with its divergence accounting; no per-line
/// bound applies.
pub struct HinvLaw {
    cfg: HinvConfig,
    target: Vec<f64>,
    /// Per-bin drive-PSD shape at unit servo level: `drive_psd[k] = shape[k] *
    /// scale^2`. Seeded from the FRF inverse, then trimmed. Length = grid.
    shape: Vec<f64>,
    servo: AmplitudeServo,
    target_inband_rms: f64,
    /// Consecutive-clamp counter per bin (divergence accounting).
    /// SIGNED per-bin clamp streak: positive counts consecutive UP-clamps,
    /// negative consecutive DOWN-clamps. Direction-aware on purpose (root cause of
    /// false Divergence aborts, 2026-08-01): a per-bin Welch estimate with a handful
    /// of averages wobbles ~+/-1 dB per loop, so most bins clamp SOMEWHERE every
    /// loop - in RANDOM directions. An unsigned any-direction streak matures everywhere
    /// on a long dwell and flagged 235/239 bins divergent on a CONVERGED wire
    /// run (measured composite dead on target). True divergence pushes one way,
    /// loop after loop; noise flips sign and restarts the count.
    clamp_streak: Vec<i32>,
    band: (usize, usize),
    initialized: bool,
    /// The scheduled level as an AMPLITUDE scale (1.0 = full level), mirrored
    /// from `retarget_servo`'s feedforward scale. THE SHAPE TRIM'S REFERENCE:
    /// `self.target` is the FULL-LEVEL line, the measurement is at the
    /// SCHEDULED level, and comparing them raw reads a healthy -12 dB rung as
    /// "+12 dB low on every bin" - which matured one-directional clamp streaks
    /// across the whole band and aborted every long-dwell run as Divergence
    /// (the actual root cause of the false Divergence aborts, found on the real
    /// chassis 2026-08-01; the composite was dead on target the entire time). Power
    /// compares use its square.
    level_scale: f64,
    /// The damped per-bin trim gain, `1 / (1 + cfg.damping)`, precomputed at
    /// construction (see `HinvConfig::damping`).
    trim_gain: f64,
    /// Per line, the `|H|^2` its shape was last seeded from (see "A new gain
    /// for a line" above). Set at [`ControlLaw::init`].
    seeded_h2: Vec<f64>,
    /// Per line, the shape a line seeded again is moving to, at most
    /// `max_correction_db_per_iter` a loop; 0 when none is pending.
    reseed_goal: Vec<f64>,
}

impl HinvLaw {
    /// The law's name in its manifest.
    pub const TITLE: &'static str = "H-inverse";
    /// The law's version in its manifest.
    pub const VERSION: &'static str = env!("CARGO_PKG_VERSION");
    /// The law's author in its manifest.
    pub const AUTHOR: &'static str = "Hertzforge contributors";
    /// What the law does, for its manifest.
    pub const SUMMARY: &'static str = "The default law. The starting drive is shaped by the \
        regularized inverse of the identified system, so the response starts on the target \
        shape. Each loop a level servo holds the in-band RMS on target and a per-line trim \
        flattens the remaining error while keeping the in-band mean, a damped step at a time \
        and never more than the largest step. Lines with low coherence hold their shape \
        instead of chasing noise, and lines the limiter holds down are left alone.";

    /// Build the law for a `target` PSD line grid and in-band window `band = [lo,hi)`.
    /// Validates the config; returns [`ControlError`] on a bad knob or band.
    pub fn new(
        cfg: HinvConfig,
        target: &[f64],
        band: (usize, usize),
        df_hz: f64,
    ) -> Result<Self, ControlError> {
        cfg.validate()?;
        let n = target.len();
        let (lo, hi) = band;
        if lo >= hi || hi > n {
            return Err(ControlError::BadConfig(format!(
                "bad band [{lo},{hi}) for target of {n}"
            )));
        }
        if df_hz <= 0.0 || df_hz.is_nan() {
            return Err(ControlError::BadConfig(format!(
                "df_hz must be > 0 (got {df_hz})"
            )));
        }
        let target_inband_rms = Self::inband_rms(target, band, df_hz);
        if target_inband_rms <= 0.0 || target_inband_rms.is_nan() {
            return Err(ControlError::BadConfig(
                "target has no in-band energy".into(),
            ));
        }
        let servo = AmplitudeServo::new(target_inband_rms, cfg.servo_rate_db_per_s)
            // Mostly-integral, low proportional: one update per noisy loop, so a big
            // proportional kick would chase measurement noise (hertzforge-demo tuning).
            .with_gains(0.0, 0.4)
            .with_drive_ceiling(cfg.servo_drive_ceiling)
            .with_fault_fraction(cfg.servo_fault_fraction);
        let trim_gain = 1.0 / (1.0 + cfg.damping.clamp(0.0, 10.0));
        Ok(HinvLaw {
            cfg,
            target: target.to_vec(),
            shape: vec![0.0; n],
            servo,
            target_inband_rms,
            level_scale: 1.0,
            clamp_streak: vec![0; n],
            band,
            initialized: false,
            trim_gain,
            seeded_h2: vec![0.0; n],
            reseed_goal: vec![0.0; n],
        })
    }

    /// The in-band target RMS (g): `sqrt( sum_band target * df )`.
    fn inband_rms(psd: &[f64], band: (usize, usize), df_hz: f64) -> f64 {
        let (lo, hi) = band;
        let hi = hi.min(psd.len());
        if lo >= hi {
            return 0.0;
        }
        (psd[lo..hi].iter().sum::<f64>() * df_hz).max(0.0).sqrt()
    }

    /// The target in-band RMS the servo holds to (for tests / callers).
    pub fn target_inband_rms(&self) -> f64 {
        self.target_inband_rms
    }

    /// The current per-bin drive shape at unit level (for tests / UI display).
    pub fn shape(&self) -> &[f64] {
        &self.shape
    }

    /// The current servo drive scale (`drive_scale = 10^(level_db/20)`).
    pub fn drive_scale(&self) -> f64 {
        self.servo.drive_scale()
    }

    /// The current drive PSD (`shape[k] * drive_scale^2`): what the law's last call
    /// returned. The run service uses the drive each call returns (through its own
    /// checks); this accessor is for tests and display.
    pub fn drive_psd(&self) -> Vec<f64> {
        self.drive_from_shape()
    }

    /// Re-target the scalar level servo to a NEW in-band RMS target and seed its
    /// feedforward scale (the schedule/level split). The SERVICE owns the schedule
    /// level (the ladder rung); it moves the rung through
    /// [`ControlLaw::retarget_level`], which lands here. The law keeps owning the
    /// servo TRIM around that target and the shape.
    ///
    /// This rebuilds the internal [`hertzforge_dsp::sine::AmplitudeServo`] at `target_rms`
    /// with the SAME configured gains / drive ceiling / fault fraction as construction
    /// (the servo has no public re-target, so a fresh servo seeded to the new rung is
    /// the additive way to move the target without a DSP-crate signature change), then
    /// applies `feedforward_scale` so the drive starts AT the rung and the servo only
    /// trims residual plant-estimate error. A trim downward is carried to the new rung. The per-bin shape (the H-inverse
    /// feedforward) is preserved - only the overall level target moves.
    fn retarget_servo(&mut self, target_rms: f64, feedforward_scale: f64) {
        if target_rms <= 0.0 || target_rms.is_nan() {
            return;
        }
        self.target_inband_rms = target_rms;
        let mut servo = AmplitudeServo::new(target_rms, self.cfg.servo_rate_db_per_s)
            .with_gains(0.0, 0.4)
            .with_drive_ceiling(self.cfg.servo_drive_ceiling)
            .with_fault_fraction(self.cfg.servo_fault_fraction);
        if feedforward_scale > 0.0 {
            // What the servo took off the drive at the old level stays off: the article
            // answers louder than its identification said, and starting again from the
            // identification would put the response over the new level by that much at every
            // step. What it added does not carry. A drive held at its ceiling or by a
            // response limit winds the servo up, and that must not reach the next level.
            let trim = self.servo.drive_scale() / self.level_scale;
            servo.set_feedforward_scale(feedforward_scale * trim.clamp(CARRIED_TRIM_MIN, 1.0));
            self.level_scale = feedforward_scale;
        }
        self.servo = servo;
        // RETARGETING RESETS DIVERGENCE TRACKING (root cause found
        // 2026-08-01 on the real chassis). The clamp streaks measure "pushing
        // with no progress at a STATIONARY target"; a level step moves the
        // target several dB at once, so every bin's next few corrections clamp
        // by DESIGN (max_correction_db_per_iter < the step) - that is
        // convergence, not divergence. Without this reset the streaks ride
        // through the ladder: the first hardware full-ladder run flagged
        // essentially EVERY in-band bin during each transition and aborted 5
        // loops after the final step, at full level, on a perfectly coherent
        // wire plant. A bin that is GENUINELY diverging re-earns its streak
        // within divergence_n loops at the new level and still aborts.
        for s in self.clamp_streak.iter_mut() {
            *s = 0;
        }
    }

    /// The current level in dB (`20*log10(drive_scale)`), surfaced as the level cmd.
    fn level_db(&self) -> f64 {
        20.0 * self.servo.drive_scale().log10()
    }

    /// Compute the untrusted-bin set for this measurement: a bin is
    /// untrusted if coherence < floor, OR (with a gain floor set,
    /// `h_floor_frac > 0`) `|H| < h_floor_frac * max_inband|H|`, OR it has no
    /// measured gain (`|H|^2` zero or not finite: the trim cannot move a line
    /// the seed gave no drive). `|H|` is `sqrt(h_mag2)`; the peak is taken over
    /// the in-band window only.
    fn untrusted_mask(&self, inputs: &LoopInputs) -> Vec<bool> {
        let (lo, hi) = self.band;
        let hi = hi.min(inputs.h_mag2.len());
        let peak_h2 = inputs.h_mag2[lo..hi].iter().copied().fold(0.0f64, f64::max);
        let h_floor2 = (self.cfg.trust_h_floor_frac * self.cfg.trust_h_floor_frac) * peak_h2;
        let n = inputs.nbins();
        let mut mask = vec![false; n];
        for (k, m) in mask.iter_mut().enumerate().take(hi).skip(lo) {
            let h2 = inputs.h_mag2[k];
            let low_coh = inputs.coherence[k] < self.cfg.trust_coherence_floor;
            let no_gain = !(h2.is_finite() && h2 > 0.0);
            let low_h = h_floor2 > 0.0 && h2 < h_floor2;
            *m = low_coh || no_gain || low_h;
        }
        mask
    }

    /// Seed the drive shape from the plant inverse over the in-band window:
    /// `shape[k] = target[k] / |H|^2[k]`.
    ///
    /// With no `lambda` the inverse is exact on every line whose `|H|^2` is finite
    /// and above 0. When the operator sets a trust gain floor, it is exact only at
    /// or above `(trust_h_floor_frac * Hmax)^2`, with `Hmax` the in-band peak (the
    /// floor [`Self::untrusted_mask`] uses), and a line below the floor is seeded
    /// as if its gain were the floor. A line whose `|H|^2` is zero or not finite
    /// gets no drive, and so does a line whose inverse overflows.
    ///
    /// An explicit `lambda` is the operator's Tikhonov regularization and is
    /// honored as given: `|Hinv|^2 = |H|^2 / (|H|^2 + lambda)^2`.
    fn seed_shape(&mut self, inputs: &LoopInputs) {
        let (lo, hi) = self.band;
        let hi = hi.min(inputs.h_mag2.len());
        for s in self.shape.iter_mut() {
            *s = 0.0;
        }
        match self.cfg.lambda {
            Some(l) => {
                // Build a complex H with zero phase from |H|^2 (phase is irrelevant
                // to the magnitude-only SISO seed; h_inverse_regularized only uses
                // |H|^2 in its denominator, and for a real (re,0) input returns a
                // real inverse).
                let h: Vec<(f64, f64)> = inputs.h_mag2[lo..hi]
                    .iter()
                    .map(|&h2| (h2.max(0.0).sqrt(), 0.0))
                    .collect();
                let hinv = h_inverse_regularized(&h, l.max(1e-30));
                // shape[k] = target[k] * |Hinv[k]|^2  (=> response = |H|^2 * drive ~ target).
                for (i, k) in (lo..hi).enumerate() {
                    let (re, im) = hinv[i];
                    self.shape[k] = (self.target[k] * (re * re + im * im)).max(0.0);
                }
            }
            None => {
                let floor2 = self.seed_floor2(inputs);
                for k in lo..hi {
                    if let Some(s) = self.seed_line(k, inputs.h_mag2[k], floor2) {
                        self.shape[k] = s;
                    }
                }
            }
        }
        self.seeded_h2 = inputs.h_mag2.to_vec();
        for g in self.reseed_goal.iter_mut() {
            *g = 0.0;
        }
    }

    /// The seed's gain floor, `(trust_h_floor_frac * Hmax)^2` with `Hmax` the
    /// in-band peak; 0 (off) by default. The floor is taken over the IN-BAND
    /// window only: out-of-band lines carry no drive, so their `|H|` is
    /// noise-dominated.
    fn seed_floor2(&self, inputs: &LoopInputs) -> f64 {
        let (lo, hi) = self.band;
        let hi = hi.min(inputs.h_mag2.len());
        if lo >= hi {
            return 0.0;
        }
        let peak_h2 = inputs.h_mag2[lo..hi].iter().copied().fold(0.0f64, f64::max);
        self.cfg.trust_h_floor_frac.powi(2) * peak_h2
    }

    /// One line's seed shape from its gain `h2` with no `lambda`: `target /
    /// |H|^2`, with `|H|^2` raised to `floor2` when a floor is set. `None` for
    /// a line with no measured gain or whose inverse overflows.
    fn seed_line(&self, k: usize, h2: f64, floor2: f64) -> Option<f64> {
        if !(h2.is_finite() && h2 > 0.0) {
            return None;
        }
        // A floor of 0 (the default, or no in-band peak) is off.
        let den = if floor2 > 0.0 { h2.max(floor2) } else { h2 };
        let s = self.target[k] / den;
        s.is_finite().then_some(s.max(0.0))
    }

    /// The shape a trusted line handed a new gain moves to: the seed rule's
    /// inverse of that gain (Tikhonov when the operator set `lambda`), carried
    /// to the present level so the response it asks for is the scheduled
    /// target, `target * level_scale^2`, at the servo's present drive scale.
    /// Lines whose gain is unchanged keep no goal. Records the new gains.
    fn reseed_changed_gains(&mut self, inputs: &LoopInputs, untrusted: &[bool]) {
        let (lo, hi) = self.band;
        let hi = hi.min(inputs.h_mag2.len()).min(self.seeded_h2.len());
        let floor2 = self.seed_floor2(inputs);
        let scale = self.servo.drive_scale();
        let carry = if scale > 0.0 {
            (self.level_scale / scale).powi(2)
        } else {
            0.0
        };
        for k in lo..hi {
            let h2 = inputs.h_mag2[k];
            if untrusted[k] || h2.to_bits() == self.seeded_h2[k].to_bits() {
                continue;
            }
            self.seeded_h2[k] = h2;
            let inverse = match self.cfg.lambda {
                Some(l) if h2.is_finite() && h2 > 0.0 => {
                    let l = l.max(1e-30);
                    Some((self.target[k] * h2 / ((h2 + l) * (h2 + l))).max(0.0))
                }
                Some(_) => None,
                None => self.seed_line(k, h2, floor2),
            };
            let goal = inverse.map(|s| s * carry).unwrap_or(0.0);
            self.reseed_goal[k] = if goal.is_finite() && goal > 0.0 {
                goal
            } else {
                0.0
            };
        }
    }

    /// Mean-preserving per-bin shape trim. Updates only TRUSTED,
    /// non-notched in-band bins; renormalizes over the trusted+non-notched set to
    /// preserve its mean; clamps each step to `max_correction_db_per_iter`; tracks
    /// per-bin consecutive-clamp streaks for divergence.
    ///
    /// Returns `(untrusted, clamped, divergent)` bin index lists for the diagnostics.
    fn trim_shape(
        &mut self,
        inputs: &LoopInputs,
        untrusted: &[bool],
    ) -> (Vec<usize>, Vec<usize>, Vec<usize>) {
        let (lo, hi) = self.band;
        let hi = hi.min(inputs.measured_psd.len());
        let step_max = self.cfg.max_correction_db_per_iter;
        // Multiplicative step limit: |10*log10(step)| <= max_db  =>  step in
        // [10^(-max/10), 10^(+max/10)].
        let ratio_hi = 10f64.powf(step_max / 10.0);
        let ratio_lo = 1.0 / ratio_hi;

        let mut untrusted_bins = Vec::new();
        let mut clamped_bins = Vec::new();
        let mut divergent_bins = Vec::new();

        // The renormalization SET is the trusted, non-notched in-band bins (the
        // notch exclusion contract), less the lines moving to a new seed this
        // loop: a planned move, like a held or notched line's hold, is not a
        // shape correction to share out. A low-gain line's shape is many times
        // the others', so a re-seeded line in the set would pull every other
        // line down by most of its own rise. Capture the set's mean BEFORE
        // trimming.
        let moving: Vec<bool> = (0..self.shape.len())
            .map(|k| self.reseed_goal[k] > 0.0 && self.shape[k] > 0.0)
            .collect();
        let in_set = |k: usize| -> bool { !untrusted[k] && !inputs.is_notched(k) && !moving[k] };
        let mut set_sum_before = 0.0;
        let mut set_count = 0usize;
        for (k, &s) in self.shape.iter().enumerate().take(hi).skip(lo) {
            if in_set(k) {
                set_sum_before += s;
                set_count += 1;
            }
        }

        // Index-based: this loop reads five parallel per-bin arrays (untrusted,
        // notched mask, measured_psd, target) and mutates two more (shape,
        // clamp_streak) at the same index k. A zipped-iterator rewrite would be less
        // readable than the shared index, so the range-loop lint is allowed here.
        #[allow(clippy::needless_range_loop)]
        for k in lo..hi {
            if untrusted[k] {
                untrusted_bins.push(k);
                // Held: no trim, streak resets (not clamping this iter).
                self.clamp_streak[k] = 0;
                continue;
            }
            if inputs.is_notched(k) {
                // Notch-held: drive shape unchanged here, excluded from renorm.
                self.clamp_streak[k] = 0;
                continue;
            }
            // A line handed a new gain moves to its new seed at the clamp rate,
            // undamped; a planned move, so it does not count toward divergence.
            let goal = self.reseed_goal[k];
            if goal > 0.0 && self.shape[k] > 0.0 {
                let raw = goal / self.shape[k];
                let step = raw.clamp(ratio_lo, ratio_hi);
                if step == raw {
                    self.reseed_goal[k] = 0.0;
                } else {
                    clamped_bins.push(k);
                }
                self.clamp_streak[k] = 0;
                self.shape[k] = (self.shape[k] * step).max(0.0);
                continue;
            }
            self.reseed_goal[k] = 0.0;
            let meas = inputs.measured_psd[k].max(1e-30);
            // The SCHEDULED per-bin target: the stored line is full-level, the
            // measurement is at the rung - see `level_scale`.
            let tgt = (self.target[k] * self.level_scale * self.level_scale).max(1e-30);
            // Move the drive shape toward flattening the response error at the
            // DAMPED gain (see `HinvConfig::damping`), then clamp the
            // multiplicative step to the per-iter dB limit. `(tgt/meas)^g` is
            // the fractional-dB step: g of the observed error, per loop.
            let raw = (tgt / meas).powf(self.trim_gain);
            let step = raw.clamp(ratio_lo, ratio_hi);
            if step == ratio_hi || step == ratio_lo {
                clamped_bins.push(k);
                let dir: i32 = if step == ratio_hi { 1 } else { -1 };
                // Same direction extends the streak; a flip RESTARTS it at 1 in
                // the new direction - see the field doc for why.
                self.clamp_streak[k] = if self.clamp_streak[k].signum() == dir {
                    self.clamp_streak[k].saturating_add(dir)
                } else {
                    dir
                };
                if self.clamp_streak[k].unsigned_abs() >= self.cfg.divergence_n {
                    divergent_bins.push(k);
                    if std::env::var_os("HERTZFORGE_DIVERGE_DEBUG").is_some()
                        && divergent_bins.len() <= 6
                    {
                        eprintln!(
                            "[diverge-debug]   bin {k}: streak {} tgt {:.3e} meas {:.3e}                              err {:+.2} dB",
                            self.clamp_streak[k],
                            tgt,
                            meas,
                            10.0 * (tgt / meas).log10()
                        );
                    }
                }
            } else {
                self.clamp_streak[k] = 0;
            }
            self.shape[k] = (self.shape[k] * step).max(0.0);
        }

        // Renormalize the trusted+non-notched set to preserve its mean (shape-only;
        // level stays the servo's). A held/notched bin is NOT touched.
        if set_count > 0 {
            let mut set_sum_after = 0.0;
            for (k, &s) in self.shape.iter().enumerate().take(hi).skip(lo) {
                if in_set(k) {
                    set_sum_after += s;
                }
            }
            if set_sum_after > 0.0 && set_sum_before > 0.0 {
                let renorm = set_sum_before / set_sum_after;
                for (k, s) in self.shape.iter_mut().enumerate().take(hi).skip(lo) {
                    if in_set(k) {
                        *s *= renorm;
                    }
                }
            }
        }

        (untrusted_bins, clamped_bins, divergent_bins)
    }

    /// Build the drive PSD from the current shape and servo scale.
    fn drive_from_shape(&self) -> Vec<f64> {
        let scale2 = self.servo.drive_scale().powi(2);
        self.shape.iter().map(|&s| s * scale2).collect()
    }
}

impl ControlLaw for HinvLaw {
    fn init(&mut self, inputs: &LoopInputs) -> Result<LoopOutputs, LawFault> {
        // A malformed grid cannot seed the loop. The law reports it rather than
        // inventing a drive; the run refuses to engage on a law that cannot seed.
        inputs
            .validate()
            .map_err(|e| LawFault::BadInputs(e.to_string()))?;
        self.seed_shape(inputs);
        // Seed the servo at unit level (0 dB = full shaped target); the shape already
        // carries the H-inverse feedforward, so the level starts at the answer and
        // the servo only trims residual plant-estimate error (hertzforge-demo handoff).
        self.servo.set_feedforward_scale(1.0);
        self.initialized = true;
        Ok(LoopOutputs {
            drive_psd: self.drive_from_shape(),
            level_cmd_db: self.level_db(),
            diagnostics: LoopDiagnostics::default(),
        })
    }

    fn iterate(&mut self, inputs: &LoopInputs) -> Result<LoopOutputs, LawFault> {
        // A malformed grid cannot advance the loop. The law's state is untouched,
        // and the core holds the drive already in force.
        inputs
            .validate()
            .map_err(|e| LawFault::BadInputs(e.to_string()))?;
        // Compute the measurement trust mask first: it gates BOTH the
        // shape trim AND the level servo's RMS. A sub-band whose coherence has
        // dropped out is UNTRUSTED, and an untrusted measurement must not drive the
        // loop - neither its shape nor the overall level. Excluding untrusted bins
        // from the servo RMS is what stops a mid-run coherence dropout on a band
        // from whipsawing the whole level (and then over-correcting on recovery);
        // the adversarial fixture (ii) gates exactly that.
        let untrusted = self.untrusted_mask(inputs);

        // Realized in-band RMS over the TRUSTED bins from the (post-notch)
        // measured PSD, for the diagnostics: notched bins are in it.
        let inband_rms_g = self.trusted_inband_rms(inputs, &untrusted);
        let inband_err_db = self.inband_err_db(inputs);

        // Level servo: dt is one loop; wall-clock loop period is the service's concern.
        // Use a unit dt so the rate clamp acts per-loop, matching hertzforge-demo's
        // per-window clamp.
        let dt = 1.0;
        if let Some(reading) = self.level_reading(inputs, &untrusted) {
            self.servo.update(reading, dt);
        }
        let servo_faulted = self.servo.faulted();

        // A trusted line handed a new gain is seeded again from it.
        self.reseed_changed_gains(inputs, &untrusted);

        // Shape trim over trusted, non-notched bins.
        let (untrusted_bins, clamped_bins, divergent_bins) = self.trim_shape(inputs, &untrusted);

        Ok(LoopOutputs {
            drive_psd: self.drive_from_shape(),
            level_cmd_db: self.level_db(),
            diagnostics: LoopDiagnostics {
                untrusted_bins,
                clamped_bins,
                divergent_bins,
                inband_err_db,
                inband_rms_g: Some(inband_rms_g),
                servo_faulted,
            },
        })
    }

    fn retarget_level(&mut self, cmd: LevelCommand) -> Result<LoopOutputs, LawFault> {
        // The servo's new target and its feedforward: the drive starts AT the
        // commanded level and the servo trims residual plant-estimate error.
        self.retarget_servo(cmd.target_rms, cmd.scale());
        Ok(LoopOutputs {
            drive_psd: self.drive_from_shape(),
            level_cmd_db: self.level_db(),
            diagnostics: LoopDiagnostics::default(),
        })
    }

    fn name(&self) -> &str {
        "hinv"
    }
}

impl HinvLaw {
    /// What the level servo is given: its target times the RMS ratio of the measurement
    /// to the scheduled target over the lines this loop steers, the trusted ones no limit
    /// holds down. The power a limit takes off is missing from both sides, so it does not
    /// come back on the other lines. A dead measurement still reads zero, and the
    /// servo's fault-hold latches.
    ///
    /// `None` when a limit holds every trusted line: nothing says where the level should
    /// go, and it stays. With no trusted line at all it is the whole band's RMS, for the
    /// fault-hold.
    fn level_reading(&self, inputs: &LoopInputs, untrusted: &[bool]) -> Option<f64> {
        let (lo, hi) = self.band;
        let hi = hi.min(inputs.measured_psd.len());
        let steered = |k: &usize| !untrusted[*k] && !inputs.is_notched(*k);
        let count = (lo..hi).filter(steered).count();
        if count == hi.saturating_sub(lo) || (lo..hi).all(|k| untrusted[k]) {
            return Some(Self::inband_rms(
                inputs.measured_psd,
                self.band,
                inputs.df_hz,
            ));
        }
        let (measured, target) = (lo..hi).filter(steered).fold((0.0, 0.0), |(m, t), k| {
            (m + inputs.measured_psd[k], t + self.target[k])
        });
        let target = target * self.level_scale * self.level_scale;
        (target > 0.0).then(|| self.target_inband_rms * (measured / target).max(0.0).sqrt())
    }

    /// The realized in-band RMS (g) over the TRUSTED bins of the measured PSD. Notched
    /// bins stay in the sum (their post-notch drive is realized). If every in-band
    /// bin is untrusted, the whole-band RMS.
    fn trusted_inband_rms(&self, inputs: &LoopInputs, untrusted: &[bool]) -> f64 {
        let (lo, hi) = self.band;
        let hi = hi.min(inputs.measured_psd.len());
        if lo >= hi {
            return 0.0;
        }
        let mut sum = 0.0;
        let mut any_trusted = false;
        for (k, &p) in inputs.measured_psd.iter().enumerate().take(hi).skip(lo) {
            if !untrusted.get(k).copied().unwrap_or(false) {
                sum += p;
                any_trusted = true;
            }
        }
        if !any_trusted {
            // Everything untrusted: whole-band RMS so the servo fault-hold triggers.
            return Self::inband_rms(inputs.measured_psd, self.band, inputs.df_hz);
        }
        (sum * inputs.df_hz).max(0.0).sqrt()
    }

    /// In-band RMS error (dB): the RMS over band bins of `10*log10(meas/target)`.
    fn inband_err_db(&self, inputs: &LoopInputs) -> Option<f64> {
        let (lo, hi) = self.band;
        let hi = hi.min(inputs.measured_psd.len());
        if lo >= hi {
            return None;
        }
        let mut sq = 0.0;
        let mut nb = 0usize;
        for k in lo..hi {
            let meas = inputs.measured_psd[k].max(1e-30);
            // Scheduled reference, same rule as the shape trim (`level_scale`).
            let tgt = (self.target[k] * self.level_scale * self.level_scale).max(1e-30);
            let e = 10.0 * (meas / tgt).log10();
            sq += e * e;
            nb += 1;
        }
        if nb == 0 {
            None
        } else {
            Some((sq / nb as f64).sqrt())
        }
    }
}

#[cfg(test)]
mod tests;
