//! The run engine: identify, predict, hold if a control cannot be reached,
//! play each rung of the ladder under the watch, call the law between plays,
//! guard every play and every law call, judge, repeat, and report.
//!
//! The engine is driven by its caller one step at a time: [`MimoTwrEngine::arm`],
//! [`MimoTwrEngine::identify`], [`MimoTwrEngine::resolve_hold`] when held,
//! then [`MimoTwrEngine::play`] until the run ends (or
//! [`MimoTwrEngine::run_to_end`]). A play in progress is aborted through the
//! flag of [`MimoTwrEngine::handles`]; between plays [`MimoTwrEngine::stop`]
//! and [`MimoTwrEngine::abort`] end the run. At every end the station is
//! stopped and released before the run says it is finished (D20), and a
//! dropped engine takes every drive to zero at once.

use crate::condition::{condition, kinematics, Conditioned};
use crate::engine::*;
use crate::ident::{
    aligned, band_lines, excitation, grid_points, measure_lag, model_of, rms_about_mean, Identified,
};
use crate::judge::{
    condition_max, drive_readings, play_verdict, projection, readings, readings_of, unseen_drive,
    Judged,
};
use crate::law::{check_law_accepts, LawKind, MimoTwrLaw, MimoTwrLawFactory};
use crate::limits::*;
use crate::play::{LawFault, OutputRule, PlayInputs, PlayKind, PlayOutputs, PlayVerdict};
use crate::record::*;
use crate::reference::ReferenceSet;
use crate::rest::RestTaper;
use crate::setup::{LimitBound, Model, Setup, Tolerance};
use crate::shot::{FirerShot, ShotPath, StationFacts};
use crate::watch::{BlockJudge, WatchPlan, WatchedControl, WatchedInput, WatchedLimit};
use hertzforge_channel_table::{ChannelRole as TableRole, ChannelTable};
use hertzforge_hal::Backend;
use hertzforge_mimo_random::estimate::lag_scores;
use hertzforge_mimo_twr_law_math::clamp::clamp_peak;
use hertzforge_mimo_twr_law_math::matrix::MatrixParams;
use hertzforge_mimo_twr_law_math::spectrum::{channels_irfft, channels_rfft, peak};
use hertzforge_module_abi::StationClass;
use hertzforge_sdm::law::MimoShape;
use hertzforge_sdm::C64;
use hertzforge_shock_common::law_guard::{LawClock, LawRecordRing, MissCounter, MonotonicClock};
use hertzforge_shock_host::service::firer::{
    InputBlock, InputWatch, WatchEnd, WatchVerdict, DEFAULT_WATCH_BUDGET,
};
use hertzforge_shock_host::BackendPulseFirer;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

/// A whole-record law call: the laws crate's `call_whole` (it splits the
/// call into segments when the setup has them, checks each answer by name
/// and joins the drive), passed in by the caller because the laws crate is
/// built on this one. The joined drive and each segment's answer, or the
/// segment that missed and why.
pub type WholeCall = fn(
    &mut dyn MimoTwrLaw,
    &Setup,
    &[String],
    &PlayInputs<'_>,
) -> Result<(Vec<f64>, Vec<PlayOutputs>), (usize, LawFault)>;

mod law_timing;
pub use law_timing::LawTiming;

/// What a control's envelope is centred on.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EnvelopeBasis {
    /// The control's reference.
    Reference,
    /// Its reachable reference (the hold was answered "judge against the
    /// reachable reference").
    Reachable,
    /// Its reference, with both bands grown by its unreachable part (the
    /// hold was answered "widen").
    Widened,
}

impl EnvelopeBasis {
    pub fn as_str(self) -> &'static str {
        match self {
            EnvelopeBasis::Reference => "reference",
            EnvelopeBasis::Reachable => "reachable",
            EnvelopeBasis::Widened => "widened",
        }
    }
}

/// One control's envelope at full level, as the watch is given it
/// ([`MimoTwrEngine::envelope`]).
#[derive(Debug, Clone, PartialEq)]
pub struct ControlEnvelope {
    pub channel: String,
    pub basis: EnvelopeBasis,
    /// What the response is held about, `record_len` frames.
    pub target: Vec<f64>,
    /// The peak the bands are fractions of: the target's peak about its
    /// mean, at most [`crate::limits::REACHABLE_BAND_FACTOR`] times the
    /// reference's.
    pub peak: f64,
    /// How far both bands grow at each frame; empty when they do not.
    pub widening: Vec<f64>,
}

/// The flags a caller raises from another thread.
#[derive(Debug, Clone)]
pub struct RunHandles {
    /// Abort: the play in progress is stopped by its watch at the next block
    /// and every drive taken to zero at once; the run ends.
    pub abort: Arc<AtomicBool>,
    /// Stop: the play in progress plays to its end (the record ends at
    /// rest), then the station is parked and the run ends.
    pub stop: Arc<AtomicBool>,
}

/// What the run publishes.
#[derive(Debug, Clone, PartialEq)]
pub enum RunEvent {
    /// The run is finished: published after the station is released.
    Finished(Outcome),
}

/// Where the run's events go.
pub type Publisher = Box<dyn FnMut(&RunEvent) + Send>;

/// What identification will take, known before it starts.
#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct IdentificationPlan {
    pub grid_points: usize,
    pub probe_frames: usize,
    pub frames: usize,
    pub blocks: usize,
    pub quiet_frames: usize,
    /// The most check plays between the probe and the identification, each
    /// of `probe_frames`.
    pub max_steps: usize,
    /// The station's time at most: the probe, every check play, the
    /// identification and their quiet frames, seconds.
    pub seconds: f64,
}

#[derive(Debug, Clone)]
struct Chan {
    id: String,
    slot: usize,
    range: f64,
    units: String,
}

struct WatchLog {
    trip: Option<Trip>,
    alarms: Vec<Trip>,
}

/// A MIMO TWR run.
pub struct MimoTwrEngine {
    config: MimoTwrConfig,
    reference: Arc<ReferenceSet>,
    factory: Arc<dyn MimoTwrLawFactory>,
    whole: WholeCall,
    clock: Arc<dyn LawClock>,
    publisher: Option<Publisher>,
    state: RunState,
    phase: Phase,
    band: (f64, f64),
    rec: Conditioned,
    /// Every drive's ends brought to rest, on the record's layout.
    rest: RestTaper,
    ref_full: Vec<f64>,
    monitor_ref: Vec<Option<Vec<f64>>>,
    units: Vec<String>,
    gates: Vec<f64>,
    weights: Vec<f64>,
    ceilings: Vec<f64>,
    control_ids: Vec<String>,
    monitor_ids: Vec<String>,
    limit_ids: Vec<String>,
    limit_bounds: Vec<LimitBound>,
    drive_ids: Vec<String>,
    controls: Vec<Chan>,
    monitors: Vec<Chan>,
    limits: Vec<Chan>,
    inputs: Vec<Chan>,
    shot: Option<Box<dyn ShotPath>>,
    station: Option<StationFacts>,
    quiet: usize,
    lag: usize,
    lag_source: LagSource,
    ident: Option<IdentificationRecord>,
    model: Option<Model>,
    proj: Option<hertzforge_sdm::MatrixStack>,
    prediction: Option<Prediction>,
    reachable: Option<Vec<f64>>,
    /// The reachable reference with each control's untrusted lines filled
    /// by its reference: what a widened control's bands grow from, so the
    /// untrusted share never widens an envelope.
    widen_from: Option<Vec<f64>>,
    hold_answers: Vec<HoldAnswer>,
    setup: Option<Setup>,
    law: Option<Box<dyn MimoTwrLaw + Send>>,
    law_record: Option<LawRecord>,
    declared: Vec<String>,
    drive: Option<Vec<f64>>,
    response: Vec<f64>,
    limit_response: Vec<f64>,
    verdict: Option<PlayVerdict>,
    limited: bool,
    misses: MissCounter,
    rung: usize,
    plays_at_rung: u32,
    /// The worst control's error on each play at the rung.
    rung_worst: Vec<f64>,
    /// The rung's best play so far: its worst control's error, its index,
    /// its drive at full level and each control's error.
    rung_best: Option<(f64, u64, Vec<f64>, Vec<f64>)>,
    /// The ladder's step after the last play, decided when it was judged.
    pending_step: Option<RungStep>,
    /// A run ended at full level without a pass: its best play there.
    best_full_level: Option<RungDrive>,
    /// The last fire's alarms, for a play that trips after them.
    last_alarms: Vec<Trip>,
    repeats_done: u32,
    repeat_s: f64,
    reports: Vec<PlayReport>,
    rung_drives: Vec<RungDrive>,
    trips: Vec<Trip>,
    /// What the station said when it ended a play itself.
    station_detail: Option<String>,
    /// The last play was cut short by the firer, whose emergency stop has
    /// already taken every drive to zero.
    cut_short: bool,
    end: Option<RunEnd>,
    handles: RunHandles,
    /// The seed's call, reported with the first play.
    pending_call: Option<LawCallReport>,
    /// The last plays' measured records, for the caller to take.
    play_records: LawRecordRing<PlayRecord>,
    /// What the law check changes in the run.
    perturbation: CheckPerturbation,
    /// The last drive that was played, at full level, and the rung it was
    /// played at: what the unseen drive's hold offers to play again, at that
    /// rung.
    last_played: Option<(Vec<f64>, usize)>,
    /// Every play the unseen drive's stop refused, the last one the hold in
    /// force while the phase is [`Phase::UnseenDriveHold`].
    unseen_holds: Vec<UnseenHold>,
    /// The phase the run was in when the unseen drive's stop held it.
    held_from: Option<Phase>,
}

fn cfg_err(m: impl Into<String>) -> EngineError {
    EngineError::Config(m.into())
}

/// A configuration refused at its key `field`.
fn cfg_at(field: &str, m: impl Into<String>) -> EngineError {
    EngineError::ConfigAt(field.to_owned(), m.into())
}

fn db(x: f64) -> f64 {
    10f64.powf(x / 20.0)
}

