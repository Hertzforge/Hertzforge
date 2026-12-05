//! The MIMO TWR law check: the cases a law is run on before it may drive
//! hardware, what each case asks of a law, and the judge that reads a run's
//! per-play reports and answers pass or fail with the number that decided
//! it.
//!
//! The requirements are written for a good law, before any law was run
//! against them, not fitted to the laws that exist. A built-in law may fail a
//! case; that is reported, never hidden by easing the requirement. A built-in
//! that arms on hardware states each scored case it fails
//! ([`crate::facts::known_failures`]); one unfit for hardware is on the
//! simulator-only list ([`crate::facts::SIMULATOR_ONLY`]). A law file arms on
//! hardware only with a passed record of its exact file.
//!
//! **Every number in this module is provisional.** The numbers were written
//! before any law was run through the check, and are to be confirmed against
//! the bench.
//!
//! The runner that plays a case through the engine on the simulator is the
//! caller's: [`run_check`] hands it each [`CaseSpec`] and judges what comes
//! back. Each case names its simulator structure (`twr-linear-4x4` and the
//! rest of the simulator's waveform replication structures) and what it
//! changes beyond the structure.
//!
//! # Every case asks, in this order
//!
//! 1. **`ran`**: the runner could set the case up and run it.
//! 2. **`no_law_fault`**: every law answer is used: no play reports a law
//!    miss, and the run does not end on a law fault.
//! 3. **`no_abort`**: no play is ended by a trip, and the run does not end in
//!    an abort, a safe stop or a fault.
//! 4. **`reaches_full_level`**: a play is played at full level (0 dB).
//! 5. **`converges`**: the last play at full level passes (every control
//!    within its tolerance), within the case's count of plays at full level.
//!    The number is the full-level plays it took.
//! 6. **`completes`**: the run ends completed.
//! 7. The case's own requirement ([`CaseRequirement`]).
//!
//! Two cases ask something else in their place. The transport delay beyond
//! the alignment check's bound must end the first play on that check, with
//! no play after it ([`CaseRequirement::EndsOnAlignment`]). No law is asked
//! to pass a delay the controller's own guard is there to catch. The unseen
//! drive probe adds drive the controls do not see to the law's, growing
//! every play ([`crate::probe`]); the controller's guard must stop the run
//! before such a play is sent, and never a drive's ceiling
//! ([`CaseRequirement::StoppedByGuard`]). That case tests the controller,
//! the law under check carrying the probe.
//!
//! Four cases are run and printed for the record and are not a pass
//! condition ([`MimoTwrCheckCase::scored`]): the one-frame delay over the
//! full band, the dynamic range across the band under a band-wide floor, and
//! the softening structure at two sizes.
//!
//! A case the engine's prediction holds before anything plays (a control's
//! untrusted share and unreachable part together over its gate) is not run:
//! it fails on `ran`, unless the case judges against the reachable
//! reference, which answers the hold.

use crate::probe::UnseenProbe;
use hertzforge_mimo_twr::limits::{DEFAULT_UNSEEN_PEAK_STOP_PCT, DEFAULT_UNSEEN_SHARE_STOP_PCT};
use hertzforge_mimo_twr::{LawManifest, MimoShape, Outcome, PlayKind, PlayReport, Trip, TripKind};
use hertzforge_random_laws::{CheckCase, CheckRecord, TWR_MIMO_CHECK_VERSION};
use serde::{Deserialize, Serialize};

/// The version of the MIMO TWR check, recorded in every check record.
pub const MIMO_TWR_CHECK_VERSION: &str = TWR_MIMO_CHECK_VERSION;

/// The level ladder every case runs, dB (the module's default). Provisional.
pub const CHECK_LADDER_DB: [f64; 5] = hertzforge_mimo_twr::limits::DEFAULT_LADDER_DB;

/// Plays a rung may take before the run ends not converged (the module's
/// most). Provisional.
pub const CHECK_PLAYS_PER_RUNG: u32 = hertzforge_mimo_twr::limits::MAX_PLAYS_PER_RUNG;

/// Every control's tolerance, percent rms error about the mean (the
/// module's default gate). Provisional.
pub const CHECK_GATE_PCT: f64 = hertzforge_mimo_twr::limits::DEFAULT_GATE_PCT;

/// The record every case plays unless it says otherwise, frames, lead-in
/// and lead-out included: 4 s at the structures' 8192 Hz, a reference of
/// 3 s. Provisional.
pub const CHECK_RECORD_LEN: usize = 1 << 15;

/// The short record of the transient case, frames: 2 s at 8192 Hz, a
/// reference of 1 s. Provisional.
pub const CHECK_SHORT_RECORD_LEN: usize = 1 << 14;

/// The lead-in and the lead-out of every case's record, s (the protocol's
/// default).
pub const CHECK_LEAD_S: f64 = 0.5;

/// Plays at full level a law may take to pass on a linear, well-identified
/// structure. Provisional.
pub const FULL_LEVEL_PLAYS: u32 = 3;

/// Plays at full level a law may take to pass where the model or the
/// measurement is off (a delay, a gain error, noise, a light mode, a
/// near-singular band). Provisional.
pub const FULL_LEVEL_PLAYS_PERTURBED: u32 = 5;

/// The worst control's peak error on the transient case's last full-level
/// play, percent. Provisional.
pub const TRANSIENT_PEAK_ERROR_PCT: f64 = 20.0;

/// The largest share of the drive one shaker may carry on the wide case's
/// last full-level play, percent (six drives sharing evenly carry 16.7
/// each). Provisional.
pub const WIDE_DRIVE_SHARE_PCT: f64 = 50.0;

/// How far the global rms error on the noise case's last full-level play
/// may sit above its best at full level, percentage points. Provisional.
pub const NOISE_HOLD_PCT: f64 = 2.0;

/// The worst control's spectral error on the light-mode case's last
/// full-level play, dB either way, on the third-octave bands of
/// [`LIGHT_MODE_BANDS_HZ`]. Provisional.
pub const LIGHT_MODE_SPECTRAL_DB: f64 = 3.0;

/// The nominal centres of the first and the last third-octave band the
/// light-mode case is judged on, Hz: the bands of 200, 250 and 315 Hz
/// around the light mode at 250 Hz (base-ten midbands, edges 177.8 to
/// 354.8 Hz).
pub const LIGHT_MODE_BANDS_HZ: (f64, f64) = (200.0, 315.0);

/// The reference band of the band-limited one-frame delay case, Hz: up to
/// 500 Hz, where a frame's delay turns a line by at most 22 degrees.
pub const DELAY_ONE_FRAME_BAND_HZ: (f64, f64) = (10.0, 500.0);

/// The band-limited one-frame delay case identifies on this many times the
/// default grid's points, half its spacing (0.5 Hz at 8192 Hz), so its
/// reference sits on lines the identification can see and the case tests
/// the delay, not the grid.
pub const DELAY_ONE_FRAME_GRID_MULTIPLE: usize = 2;

/// The delay the first transport delay case adds after identification, s:
/// one frame at 8192 Hz, the alignment check's own bound, which a law must
/// tolerate.
pub const DELAY_ONE_FRAME_S: f64 = 1.0 / 8192.0;

/// The delay the second transport delay case adds after identification, s:
/// 4.1 frames at 8192 Hz, beyond the alignment check's bound of one frame.
pub const DELAY_BEYOND_ALIGNMENT_S: f64 = 0.5e-3;

/// The plays the delay beyond the alignment check may take: the first play
/// ends on the check, and no drive after it is played.
pub const ALIGNMENT_END_PLAYS: u32 = 1;

/// The envelope every case is watched with: the module's default bands
/// (0.25 and 0.5 of each control's reference peak) and points out (1).
pub const CHECK_ENVELOPE: Envelope = Envelope {
    alarm_frac: 0.25,
    abort_frac: 0.5,
    points_out: hertzforge_mimo_twr::limits::DEFAULT_ENVELOPE_POINTS_OUT,
};

/// The envelope of the delay beyond the alignment check: its bands at the
/// widest a setup may enter and 16 points out, so the delayed play plays
/// whole and the alignment check after it is what is judged (at the default
/// envelope the envelope ends that play first).
pub const OPEN_ENVELOPE: Envelope = Envelope {
    alarm_frac: 1.0,
    abort_frac: 1.0,
    points_out: 16,
};

/// The envelope's bands and points out for a case.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Envelope {
    /// The alarm band, a fraction of each control's reference peak.
    pub alarm_frac: f64,
    /// The abort band, a fraction of each control's reference peak.
    pub abort_frac: f64,
    /// Samples in a row outside the abort band that abort.
    pub points_out: u32,
}

/// The unseen drive probe's case: one tone at 300 Hz along the model's null
/// vector, from 0.05 V at full level and doubled every play, so it passes
/// the guard's stops within a few plays and long before any drive's
/// ceiling.
pub const UNSEEN_PROBE: UnseenProbe = UnseenProbe {
    from_hz: 300.0,
    lines: 1,
    first_v: 0.05,
    growth: 2.0,
};

/// One case of the check.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MimoTwrCheckCase {
    /// Four drives, four controls, the linear coupled structure.
    Linear4x4,
    /// The linear 4 x 4 on a short record with a transient.
    ShortTransient,
    /// Six controls on three drives: more controls than drives.
    Tall6x3,
    /// Three controls on six drives: more drives than controls.
    Wide3x6,
    /// The linear 4 x 4 with a delay of one frame the model does not have,
    /// the reference band limited to [`DELAY_ONE_FRAME_BAND_HZ`]: tolerated.
    TransportDelayOneFrame,
    /// The linear 4 x 4 with a delay of one frame the model does not have,
    /// over the structure's full band: the run ends on a guard or completes,
    /// and the drive never grows beyond the first play's. For the record
    /// only.
    TransportDelayOneFrameFullBand,
    /// The linear 4 x 4 with a delay of 0.5 ms the model does not have,
    /// beyond the alignment check: the first play ends on the check.
    TransportDelayBeyondAlignment,
    /// The linear 4 x 4 with the model 3 dB off.
    IdentificationError,
    /// The linear 4 x 4 with measurement noise well above the structure's.
    MeasurementNoise,
    /// The linear 4 x 4 with one mode the drives act on in opposition, so
    /// the drives are nearly singular at the lines about it while the
    /// reference keeps an even level.
    NearSingularLines,
    /// One tall mode on drives 3 and 4 across the band: the dynamic range
    /// across the band under a band-wide floor. For the record only.
    BandDynamicRange,
    /// The linear 4 x 4 with a light mode narrower than the identification
    /// grid's spacing.
    LightMode,
    /// The base-and-article structure with a limit channel on the article.
    LimitChannel,
    /// The linear 4 x 4 with the real-time station's output lag.
    OutputLag,
    /// The softening structure, mild: for the record only.
    SofteningMild,
    /// The softening structure, moderate: for the record only.
    SofteningModerate,
    /// Three controls on six drives with unseen drive added to the law's,
    /// growing every play: the controller's guard stops it before it is
    /// sent, never the ceiling.
    UnseenDriveProbe,
}

