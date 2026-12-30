//! The built-in multiple-output (MIMO) Random control laws.
//!
//! Each law is written once against the MIMO law boundary of `hertzforge-sdm`
//! ([`MimoControlLaw`]): the controller runs it natively, and a law file crate
//! under `laws/` builds the same code into a law file through [`law_file`]
//! (the `law-file` feature). Everything a law sees and returns is at full
//! level; the controller owns the level schedule and every protection.
//!
//! Each law declares its parameters, diagnostics, supported shapes and needed
//! inputs once, as a [`LawSpec`]; the law file's manifest and the controller's
//! catalog entry are both built from it.
//!
//! The eleven built-in laws ([`BuiltinMimo`]). All but the sixth, the ninth and
//! the eleventh are from the published literature, each cited in its module by author,
//! title and venue:
//!
//! - [`PseudoInverseLaw`], the default: the regularized pseudo-inverse drive,
//!   then Smallwood's closed-loop correction of a factor of the reference.
//! - [`OpenLoopLaw`]: the regularized pseudo-inverse drive, re-applied every
//!   loop.
//! - [`ShapeConstrainedLaw`]: the drive held to the plant's `m` leading
//!   singular directions, closed loop inside the constraint.
//! - [`BuzzMatchedLaw`]: the reference's autospectra with the coherence and
//!   phase of the identification response, then the default closed loop.
//! - [`MinimumDriveLaw`]: the reference's autospectra, as far as a trade-off
//!   against drive power allows, with the cross terms of the drive that needs
//!   the least power to produce them, then the default closed loop.
//!
//! The sixth is Brandon Zwink's:
//!
//! - [`BandAverageLaw`]: one drive cross-spectral matrix per fractional-octave band, flat across
//!   the band, the drives' correlation part of the solve
//!   whose band-averaged response matches the band-averaged reference, then a
//!   gain correction band by band. It controls band averages, not lines.
//!
//! The seventh and eighth are from the published literature again:
//!
//! - [`IndependentDrivesLaw`]: uncorrelated drives, their autospectra solved
//!   from the squared magnitudes of the frequency response, then corrected
//!   each loop from the autospectrum error.
//! - [`NearlyIndependentLaw`]: the reference's autospectra with the coherence
//!   and phase of the response independent drives would produce, then the
//!   default closed loop.
//!
//! The ninth is N. Hunter's, from his unpublished note, used with his
//! permission:
//!
//! - [`BroydenCongruenceLaw`]: autospectra only. The inverse of the reference
//!   first, then each loop a gain (and a phase) per drive, `X <- D X D^H`,
//!   which keeps the coherence between drives, solved through a sensitivity
//!   that a damped Broyden secant update corrects from what each step did.
//!
//! The tenth is from the published literature:
//!
//! - [`LCurveTikhonovLaw`]: Tikhonov regularization with its parameter at the
//!   corner of the L-curve on each line (Hansen), applied to the reference or
//!   the buzz-test reference, designed once and held (open loop), and again
//!   whenever the plant estimate changes.
//!
//! The eleventh is N. Hunter's method again, written from a statement of the
//! problem:
//!
//! - [`OptimalDiagonalLaw`]: autospectra only. The drive whose autospectra come
//!   closest to the reference's by least squares, no two drives more coherent
//!   than a limit, solved again as the plant estimate changes; the frequency
//!   ranges where that stops improving are handed to [`BroydenCongruenceLaw`].
//!
//! Every one of them runs behind [`WithFrfUpdate`], the one routine that averages
//! each loop's measurement into the FRF a law works from while the operator has the
//! FRF updated during the run.
//!
//! And [`ZeroLaw`]: always the zero drive. It proves the path a law takes; it
//! controls nothing.

#![forbid(unsafe_code)]
#![warn(missing_docs)]

mod band_average;
mod broyden;
mod buzz;
mod excitation;
mod factor;
mod frf_update;
mod independent;
mod lcurve;
mod level_solve;
mod min_drive;
mod open_loop;
mod optimal_diagonal;
mod pareto;
mod pinv;
mod shape;
pub mod spec;
mod support;
mod zero;

#[cfg(feature = "law-file")]
pub mod law_file;