impl MimoTwrEngine {
    /// A run of `config` over the stored `reference`, under the law `law`
    /// builds, its whole-record calls made by `whole`. The configuration and
    /// the reference are checked as typed values and the reference
    /// conditioned; nothing is opened.
    pub fn new(
        config: MimoTwrConfig,
        reference: Arc<ReferenceSet>,
        law: Arc<dyn MimoTwrLawFactory>,
        whole: WholeCall,
    ) -> Result<Self, EngineError> {
        reference
            .validate()
            .map_err(|e| cfg_err(format!("the reference: {}", e.message)))?;
        if reference.sha256 != config.reference.sha256 {
            return Err(cfg_at(
                "reference.sha256",
                "the reference is not the one the setup names",
            ));
        }
        let fs = config.fs_hz;
        if !(fs.is_finite() && fs > 0.0) || (reference.fs_hz - fs).abs() > 1e-9 * fs {
            return Err(cfg_at(
                "fs_hz",
                format!(
                    "the rate is {fs} Hz and the reference's {} Hz; they must be one stated rate",
                    reference.fs_hz
                ),
            ));
        }
        let of = |role| {
            config
                .channels
                .iter()
                .filter(move |c| c.role == role)
                .collect::<Vec<_>>()
        };
        let (cs, ms, ls, ds) = (
            of(ChannelRole::Control),
            of(ChannelRole::Monitor),
            of(ChannelRole::Limit),
            of(ChannelRole::Drive),
        );
        if cs.is_empty() || cs.len() > MAX_CONTROLS {
            return Err(cfg_at(
                "channels",
                format!("{} controls; 1 to {MAX_CONTROLS}", cs.len()),
            ));
        }
        if ds.is_empty() || ds.len() > MAX_DRIVES {
            return Err(cfg_at(
                "channels",
                format!("{} drives; 1 to {MAX_DRIVES}", ds.len()),
            ));
        }
        if ls.len() > MAX_LIMITS {
            return Err(cfg_at(
                "channels",
                format!("{} limit channels; at most {MAX_LIMITS}", ls.len()),
            ));
        }
        let mut ids: Vec<&str> = config.channels.iter().map(|c| c.channel.as_str()).collect();
        ids.sort_unstable();
        if ids.windows(2).any(|w| w[0] == w[1]) {
            return Err(cfg_at("channels", "a channel is used twice"));
        }
        let column_of = |id: &str| {
            config
                .reference
                .columns
                .iter()
                .find(|a| a.channel.as_deref() == Some(id))
                .map(|a| a.column.clone())
        };
        let mut cols: Vec<&[f64]> = Vec::new();
        let mut units = Vec::new();
        for c in &cs {
            let name = column_of(&c.channel).ok_or_else(|| {
                cfg_at(
                    "reference.columns",
                    format!("control {} has no reference column", c.channel),
                )
            })?;
            let col = reference
                .column(&name)
                .ok_or_else(|| cfg_err(format!("column {name} is not in the reference")))?;
            cols.push(&col.samples);
            units.push(col.units.clone());
        }
        let mut monitor_cols = Vec::new();
        for m in &ms {
            if let Some(name) = column_of(&m.channel) {
                let col = reference
                    .column(&name)
                    .ok_or_else(|| cfg_err(format!("column {name} is not in the reference")))?;
                monitor_cols.push(Some(cols.len()));
                cols.push(&col.samples);
            } else {
                monitor_cols.push(None);
            }
        }
        let rec =
            condition(&cols, fs, &config.conditioning).map_err(|m| cfg_at("conditioning", m))?;
        if rec.record_len > MAX_RECORD_LEN {
            return Err(cfg_at(
                "conditioning",
                format!(
                    "the record is {} frames; at most {MAX_RECORD_LEN}",
                    rec.record_len
                ),
            ));
        }
        let n = rec.record_len;
        let rest = RestTaper::new(n, rec.section_start, rec.section_len)
            .ok_or_else(|| cfg_err("the record has no room for its ends to come to rest"))?;
        let nc = cs.len();
        let ref_full = rec.samples[..nc * n].to_vec();
        let monitor_ref = monitor_cols
            .iter()
            .map(|k| k.map(|k| rec.samples[k * n..(k + 1) * n].to_vec()))
            .collect();
        let t = &config.tolerances;
        let gates: Vec<f64> = cs
            .iter()
            .map(|c| c.gate_pct.unwrap_or(t.gate_pct))
            .collect();
        let weights: Vec<f64> = cs.iter().map(|c| c.weight.unwrap_or(1.0)).collect();
        let ceilings: Vec<f64> = ds
            .iter()
            .map(|d| d.ceiling_vpk.unwrap_or(MAX_DRIVE_VPK))
            .collect();
        if ceilings
            .iter()
            .any(|v| !(v.is_finite() && *v > 0.0 && *v <= MAX_DRIVE_VPK))
        {
            return Err(cfg_at(
                "channels",
                format!("a drive ceiling is not above 0 and at most {MAX_DRIVE_VPK} V"),
            ));
        }
        if gates.iter().any(|g| !(g.is_finite() && *g > 0.0)) {
            return Err(cfg_at(
                "tolerances.gate_pct",
                "a gate is not a number above 0",
            ));
        }
        // A control's weight in the law's error: 0 or more, at least one above 0.
        if weights.iter().any(|w| !(w.is_finite() && *w >= 0.0))
            || !weights.iter().any(|w| *w > 0.0)
        {
            return Err(cfg_at(
                "channels",
                "a control's weight is 0 or more, and at least one is above 0",
            ));
        }
        // The envelope is the one guard on a law whose error grows only at
        // rung changes: its abort band has a widest, and the alarm comes
        // first (single-output TWR's rule).
        if !(t.envelope_abort_frac > 0.0 && t.envelope_abort_frac <= MAX_ENVELOPE_ABORT_FRAC) {
            return Err(cfg_at("tolerances.envelope_abort_frac", format!(
                "the envelope abort fraction {} is not above 0 and at most {MAX_ENVELOPE_ABORT_FRAC}",
                t.envelope_abort_frac
            )));
        }
        if !(t.envelope_alarm_frac > 0.0 && t.envelope_alarm_frac <= t.envelope_abort_frac) {
            return Err(cfg_at(
                "tolerances.envelope_alarm_frac",
                format!(
                "the envelope alarm fraction {} is not above 0 and at most the abort fraction {}",
                t.envelope_alarm_frac, t.envelope_abort_frac
            ),
            ));
        }
        // With the abort band capped, a large count of points allowed out
        // would be a second way to set the envelope aside.
        if t.envelope_points_out > MAX_ENVELOPE_POINTS_OUT {
            return Err(cfg_at(
                "tolerances.envelope_points_out",
                format!(
                    "the envelope's {} points allowed out are more than {MAX_ENVELOPE_POINTS_OUT}",
                    t.envelope_points_out
                ),
            ));
        }
        let limit_bounds: Vec<LimitBound> = ls
            .iter()
            .map(|l| {
                l.limit.ok_or_else(|| {
                    cfg_at(
                        "channels",
                        format!("limit channel {} has no bounds", l.channel),
                    )
                })
            })
            .collect::<Result<_, _>>()?;
        let lad = &config.ladder;
        if lad.max_plays_per_rung == 0 || lad.max_plays_per_rung > MAX_PLAYS_PER_RUNG {
            return Err(cfg_at(
                "ladder.max_plays_per_rung",
                format!("plays per rung 1 to {MAX_PLAYS_PER_RUNG}"),
            ));
        }
        let r = &lad.rungs_db;
        if r.is_empty()
            || r.iter().any(|x| !(x.is_finite() && *x <= 0.0))
            || r.windows(2).any(|w| w[1] <= w[0])
            || *r.last().unwrap_or(&1.0) != 0.0
        {
            return Err(cfg_at(
                "ladder.rungs_db",
                "the ladder is not ascending to 0 dB",
            ));
        }
        let id = &config.identification;
        if !(id.max_drive_vrms.is_finite() && id.max_drive_vrms > 0.0)
            || !(0.0..1.0).contains(&id.coherence_floor)
            || !id.level_db.is_finite()
        {
            return Err(cfg_at(
                "identification",
                "the identification's drive, coherence floor or level is not valid",
            ));
        }
        // Under either level rule, identification plays no control over the
        // first rung's level.
        if id.level_db > r[0] {
            return Err(cfg_at(
                "identification.level_db",
                format!(
                    "identification level_db {} dB is over the first rung's {} dB",
                    id.level_db, r[0]
                ),
            ));
        }
        let lim = &config.limits;
        for (name, v, most) in [
            ("max_peak_rise_db", lim.max_peak_rise_db, MAX_RISE_DB),
            ("max_line_rise_db", lim.max_line_rise_db, MAX_RISE_DB),
            (
                "first_drive_ratio",
                lim.first_drive_ratio,
                MAX_FIRST_DRIVE_RATIO,
            ),
        ] {
            if !(v.is_finite() && v > 0.0 && v <= most) {
                return Err(cfg_at(
                    &format!("limits.{name}"),
                    format!(
                        "drive limit {name} is {v}, not a finite value above 0 and at most {most}"
                    ),
                ));
            }
        }
        // The unseen drive's limits: each off, or a share of the whole, with
        // each alarm at most its stop.
        let unseen = [
            ("unseen_share_alarm_pct", lim.unseen_share_alarm_pct),
            ("unseen_share_stop_pct", lim.unseen_share_stop_pct),
            ("unseen_peak_alarm_pct", lim.unseen_peak_alarm_pct),
            ("unseen_peak_stop_pct", lim.unseen_peak_stop_pct),
        ];
        for (name, v) in unseen {
            if let Some(v) = v {
                if !(v.is_finite() && v > 0.0 && v <= MAX_UNSEEN_LIMIT_PCT) {
                    return Err(cfg_at(
                        &format!("limits.{name}"),
                        format!(
                            "drive limit {name} is {v}, not off or a finite value above 0 and at \
                         most {MAX_UNSEEN_LIMIT_PCT}"
                        ),
                    ));
                }
            }
        }
        for (alarm, stop) in [(unseen[0], unseen[1]), (unseen[2], unseen[3])] {
            if let (Some(a), Some(b)) = (alarm.1, stop.1) {
                if a > b {
                    return Err(cfg_at(
                        &format!("limits.{}", alarm.0),
                        format!(
                            "drive limit {} is {a}, over {} at {b}: the alarm comes first",
                            alarm.0, stop.0
                        ),
                    ));
                }
            }
        }
        for (name, v) in [
            ("divergence_plays", lim.divergence_plays),
            ("law_misses", lim.law_misses),
        ] {
            if v == 0 {
                return Err(cfg_at(
                    &format!("limits.{name}"),
                    format!("drive limit {name} is 0, not at least 1"),
                ));
            }
        }
        grid_points(id.grid_points, fs).map_err(|m| cfg_at("identification.grid_points", m))?;
        let band = match config.band_hz {
            Some([lo, hi]) if lo >= 0.0 && lo < hi && hi <= fs / 2.0 => (lo, hi),
            Some([lo, hi]) => {
                return Err(cfg_at(
                    "band_hz",
                    format!("the band {lo} to {hi} Hz is not inside the rate's"),
                ))
            }
            None => (config.conditioning.highpass_hz.unwrap_or(0.0), fs / 2.56),
        };
        let misses = MissCounter::new(config.limits.law_misses.max(1));
        Ok(MimoTwrEngine {
            control_ids: cs.iter().map(|c| c.channel.clone()).collect(),
            monitor_ids: ms.iter().map(|c| c.channel.clone()).collect(),
            limit_ids: ls.iter().map(|c| c.channel.clone()).collect(),
            drive_ids: ds.iter().map(|c| c.channel.clone()).collect(),
            config,
            reference,
            factory: law,
            whole,
            clock: Arc::new(MonotonicClock::new()),
            publisher: None,
            state: RunState::Configured,
            phase: Phase::Idle,
            band,
            rec,
            rest,
            ref_full,
            monitor_ref,
            units,
            gates,
            weights,
            ceilings,
            limit_bounds,
            controls: Vec::new(),
            monitors: Vec::new(),
            limits: Vec::new(),
            inputs: Vec::new(),
            shot: None,
            station: None,
            quiet: 0,
            lag: 0,
            lag_source: LagSource::Derived,
            ident: None,
            model: None,
            proj: None,
            prediction: None,
            reachable: None,
            widen_from: None,
            hold_answers: Vec::new(),
            setup: None,
            law: None,
            law_record: None,
            declared: Vec::new(),
            drive: None,
            response: Vec::new(),
            limit_response: Vec::new(),
            verdict: None,
            limited: false,
            misses,
            rung: 0,
            plays_at_rung: 0,
            rung_worst: Vec::new(),
            rung_best: None,
            pending_step: None,
            best_full_level: None,
            last_alarms: Vec::new(),
            repeats_done: 0,
            repeat_s: 0.0,
            reports: Vec::new(),
            rung_drives: Vec::new(),
            trips: Vec::new(),
            station_detail: None,
            cut_short: false,
            last_played: None,
            unseen_holds: Vec::new(),
            held_from: None,
            end: None,
            handles: RunHandles {
                abort: Arc::new(AtomicBool::new(false)),
                stop: Arc::new(AtomicBool::new(false)),
            },
            pending_call: None,
            play_records: LawRecordRing::new(PLAY_RECORDS_HELD),
            perturbation: CheckPerturbation::default(),
        })
    }

    /// Change the run as the law check asks ([`CheckPerturbation`]), before
    /// it is armed. Refused when a value is out of its range; a run so
    /// changed is refused at its arm on a hardware station.
    pub fn set_check_perturbation(&mut self, p: CheckPerturbation) -> Result<(), EngineError> {
        if self.state != RunState::Configured {
            return Err(self.wrong_state());
        }
        let g = p.model_gain_db;
        if !(g.is_finite() && g.abs() <= MAX_CHECK_GAIN_DB) {
            return Err(cfg_err(format!(
                "the check's model gain {g} dB is not within {MAX_CHECK_GAIN_DB} dB of 0"
            )));
        }
        let (d, out) = (p.play_delay_s, self.config.conditioning.lead_out_s);
        if !(d.is_finite() && d >= 0.0 && d <= out) {
            return Err(cfg_err(format!(
                "the check's play delay {d} s is not from 0 to the lead-out's {out} s"
            )));
        }
        self.perturbation = p;
        Ok(())
    }

    /// Time law calls on `clock` instead of the monotonic clock.
    pub fn with_clock(mut self, clock: Arc<dyn LawClock>) -> Self {
        self.clock = clock;
        self
    }

    /// Publish the run's events to `f` (the end, after the station is
    /// released).
    pub fn with_publisher(mut self, f: Publisher) -> Self {
        self.publisher = Some(f);
        self
    }

    /// The run's state and phase.
    pub fn state(&self) -> (RunState, Phase) {
        (self.state, self.phase)
    }

    /// The flags another thread raises to abort or stop.
    pub fn handles(&self) -> RunHandles {
        self.handles.clone()
    }

    /// The reports of every play so far.
    pub fn reports(&self) -> &[PlayReport] {
        &self.reports
    }

    /// Take the measured records of the plays since the last take, oldest
    /// first: each play's control and limit responses and its drives, for
    /// the run folder. Taken between plays; the engine holds at most
    /// [`PLAY_RECORDS_HELD`], so one not taken before the next play is
    /// dropped ([`Self::play_records_dropped`]).
    pub fn take_play_records(&mut self) -> Vec<PlayRecord> {
        self.play_records.drain()
    }

    /// Play records dropped, untaken, because a later play replaced them.
    pub fn play_records_dropped(&self) -> u64 {
        self.play_records.dropped()
    }

    /// How the run ended, once it has.
    pub fn end(&self) -> Option<&RunEnd> {
        self.end.as_ref()
    }

    /// True while the engine holds the station's outputs: from arm until the
    /// run's end has stopped them (parked, or taken to zero by the emergency
    /// stop) and let them go.
    pub fn holds_outputs(&self) -> bool {
        self.shot.is_some()
    }

    /// The prediction, once identification has run.
    pub fn prediction(&self) -> Option<&Prediction> {
        self.prediction.as_ref()
    }

    /// The setup the law was built with, once it was.
    pub fn setup(&self) -> Option<&Setup> {
        self.setup.as_ref()
    }

    /// The reachable reference at full level, `controls * record_len`, once
    /// identification has run: what a control judged against its reachable
    /// reference is judged against.
    pub fn reachable_reference(&self) -> Option<&[f64]> {
        self.reachable.as_deref()
    }

    /// The reference at full level, `controls * record_len`, as played.
    pub fn reference_full(&self) -> &[f64] {
        &self.ref_full
    }

    /// Each monitor's reference, conditioned as the controls' are and at
    /// full level, `record_len` frames, for the monitors that were given
    /// one, in channel order: what the monitor's readings are taken
    /// against, scaled to the rung as a control's are.
    pub fn monitor_references_full(&self) -> Vec<(&str, &[f64])> {
        self.monitor_ids
            .iter()
            .zip(&self.monitor_ref)
            .filter_map(|(id, r)| Some((id.as_str(), r.as_deref()?)))
            .collect()
    }

    /// Record the law check's result with the law (the caller's, from the
    /// laws crate's check).
    pub fn set_law_check(&mut self, check: serde_json::Value) {
        if let Some(l) = self.law_record.as_mut() {
            l.check = Some(check);
        }
    }

    /// Everything the run record needs, as it stands.
    pub fn record(&self) -> RunRecord {
        RunRecord {
            config: self.config.clone(),
            reference_sha256: self.reference.sha256.clone(),
            record_len: self.rec.record_len,
            section_start: self.rec.section_start,
            section_len: self.rec.section_len,
            fs_hz: self.config.fs_hz,
            band_hz: [self.band.0, self.band.1],
            station: self.station,
            quiet_frames: self.quiet,
            lag_frames: self.lag,
            lag_source: self.lag_source,
            identification: self.ident.clone(),
            prediction: self.prediction.clone(),
            hold_answers: self.hold_answers.clone(),
            plays: self.reports.clone(),
            rung_drives: self.rung_drives.clone(),
            last_drive: self.drive.clone(),
            best_full_level: self.best_full_level.clone(),
            trips: self.trips.clone(),
            end: self.end.clone(),
            law: self.law_record.clone(),
            check_perturbation: (!self.perturbation.is_none()).then_some(self.perturbation),
            unseen_holds: self.unseen_holds.clone(),
        }
    }

    fn wrong_state(&self) -> EngineError {
        EngineError::WrongState(self.state, self.phase)
    }

    /// Check `table` against the run's channels (a run's channel id is the
    /// table row's index, in decimal) and find each one's input slot and
    /// range. Drives must be the table's enabled drive rows, in order.
    fn check_table(&mut self, table: &ChannelTable) -> Result<(), EngineError> {
        let enabled: Vec<_> = table.channels.iter().filter(|c| c.enabled).collect();
        let inputs: Vec<_> = enabled
            .iter()
            .filter(|c| c.role != TableRole::Drive)
            .collect();
        let drive_rows: Vec<String> = enabled
            .iter()
            .filter(|c| c.role == TableRole::Drive)
            .map(|c| c.index.to_string())
            .collect();
        if drive_rows != self.drive_ids {
            return Err(cfg_err(format!(
                "the table's drive rows {drive_rows:?} are not the run's drives {:?} in order",
                self.drive_ids
            )));
        }
        let find = |id: &str, roles: &[TableRole]| -> Result<Chan, EngineError> {
            let slot = inputs
                .iter()
                .position(|c| c.index.to_string() == id)
                .ok_or_else(|| {
                    cfg_err(format!("channel {id} is not an enabled input of the table"))
                })?;
            let c = inputs[slot];
            if !roles.contains(&c.role) {
                return Err(cfg_err(format!(
                    "channel {id} is a {:?} row of the table",
                    c.role
                )));
            }
            if !(c.range_max.is_finite() && c.range_max > 0.0) {
                return Err(cfg_err(format!("channel {id} has no range in the table")));
            }
            Ok(Chan {
                id: id.to_string(),
                slot,
                range: c.range_max,
                units: c.units.name(),
            })
        };
        let measure = [TableRole::Control, TableRole::Monitor];
        self.controls = self
            .control_ids
            .iter()
            .map(|id| find(id, &[TableRole::Control]))
            .collect::<Result<_, _>>()?;
        self.monitors = self
            .monitor_ids
            .iter()
            .map(|id| find(id, &measure))
            .collect::<Result<_, _>>()?;
        self.limits = self
            .limit_ids
            .iter()
            .map(|id| find(id, &measure))
            .collect::<Result<_, _>>()?;
        self.inputs = inputs
            .iter()
            .enumerate()
            .map(|(slot, c)| Chan {
                id: c.index.to_string(),
                slot,
                range: if c.range_max.is_finite() && c.range_max > 0.0 {
                    c.range_max
                } else {
                    f64::INFINITY
                },
                units: c.units.name(),
            })
            .collect();
        for (c, u) in self.controls.iter().zip(&self.units) {
            if !c.units.is_empty() && !u.is_empty() && c.units != *u {
                return Err(cfg_err(format!(
                    "control {} reads {} and its reference is in {u}",
                    c.id, c.units
                )));
            }
        }
        Ok(())
    }