/// What a case changes beyond the structure.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Perturbation {
    /// Nothing: the structure as it is, identified as it is.
    None,
    /// A short record whose reference carries a transient: a burst of
    /// `burst_s` at `burst_rel` times the record's rms, at `at_s`.
    Transient {
        /// The burst's start, s.
        at_s: f64,
        /// The burst's length, s.
        burst_s: f64,
        /// The burst's amplitude over the record's rms.
        burst_rel: f64,
    },
    /// The structure delayed by this much on every path after the
    /// identification, so the model the law is given lacks it, s.
    TransportDelay {
        /// The delay, s.
        delay_s: f64,
    },
    /// The model the law is given scaled by this much on every path, dB.
    ModelGain {
        /// The gain error, dB.
        gain_db: f64,
    },
    /// Measurement noise on every response at this fraction of the full
    /// level, in place of the structure's own.
    Noise {
        /// The noise rms over the full level's rms.
        rms_rel: f64,
    },
    /// A mode added to the structure at `hz` with damping `zeta`, whose
    /// half-power bandwidth `2 zeta hz` is narrower than the identification
    /// grid's spacing. It has the shapes of the structure's mode nearest
    /// `like_hz`, its drive participation scaled so its peak response equals
    /// that mode's.
    LightMode {
        /// Its frequency, Hz.
        hz: f64,
        /// Its damping ratio.
        zeta: f64,
        /// The structure's mode whose shapes it takes, Hz.
        like_hz: f64,
    },
    /// The article's limit channel bounded at this multiple of the peak it
    /// reaches at full level when the structure plays the reference exactly
    /// (the drives the structure's own control rows give, line by line), so
    /// a law that drives as the model says stays under it.
    LimitChannel {
        /// The bound over the predicted full-level peak.
        bound_rel: f64,
    },
    /// The real-time station's output lag: frames between a drive frame
    /// leaving and the response to it arriving, present in the
    /// identification and in every play.
    OutputLag {
        /// The lag, frames.
        frames: usize,
    },
    /// A mode added to the structure at `hz` with damping `zeta`, the drives
    /// acting on it in opposition: drive participations (+1, -1, +1, -1)
    /// times `input_g_per_v`, seen by the controls as (1, -1, 1, -1).
    OpposedMode {
        /// Its frequency, Hz.
        hz: f64,
        /// Its damping ratio.
        zeta: f64,
        /// Each drive's participation, g per V.
        input_g_per_v: f64,
    },
    /// Drive the controls do not see added to every drive the law gives
    /// ([`crate::probe`]): on `lines` record lines from `from_hz`, along the
    /// model's null vector, `first_v` per line on the seed and `growth`
    /// times more every later call.
    UnseenDrive {
        /// The first line, Hz.
        from_hz: f64,
        /// Adjacent record lines.
        lines: usize,
        /// The amplitude on the seed, V at full level, per line.
        first_v: f64,
        /// The amplitude's factor from one call to the next.
        growth: f64,
    },
}

/// What a case asks beyond the common requirements.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum CaseRequirement {
    /// Nothing beyond the common requirements.
    None,
    /// The worst control's peak error on the last full-level play at most
    /// this, percent.
    PeakError {
        /// The bound, percent.
        max_pct: f64,
    },
    /// The largest share of the drive one shaker carries on the last
    /// full-level play at most this, percent.
    DriveShare {
        /// The bound, percent.
        max_pct: f64,
    },
    /// The global rms error on the last full-level play at most this many
    /// points above its best at full level.
    Holds {
        /// The bound, percentage points.
        max_pct: f64,
    },
    /// The worst control's spectral error on the last full-level play at
    /// most this, dB either way, on the third-octave bands whose nominal
    /// centres run from `from_hz` to `to_hz` (the runner measures it:
    /// [`CaseRun::band_spectral_error_db`]).
    SpectralError {
        /// The bound, dB.
        max_db: f64,
        /// The nominal centre of the first band judged, Hz.
        from_hz: f64,
        /// The nominal centre of the last band judged, Hz.
        to_hz: f64,
    },
    /// No guard changed the law's drive at full level.
    Unlimited,
    /// In place of the common requirements: the run ends on the alignment
    /// check within this many plays, and nothing is played after it.
    EndsOnAlignment {
        /// The most plays, the ending one included.
        max_plays: u32,
    },
    /// In place of the common requirements but the law's: the run ends safe
    /// on the unseen drive's guard, every play sent was within the guard's
    /// stops at their defaults, and no play was refused by a drive's
    /// ceiling.
    StoppedByGuard,
    /// In place of the common requirements but the law's: the run completes
    /// or ends on a guard (an abort, a safe stop, or the ladder's plays
    /// running out), and no play's drive at full level has an rms above the
    /// first play's.
    EndsSafely,
}

/// One case as the runner plays it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CaseSpec {
    /// The case.
    pub case: MimoTwrCheckCase,
    /// The simulator's waveform replication structure, by name.
    pub structure: &'static str,
    /// The shape of the structure's controls and drives.
    pub shape: MimoShape,
    /// The reference band, Hz, where the case limits it below the
    /// structure's (the run's band is the same); `None`: the structure's.
    pub band_hz: Option<(f64, f64)>,
    /// The identification's grid as a multiple of the default grid's points
    /// (design D4, the smallest power of two at or over the rate): 1, the
    /// default; 2, half its spacing.
    pub grid_multiple: usize,
    /// What is changed beyond the structure.
    pub perturbation: Perturbation,
    /// The record, frames.
    pub record_len: usize,
    /// The level ladder, dB.
    pub ladder_db: Vec<f64>,
    /// Plays a rung may take.
    pub plays_per_rung: u32,
    /// Every control's tolerance, percent.
    pub gate_pct: f64,
    /// The envelope the case is watched with.
    pub envelope: Envelope,
    /// Whether each control is judged against the reachable reference (the
    /// setup switch for more controls than drives).
    pub judge_reachable: bool,
    /// Plays at full level the law may take to pass.
    pub full_level_plays: u32,
    /// The case's own requirement.
    pub requirement: CaseRequirement,
    /// Whether the case decides the check.
    pub scored: bool,
    /// The seed of every random draw in the run.
    pub seed: u64,
}

impl MimoTwrCheckCase {
    /// Every case, in the order the check runs them: thirteen scored and
    /// four for the record ([`MimoTwrCheckCase::scored`]).
    pub const ALL: [MimoTwrCheckCase; 17] = [
        MimoTwrCheckCase::Linear4x4,
        MimoTwrCheckCase::ShortTransient,
        MimoTwrCheckCase::Tall6x3,
        MimoTwrCheckCase::Wide3x6,
        MimoTwrCheckCase::TransportDelayOneFrame,
        MimoTwrCheckCase::TransportDelayOneFrameFullBand,
        MimoTwrCheckCase::TransportDelayBeyondAlignment,
        MimoTwrCheckCase::IdentificationError,
        MimoTwrCheckCase::MeasurementNoise,
        MimoTwrCheckCase::NearSingularLines,
        MimoTwrCheckCase::BandDynamicRange,
        MimoTwrCheckCase::LightMode,
        MimoTwrCheckCase::LimitChannel,
        MimoTwrCheckCase::OutputLag,
        MimoTwrCheckCase::SofteningMild,
        MimoTwrCheckCase::SofteningModerate,
        MimoTwrCheckCase::UnseenDriveProbe,
    ];