pub use band_average::BandAverageLaw;
pub use broyden::{
    detmath, resonance_gains, BroydenConfig, BroydenCongruenceLaw, LineRecord, BROYDEN_DELTA,
    FLOOR_REL, MIN_WINDOW_LINES, MODEL_CEILING_FACTOR, STEP_REPEATS,
};
pub use buzz::{buzz_reference, BuzzConfig, BuzzMatchedLaw};
pub use frf_update::{
    FrfUpdateSettings, FrfUpdater, WithFrfUpdate, FRF_UPDATES, FRF_UPDATE_PARAMS,
};
pub use independent::{
    independent_levels, independent_levels_with, nearly_independent_reference,
    nearly_independent_reference_with, nonnegative_least_squares, squared_magnitudes,
    IndependentConfig, IndependentDrivesLaw, IndependentLevels, LevelSolve,
    NearlyIndependentConfig, NearlyIndependentLaw, Nnls, SolveOptions, NNLS_ITERATIONS_PER_UNKNOWN,
};
pub use lcurve::{LCurveConfig, LCurveTikhonovLaw};
pub use min_drive::{MinimumDriveConfig, MinimumDriveLaw};
pub use open_loop::{OpenLoopConfig, OpenLoopLaw};
pub use optimal_diagonal::{OptimalDiagonalConfig, OptimalDiagonalLaw};
pub use pinv::{PseudoInverseConfig, PseudoInverseLaw};
pub use shape::{ShapeConfig, ShapeConstrainedLaw};
pub use spec::{DiagDecl, DiagKind, LawSpec, ParamDecl, ParamKindDecl, ParamVal};
pub use support::with_threads;
pub use zero::ZeroLaw;

use hertzforge_sdm::law::{LawError, MimoControlLaw, MimoSetup};
use std::time::Duration;

/// The id of the default multiple-output law.
pub const DEFAULT_MIMO_LAW_ID: &str = "pinv_closed";

/// A multiple-output law built into the controller.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum BuiltinMimo {
    /// The pseudo-inverse with closed-loop correction: the default.
    PseudoInverse,
    /// The open-loop pseudo-inverse.
    OpenLoop,
    /// Shape-constrained (SVD) control.
    ShapeConstrained,
    /// Buzz-test matched control.
    BuzzMatched,
    /// The minimum-drive target.
    MinimumDrive,
    /// Band-average control.
    BandAverage,
    /// Independent (uncorrelated) drives.
    Independent,
    /// Nearly independent drives.
    NearlyIndependent,
    /// N. Hunter's Broyden congruence law.
    BroydenCongruence,
    /// Tikhonov regularization at the L-curve corner on each line, designed again
    /// whenever the plant estimate changes.
    LCurveTikhonov,
    /// N. Hunter's least-squares fit of the autospectra, with its handoff to the
    /// Broyden congruence law.
    OptimalDiagonal,
}

impl BuiltinMimo {
    /// Every built-in law, the default first.
    pub const ALL: [BuiltinMimo; 11] = [
        BuiltinMimo::PseudoInverse,
        BuiltinMimo::OpenLoop,
        BuiltinMimo::ShapeConstrained,
        BuiltinMimo::BuzzMatched,
        BuiltinMimo::MinimumDrive,
        BuiltinMimo::BandAverage,
        BuiltinMimo::Independent,
        BuiltinMimo::NearlyIndependent,
        BuiltinMimo::BroydenCongruence,
        BuiltinMimo::LCurveTikhonov,
        BuiltinMimo::OptimalDiagonal,
    ];