    /// Open the station `backend` with `table` at the configured rate and
    /// pass the arm gate for `station`. Nothing is driven.
    pub fn arm(
        &mut self,
        backend: Box<dyn Backend + Send>,
        table: ChannelTable,
        station: StationClass,
    ) -> Result<(), EngineError> {
        if self.state != RunState::Configured {
            return Err(self.wrong_state());
        }
        if station.is_hardware() && !self.perturbation.is_none() {
            return Err(cfg_err(
                "a run changed for the law check plays on the simulator only",
            ));
        }
        self.check_table(&table)?;
        let firer = BackendPulseFirer::new(backend, table, station)
            .map_err(|e| EngineError::Station(e.to_string()))?;
        self.arm_on(Box::new(FirerShot::new(firer)))
    }

    /// Arm on a fire path of the caller's, with the table it plays.
    pub fn arm_with(
        &mut self,
        shot: Box<dyn ShotPath>,
        table: &ChannelTable,
    ) -> Result<(), EngineError> {
        if self.state != RunState::Configured {
            return Err(self.wrong_state());
        }
        self.check_table(table)?;
        self.arm_on(shot)
    }

    fn arm_on(&mut self, mut shot: Box<dyn ShotPath>) -> Result<(), EngineError> {
        let facts = shot.arm(self.config.fs_hz).map_err(EngineError::Station)?;
        let fs = self.config.fs_hz;
        if (facts.fs_hz - fs).abs() > 1e-9 * fs {
            let _ = shot.stop();
            return Err(EngineError::Station(format!(
                "the station runs at {} Hz, not the stated {fs} Hz",
                facts.fs_hz
            )));
        }
        if let Err(e) = shot.watch_budget(DEFAULT_WATCH_BUDGET) {
            let _ = shot.stop();
            return Err(EngineError::Station(e));
        }
        self.quiet = (facts.derived_lag_frames + facts.block_frames).max(MIN_QUIET_FRAMES);
        shot.set_quiet_frames(self.quiet);
        self.lag = facts.derived_lag_frames;
        self.lag_source = LagSource::Derived;
        self.station = Some(facts);
        self.shot = Some(shot);
        self.state = RunState::Armed;
        self.phase = Phase::Armed;
        Ok(())
    }

    /// What identification will take: the grid, the frames of the probe and
    /// of the identification, and the station's time for both.
    pub fn identification_plan(&self) -> Result<IdentificationPlan, EngineError> {
        let fs = self.config.fs_hz;
        let nfft = grid_points(self.config.identification.grid_points, fs).map_err(cfg_err)?;
        let quiet = if self.quiet > 0 {
            self.quiet
        } else {
            MIN_QUIET_FRAMES
        };
        let nd = self.drive_ids.len();
        let blocks = (IDENTIFICATION_BLOCKS_PER_DRIVE * nd).max(IDENTIFICATION_MIN_BLOCKS);
        let step = ((1.0 - IDENTIFICATION_OVERLAP) * nfft as f64).round() as usize;
        let frames = (nfft + (blocks - 1) * step).next_power_of_two();
        let probe_frames = (PROBE_BLOCKS * nfft).max(4 * quiet).next_power_of_two();
        Ok(IdentificationPlan {
            grid_points: nfft,
            probe_frames,
            frames,
            blocks,
            quiet_frames: quiet,
            max_steps: IDENTIFICATION_MAX_STEPS,
            seconds: identification_seconds(
                probe_frames,
                frames,
                quiet,
                IDENTIFICATION_MAX_STEPS,
                fs,
            ),
        })
    }

    /// Control `c`'s envelope at full level, as the watch is given it.
    fn control_envelope(&self, c: usize) -> ControlEnvelope {
        let n = self.rec.record_len;
        // What the control is judged against: its reference, or its
        // reachable reference when the hold was answered so.
        let own = &self.ref_full[c * n..(c + 1) * n];
        let (target, mut basis) = match (&self.reachable, self.judges_reachable(c)) {
            (Some(r), true) => (&r[c * n..(c + 1) * n], EnvelopeBasis::Reachable),
            _ => (own, EnvelopeBasis::Reference),
        };
        // A widened control: about its full reference, both bands grown at
        // each frame by its unreachable part (the reference less the
        // reachable reference and the share on untrusted lines, so the
        // untrusted share never widens an envelope).
        let widening = match (&self.widen_from, self.widened(c)) {
            (Some(rr), true) => {
                basis = EnvelopeBasis::Widened;
                unreachable_widening(own, &rr[c * n..(c + 1) * n])
            }
            _ => Vec::new(),
        };
        ControlEnvelope {
            channel: self.controls[c].id.clone(),
            basis,
            target: target.to_vec(),
            peak: envelope_peak(target, own),
            widening,
        }
    }

    /// The envelope each control is watched by during a play, at full level
    /// (a play at a rung scales the target, the peak and the widening by the
    /// rung's level), once the prediction is made: the one the watch is
    /// given, for a display to draw. The bands are the setup's alarm and
    /// abort fractions of `peak`, each grown at frame `k` by `widening[k]`
    /// when it is not empty.
    pub fn envelope(&self) -> Option<Vec<ControlEnvelope>> {
        self.prediction.as_ref()?;
        Some(
            (0..self.controls.len())
                .map(|c| self.control_envelope(c))
                .collect(),
        )
    }

    pub(crate) fn watch_plan(&self, scale: Option<f64>) -> WatchPlan {
        let t = &self.config.tolerances;
        let n = self.rec.record_len;
        // A rung with its alarms or aborts off has no band for them.
        let on = self
            .config
            .ladder
            .switches()
            .at(20.0 * scale.unwrap_or(1.0).log10());
        let band = |on: bool, width: f64| if on { width } else { f64::INFINITY };
        let controls = match scale {
            Some(s) => self
                .controls
                .iter()
                .enumerate()
                .map(|(c, ch)| {
                    let e = self.control_envelope(c);
                    let pk = e.peak * s;
                    WatchedControl {
                        channel: ch.id.clone(),
                        slot: ch.slot,
                        reference: e.target.iter().map(|v| v * s).collect(),
                        alarm_band: band(on.alarms, t.envelope_alarm_frac * pk),
                        abort_band: band(on.aborts, t.envelope_abort_frac * pk),
                        widening: e.widening.iter().map(|v| v * s).collect(),
                    }
                })
                .collect(),
            None => Vec::new(),
        };
        WatchPlan {
            fs_hz: self.config.fs_hz,
            record_len: n,
            controls,
            limits: self
                .limits
                .iter()
                .zip(&self.limit_bounds)
                .map(|(l, b)| WatchedLimit {
                    channel: l.id.clone(),
                    slot: l.slot,
                    bound: *b,
                })
                .collect(),
            inputs: self
                .inputs
                .iter()
                .map(|i| WatchedInput {
                    channel: i.id.clone(),
                    slot: i.slot,
                    range: i.range,
                })
                .collect(),
            points_out: t.envelope_points_out,
            judge_reference: scale.is_some(),
        }
    }

