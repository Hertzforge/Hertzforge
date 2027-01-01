//! The seam between the run thread and whatever runs the pulses: [`ShockEngine`].
//!
//! The run thread ([`super::run`]) owns the order of things on the wire (arm, start,
//! review, the time between pulses, the hold while nobody holds control, stop and
//! abort, every publish); an engine owns the pulses themselves. The engine a run
//! uses in service is [`ServiceEngine`], the controller's `ClassicalShockService`
//! over the station's backend: identification, the law, the guards, the ladder and
//! every judgement are the controller's. Wire tests that exercise the protocol
//! without a controller run give the service [`super::sim::SimulatedEngine`]
//! instead, as the MIMO wire tests give their simulated driver.

use super::config::{self, WireShock};
use super::preview::{self, Reference};
use super::record::{IdentRecord, PulseKinematics, ShotRecording, StationFacts};
use super::view::{
    Band, IdentFacts, IdentFigures, LawCall, LawReading, Prediction, PulseFigures, Row, SrsFigures,
    StationRef, TimeFigures, Trip, TripFacts,
};
use crate::protocol::{ErrorCode, MethodError};
use crate::pulse::live::{Estimator, Live, Watched};
use crate::pulse::rails::{Progress, Signals};
use crate::pulse::sentence;
use crate::station::{self, class_name, NiScanner, StationPlan};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_dsp::shock::pulse_kinematic_series;
use hertzforge_dsp::srs::srs_analyze;
use hertzforge_hal::Backend;
use hertzforge_law_host::DiagnosticSpec;
use hertzforge_shock_common::law_guard::LawFault;
use hertzforge_shock_common::pulse_store::DEFAULT_SRS_Q;
use hertzforge_shock_common::{ShockRunMode, TrainSpec};
use hertzforge_shock_host::service::report::{
    ConvergenceLimit, DrivePrediction, IdentificationSummary, PulseOrigin,
};
use hertzforge_shock_host::{
    BackendPulseFirer, ClassicalLawFactory, ClassicalShockService, PulseRow, RunState, TripKind,
};
use hertzforge_shock_law_math::spectrum::{abs, rfft_half};
use serde_json::json;
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::Instant;

/// What a run arms on, taken from the service when the request arrives.
pub struct ArmPlan {
    pub cfg: Arc<WireShock>,
    pub table: ChannelTable,
    pub station: StationPlan,
    pub scanner: Arc<dyn NiScanner>,
    /// The service's local data directory: the hardware lock lives here.
    pub data_root: PathBuf,
    pub bind: String,
    /// The run's law, resolved by the service from the catalog.
    pub law: Result<Arc<dyn ClassicalLawFactory>, MethodError>,
    /// The values the law reports, as its manifest declares them.
    pub law_values: Vec<DiagnosticSpec>,
    /// The operator's acknowledgement to arm past a feasibility exceedance.
    pub ack: Option<String>,
    /// The devices of the last scan, for the record's models and serial numbers.
    pub devices: Vec<hertzforge_hal::DiscoveredDevice>,
    /// Whether the record keeps the streams, and how many seconds of samples
    /// their buffers hold before blocks are dropped.
    pub streams: bool,
    pub stream_buffer_s: f64,
    /// The station frame, set by the station wrapper after every read.
    pub station_frame: Arc<std::sync::atomic::AtomicU64>,
}

