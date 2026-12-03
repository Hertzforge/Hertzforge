//! The native MIMO TWR law seam: what a law says about itself
//! ([`LawManifest`]), the law ([`MimoTwrLaw`]) and what builds it
//! ([`MimoTwrLawFactory`]).
//!
//! A law is built once per run, after identification, by a factory that holds
//! its parameter values; `seed` gives the first drive and `iterate` every
//! drive after it, between plays, never while one plays. When the setup
//! splits the record, each seed and iterate is one call per segment, in index
//! order, on the same law. A law file of the `twr-mimo` world is adapted to
//! the same traits. The guards (budget, misses, answer checks, ceilings,
//! growth caps, the first-drive bound, the envelope and the limit channels)
//! are the core's and apply to every law.
//!
//! Mirrors `mimo-twr-manifest` of `wit/control-law/twr-mimo.wit`.

use crate::limits::{law_file_frame_samples, LAW_FILE_SAMPLE_CAP};
use crate::play::{LawFault, PlayInputs, PlayOutputs};
use crate::setup::{shape_name, Setup};
use hertzforge_sdm::law::MimoShape;
use serde::{Deserialize, Serialize};
use std::fmt;

pub use hertzforge_shock_common::law_guard::{LawDescriptor, LawValue};

/// The catalog id of the default law, `matrix`: the correction through the
/// model's inverse, line by line.
pub const DEFAULT_LAW_ID: &str = "matrix";

/// The catalog ids of the built-in laws, the default first.
pub const BUILTIN_LAW_IDS: [&str; 5] = ["matrix", "gradient", "paired", "followed", "tempered"];

/// What a law says about itself besides its descriptor.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LawManifest {
    /// The shapes the law accepts: at least one, each at most once.
    pub shapes: Vec<MimoShape>,
    /// Whether the law changes its model as the run goes. Under a segmented
    /// call such a law updates its model per segment or one play late, and is
    /// not required to match its whole-record form.
    pub changes_model: bool,
    /// The longest record the law accepts, frames.
    pub max_record_len: usize,
    /// Whether the law accepts a record split into segments.
    pub segmented: bool,
    /// The keys of the values the law may report.
    pub values: Vec<String>,
}

/// Where a law runs: natively, or as a law file under the law host's memory
/// cap.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LawKind {
    Builtin,
    LawFile,
}

/// The rule a run broke against its law.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LawRule {
    /// The manifest is not usable: no shape, a shape twice, a key twice, or
    /// no record length.
    ManifestInvalid,
    /// The law does not accept the run's shape.
    LawShapeNotAccepted,
    /// The record is longer than the law accepts.
    LawRecordTooLong,
    /// The record is split and the law does not accept a segmented call.
    LawSegmentingNotAccepted,
    /// One law-file call would carry more than [`LAW_FILE_SAMPLE_CAP`]
    /// samples.
    LawFileOverCap,
}

impl LawRule {
    /// The stable name.
    pub fn as_str(self) -> &'static str {
        match self {
            LawRule::ManifestInvalid => "manifest_invalid",
            LawRule::LawShapeNotAccepted => "law_shape_not_accepted",
            LawRule::LawRecordTooLong => "law_record_too_long",
            LawRule::LawSegmentingNotAccepted => "law_segmenting_not_accepted",
            LawRule::LawFileOverCap => "law_file_over_cap",
        }
    }
}

/// Why a run was refused its law.
#[derive(Debug, Clone, PartialEq)]
pub struct LawError {
    pub rule: LawRule,
    pub message: String,
}

impl fmt::Display for LawError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.rule.as_str(), self.message)
    }
}

impl std::error::Error for LawError {}

fn law_err(rule: LawRule, message: impl Into<String>) -> LawError {
    LawError {
        rule,
        message: message.into(),
    }
}