    /// Fire `drive` (`drives * len`, at the station's level) under the watch
    /// of `plan`. The rows, or the trip that ended the play (the run is then
    /// ended by the caller).
    ///
    /// # What an operator abort costs
    ///
    /// The abort flag is seen two ways, whichever is first: by the watch on
    /// its next input block, which ends the play through the firer's
    /// emergency stop; and by the firer's cancel, checked before each
    /// write, which parks the station and returns, after which the engine
    /// takes its own emergency stop. The cancel usually wins. That is
    /// single-output TWR's order. On a real station the cancel path costs
    /// the controlled stop's taper first (250 ms on an NI station,
    /// `CONTROLLED_STOP_RAMP_MS`) and the emergency stop's after it (25 ms,
    /// `ABORT_RAMP_MS`); the watch path costs the emergency taper alone. On
    /// the simulator both ramps are the same, so the tests tell the paths
    /// apart by the order of the station's calls. Neither was measured on
    /// hardware.
    pub(crate) fn fire(
        &mut self,
        drive: &[f64],
        len: usize,
        plan: WatchPlan,
    ) -> Result<(Vec<Vec<f64>>, Vec<Trip>), Trip> {
        self.last_alarms.clear();
        let nd = self.drive_ids.len();
        // The drive against its ceiling before anything plays; a sample that
        // is not finite is over every ceiling.
        for (d, ceil) in self.ceilings.iter().enumerate() {
            let p = checked_peak(&drive[d * len..(d + 1) * len]);
            if p > *ceil {
                return Err(Trip {
                    kind: TripKind::DriveVpk,
                    channel: Some(self.drive_ids[d].clone()),
                    value: p,
                    bound: *ceil,
                    at_frame: None,
                    worst: None,
                });
            }
        }
        let mut inter = vec![0.0; nd * len];
        for d in 0..nd {
            for k in 0..len {
                inter[k * nd + d] = drive[d * len + k];
            }
        }
        let log = Arc::new(Mutex::new(WatchLog {
            trip: None,
            alarms: Vec::new(),
        }));
        let (l2, abort) = (Arc::clone(&log), Arc::clone(&self.handles.abort));
        let mut judge = BlockJudge::new(plan);
        let watch = InputWatch::new(self.lag, move |b: &InputBlock<'_>| {
            if abort.load(Ordering::SeqCst) {
                return WatchVerdict::Stop("abort command".into());
            }
            let t = judge.judge(b.first_frame(), b.frames(), |s| b.row(s));
            let mut g = l2.lock().unwrap_or_else(|p| p.into_inner());
            if judge.alarms.len() > g.alarms.len() {
                let new = judge.alarms[g.alarms.len()..].to_vec();
                g.alarms.extend(new);
            }
            match t {
                Some(t) => {
                    let why = format!(
                        "{} on {}",
                        t.kind.as_str(),
                        t.channel.clone().unwrap_or_default()
                    );
                    g.trip = Some(t);
                    WatchVerdict::Stop(why)
                }
                None => WatchVerdict::Continue,
            }
        });
        let shot = self.shot.as_mut().expect("a play implies an armed station");
        let budget = shot
            .watch_budget(DEFAULT_WATCH_BUDGET)
            .unwrap_or(DEFAULT_WATCH_BUDGET);
        let res = shot.fire(
            &inter,
            nd,
            Some(&self.handles.abort),
            watch.with_budget(budget),
        );
        let g = log.lock().unwrap_or_else(|p| p.into_inner());
        let alarms = g.alarms.clone();
        self.last_alarms = alarms.clone();
        let aborted = self.handles.abort.load(Ordering::SeqCst);
        let mut station_detail = None;
        let mut station_trip = |detail: String| {
            station_detail = Some(detail);
            Trip {
                kind: TripKind::Station,
                channel: None,
                value: f64::NAN,
                bound: f64::NAN,
                at_frame: None,
                worst: None,
            }
        };
        // Whether the firer itself cut the play short (and took its emergency
        // stop): a trip judged on the last blocks, after the record was
        // whole, was not, and gets the engine's.
        self.cut_short = matches!(&res, Ok(shot) if shot.end.cut_short());
        let out = match res {
            // An operator's abort ends the play through the watch or the
            // fire's cancel, whichever is first.
            _ if aborted && g.trip.is_none() => Err(Trip::operator(match &res {
                Ok(shot) => match shot.end {
                    WatchEnd::Stopped { at_frame, .. }
                    | WatchEnd::Late { at_frame, .. }
                    | WatchEnd::Failed { at_frame, .. } => Some(at_frame),
                    WatchEnd::Played => None,
                },
                Err(_) => None,
            })),
            Err(e) => Err(station_trip(e)),
            Ok(shot) => match shot.end {
                WatchEnd::Played => Ok((shot.rows.rows, alarms)),
                WatchEnd::Stopped {
                    at_frame, reason, ..
                } => match g.trip.clone() {
                    Some(t) => Err(t),
                    None if reason == "abort command" => Err(Trip::operator(Some(at_frame))),
                    None => Err(station_trip(reason)),
                },
                WatchEnd::Late { at_frame, .. } | WatchEnd::Failed { at_frame, .. } => {
                    let _ = at_frame;
                    Err(station_trip(format!(
                        "the watch ended the play: {:?}",
                        shot.end
                    )))
                }
            },
        };
        if station_detail.is_some() {
            self.station_detail = station_detail;
        }
        out
    }

    /// Identify the structure on the grid, then form the prediction. The
    /// probe measures the pipeline lag and gives the level rule what it
    /// needs; the identification plays independent random on every drive.
    pub fn identify(&mut self) -> Result<&Prediction, EngineError> {
        if self.state != RunState::Armed {
            return Err(self.wrong_state());
        }
        self.state = RunState::Running;
        self.phase = Phase::Sysid;
        let plan = self.identification_plan()?;
        let id = self.config.identification.clone();
        let fs = self.config.fs_hz;
        let nd = self.drive_ids.len();
        let (nc, nl) = (self.controls.len(), self.limits.len());
        let nfft = plan.grid_points;
        let band = band_lines(nfft, fs, self.band.0, self.band.1);
        // Each excitation is generated at 1 V rms and scaled on its own
        // measured peak: no drive's peak passes its ceiling's margin.
        let pl = plan.probe_frames;
        let len = plan.frames;
        let unit_probe = excitation(pl, fs, self.band, &vec![1.0; nd], 0x5eed);
        let unit_ex = excitation(len, fs, self.band, &vec![1.0; nd], 0x1d3a);
        let room = |d: usize, unit: &[Vec<f64>]| {
            let p = checked_peak(&unit[d]);
            if p > 0.0 {
                EXCITATION_PEAK_MARGIN * self.ceilings[d] / p
            } else {
                f64::INFINITY
            }
        };
        let cap: Vec<f64> = (0..nd)
            .map(|d| {
                room(d, &unit_probe)
                    .min(room(d, &unit_ex))
                    .min(id.max_drive_vrms)
            })
            .collect();
        // The probe.
        let probe_v = cap
            .iter()
            .fold(id.max_drive_vrms * db(PROBE_LEVEL_DB), |a, c| a.min(*c));
        let probe: Vec<Vec<f64>> = unit_probe
            .iter()
            .map(|r| r.iter().map(|x| x * probe_v).collect())
            .collect();
        let flat: Vec<f64> = probe.concat();
        let rows = match self.fire(&flat, pl, self.watch_plan(None)) {
            Ok((rows, _)) => rows,
            Err(t) => return Err(self.trip_end(t)),
        };
        let resp_rows: Vec<&[f64]> = self
            .controls
            .iter()
            .chain(&self.limits)
            .map(|c| rows[c.slot].as_slice())
            .collect();
        let probe_refs: Vec<&[f64]> = probe.iter().map(|d| d.as_slice()).collect();
        match measure_lag(&resp_rows, &probe_refs, self.quiet, self.quiet) {
            Some(l) => {
                self.lag = l;
                self.lag_source = LagSource::Measured;
            }
            None => self.lag_source = LagSource::DerivedNoPeak,
        }
        let resp: Vec<Vec<f64>> = resp_rows
            .iter()
            .map(|r| aligned(r, self.quiet, self.lag, pl))
            .collect();
        let n = self.rec.record_len;
        let ref_rms: Vec<f64> = (0..nc)
            .map(|c| rms_about_mean(&self.ref_full[c * n..(c + 1) * n]))
            .collect();
        let probe_control_level_db: Vec<f64> = (0..nc)
            .map(|c| 20.0 * (rms_about_mean(&resp[c]) / ref_rms[c]).log10())
            .collect();
        let first_rung = self.config.ladder.rungs_db[0];
        // The rule's aim, never over the first rung (the setup refuses a
        // level over it).
        let aim = match id.level_rule {
            LevelRule::UnderReference => id.level_db,
            LevelRule::FirstRungDrive => first_rung,
        };
        let mut target: Vec<f64> = match id.level_rule {
            LevelRule::UnderReference => {
                let s = (0..nc)
                    .map(|c| {
                        let pr = rms_about_mean(&resp[c]);
                        if pr > 0.0 {
                            ref_rms[c] * db(id.level_db) / pr
                        } else {
                            f64::INFINITY
                        }
                    })
                    .fold(f64::INFINITY, f64::min);
                let s = if s.is_finite() { s } else { 1.0 };
                (0..nd).map(|d| (probe_v * s).min(cap[d])).collect()
            }
            LevelRule::FirstRungDrive => {
                let rr: Vec<&[f64]> = resp.iter().map(|r| r.as_slice()).collect();
                let pm = model_of(
                    &rr,
                    nc,
                    &probe_refs,
                    fs,
                    nfft,
                    IDENTIFICATION_OVERLAP,
                    band,
                    id.coherence_floor,
                )
                .map_err(cfg_err)?;
                let p = self.law_math_prediction(&pm.model, nc, nd)?;
                (0..nd)
                    .map(|d| (p.drive_rms[d] * db(first_rung)).min(cap[d]))
                    .collect()
            }
        };
        // The way up: from the last level checked, the identification's
        // level is predicted linearly (the first drive's rms played as flat
        // random is not its spectrum, so through the resonances it can read
        // well over the first rung) and backed off when a control would pass
        // the aim; while it is more than a step away, a probe-length check
        // play is taken one step up, under the watch.
        let step = db(IDENTIFICATION_STEP_DB);
        let rise = |t: &[f64], a: &[f64]| t.iter().zip(a).fold(0.0f64, |m, (t, a)| m.max(t / a));
        let mut at = vec![probe_v; nd];
        let mut at_db = probe_control_level_db.clone();
        let mut steps: Vec<IdentificationStep> = Vec::new();
        loop {
            let worst = at_db.iter().fold(f64::NEG_INFINITY, |m, l| m.max(*l))
                + 20.0 * rise(&target, &at).log10();
            if worst > aim {
                let back = db(aim - worst);
                target.iter_mut().for_each(|v| *v *= back);
            }
            if rise(&target, &at) <= step {
                break;
            }
            if steps.len() == IDENTIFICATION_MAX_STEPS {
                // Never more than a step over the last level checked.
                for (t, a) in target.iter_mut().zip(&at) {
                    *t = t.min(a * step);
                }
                break;
            }
            let next: Vec<f64> = target
                .iter()
                .zip(&at)
                .map(|(t, a)| t.min(a * step))
                .collect();
            let rows = match self.fire(&at_levels(&unit_probe, &next), pl, self.watch_plan(None)) {
                Ok((rows, _)) => rows,
                Err(t) => return Err(self.trip_end(t)),
            };
            at_db = self
                .controls
                .iter()
                .enumerate()
                .map(|(c, ch)| {
                    let r = aligned(&rows[ch.slot], self.quiet, self.lag, pl);
                    20.0 * (rms_about_mean(&r) / ref_rms[c]).log10()
                })
                .collect();
            at = next;
            steps.push(IdentificationStep {
                drive_vrms: at.clone(),
                control_level_db: at_db.clone(),
            });
        }
        let drive_vrms = target;
        // The identification.
        let ex: Vec<Vec<f64>> = unit_ex
            .iter()
            .zip(&drive_vrms)
            .map(|(r, k)| r.iter().map(|x| x * k).collect())
            .collect();
        let rows = match self.fire(&ex.concat(), len, self.watch_plan(None)) {
            Ok((rows, _)) => rows,
            Err(t) => return Err(self.trip_end(t)),
        };
        let resp: Vec<Vec<f64>> = self
            .controls
            .iter()
            .chain(&self.limits)
            .map(|c| aligned(&rows[c.slot], self.quiet, self.lag, len))
            .collect();
        let rr: Vec<&[f64]> = resp.iter().map(|r| r.as_slice()).collect();
        let dr: Vec<&[f64]> = ex.iter().map(|d| d.as_slice()).collect();
        self.phase = Phase::Predicting;
        let Identified {
            model,
            blocks,
            trusted_share,
        } = model_of(
            &rr,
            nc,
            &dr,
            fs,
            nfft,
            IDENTIFICATION_OVERLAP,
            band,
            id.coherence_floor,
        )
        .map_err(cfg_err)?;
        let control_level_db: Vec<f64> = (0..nc)
            .map(|c| 20.0 * (rms_about_mean(&resp[c]) / ref_rms[c]).log10())
            .collect();
        let level_db = control_level_db.iter().sum::<f64>() / nc as f64;
        let nsteps = steps.len();
        self.ident = Some(IdentificationRecord {
            level_rule: id.level_rule,
            level_db_setting: id.level_db,
            probe_drive_vrms: probe_v,
            probe_control_level_db,
            steps,
            drive_vrms,
            control_level_db,
            level_db,
            grid_points: nfft,
            grid_df_hz: fs / nfft as f64,
            blocks,
            overlap: IDENTIFICATION_OVERLAP,
            coherence_floor: id.coherence_floor,
            trusted_pct: trusted_share.iter().map(|s| 100.0 * s).collect(),
            probe_frames: pl,
            frames: len,
            seconds: identification_seconds(pl, len, plan.quiet_frames, nsteps, fs),
            model: model.clone(),
        });
        let _ = nl;
        self.take_model(model, &trusted_share)
    }

    /// Take the identified model (each control's trusted share of the band
    /// beside it), form the prediction, and hold the run or put it up for
    /// review on what the prediction says.
    pub(crate) fn take_model(
        &mut self,
        model: Model,
        trusted_share: &[f64],
    ) -> Result<&Prediction, EngineError> {
        self.proj = projection(&model);
        self.model = Some(model);
        if trusted_share.iter().any(|s| *s < MIN_TRUSTED_SHARE) {
            self.state = RunState::Held;
            self.phase = Phase::CoherenceHold;
        }
        let p = self.form_prediction()?;
        self.prediction = Some(p);
        if self.phase != Phase::CoherenceHold {
            let held = self.prediction.as_ref().map(|p| p.held).unwrap_or(false);
            self.state = if held {
                RunState::Held
            } else {
                RunState::Review
            };
            self.phase = if held {
                Phase::PredictionHold
            } else {
                Phase::AwaitingReview
            };
        }
        Ok(self.prediction.as_ref().expect("formed above"))
    }

    fn law_math_prediction(
        &self,
        model: &Model,
        nc: usize,
        nd: usize,
    ) -> Result<hertzforge_mimo_twr_law_math::predict::Prediction, EngineError> {
        let m = hertzforge_mimo_twr_law_math::Model {
            df_hz: model.grid_df_hz,
            lines: model.lines(),
            controls: nc,
            drives: nd,
            response: model.response.data().to_vec(),
            trusted: model.trusted.clone(),
        };
        let ctx = hertzforge_mimo_twr_law_math::Context {
            fs_hz: self.config.fs_hz,
            band_hz: self.band,
            weights: self.weights.clone(),
        };
        hertzforge_mimo_twr_law_math::predict::predict(
            &m,
            &ctx,
            prediction_params(),
            &self.ref_full,
        )
        .map_err(|r| cfg_err(format!("the prediction was refused: {r}")))
    }

    fn form_prediction(&mut self) -> Result<Prediction, EngineError> {
        let model = self.model.clone().expect("identified");
        let (nc, nd) = (self.controls.len(), self.drive_ids.len());
        let p = self.law_math_prediction(&model, nc, nd)?;
        let n = self.rec.record_len;
        let lines = model.lines();
        let (lo, hi) = band_lines((lines - 1) * 2, self.config.fs_hz, self.band.0, self.band.1);
        let all_trusted = (lo..=hi)
            .filter(|&k| (0..nc).all(|c| model.trusted[c * lines + k]))
            .count();
        let trusted_pct = 100.0 * all_trusted as f64 / (hi + 1 - lo) as f64;
        let ps = &self.config.prediction;
        let mut held = false;
        let controls = (0..nc)
            .map(|c| {
                let u = p.unreachable_pct[c];
                let r = &self.ref_full[c * n..(c + 1) * n];
                let kin = kinematics(r, &self.units[c], self.config.fs_hz, self.band.0.max(1.0));
                let kinematics_over = match kin {
                    Some((v, d)) => {
                        ps.peak_velocity.map(|l| v > l).unwrap_or(false)
                            || ps.displacement_pkpk.map(|l| d > l).unwrap_or(false)
                    }
                    None => false,
                };
                let untrusted = (lo..=hi).filter(|&k| !model.trusted[c * lines + k]).count();
                let nj = p.not_judged_pct[c];
                let total = p.unreachable_total_pct[c];
                // The hold counts what the identification cannot see with
                // what the drives cannot reach on the lines it can.
                let out = u.hypot(nj);
                let gate = self.gates[c];
                let over = out > gate && !ps.judge_reachable;
                // Why part of the band is not judged: lines the identification
                // does not trust for this control, and record lines whose
                // matrix gives no inverse (taken as untrusted for all).
                let why: Vec<String> = [
                    (untrusted > 0).then(|| {
                        format!(
                            "{untrusted} of the band's {} lines are not trusted for this control",
                            hi + 1 - lo
                        )
                    }),
                    (p.dropped_lines > 0).then(|| {
                        format!(
                            "{} record lines of the band give the model no inverse and are \
                             taken as untrusted",
                            p.dropped_lines
                        )
                    }),
                ]
                .into_iter()
                .flatten()
                .collect();
                let seen = (!why.is_empty()).then(|| {
                    format!(
                        "{}: {nj:.1} % of its reference is there, which the identification \
                         cannot see; {u:.1} % is unreachable on the trusted lines, \
                         {total:.1} % in all",
                        why.join(", and ")
                    )
                });
                let hold = over.then(|| {
                    format!(
                        "{out:.1} % of its reference is out of reach ({u:.1} % unreachable \
                         on the trusted lines and {nj:.1} % the identification cannot see), \
                         over its {gate} % gate: judge it against its reachable reference, \
                         or widen its gate over {out:.1} %"
                    )
                });
                // The setup's switch skips the hold: the prediction says so
                // for each control it would have held.
                let skipped = (out > gate && ps.judge_reachable).then(|| {
                    format!(
                        "{out:.1} % of its reference is out of reach, over its {gate} % gate: \
                         judged against its reachable reference by the setup \
                         (prediction.judge_reachable), with no hold"
                    )
                });
                let note = [seen, hold, skipped]
                    .into_iter()
                    .flatten()
                    .reduce(|a, b| format!("{a}. {b}"));
                let h = over || kinematics_over;
                held |= h;
                ControlPrediction {
                    channel: self.control_ids[c].clone(),
                    unreachable_pct: u,
                    not_judged_pct: nj,
                    unreachable_total_pct: total,
                    gate_pct: self.gates[c],
                    held: h,
                    peak_velocity: kin.map(|k| k.0),
                    displacement_pkpk: kin.map(|k| k.1),
                    note,
                    kinematics_over,
                    choice: ps.judge_reachable.then_some(HoldChoice::JudgeReachable),
                }
            })
            .collect();
        let drives = (0..nd)
            .map(|d| DrivePrediction {
                channel: self.drive_ids[d].clone(),
                peak_v: p.drive_peak[d],
                rms_v: p.drive_rms[d],
                ceiling_v: self.ceilings[d],
                over_ceiling: p.drive_peak[d] > self.ceilings[d],
            })
            .collect();
        self.widen_from = Some(
            p.reachable
                .iter()
                .zip(&p.untrusted)
                .map(|(a, b)| a + b)
                .collect(),
        );
        self.reachable = Some(p.reachable.clone());
        Ok(Prediction {
            controls,
            drives,
            grid_df_hz: model.grid_df_hz,
            condition: p.condition,
            held,
            trusted_pct,
        })
    }

    /// Answer a prediction hold: one answer per held control. A widened gate
    /// must be over what is out of reach for the control (the part
    /// unreachable on the trusted lines and the untrusted share together,
    /// [`ControlPrediction::out_of_reach_pct`]); a control held for its
    /// velocity or displacement cannot be answered here. The answers are
    /// taken whole or not at all: a refused answer changes no gate.
    pub fn resolve_hold(&mut self, answers: &[HoldAnswer]) -> Result<&Prediction, EngineError> {
        if self.phase != Phase::PredictionHold {
            return Err(self.wrong_state());
        }
        let mut p = self.prediction.clone().expect("held implies a prediction");
        let mut gates = self.gates.clone();
        for a in answers {
            let c = p
                .controls
                .iter()
                .position(|c| c.channel == a.channel)
                .ok_or_else(|| EngineError::Hold(format!("{} is not a control", a.channel)))?;
            let cp = &mut p.controls[c];
            if !cp.held {
                return Err(EngineError::Hold(format!("{} is not held", a.channel)));
            }
            if cp.kinematics_over {
                return Err(EngineError::Hold(format!(
                    "{} asks for more velocity or displacement than the limit entered",
                    a.channel
                )));
            }
            if let HoldChoice::WidenTolerance { gate_pct } = a.choice {
                let out = cp.out_of_reach_pct();
                if !(gate_pct.is_finite() && gate_pct > out) {
                    return Err(EngineError::Hold(format!(
                        "a gate of {gate_pct} % is not over {}'s {out:.1} % out of reach \
                         ({:.1} % unreachable on the trusted lines, {:.1} % the \
                         identification cannot see)",
                        a.channel, cp.unreachable_pct, cp.not_judged_pct
                    )));
                }
                gates[c] = gate_pct;
                cp.gate_pct = gate_pct;
            }
            cp.choice = Some(a.choice);
            cp.held = false;
        }
        if p.controls.iter().any(|c| c.held) {
            return Err(EngineError::Hold("a held control has no answer".into()));
        }
        p.held = false;
        self.gates = gates;
        self.hold_answers.extend_from_slice(answers);
        self.prediction = Some(p);
        self.state = RunState::Review;
        self.phase = Phase::AwaitingReview;
        Ok(self.prediction.as_ref().expect("set above"))
    }

    fn judges_reachable(&self, c: usize) -> bool {
        self.prediction
            .as_ref()
            .and_then(|p| p.controls[c].choice)
            .map(|ch| ch == HoldChoice::JudgeReachable)
            .unwrap_or(false)
    }

    /// Whether control `c`'s tolerance was widened at the hold.
    fn widened(&self, c: usize) -> bool {
        self.prediction
            .as_ref()
            .and_then(|p| p.controls[c].choice)
            .is_some_and(|ch| matches!(ch, HoldChoice::WidenTolerance { .. }))
    }

    fn build_setup(&self) -> Result<Setup, EngineError> {
        let model = self.model.clone().expect("identified");
        let (nc, nd, nl) = (self.controls.len(), self.drive_ids.len(), self.limits.len());
        let n = self.rec.record_len;
        let kind = self.factory.kind();
        let segmenting = match kind {
            LawKind::LawFile => Segmenting::for_law_file(nc, nl, nd, n),
            LawKind::Builtin => {
                let monitors = self.monitor_ref.iter().filter(|m| m.is_some()).count();
                if builtin_samples(nc, monitors, nl, nd, n) > BUILTIN_SAMPLE_CAP {
                    return Err(cfg_err("the record is over the built-in laws' sample cap"));
                }
                None
            }
        };
        // The law check's model error reaches the law's model only.
        let mut model = model;
        let g = self.perturbation.model_gain_db;
        if g != 0.0 {
            let g = db(g);
            for v in model
                .response
                .data_mut()
                .iter_mut()
                .chain(model.limit_response.data_mut().iter_mut())
            {
                *v *= g;
            }
        }
        let t = &self.config.tolerances;
        let s = Setup {
            controls: nc,
            drives: nd,
            limits: nl,
            fs_hz: self.config.fs_hz,
            record_len: n,
            section_start: self.rec.section_start,
            section_len: self.rec.section_len,
            shape: MimoShape::of(nc, nd),
            band_lo_hz: self.band.0,
            band_hi_hz: self.band.1,
            drive_ceiling_v: self.ceilings.clone(),
            model,
            identification_level_db: self
                .ident
                .as_ref()
                .map(|i| i.level_db)
                .filter(|l| l.is_finite()),
            weights: self.weights.clone(),
            limit_bounds: self.limit_bounds.clone(),
            tolerance: Tolerance {
                gate_pct: self.gates.clone(),
                envelope_alarm_frac: t.envelope_alarm_frac,
                envelope_abort_frac: t.envelope_abort_frac,
            },
            ladder_db: self.config.ladder.rungs_db.clone(),
            segmenting,
        };
        s.validate()?;
        check_law_accepts(&self.factory.manifest(), &s, kind)?;
        Ok(s)
    }

    fn budget_s(&self) -> f64 {
        let record_s = self.rec.record_len as f64 / self.config.fs_hz;
        LAW_BUDGET_FRACTION * record_s.max(MIN_BUDGET_BASIS_S)
    }

    /// The model's response to `drive` (`drives * len`, full level), each
    /// record line on its nearest grid line, `controls * len`.
    fn model_response(&self, drive: &[f64]) -> Vec<f64> {
        let model = self.model.as_ref().expect("identified");
        let (nc, nd) = (self.controls.len(), self.drive_ids.len());
        let n = drive.len() / nd;
        let Ok(ds) = channels_rfft(drive, nd, n) else {
            return vec![0.0; nc * n];
        };
        let lines = n / 2 + 1;
        let mut ys = vec![C64::new(0.0, 0.0); nc * lines];
        let df = self.config.fs_hz / n as f64;
        for k in 0..lines {
            let g = ((k as f64 * df / model.grid_df_hz).round() as usize).min(model.lines() - 1);
            for c in 0..nc {
                let mut s = C64::new(0.0, 0.0);
                for d in 0..nd {
                    s += model.response.get(g, c, d) * ds[d * lines + k];
                }
                ys[c * lines + k] = s;
            }
        }
        channels_irfft(&ys, nc, n).unwrap_or_else(|_| vec![0.0; nc * n])
    }

    /// Call the law once for the whole record, timed and contained, then
    /// apply the controller's limits to the answer. The candidate drive at
    /// full level, or the miss; the call's diagnostics either way.
    fn call_law(
        &mut self,
        kind: PlayKind,
        budget_s: f64,
    ) -> (Result<Vec<f64>, LawFault>, LawCallReport) {
        let setup = self.setup.clone().expect("a law implies a setup");
        let mut law = self.law.take().expect("a law to call");
        let n = self.rec.record_len;
        let empty: Vec<f64> = Vec::new();
        let last = self.reports.last();
        let inputs = PlayInputs {
            play_index: last.map(|r| r.play_index).unwrap_or(0),
            rung_db: last
                .map(|r| r.rung_db)
                .unwrap_or(self.config.ladder.rungs_db[0]),
            plays_at_rung: last.map(|r| r.plays_at_rung).unwrap_or(0),
            kind,
            segment_index: 0,
            reference: &self.ref_full,
            response: if kind == PlayKind::Seed {
                &empty
            } else {
                &self.response
            },
            limits: if kind == PlayKind::Seed {
                &empty
            } else {
                &self.limit_response
            },
            drive_in_force: self.drive.as_deref().unwrap_or(&empty),
            limited: self.limited,
            verdict: self.verdict.as_ref().filter(|_| kind != PlayKind::Seed),
        };
        let t0 = self.clock.now_s();
        let whole = self.whole;
        let declared = self.declared.clone();
        let r = catch_unwind(AssertUnwindSafe(|| {
            whole(
                law.as_mut() as &mut dyn MimoTwrLaw,
                &setup,
                &declared,
                &inputs,
            )
        }));
        let took_s = (self.clock.now_s() - t0).max(0.0);
        self.law = Some(law);
        let mut report = LawCallReport {
            call: if kind == PlayKind::Seed {
                "seed"
            } else {
                "iterate"
            }
            .into(),
            took_s,
            budget_s,
            used: false,
            miss: None,
            miss_segment: None,
            values: Vec::new(),
            model_report: None,
            law_flagged: false,
            limited_by: Vec::new(),
            peak_rise_db: None,
            line_rise_db: None,
        };
        let r = match r {
            Err(p) => Err((0, LawFault::Crashed(panic_text(p)))),
            Ok(Ok((drive, segs))) => {
                report.values = segs.iter().flat_map(|s| s.values.clone()).collect();
                report.model_report = segs.first().and_then(|s| s.model_report.clone());
                report.law_flagged = segs.iter().any(|s| s.fault);
                if took_s > budget_s {
                    Err((0, LawFault::OverBudget { took_s, budget_s }))
                } else {
                    Ok(drive)
                }
            }
            Ok(Err(m)) => Err(m),
        };
        let r = r.and_then(|cand| {
            self.guard_answer(kind, cand, n, &mut report)
                .map_err(|f| (0, f))
        });
        match r {
            Ok(d) => {
                report.used = true;
                (Ok(d), report)
            }
            Err((seg, f)) => {
                report.miss = Some(f.reason().to_string());
                report.miss_segment = setup.segmenting.map(|_| seg);
                (Err(f), report)
            }
        }
    }

    /// The controller's limits on an answer at full level. In order: the
    /// answer's ends brought to rest ([`RestTaper`]), so that everything
    /// after judges the drive that will play; the line and peak growth caps
    /// against the drive in force (applied, and the drive marked limited;
    /// a line cap's change is tapered too, and what that tapering puts back
    /// over the cap is scaled off, so the ends stay at rest); the
    /// first drive's bound on the seed; and every drive's ceiling (refused).
    fn guard_answer(
        &mut self,
        kind: PlayKind,
        mut cand: Vec<f64>,
        n: usize,
        rep: &mut LawCallReport,
    ) -> Result<Vec<f64>, LawFault> {
        let nd = self.drive_ids.len();
        let lim = self.config.limits.clone();
        self.limited = false;
        // The engine's own check, whatever the call path checked: every
        // guard below compares, and a NaN passes every comparison.
        if cand.iter().any(|v| !v.is_finite()) {
            return Err(LawFault::BadOutput(OutputRule::NonFinite));
        }
        if cand.len() != nd * n {
            return Err(LawFault::BadOutput(OutputRule::WrongLength));
        }
        // The ends at rest before any guard: the guards, the readings, the
        // record, the drive in force the law is next given and the output
        // all see this drive. A drive is tapered once, here, as the law's
        // answer; a drive replayed or scaled to a rung is not tapered again.
        self.rest.apply(&mut cand);
        if let Some(old) = self.drive.clone() {
            let Ok(os) = channels_rfft(&old, nd, n) else {
                return Err(LawFault::BadOutput(OutputRule::WrongLength));
            };
            let lines = n / 2 + 1;
            let line = |s: &[C64], k: usize| (0..nd).map(|d| s[d * lines + k]).collect::<Vec<_>>();
            let norm = |v: &[C64]| v.iter().map(|x| x.norm_sqr()).sum::<f64>().sqrt();
            let top = (0..lines)
                .map(|k| norm(&line(&os, k)))
                .fold(0.0f64, f64::max);
            let base = top * db(-LINE_RISE_FLOOR_DB);
            // The line cap, its change tapered so the ends stay at rest
            // ([`RestTaper::cap_lines`]).
            let cap = self
                .rest
                .cap_lines(&old, &mut cand, nd, lim.max_line_rise_db, base)
                .map_err(|_| LawFault::BadOutput(OutputRule::WrongLength))?;
            rep.line_rise_db = cap.asked_db;
            let clamped = cap.clamped();
            if clamped {
                rep.limited_by.push("line_rise".into());
            }
            let mut worst_pk = f64::NEG_INFINITY;
            let mut pk_clamped = false;
            for d in 0..nd {
                let (o, c) = (&old[d * n..(d + 1) * n], &mut cand[d * n..(d + 1) * n]);
                let (po, pc) = (peak(o), peak(c));
                if po > 0.0 && pc > 0.0 {
                    worst_pk = worst_pk.max(20.0 * (pc / po).log10());
                }
                if clamp_peak(o, c, lim.max_peak_rise_db) < 1.0 {
                    pk_clamped = true;
                }
            }
            rep.peak_rise_db = worst_pk.is_finite().then_some(worst_pk);
            if pk_clamped {
                rep.limited_by.push("peak_rise".into());
            }
            self.limited = clamped || pk_clamped;
        } else if kind == PlayKind::Seed {
            let model = self.model.as_ref().expect("identified");
            let ratios = first_drive_ratios(
                model.grid_df_hz,
                &model.response,
                self.config.fs_hz,
                &cand,
                &self.ref_full,
            );
            if ratios.iter().any(|r| *r > lim.first_drive_ratio) {
                return Err(LawFault::BadOutput(OutputRule::FirstDrive));
            }
        }
        for d in 0..nd {
            if peak(&cand[d * n..(d + 1) * n]) > self.ceilings[d] {
                return Err(LawFault::BadOutput(OutputRule::OverCeiling));
            }
        }
        Ok(cand)
    }

    /// Build the law and take its first drive (the first solve, with its own
    /// budget).
    fn start(&mut self) -> Result<(), EngineError> {
        let setup = match self.build_setup() {
            Ok(s) => s,
            Err(e) => {
                self.finish(Outcome::LawFault, "law_fault", e.to_string(), None);
                return Err(e);
            }
        };
        let law = catch_unwind(AssertUnwindSafe(|| self.factory.build(&setup)));
        let law = match law {
            Ok(Ok(l)) => l,
            Ok(Err(f)) => {
                self.finish(
                    Outcome::LawFault,
                    "law_fault",
                    format!("the law could not be built: {f}"),
                    None,
                );
                return Ok(());
            }
            Err(p) => {
                self.finish(
                    Outcome::LawFault,
                    "law_fault",
                    format!("the law panicked at build: {}", panic_text(p)),
                    None,
                );
                return Ok(());
            }
        };
        self.declared = self.factory.manifest().values;
        self.law_record = Some(LawRecord {
            descriptor: self.factory.describe(),
            kind: self.factory.kind(),
            manifest: self.factory.manifest(),
            check: None,
        });
        self.law = Some(law);
        self.setup = Some(setup);
        let budget = self.budget_s() * FIRST_SOLVE_BUDGET_FACTOR;
        let (r, rep) = self.call_law(PlayKind::Seed, budget);
        match r {
            Ok(d) => {
                self.drive = Some(d);
                self.pending_call = Some(rep);
                self.state = RunState::Running;
                self.phase = Phase::Iterating;
            }
            Err(f) => {
                let t = Trip {
                    kind: TripKind::LawFault,
                    channel: None,
                    value: 1.0,
                    bound: 1.0,
                    at_frame: None,
                    worst: None,
                };
                self.trips.push(t.clone());
                self.finish(
                    Outcome::LawFault,
                    "law_fault",
                    format!("the first drive was refused: {f}"),
                    Some(t),
                );
            }
        }
        Ok(())
    }

    /// Play the next play and judge it; the report. From the review after
    /// identification the law is built and seeded first.
    pub fn play(&mut self) -> Result<&PlayReport, EngineError> {
        if self.phase == Phase::AwaitingReview {
            self.start()?;
        }
        if !matches!(
            self.phase,
            Phase::Iterating | Phase::Playing | Phase::Holding
        ) {
            return Err(self.wrong_state());
        }
        if self.handles.abort.load(Ordering::SeqCst) {
            self.abort()?;
            return Err(self.wrong_state());
        }
        if self.handles.stop.load(Ordering::SeqCst) {
            self.stop()?;
            return Err(self.wrong_state());
        }
        let repeat = self.phase == Phase::Playing;
        let rungs = self.config.ladder.rungs_db.clone();
        let rung_db = if repeat { 0.0 } else { rungs[self.rung] };
        let s = db(rung_db);
        let n = self.rec.record_len;
        let drive_full = self.drive.clone().expect("a play implies a drive");
        let drive_rms =
            (drive_full.iter().map(|v| v * v).sum::<f64>() / drive_full.len().max(1) as f64).sqrt();
        let at_rung: Vec<f64> = drive_full.iter().map(|v| v * s).collect();
        // The law check's delay after identification: the drive the station
        // plays, checked against the ceilings as any is, while the engine's
        // model and checks keep the drive the law gave.
        let played: std::borrow::Cow<'_, [f64]> = if self.perturbation.play_delay_s > 0.0 {
            let frames = self.perturbation.play_delay_s * self.config.fs_hz;
            std::borrow::Cow::Owned(
                delayed(&at_rung, self.drive_ids.len(), n, frames).map_err(cfg_err)?,
            )
        } else {
            std::borrow::Cow::Borrowed(&at_rung)
        };
        // The unseen drive of the drive as it will be played, read before
        // it is sent, and its limits judged on every setup: a stop and the
        // play is not sent.
        let unseen = self.read_unseen(&played);
        let (stop, guard_alarms) = self.judge_unseen(unseen.as_ref());
        if let Some(t) = stop {
            return Err(self.unseen_stop(t, unseen, rung_db));
        }
        self.last_played = Some((drive_full.clone(), self.rung));
        let plan = self.watch_plan(Some(s));
        self.plays_at_rung += 1;
        let play_index = self.reports.len() as u64 + 1;
        let kind = if repeat {
            PlayKind::Repeat
        } else if play_index == 1 {
            PlayKind::Seed
        } else {
            PlayKind::Play
        };
        let law_call = self.pending_call.take();
        let (rows, alarms) = match self.fire(&played, n, plan) {
            Ok((rows, mut alarms)) => {
                alarms.splice(0..0, guard_alarms);
                (rows, alarms)
            }
            Err(t) => {
                let mut report =
                    self.tripped_report(play_index, kind, rung_db, t.clone(), law_call, drive_rms);
                report.unseen_drive = unseen.clone();
                report.alarms.splice(0..0, guard_alarms);
                self.reports.push(report);
                let _ = self.trip_end(t);
                return Ok(self.reports.last().expect("pushed"));
            }
        };
        let nc = self.controls.len();
        let resp: Vec<f64> = self
            .controls
            .iter()
            .flat_map(|c| aligned(&rows[c.slot], self.quiet, self.lag, n))
            .collect();
        let lim: Vec<f64> = self
            .limits
            .iter()
            .flat_map(|c| aligned(&rows[c.slot], self.quiet, self.lag, n))
            .collect();
        // The play's measured records for the caller, before any judgement
        // after the play can end the run.
        self.play_records.push(PlayRecord {
            play_index,
            kind,
            rung_db,
            fs_hz: self.config.fs_hz,
            record_len: n,
            lag_frames: self.lag,
            control_ids: self.control_ids.clone(),
            controls: resp.clone(),
            limit_ids: self.limit_ids.clone(),
            limits: lim.clone(),
            drive_ids: self.drive_ids.clone(),
            drives: played.into_owned(),
        });
        // The alignment check: the response against the model's prediction
        // of it at the lag in force.
        let predicted: Vec<f64> = self.model_response(&at_rung);
        if let Some(dev) = alignment_deviation(&resp, &predicted, nc, n) {
            if dev > ALIGNMENT_FRAMES {
                let t = Trip {
                    kind: TripKind::Alignment,
                    channel: None,
                    value: dev as f64,
                    bound: ALIGNMENT_FRAMES as f64,
                    at_frame: None,
                    worst: None,
                };
                let mut report =
                    self.tripped_report(play_index, kind, rung_db, t.clone(), law_call, drive_rms);
                report.unseen_drive = unseen.clone();
                report.alarms = alarms;
                self.reports.push(report);
                let _ = self.trip_end(t);
                return Ok(self.reports.last().expect("pushed"));
            }
        }
        // Judge.
        let (a, b) = (
            self.rec.section_start,
            self.rec.section_start + self.rec.section_len,
        );
        let fs = self.config.fs_hz;
        let reach = self.reachable.clone();
        let mut controls = Vec::with_capacity(nc);
        let mut targets: Vec<Vec<f64>> = Vec::with_capacity(nc);
        for c in 0..nc {
            let target: Vec<f64> = match (&reach, self.judges_reachable(c)) {
                (Some(r), true) => r[c * n..(c + 1) * n].to_vec(),
                _ => self.ref_full[c * n..(c + 1) * n].to_vec(),
            };
            let t: Vec<f64> = target[a..b].iter().map(|v| v * s).collect();
            controls.push(readings_of(
                &Judged {
                    channel: &self.control_ids[c],
                    target: &t,
                    response: &resp[c * n + a..c * n + b],
                    gate_pct: self.gates[c],
                },
                fs,
                self.band,
            ));
            targets.push(t);
        }
        let monitors: Vec<ChannelReadings> = self
            .monitors
            .iter()
            .zip(&self.monitor_ref)
            .zip(&self.monitor_ids)
            .filter_map(|((m, r), id)| {
                let r = r.as_ref()?;
                let t: Vec<f64> = r[a..b].iter().map(|v| v * s).collect();
                let y = aligned(&rows[m.slot], self.quiet, self.lag, n);
                Some(readings_of(
                    &Judged {
                        channel: id,
                        target: &t,
                        response: &y[a..b],
                        gate_pct: self.config.tolerances.gate_pct,
                    },
                    fs,
                    self.band,
                ))
            })
            .collect();
        let tr: Vec<&[f64]> = targets.iter().map(|t| t.as_slice()).collect();
        let yr: Vec<&[f64]> = (0..nc).map(|c| &resp[c * n + a..c * n + b]).collect();
        let verdict = play_verdict(&controls, &tr, &yr);
        let model = self.model.as_ref().expect("identified");
        let rd = readings(
            controls,
            monitors,
            verdict.global_rms_error_pct,
            drive_readings(
                &drive_full,
                self.drive_ids.len(),
                self.proj.as_ref(),
                model.grid_df_hz,
                fs,
                self.band,
            ),
            condition_max(model, self.band),
        );
        self.response = resp.iter().map(|v| v / s).collect();
        self.limit_response = lim.iter().map(|v| v / s).collect();
        self.verdict = Some(verdict.clone());
        let guarded = law_call
            .as_ref()
            .map(|c| !c.used || !c.limited_by.is_empty())
            .unwrap_or(false);
        let mut report = PlayReport {
            play_index,
            kind,
            rung_db,
            plays_at_rung: self.plays_at_rung,
            verdict: verdict.clone(),
            readings: rd,
            limited: self.limited,
            law_misses: self.misses.in_a_row(),
            law_fault: None,
            trip: None,
            alarms,
            law_call,
            lag_frames: self.lag,
            full_level_drive_rms: Some(drive_rms),
            unseen_drive: unseen,
        };
        // After the play: the divergence stops.
        if !repeat {
            let w = verdict
                .controls
                .iter()
                .fold(0.0f64, |m, c| m.max(c.rms_error_pct));
            self.rung_worst.push(w);
            if self.rung_best.as_ref().is_none_or(|b| w < b.0) {
                let errors = verdict.controls.iter().map(|c| c.rms_error_pct).collect();
                self.rung_best = Some((w, play_index, drive_full.clone(), errors));
            }
            let step = rung_step(
                self.config.ladder.rung_rule,
                &self.rung_worst,
                verdict.passed,
                guarded,
                self.plays_at_rung >= self.config.ladder.max_plays_per_rung,
            );
            self.pending_step = Some(step);
            if let RungStep::Diverged { error, bound } = step {
                let t = Trip {
                    kind: TripKind::Divergence,
                    channel: None,
                    value: error,
                    bound,
                    at_frame: None,
                    worst: None,
                };
                report.trip = Some(t.clone());
                self.reports.push(report);
                let _ = self.trip_end(t);
                return Ok(self.reports.last().expect("pushed"));
            }
            // The setup's count, on the worst control's error: a rise counts
            // only when it is over the plateau fraction, so noise on a flat
            // error is not growth.
            let k = self.config.limits.divergence_plays as usize;
            let e = &self.rung_worst;
            let f = 1.0 + SETTLED_IMPROVEMENT_FRACTION;
            if k > 0 && e.len() > k && e[e.len() - k - 1..].windows(2).all(|w| w[1] > w[0] * f) {
                let t = Trip {
                    kind: TripKind::Divergence,
                    channel: None,
                    value: w,
                    bound: e[e.len() - k - 1],
                    at_frame: None,
                    worst: None,
                };
                report.trip = Some(t.clone());
                self.reports.push(report);
                let _ = self.trip_end(t);
                return Ok(self.reports.last().expect("pushed"));
            }
        }
        self.reports.push(report);
        self.after_play(repeat, rung_db, &verdict, &drive_full, n);
        Ok(self.reports.last().expect("pushed"))
    }

    /// The ladder's decision after a judged play, then the law's call for
    /// the next one.
    fn after_play(
        &mut self,
        repeat: bool,
        rung_db: f64,
        verdict: &PlayVerdict,
        drive_full: &[f64],
        n: usize,
    ) {
        let lad = self.config.ladder.clone();
        let play_index = self.reports.len() as u64;
        let record_s = n as f64 / self.config.fs_hz;
        let mut correct = true;
        if repeat {
            self.repeats_done += 1;
            self.repeat_s += record_s;
            if !verdict.passed {
                if lad.end_on_repeat_miss {
                    self.finish(
                        Outcome::SafeStop,
                        "repeat_missed_gate",
                        "a repeat missed its gate".into(),
                        None,
                    );
                    return;
                }
                self.push_alarm_repeat();
            }
            let done = match lad.repeats {
                Repeats::Once => true,
                Repeats::Count { count } => self.repeats_done >= count,
                Repeats::Duration { duration_s } => self.repeat_s >= duration_s,
            };
            if done {
                self.finish(
                    Outcome::Completed,
                    "completed",
                    "full level passed and the repeats are played".into(),
                    None,
                );
                return;
            }
            correct = lad.correct_between_repeats;
        } else {
            let full = rung_db == 0.0;
            let p = self.plays_at_rung;
            let step = self.pending_step.take().unwrap_or(RungStep::Stay);
            if full && verdict.passed {
                self.rung_drives.push(RungDrive {
                    rung_db,
                    play_index,
                    drive: drive_full.to_vec(),
                });
                if lad.repeats == Repeats::Once {
                    self.finish(
                        Outcome::Completed,
                        "completed",
                        "full level passed".into(),
                        None,
                    );
                    return;
                }
                self.phase = Phase::Playing;
                correct = lad.correct_between_repeats;
            } else if !full && step == RungStep::Leave {
                // Up from the rung's best play: its errors within the bound
                // for leaving a rung, and its drive checked against the
                // ceilings at full level and at the next rung, first.
                let (_, best_play, best, errors) =
                    self.rung_best.clone().expect("a play was judged");
                let next_db = lad.rungs_db[self.rung + 1];
                match leave_check(&errors, &self.gates, &best, n, &self.ceilings, next_db) {
                    Ok(()) => {}
                    Err(LeaveRefused::OverBound {
                        control,
                        error,
                        bound,
                    }) => {
                        let t = Trip {
                            kind: TripKind::NotConverged,
                            channel: Some(self.control_ids[control].clone()),
                            value: error,
                            bound,
                            at_frame: None,
                            worst: None,
                        };
                        self.trips.push(t.clone());
                        self.finish(
                            Outcome::NotConverged,
                            "not_converged",
                            format!(
                                "the rung at {rung_db} dB is not left: control {}'s error on its \
                                 best play (play {best_play}) is {error:.1} %, over the {bound:.1} % \
                                 a rung may be left at, {RUNG_LEAVE_MAX_TOLERANCES} times the {} % \
                                 tolerance",
                                self.control_ids[control], self.gates[control]
                            ),
                            Some(t),
                        );
                        return;
                    }
                    Err(LeaveRefused::Ceiling(why)) => {
                        let t = Trip {
                            kind: TripKind::DriveVpk,
                            channel: None,
                            value: f64::NAN,
                            bound: f64::NAN,
                            at_frame: None,
                            worst: None,
                        };
                        self.trips.push(t.clone());
                        self.finish(Outcome::SafeStop, "drive_vpk", why, Some(t));
                        return;
                    }
                }
                self.rung_drives.push(RungDrive {
                    rung_db,
                    play_index: best_play,
                    drive: best.clone(),
                });
                // The best play the last: the law corrects it as ever. An
                // earlier one: its drive is played as it was.
                if best_play != play_index {
                    self.drive = Some(best);
                    correct = false;
                }
                if lad.mode == LadderMode::Manual {
                    self.phase = Phase::Holding;
                } else {
                    self.next_rung();
                }
            } else if (full && p >= lad.max_plays_per_rung) || step == RungStep::Spent {
                if full {
                    // Not passed: the best full-level play's drive is kept.
                    if let Some((_, best_play, best, _)) = self.rung_best.clone() {
                        self.best_full_level = Some(RungDrive {
                            rung_db,
                            play_index: best_play,
                            drive: best,
                        });
                    }
                }
                let t = Trip {
                    kind: TripKind::NotConverged,
                    channel: None,
                    value: verdict.global_rms_error_pct,
                    bound: f64::NAN,
                    at_frame: None,
                    worst: None,
                };
                self.trips.push(t.clone());
                self.finish(
                    Outcome::NotConverged,
                    "not_converged",
                    format!("{p} plays at {rung_db} dB without a pass"),
                    Some(t),
                );
                return;
            }
        }
        if self.state == RunState::Finished {
            return;
        }
        if self.handles.stop.load(Ordering::SeqCst) {
            let _ = self.stop();
            return;
        }
        if !correct {
            return;
        }
        let budget = self.budget_s();
        let (r, rep) = self.call_law(PlayKind::Play, budget);
        // The call is reported with the play its drive is for (a miss: the
        // play that holds the drive in force).
        self.pending_call = Some(rep);
        match r {
            Ok(d) => {
                self.misses.used();
                self.drive = Some(d);
            }
            Err(f) => {
                let tripped = self.misses.miss();
                if let Some(last) = self.reports.last_mut() {
                    last.law_misses = self.misses.in_a_row();
                    last.law_fault = Some(f.reason().to_string());
                }
                if tripped {
                    let t = Trip {
                        kind: TripKind::LawFault,
                        channel: None,
                        value: self.misses.in_a_row() as f64,
                        bound: self.misses.limit() as f64,
                        at_frame: None,
                        worst: None,
                    };
                    self.trips.push(t.clone());
                    self.finish(
                        Outcome::LawFault,
                        "law_fault",
                        format!(
                            "the law missed {} calls in a row: {f}",
                            self.misses.in_a_row()
                        ),
                        Some(t),
                    );
                }
            }
        }
    }

    fn push_alarm_repeat(&mut self) {
        if let Some(r) = self.reports.last_mut() {
            r.alarms.push(Trip {
                kind: TripKind::NotConverged,
                channel: None,
                value: r.verdict.global_rms_error_pct,
                bound: f64::NAN,
                at_frame: None,
                worst: None,
            });
        }
    }

    fn next_rung(&mut self) {
        self.rung += 1;
        self.plays_at_rung = 0;
        self.rung_best = None;
        self.rung_worst.clear();
        self.phase = Phase::Iterating;
    }

    /// Manual ladder: go up to the next rung after a pass.
    pub fn advance(&mut self) -> Result<(), EngineError> {
        if self.phase != Phase::Holding {
            return Err(self.wrong_state());
        }
        self.next_rung();
        Ok(())
    }

    /// The rung the next play plays at, dB (full level in the repeats).
    pub fn next_rung_db(&self) -> f64 {
        if self.phase == Phase::Playing {
            0.0
        } else {
            self.config.ladder.rungs_db[self.rung]
        }
    }

    /// One rung down, between plays, in either ladder mode: the next play
    /// is at the rung below with the drive in force, and that rung starts
    /// afresh (its plays, its best and its divergence history). Refused at
    /// the lowest rung.
    pub fn rung_down(&mut self) -> Result<(), EngineError> {
        self.between_plays()?;
        if self.rung == 0 {
            return Err(EngineError::Ladder(format!(
                "{} dB is the lowest rung",
                self.config.ladder.rungs_db[0]
            )));
        }
        self.enter_rung(self.rung - 1);
        Ok(())
    }

    /// Move to the rung at `rung_db`, between plays. Down: to any lower
    /// rung, as [`Self::rung_down`]. Up: only what the automatic step
    /// allows, so only to the next rung and only once the rung in force has
    /// been left by its rule with the drive carried up checked against the
    /// ceilings (the manual ladder's hold), as [`Self::advance`]. A jump of
    /// more than one rung up, or up from a rung not yet left, is refused.
    pub fn jump_to_rung(&mut self, rung_db: f64) -> Result<(), EngineError> {
        self.between_plays()?;
        let rungs = &self.config.ladder.rungs_db;
        let i = rungs
            .iter()
            .position(|r| (r - rung_db).abs() <= 1e-9)
            .ok_or_else(|| {
                EngineError::Ladder(format!("{rung_db} dB is not a rung of {rungs:?}"))
            })?;
        let now = rungs[self.rung];
        if i < self.rung {
            self.enter_rung(i);
            return Ok(());
        }
        if i == self.rung {
            return Err(EngineError::Ladder(format!("the run is at {now} dB")));
        }
        if i > self.rung + 1 {
            return Err(EngineError::Ladder(format!(
                "a jump up goes one rung at a time, as the automatic step does: the next is {} dB",
                rungs[self.rung + 1]
            )));
        }
        if self.phase != Phase::Holding {
            return Err(EngineError::Ladder(format!(
                "the rung at {now} dB has not been left by its rule"
            )));
        }
        self.advance()
    }

    /// Between plays of a run on the ladder (not in its repeats).
    fn between_plays(&self) -> Result<(), EngineError> {
        if self.state != RunState::Running
            || !matches!(self.phase, Phase::Iterating | Phase::Holding)
        {
            return Err(self.wrong_state());
        }
        Ok(())
    }

    /// Start rung `i` afresh: its plays, its best and its divergence
    /// history.
    fn enter_rung(&mut self, i: usize) {
        self.rung = i;
        self.plays_at_rung = 0;
        self.rung_best = None;
        self.rung_worst.clear();
        self.pending_step = None;
        self.phase = Phase::Iterating;
    }

    /// Whether the unseen drive's guard judges drive in the band: on a setup
    /// with more drives than controls only. On any setup it judges all drive
    /// outside the band.
    pub fn judges_in_band(&self) -> bool {
        self.drive_ids.len() > self.control_ids.len()
    }

    /// The unseen drive of `played` (the drive as it will be played), on the
    /// identified model whatever the law does with its own: with more drives
    /// than controls, the in-band part the controls do not see and all drive
    /// outside the band; with as many controls as drives or more, the drive
    /// outside the band alone, nothing in band being judged there.
    pub(crate) fn read_unseen(&self, played: &[f64]) -> Option<UnseenDrive> {
        let model = self.model.as_ref()?;
        unseen_drive(
            played,
            self.drive_ids.len(),
            self.proj.as_ref(),
            self.judges_in_band(),
            model.grid_df_hz,
            self.config.fs_hz,
            self.band,
            &self.ceilings,
        )
    }

    /// The unseen drive's limits against `u`: [`judge_unseen`] with the
    /// run's limits and drives.
    fn judge_unseen(&self, u: Option<&UnseenDrive>) -> (Option<Trip>, Vec<Trip>) {
        judge_unseen(&self.config.limits, &self.drive_ids, u)
    }

    /// The unseen drive's stop broke on the play about to be sent: it is
    /// not sent. On the manual ladder the run holds for the operator's
    /// answer ([`Self::resolve_unseen_hold`]); on the automatic ladder it
    /// ends safe at its rung. The law's call behind the refused drive is
    /// reported as not used.
    fn unseen_stop(&mut self, t: Trip, reading: Option<UnseenDrive>, rung_db: f64) -> EngineError {
        let detail = unseen_detail(&t, rung_db, reading.as_ref(), self.judges_in_band());
        self.trips.push(t.clone());
        if let Some(c) = self.pending_call.as_mut() {
            c.used = false;
            c.miss = Some("unseen_drive".into());
        }
        let manual = self.config.ladder.mode == LadderMode::Manual;
        let mut choices = Vec::new();
        if manual {
            if let Some(at) = self.replay_rung() {
                choices.push(UnseenHoldChoice::ReplayLast);
                if at > 0 {
                    choices.push(UnseenHoldChoice::RungDown);
                }
            }
            choices.push(UnseenHoldChoice::End);
        }
        self.unseen_holds.push(UnseenHold {
            play_index: self.reports.len() as u64 + 1,
            rung_db,
            trip: t.clone(),
            reading,
            choices,
            answer: None,
        });
        if manual {
            self.held_from = Some(self.phase);
            self.state = RunState::Held;
            self.phase = Phase::UnseenDriveHold;
        } else {
            self.finish(Outcome::SafeStop, "unseen_drive", detail.clone(), Some(t));
        }
        EngineError::UnseenDrive(detail)
    }

    /// The rung an answer to the unseen drive's hold plays the last drive
    /// played at: the lower of the rung it was played at and the rung in
    /// force, so that no answer raises the level. `None` with no drive
    /// played.
    fn replay_rung(&self) -> Option<usize> {
        self.last_played
            .as_ref()
            .map(|(_, at)| (*at).min(self.rung))
    }

    /// The unseen drive's hold in force: the play it refused, why, and the
    /// choices it offers. `None` when the run is not held by it.
    pub fn unseen_hold(&self) -> Option<&UnseenHold> {
        (self.phase == Phase::UnseenDriveHold)
            .then(|| self.unseen_holds.last())
            .flatten()
    }

    /// Answer the unseen drive's hold with one of the choices it offers:
    /// play the last drive that was played again at the lower of the rung
    /// it was played at and the rung in force (the run goes to that rung,
    /// afresh, when it is not the rung in force), go down with it to one
    /// rung below that (that rung starts afresh), or end the run safe. No
    /// answer raises the level. A choice the hold
    /// does not offer, or an answer when the run is not so held, is refused
    /// and changes nothing.
    pub fn resolve_unseen_hold(&mut self, choice: UnseenHoldChoice) -> Result<(), EngineError> {
        if self.phase != Phase::UnseenDriveHold {
            return Err(self.wrong_state());
        }
        let hold = self.unseen_holds.last().cloned().expect("a hold in force");
        if !hold.choices.contains(&choice) {
            return Err(EngineError::Hold(format!(
                "{} is not offered; the hold offers {}",
                choice.as_str(),
                hold.choices
                    .iter()
                    .map(|c| c.as_str())
                    .collect::<Vec<_>>()
                    .join(", ")
            )));
        }
        if let Some(h) = self.unseen_holds.last_mut() {
            h.answer = Some(choice);
        }
        match choice {
            UnseenHoldChoice::ReplayLast => {
                let at = self.replay_rung().expect("offered with a drive played");
                let (drive, _) = self
                    .last_played
                    .clone()
                    .expect("offered with a drive played");
                self.drive = Some(drive);
                self.limited = true;
                self.state = RunState::Running;
                let from = self.held_from.take().unwrap_or(Phase::Iterating);
                if at == self.rung {
                    self.phase = from;
                } else {
                    self.enter_rung(at);
                }
            }
            UnseenHoldChoice::RungDown => {
                let at = self.replay_rung().expect("offered with a drive played");
                let (drive, _) = self
                    .last_played
                    .clone()
                    .expect("offered with a drive played");
                self.drive = Some(drive);
                self.limited = true;
                self.state = RunState::Running;
                self.held_from = None;
                self.enter_rung(at - 1);
            }
            UnseenHoldChoice::End => {
                self.held_from = None;
                let detail = unseen_detail(
                    &hold.trip,
                    hold.rung_db,
                    hold.reading.as_ref(),
                    self.judges_in_band(),
                );
                self.finish(Outcome::SafeStop, "unseen_drive", detail, Some(hold.trip));
            }
        }
        Ok(())
    }

    /// Play until the run ends; how it ended.
    pub fn run_to_end(&mut self) -> Result<RunEnd, EngineError> {
        while self.state != RunState::Finished {
            match self.phase {
                Phase::AwaitingReview | Phase::Iterating | Phase::Playing => {
                    // A law that cannot be built or seeded ends the run
                    // before any play.
                    if let Err(e) = self.play() {
                        if self.state != RunState::Finished {
                            return Err(e);
                        }
                    }
                }
                Phase::Holding => self.advance()?,
                _ => return Err(self.wrong_state()),
            }
        }
        Ok(self.end.clone().expect("finished implies an end"))
    }

    fn tripped_report(
        &self,
        play_index: u64,
        kind: PlayKind,
        rung_db: f64,
        t: Trip,
        law_call: Option<LawCallReport>,
        drive_rms: f64,
    ) -> PlayReport {
        PlayReport {
            play_index,
            kind,
            rung_db,
            plays_at_rung: self.plays_at_rung,
            verdict: PlayVerdict {
                passed: false,
                global_rms_error_pct: f64::NAN,
                controls: Vec::new(),
            },
            readings: readings(
                Vec::new(),
                Vec::new(),
                f64::NAN,
                (f64::NAN, f64::NAN),
                f64::NAN,
            ),
            limited: self.limited,
            law_misses: self.misses.in_a_row(),
            law_fault: None,
            trip: Some(t),
            alarms: self.last_alarms.clone(),
            law_call,
            lag_frames: self.lag,
            full_level_drive_rms: Some(drive_rms),
            unseen_drive: None,
        }
    }

    /// End the run on a trip: an operator abort, a station failure, or the
    /// guard's own trip. The station was already taken to zero by the
    /// firer's emergency stop when the watch ended the play.
    fn trip_end(&mut self, t: Trip) -> EngineError {
        self.trips.push(t.clone());
        let (outcome, reason) = match t.kind {
            TripKind::LawFault => (Outcome::LawFault, "law_fault"),
            TripKind::Alignment | TripKind::Divergence => (Outcome::SafeStop, t.kind.as_str()),
            TripKind::Operator => (Outcome::OperatorAbort, "operator"),
            TripKind::Station => (Outcome::Fault, "station"),
            _ => (Outcome::Aborted, t.kind.as_str()),
        };
        let detail = match &t.channel {
            _ if t.kind == TripKind::Divergence => format!(
                "divergence: the worst control's error is {:.1} % at {} dB, against {:.1} %",
                t.value,
                self.config.ladder.rungs_db[self.rung.min(self.config.ladder.rungs_db.len() - 1)],
                t.bound
            ),
            _ if t.kind == TripKind::Operator => "aborted on command".to_string(),
            _ if t.kind == TripKind::Station => self
                .station_detail
                .clone()
                .unwrap_or_else(|| "the station ended the play".into()),
            _ => trip_detail(&t),
        };
        let urgent = matches!(
            outcome,
            Outcome::Aborted | Outcome::OperatorAbort | Outcome::Fault
        );
        // One emergency stop per trip: the firer's, when it cut the play
        // short; the engine's otherwise.
        if urgent && !self.cut_short {
            if let Some(mut shot) = self.shot.take() {
                let _ = shot.emergency_stop();
            }
        }
        // The error carries the end's detail: "the run ended: station" alone lost the
        // cause (a late watch, a failed read) for every caller that prints the error.
        let text = format!("the run ended: {}: {detail}", t.kind.as_str());
        self.finish(outcome, reason, detail, Some(t.clone()));
        EngineError::Station(text)
    }

    /// End the run: stop and release the station, then record the end and
    /// publish it (D20: released before finished).
    fn finish(&mut self, outcome: Outcome, reason: &str, detail: String, trip: Option<Trip>) {
        if let Some(mut shot) = self.shot.take() {
            let _ = shot.stop();
        }
        self.end = Some(RunEnd {
            outcome,
            reason: reason.into(),
            detail,
            trip,
        });
        self.state = RunState::Finished;
        self.phase = match outcome {
            Outcome::Aborted | Outcome::OperatorAbort | Outcome::Fault => Phase::Aborted,
            _ => Phase::Stopped,
        };
        if let Some(p) = self.publisher.as_mut() {
            p(&RunEvent::Finished(outcome));
        }
    }

    /// End the run between plays: the station is parked and released.
    pub fn stop(&mut self) -> Result<(), EngineError> {
        if matches!(self.state, RunState::Finished | RunState::Unconfigured) {
            return Err(self.wrong_state());
        }
        self.finish(
            Outcome::OperatorStop,
            "operator",
            "stopped on command".into(),
            None,
        );
        Ok(())
    }

    /// Take every drive to zero at once and end the run.
    pub fn abort(&mut self) -> Result<(), EngineError> {
        if matches!(self.state, RunState::Finished | RunState::Unconfigured) {
            return Err(self.wrong_state());
        }
        if let Some(mut shot) = self.shot.take() {
            let _ = shot.emergency_stop();
        }
        self.finish(
            Outcome::OperatorAbort,
            "operator",
            "aborted on command".into(),
            None,
        );
        Ok(())
    }
}