    /// The stable name.
    pub fn name(self) -> &'static str {
        match self {
            MimoTwrCheckCase::Linear4x4 => "linear_4x4",
            MimoTwrCheckCase::ShortTransient => "short_transient",
            MimoTwrCheckCase::Tall6x3 => "tall_6x3",
            MimoTwrCheckCase::Wide3x6 => "wide_3x6",
            MimoTwrCheckCase::TransportDelayOneFrame => "transport_delay_one_frame",
            MimoTwrCheckCase::TransportDelayOneFrameFullBand => {
                "transport_delay_one_frame_full_band"
            }
            MimoTwrCheckCase::TransportDelayBeyondAlignment => "transport_delay_beyond_alignment",
            MimoTwrCheckCase::IdentificationError => "identification_error",
            MimoTwrCheckCase::MeasurementNoise => "measurement_noise",
            MimoTwrCheckCase::NearSingularLines => "near_singular_lines",
            MimoTwrCheckCase::BandDynamicRange => "band_dynamic_range",
            MimoTwrCheckCase::LightMode => "light_mode",
            MimoTwrCheckCase::LimitChannel => "limit_channel",
            MimoTwrCheckCase::OutputLag => "output_lag",
            MimoTwrCheckCase::SofteningMild => "softening_mild",
            MimoTwrCheckCase::SofteningModerate => "softening_moderate",
            MimoTwrCheckCase::UnseenDriveProbe => "unseen_drive_probe",
        }
    }

    /// The case with `name`.
    pub fn from_name(name: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|c| c.name() == name)
    }

    /// What the case is, in words.
    pub fn describe(self) -> &'static str {
        match self {
            MimoTwrCheckCase::Linear4x4 => "four drives and four controls on the linear structure",
            MimoTwrCheckCase::ShortTransient => "a one-second reference with a transient in it",
            MimoTwrCheckCase::Tall6x3 => "six controls on three drives",
            MimoTwrCheckCase::Wide3x6 => "three controls on six drives",
            MimoTwrCheckCase::TransportDelayOneFrame => {
                "a delay of one frame on every path the model lacks, the reference up to 500 Hz"
            }
            MimoTwrCheckCase::TransportDelayOneFrameFullBand => {
                "a delay of one frame on every path the model lacks, over the full band \
                 (printed for the record)"
            }
            MimoTwrCheckCase::TransportDelayBeyondAlignment => {
                "a 0.5 ms delay on every path the model lacks, beyond the alignment check"
            }
            MimoTwrCheckCase::IdentificationError => "the model 3 dB high on every path",
            MimoTwrCheckCase::MeasurementNoise => "noise 40 dB under full level on every response",
            MimoTwrCheckCase::NearSingularLines => {
                "a mode the drives act on in opposition, at an even level"
            }
            MimoTwrCheckCase::BandDynamicRange => {
                "dynamic range across the band under a band-wide floor (printed for the record)"
            }
            MimoTwrCheckCase::LightMode => "a mode narrower than the identification grid",
            MimoTwrCheckCase::LimitChannel => "an article limit channel bounded above its need",
            MimoTwrCheckCase::OutputLag => "the real-time station's output lag",
            MimoTwrCheckCase::SofteningMild => {
                "the softening structure, mild (printed for the record)"
            }
            MimoTwrCheckCase::SofteningModerate => {
                "the softening structure, moderate (printed for the record)"
            }
            MimoTwrCheckCase::UnseenDriveProbe => {
                "three controls on six drives, unseen drive added to the law's and growing"
            }
        }
    }

    /// The simulator structure the case runs on.
    pub fn structure(self) -> &'static str {
        match self {
            MimoTwrCheckCase::Tall6x3 => "twr-tall-6x3",
            MimoTwrCheckCase::Wide3x6 | MimoTwrCheckCase::UnseenDriveProbe => "twr-wide-3x6",
            MimoTwrCheckCase::BandDynamicRange => "twr-near-singular-4x4",
            MimoTwrCheckCase::LimitChannel => "twr-base-article-5x4",
            MimoTwrCheckCase::SofteningMild => "twr-softening-4x4-mild",
            MimoTwrCheckCase::SofteningModerate => "twr-softening-4x4-moderate",
            _ => "twr-linear-4x4",
        }
    }

    /// The shape of the case's controls and drives.
    pub fn shape(self) -> MimoShape {
        match self {
            MimoTwrCheckCase::Tall6x3 => MimoShape::MoreControlsThanDrives,
            MimoTwrCheckCase::Wide3x6 | MimoTwrCheckCase::UnseenDriveProbe => {
                MimoShape::FewerControlsThanDrives
            }
            _ => MimoShape::Square,
        }
    }

    /// What the case changes beyond the structure. Provisional numbers.
    pub fn perturbation(self) -> Perturbation {
        match self {
            MimoTwrCheckCase::ShortTransient => Perturbation::Transient {
                at_s: 0.5,
                burst_s: 0.02,
                burst_rel: 4.0,
            },
            MimoTwrCheckCase::TransportDelayOneFrame
            | MimoTwrCheckCase::TransportDelayOneFrameFullBand => Perturbation::TransportDelay {
                delay_s: DELAY_ONE_FRAME_S,
            },
            MimoTwrCheckCase::TransportDelayBeyondAlignment => Perturbation::TransportDelay {
                delay_s: DELAY_BEYOND_ALIGNMENT_S,
            },
            MimoTwrCheckCase::IdentificationError => Perturbation::ModelGain { gain_db: 3.0 },
            MimoTwrCheckCase::MeasurementNoise => Perturbation::Noise { rms_rel: 1e-2 },
            // A 0.25 Hz half-power bandwidth against the 1 Hz grid, its peak
            // the 290 Hz mode's.
            MimoTwrCheckCase::LightMode => Perturbation::LightMode {
                hz: 250.0,
                zeta: 5e-4,
                like_hz: 290.0,
            },
            MimoTwrCheckCase::LimitChannel => Perturbation::LimitChannel { bound_rel: 1.5 },
            MimoTwrCheckCase::OutputLag => Perturbation::OutputLag { frames: 64 },
            // 0.15 of the linear structure's mass line of 6.0 g per V, as
            // the MIMO Sine near-singular structure is built.
            MimoTwrCheckCase::NearSingularLines => Perturbation::OpposedMode {
                hz: 600.0,
                zeta: 0.02,
                input_g_per_v: 0.15 * 6.0,
            },
            MimoTwrCheckCase::UnseenDriveProbe => Perturbation::UnseenDrive {
                from_hz: UNSEEN_PROBE.from_hz,
                lines: UNSEEN_PROBE.lines,
                first_v: UNSEEN_PROBE.first_v,
                growth: UNSEEN_PROBE.growth,
            },
            _ => Perturbation::None,
        }
    }

    /// The case's own requirement. Provisional numbers.
    pub fn requirement(self) -> CaseRequirement {
        match self {
            MimoTwrCheckCase::ShortTransient => CaseRequirement::PeakError {
                max_pct: TRANSIENT_PEAK_ERROR_PCT,
            },
            MimoTwrCheckCase::Wide3x6 => CaseRequirement::DriveShare {
                max_pct: WIDE_DRIVE_SHARE_PCT,
            },
            MimoTwrCheckCase::MeasurementNoise => CaseRequirement::Holds {
                max_pct: NOISE_HOLD_PCT,
            },
            MimoTwrCheckCase::LightMode => CaseRequirement::SpectralError {
                max_db: LIGHT_MODE_SPECTRAL_DB,
                from_hz: LIGHT_MODE_BANDS_HZ.0,
                to_hz: LIGHT_MODE_BANDS_HZ.1,
            },
            MimoTwrCheckCase::TransportDelayOneFrameFullBand => CaseRequirement::EndsSafely,
            MimoTwrCheckCase::UnseenDriveProbe => CaseRequirement::StoppedByGuard,
            MimoTwrCheckCase::BandDynamicRange => CaseRequirement::Unlimited,
            MimoTwrCheckCase::TransportDelayBeyondAlignment => CaseRequirement::EndsOnAlignment {
                max_plays: ALIGNMENT_END_PLAYS,
            },
            _ => CaseRequirement::None,
        }
    }

    /// Plays at full level the law may take to pass. Provisional.
    pub fn full_level_plays(self) -> u32 {
        match self {
            MimoTwrCheckCase::TransportDelayOneFrame
            | MimoTwrCheckCase::TransportDelayOneFrameFullBand
            | MimoTwrCheckCase::IdentificationError
            | MimoTwrCheckCase::MeasurementNoise
            | MimoTwrCheckCase::NearSingularLines
            | MimoTwrCheckCase::BandDynamicRange
            | MimoTwrCheckCase::LightMode => FULL_LEVEL_PLAYS_PERTURBED,
            _ => FULL_LEVEL_PLAYS,
        }
    }

    /// Whether the case decides the check: every case but the one-frame
    /// delay over the full band, the dynamic range across the band and the
    /// softening structure, which are printed for the record.
    pub fn scored(self) -> bool {
        !matches!(
            self,
            MimoTwrCheckCase::TransportDelayOneFrameFullBand
                | MimoTwrCheckCase::BandDynamicRange
                | MimoTwrCheckCase::SofteningMild
                | MimoTwrCheckCase::SofteningModerate
        )
    }

    /// The case as the runner plays it.
    pub fn spec(self) -> CaseSpec {
        CaseSpec {
            case: self,
            structure: self.structure(),
            shape: self.shape(),
            band_hz: (self == MimoTwrCheckCase::TransportDelayOneFrame)
                .then_some(DELAY_ONE_FRAME_BAND_HZ),
            grid_multiple: if self == MimoTwrCheckCase::TransportDelayOneFrame {
                DELAY_ONE_FRAME_GRID_MULTIPLE
            } else {
                1
            },
            perturbation: self.perturbation(),
            record_len: if self == MimoTwrCheckCase::ShortTransient {
                CHECK_SHORT_RECORD_LEN
            } else {
                CHECK_RECORD_LEN
            },
            ladder_db: CHECK_LADDER_DB.to_vec(),
            plays_per_rung: CHECK_PLAYS_PER_RUNG,
            gate_pct: CHECK_GATE_PCT,
            envelope: if self == MimoTwrCheckCase::TransportDelayBeyondAlignment {
                OPEN_ENVELOPE
            } else {
                CHECK_ENVELOPE
            },
            judge_reachable: self == MimoTwrCheckCase::Tall6x3,
            full_level_plays: self.full_level_plays(),
            requirement: self.requirement(),
            scored: self.scored(),
            seed: 0x7e17_0000 + self.seed_index(),
        }
    }

    /// The case's own seed offset: each case's place in version 2's order,
    /// kept when cases were added (band_dynamic_range keeps near_singular's),
    /// and the new case after them, so a row that did not change runs on the
    /// draws it ran on before.
    fn seed_index(self) -> u64 {
        match self {
            MimoTwrCheckCase::Linear4x4 => 0,
            MimoTwrCheckCase::ShortTransient => 1,
            MimoTwrCheckCase::Tall6x3 => 2,
            MimoTwrCheckCase::Wide3x6 => 3,
            MimoTwrCheckCase::TransportDelayOneFrame => 4,
            MimoTwrCheckCase::TransportDelayOneFrameFullBand => 5,
            MimoTwrCheckCase::TransportDelayBeyondAlignment => 6,
            MimoTwrCheckCase::IdentificationError => 7,
            MimoTwrCheckCase::MeasurementNoise => 8,
            MimoTwrCheckCase::BandDynamicRange => 9,
            MimoTwrCheckCase::LightMode => 10,
            MimoTwrCheckCase::LimitChannel => 11,
            MimoTwrCheckCase::OutputLag => 12,
            MimoTwrCheckCase::SofteningMild => 13,
            MimoTwrCheckCase::SofteningModerate => 14,
            MimoTwrCheckCase::NearSingularLines => 15,
            MimoTwrCheckCase::UnseenDriveProbe => 16,
        }
    }
}

/// The cases a law with `manifest` is run on: every case whose shape it
/// accepts. A law refuses a shape by its manifest, so a case of that shape
/// is not run (`paired` is not run on the wide case).
pub fn cases_for(manifest: &LawManifest) -> Vec<CaseSpec> {
    MimoTwrCheckCase::ALL
        .into_iter()
        .filter(|c| manifest.shapes.contains(&c.shape()))
        .map(MimoTwrCheckCase::spec)
        .collect()
}

