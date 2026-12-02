//! What a run reports, shaped for the run record (design section 8 and the
//! run data rules): every setup item, the identification with its level and
//! its rule, the prediction and any hold with the choice made, every play's
//! readings and law call, the passing drive of each rung and the last drive,
//! every trip and stop with its reason, and the law's id, version,
//! parameters and check. The service writes it; the engine exposes it.

use crate::engine::{HoldAnswer, LevelRule, MimoTwrConfig, Outcome, PlayReport, Prediction, Trip};
use crate::law::{LawDescriptor, LawKind, LawManifest};
use crate::setup::Model;
use crate::shot::StationFacts;
use serde::{Deserialize, Serialize};

/// Where the pipeline lag came from (single-output TWR's sources).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LagSource {
    /// The station's own figures; nothing measured yet.
    Derived,
    /// Measured by cross-correlation on the probe, the run's first record.
    Measured,
    /// The probe gave no correlation peak, so the derived figure stands.
    DerivedNoPeak,
}

/// The identification as it was taken.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct IdentificationRecord {
    /// The rule that set the level, and the setting it was given.
    pub level_rule: LevelRule,
    pub level_db_setting: f64,
    /// The probe's drive, volts rms, every drive.
    pub probe_drive_vrms: f64,
    /// Each control's rms in the probe against its reference's, dB.
    pub probe_control_level_db: Vec<f64>,
    /// The check plays between the probe and the identification, in order:
    /// each at most [`crate::limits::IDENTIFICATION_STEP_DB`] over the one
    /// before.
    #[serde(default)]
    pub steps: Vec<IdentificationStep>,
    /// Each drive's level in the identification, volts rms.
    pub drive_vrms: Vec<f64>,
    /// Each control's rms against its reference's, dB, as measured; and
    /// their mean, the level the model was taken at.
    pub control_level_db: Vec<f64>,
    pub level_db: f64,
    /// The grid, the averages and the overlap.
    pub grid_points: usize,
    pub grid_df_hz: f64,
    pub blocks: usize,
    pub overlap: f64,
    pub coherence_floor: f64,
    /// Each control's share of the band's lines it trusts, percent.
    pub trusted_pct: Vec<f64>,
    /// The frames the probe (and each check play) and the identification
    /// played, and their time at the station's rate with the quiet frames,
    /// seconds.
    pub probe_frames: usize,
    pub frames: usize,
    pub seconds: f64,
    /// The model the law was built with.
    pub model: Model,
}

/// One check play on identification's way up from the probe.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct IdentificationStep {
    /// Each drive's level, volts rms.
    pub drive_vrms: Vec<f64>,
    /// Each control's rms against its reference's, dB, as measured.
    pub control_level_db: Vec<f64>,
}

/// The drive that passed a rung, at full level.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RungDrive {
    pub rung_db: f64,
    pub play_index: u64,
    /// `drives * record_len`, the drive the law gave, at full level.
    pub drive: Vec<f64>,
}

/// The play records the engine holds for its caller at most. A caller takes
/// them between plays ([`crate::run::MimoTwrEngine::take_play_records`]);
/// one not taken before the next play is dropped and counted, so the engine
/// never holds every play.
pub const PLAY_RECORDS_HELD: usize = 1;

/// One play's measured records, for the run folder: what each control and
/// each limit channel measured and what each drive played. A play the watch
/// or the station ended before its record was whole has none (its inputs
/// and drives are in the station's own streams up to the end).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlayRecord {
    /// The play's index, from 1, as in its [`crate::engine::PlayReport`].
    pub play_index: u64,
    pub kind: crate::play::PlayKind,
    /// The rung it played at, dB.
    pub rung_db: f64,
    /// The rate, Hz, and the frames of each record.
    pub fs_hz: f64,
    pub record_len: usize,
    /// The pipeline lag the records were aligned by, frames.
    pub lag_frames: usize,
    /// The control channels' ids and their responses, `controls *
    /// record_len`, aligned to the reference, as measured at the rung, in
    /// the channels' units.
    pub control_ids: Vec<String>,
    pub controls: Vec<f64>,
    /// The limit channels' ids and their responses, `limits * record_len`,
    /// aligned as the controls, as measured.
    pub limit_ids: Vec<String>,
    pub limits: Vec<f64>,
    /// The drives' ids and the drives as played at the rung, `drives *
    /// record_len`, volts.
    pub drive_ids: Vec<String>,
    pub drives: Vec<f64>,
}

/// How the run ended.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RunEnd {
    pub outcome: Outcome,
    /// A stable reason: `completed`, `operator`, the trip's kind, `law_fault`,
    /// `not_converged`, `station`.
    pub reason: String,
    pub detail: String,
    pub trip: Option<Trip>,
}

/// The law as the run used it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LawRecord {
    pub descriptor: LawDescriptor,
    pub kind: LawKind,
    pub manifest: LawManifest,
    /// The law check's record, when the caller gives one.
    pub check: Option<serde_json::Value>,
}

/// Everything the run record needs.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RunRecord {
    pub config: MimoTwrConfig,
    pub reference_sha256: String,
    /// The record as played: its length, its section, the rate.
    pub record_len: usize,
    pub section_start: usize,
    pub section_len: usize,
    pub fs_hz: f64,
    /// The band the law corrects in, Hz.
    pub band_hz: [f64; 2],
    pub station: Option<StationFacts>,
    pub quiet_frames: usize,
    pub lag_frames: usize,
    pub lag_source: LagSource,
    pub identification: Option<IdentificationRecord>,
    pub prediction: Option<Prediction>,
    pub hold_answers: Vec<HoldAnswer>,
    pub plays: Vec<PlayReport>,
    pub rung_drives: Vec<RungDrive>,
    /// The last drive played, at full level.
    pub last_drive: Option<Vec<f64>>,
    /// A run that ends at full level without a pass: its best play there
    /// (the worst control's error least) and that play's drive, at full
    /// level, kept for a later run.
    #[serde(default)]
    pub best_full_level: Option<RungDrive>,
    pub trips: Vec<Trip>,
    pub end: Option<RunEnd>,
    pub law: Option<LawRecord>,
    /// What the law check changed in the run, when it changed anything.
    #[serde(default)]
    pub check_perturbation: Option<crate::engine::CheckPerturbation>,
    /// Each play the unseen drive's stop refused, with its reading, the
    /// choices offered and the answer (none on the automatic ladder, which
    /// ends the run safe).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub unseen_holds: Vec<crate::engine::UnseenHold>,
}