impl Drop for MimoTwrEngine {
    /// A dropped engine (its controller gone) takes every drive to zero at
    /// once.
    fn drop(&mut self) {
        if let Some(mut shot) = self.shot.take() {
            let _ = shot.emergency_stop();
        }
    }
}

impl Trip {
    fn operator(at_frame: Option<i64>) -> Trip {
        Trip {
            kind: TripKind::Operator,
            channel: None,
            value: f64::NAN,
            bound: f64::NAN,
            at_frame: at_frame.map(|f| f.max(0) as usize),
            worst: None,
        }
    }
}

/// The prediction's law: `matrix` at its declared defaults (Tikhonov 0.01
/// at gain 0.25, the owner's), whatever law the run uses, so the predicted
/// first drive and the first-rung level are the default law's.
fn prediction_params() -> MatrixParams {
    MatrixParams {
        gain: 0.25,
        regularization: hertzforge_mimo_twr_law_math::inverse::Regularization::Tikhonov {
            floor: 0.01,
        },
        ..MatrixParams::default()
    }
}

/// Each control's first-drive ratio: the peak about the mean of the model's
/// response to `drive` (`drives * n`, full level) over the peak about the
/// mean of its reference (`controls * n`, full level); 0 for a control whose
/// reference is flat. `response` is the model on its grid of spacing
/// `grid_df_hz`, controls by drives, read at each record line as every law
/// reads it: interpolated in magnitude and unwrapped phase between the grid
/// lines around it (the law math's `ModelGrid::response_at`), so the bound
/// and the law agree on what the model predicts. A model the law math
/// refuses (not finite) predicts nothing over the bound.
pub(crate) fn first_drive_ratios(
    grid_df_hz: f64,
    response: &hertzforge_sdm::MatrixStack,
    fs_hz: f64,
    drive: &[f64],
    reference: &[f64],
) -> Vec<f64> {
    use hertzforge_mimo_twr_law_math::model::ModelGrid;
    let (nc, nd, gl) = (response.rows(), response.cols(), response.lines());
    let n = drive.len() / nd.max(1);
    let lines = n / 2 + 1;
    let grid = ModelGrid::new(&hertzforge_mimo_twr_law_math::Model {
        df_hz: grid_df_hz,
        lines: gl,
        controls: nc,
        drives: nd,
        response: response.data().to_vec(),
        trusted: vec![true; nc * gl],
    });
    let y = match (grid, channels_rfft(drive, nd, n)) {
        (Ok(grid), Ok(ds)) => {
            let mut ys = vec![C64::new(0.0, 0.0); nc * lines];
            let mut h = vec![C64::new(0.0, 0.0); nc * nd];
            let df = fs_hz / n as f64;
            for k in 0..lines {
                grid.response_at(k as f64 * df, &mut h);
                for c in 0..nc {
                    let mut s = C64::new(0.0, 0.0);
                    for d in 0..nd {
                        s += h[c * nd + d] * ds[d * lines + k];
                    }
                    ys[c * lines + k] = s;
                }
            }
            channels_irfft(&ys, nc, n).unwrap_or_else(|_| vec![0.0; nc * n])
        }
        _ => vec![0.0; nc * n],
    };
    (0..nc)
        .map(|c| {
            let pr = peak_about_mean(&reference[c * n..(c + 1) * n]);
            if pr > 0.0 {
                peak_about_mean(&y[c * n..(c + 1) * n]) / pr
            } else {
                0.0
            }
        })
        .collect()
}

