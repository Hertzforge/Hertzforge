//! MIMO TWR: time waveform replication at several control channels with
//! several drives, one whole record at a time, the loop closed between plays.
//!
//! The core identifies the structure on its own grid, predicts what the
//! drives can reach, then plays the whole record at each rung of a level
//! ladder, calling the law between plays for the next drive. The law works at
//! full level; the core owns the ladder, every guard, every trip and the
//! verdict.
//!
//! This crate holds the contracts:
//!
//! - [`limits`]: the size limits of the first version and the split of a
//!   record too long for one law-file call ([`Segmenting`]).
//! - [`setup`]: what a law is built with ([`Setup`], [`Model`]), with
//!   validation.
//! - [`play`]: what a law sees on one call ([`PlayInputs`]) and returns
//!   ([`PlayOutputs`]), with the checks of both and [`LawFault`].
//! - [`law`]: the manifest, the check that a law accepts a run, and the law
//!   traits ([`MimoTwrLaw`], [`MimoTwrLawFactory`]).
//! - [`reference`]: the stored reference set ([`ReferenceSet`]).
//! - [`engine`]: the run's configuration, states, reports and errors.
//! - [`run`]: the run engine ([`MimoTwrEngine`]): identification, the
//!   prediction and its hold, the ladder and its plays under the watch, the
//!   guards, the verdict and the readings. Its parts: [`condition`],
//!   [`ident`], [`watch`], [`judge`], [`shot`], [`record`] and [`rest`] (every
//!   drive's ends brought to rest before the guards judge it).
//!
//! The law file world is `wit/control-law/twr-mimo.wit`; its records mirror
//! these types field for field.

pub mod condition;
pub mod engine;
pub mod ident;
pub mod judge;
pub mod law;
pub mod limits;
pub mod play;
pub mod record;
pub mod reference;
pub mod rest;
pub mod run;
pub mod setup;
pub mod shot;
pub mod watch;

pub use engine::{
    ChannelReadings, ChannelRole, ChannelUse, CheckPerturbation, ColumnAssignment, Conditioning,
    ControlPrediction, DriveLimits, DrivePrediction, EngineError, Excursion, HoldAnswer,
    HoldChoice, IdentificationSettings, LadderMode, LadderSettings, LawCallReport, LawChoice,
    LevelRule, MimoTwrConfig, Outcome, Phase, PlayReport, Prediction, PredictionSettings, Readings,
    ReferenceSelection, Repeats, RunState, RungRule, Tolerances, Trip, TripKind, UnseenDrive,
    UnseenHold, UnseenHoldChoice,
};
pub use law::{
    check_law_accepts, LawDescriptor, LawError, LawKind, LawManifest, LawRule, LawValue,
    MimoTwrLaw, MimoTwrLawFactory, BUILTIN_LAW_IDS, DEFAULT_LAW_ID,
};
pub use limits::{
    Segmenting, BUILTIN_SAMPLE_CAP, DEFAULT_LEVEL_RULE, DEFAULT_RUNG_RULE, LAW_FILE_SAMPLE_CAP,
    MAX_CONTROLS, MAX_DRIVES, MAX_LAW_VALUES, MAX_LIMITS, MAX_RECORD_LEN,
};
pub use play::{
    check_outputs, drive_len_rule, ControlVerdict, InputRule, LawFault, ModelChange, OutputRule,
    PlayInputs, PlayKind, PlayOutputs, PlayVerdict,
};
pub use record::{
    IdentificationRecord, IdentificationStep, LagSource, LawRecord, PlayRecord, RunEnd, RunRecord,
    RungDrive, PLAY_RECORDS_HELD,
};
pub use reference::{ReferenceColumn, ReferenceError, ReferenceRule, ReferenceSet};
pub use rest::RestTaper;
pub use run::{
    unseen_detail, ControlEnvelope, EnvelopeBasis, IdentificationPlan, MimoTwrEngine, RunEvent,
    RunHandles, WholeCall,
};
pub use setup::{shape_name, LimitBound, Model, Setup, SetupError, SetupRule, Tolerance};
pub use shot::{FirerShot, ShotPath, StationFacts};

/// The law math the engine predicts with, for a caller that must compute as
/// the engine does (the law check's measures).
pub use hertzforge_mimo_twr_law_math as law_math;
pub use hertzforge_sdm::law::MimoShape;

#[cfg(test)]
mod tests;