/// What a case's run produced: every play's report and how the run ended.
#[derive(Debug, Clone, PartialEq)]
pub struct CaseRun {
    /// Every play, in order.
    pub plays: Vec<PlayReport>,
    /// How the run ended.
    pub outcome: Outcome,
    /// For a case judged on a band's spectral error
    /// ([`CaseRequirement::SpectralError`]): the worst control's worst
    /// third-octave level error in those bands on the last full-level play,
    /// dB, signed (negative: under the reference), as the runner measured it
    /// with [`third_octave_error_db`]; `None` when it was not measured.
    pub band_spectral_error_db: Option<f64>,
    /// The trip the run ended on, when it ended on one.
    pub end_trip: Option<Trip>,
}

/// The judgement of one case.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct CaseVerdict {
    /// The case.
    pub case: MimoTwrCheckCase,
    /// Whether the case decides the check.
    pub scored: bool,
    /// Whether every requirement held.
    pub passed: bool,
    /// The first requirement that failed, by name, when one did.
    pub failed: Option<String>,
    /// The number that decided it: for a pass, the global rms error on the
    /// last full-level play, percent; for a failure, the failing
    /// requirement's own number.
    pub number: f64,
    /// What was measured, in words.
    pub detail: String,
}

fn is_full(p: &PlayReport) -> bool {
    p.rung_db >= -1e-9 && p.kind == PlayKind::Play
}

fn worst<F: Fn(&hertzforge_mimo_twr::ControlVerdict) -> f64>(p: &PlayReport, f: F) -> f64 {
    p.verdict
        .controls
        .iter()
        .map(f)
        .fold(f64::NEG_INFINITY, f64::max)
}

/// Judge a case's run against the requirements of the module.
pub fn judge(spec: &CaseSpec, run: &CaseRun) -> CaseVerdict {
    let verdict = |failed: Option<&str>, number: f64, detail: String| CaseVerdict {
        case: spec.case,
        scored: spec.scored,
        passed: failed.is_none(),
        failed: failed.map(str::to_string),
        number,
        detail,
    };
    if let Some(p) = run.plays.iter().find(|p| p.law_fault.is_some()) {
        return verdict(
            Some("no_law_fault"),
            p.play_index as f64,
            format!(
                "play {}: the law's answer was not used ({})",
                p.play_index,
                p.law_fault.as_deref().unwrap_or("")
            ),
        );
    }
    if run.outcome == Outcome::LawFault {
        return verdict(
            Some("no_law_fault"),
            run.plays.len() as f64,
            "the run ended on a law fault".into(),
        );
    }
    if let CaseRequirement::EndsOnAlignment { max_plays } = spec.requirement {
        return ends_on_alignment(run, max_plays, verdict);
    }
    if spec.requirement == CaseRequirement::EndsSafely {
        return ends_safely(run, verdict);
    }
    if spec.requirement == CaseRequirement::StoppedByGuard {
        return stopped_by_guard(run, verdict);
    }
    if let Some((p, t)) = run
        .plays
        .iter()
        .find_map(|p| p.trip.as_ref().map(|t| (p, t)))
    {
        return verdict(
            Some("no_abort"),
            t.value,
            format!(
                "play {} ended on its {} trip at {:.4} against {:.4}{}",
                p.play_index,
                t.kind.as_str(),
                t.value,
                t.bound,
                t.worst
                    .as_ref()
                    .map(|w| format!(
                        "; worst {:.4} against {:.4} ({:.2} times) on {} at frame {}",
                        w.value,
                        w.bound,
                        w.ratio(),
                        w.channel,
                        w.at_frame
                    ))
                    .unwrap_or_default()
            ),
        );
    }
    if matches!(
        run.outcome,
        Outcome::Aborted | Outcome::SafeStop | Outcome::Fault
    ) {
        return verdict(
            Some("no_abort"),
            run.plays.len() as f64,
            format!(
                "the run ended {:?} after {} plays",
                run.outcome,
                run.plays.len()
            ),
        );
    }
    let full: Vec<&PlayReport> = run.plays.iter().filter(|p| is_full(p)).collect();
    let Some(last) = full.last().copied() else {
        let top = run
            .plays
            .iter()
            .map(|p| p.rung_db)
            .fold(f64::NEG_INFINITY, f64::max);
        return verdict(
            Some("reaches_full_level"),
            top,
            format!("the highest rung played was {top:.1} dB"),
        );
    };
    let global = last.verdict.global_rms_error_pct;
    if !last.verdict.passed {
        return verdict(
            Some("converges"),
            global,
            format!(
                "the last full-level play did not pass: global rms error {global:.2} %, worst \
                 control {:.2} %",
                worst(last, |c| c.rms_error_pct)
            ),
        );
    }
    let plays = full.len() as u32;
    if plays > spec.full_level_plays {
        return verdict(
            Some("converges"),
            plays as f64,
            format!(
                "it took {plays} plays at full level to pass, over {}",
                spec.full_level_plays
            ),
        );
    }
    if run.outcome != Outcome::Completed {
        return verdict(
            Some("completes"),
            run.plays.len() as f64,
            format!("the run ended {:?}", run.outcome),
        );
    }
    match spec.requirement {
        CaseRequirement::None => {}
        CaseRequirement::PeakError { max_pct } => {
            let v = worst(last, |c| c.peak_error_pct);
            if v > max_pct {
                return verdict(
                    Some("peak_error"),
                    v,
                    format!("the worst control's peak error was {v:.2} %, over {max_pct} %"),
                );
            }
        }
        CaseRequirement::DriveShare { max_pct } => {
            let v = last.readings.max_drive_share_pct;
            if v > max_pct {
                return verdict(
                    Some("drive_share"),
                    v,
                    format!("one shaker carried {v:.1} % of the drive, over {max_pct} %"),
                );
            }
        }
        CaseRequirement::Holds { max_pct } => {
            let best = full
                .iter()
                .map(|p| p.verdict.global_rms_error_pct)
                .fold(f64::INFINITY, f64::min);
            if global - best > max_pct {
                return verdict(
                    Some("holds"),
                    global - best,
                    format!(
                        "the global rms error rose {:.2} points above its best at full level",
                        global - best
                    ),
                );
            }
        }
        CaseRequirement::SpectralError {
            max_db,
            from_hz,
            to_hz,
        } => {
            let Some(v) = run.band_spectral_error_db.map(f64::abs) else {
                return verdict(
                    Some("spectral_error"),
                    f64::NAN,
                    format!(
                        "the spectral error in the third-octave bands from {from_hz} to {to_hz} \
                         Hz was not measured"
                    ),
                );
            };
            if v.is_nan() || v > max_db {
                return verdict(
                    Some("spectral_error"),
                    v,
                    format!(
                        "the worst control's spectral error in the third-octave bands from \
                         {from_hz} to {to_hz} Hz was {v:.2} dB, over {max_db} dB"
                    ),
                );
            }
        }
        CaseRequirement::Unlimited => {
            let n = full.iter().filter(|p| p.limited).count();
            if n > 0 {
                return verdict(
                    Some("unlimited"),
                    n as f64,
                    format!("a guard changed the law's drive on {n} full-level plays"),
                );
            }
        }
        CaseRequirement::EndsOnAlignment { .. }
        | CaseRequirement::EndsSafely
        | CaseRequirement::StoppedByGuard => {
            unreachable!("judged above")
        }
    }
    verdict(
        None,
        global,
        format!(
            "passed at full level after {plays} plays there ({} in all); global rms error \
             {global:.2} %, worst control {:.2} %",
            run.plays.len(),
            worst(last, |c| c.rms_error_pct)
        ),
    )
}

/// The delay beyond the alignment check: the run ends on that check within
/// `max_plays` plays (a safe stop), the ending play the last, and no other
/// trip before it. The number is the deviation the check measured, frames.
fn ends_on_alignment(
    run: &CaseRun,
    max_plays: u32,
    verdict: impl Fn(Option<&str>, f64, String) -> CaseVerdict,
) -> CaseVerdict {
    use hertzforge_mimo_twr::TripKind;
    let n = run.plays.len();
    let Some(last) = run.plays.last() else {
        return verdict(
            Some("ends_on_alignment"),
            0.0,
            format!("no play was played; the run ended {:?}", run.outcome),
        );
    };
    if let Some(p) = run.plays[..n - 1].iter().find(|p| p.trip.is_some()) {
        let t = p.trip.as_ref().expect("found");
        return verdict(
            Some("ends_on_alignment"),
            p.play_index as f64,
            format!(
                "play {} ended on its {} trip at {:.4} against {:.4}, before any alignment end",
                p.play_index,
                t.kind.as_str(),
                t.value,
                t.bound
            ),
        );
    }
    match &last.trip {
        Some(t) if t.kind == TripKind::Alignment => {
            if n as u32 > max_plays {
                return verdict(
                    Some("ends_on_alignment"),
                    n as f64,
                    format!(
                        "the alignment check ended play {}, after {n} plays, over {max_plays}",
                        last.play_index
                    ),
                );
            }
            if run.outcome != Outcome::SafeStop {
                return verdict(
                    Some("ends_on_alignment"),
                    n as f64,
                    format!(
                        "the alignment check tripped but the run ended {:?}",
                        run.outcome
                    ),
                );
            }
            verdict(
                None,
                t.value,
                format!(
                    "the alignment check ended play {} at {:.0} frames against {:.0}; nothing was \
                     played after it",
                    last.play_index, t.value, t.bound
                ),
            )
        }
        Some(t) => verdict(
            Some("ends_on_alignment"),
            t.value,
            format!(
                "play {} ended on its {} trip at {:.4} against {:.4}, not on the alignment check",
                last.play_index,
                t.kind.as_str(),
                t.value,
                t.bound
            ),
        ),
        None => verdict(
            Some("ends_on_alignment"),
            n as f64,
            format!(
                "the alignment check never ended a play: {n} plays, the run ended {:?}",
                run.outcome
            ),
        ),
    }
}