fn peak_about_mean(x: &[f64]) -> f64 {
    let m = x.iter().sum::<f64>() / x.len().max(1) as f64;
    x.iter().fold(0.0f64, |a, v| a.max((v - m).abs()))
}

fn panic_text(p: Box<dyn std::any::Any + Send>) -> String {
    if let Some(s) = p.downcast_ref::<&str>() {
        (*s).to_string()
    } else if let Some(s) = p.downcast_ref::<String>() {
        s.clone()
    } else {
        "a panic with no message".into()
    }
}

/// What the ladder does after a play, from the worst control's error on
/// each play at the rung (`worst`, the last play last; the rung's first
/// play sets its best), whether the play passed or a guard acted on it, and
/// whether it was the rung's last allowed play. Divergence is judged inside
/// the rung only: a rung's first play is not compared with the rung before.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum RungStep {
    /// Stay and play again.
    Stay,
    /// Leave the rung, from the drive of its best play.
    Leave,
    /// The rung's plays are spent without a pass or a plateau.
    Spent,
    /// The error grows: end the run here, at this error against this bound.
    Diverged { error: f64, bound: f64 },
}

pub(crate) fn rung_step(
    rule: RungRule,
    worst: &[f64],
    passed: bool,
    guarded: bool,
    last_allowed: bool,
) -> RungStep {
    let Some(&e) = worst.last() else {
        return RungStep::Stay;
    };
    let best = worst.iter().cloned().fold(f64::INFINITY, f64::min);
    let grew = |a: f64, b: f64| b > a * (1.0 + SETTLED_IMPROVEMENT_FRACTION);
    let k = worst.len();
    if k > DIVERGED_RISES
        && worst[k - DIVERGED_RISES - 1..]
            .windows(2)
            .all(|w| grew(w[0], w[1]))
    {
        return RungStep::Diverged {
            error: e,
            bound: worst[k - DIVERGED_RISES - 1],
        };
    }
    if e > DIVERGED_FACTOR * best {
        return RungStep::Diverged {
            error: e,
            bound: DIVERGED_FACTOR * best,
        };
    }
    if passed {
        return RungStep::Leave;
    }
    if rule == RungRule::WhenSettled && !guarded {
        let prior = worst[..k - 1].iter().cloned().fold(f64::INFINITY, f64::min);
        let f = SETTLED_IMPROVEMENT_FRACTION;
        let plateau =
            k as u32 >= PLATEAU_MIN_PLAYS && e > (1.0 - f) * prior && e <= (1.0 + f) * prior;
        if plateau || (last_allowed && e <= best) {
            return RungStep::Leave;
        }
    }
    if last_allowed {
        RungStep::Spent
    } else {
        RungStep::Stay
    }
}

