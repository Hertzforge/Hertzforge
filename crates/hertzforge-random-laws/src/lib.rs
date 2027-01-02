//! The control laws an operator can choose from (single-output and
//! multiple-output Random here; classical shock listed here too and resolved
//! in `hertzforge-shock-laws`), and the one door every law goes through.
//!
//! - [`LawCatalog`] lists every law: the built-in laws first ([`BuiltinLaw`]:
//!   `hinv`, the default, and `ratio`), then the law files imported into the
//!   local data root. Every entry carries the same [`Manifest`] type, so a form
//!   or a list treats a built-in law and an imported one alike.
//! - [`LawChoice`] names a law and its parameter values;
//!   [`LawCatalog::resolve`] checks the values against the law's manifest and
//!   returns the [`LawFactory`] the run service builds the law with.
//! - [`WasmControlLaw`] runs a law file as the run core's
//!   [`hertzforge_random::ControlLaw`]: the law host contains it (a deadline on
//!   every call from the run's own call budget, a memory cap, no system
//!   access), and the run core guards its output exactly as it guards a native
//!   law's.
//! - [`CheckRecord`] is the result of checking a law file on the simulator, kept
//!   beside it; [`may_arm_on_hardware`] is the rule the arming gate applies.
//!
//! The built-in laws run natively; each also exists as a law file built from
//! the same code (`laws/hinv`, `laws/ratio`), which the tests hold to the
//! native law's behavior over a whole run.
//!
//! Multiple-output Random has its own list, [`LawCatalog::mimo_entries`]: the
//! eleven built-in laws of `hertzforge-mimo-laws` (`pinv_closed`, the default,
//! `pinv_open`, `shape_svd`, `buzz_match`, `min_drive`, `band_average`, `independent`,
//! `nearly_independent`, `broyden_congruence`, `lcurve_tikhonov`, `optimal_diagonal`), then the imported
//! `random-mimo` law
//! files. [`LawCatalog::resolve_mimo`] returns the [`MimoLawFactory`] a MIMO
//! run builds its law with; a law file runs through the law host's
//! `WasmMimoLaw`. A law of one test type chosen for the other is refused
//! ([`ChoiceError::WrongTestType`]). Check records and [`may_arm_on_hardware`]
//! apply to both alike.
//!
//! The check of a multiple-output law ([`MimoCheckCase`], [`judge`],
//! [`mimo_check_record`]) is the plant set and the rules; the controller runs
//! the plants and records the result here.
//!
//! [`Manifest`]: hertzforge_law_host::Manifest
//! [`LawFactory`]: hertzforge_random::LawFactory

#![forbid(unsafe_code)]
#![warn(missing_docs)]

mod adapter;
mod builtin;
mod catalog;
mod check;
mod choice;
mod mimo;
mod mimo_check;
mod ratio;

pub use adapter::{law_fault, WasmControlLaw, WasmLawFactory};
pub use builtin::{BuiltinLaw, DEFAULT_LAW_ID};
pub use catalog::{
    classical_builtin_manifest, sine_builtin_live, sine_builtin_manifest, srs_builtin_manifest,
    twr_builtin_manifest, CatalogEntry, CatalogError, CatalogProblem, CheckStatus, LawCatalog,
    LawWorld, CLASSICAL_BUILTIN_ID, LAWS_DIR, MAX_LAW_FILE_BYTES, SINE_BUILTIN_ID, SRS_BUILTIN_ID,
    TWR_BUILTIN_ID,
};
pub use check::{
    check_version_in_force, may_arm_on_hardware, ArmRefusal, CheckCase, CheckRecord, CHECK_FORMAT,
    TWR_CHECK_VERSION, TWR_MIMO_CHECK_VERSION,
};
pub use choice::{ChoiceError, LawChoice};
pub use hertzforge_mimo_laws::{BuiltinMimo, FRF_UPDATES, FRF_UPDATE_PARAMS};
pub use mimo::{
    builtin_mimo_manifest, default_mimo_choice, BuiltinMimoFactory, LawBudgets, MimoLawFactory,
    WasmMimoLawFactory, DEFAULT_MIMO_LAW_ID,
};
pub use mimo_check::{
    judge, mimo_check_record, MimoCaseMeasure, MimoCheckCase, Requirement, TripClass, CONVERGE_DB,
    MAX_LOOPS_AT_FULL, MIMO_CHECK_VERSION, SETTLE_DB, SETTLE_LOOPS, SETTLE_MAX_DB,
};
pub use ratio::{NativeRatioFactory, NativeRatioLaw};