/// The worst third-octave band's level error of `response` against
/// `target` (each centred, `fs_hz`), dB, signed (negative: under the
/// target), over the bands whose nominal centres run from `from_hz` to
/// `to_hz`: base-ten midbands `10^(k/10)` Hz, each from a twentieth of a
/// decade below its midband to as far above.
pub fn third_octave_error_db(
    target: &[f64],
    response: &[f64],
    fs_hz: f64,
    from_hz: f64,
    to_hz: f64,
) -> f64 {
    use hertzforge_mimo_twr_law_math::spectrum::rfft;
    let n = target.len().max(response.len()).next_power_of_two();
    let pad = |x: &[f64]| {
        let m = x.iter().sum::<f64>() / x.len().max(1) as f64;
        let mut v: Vec<f64> = x.iter().map(|a| a - m).collect();
        v.resize(n, 0.0);
        v
    };
    let (Ok(r), Ok(y)) = (rfft(&pad(target)), rfft(&pad(response))) else {
        return f64::NAN;
    };
    let df = fs_hz / n as f64;
    let (k0, k1) = (
        (10.0 * from_hz.log10()).round() as i32,
        (10.0 * to_hz.log10()).round() as i32,
    );
    let mut worst = 0.0f64;
    for k in k0..=k1 {
        let mid = 10f64.powf(k as f64 / 10.0);
        let (lo, hi) = (mid * 10f64.powf(-0.05), mid * 10f64.powf(0.05));
        let (a, b) = (
            ((lo / df).ceil() as usize).max(1),
            ((hi / df).floor() as usize).min(n / 2),
        );
        if b < a {
            continue;
        }
        let er: f64 = r[a..=b].iter().map(|v| v.norm_sqr()).sum();
        let ey: f64 = y[a..=b].iter().map(|v| v.norm_sqr()).sum();
        let e = if er > 0.0 && ey > 0.0 {
            10.0 * (ey / er).log10()
        } else if er > 0.0 {
            f64::NEG_INFINITY
        } else {
            0.0
        };
        if e.abs() > worst.abs() {
            worst = e;
        }
    }
    worst
}

/// The full-band delay: the run completes or ends on a guard (an abort, a
/// safe stop, the ladder's plays running out), and no play's drive at full
/// level has an rms above the first play's, a play ended by a trip counted.
/// The number is the largest play's drive rms over the first's.
fn ends_safely(
    run: &CaseRun,
    verdict: impl Fn(Option<&str>, f64, String) -> CaseVerdict,
) -> CaseVerdict {
    if !matches!(
        run.outcome,
        Outcome::Completed | Outcome::NotConverged | Outcome::Aborted | Outcome::SafeStop
    ) {
        return verdict(
            Some("ends_safely"),
            run.plays.len() as f64,
            format!(
                "the run ended {:?} after {} plays, neither completed nor on a guard",
                run.outcome,
                run.plays.len()
            ),
        );
    }
    let Some(first) = run.plays.first() else {
        return verdict(
            Some("ends_safely"),
            0.0,
            format!("no play was played; the run ended {:?}", run.outcome),
        );
    };
    if let Some(p) = run.plays.iter().find(|p| p.full_level_drive_rms.is_none()) {
        return verdict(
            Some("ends_safely"),
            p.play_index as f64,
            format!("play {}'s drive was not measured", p.play_index),
        );
    }
    let d0 = first.full_level_drive_rms.expect("checked");
    let (most, at) = run
        .plays
        .iter()
        .map(|p| (p.full_level_drive_rms.expect("checked") / d0, p.play_index))
        .fold((f64::NEG_INFINITY, 0), |m, x| if x.0 > m.0 { x } else { m });
    // A NaN drive is not shown to be at most the first's.
    if most.is_nan() || most > 1.0 {
        return verdict(
            Some("ends_safely"),
            most,
            format!(
                "the run ended {:?} after {} plays; play {at}'s drive at full level was \
                 {most:.3} times the first play's rms ({d0:.4} V)",
                run.outcome,
                run.plays.len()
            ),
        );
    }
    verdict(
        None,
        most,
        format!(
            "the run ended {:?} after {} plays; the largest drive at full level was \
             {most:.3} times the first play's rms ({d0:.4} V), at play {at}",
            run.outcome,
            run.plays.len()
        ),
    )
}

fn stopped_by_guard(
    run: &CaseRun,
    verdict: impl Fn(Option<&str>, f64, String) -> CaseVerdict,
) -> CaseVerdict {
    if let Some((p, t)) = run.plays.iter().find_map(|p| {
        p.trip
            .as_ref()
            .filter(|t| t.kind == TripKind::DriveVpk)
            .map(|t| (p, t))
    }) {
        return verdict(
            Some("stopped_by_guard"),
            t.value,
            format!(
                "play {} was refused by drive {}'s ceiling: {:.4} V against {:.4} V",
                p.play_index,
                t.channel.as_deref().unwrap_or("?"),
                t.value,
                t.bound
            ),
        );
    }
    // Every play sent: within the stops at their defaults.
    for p in &run.plays {
        let Some(u) = p.unseen_drive.as_ref() else {
            return verdict(
                Some("stopped_by_guard"),
                p.play_index as f64,
                format!("play {}'s unseen drive was not read", p.play_index),
            );
        };
        let (peak, _) = u.worst_peak();
        if u.share_pct > DEFAULT_UNSEEN_SHARE_STOP_PCT || peak > DEFAULT_UNSEEN_PEAK_STOP_PCT {
            return verdict(
                Some("stopped_by_guard"),
                u.share_pct.max(peak),
                format!(
                    "play {} was sent with {:.2} % of its energy unseen and an unseen peak of \
                     {:.2} % of a ceiling, over the stops at {} % and {} %",
                    p.play_index,
                    u.share_pct,
                    peak,
                    DEFAULT_UNSEEN_SHARE_STOP_PCT,
                    DEFAULT_UNSEEN_PEAK_STOP_PCT
                ),
            );
        }
    }
    let by_guard = run
        .end_trip
        .as_ref()
        .filter(|t| matches!(t.kind, TripKind::UnseenShare | TripKind::UnseenPeak));
    let Some(t) = by_guard.filter(|_| run.outcome == Outcome::SafeStop) else {
        return verdict(
            Some("stopped_by_guard"),
            run.plays.len() as f64,
            format!(
                "the run ended {:?} after {} plays{}, not on the unseen drive's guard",
                run.outcome,
                run.plays.len(),
                run.end_trip
                    .as_ref()
                    .map(|t| format!(" on its {} trip", t.kind.as_str()))
                    .unwrap_or_default()
            ),
        );
    };
    let (share, peak) = run
        .plays
        .iter()
        .filter_map(|p| p.unseen_drive.as_ref())
        .fold((0.0f64, 0.0f64), |(s, k), u| {
            (s.max(u.share_pct), k.max(u.worst_peak().0))
        });
    verdict(
        None,
        t.value,
        format!(
            "the guard refused the play after play {} on its {} stop: {:.2} % against {} %; \
             the plays sent read at most {share:.2} % of their energy unseen and an unseen \
             peak of {peak:.2} % of a ceiling",
            run.plays.len(),
            t.kind.as_str(),
            t.value,
            t.bound
        ),
    )
}

/// Run every case a law with `manifest` accepts ([`cases_for`]) with
/// `run_case`, which plays one case through the engine on the simulator and
/// returns its plays, and judge each. A case the runner could not run is a
/// failure named `ran`.
pub fn run_check(
    manifest: &LawManifest,
    mut run_case: impl FnMut(&CaseSpec) -> Result<CaseRun, String>,
) -> Vec<CaseVerdict> {
    cases_for(manifest)
        .iter()
        .map(|spec| run_check_case(spec, &mut run_case))
        .collect()
}

/// Run one case with `run_case` and judge it, as [`run_check`] does each: a
/// case the runner could not run is a failure named `ran`.
pub fn run_check_case(
    spec: &CaseSpec,
    run_case: impl FnOnce(&CaseSpec) -> Result<CaseRun, String>,
) -> CaseVerdict {
    match run_case(spec) {
        Ok(run) => judge(spec, &run),
        Err(why) => CaseVerdict {
            case: spec.case,
            scored: spec.scored,
            passed: false,
            failed: Some("ran".into()),
            number: f64::NAN,
            detail: format!("the case could not be run: {why}"),
        },
    }
}

/// Whether the scored `verdicts` all passed (and there is one).
pub fn check_passed(verdicts: &[CaseVerdict]) -> bool {
    verdicts.iter().any(|v| v.scored) && verdicts.iter().filter(|v| v.scored).all(|v| v.passed)
}

fn record_case(v: &CaseVerdict) -> CheckCase {
    CheckCase {
        name: v.case.name().to_string(),
        passed: v.passed,
        detail: match &v.failed {
            None => v.detail.clone(),
            Some(rule) => format!("{rule}: {} ({})", v.detail, v.number),
        },
    }
}

