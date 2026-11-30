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
//! - [`engine`]: the run engine's public surface. Its run functions are not
//!   built in this version and answer [`EngineError::NotBuilt`].
//!
//! The law file world is `wit/control-law/twr-mimo.wit`; its records mirror
//! these types field for field.

pub mod engine;
pub mod law;
pub mod limits;
pub mod play;
pub mod reference;
pub mod setup;

pub use engine::{
    ChannelReadings, ChannelRole, ChannelUse, ColumnAssignment, Conditioning, ControlPrediction,
    DriveLimits, DrivePrediction, EngineError, HoldAnswer, HoldChoice, IdentificationSettings,
    LadderMode, LadderSettings, LawChoice, MimoTwrConfig, MimoTwrEngine, Outcome, Phase,
    PlayReport, Prediction, PredictionSettings, Readings, ReferenceSelection, Repeats, RunState,
    Tolerances, Trip, TripKind,
};
pub use law::{
    check_law_accepts, LawDescriptor, LawError, LawKind, LawManifest, LawRule, LawValue,
    MimoTwrLaw, MimoTwrLawFactory, BUILTIN_LAW_IDS, DEFAULT_LAW_ID,
};
pub use limits::{
    Segmenting, BUILTIN_SAMPLE_CAP, LAW_FILE_SAMPLE_CAP, MAX_CONTROLS, MAX_DRIVES, MAX_LAW_VALUES,
    MAX_LIMITS, MAX_RECORD_LEN,
};
pub use play::{
    check_outputs, drive_len_rule, ControlVerdict, InputRule, LawFault, ModelChange, OutputRule,
    PlayInputs, PlayKind, PlayOutputs, PlayVerdict,
};
pub use reference::{ReferenceColumn, ReferenceError, ReferenceRule, ReferenceSet};
pub use setup::{shape_name, LimitBound, Model, Setup, SetupError, SetupRule, Tolerance};

pub use hertzforge_sdm::law::MimoShape;

#[cfg(test)]
mod tests;