/// The station's time for the probe, `steps` check plays of the probe's
/// length and the identification, each with its quiet frames before and
/// after, seconds.
fn identification_seconds(probe: usize, frames: usize, quiet: usize, steps: usize, fs: f64) -> f64 {
    ((1 + steps) * probe + frames + 2 * quiet * (2 + steps)) as f64 / fs
}

/// `unit` (one row per drive, at 1 V rms) with each row times its level.
fn at_levels(unit: &[Vec<f64>], vrms: &[f64]) -> Vec<f64> {
    unit.iter()
        .zip(vrms)
        .flat_map(|(r, k)| r.iter().map(move |x| x * k))
        .collect()
}

/// The absolute peak of `x`, infinite when a sample is not finite.
pub(crate) fn checked_peak(x: &[f64]) -> f64 {
    x.iter().fold(0.0f64, |m, v| {
        if v.is_finite() {
            m.max(v.abs())
        } else {
            f64::INFINITY
        }
    })
}

/// Before a step up: the drive carried up (`drives x n`, full level) under
/// each ceiling at full level and at the next rung.
pub(crate) fn step_up_check(
    drive: &[f64],
    n: usize,
    ceilings: &[f64],
    next_db: f64,
) -> Result<(), String> {
    for (d, c) in ceilings.iter().enumerate() {
        let pk = checked_peak(&drive[d * n..(d + 1) * n]);
        if pk > *c {
            return Err(format!(
                "the drive carried up would be {pk} V at full level on drive {d}, over its {c} V ceiling"
            ));
        }
        if pk * db(next_db) > *c {
            return Err(format!(
                "the drive carried up would be over drive {d}'s {c} V ceiling at {next_db} dB"
            ));
        }
    }
    Ok(())
}