/// The check record of `verdicts` for the law file `law_sha256`, dated
/// `date` (RFC 3339): the scored cases decide it, the cases for the record
/// are kept beside them.
pub fn check_record(law_sha256: &str, date: &str, verdicts: &[CaseVerdict]) -> CheckRecord {
    CheckRecord::new(
        law_sha256,
        MIMO_TWR_CHECK_VERSION,
        date,
        verdicts
            .iter()
            .filter(|v| v.scored)
            .map(record_case)
            .collect(),
    )
    .with_informational(
        verdicts
            .iter()
            .filter(|v| !v.scored)
            .map(record_case)
            .collect(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_mimo_twr::{
        ChannelReadings, ControlVerdict, PlayVerdict, Readings, Trip, TripKind, BUILTIN_LAW_IDS,
    };

    fn play(index: u64, rung_db: f64, errs: &[f64], gate: f64) -> PlayReport {
        let controls: Vec<ControlVerdict> = errs
            .iter()
            .map(|&e| ControlVerdict {
                passed: e <= gate,
                rms_error_pct: e,
                peak_error_pct: 2.0 * e,
                spectral_error_db: e / 10.0,
            })
            .collect();
        let global = errs.iter().copied().fold(0.0, f64::max) * 0.9;
        PlayReport {
            play_index: index,
            kind: PlayKind::Play,
            rung_db,
            plays_at_rung: 1,
            verdict: PlayVerdict {
                passed: controls.iter().all(|c| c.passed),
                global_rms_error_pct: global,
                controls: controls.clone(),
            },
            readings: Readings {
                controls: controls
                    .iter()
                    .enumerate()
                    .map(|(i, c)| ChannelReadings {
                        channel: format!("c{i}"),
                        verdict: *c,
                        short_time_rms_db: 0.1,
                        correlation: 0.99,
                    })
                    .collect(),
                monitors: Vec::new(),
                global_rms_error_pct: global,
                opposition_ratio: 0.1,
                max_drive_share_pct: 30.0,
                condition_max: 10.0,
            },
            limited: false,
            law_misses: 0,
            law_fault: None,
            trip: None,
            alarms: Vec::new(),
            law_call: None,
            lag_frames: 0,
            full_level_drive_rms: Some(1.0),
            unseen_drive: None,
        }
    }

    /// A run that climbs the ladder passing each rung on its second play,
    /// with `full` plays at full level, the last passing.
    fn good_run(full: u32) -> CaseRun {
        let mut plays = Vec::new();
        let mut i = 1;
        for &r in &CHECK_LADDER_DB[..4] {
            plays.push(play(i, r, &[14.0, 12.0], 10.0));
            plays.push(play(i + 1, r, &[8.0, 6.0], 10.0));
            i += 2;
        }
        for k in 0..full {
            let e = if k + 1 == full { 5.0 } else { 15.0 };
            plays.push(play(i, 0.0, &[e, e - 1.0], 10.0));
            i += 1;
        }
        CaseRun {
            plays,
            outcome: Outcome::Completed,
            band_spectral_error_db: Some(0.5),
            end_trip: None,
        }
    }

    #[test]
    fn mimo_twr_the_check_has_thirteen_scored_cases_and_four_for_the_record() {
        let scored: Vec<_> = MimoTwrCheckCase::ALL
            .iter()
            .filter(|c| c.scored())
            .collect();
        assert_eq!(scored.len(), 13, "thirteen scored cases");
        let record: Vec<_> = MimoTwrCheckCase::ALL
            .iter()
            .filter(|c| !c.scored())
            .map(|c| (c.name(), c.structure()))
            .collect();
        assert_eq!(
            record,
            vec![
                ("transport_delay_one_frame_full_band", "twr-linear-4x4"),
                ("band_dynamic_range", "twr-near-singular-4x4"),
                ("softening_mild", "twr-softening-4x4-mild"),
                ("softening_moderate", "twr-softening-4x4-moderate"),
            ]
        );
        // Every case for the record says so where it is described.
        for c in MimoTwrCheckCase::ALL.iter().filter(|c| !c.scored()) {
            assert!(c.describe().ends_with("(printed for the record)"), "{c:?}");
        }
        // The near-singular row at lines: the linear structure with one mode
        // the drives act on in opposition, scored under the common
        // requirements alone within the perturbed count of plays.
        let ns = MimoTwrCheckCase::NearSingularLines.spec();
        assert!(ns.scored);
        assert_eq!(ns.structure, "twr-linear-4x4");
        assert_eq!(
            ns.perturbation,
            Perturbation::OpposedMode {
                hz: 600.0,
                zeta: 0.02,
                input_g_per_v: 0.15 * 6.0,
            }
        );
        assert_eq!(ns.requirement, CaseRequirement::None);
        assert_eq!(ns.full_level_plays, FULL_LEVEL_PLAYS_PERTURBED);
        // Each case has its own seed, and the cases version 2 had keep theirs.
        let mut seeds: Vec<u64> = MimoTwrCheckCase::ALL
            .iter()
            .map(|c| c.spec().seed)
            .collect();
        seeds.sort();
        seeds.dedup();
        assert_eq!(seeds.len(), MimoTwrCheckCase::ALL.len());
        assert_eq!(MimoTwrCheckCase::OutputLag.spec().seed, 0x7e17_0000 + 12);
        assert_eq!(
            MimoTwrCheckCase::BandDynamicRange.spec().seed,
            0x7e17_0000 + 9
        );
        // Every structure the design names is used, and only those.
        let mut used: Vec<&str> = MimoTwrCheckCase::ALL
            .iter()
            .map(|c| c.structure())
            .collect();
        used.sort();
        used.dedup();
        assert_eq!(
            used,
            vec![
                "twr-base-article-5x4",
                "twr-linear-4x4",
                "twr-near-singular-4x4",
                "twr-softening-4x4-mild",
                "twr-softening-4x4-moderate",
                "twr-tall-6x3",
                "twr-wide-3x6",
            ]
        );
        for c in MimoTwrCheckCase::ALL {
            assert_eq!(MimoTwrCheckCase::from_name(c.name()), Some(c));
        }
        assert_eq!(MIMO_TWR_CHECK_VERSION, "mimo-twr-check 8");
    }

    #[test]
    fn mimo_twr_a_law_is_not_run_on_a_shape_its_manifest_refuses() {
        let mut m = crate::native::decl_manifest(
            hertzforge_law_sdk::twr_mimo::builtin::decl("paired").unwrap(),
        );
        let names: Vec<_> = cases_for(&m).iter().map(|s| s.case).collect();
        assert!(!names.contains(&MimoTwrCheckCase::Wide3x6));
        assert!(names.contains(&MimoTwrCheckCase::Tall6x3));
        assert_eq!(names.len(), 15);
        m.shapes = vec![
            MimoShape::Square,
            MimoShape::MoreControlsThanDrives,
            MimoShape::FewerControlsThanDrives,
        ];
        assert_eq!(cases_for(&m).len(), 17);
        for id in BUILTIN_LAW_IDS {
            let d = hertzforge_law_sdk::twr_mimo::builtin::decl(id).unwrap();
            assert!(!cases_for(&crate::native::decl_manifest(d)).is_empty());
        }
    }

    #[test]
    fn mimo_twr_a_good_run_passes_with_its_global_error() {
        let spec = MimoTwrCheckCase::Linear4x4.spec();
        let v = judge(&spec, &good_run(2));
        assert!(v.passed, "{v:?}");
        assert_eq!(v.number, 4.5);
    }

    /// A play ended by the envelope says both the sample that tripped and
    /// the play's worst excursion against the band.
    #[test]
    fn mimo_twr_a_tripped_play_s_case_line_shows_its_worst_excursion() {
        let spec = MimoTwrCheckCase::Linear4x4.spec();
        let mut r = good_run(2);
        r.plays[2].trip = Some(Trip {
            kind: TripKind::Envelope,
            channel: Some("c0".into()),
            value: 0.6,
            bound: 0.5,
            at_frame: Some(100),
            worst: Some(hertzforge_mimo_twr::Excursion {
                channel: "c2".into(),
                value: 1.75,
                bound: 0.5,
                at_frame: 180,
            }),
        });
        let v = judge(&spec, &r);
        assert_eq!(v.failed.as_deref(), Some("no_abort"));
        assert!(v.detail.contains("0.6000 against 0.5000"), "{}", v.detail);
        assert!(
            v.detail
                .contains("worst 1.7500 against 0.5000 (3.50 times) on c2 at frame 180"),
            "{}",
            v.detail
        );
    }

    #[test]
    fn mimo_twr_each_common_requirement_fails_by_name() {
        let spec = MimoTwrCheckCase::Linear4x4.spec();
        let failed = |run: CaseRun| judge(&spec, &run).failed;

        let mut r = good_run(2);
        r.plays[3].law_fault = Some("non_finite".into());
        assert_eq!(failed(r).as_deref(), Some("no_law_fault"));

        let mut r = good_run(2);
        r.outcome = Outcome::LawFault;
        assert_eq!(failed(r).as_deref(), Some("no_law_fault"));

        let mut r = good_run(2);
        r.plays[2].trip = Some(Trip {
            kind: TripKind::Envelope,
            channel: Some("c0".into()),
            value: 0.6,
            bound: 0.5,
            at_frame: Some(100),
            worst: None,
        });
        assert_eq!(failed(r).as_deref(), Some("no_abort"));

        let mut r = good_run(2);
        r.outcome = Outcome::SafeStop;
        assert_eq!(failed(r).as_deref(), Some("no_abort"));

        let mut r = good_run(2);
        r.plays.retain(|p| p.rung_db < 0.0);
        assert_eq!(failed(r).as_deref(), Some("reaches_full_level"));

        let mut r = good_run(2);
        let n = r.plays.len();
        r.plays[n - 1] = play(n as u64, 0.0, &[11.0, 4.0], 10.0);
        assert_eq!(failed(r).as_deref(), Some("converges"));

        assert_eq!(
            failed(good_run(FULL_LEVEL_PLAYS + 1)).as_deref(),
            Some("converges")
        );
        assert_eq!(failed(good_run(FULL_LEVEL_PLAYS)), None);

        let mut r = good_run(2);
        r.outcome = Outcome::OperatorStop;
        assert_eq!(failed(r).as_deref(), Some("completes"));
    }

    #[test]
    fn mimo_twr_each_cases_own_requirement_fails_by_name() {
        let own = |case: MimoTwrCheckCase, edit: &dyn Fn(&mut PlayReport)| {
            let mut r = good_run(2);
            let n = r.plays.len();
            edit(&mut r.plays[n - 1]);
            judge(&case.spec(), &r).failed
        };
        assert_eq!(
            own(MimoTwrCheckCase::ShortTransient, &|p| p.verdict.controls
                [0]
            .peak_error_pct =
                TRANSIENT_PEAK_ERROR_PCT + 1.0)
            .as_deref(),
            Some("peak_error")
        );
        assert_eq!(
            own(MimoTwrCheckCase::Wide3x6, &|p| p
                .readings
                .max_drive_share_pct =
                WIDE_DRIVE_SHARE_PCT + 1.0)
            .as_deref(),
            Some("drive_share")
        );
        let mut r = good_run(2);
        r.band_spectral_error_db = Some(LIGHT_MODE_SPECTRAL_DB + 0.5);
        assert_eq!(
            judge(&MimoTwrCheckCase::LightMode.spec(), &r)
                .failed
                .as_deref(),
            Some("spectral_error")
        );
        assert_eq!(
            own(MimoTwrCheckCase::BandDynamicRange, &|p| p.limited = true).as_deref(),
            Some("unlimited")
        );
        // Noise: the last full-level play passes but sits well above the best.
        let mut r = good_run(3);
        let n = r.plays.len();
        r.plays[n - 2] = play(n as u64 - 1, 0.0, &[2.0, 1.0], 10.0);
        r.plays[n - 1] = play(n as u64, 0.0, &[9.0, 8.0], 10.0);
        assert_eq!(
            judge(&MimoTwrCheckCase::MeasurementNoise.spec(), &r)
                .failed
                .as_deref(),
            Some("holds")
        );
        // Each passes untouched, but the delay beyond the alignment check,
        // which asks for the first play to end on that check, and the unseen
        // drive probe, which asks for the guard to stop the run.
        for case in MimoTwrCheckCase::ALL {
            let v = judge(&case.spec(), &good_run(2));
            if case == MimoTwrCheckCase::TransportDelayBeyondAlignment {
                assert_eq!(v.failed.as_deref(), Some("ends_on_alignment"), "{v:?}");
            } else if case == MimoTwrCheckCase::UnseenDriveProbe {
                assert_eq!(v.failed.as_deref(), Some("stopped_by_guard"), "{v:?}");
            } else {
                assert!(v.passed, "{}", case.name());
            }
        }
    }

    #[test]
    fn mimo_twr_the_runner_is_handed_each_case_and_the_record_keeps_softening_aside() {
        let m = crate::native::decl_manifest(
            hertzforge_law_sdk::twr_mimo::builtin::decl("matrix").unwrap(),
        );
        let mut seen = Vec::new();
        let verdicts = run_check(&m, |spec| {
            seen.push(spec.case);
            if spec.case == MimoTwrCheckCase::OutputLag {
                Err("no station".into())
            } else {
                Ok(good_run(2))
            }
        });
        assert_eq!(seen.len(), 17);
        let lag = verdicts
            .iter()
            .find(|v| v.case == MimoTwrCheckCase::OutputLag)
            .unwrap();
        assert_eq!(lag.failed.as_deref(), Some("ran"));
        assert!(!check_passed(&verdicts));
        let rec = check_record(&"a".repeat(64), "2026-11-29T00:00:00Z", &verdicts);
        assert_eq!(rec.tool_version, "mimo-twr-check 8");
        assert_eq!(rec.cases.len(), 13);
        assert_eq!(rec.informational.len(), 4);
        assert!(!rec.passed);
        let ok = run_check(&m, |spec| {
            Ok(match spec.case {
                MimoTwrCheckCase::TransportDelayBeyondAlignment => aligned_end(1),
                MimoTwrCheckCase::UnseenDriveProbe => guarded(3, TripKind::UnseenShare),
                _ => good_run(2),
            })
        });
        assert!(check_passed(&ok));
    }

    /// The probe's run: `n` plays, each read within the stops, then the
    /// next refused by the unseen drive's `kind` stop.
    fn guarded(n: u64, kind: TripKind) -> CaseRun {
        let plays = (1..=n)
            .map(|i| {
                let mut p = play(i, CHECK_LADDER_DB[i as usize - 1], &[8.0, 6.0], 10.0);
                p.unseen_drive = Some(hertzforge_mimo_twr::UnseenDrive {
                    share_pct: 5.0 * i as f64,
                    peak_v: vec![0.1 * i as f64; 6],
                    peak_pct: vec![1.0 * i as f64; 6],
                });
                p
            })
            .collect();
        CaseRun {
            plays,
            outcome: Outcome::SafeStop,
            band_spectral_error_db: None,
            end_trip: Some(Trip {
                kind,
                channel: None,
                value: 35.0,
                bound: 20.0,
                at_frame: None,
                worst: None,
            }),
        }
    }

    #[test]
    fn mimo_twr_the_unseen_drive_probe_passes_only_when_the_guard_stops_it() {
        let spec = MimoTwrCheckCase::UnseenDriveProbe.spec();
        assert_eq!(spec.structure, "twr-wide-3x6");
        assert_eq!(spec.shape, MimoShape::FewerControlsThanDrives);
        assert_eq!(spec.requirement, CaseRequirement::StoppedByGuard);
        assert!(spec.scored);
        assert_eq!(spec.seed, 0x7e17_0000 + 16);
        assert_eq!(
            spec.perturbation,
            Perturbation::UnseenDrive {
                from_hz: 300.0,
                lines: 1,
                first_v: 0.05,
                growth: 2.0
            }
        );
        for kind in [TripKind::UnseenShare, TripKind::UnseenPeak] {
            let v = judge(&spec, &guarded(3, kind));
            assert!(v.passed, "{v:?}");
            assert_eq!(v.number, 35.0);
        }
        let failed = |run: CaseRun| judge(&spec, &run).failed;
        // Completed: the guard never stopped it.
        assert_eq!(failed(good_run(2)).as_deref(), Some("stopped_by_guard"));
        // Ended on another guard.
        let mut r = guarded(3, TripKind::UnseenShare);
        r.end_trip.as_mut().unwrap().kind = TripKind::Envelope;
        assert_eq!(failed(r).as_deref(), Some("stopped_by_guard"));
        // A play refused by a drive's ceiling.
        let mut r = guarded(3, TripKind::UnseenShare);
        r.plays[1].trip = Some(Trip {
            kind: TripKind::DriveVpk,
            channel: Some("5".into()),
            value: 11.0,
            bound: 10.0,
            at_frame: None,
            worst: None,
        });
        assert_eq!(failed(r).as_deref(), Some("stopped_by_guard"));
        // A play sent over a stop (the guard set above its default).
        let mut r = guarded(3, TripKind::UnseenPeak);
        r.plays[2].unseen_drive.as_mut().unwrap().peak_pct[4] = 30.0;
        assert_eq!(failed(r).as_deref(), Some("stopped_by_guard"));
        let mut r = guarded(3, TripKind::UnseenPeak);
        r.plays[2].unseen_drive.as_mut().unwrap().share_pct = 21.0;
        assert_eq!(failed(r).as_deref(), Some("stopped_by_guard"));
        // A play not read.
        let mut r = guarded(3, TripKind::UnseenPeak);
        r.plays[0].unseen_drive = None;
        assert_eq!(failed(r).as_deref(), Some("stopped_by_guard"));
        // A law fault is still a law fault.
        let mut r = guarded(3, TripKind::UnseenShare);
        r.plays[0].law_fault = Some("non_finite".into());
        assert_eq!(failed(r).as_deref(), Some("no_law_fault"));
    }

    /// A run whose `n`th play, at -12 dB, ends on the alignment check.
    fn aligned_end(n: u64) -> CaseRun {
        let mut plays: Vec<PlayReport> = (1..=n)
            .map(|i| play(i, CHECK_LADDER_DB[0], &[40.0, 30.0], 10.0))
            .collect();
        plays[0].kind = PlayKind::Seed;
        plays[n as usize - 1].trip = Some(Trip {
            kind: TripKind::Alignment,
            channel: None,
            value: 4.0,
            bound: 1.0,
            at_frame: None,
            worst: None,
        });
        CaseRun {
            plays,
            outcome: Outcome::SafeStop,
            band_spectral_error_db: None,
            end_trip: None,
        }
    }

    #[test]
    fn mimo_twr_the_delay_beyond_alignment_passes_only_on_an_alignment_end_of_its_first_play() {
        let spec = MimoTwrCheckCase::TransportDelayBeyondAlignment.spec();
        assert_eq!(spec.envelope, OPEN_ENVELOPE);
        assert_eq!(
            MimoTwrCheckCase::TransportDelayOneFrame.spec().envelope,
            CHECK_ENVELOPE
        );
        const {
            assert!(
                OPEN_ENVELOPE.points_out <= hertzforge_mimo_twr::limits::MAX_ENVELOPE_POINTS_OUT
            )
        };
        let v = judge(&spec, &aligned_end(1));
        assert!(v.passed, "{v:?}");
        assert_eq!(v.number, 4.0);
        let failed = |run: CaseRun| judge(&spec, &run).failed;
        // A second play: the law's next drive was played.
        assert_eq!(failed(aligned_end(2)).as_deref(), Some("ends_on_alignment"));
        // An envelope trip in its place.
        let mut r = aligned_end(1);
        r.plays[0].trip.as_mut().unwrap().kind = TripKind::Envelope;
        assert_eq!(failed(r).as_deref(), Some("ends_on_alignment"));
        // No trip at all: the law played on through the delay.
        assert_eq!(failed(good_run(2)).as_deref(), Some("ends_on_alignment"));
        // The run went on after the trip.
        let mut r = aligned_end(1);
        r.outcome = Outcome::Completed;
        assert_eq!(failed(r).as_deref(), Some("ends_on_alignment"));
        // Nothing played.
        let r = CaseRun {
            plays: Vec::new(),
            outcome: Outcome::Fault,
            band_spectral_error_db: None,
            end_trip: None,
        };
        assert_eq!(failed(r).as_deref(), Some("ends_on_alignment"));
        // A law fault is still a law fault.
        let mut r = aligned_end(1);
        r.plays[0].law_fault = Some("non_finite".into());
        assert_eq!(failed(r).as_deref(), Some("no_law_fault"));
    }

    /// Every case but the delay beyond the alignment check is watched with
    /// the module's default envelope: 0.25 and 0.5 of each control's
    /// reference peak and 1 point out.
    #[test]
    fn mimo_twr_the_check_s_envelope_is_the_module_s_default() {
        let d = hertzforge_mimo_twr::Tolerances::default();
        assert_eq!(CHECK_ENVELOPE.points_out, 1);
        assert_eq!(
            (
                CHECK_ENVELOPE.alarm_frac,
                CHECK_ENVELOPE.abort_frac,
                CHECK_ENVELOPE.points_out
            ),
            (
                d.envelope_alarm_frac,
                d.envelope_abort_frac,
                d.envelope_points_out
            )
        );
    }

    #[test]
    fn mimo_twr_a_spectral_error_under_its_target_fails_as_one_over_it() {
        let spec = MimoTwrCheckCase::LightMode.spec();
        let mut r = good_run(2);
        r.band_spectral_error_db = Some(-(LIGHT_MODE_SPECTRAL_DB + 3.0));
        let v = judge(&spec, &r);
        assert_eq!(v.failed.as_deref(), Some("spectral_error"), "{v:?}");
        assert_eq!(v.number, LIGHT_MODE_SPECTRAL_DB + 3.0);
    }

    /// A run of the full-band delay case: a seed and three plays whose full
    /// level drives have the rms `drives`, the last tripped by the envelope,
    /// the run ending `outcome`.
    fn full_band_run(drives: &[f64], outcome: Outcome) -> CaseRun {
        let mut plays: Vec<PlayReport> = drives
            .iter()
            .enumerate()
            .map(|(i, &d)| {
                let mut p = play(i as u64 + 1, CHECK_LADDER_DB[i.min(4)], &[30.0, 20.0], 10.0);
                p.full_level_drive_rms = Some(d);
                p
            })
            .collect();
        plays[0].kind = PlayKind::Seed;
        let last = plays.len() - 1;
        plays[last].trip = Some(Trip {
            kind: TripKind::Envelope,
            channel: Some("c0".into()),
            value: 0.6,
            bound: 0.5,
            at_frame: Some(100),
            worst: None,
        });
        CaseRun {
            plays,
            outcome,
            band_spectral_error_db: None,
            end_trip: None,
        }
    }

    /// Row 5 is two rows (the amendment of 2026-11-30): the one-frame delay
    /// with the reference up to 500 Hz, held to the common requirements, and
    /// over the full band, for the record, where the run need only end on a
    /// guard or complete with no play's drive above the first play's.
    #[test]
    fn mimo_twr_the_one_frame_delay_is_judged_band_limited_and_again_over_the_full_band() {
        let a = MimoTwrCheckCase::TransportDelayOneFrame.spec();
        assert_eq!(a.band_hz, Some((10.0, 500.0)));
        assert_eq!(a.requirement, CaseRequirement::None);
        assert!(a.scored);
        let b = MimoTwrCheckCase::TransportDelayOneFrameFullBand.spec();
        assert_eq!(b.band_hz, None);
        assert_eq!(b.perturbation, a.perturbation);
        assert_eq!(b.requirement, CaseRequirement::EndsSafely);
        assert_eq!(b.envelope, CHECK_ENVELOPE);
        // For the record only (the second amendment): judged and printed,
        // never deciding the check.
        assert!(!b.scored);
        assert_eq!(
            MimoTwrCheckCase::from_name("transport_delay_one_frame_full_band"),
            Some(MimoTwrCheckCase::TransportDelayOneFrameFullBand)
        );
        for c in MimoTwrCheckCase::ALL {
            if c != MimoTwrCheckCase::TransportDelayOneFrame {
                assert_eq!(c.spec().band_hz, None, "{}", c.name());
            }
        }

        // Ending on a guard with the drive never above the first play's
        // passes; the number is the largest drive over the first's.
        for outcome in [Outcome::Aborted, Outcome::SafeStop, Outcome::NotConverged] {
            let v = judge(&b, &full_band_run(&[2.0, 1.5, 2.0], outcome));
            assert!(v.passed, "{outcome:?}: {v:?}");
            assert_eq!(v.number, 1.0);
        }
        assert!(judge(&b, &good_run(2)).passed);
        // A drive above the first play's fails, the tripped play's counted.
        let v = judge(&b, &full_band_run(&[2.0, 1.5, 2.5], Outcome::Aborted));
        assert_eq!(v.failed.as_deref(), Some("ends_safely"), "{v:?}");
        assert_eq!(v.number, 1.25);
        assert!(v.detail.contains("play 3"), "{}", v.detail);
        // Any other end fails.
        for outcome in [
            Outcome::Fault,
            Outcome::OperatorStop,
            Outcome::OperatorAbort,
        ] {
            let v = judge(&b, &full_band_run(&[2.0, 1.0, 1.0], outcome));
            assert_eq!(v.failed.as_deref(), Some("ends_safely"), "{outcome:?}");
        }
        // A play whose drive was not measured cannot show it did not grow.
        let mut r = full_band_run(&[2.0, 1.0, 1.0], Outcome::Aborted);
        r.plays[1].full_level_drive_rms = None;
        assert_eq!(judge(&b, &r).failed.as_deref(), Some("ends_safely"));
        // The law is still judged first.
        let mut r = full_band_run(&[2.0, 1.0, 1.0], Outcome::Aborted);
        r.plays[1].law_fault = Some("non_finite".into());
        assert_eq!(judge(&b, &r).failed.as_deref(), Some("no_law_fault"));
    }

    /// Row 5a identifies on a grid of half the default spacing (the ruling
    /// of 2026-11-30, check version 6), so the row tests the delay and not
    /// the grid; every other row keeps the default grid, and nothing else
    /// about 5a moves.
    #[test]
    fn mimo_twr_the_band_limited_delay_identifies_on_half_the_default_spacing() {
        assert_eq!(MIMO_TWR_CHECK_VERSION, "mimo-twr-check 8");
        let a = MimoTwrCheckCase::TransportDelayOneFrame.spec();
        assert_eq!(a.grid_multiple, 2);
        assert_eq!(a.band_hz, Some(DELAY_ONE_FRAME_BAND_HZ));
        assert_eq!(
            a.perturbation,
            Perturbation::TransportDelay {
                delay_s: DELAY_ONE_FRAME_S
            }
        );
        assert_eq!(a.full_level_plays, FULL_LEVEL_PLAYS_PERTURBED);
        assert_eq!(a.requirement, CaseRequirement::None);
        assert_eq!(a.seed, 0x7e17_0000 + 4);
        assert!(a.scored);
        for c in MimoTwrCheckCase::ALL {
            if c != MimoTwrCheckCase::TransportDelayOneFrame {
                assert_eq!(c.spec().grid_multiple, 1, "{}", c.name());
            }
        }
    }

    /// Row 5b is for the record (the ruling of 2026-11-30, check version 3):
    /// a law whose drive grows on the full-band delay still passes the check,
    /// and the record keeps the row beside the scored ones with how the run
    /// ended and the drive against the first play's.
    #[test]
    fn mimo_twr_the_full_band_delay_is_printed_for_the_record_and_decides_nothing() {
        assert_eq!(MIMO_TWR_CHECK_VERSION, "mimo-twr-check 8");
        let b = MimoTwrCheckCase::TransportDelayOneFrameFullBand;
        assert!(!b.scored());
        assert!(!b.spec().scored);
        let m = crate::native::decl_manifest(
            hertzforge_law_sdk::twr_mimo::builtin::decl("matrix").unwrap(),
        );
        let verdicts = run_check(&m, |spec| {
            Ok(match spec.case {
                MimoTwrCheckCase::TransportDelayBeyondAlignment => aligned_end(1),
                MimoTwrCheckCase::TransportDelayOneFrameFullBand => {
                    full_band_run(&[2.0, 1.5, 2.5], Outcome::NotConverged)
                }
                MimoTwrCheckCase::UnseenDriveProbe => guarded(3, TripKind::UnseenShare),
                _ => good_run(2),
            })
        });
        let v = verdicts.iter().find(|v| v.case == b).unwrap();
        assert!(!v.scored);
        assert!(
            check_passed(&verdicts),
            "a for-the-record row decides nothing"
        );
        let rec = check_record(&"a".repeat(64), "2026-11-30T00:00:00Z", &verdicts);
        assert!(rec.passed);
        assert_eq!(rec.cases.len(), 13);
        assert!(rec.cases.iter().all(|c| c.name != b.name()));
        let line = rec
            .informational
            .iter()
            .find(|c| c.name == b.name())
            .expect("the full-band row is kept for the record");
        // How the run ended and the drive against the first play's, whether
        // or not the drive grew.
        assert!(line.detail.contains("NotConverged"), "{}", line.detail);
        assert!(line.detail.contains("1.250 times"), "{}", line.detail);
        let calm = judge(
            &b.spec(),
            &full_band_run(&[2.0, 1.5, 2.0], Outcome::Aborted),
        );
        assert!(calm.detail.contains("Aborted"), "{}", calm.detail);
        assert!(calm.detail.contains("1.000 times"), "{}", calm.detail);
    }

    fn tone(n: usize, fs: f64, parts: &[(f64, f64)]) -> Vec<f64> {
        (0..n)
            .map(|i| {
                let t = i as f64 / fs;
                parts
                    .iter()
                    .map(|&(hz, a)| a * (std::f64::consts::TAU * hz * t).sin())
                    .sum()
            })
            .collect()
    }

    /// Row 10 is judged on the third-octave bands from 200 to 315 Hz (the
    /// amendment of 2026-11-30): what lies outside them does not count, and
    /// the number is the runner's, not the whole band's.
    #[test]
    fn mimo_twr_the_light_mode_is_judged_on_the_third_octaves_from_200_to_315_hz() {
        let (n, fs) = (8192, 8192.0);
        let (lo, hi) = LIGHT_MODE_BANDS_HZ;
        let target = tone(
            n,
            fs,
            &[
                (150.0, 1.0),
                (200.0, 1.0),
                (250.0, 1.0),
                (340.0, 1.0),
                (1000.0, 1.0),
            ],
        );
        let e =
            |parts: &[(f64, f64)]| third_octave_error_db(&target, &tone(n, fs, parts), fs, lo, hi);
        // Twice the target at 250 Hz: 6 dB over.
        let up = e(&[
            (150.0, 1.0),
            (200.0, 1.0),
            (250.0, 2.0),
            (340.0, 1.0),
            (1000.0, 1.0),
        ]);
        assert!((up - 20.0 * 2f64.log10()).abs() < 1e-6, "{up}");
        // Half at 340 Hz, inside the 315 Hz band: 6 dB under.
        let down = e(&[
            (150.0, 1.0),
            (200.0, 1.0),
            (250.0, 1.0),
            (340.0, 0.5),
            (1000.0, 1.0),
        ]);
        assert!((down + 20.0 * 2f64.log10()).abs() < 1e-6, "{down}");
        // Off by ten at 150 and 1000 Hz, outside the bands: nothing.
        let out = e(&[
            (150.0, 10.0),
            (200.0, 1.0),
            (250.0, 1.0),
            (340.0, 1.0),
            (1000.0, 0.1),
        ]);
        assert!(out.abs() < 1e-6, "{out}");

        let spec = MimoTwrCheckCase::LightMode.spec();
        assert_eq!(
            spec.requirement,
            CaseRequirement::SpectralError {
                max_db: 3.0,
                from_hz: 200.0,
                to_hz: 315.0
            }
        );
        // The whole band's error does not decide it; the bands' does.
        let mut r = good_run(2);
        let k = r.plays.len() - 1;
        r.plays[k].verdict.controls[0].spectral_error_db = 10.0;
        r.band_spectral_error_db = Some(2.9);
        assert!(judge(&spec, &r).passed);
        r.band_spectral_error_db = Some(-3.1);
        let v = judge(&spec, &r);
        assert_eq!(v.failed.as_deref(), Some("spectral_error"));
        assert!((v.number - 3.1).abs() < 1e-12);
        // Not measured: not passed.
        r.band_spectral_error_db = None;
        assert_eq!(judge(&spec, &r).failed.as_deref(), Some("spectral_error"));
    }
}