/// A log line from an engine: its kind, its words and its structured facts for the
/// run's record.
pub type LogLine = (&'static str, String, Option<serde_json::Value>);

/// An armed station's facts.
pub struct Armed {
    pub fs_hz: f64,
    pub record_len: usize,
    pub station: StationRef,
    pub feasibility: (&'static str, String),
    /// Held while the run is live on hardware.
    pub lock: Option<hertzforge_station::lock::LockGuard>,
}

/// How an arm ended.
pub enum ArmOutcome {
    Armed(Armed),
    /// Feasibility exceeded and no acknowledgement was given.
    Blocked((&'static str, String)),
}

/// How identification ended.
pub enum Identified {
    /// Done: hold for review, or go on.
    Done { facts: IdentFacts, review: bool },
    /// The run is held before any pulse.
    Held {
        facts: Option<IdentFacts>,
        message: String,
    },
    /// A protection ended the run while it identified.
    Ended(EngineEnd),
}

/// The engine ended the run: its outcome, words and trip.
#[derive(Debug, Clone, PartialEq)]
pub struct EngineEnd {
    pub outcome: &'static str,
    pub message: String,
    pub trip: Option<Trip>,
}

/// How seeding the law ended.
pub enum Seeded {
    Ready(Prediction),
    Ended(EngineEnd),
}

/// What one fire (a pulse, a train or a burst) did.
#[derive(Default)]
pub struct Fired {
    pub rows: Vec<Row>,
    pub figures: Vec<PulseFigures>,
    /// The engine ended the run on it.
    pub end: Option<EngineEnd>,
}

/// A level move.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum LevelMove {
    /// One step, in dB.
    Step(f64),
    /// A level of the table, from 0.
    Rung(usize),
}

/// Where the ladder is.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Position {
    pub level_db: f64,
    pub rung: Option<usize>,
    pub at_level: u32,
    pub of_level: u32,
    pub passed: u64,
}

/// What a run's engine does. Every call is made on the run thread; a fire blocks it
/// for the whole record and reads [`Signals::cancel`] at every block.
pub trait ShockEngine: Send {
    /// Feasibility, the station, the arm gate and the grid at the rate the station
    /// programmed. Nothing is driven.
    fn arm(&mut self, plan: ArmPlan) -> Result<ArmOutcome, MethodError>;
    /// Identification: one cancellable fire.
    fn identify(&mut self) -> Result<Identified, MethodError>;
    /// Seed the law and predict the full-level drive.
    fn seed(&mut self) -> Result<Seeded, MethodError>;
    /// Fire one pulse at the present level.
    fn fire(&mut self) -> Result<Fired, MethodError>;
    /// Fire `count` pulses `spacing_s` apart at the present level, the drive in
    /// force.
    fn train(&mut self, count: u32, spacing_s: f64) -> Result<Fired, MethodError>;
    /// Fire the configured gunfire burst.
    fn burst(&mut self) -> Result<Fired, MethodError>;
    /// Move the level; the new level, dB.
    fn set_level(&mut self, to: LevelMove) -> Result<f64, MethodError>;
    /// The identified drive's peak at `level_db`, volts, once seeded.
    fn predicted_vpk_at(&self, level_db: f64) -> Option<f64>;
    /// The controlled stop: park, nothing more fires.
    fn stop(&mut self);
    /// The emergency stop.
    fn abort(&mut self, reason: &str);
    fn position(&self) -> Position;
    fn identification(&self) -> Option<IdentFigures>;
    /// The predicted full-level drive and response for the drive in force, once
    /// seeded; `None` leaves the state's prediction as the seed made it.
    fn prediction(&self) -> Option<Prediction> {
        None
    }
    fn law_values(&self) -> Vec<LawReading>;
    /// Unusable law calls in a row now.
    fn misses(&self) -> u32;
    /// Log lines since the last call, each with its facts for the record.
    fn take_log(&mut self) -> Vec<LogLine>;
    /// Let the station go after an arm the run refused (its record could not be
    /// written): nothing has been driven.
    fn release(&mut self) {}
    /// How many short plays looked for the identification's level before it.
    fn identification_steps(&self) -> usize {
        0
    }
    /// What the run's record says of the station armed, and its streams' links;
    /// taken once, after an arm.
    fn take_station_facts(&mut self) -> Option<StationFacts> {
        None
    }
    /// The identification as the record keeps it, once done.
    fn ident_record(&self) -> Option<IdentRecord> {
        None
    }
    /// The pre-run checks, once the identification is done (on the review hold,
    /// or where the run would have held for it).
    fn prerun_checks(&self) -> Vec<crate::prerun::Check> {
        vec![crate::prerun::none_apply("this run's engine")]
    }
    /// What the identification predicts of every input, once it is done.
    fn review(&self) -> Option<crate::review::Review> {
        None
    }
    /// Pulse `index`'s kinematics as the pulse store measured them.
    fn pulse_kinematics(&self, _index: u64) -> Option<PulseKinematics> {
        None
    }
    /// The reference's SRS at full level on the run's SRS grid: the frequencies
    /// and the values.
    fn reference_srs(&self) -> Option<(Vec<f64>, Vec<f64>)> {
        None
    }
    /// The frames of a pulse's record before the main pulse starts, as played.
    fn shot_pre_frames(&self) -> usize {
        0
    }
    /// When the device started the last pulse, as the controller stamped it once
    /// the station's clock ran: the moment the time between pulses is held from.
    /// `None` leaves the run thread its own moment of asking for the pulse.
    fn last_pulse_start(&self) -> Option<Instant> {
        None
    }
    /// How far ahead of a pulse's due time the run thread asks for it in `auto`:
    /// the controller brings the shot up (arms the station, commits the record)
    /// and waits out the rest of the time between pulses itself, so only the
    /// start lands on the due time. Zero asks at the due time.
    fn lead(&self) -> std::time::Duration {
        std::time::Duration::ZERO
    }
    /// Each pulse's bring-up since the last call, timed, by pulse index, for the
    /// service log. An engine that times nothing has none.
    fn take_bring_ups(&mut self) -> Vec<(u64, hertzforge_shock_common::BringUp)> {
        Vec::new()
    }
}

/// What an engine is built with: the run's signals and its progress cell, and the
/// simulator's pace.
#[derive(Clone)]
pub struct EngineContext {
    pub signals: Signals,
    pub progress: Arc<Progress>,
    /// Simulated seconds per wall second on the simulator; 0 runs unpaced.
    pub sim_speed: f64,
    /// The samples the run's plots show as the station plays.
    pub live: Arc<Live>,
}

/// Makes a run's engine.
pub type EngineFactory = Arc<dyn Fn(&EngineContext) -> Box<dyn ShockEngine> + Send + Sync>;

/// The engine a run uses when the service is given none: the controller's.
pub fn service_engine_factory() -> EngineFactory {
    Arc::new(|ctx| Box::new(ServiceEngine::new(ctx.clone())))
}

fn arm_refused(words: impl std::fmt::Display) -> MethodError {
    MethodError::named(
        ErrorCode::Refused,
        "arm_refused",
        format!("The station refused to arm: {words}"),
    )
}

fn fault(words: impl std::fmt::Display) -> MethodError {
    MethodError::internal(format!("the classical shock service failed: {words}"))
}

/// The wire's name of a pulse's origin.
pub fn origin_name(o: PulseOrigin) -> &'static str {
    match o {
        PulseOrigin::Ladder => "ladder",
        PulseOrigin::Train => "train",
        PulseOrigin::Gunfire => "gunfire",
    }
}

/// A controller pulse row on the wire.
pub fn row_of(p: &PulseRow) -> Row {
    let verdicts = match (p.envelope_pass, p.velocity_change_pass, p.substitution_pass) {
        (Some(e), Some(v), Some(s)) => Some((e, v, s)),
        _ => None,
    };
    Row {
        index: p.pulse,
        origin: origin_name(p.origin),
        scheduled_db: p.scheduled_level_db,
        commanded_db: p.commanded_db,
        limit_scale: p.drive_limit_scale,
        drive_vpk: p.drive_vpk.unwrap_or(f64::NAN),
        peak_g: p.peak_g,
        peak_ratio: p.peak_ratio.or_else(|| {
            p.peak_g
                .filter(|_| p.commanded_amplitude_g > 0.0)
                .map(|g| g / p.commanded_amplitude_g)
        }),
        error_pct: p.error_pct,
        velocity_change_ips: p.velocity_change_ips,
        velocity_change_ratio: p.velocity_change_ratio,
        verdicts,
        passed: p.tolerance_overall,
        srs: match (p.srs_bands_total, p.srs_bands_pass) {
            (Some(t), Some(ok)) => Some((t, ok)),
            _ => None,
        },
        at_s: p.at_wall_time_s,
        law: p.law.as_ref().map(|l| LawCall {
            used: l.used,
            miss: l.miss.as_ref().map(LawFault::reason),
            capped_bins: l.capped_bins,
            peak_capped: l.peak_capped,
            call_ms: l.call_ms,
        }),
    }
}

/// A level in words: "full level" at 0 dB, else its dB.
fn level_words(db: f64) -> String {
    if db.abs() < 1e-9 {
        "full level".to_owned()
    } else {
        format!("{} dB", crate::protocol::num(config::round(db, 2)))
    }
}

/// `x` to three significant digits, for words.
fn sig3(x: f64) -> serde_json::Value {
    crate::protocol::num(super::view::sig(x, 3))
}

/// The end message of a completed schedule. A limit that held full-level pulses under
/// full level is said in it: the schedule finished, but not at the level it asked for.
fn completed_message(svc: &Service) -> String {
    let full_db = svc.config().schedule.full_db();
    let report = svc.report_data();
    let mut words = completed_words(
        full_db,
        report
            .pulses
            .iter()
            .map(|p| (p.scheduled_level_db, p.drive_limit_scale)),
    );
    words.push_str(&full_level_pass_words(
        full_db,
        report
            .pulses
            .iter()
            .map(|p| (p.scheduled_level_db, p.tolerance_overall)),
    ));
    words
}

/// How many of the judged full-level pulses passed, when not all did: a schedule
/// that advances after its pulses finishes whatever they measured, and "the
/// schedule finished" alone read as a test passed (bench, 2026-12-13: 7 fired, 0
/// passed, "Completed"). Empty when every judged full-level pulse passed or none
/// was judged.
pub(crate) fn full_level_pass_words(
    full_db: f64,
    pulses: impl Iterator<Item = (f64, Option<bool>)>,
) -> String {
    let (judged, passed) = pulses
        .filter(|&(db, _)| db >= full_db - 1e-9)
        .filter_map(|(_, v)| v)
        .fold((0usize, 0usize), |(j, p), ok| (j + 1, p + usize::from(ok)));
    if judged == 0 || passed == judged {
        return String::new();
    }
    if passed == 0 {
        return format!(
            " None of the {judged} full-level pulses passed the tolerance: the test was not met."
        );
    }
    format!(" {passed} of the {judged} full-level pulses passed the tolerance.")
}

/// The words of a run whose schedule finished, for Classical and SRS Shock alike, from
/// each pulse's scheduled level and limit scale: a full-level pulse a limit held under
/// full level is named, since the test did not run at full level throughout.
pub(crate) fn completed_words(full_db: f64, pulses: impl Iterator<Item = (f64, f64)>) -> String {
    let held: Vec<f64> = pulses
        .filter(|&(db, scale)| db >= full_db - 1e-9 && scale < 1.0 - 1e-9)
        .map(|(_, scale)| 20.0 * scale.log10())
        .collect();
    if held.is_empty() {
        return "The schedule finished.".into();
    }
    let lowest = held.iter().copied().fold(f64::INFINITY, f64::min);
    format!(
        "The schedule finished, but a limit held {} of its full-level pulses under full level \
         (the lowest {} dB): the test did not run at full level throughout.",
        held.len(),
        crate::protocol::num(config::round(lowest, 2))
    )
}

/// Words for a run that did not converge at `level_db` while a limit held pulses there
/// under the level: those pulses count as tries, never as the level's pass, so without
/// these words the end reads as a law that could not correct. Empty when none was held.
fn held_words(svc: &Service, level_db: f64) -> String {
    let held = svc
        .report_data()
        .pulses
        .iter()
        .filter(|p| {
            (p.scheduled_level_db - level_db).abs() < 1e-9 && p.drive_limit_scale < 1.0 - 1e-9
        })
        .count();
    if held == 0 {
        return String::new();
    }
    format!(
        " A limit (the drive ceiling, the peak acceleration ceiling or a monitor) held {held} of \
         them under the level; a held pulse never counts as the level's pass."
    )
}

/// Words for a run that did not converge at `level_db` on a rig whose control channel
/// is noisy against that level's tolerance: read before the last pulse at that level
/// was judged, with nothing fired, the noise alone can leave the tolerance band, and
/// no correction of the law brings a pulse inside it. Empty when the noise is small
/// against the band, or there is too little quiet record to read it from.
fn noise_words(svc: &Service, level_db: f64) -> String {
    let report = svc.report_data();
    let Some(row) = report
        .pulses
        .iter()
        .rev()
        .find(|p| (p.scheduled_level_db - level_db).abs() < 1e-9)
    else {
        return String::new();
    };
    let Some(v) = svc.pulse_view(row.pulse) else {
        return String::new();
    };
    noise_sentence(
        &v.measured,
        v.band.start,
        v.band.upper.first().copied(),
        v.band.lower.first().copied(),
    )
}

/// The noise sentence from a measured record, the judged window's first sample and
/// the band's edges at that sample (the quiet window: zero plus and minus the
/// tolerance).
fn noise_sentence(
    measured: &[f64],
    band_start: i64,
    upper: Option<f64>,
    lower: Option<f64>,
) -> String {
    const QUIET_MIN: usize = 512;
    let quiet = usize::try_from(band_start).unwrap_or(0).min(measured.len());
    let (Some(hi), Some(lo)) = (upper, lower) else {
        return String::new();
    };
    let tol = 0.5 * (hi - lo);
    if quiet < QUIET_MIN || tol.is_nan() || tol <= 0.0 {
        return String::new();
    }
    let q = &measured[..quiet];
    let mean = q.iter().sum::<f64>() / q.len() as f64;
    let rms = (q.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / q.len() as f64).sqrt();
    // Peaks of about three times the rms are common in noise: past the band's
    // half-width, they alone fail the envelope.
    if 3.0 * rms <= tol {
        return String::new();
    }
    format!(
        " Before the pulse, with nothing fired, the control channel already read {} g rms of \
         noise, which alone reaches about {} g against a tolerance of plus or minus {} g at this \
         level, so a pulse this low may never pass on this rig. Start the schedule at a higher \
         level, or set When a Level Is Done to \"After its pulses\" so the low levels only shape \
         the drive.",
        sig3(rms),
        sig3(3.0 * rms),
        sig3(tol)
    )
}

/// A controller trip on the wire: the end it makes, its words and its trip.
/// `predicted_db` is the level a drive found over the abort at the seed names
/// (the top of an automatic schedule, the present manual level).
pub fn end_of_trip(t: &hertzforge_shock_host::TripRecord, predicted_db: f64) -> EngineEnd {
    let trip = |facts, pulse: u64, at: f64| {
        Some(Trip {
            facts,
            pulse,
            at_level_db: Some(at),
        })
    };
    let at = t.at_level_db;
    let aborted = |message: String, trip| EngineEnd {
        outcome: "aborted",
        message,
        trip,
    };
    match &t.kind {
        TripKind::Tolerance {
            pulse,
            envelope_pass,
            velocity_change_pass,
            error_frac,
            worst_deviation_frac_of_peak,
        } => aborted(
            format!(
                "Pulse {} failed the tolerance at {}.",
                pulse + 1,
                level_words(at)
            ),
            trip(
                TripFacts::Tolerance {
                    envelope_pass: *envelope_pass,
                    velocity_change_pass: *velocity_change_pass,
                    error_pct: 100.0 * error_frac.abs(),
                    worst_deviation_frac: *worst_deviation_frac_of_peak,
                },
                *pulse,
                at,
            ),
        ),
        TripKind::Kinematic {
            quantity,
            value,
            limit,
            pulse,
            predicted,
        } => aborted(
            if *predicted {
                format!(
                    "Pulse {} at {} would pass the shaker's {quantity}: {} predicted against \
                     {}. Nothing was fired for it.",
                    pulse + 1,
                    level_words(at),
                    sig3(*value),
                    sig3(*limit)
                )
            } else {
                format!(
                    "Pulse {} passed the shaker's {quantity}: {} against {}.",
                    pulse + 1,
                    sig3(*value),
                    sig3(*limit)
                )
            },
            trip(
                TripFacts::Kinematic {
                    axis: if quantity.contains("velocity") {
                        "velocity"
                    } else {
                        "displacement"
                    },
                    value: *value,
                    limit: *limit,
                    predicted: *predicted,
                },
                *pulse,
                at,
            ),
        ),
        TripKind::PreFireRefused { reason } => EngineEnd {
            outcome: "fault",
            message: format!("The pre-fire check refused to fire: {reason}"),
            trip: None,
        },
        TripKind::InputOverload(o) => aborted(
            sentence(&o.to_string()),
            trip(
                TripFacts::InputOverload {
                    channel: o.channel,
                    value: o.value,
                    limit: o.limit,
                },
                t.at_pulse,
                at,
            ),
        ),
        TripKind::OperatorAbort { .. } => EngineEnd {
            outcome: "operator_abort",
            message: "An abort command aborted the run.".into(),
            trip: None,
        },
        TripKind::Overshoot {
            pulse,
            peak_ratio,
            limit_ratio,
        } => aborted(
            format!(
                "Pulse {} overshot at {}: its peak was {} of the commanded peak, over the {} \
                 that aborts.",
                pulse + 1,
                level_words(at),
                sig3(*peak_ratio),
                sig3(*limit_ratio)
            ),
            trip(
                TripFacts::Overshoot {
                    peak_ratio: *peak_ratio,
                    limit_ratio: *limit_ratio,
                },
                *pulse,
                at,
            ),
        ),
        TripKind::DriveVpk {
            pulse,
            vpk,
            abort_vpk,
            predicted,
        } => {
            let level = if *predicted { predicted_db } else { at };
            let v = crate::protocol::num(config::round(*vpk, 3));
            let a = crate::protocol::num(config::round(*abort_vpk, 3));
            aborted(
                if *predicted {
                    format!(
                        "The identified drive needs {v} V pk at {}; the drive abort is {a} V pk. \
                         Nothing was fired.",
                        level_words(level)
                    )
                } else {
                    format!(
                        "Pulse {}'s drive would have been {v} V pk at {}, over the {a} V pk drive \
                         abort; it was not played.",
                        pulse + 1,
                        level_words(level)
                    )
                },
                trip(
                    TripFacts::DriveVpk {
                        vpk: *vpk,
                        abort_vpk: *abort_vpk,
                        predicted: *predicted,
                    },
                    *pulse,
                    level,
                ),
            )
        }
        TripKind::Divergence {
            pulse,
            pulses,
            error_pct,
        } => aborted(
            format!(
                "The error rose on {pulses} pulses in a row at {}; pulse {} was {} % off the \
                 reference.",
                level_words(at),
                pulse + 1,
                sig3(*error_pct)
            ),
            trip(
                TripFacts::Divergence {
                    pulses: *pulses,
                    error_pct: *error_pct,
                },
                *pulse,
                at,
            ),
        ),
        TripKind::NotConverged { limit, pulses } => EngineEnd {
            outcome: "not_converged",
            message: match limit {
                ConvergenceLimit::PerLevel => format!(
                    "{pulses} pulses at {} without a pass; the run did not converge.",
                    level_words(at)
                ),
                ConvergenceLimit::Run => {
                    format!("The run's limit of {pulses} pulses came before the schedule finished.")
                }
            },
            trip: trip(
                TripFacts::NotConverged {
                    limit: limit.as_str(),
                    pulses: *pulses,
                },
                t.at_pulse.saturating_sub(1),
                at,
            ),
        },
        TripKind::LawFault { fault, consecutive } => EngineEnd {
            outcome: "law_fault",
            message: if t.at_pulse == 0 {
                format!("The control law's first drive was not usable: {fault}. Nothing was fired.")
            } else {
                format!(
                    "The control law gave no usable drive {consecutive} times in a row: {fault}. \
                     Nothing more was fired."
                )
            },
            trip: trip(
                TripFacts::LawFault {
                    reason: fault.reason(),
                    consecutive: *consecutive,
                },
                t.at_pulse,
                at,
            ),
        },
    }
}

// ---------------------------------------------------------------------------------
// The controller's engine.
// ---------------------------------------------------------------------------------

type Service = ClassicalShockService<BackendPulseFirer<Box<dyn Backend>>>;

/// The controller's classical shock service over the station's backend.
///
/// The controller keeps its own cancel flag rather than the run's: it raises its
/// flag itself when it ends a run (a trip, a hold), while the run's flag means the
/// operator or the service asked, and the run thread reads it that way. The run's
/// flag reaches the controller's at every block of a fire and every poll of a wait.
pub struct ServiceEngine {
    ctx: EngineContext,
    svc: Option<Service>,
    cfg: Option<Arc<WireShock>>,
    /// The table the run armed with.
    table: Option<ChannelTable>,
    reference: Option<Reference>,
    /// The values the law reports, as its manifest declares them.
    law_values: Vec<DiagnosticSpec>,
    /// The control channel's unit.
    unit: String,
    rows_seen: usize,
    log_seen: usize,
    log: Vec<LogLine>,
    /// Each pulse's bring-up not yet in the service log.
    bring_ups: Vec<(u64, hertzforge_shock_common::BringUp)>,
    /// What the record says of the station armed, until the run takes it.
    station_facts: Option<StationFacts>,
}

impl ServiceEngine {
    pub fn new(ctx: EngineContext) -> ServiceEngine {
        ServiceEngine {
            ctx,
            svc: None,
            cfg: None,
            table: None,
            reference: None,
            law_values: Vec::new(),
            unit: "g".into(),
            rows_seen: 0,
            log_seen: 0,
            log: Vec::new(),
            bring_ups: Vec::new(),
            station_facts: None,
        }
    }

    fn svc(&mut self) -> Result<&mut Service, MethodError> {
        self.svc
            .as_mut()
            .ok_or_else(|| fault("the run lost its station"))
    }

    /// The level a drive over the abort at the seed is predicted at: the top of an
    /// automatic schedule, the present manual level.
    fn predicted_db(&self) -> f64 {
        match &self.svc {
            Some(s) if s.config().schedule.mode == ShockRunMode::Auto => {
                s.config().schedule.full_db()
            }
            Some(s) => s.current_level_db(),
            None => 0.0,
        }
    }

    /// How the controller ended the run, when it has.
    fn ended(&self) -> Option<EngineEnd> {
        let svc = self.svc.as_ref()?;
        match svc.state() {
            RunState::Aborted | RunState::NotConverged => Some(
                svc.trip()
                    .map(|t| {
                        let mut end = end_of_trip(t, self.predicted_db());
                        if svc.state() == RunState::NotConverged {
                            end.message.push_str(&held_words(svc, t.at_level_db));
                            end.message.push_str(&noise_words(svc, t.at_level_db));
                        }
                        end
                    })
                    .unwrap_or_else(|| EngineEnd {
                        outcome: "fault",
                        message: "The controller ended the run without a trip record.".into(),
                        trip: None,
                    }),
            ),
            RunState::Stopped if svc.status().ladder_completed => Some(EngineEnd {
                outcome: "completed",
                message: completed_message(svc),
                trip: None,
            }),
            _ => None,
        }
    }

    /// The rows and figures fired since the last look, and the end the
    /// controller's state says.
    fn collect(&mut self) -> Fired {
        self.ctx.progress.end();
        let Some(svc) = self.svc.as_mut() else {
            return Fired::default();
        };
        // The controller's own capture never runs here (the run's record is the
        // one way a classical shock run records), so its law-call records have
        // nowhere to go and are let go rather than held for the whole run.
        let _ = svc.drain_law_records();
        let Some(svc) = self.svc.as_ref() else {
            return Fired::default();
        };
        let report = svc.report_data();
        let mut out = Fired::default();
        for p in report.pulses.iter().skip(self.rows_seen) {
            out.rows.push(row_of(p));
            out.figures.push(self.figures_of(svc, p));
            if let Some(b) = p.bring_up {
                self.bring_ups.push((p.pulse, b));
            }
        }
        self.rows_seen = report.pulses.len();
        forward_log(&mut self.log_seen, &mut self.log, svc);
        out.end = self.ended();
        out
    }

    /// One pulse's figures, from the controller's view of it: the reference at the
    /// level fired, its band, the measured pulse and the drive as played, on the
    /// shown part of the record.
    fn figures_of(&self, svc: &Service, p: &PulseRow) -> PulseFigures {
        let fs = svc.fs_hz();
        let Some(v) = svc.pulse_view(p.pulse) else {
            // Not measured: the reference at the level fired alone.
            let scale = 10f64.powf(p.commanded_db / 20.0);
            let time = self.reference.as_ref().map_or_else(
                || TimeFigures {
                    start: 0,
                    fs_hz: fs,
                    reference: Vec::new(),
                    band: None,
                    measured: None,
                },
                |r| r.figures(scale),
            );
            return PulseFigures {
                time,
                drive: Vec::new(),
                velocity: None,
                displacement: None,
                srs: None,
                spectrum: None,
            };
        };
        let main = svc
            .grid_reference()
            .map_or(v.band.main_start.max(0) as usize, |(_, s, _)| s);
        let end = self
            .reference
            .as_ref()
            .map_or(v.reference.len(), |r| r.shown().1)
            .min(v.reference.len())
            .min(v.measured.len());
        let cut = |x: &[f64]| x[..end.min(x.len())].to_vec();
        let reference = cut(&v.reference);
        let measured = cut(&v.measured);
        let band = {
            let b0 = v.band.start;
            let lo = b0.max(0);
            let hi = (b0 + v.band.upper.len() as i64).min(end as i64);
            (lo < hi).then(|| Band {
                start: lo as usize,
                hi: v.band.upper[(lo - b0) as usize..(hi - b0) as usize].to_vec(),
                lo: v.band.lower[(lo - b0) as usize..(hi - b0) as usize].to_vec(),
            })
        };
        let rk = pulse_kinematic_series(&reference, fs);
        let mk = pulse_kinematic_series(&measured, fs);
        let srs = p
            .store_seq
            .and_then(|s| svc.pulse_store().get(s))
            .map(|rec| {
                let r = srs_analyze(&v.reference, fs, &rec.srs_freqs, DEFAULT_SRS_Q);
                let tol = 10f64.powf(svc.config().srs_band_tol_db / 20.0);
                SrsFigures {
                    freqs_hz: rec.srs_freqs.clone(),
                    band_hi: r.iter().map(|x| x * tol).collect(),
                    band_lo: r.iter().map(|x| x / tol).collect(),
                    reference: r,
                    measured: Some(rec.srs.clone()),
                }
            });
        let spectrum = self.cfg.as_deref().and_then(|c| {
            let (lo, hi) = c.band_hz;
            let n = v.reference.len().min(v.measured.len());
            let r = rfft_half(&v.reference[..n]).ok()?;
            let y = rfft_half(&v.measured[..n]).ok()?;
            let df = fs / n as f64;
            let bins: Vec<usize> = (1..r.len().min(y.len()))
                .filter(|&k| (lo..=hi).contains(&(k as f64 * df)))
                .collect();
            Some((
                bins.iter().map(|&k| k as f64 * df).collect(),
                bins.iter().map(|&k| abs(r[k])).collect(),
                bins.iter().map(|&k| abs(y[k])).collect(),
            ))
        });
        PulseFigures {
            time: TimeFigures {
                start: -(main as i64),
                fs_hz: fs,
                reference,
                band,
                measured: Some(measured),
            },
            drive: cut(&v.drive),
            velocity: Some((rk.velocity_ips, mk.velocity_ips)),
            displacement: Some((rk.disp_in, mk.disp_in)),
            srs,
            spectrum,
        }
    }
}

/// The controller's events since `seen`, as log lines.
fn forward_log(seen: &mut usize, log: &mut Vec<LogLine>, svc: &Service) {
    use hertzforge_shock_host::service::report::EventKind;
    let level = |db: f64| crate::protocol::num(config::round(db, 2));
    let events = svc.log().events();
    for e in events.iter().skip(*seen) {
        let line = match &e.kind {
            EventKind::Note { text } => Some(("note", text.clone(), None)),
            EventKind::PulseFired {
                pulse,
                scheduled_level_db,
                commanded_db,
                measured,
                peak_g,
                velocity_change_ips,
                tolerance_pass,
            } => Some((
                "pulse",
                format!(
                    "pulse {} at {} dB: {}",
                    pulse + 1,
                    level(*commanded_db),
                    match (peak_g, tolerance_pass) {
                        (Some(g), Some(true)) => format!("{} g, passed", sig3(*g)),
                        (Some(g), Some(false)) => format!("{} g, failed", sig3(*g)),
                        (Some(g), None) => format!("{} g", sig3(*g)),
                        (None, _) => "not measured".to_owned(),
                    }
                ),
                Some(json!({
                    "pulse": pulse, "level_db": commanded_db,
                    "scheduled_db": scheduled_level_db, "measured": measured,
                    "peak_g": peak_g, "velocity_change_ips": velocity_change_ips,
                    "passed": tolerance_pass,
                })),
            )),
            EventKind::LawCalled {
                pulse,
                used: false,
                reason,
                detail,
                ..
            } => Some((
                "law",
                format!(
                    "{} was not used ({}){}",
                    if *pulse == 0 {
                        "the law's first drive".to_owned()
                    } else {
                        format!("the law's drive after pulse {pulse}")
                    },
                    reason.as_deref().unwrap_or("unusable"),
                    detail
                        .as_deref()
                        .map_or_else(String::new, |d| format!(": {d}"))
                ),
                Some(
                    json!({"after_pulses": pulse, "used": false, "reason": reason,
                            "detail": detail}),
                ),
            )),
            EventKind::Identified {
                coherence_mean,
                trusted_bins,
                band_energy,
                drive_vpk,
                ..
            } => Some((
                "note",
                format!(
                    "identified: mean coherence {:.3}, {trusted_bins} trusted bins covering {:.1}% \
                     of the reference's energy, drive peak {:.3} V",
                    coherence_mean,
                    100.0 * band_energy,
                    drive_vpk
                ),
                Some(json!({"identified": true, "coherence_mean": coherence_mean,
                            "trusted_bins": trusted_bins, "band_energy": band_energy,
                            "drive_vpk": drive_vpk})),
            )),
            EventKind::DriveLimitAction {
                pulse,
                phase,
                scale,
                reason,
            } => Some((
                "note",
                format!(
                    "drive limit ({phase}) on pulse {}: scale {:.3}, {reason}",
                    pulse + 1,
                    scale
                ),
                Some(json!({"drive_limit": phase, "pulse": pulse, "scale": scale,
                            "reason": reason})),
            )),
            EventKind::ToleranceAlarm {
                pulse,
                error_frac,
                worst_deviation_frac_of_peak,
            } => Some((
                "alarm",
                format!(
                    "pulse {} out of tolerance: {:.1}% velocity-change error",
                    pulse + 1,
                    100.0 * error_frac.abs()
                ),
                Some(
                    json!({"pulse": pulse, "velocity_change_error_pct": 100.0 * error_frac.abs(),
                            "worst_deviation_frac": worst_deviation_frac_of_peak}),
                ),
            )),
            EventKind::DriverWarning { text, .. } => {
                Some(("note", format!("driver: {text}"), None))
            }
            EventKind::RateAdopted {
                requested_hz,
                actual_hz,
                ..
            } => Some((
                "station",
                format!("the device runs at {actual_hz} Hz (asked for {requested_hz} Hz)"),
                Some(json!({"requested_hz": requested_hz, "actual_hz": actual_hz})),
            )),
            _ => None,
        };
        if let Some(l) = line {
            log.push(l);
        }
    }
    *seen = events.len();
}

fn ident_facts(s: &IdentificationSummary) -> IdentFacts {
    IdentFacts {
        drive_vrms: s.drive_vrms,
        drive_vpk: s.drive_vpk,
        coherence_mean: s.coherence_mean,
        min_mean_coherence: s.min_mean_coherence,
        passed: s.passed,
    }
}

/// A controller prediction on the wire.
fn prediction_of(p: &DrivePrediction) -> Prediction {
    Prediction {
        drive_vpk: p.drive_vpk,
        drive_vpk_ceiling: p.drive_vpk_ceiling,
        drive_vpk_abort: p.drive_vpk_abort,
        response_peak_g: p.response_peak_g,
        velocity_pk_ips: p.velocity_pk_ips,
        displacement_pk_pk_in: p.displacement_pk_pk_in,
    }
}

/// A fire the operator or the service stopped is not a fault: the run thread
/// ends the run on its signal.
fn fired_or_cancelled<T>(
    r: Result<T, hertzforge_shock_host::ServiceError>,
) -> Result<(), MethodError> {
    match r {
        Ok(_) | Err(hertzforge_shock_host::ServiceError::Cancelled { .. }) => Ok(()),
        Err(e) => Err(fault(e)),
    }
}

impl ShockEngine for ServiceEngine {
    fn arm(&mut self, plan: ArmPlan) -> Result<ArmOutcome, MethodError> {
        let law = plan.law?;
        let mut cfg = plan.cfg.build();
        // The run thread holds for review itself (the protocol's hold) and calls
        // the seed when it is over, so the controller always stops there.
        if let Some(c) = cfg.control.as_mut() {
            c.review_hold = true;
        }
        let built = station::build(&plan.station, &*plan.scanner)?;
        let hardware = built.station.is_hardware();
        let lock = if hardware {
            Some(
                crate::station::acquire_hardware(
                    &plan.data_root,
                    &plan.bind,
                    &built.provenance.station_label,
                )
                .map_err(|e| match e {
                    hertzforge_station::lock::LockError::Held(h) => MethodError::named(
                        ErrorCode::Refused,
                        "hardware_busy",
                        format!(
                            "Another program holds the station's hardware: {}",
                            h.advice()
                        ),
                    )
                    .with_detail(json!({"holder": h.advice()})),
                    hertzforge_station::lock::LockError::Io(m) => arm_refused(m),
                })?,
            )
        } else {
            None
        };
        let class = built.station;
        let provenance = built.provenance.clone();
        // The streams are taken where the station's blocks pass: every input as
        // read and the drive as the device accepted it, a shot per start. Their
        // buffers are made here, before anything runs.
        let caps = built.backend.caps();
        let buffers = if plan.streams {
            crate::random::record::tap_buffers(plan.cfg.fs_hz, plan.stream_buffer_s)
        } else {
            1
        };
        let (inputs_tap, inputs_link) = crate::record::tap::pair(
            crate::random::record::input_rows(&plan.table).len(),
            crate::random::record::TAP_BLOCK_FRAMES,
            buffers,
        );
        let (drives_tap, drives_link) = crate::record::tap::pair(
            crate::random::record::drive_rows(&plan.table).len(),
            crate::random::record::TAP_BLOCK_FRAMES,
            buffers,
        );
        let backend = ShotRecording::wrap(
            built.backend,
            inputs_tap,
            drives_tap,
            plan.station_frame.clone(),
        );
        let backend = Watched::wrap(backend, self.ctx.live.clone());
        self.station_facts = Some(StationFacts {
            source: station::source_of(class),
            station: crate::random::record::station_member(
                class,
                &provenance,
                &plan.devices,
                &caps,
            ),
            sim: crate::random::record::sim_value(&plan.station, class),
            build: crate::random::record::build_value(provenance.core_build),
            output_latency: match &caps.output_buffer {
                Some(b) => json!({"frames": b.min_lookahead_frames, "how": "declared"}),
                None => json!({"frames": null, "how": "unknown"}),
            },
            links: Some((inputs_link, drives_link)),
        });
        self.unit = plan
            .table
            .channels
            .iter()
            .find(|c| c.enabled && c.role == ChannelRole::Control)
            .map_or_else(|| "g".to_owned(), |c| crate::table::unit_name(&c.units));
        self.table = Some(plan.table.clone());
        let firer =
            BackendPulseFirer::new(backend, plan.table.clone(), class).map_err(arm_refused)?;
        let mut svc = ClassicalShockService::new(cfg, plan.table, firer, None)
            .map_err(arm_refused)?
            .with_law_factory(law);
        let own = svc.cancel_flag();
        let asked = self.ctx.signals.cancel.clone();
        let progress = self.ctx.progress.clone();
        let speed = self.ctx.sim_speed;
        let fs = plan.cfg.fs_hz;
        let paced = !hardware && speed > 0.0;
        // On the simulator a fire is paced to `speed` times real time from its own
        // first block, as Random's is.
        let mut t0: Option<Instant> = None;
        let bridge = own.clone();
        let asked_fire = asked.clone();
        svc.set_block_observer(Box::new(move |done, of| {
            if asked_fire.load(Ordering::SeqCst) {
                bridge.store(true, Ordering::SeqCst);
            }
            if progress.now().is_none() {
                progress.start(of as u64);
            }
            progress.block(done as u64, of as u64);
            if done >= of {
                progress.end();
            }
            if paced {
                let start = *t0.get_or_insert_with(Instant::now);
                if done >= of {
                    t0 = None;
                }
                let ahead = done as f64 / fs / speed - start.elapsed().as_secs_f64();
                if ahead > 0.005 {
                    std::thread::sleep(std::time::Duration::from_secs_f64(ahead.min(0.25)));
                }
            }
        }));
        svc.set_wait_observer(Box::new(move |_left| {
            if asked.load(Ordering::SeqCst) {
                own.store(true, Ordering::SeqCst);
            }
        }));
        let feas = svc.assess_feasibility().map_err(arm_refused)?;
        let verdict = config::verdict(&feas);
        if svc.state() == RunState::FeasibilityBlocked {
            match &plan.ack {
                Some(a) => svc.arm_with_override(a).map_err(arm_refused)?,
                None => return Ok(ArmOutcome::Blocked(verdict)),
            }
        } else {
            svc.arm().map_err(arm_refused)?;
        }
        let adopted = svc.fs_hz();
        let reference = preview::reference(
            &plan.cfg.pulse(),
            plan.cfg.standard,
            adopted,
            Some((plan.cfg.band_hz.0, plan.cfg.sysid_nfft as usize)),
        );
        let table = self.table.clone().unwrap_or_default();
        let mut limited: Vec<u32> = plan.cfg.monitors.iter().map(|m| m.channel).collect();
        if plan.cfg.peak_accel_g.is_some() {
            let control = crate::random::record::input_rows(&table)
                .into_iter()
                .find(|c| c.role == ChannelRole::Control);
            limited.extend(control.map(|c| c.index));
        }
        self.ctx
            .live
            .arm(&table, &limited, adopted, plan.cfg.band_hz);
        let record_len = reference.record_len;
        self.reference = Some(reference);
        self.cfg = Some(plan.cfg.clone());
        self.law_values = plan.law_values;
        forward_log(&mut self.log_seen, &mut self.log, &svc);
        self.svc = Some(svc);
        Ok(ArmOutcome::Armed(Armed {
            fs_hz: adopted,
            record_len,
            station: StationRef {
                kind: plan.station.kind(),
                class: class_name(class),
                devices: provenance
                    .device_ids
                    .iter()
                    .cloned()
                    .zip(provenance.serials.iter().cloned())
                    .collect(),
            },
            feasibility: verdict,
            lock,
        }))
    }

    fn identify(&mut self) -> Result<Identified, MethodError> {
        let review = self
            .cfg
            .as_deref()
            .ok_or_else(|| fault("the run is not armed"))?
            .review;
        let (how, late) = {
            let svc = self.svc()?;
            let how = svc.config().control.as_ref().map(|c| c.sysid.clone());
            (how, svc.identification_late_max())
        };
        let fs_hz = self.svc()?.fs_hz();
        let heard = how.map(|how| self.ctx.live.identify(Estimator::blocks(how, fs_hz, late)));
        let state = self.svc()?.identify();
        drop(heard);
        self.ctx.progress.end();
        let state = match state {
            Ok(s) => s,
            // The station did as asked; the article needs more drive than the ceiling
            // allows. Nothing was identified and nothing fires.
            Err(e @ hertzforge_shock_host::ServiceError::IdentificationLevel { .. }) => {
                return Ok(Identified::Held {
                    facts: None,
                    message: sentence(&e.to_string()),
                })
            }
            Err(e) => return Err(fault(e)),
        };
        let svc = self
            .svc
            .as_ref()
            .ok_or_else(|| fault("the run lost its station"))?;
        forward_log(&mut self.log_seen, &mut self.log, svc);
        let status = svc.status();
        let facts = status.identification.as_ref().map(ident_facts);
        match state {
            RunState::AwaitingReview => Ok(Identified::Done {
                facts: facts.ok_or_else(|| fault("identification left no summary"))?,
                review,
            }),
            RunState::Held => Ok(Identified::Held {
                facts,
                message: status.held.map_or_else(
                    || "Identification held the run.".to_owned(),
                    |h| sentence(&h.to_string()),
                ),
            }),
            RunState::Aborted => {
                Ok(Identified::Ended(self.ended().ok_or_else(|| {
                    fault("identification ended the run without a trip")
                })?))
            }
            // A cancel ends identification `Stopped`; the run thread ends the run on
            // its signal before it reads this.
            other => Err(fault(format!("identification ended in {other:?}"))),
        }
    }

    fn seed(&mut self) -> Result<Seeded, MethodError> {
        let state = self.svc()?.proceed().map_err(fault)?;
        let svc = self
            .svc
            .as_ref()
            .ok_or_else(|| fault("the run lost its station"))?;
        forward_log(&mut self.log_seen, &mut self.log, svc);
        if let Some(end) = self.ended() {
            return Ok(Seeded::Ended(end));
        }
        if state != RunState::Firing {
            return Err(fault(format!("the law's seed left the run in {state:?}")));
        }
        let p = svc
            .status()
            .prediction
            .ok_or_else(|| fault("the law's seed made no prediction"))?;
        Ok(Seeded::Ready(prediction_of(&p)))
    }

    fn fire(&mut self) -> Result<Fired, MethodError> {
        let go = self.ctx.signals.go.clone();
        fired_or_cancelled(self.svc()?.fire_next_pulse_cancellable(Some(&go)))?;
        let mut fired = self.collect();
        if fired.end.is_none() {
            let completed = self.svc.as_ref().is_some_and(|s| {
                s.config().schedule.mode == ShockRunMode::Auto && s.status().ladder_completed
            });
            if completed {
                let _ = self.svc()?.stop();
                fired.end = Some(EngineEnd {
                    outcome: "completed",
                    message: completed_message(self.svc()?),
                    trip: None,
                });
            }
        }
        Ok(fired)
    }

    fn train(&mut self, count: u32, spacing_s: f64) -> Result<Fired, MethodError> {
        let go = self.ctx.signals.go.clone();
        fired_or_cancelled(
            self.svc()?
                .fire_train_cancellable(TrainSpec::delayed(count, spacing_s), Some(&go)),
        )?;
        Ok(self.collect())
    }

    fn burst(&mut self) -> Result<Fired, MethodError> {
        let go = self.ctx.signals.go.clone();
        fired_or_cancelled(self.svc()?.fire_gunfire_burst_cancellable(Some(&go)))?;
        Ok(self.collect())
    }

    fn set_level(&mut self, to: LevelMove) -> Result<f64, MethodError> {
        let svc = self.svc()?;
        let r = match to {
            LevelMove::Step(d) if d > 0.0 => svc.step_up(),
            LevelMove::Step(_) => svc.step_down(),
            LevelMove::Rung(i) => svc.jump_to_level(i),
        };
        r.map_err(|e| match e {
            hertzforge_shock_host::ServiceError::DriveCeiling {
                level_db,
                vpk,
                abort_vpk,
            } => MethodError::named(
                ErrorCode::Refused,
                "drive_ceiling",
                format!(
                    "The identified drive needs {} V pk at {} dB; the drive abort is {} V pk.",
                    crate::protocol::num(config::round(vpk, 3)),
                    crate::protocol::num(config::round(level_db, 2)),
                    crate::protocol::num(abort_vpk)
                ),
            )
            .with_detail(json!({
                "vpk": crate::protocol::num(config::round(vpk, 4)),
                "abort_vpk": crate::protocol::num(abort_vpk),
                "level_db": crate::protocol::num(config::round(level_db, 2)),
            })),
            other => MethodError::named(ErrorCode::Refused, "wrong_state", other.to_string()),
        })
    }

    fn predicted_vpk_at(&self, level_db: f64) -> Option<f64> {
        self.svc.as_ref()?.predicted_drive_vpk_at(level_db)
    }

    fn stop(&mut self) {
        if let Some(svc) = self.svc.as_mut() {
            let _ = svc.stop();
        }
    }

    fn abort(&mut self, reason: &str) {
        if let Some(svc) = self.svc.as_mut() {
            let _ = svc.abort_with_reason(reason);
        }
    }

    fn position(&self) -> Position {
        let Some(svc) = self.svc.as_ref() else {
            return Position::default();
        };
        let st = svc.status();
        let schedule = &svc.config().schedule;
        let on_table = schedule
            .table_db
            .get(st.level_index)
            .is_some_and(|l| (l - st.current_level_db).abs() < 1e-9);
        Position {
            level_db: st.current_level_db,
            rung: on_table.then_some(st.level_index),
            at_level: st.pulses_at_level,
            of_level: if schedule.mode == ShockRunMode::Auto {
                schedule.pulses_for(st.level_index)
            } else {
                0
            },
            passed: st.pulses_passed,
        }
    }

    fn identification(&self) -> Option<IdentFigures> {
        let svc = self.svc.as_ref()?;
        let cfg = self.cfg.as_deref()?;
        let v = svc.identification_view()?;
        let (lo, hi) = cfg.band_hz;
        let mut f = IdentFigures {
            freqs_hz: Vec::new(),
            gain: Vec::new(),
            phase_deg: Vec::new(),
            coherence: Vec::new(),
            trusted: Vec::new(),
            floor: cfg.coherence_floor,
            unit: self.unit.clone(),
        };
        for (k, (&g, &ph)) in v.h_mag.iter().zip(&v.h_phase).enumerate().skip(1) {
            let fk = k as f64 * v.df_hz;
            if fk < lo || fk > hi {
                continue;
            }
            f.freqs_hz.push(fk);
            f.gain.push(g);
            f.phase_deg.push(ph.to_degrees());
            f.coherence.push(v.coherence.get(k).copied().unwrap_or(0.0));
            let on_grid = (fk / v.grid_df_hz).round() as usize;
            f.trusted
                .push(v.trusted.get(on_grid).copied().unwrap_or(false));
        }
        Some(f)
    }

    fn prediction(&self) -> Option<Prediction> {
        self.svc
            .as_ref()?
            .status()
            .prediction
            .as_ref()
            .map(prediction_of)
    }

    fn law_values(&self) -> Vec<LawReading> {
        let Some(law) = self.svc.as_ref().and_then(|s| s.status().law) else {
            return Vec::new();
        };
        law.values
            .iter()
            .map(|v| {
                let d = self.law_values.iter().find(|d| d.key == v.key);
                LawReading {
                    label: d.map_or_else(|| v.key.clone(), |d| d.label.clone()),
                    value: v.value,
                    unit: d.map_or_else(String::new, |d| d.unit.clone()),
                }
            })
            .collect()
    }

    fn misses(&self) -> u32 {
        self.svc
            .as_ref()
            .and_then(|s| s.status().law)
            .map_or(0, |l| l.misses_in_a_row)
    }

    fn take_log(&mut self) -> Vec<LogLine> {
        std::mem::take(&mut self.log)
    }

    fn release(&mut self) {
        if let Some(mut svc) = self.svc.take() {
            let _ = svc.stop();
        }
    }

    fn take_station_facts(&mut self) -> Option<StationFacts> {
        self.station_facts.take()
    }

    fn review(&self) -> Option<crate::review::Review> {
        let found = self.svc.as_ref()?.review()?;
        Some(super::review::review(&found, self.table.as_ref()?))
    }

    fn prerun_checks(&self) -> Vec<crate::prerun::Check> {
        // A run with no closed loop (no identification, or no reference on the
        // pulse's grid) has nothing to check, and says so.
        let none = || {
            vec![crate::prerun::none_apply(
                "this run: it has no identification to check the pulse against",
            )]
        };
        let (Some(svc), Some(cfg)) = (self.svc.as_ref(), self.cfg.as_deref()) else {
            return none();
        };
        let (Some(v), Some((reference, _, _))) = (svc.identification_view(), svc.grid_reference())
        else {
            return none();
        };
        let ident = crate::prerun::shock::IdentLines {
            df_hz: v.df_hz,
            coherence: &v.coherence,
            band_hz: cfg.band_hz,
        };
        let mut checks = vec![crate::prerun::shock::pulse_coverage(
            reference,
            svc.fs_hz(),
            &v.trusted,
            &ident,
            cfg.min_band_energy,
        )];
        if let Some((vpk, level_db)) = svc.review_drive_vpk() {
            checks.push(crate::prerun::shock::pulse_headroom(
                vpk,
                level_db,
                cfg.drive_vpk_ceiling,
                cfg.drive_vpk_abort,
            ));
        }
        checks
    }

    fn ident_record(&self) -> Option<IdentRecord> {
        let svc = self.svc.as_ref()?;
        let cfg = self.cfg.as_deref()?;
        let v = svc.identification_view()?;
        let (lo, hi) = cfg.band_hz;
        let bins: Vec<usize> = (1..v.h_mag.len().min(v.h_phase.len()))
            .filter(|&k| (lo..=hi).contains(&(k as f64 * v.df_hz)))
            .collect();
        let first = *bins.first()?;
        Some(IdentRecord {
            first_hz: first as f64 * v.df_hz,
            df_hz: v.df_hz,
            h: bins
                .iter()
                .map(|&k| {
                    (
                        v.h_mag[k] * v.h_phase[k].cos(),
                        v.h_mag[k] * v.h_phase[k].sin(),
                    )
                })
                .collect(),
            coherence: bins
                .iter()
                .map(|&k| v.coherence.get(k).copied().unwrap_or(0.0))
                .collect(),
            trusted: bins
                .iter()
                .map(|&k| {
                    let on_grid = (k as f64 * v.df_hz / v.grid_df_hz).round() as usize;
                    v.trusted.get(on_grid).copied().unwrap_or(false)
                })
                .collect(),
        })
    }

    fn pulse_kinematics(&self, index: u64) -> Option<PulseKinematics> {
        let svc = self.svc.as_ref()?;
        let report = svc.report_data();
        let row = report.pulses.iter().find(|p| p.pulse == index)?;
        let rec = svc.pulse_store().get(row.store_seq?)?;
        Some(PulseKinematics {
            peak: rec.kinematics.peak_accel_g,
            peak_velocity_ips: rec.kinematics.peak_velocity_ips,
            displacement_pk_pk_in: rec.kinematics.pk_pk_disp_in,
        })
    }

    fn reference_srs(&self) -> Option<(Vec<f64>, Vec<f64>)> {
        let svc = self.svc.as_ref()?;
        let (reference, _, _) = svc.grid_reference()?;
        let freqs = svc.srs_freqs().to_vec();
        if freqs.is_empty() {
            return None;
        }
        let values = srs_analyze(reference, svc.fs_hz(), &freqs, DEFAULT_SRS_Q);
        Some((freqs, values))
    }

    fn identification_steps(&self) -> usize {
        self.svc.as_ref().map_or(0, Service::identification_steps)
    }

    fn shot_pre_frames(&self) -> usize {
        self.svc
            .as_ref()
            .and_then(|s| s.grid_reference())
            .map_or(0, |(_, main_start, _)| main_start)
    }

    fn last_pulse_start(&self) -> Option<Instant> {
        // The age first, then the instant: the instant read after the age can
        // only make the start later, never earlier, so a countdown from it is
        // never short.
        let age = self.svc.as_ref()?.since_last_pulse_start_s()?;
        Instant::now().checked_sub(std::time::Duration::from_secs_f64(age))
    }

    fn lead(&self) -> std::time::Duration {
        crate::pulse::rails::lead_for(self.svc.as_ref().and_then(|s| s.last_bring_up()))
    }

    fn take_bring_ups(&mut self) -> Vec<(u64, hertzforge_shock_common::BringUp)> {
        std::mem::take(&mut self.bring_ups)
    }
}

#[cfg(test)]
mod prerun_tests {
    use super::*;

    /// With no identification to read (no closed loop), the service engine's
    /// checks say none applies rather than coming back empty.
    #[test]
    fn an_engine_with_no_identification_says_no_check_applies() {
        let e = ServiceEngine::new(EngineContext {
            signals: Signals::default(),
            progress: Arc::new(Progress::default()),
            sim_speed: 0.0,
            live: Arc::default(),
        });
        let checks = e.prerun_checks();
        assert_eq!(checks.len(), 1);
        assert_eq!(checks[0].code, "none_apply");
        assert!(
            checks[0].message.contains("no identification"),
            "{}",
            checks[0].message
        );
    }
}

#[cfg(test)]
mod noise_tests {
    use super::{full_level_pass_words, noise_sentence};

    /// A finished schedule names the full-level pulses that failed; every pass, or
    /// nothing judged, says nothing.
    #[test]
    fn a_finished_schedule_says_how_many_full_level_pulses_passed() {
        let none = full_level_pass_words(
            0.0,
            [
                (-12.0, Some(false)),
                (0.0, Some(false)),
                (0.0, Some(false)),
                (0.0, Some(false)),
            ]
            .into_iter(),
        );
        assert_eq!(
            none,
            " None of the 3 full-level pulses passed the tolerance: the test was not met."
        );
        let some = full_level_pass_words(0.0, [(0.0, Some(true)), (0.0, Some(false))].into_iter());
        assert_eq!(some, " 1 of the 2 full-level pulses passed the tolerance.");
        assert!(
            full_level_pass_words(0.0, [(-6.0, Some(false)), (0.0, Some(true))].into_iter())
                .is_empty()
        );
        assert!(full_level_pass_words(0.0, [(0.0, None)].into_iter()).is_empty());
    }

    /// A quiet record of alternating plus and minus `a`: rms `a`, mean zero.
    fn quiet(a: f64, n: usize) -> Vec<f64> {
        (0..n).map(|k| if k % 2 == 0 { a } else { -a }).collect()
    }

    /// The bench of 2026-12-13: 0.086 g rms of noise against plus or minus 0.19 g
    /// (15 % of a 1.26 g level) leaves the band, so the end says why.
    #[test]
    fn noise_past_the_band_is_named_with_what_to_do() {
        let m = quiet(0.086, 4096);
        let s = noise_sentence(&m, 4096, Some(0.19), Some(-0.19));
        assert!(s.contains("0.086 g rms"), "{s}");
        assert!(s.contains("plus or minus 0.19 g"), "{s}");
        assert!(s.contains("After its pulses"), "{s}");
    }

    /// Noise well inside the band, or too little quiet record, says nothing.
    #[test]
    fn small_noise_or_no_quiet_record_says_nothing() {
        assert!(noise_sentence(&quiet(0.02, 4096), 4096, Some(0.19), Some(-0.19)).is_empty());
        assert!(noise_sentence(&quiet(0.086, 4096), 100, Some(0.19), Some(-0.19)).is_empty());
        assert!(noise_sentence(&quiet(0.086, 4096), 4096, None, None).is_empty());
    }
}