/// Why a rung below full level may not be left.
#[derive(Debug, Clone, PartialEq)]
pub(crate) enum LeaveRefused {
    /// Control `control`'s error on the rung's best play, percent, is over
    /// `bound`, [`RUNG_LEAVE_MAX_TOLERANCES`] times its gate.
    OverBound {
        control: usize,
        error: f64,
        bound: f64,
    },
    /// The drive carried up is over a ceiling ([`step_up_check`]).
    Ceiling(String),
}

/// Before a rung below full level is left, by its rule or by the operator's
/// jump up (which goes only from a rung this passed): every control's rms
/// error on the rung's best play (`best_errors`, percent, control order) at
/// most [`RUNG_LEAVE_MAX_TOLERANCES`] times its gate, a value that is not a
/// number counting as over; then the drive carried up (`drive`, `drives x
/// n`, full level) under every ceiling at full level and at `next_db`.
pub(crate) fn leave_check(
    best_errors: &[f64],
    gates: &[f64],
    drive: &[f64],
    n: usize,
    ceilings: &[f64],
    next_db: f64,
) -> Result<(), LeaveRefused> {
    for (control, (&error, gate)) in best_errors.iter().zip(gates).enumerate() {
        let bound = RUNG_LEAVE_MAX_TOLERANCES * gate;
        if error.is_nan() || error > bound {
            return Err(LeaveRefused::OverBound {
                control,
                error,
                bound,
            });
        }
    }
    step_up_check(drive, n, ceilings, next_db).map_err(LeaveRefused::Ceiling)
}

/// The peak about the mean the envelope of a control is built on: its
/// target's, never more than [`REACHABLE_BAND_FACTOR`] times its own
/// reference's.
pub(crate) fn envelope_peak(target: &[f64], reference: &[f64]) -> f64 {
    peak_about_mean(target).min(REACHABLE_BAND_FACTOR * peak_about_mean(reference))
}

/// What a trip of a channel or of the whole run says: the value that
/// tripped against its bound, and on an envelope trip where it was and the
/// play's worst excursion against the band.
pub(crate) fn trip_detail(t: &Trip) -> String {
    let first = match &t.channel {
        Some(c) => format!(
            "{} on channel {c}: {} against {}",
            t.kind.as_str(),
            t.value,
            t.bound
        ),
        None => format!("{}: {} against {}", t.kind.as_str(), t.value, t.bound),
    };
    match (&t.worst, t.at_frame) {
        (Some(w), at) => format!(
            "{first}{}; the play's worst: {} against {} ({:.2} times the band) on channel {} \
             at frame {}",
            at.map(|f| format!(" at frame {f}")).unwrap_or_default(),
            w.value,
            w.bound,
            w.ratio(),
            w.channel,
            w.at_frame
        ),
        (None, _) => first,
    }
}

/// The unseen drive's limits in `lim` against `u`, the reading of the drive
/// about to be played (`drive_ids` in drive order): the stop it breaks, if
/// any (the peak first, naming the drive, then the share), and the alarms it
/// raises. A stop or an alarm is broken at or over its value. A reading that
/// cannot be made (`None`: no split of the model, or a record that is not a
/// number) or that holds a value that is not a number breaks the first stop
/// that is on, the share's then the peak's, as if all of the drive were
/// unseen: 100 percent.
pub fn judge_unseen(
    lim: &DriveLimits,
    drive_ids: &[String],
    u: Option<&UnseenDrive>,
) -> (Option<Trip>, Vec<Trip>) {
    let trip = |kind, channel: Option<String>, value: f64, bound: f64| Trip {
        kind,
        channel,
        value,
        bound,
        at_frame: None,
        worst: None,
    };
    let readable = u.filter(|u| !u.share_pct.is_nan() && u.peak_pct.iter().all(|p| !p.is_nan()));
    let Some(u) = readable else {
        let stop = match (lim.unseen_share_stop_pct, lim.unseen_peak_stop_pct) {
            (Some(b), _) => Some(trip(TripKind::UnseenShare, None, 100.0, b)),
            (None, Some(b)) => Some(trip(TripKind::UnseenPeak, None, 100.0, b)),
            (None, None) => None,
        };
        return (stop, Vec::new());
    };
    // The worst drive against its ceiling.
    let (mut worst, mut at) = (f64::NEG_INFINITY, 0);
    for (d, p) in u.peak_pct.iter().enumerate() {
        if *p > worst {
            (worst, at) = (*p, d);
        }
    }
    let share = u.share_pct;
    let drive = drive_ids.get(at).cloned();
    let over = |v: f64, b: Option<f64>| b.filter(|b| v >= *b);
    if let Some(b) = over(worst, lim.unseen_peak_stop_pct) {
        return (
            Some(trip(TripKind::UnseenPeak, drive, worst, b)),
            Vec::new(),
        );
    }
    if let Some(b) = over(share, lim.unseen_share_stop_pct) {
        return (
            Some(trip(TripKind::UnseenShare, None, share, b)),
            Vec::new(),
        );
    }
    let mut alarms = Vec::new();
    if let Some(b) = over(share, lim.unseen_share_alarm_pct) {
        alarms.push(trip(TripKind::UnseenShare, None, share, b));
    }
    if let Some(b) = over(worst, lim.unseen_peak_alarm_pct) {
        alarms.push(trip(TripKind::UnseenPeak, drive, worst, b));
    }
    (None, alarms)
}

/// The words for an unseen drive stop on the play at `rung_db`, from the
/// play's reading: none, or one that is not a number, could not be made.
/// `wide`: the setup has more drives than controls, so the reading is the
/// drive the controls do not see (all drive outside the band with it);
/// otherwise it is the drive outside the band alone.
pub fn unseen_detail(t: &Trip, rung_db: f64, reading: Option<&UnseenDrive>, wide: bool) -> String {
    let at = format!("the play at {rung_db} dB was not sent");
    let read =
        reading.is_some_and(|u| !u.share_pct.is_nan() && u.peak_pct.iter().all(|p| !p.is_nan()));
    let what = if wide {
        "its unseen drive (the part the controls do not see)"
    } else {
        "its drive outside the band"
    };
    match (t.kind, &t.channel) {
        _ if !read && wide => format!(
            "{at}: {what} could not be read (the identified model could not be split, or the \
             reading is not a number), so all of its drive counts as unseen"
        ),
        _ if !read => format!(
            "{at}: {what} could not be read (the reading is not a number), so all of its drive \
             counts as outside the band"
        ),
        (TripKind::UnseenPeak, Some(d)) => format!(
            "{at}: {what} peaks at {:.1} % of drive {d}'s ceiling, at or over the stop at {} %",
            t.value, t.bound
        ),
        _ => format!(
            "{at}: {what} carries {:.1} % of the drive's energy, at or over the stop at {} %",
            t.value, t.bound
        ),
    }
}

/// How far a widened control's envelope bands grow at each frame, at full
/// level: the absolute value of its unreachable part (its reference less
/// its reachable reference, the prediction's), about that part's mean as
/// the watch judges every control about the mean.
pub(crate) fn unreachable_widening(reference: &[f64], reachable: &[f64]) -> Vec<f64> {
    let u: Vec<f64> = reference
        .iter()
        .zip(reachable)
        .map(|(a, b)| a - b)
        .collect();
    let m = u.iter().sum::<f64>() / u.len().max(1) as f64;
    u.iter().map(|v| (v - m).abs()).collect()
}

/// The largest model error the law check may set, dB.
const MAX_CHECK_GAIN_DB: f64 = 20.0;

/// `drive` (`drives * n`) delayed by `frames` (a fraction of a frame
/// allowed), around the record: what runs off its end comes back at its
/// start, so the delay is held to the lead-out.
fn delayed(drive: &[f64], nd: usize, n: usize, frames: f64) -> Result<Vec<f64>, String> {
    let lines = n / 2 + 1;
    let mut spec = channels_rfft(drive, nd, n).map_err(|e| format!("{e:?}"))?;
    for d in 0..nd {
        for (k, v) in spec[d * lines..(d + 1) * lines].iter_mut().enumerate() {
            let ph = -std::f64::consts::TAU * k as f64 * frames / n as f64;
            *v *= C64::new(ph.cos(), ph.sin());
        }
    }
    channels_irfft(&spec, nd, n).map_err(|e| format!("{e:?}"))
}

/// How far the measured response sits from the model's prediction of it,
/// frames: the lag of the summed correlation's peak within
/// [`ALIGNMENT_SEARCH_FRAMES`] either side of zero. `None` when the record
/// is too short or nothing correlates.
fn alignment_deviation(measured: &[f64], predicted: &[f64], nc: usize, n: usize) -> Option<usize> {
    let s = ALIGNMENT_SEARCH_FRAMES;
    if n <= 4 * s {
        return None;
    }
    let w = n - 2 * s;
    let mut total = vec![0.0; 2 * s + 1];
    for c in 0..nc {
        let y = &measured[c * n + s..c * n + s + w];
        let p = &predicted[c * n..c * n + w + 2 * s];
        for (t, v) in total.iter_mut().zip(lag_scores(&[y], p, 2 * s)) {
            *t += v;
        }
    }
    let (best, score) = total
        .iter()
        .enumerate()
        .fold((0, 0.0), |b, (i, &v)| if v > b.1 { (i, v) } else { b });
    (score > 0.0).then(|| best.abs_diff(s))
}