impl LawManifest {
    /// Check the manifest itself.
    pub fn validate(&self) -> Result<(), LawError> {
        let twice = |i: usize| self.shapes[..i].contains(&self.shapes[i]);
        if self.shapes.is_empty() || (0..self.shapes.len()).any(twice) {
            return Err(law_err(
                LawRule::ManifestInvalid,
                "the manifest names no shape, or a shape twice",
            ));
        }
        if (0..self.values.len()).any(|i| self.values[..i].contains(&self.values[i])) {
            return Err(law_err(
                LawRule::ManifestInvalid,
                "the manifest declares a value key twice",
            ));
        }
        if self.max_record_len == 0 {
            return Err(law_err(
                LawRule::ManifestInvalid,
                "the manifest's longest record is 0 frames",
            ));
        }
        Ok(())
    }
}

/// Refuse a run its law, before anything is built: an unusable manifest, a
/// shape the law does not accept, a record longer than it accepts, a split
/// record for a law that needs the whole one, or a law-file call over the
/// per-call cap. The setup is checked on its own by [`Setup::validate`].
pub fn check_law_accepts(
    manifest: &LawManifest,
    setup: &Setup,
    kind: LawKind,
) -> Result<(), LawError> {
    manifest.validate()?;
    if !manifest.shapes.contains(&setup.shape) {
        return Err(law_err(
            LawRule::LawShapeNotAccepted,
            format!(
                "the law accepts {}, not {}",
                manifest
                    .shapes
                    .iter()
                    .map(|s| shape_name(*s))
                    .collect::<Vec<_>>()
                    .join(" and "),
                shape_name(setup.shape)
            ),
        ));
    }
    if setup.record_len > manifest.max_record_len {
        return Err(law_err(
            LawRule::LawRecordTooLong,
            format!(
                "the record is {} frames; the law accepts at most {}",
                setup.record_len, manifest.max_record_len
            ),
        ));
    }
    if setup.segment_count() > 1 && !manifest.segmented {
        return Err(law_err(
            LawRule::LawSegmentingNotAccepted,
            format!(
                "the record is split into {} segments; the law needs the whole record in one call",
                setup.segment_count()
            ),
        ));
    }
    if kind == LawKind::LawFile {
        let per_call = law_file_frame_samples(setup.controls, setup.limits, setup.drives)
            .saturating_mul(setup.call_len());
        if per_call > LAW_FILE_SAMPLE_CAP {
            return Err(law_err(
                LawRule::LawFileOverCap,
                format!(
                    "one call would carry {per_call} samples; a law file is held to \
                     {LAW_FILE_SAMPLE_CAP}"
                ),
            ));
        }
    }
    Ok(())
}

/// A MIMO TWR law. Its state lives in the value and lasts the whole run.
///
/// Each call writes its drive into `out`, which the core has reset and sized
/// (one record per drive of the call's length), with its values and any
/// model report. A law rebases on `inputs.drive_in_force` every call: the
/// drive it asked for is not always the drive that was played.
pub trait MimoTwrLaw {
    /// The law's name, for the log and the report.
    fn name(&self) -> &str;

    /// The first drive, before any play (one call per segment when split).
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault>;

    /// The next drive, after a play was played, measured and judged (one
    /// call per segment when split).
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault>;
}

/// Builds the law for a run. Called once per run, after identification.
pub trait MimoTwrLawFactory: Send + Sync {
    /// Build a law for `setup`, or say why it cannot be built (the run then
    /// ends `law_fault` before anything is driven at test level).
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault>;

    /// The law as the run's records name it.
    fn describe(&self) -> LawDescriptor;

    /// The shapes, record length and segmenting it accepts, whether it
    /// changes its model, and the values it may report.
    fn manifest(&self) -> LawManifest;

    /// Native or a law file: a law file is held to the per-call cap.
    fn kind(&self) -> LawKind;

    /// The deadline the host holds each call of the law to, seconds (one
    /// call per segment when the record is split): a call past it is
    /// stopped and answers nothing. `None` (the default) when the host
    /// holds the law to none, as for a built-in law.
    fn call_deadline_s(&self) -> Option<f64> {
        None
    }
}