    /// The stable id a choice of law names it by.
    pub fn id(self) -> &'static str {
        match self {
            BuiltinMimo::PseudoInverse => DEFAULT_MIMO_LAW_ID,
            BuiltinMimo::OpenLoop => "pinv_open",
            BuiltinMimo::ShapeConstrained => "shape_svd",
            BuiltinMimo::BuzzMatched => "buzz_match",
            BuiltinMimo::MinimumDrive => "min_drive",
            BuiltinMimo::BandAverage => "band_average",
            BuiltinMimo::Independent => "independent",
            BuiltinMimo::NearlyIndependent => "nearly_independent",
            BuiltinMimo::BroydenCongruence => "broyden_congruence",
            BuiltinMimo::LCurveTikhonov => "lcurve_tikhonov",
            BuiltinMimo::OptimalDiagonal => "optimal_diagonal",
        }
    }

    /// The built-in law with `id`, if any.
    pub fn from_id(id: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|b| b.id() == id)
    }

    /// Everything the law declares.
    pub fn spec(self) -> LawSpec {
        match self {
            BuiltinMimo::PseudoInverse => WithFrfUpdate::<PseudoInverseLaw>::spec(),
            BuiltinMimo::OpenLoop => WithFrfUpdate::<OpenLoopLaw>::spec(),
            BuiltinMimo::ShapeConstrained => WithFrfUpdate::<ShapeConstrainedLaw>::spec(),
            BuiltinMimo::BuzzMatched => WithFrfUpdate::<BuzzMatchedLaw>::spec(),
            BuiltinMimo::MinimumDrive => WithFrfUpdate::<MinimumDriveLaw>::spec(),
            BuiltinMimo::BandAverage => WithFrfUpdate::<BandAverageLaw>::spec(),
            BuiltinMimo::Independent => WithFrfUpdate::<IndependentDrivesLaw>::spec(),
            BuiltinMimo::NearlyIndependent => WithFrfUpdate::<NearlyIndependentLaw>::spec(),
            BuiltinMimo::BroydenCongruence => WithFrfUpdate::<BroydenCongruenceLaw>::spec(),
            BuiltinMimo::LCurveTikhonov => WithFrfUpdate::<LCurveTikhonovLaw>::spec(),
            BuiltinMimo::OptimalDiagonal => WithFrfUpdate::<OptimalDiagonalLaw>::spec(),
        }
    }

    /// The law built for a run from every declared parameter by key.
    pub fn build(
        self,
        setup: &MimoSetup,
        params: &[(String, ParamVal)],
    ) -> Result<Box<dyn MimoControlLaw + Send>, LawError> {
        Ok(match self {
            BuiltinMimo::PseudoInverse => {
                Box::new(WithFrfUpdate::<PseudoInverseLaw>::build(setup, params)?)
            }
            BuiltinMimo::OpenLoop => Box::new(WithFrfUpdate::<OpenLoopLaw>::build(setup, params)?),
            BuiltinMimo::ShapeConstrained => {
                Box::new(WithFrfUpdate::<ShapeConstrainedLaw>::build(setup, params)?)
            }
            BuiltinMimo::BuzzMatched => {
                Box::new(WithFrfUpdate::<BuzzMatchedLaw>::build(setup, params)?)
            }
            BuiltinMimo::MinimumDrive => {
                Box::new(WithFrfUpdate::<MinimumDriveLaw>::build(setup, params)?)
            }
            BuiltinMimo::BandAverage => {
                Box::new(WithFrfUpdate::<BandAverageLaw>::build(setup, params)?)
            }
            BuiltinMimo::Independent => {
                Box::new(WithFrfUpdate::<IndependentDrivesLaw>::build(setup, params)?)
            }
            BuiltinMimo::NearlyIndependent => {
                Box::new(WithFrfUpdate::<NearlyIndependentLaw>::build(setup, params)?)
            }
            BuiltinMimo::BroydenCongruence => {
                Box::new(WithFrfUpdate::<BroydenCongruenceLaw>::build(setup, params)?)
            }
            BuiltinMimo::LCurveTikhonov => {
                Box::new(WithFrfUpdate::<LCurveTikhonovLaw>::build(setup, params)?)
            }
            BuiltinMimo::OptimalDiagonal => {
                Box::new(WithFrfUpdate::<OptimalDiagonalLaw>::build(setup, params)?)
            }
        })
    }

    /// [`Self::build`] for a run that allows `call` for every loop's call and `seed` for the first
    /// solve. A law that can stop early and still give a sound drive keeps itself inside them; the
    /// others are the same as without.
    pub fn build_within(
        self,
        setup: &MimoSetup,
        params: &[(String, ParamVal)],
        call: Duration,
        seed: Duration,
    ) -> Result<Box<dyn MimoControlLaw + Send>, LawError> {
        match self {
            BuiltinMimo::OptimalDiagonal => {
                let (settings, rest) = FrfUpdateSettings::split(params)?;
                let law = OptimalDiagonalLaw::build(setup, &rest)?.within(call, seed);
                Ok(Box::new(WithFrfUpdate::new(law, settings)))
            }
            other => other.build(setup, params),
        }
    }
}

/// A law built into the controller: its declaration, and how it is built for
/// a run from parameter values.
pub trait BuiltinMimoLaw: MimoControlLaw + Sized + Send + 'static {
    /// Everything the law declares: name, version, author, summary,
    /// parameters, diagnostics, shapes and needed inputs.
    fn spec() -> LawSpec;

    /// Build the law for a run. `params` holds every declared parameter by
    /// key, already checked against its declaration.
    fn build(setup: &MimoSetup, params: &[(String, ParamVal)]) -> Result<Self, LawError>;

    /// Build the law with its defaults, except the values in `given`, each
    /// checked against its declaration.
    fn with_params(setup: &MimoSetup, given: &[(&str, ParamVal)]) -> Result<Self, LawError> {
        let params = Self::spec().resolve(given)?;
        Self::build(setup, &params)
    }
}
