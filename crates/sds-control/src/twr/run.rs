//! One configured TWR run, on its own thread, on the transient-run rails
//! ([`crate::pulse::rails`]).
//!
//! The thread owns the run's engine ([`super::engine`]) outright and drives it in
//! the order the protocol states: arm, identification, the review hold (or the
//! coherence hold), proceed, then plays (in `auto` one after another, in `manual`
//! on `twr.iterate`, and through the playback once `twr.play` has begun it), and
//! the end. Nothing here is control math. Requests arrive as [`Cmd`]s the thread
//! takes between plays; while it waits it keeps taking them. The thread publishes
//! a view after every step and puts each play's row and records where the service
//! reads them without the thread.
//!
//! The run's record ([`super::record`], `docs/run-folder.md`) is opened at arm,
//! before anything is driven, and the arm is refused `record_unwritable` when it
//! cannot be written. Each shot of the streams is named after its play, and each
//! play's results and the law's calls go to the record as the play is judged,
//! the play that ends the run included. Every hand-off to the record is a send
//! that never waits; the record's own thread does the file work.
//!
//! Stop and Abort reach a play in flight through the run's cancel flag, raised by
//! the service before it queues the request. An absent controller raises the hold:
//! no play starts while it stands, and the play in flight finishes. Every engine
//! call runs under `catch_unwind`; a panic ends the run in the emergency stop. The
//! station is held only while the run is live.

use super::config::{Grid, WireTwr};
use super::engine::{
    level_words, ArmOutcome, ArmPlan, BurstPart, EngineContext, EngineEnd, EngineFactory,
    Identified, LevelMove, Proceeded, TwrEngine,
};
use super::record::{self as trec, PlayFacts, PlayOutcome};
use super::reference::Stored;
use super::view::{End, RecordRef, State, Trip, TwrView};
use super::{model, RunData, Starting};
use crate::protocol::{num, ErrorCode, MethodError};
use crate::pulse::rails::{self, guarded, now_unix, Shared, Waited};
use crate::random::record as rec;
use crate::random::run::NO_FRAME;
use crate::record::{ProblemFn, RecordStatus, RunRecord};
use crate::server::setup_channels;
use crate::session::{Signed, UNNAMED_SENDER};
use crate::shock::config::LawFacts;
use crate::station::{NiScanner, StationPlan};
use crate::stored_model::{self, Do, GoOn, ModelCmd, ModelRun, Next, Part, Seat, LOAD_NOT_NOW};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_dsp::check_burst::{BurstEnd, CheckBurst};
use hertzforge_twr::schedule::TwrRunMode;
use hertzforge_twr::TwrLawFactory;
use serde_json::{json, Map, Value};
use std::collections::VecDeque;
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::mpsc::{Receiver, RecvTimeoutError, TryRecvError};
use std::sync::Arc;
use std::time::Instant;
use tokio::sync::oneshot;

/// Who stops a run when the service shuts down.
pub const SHUTDOWN_BY: &str = crate::random::run::SHUTDOWN_BY;

/// A publish, as the service hears it.
pub type Notice = rails::Notice<TwrView>;

type Reply<T> = oneshot::Sender<Result<T, MethodError>>;

/// What a run arms on, taken from the service when the request arrives.
pub struct ArmContext {
    pub table: ChannelTable,
    pub station: StationPlan,
    pub scanner: Arc<dyn NiScanner>,
    pub data_root: PathBuf,
    /// Where run folders go.
    pub records_root: PathBuf,
    pub bind: String,
    pub stored: Arc<Stored>,
    pub facts: LawFacts,
    pub law: Result<Arc<dyn TwrLawFactory>, MethodError>,
    /// The table's revision, for the run's record.
    pub revision: u64,
    /// The devices of the last scan, for the record's models and serial numbers.
    pub devices: Vec<hertzforge_hal::DiscoveredDevice>,
    /// The sender of the arm or the start, for its log entries.
    pub by: String,
}

/// A request to the run thread.
pub enum Cmd {
    Arm {
        ack: Option<Signed>,
        ctx: ArmContext,
        reply: Reply<()>,
    },
    Start {
        ctx: ArmContext,
        reply: Reply<()>,
    },
    /// Proceed from the review hold; `by` is how the run log names the seat
    /// holder who sent it.
    Proceed {
        by: String,
        reply: Reply<()>,
    },
    Iterate {
        by: String,
        reply: Reply<()>,
    },
    Play {
        by: String,
        reply: Reply<()>,
    },
    Level {
        to: LevelMove,
        by: String,
        reply: Reply<f64>,
    },
    Freeze {
        frozen: bool,
        by: String,
    },
    Stop {
        outcome: &'static str,
        by: String,
        reply: Option<Reply<()>>,
    },
    Abort {
        by: String,
        reply: Reply<()>,
    },
    /// A stored model's verb.
    Model(ModelCmd),
}

/// The fixed facts of one run.
pub struct RunPlan {
    pub run_id: String,
    pub cfg: Arc<WireTwr>,
    /// The setup as a stored model is read onto it.
    pub setup: Arc<model::Setup>,
    pub engine: EngineFactory,
    pub sim_speed: f64,
    /// The orphan timeout, for the safe stop's message.
    pub timeout_s: f64,
    /// The derived values as configure gave them, for the record's setup.
    pub derived: Value,
    /// How the run's record is written.
    pub record: crate::record::RecordOptions,
}

fn refuse(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message)
}

pub fn wrong_state(v: &TwrView, verb: &str) -> MethodError {
    refuse(
        "wrong_state",
        format!(
            "{verb} does not apply while the run is {} ({}).",
            v.state.name(),
            v.phase.replace('_', " ")
        ),
    )
    .with_detail(json!({"state": v.state.name(), "phase": v.phase}))
}

pub fn wrong_mode(verb: &str) -> MethodError {
    refuse(
        "wrong_mode",
        format!("{verb} needs the manual ladder; this run is automatic."),
    )
    .with_detail(json!({"mode": "auto"}))
}

/// The refusal at the coherence hold, in the service's own words.
pub fn coherence_hold(message: &str, ident: Option<&super::view::IdentFacts>) -> MethodError {
    refuse(
        "coherence_hold",
        format!(
            "The run is held at the coherence hold: {} Only twr.reset releases it.",
            message
        ),
    )
    .with_detail(json!({
        "coherence_mean": ident.map_or(serde_json::Value::Null, |i| {
            crate::protocol::opt_num(i.coherence_mean.is_finite().then_some(i.coherence_mean))
        }),
        "min_mean_coherence": ident.map_or(serde_json::Value::Null, |i| num(i.min_mean_coherence)),
    }))
}

/// The refusal of playback before the present level has gated.
pub fn not_converged(level_db: f64, gate_pct: f64) -> MethodError {
    refuse(
        "not_converged",
        format!(
            "Playback begins once the present level has gated; {} has not met the {} % gate.",
            level_words(level_db),
            num(gate_pct)
        ),
    )
    .with_detail(json!({
        "level_db": num(crate::shock::config::round(level_db, 2)),
        "gate_pct": num(gate_pct),
    }))
}

/// The run thread's state.
struct Actor {
    plan: RunPlan,
    shared: Arc<Shared<TwrView>>,
    data: Arc<RunData>,
    engine: Box<dyn TwrEngine>,
    view: TwrView,
    lock: Option<hertzforge_station::lock::LockGuard>,
    seeded: bool,
    /// A level verb has moved the level (from review, before proceed).
    level_moved: bool,
    hold_message: String,
    /// The play a stop or an abort cancelled, and the frames it had played.
    cancelled: Option<(u64, u64)>,
    stop_outcome: &'static str,
    stopped_by: String,
    /// The run's record, from arm until the run ends.
    record: Option<RunRecord>,
    record_status: Option<Arc<RecordStatus>>,
    run_uid: String,
    utc_offset_s: Option<i64>,
    /// The streams the record holds, by their place in it: the inputs and the drive.
    shot_streams: Vec<usize>,
    /// The control channel and its unit.
    control: (u32, String),
    /// The record's grid: the rate, its length and the section's first sample.
    record_grid: (f64, usize, usize),
    /// The table the run armed with, for the record's channels.
    record_table: Option<ChannelTable>,
    /// The station's starts already named as shots.
    shots_named: u64,
    /// The plays of the check burst in progress.
    burst_parts: usize,
    /// What the last check burst begun has driven so far, seconds.
    burst_s: f64,
    /// The stored model the run was given.
    seat: Seat,
    /// The end of a completed run, while the check after it plays.
    after: Option<After>,
    /// Law calls written to the record so far.
    law_calls: usize,
    /// For the outcome: the plays at full level, as gated.
    full_plays: trec::OutcomeTally,
    /// The response alarm has been put in the log.
    alarm_logged: bool,
    /// The requests from the service.
    rx: Receiver<Cmd>,
    /// Requests taken off `rx` early (while a play's freezes were looked for),
    /// handled first, in the order they came.
    deferred: VecDeque<Cmd>,
}

/// Start the run thread. Returns once the thread exists; the run is `configured`.
pub fn spawn(
    plan: RunPlan,
    initial: TwrView,
    shared: Arc<Shared<TwrView>>,
    data: Arc<RunData>,
    rx: Receiver<Cmd>,
) -> std::io::Result<std::thread::JoinHandle<()>> {
    let name = format!("twr-{}", plan.run_id);
    std::thread::Builder::new().name(name).spawn(move || {
        let ctx = EngineContext {
            signals: shared.signals.clone(),
            progress: shared.progress.clone(),
            sim_speed: plan.sim_speed,
        };
        let engine = (plan.engine)(&ctx);
        let plan_gate_pct = plan.cfg.gate_pct;
        let mut a = Actor {
            plan,
            shared,
            data,
            engine,
            view: initial,
            lock: None,
            seeded: false,
            level_moved: false,
            hold_message: String::new(),
            cancelled: None,
            stop_outcome: "operator_stop",
            stopped_by: UNNAMED_SENDER.into(),
            record: None,
            record_status: None,
            run_uid: String::new(),
            utc_offset_s: None,
            shot_streams: Vec::new(),
            control: (0, "g".into()),
            record_grid: (0.0, 0, 0),
            record_table: None,
            shots_named: 0,
            burst_parts: 0,
            burst_s: 0.0,
            seat: Seat::default(),
            after: None,
            law_calls: 0,
            full_plays: trec::outcome_plays(plan_gate_pct),
            alarm_logged: false,
            rx,
            deferred: VecDeque::new(),
        };
        a.run();
    })
}

/// How a run completed, kept while the check after it plays.
struct After {
    message: String,
    at_s: Option<f64>,
}

impl Actor {
    fn run(&mut self) {
        loop {
            match (self.view.state, self.view.phase) {
                (State::Running, "sysid") => self.identify(),
                (State::Running, "check_burst") => {
                    if !self.burst_step() {
                        self.abandon();
                        return;
                    }
                }
                (State::Running, _) => {
                    if !self.between_plays() {
                        self.abandon();
                        return;
                    }
                }
                _ => match self.next_cmd(None) {
                    Ok(cmd) => self.handle(cmd),
                    Err(_) => {
                        self.abandon();
                        return;
                    }
                },
            }
        }
    }

    /// The service dropped this run: release anything held, the drive first.
    fn abandon(&mut self) {
        if self.view.state.is_live() {
            self.shared.signals.raise(true);
            let _ = guarded(|| self.engine.abort("the service dropped the run"));
        }
        self.seat.ended(self.burst_s, &*self.shared);
        self.lock = None;
        // The record keeps what it has, `complete: false`: the run did not end.
        self.shared.detach_record();
        self.record = None;
    }

    fn armed(&self) -> bool {
        self.view.state.is_live() || self.view.state == State::Finished
    }

    fn publish(&mut self) {
        self.refresh();
        self.shared.publish(&self.plan.run_id, self.view.clone());
    }

    /// Bring the view up to date with the engine, the record and the log.
    fn refresh(&mut self) {
        if let (Some(status), Some(r)) = (self.record_status.as_ref(), self.view.record.as_mut()) {
            r.problem = status.problem();
        }
        if self.armed() && self.view.grid.actual {
            let p = self.engine.position();
            if self.seeded || self.level_moved {
                self.view.level_db = Some(p.level_db);
                self.view.rung = p.rung;
            }
            self.view.plays.at_level = p.at_level;
            self.view.plays.of_level = p.of_level;
            self.view.plays.playback = p.playback;
            self.view.plays.of_playback = p.of_playback;
            self.view.frozen = p.frozen;
            self.view.alarm = self.view.alarm || p.alarm;
            if self.view.alarm && !self.alarm_logged {
                self.alarm_logged = true;
                self.shared.add_log_data(
                    "alarm",
                    format!(
                        "the response entered its alarm band at {}",
                        level_words(p.level_db)
                    ),
                    Some(
                        json!({"level_db": num(crate::shock::config::round(p.level_db, 2)),
                                "play": self.data.row_count().checked_sub(1),
                                "alarm_frac": num(self.plan.cfg.envelope_alarm_frac)}),
                    ),
                );
            }
            let fs = self.view.grid.fs_hz;
            if fs > 0.0 {
                self.view.t_s = Some(self.engine.frames_clocked() as f64 / fs);
            }
            if let Some(l) = self.view.law.as_mut() {
                l.misses = self.engine.misses();
            }
            if self.seeded && self.view.state.is_live() {
                if let Some(vpk) = self.engine.predicted_vpk_at(p.level_db) {
                    self.view.prediction = Some(super::view::Prediction {
                        drive_vpk: vpk,
                        drive_vpk_ceiling: self.plan.cfg.drive_vpk_ceiling,
                        level_db: p.level_db,
                    });
                }
            }
        }
        self.forward_log();
    }

    fn forward_log(&mut self) {
        for (kind, text) in self.engine.take_log() {
            self.shared.add_log(kind, text);
        }
    }

    fn set(&mut self, state: State, phase: &'static str) {
        if self.view.phase != phase {
            self.shared.add_log_data(
                "state",
                format!(
                    "{} to {}",
                    self.view.phase.replace('_', " "),
                    phase.replace('_', " ")
                ),
                Some(json!({"from": self.view.phase, "to": phase, "state": state.name()})),
            );
        }
        self.view.state = state;
        self.view.phase = phase;
    }

    /// Run `f` on the engine; a panic ends the run in the emergency stop.
    fn call<T>(&mut self, what: &str, f: impl FnOnce(&mut dyn TwrEngine) -> T) -> Option<T> {
        let engine = &mut self.engine;
        match guarded(|| f(engine.as_mut())) {
            Ok(t) => Some(t),
            Err(words) => {
                self.shared.signals.raise(true);
                let engine = &mut self.engine;
                let _ = guarded(|| engine.abort("a panic in the run"));
                self.end(
                    "fault",
                    None,
                    Some(format!("The run stopped on a fault in {what}: {words}")),
                );
                None
            }
        }
    }

    fn handle(&mut self, cmd: Cmd) {
        match cmd {
            Cmd::Arm { ack, ctx, reply } => {
                let r = self.arm_cmd(ack, ctx);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Start { ctx, reply } => {
                let r = self.start_cmd(ctx);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Proceed { by, reply } => match self.view.state {
                State::Review
                    if self.view.phase == "awaiting_review" && self.seat.waits_compared() =>
                {
                    let _ = reply.send(self.seat.may_proceed());
                }
                State::Review if self.view.phase == "awaiting_review" => {
                    self.shared.add_log_data(
                        "note",
                        format!("{by} reviewed identification and proceeded"),
                        Some(json!({"action": "proceed", "by": by})),
                    );
                    let _ = reply.send(Ok(()));
                    self.proceed();
                }
                State::Held => {
                    let _ = reply.send(Err(coherence_hold(
                        &self.hold_message,
                        self.view.identification.as_ref(),
                    )));
                }
                _ => {
                    let _ = reply.send(Err(wrong_state(&self.view, "Proceeding")));
                }
            },
            Cmd::Iterate { by, reply } => match self.may_iterate() {
                Err(e) => {
                    let _ = reply.send(Err(e));
                }
                // The answer goes once the play shows as in flight, so a second
                // verb sent on it is refused rather than queued behind it.
                Ok(()) => {
                    self.shared.add_log_data(
                        "note",
                        format!("{by} asked for an iteration"),
                        Some(json!({"action": "iterate", "by": by})),
                    );
                    self.play_once(Some(reply));
                }
            },
            Cmd::Play { by, reply } => {
                let r = self.play_cmd(&by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Level { to, by, reply } => {
                let r = self.level_cmd(to, &by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Freeze { frozen, by } => self.freeze(frozen, &by),
            Cmd::Stop { outcome, by, reply } => {
                if self.view.state.is_live() {
                    self.stop_outcome = outcome;
                    self.stopped_by = by;
                    self.end_on_stop();
                }
                if let Some(reply) = reply {
                    let _ = reply.send(Ok(()));
                }
            }
            Cmd::Abort { by, reply } => {
                if self.view.state.is_live() {
                    self.stopped_by = by;
                    self.end_on_abort();
                }
                let _ = reply.send(Ok(()));
            }
            Cmd::Model(cmd) => self.model_cmd(cmd),
        }
    }

    // ---- arm and start ---------------------------------------------------------

    fn arm_cmd(&mut self, ack: Option<Signed>, ctx: ArmContext) -> Result<(), MethodError> {
        match self.view.state {
            State::Configured | State::Blocked => {}
            State::Finished => return Err(self.finished_refusal()),
            _ => return Err(self.run_active()),
        }
        // An acknowledgement is needed when the configured section is over a
        // feasibility ceiling, whether or not an arm without one has already
        // been refused: the refusal says to arm with one, and arming with one
        // first must not be told "nothing blocks".
        let exceeded = self.plan.derived["feasibility"]["verdict"] == "exceeded";
        if ack.is_some() && self.view.state != State::Blocked && !exceeded {
            return Err(refuse(
                "override_not_needed",
                "The run is not blocked by feasibility; arm without an acknowledgement.",
            ));
        }
        self.arm(ack, ctx)
    }

    fn start_cmd(&mut self, ctx: ArmContext) -> Result<(), MethodError> {
        let by = ctx.by.clone();
        match self.view.state {
            State::Configured | State::Blocked => self.arm(None, ctx)?,
            State::Armed => {}
            State::Finished => return Err(self.finished_refusal()),
            _ => return Err(self.run_active()),
        }
        // A model in place of the identification waits for its check: nothing plays until
        // that is asked for.
        if self.seat.stands_in() {
            self.set(State::Review, "model_check");
            self.shared.add_log_data(
                "note",
                "started; it waits for a check of the stored model",
                Some(json!({"action": "start", "by": by})),
            );
        } else {
            self.set(State::Running, "sysid");
            self.shared.add_log_data(
                "note",
                format!(
                    "started; identification at {} V rms for {} s",
                    num(self.plan.cfg.sysid_drive_vrms),
                    num(self.plan.cfg.sysid_duration_s)
                ),
                Some(
                    json!({"action": "start", "drive_vrms": num(self.plan.cfg.sysid_drive_vrms),
                            "duration_s": num(self.plan.cfg.sysid_duration_s), "by": by}),
                ),
            );
        }
        if let Some(r) = self.record.as_ref() {
            let frame = self.shared.station_frame.load(Ordering::Relaxed);
            let mut patch = Map::new();
            patch.insert(
                "start".into(),
                rec::start_json(
                    now_unix(),
                    self.utc_offset_s,
                    if frame == NO_FRAME { 0 } else { frame },
                ),
            );
            r.patch_manifest(patch);
        }
        Ok(())
    }

    fn finished_refusal(&self) -> MethodError {
        refuse(
            "run_finished",
            "This run has finished; reset or configure again to run.",
        )
        .with_detail(json!({"outcome": self.view.end.as_ref().map(|e| e.outcome)}))
    }

    fn run_active(&self) -> MethodError {
        refuse(
            "run_active",
            format!(
                "Run {} is {}; stop it first.",
                self.view.run_id,
                self.view.state.name()
            ),
        )
        .with_detail(json!({"run_id": self.view.run_id}))
    }

    fn arm(&mut self, ack: Option<Signed>, ctx: ArmContext) -> Result<(), MethodError> {
        let by = ctx.by.clone();
        let root = ctx.records_root.clone();
        // The streams are recorded unless the setup leaves them out or the disk is
        // already under its free-space floor.
        let streams_off = if !self.plan.cfg.record_streams {
            Some("switched off in the setup".to_owned())
        } else {
            match hertzforge_capture::free_space_bytes_for(&root) {
                Ok(free) if free < self.plan.record.free_space_floor_bytes => Some(format!(
                    "the disk had {} MB free, under the {} MB kept free",
                    free / 1_000_000,
                    self.plan.record.free_space_floor_bytes / 1_000_000
                )),
                _ => None,
            }
        };
        let table = ctx.table.clone();
        let stored = ctx.stored.clone();
        let channels = setup_channels(ctx.station.kind(), ctx.station.devices(), &table);
        let on = (channels, ctx.station.structure());
        let revision = ctx.revision;
        let plan = ArmPlan {
            cfg: self.plan.cfg.clone(),
            stored: ctx.stored,
            facts: ctx.facts,
            table: ctx.table,
            station: ctx.station,
            scanner: ctx.scanner,
            data_root: ctx.data_root,
            bind: ctx.bind,
            law: ctx.law,
            ack: ack.as_ref().map(|a| a.words.clone()),
            devices: ctx.devices,
            streams: streams_off.is_none(),
            stream_buffer_s: self.plan.record.stream_buffer_s,
            station_frame: self.shared.station_frame.clone(),
        };
        let Some(r) = self.call("arm", |e| e.arm(plan)) else {
            return Err(MethodError::internal("the run failed while arming"));
        };
        match r? {
            ArmOutcome::Blocked(feasibility) => {
                self.view.feasibility = Some(feasibility.clone());
                self.set(State::Blocked, "feasibility_blocked");
                Err(refuse(
                    "feasibility_exceeded",
                    "Feasibility exceeded: the section at full level is over its kinematic \
                     ceilings. Review it, or arm with an acknowledgement.",
                )
                .with_detail(json!({
                    "feasibility": {"verdict": feasibility.0, "message": feasibility.1}
                })))
            }
            ArmOutcome::Armed(a) => {
                let a = *a;
                if let Some(ack) = &ack {
                    self.shared.add_log_data(
                        "override",
                        format!("acknowledgement from {}: {}", ack.by, ack.words),
                        Some(json!({"what": "feasibility_exceeded",
                                    "acknowledgement": ack.words, "by": ack.by})),
                    );
                }
                self.view.feasibility = Some(a.feasibility.clone());
                // The run's record, before any sample: refused here, the arm is
                // refused and the station released (nothing has been driven).
                if let Err(e) =
                    self.open_record(&a, &table, &stored, revision, root, streams_off, on)
                {
                    self.engine.release();
                    return Err(e);
                }
                // The armed grid is the engine's whole: its rate beside the
                // configure-time section counts is the grid bench T0 was shown.
                self.view.grid = Grid {
                    fs_hz: a.fs_hz,
                    record_len: a.record_len,
                    section_start: a.section_start,
                    section_len: a.section_len,
                    actual: true,
                };
                self.view.clock = Some("shared");
                self.view.station = a.station;
                self.view.streaming = true;
                self.view.units = a.units;
                self.data.set_station(a.fs_hz, a.tap);
                self.lock = a.lock;
                self.set(State::Armed, "armed");
                self.shared.add_log_data(
                    "station",
                    format!(
                        "armed on {} at {} Hz, records of {} samples",
                        self.view.station.class,
                        num(crate::shock::view::sig(a.fs_hz, 9)),
                        a.record_len
                    ),
                    Some(json!({"class": self.view.station.class,
                                "fs_hz": num(crate::shock::view::sig(a.fs_hz, 9)),
                                "record_len": a.record_len, "section_start": a.section_start,
                                "section_len": a.section_len, "by": by})),
                );
                Ok(())
            }
        }
    }

    // ---- identification, review, proceed --------------------------------------------

    fn identify(&mut self) {
        self.publish();
        let Some(r) = self.call("identification", |e| e.identify()) else {
            return;
        };
        // The controller's own lines first, so the log is in the order things
        // happened.
        self.forward_log();
        // The identification is the streams' first shot, whatever came of it.
        self.name_shot(None);
        self.record_identification();
        #[cfg(debug_assertions)]
        stored_model::fault_injection::at(
            &self.view.title,
            self.seat.run(),
            false,
            &Part::Over(()),
        );
        // What was found comes before a stop or an abort that arrived with it: a trip ends the
        // run as one, and a comparison that would hold is written.
        let tripped = matches!(&r, Ok(Identified::Ended { end, .. }) if end.trip.is_some());
        let leaving = self.leaving();
        if !leaving || matches!(r, Ok(Identified::Done { .. })) {
            self.keep_own();
        }
        if !tripped && self.interrupted() {
            return;
        }
        self.identified(r);
    }

    /// What the run now corrects by, identified or taken from a model, or why it has
    /// nothing: on to the review or the seed.
    fn identified(&mut self, r: Result<Identified, MethodError>) {
        if let Ok(found) = &r {
            let coverage = match found {
                Identified::Done { facts, .. } => facts.coverage,
                _ => None,
            };
            self.prerun_checks(coverage);
        }
        match r {
            Err(e) => self.end("fault", None, Some(e.message)),
            Ok(Identified::Held { facts, message }) => {
                self.view.identification = facts;
                self.data.set_identification(self.engine.identification());
                self.hold_message = message.clone();
                // Only a reset is left: a check that could not be read is over.
                self.seat.ended(self.burst_s, &*self.shared);
                self.view.model = self.seat.json();
                self.set(State::Held, "coherence_hold");
                let ident = self.view.identification.as_ref();
                self.shared.add_log_data(
                    "trip",
                    message,
                    Some(json!({"hold": "coherence",
                                "coherence_mean": ident.map_or(Value::Null, |i| {
                                    crate::protocol::opt_num(
                                        i.coherence_mean.is_finite().then_some(i.coherence_mean))
                                }),
                                "min_mean_coherence": num(self.plan.cfg.min_mean_coherence)})),
                );
                self.publish();
            }
            Ok(Identified::Ended { facts, end }) => {
                self.view.identification = facts;
                self.end_engine(end);
            }
            Ok(Identified::Done { facts, review }) => {
                self.view.identification = Some(facts);
                self.data.set_identification(self.engine.identification());
                self.data.set_mask(self.engine.mask());
                self.data.set_target(self.engine.level_target());
                if review || self.seat.waits_compared() {
                    self.set(State::Review, "awaiting_review");
                    self.publish();
                } else {
                    self.proceed();
                }
            }
        }
    }

    fn proceed(&mut self) {
        let Some(r) = self.call("the law's seed", |e| e.proceed()) else {
            return;
        };
        self.forward_log();
        // The seed's call, before any play.
        self.record_law_calls();
        if self.interrupted() {
            return;
        }
        match r {
            Err(e) => self.end("fault", None, Some(e.message)),
            Ok(Proceeded::Ended(end)) => self.end_engine(end),
            Ok(Proceeded::Ready(prediction)) => {
                self.view.prediction = prediction;
                self.seeded = true;
                self.set(State::Running, "waiting");
                match prediction {
                    Some(p) => self.shared.add_log_data(
                        "note",
                        format!(
                            "seeded; the drive in force peaks at {} V at {}",
                            num(crate::shock::view::sig(p.drive_vpk, 4)),
                            level_words(p.level_db)
                        ),
                        Some(json!({"seeded": true,
                                    "drive_vpk": num(crate::shock::view::sig(p.drive_vpk, 4)),
                                    "level_db": num(crate::shock::config::round(p.level_db, 2))})),
                    ),
                    None => {
                        self.shared
                            .add_log_data("note", "seeded", Some(json!({"seeded": true})))
                    }
                }
                self.publish();
            }
        }
    }

    // ---- the stored model ---------------------------------------------------------

    fn model_setup(&self, fs_hz: f64) -> model::Setup {
        model::Setup {
            fs_hz,
            ..(*self.plan.setup).clone()
        }
    }

    fn model_cmd(&mut self, cmd: ModelCmd) {
        match cmd {
            ModelCmd::Load {
                loaded,
                desk,
                reply,
            } => {
                let r = if matches!(self.view.state, State::Configured | State::Blocked) {
                    Ok(self.seat.load(loaded, desk, &*self.shared))
                } else {
                    Err(wrong_state(&self.view, LOAD_NOT_NOW))
                };
                self.show_model();
                let _ = reply.send(r);
            }
            ModelCmd::Check { by, recent, reply } => {
                let r = self.check_model(&by, recent);
                self.show_model();
                let _ = reply.send(r);
            }
            ModelCmd::Acknowledge { reason, by, reply } => {
                let r = self.acknowledge_model(&reason, &by);
                self.show_model();
                let _ = reply.send(r);
            }
        }
    }

    fn show_model(&mut self) {
        self.view.model = self.seat.json();
        self.publish();
    }

    /// Keep the run's own identification for a model to be stored from, and in compare
    /// mode compare it with the model.
    fn keep_own(&mut self) {
        let Some(run) = self.seat.run() else { return };
        let found = self.engine.identified();
        let setup = Arc::new(self.model_setup(self.view.grid.fs_hz));
        let band = setup.band();
        self.data.set_own(found.clone().map(|found| {
            Arc::new(stored_model::Own {
                found,
                run: run.clone(),
                fs_hz: setup.fs_hz,
                nfft: setup.nfft(),
                setup,
            })
        }));
        self.seat.compare(found.as_deref(), band, &*self.shared);
        self.view.model = self.seat.json();
    }

    fn check_model(&mut self, by: &str, recent: bool) -> Result<(), MethodError> {
        self.seat.may_check()?;
        if self.view.phase != "model_check" {
            return Err(wrong_state(&self.view, "Checking the model"));
        }
        if recent {
            let burst = self.seat.rely_on_recent(by, &*self.shared)?;
            return if self.take_model(&burst) {
                Ok(())
            } else {
                Err(stored_model::not_taken())
            };
        }
        self.begin_burst()?;
        self.seat.asked(by, &*self.shared);
        Ok(())
    }

    fn begin_burst(&mut self) -> Result<(), MethodError> {
        let response = self.seat.response()?;
        let r = self.call("the check burst", |e| e.begin_check_burst(&response));
        r.unwrap_or_else(|| Err(MethodError::internal("the run failed before its check")))?;
        self.seat.begun();
        self.burst_s = 0.0;
        self.set(State::Running, "check_burst");
        self.view.model = self.seat.json();
        Ok(())
    }

    /// Play the check after a run that completed by itself, when the model was loaded for
    /// one; `false` when none is played, and the run then ends. Nobody has asked for a
    /// stop: one that has, wants nothing more driven.
    fn begin_after(&mut self, message: &str) -> bool {
        let stopping = self.shared.signals.aborting() || self.shared.signals.cancelled();
        if stopping || !self.seat.after_due() {
            return false;
        }
        let begun = self.seat.response().and_then(|response| {
            let r = self.call("the check burst", |e| e.begin_check_burst(&response));
            r.unwrap_or_else(|| Err(MethodError::internal("the run failed before its check")))
        });
        if let Err(e) = begun {
            let why = e
                .message
                .trim_start_matches("The check burst was not played: ");
            let words = format!("the check after the run was not played: {why}");
            self.shared.add_log_data("model", words, None);
            return false;
        }
        self.seat.begun_after();
        self.burst_s = 0.0;
        self.after = Some(After {
            message: message.to_owned(),
            at_s: self.at_s(),
        });
        self.set(State::Running, "check_burst");
        self.view.model = self.seat.json();
        self.publish();
        true
    }

    /// The test time so far, seconds of the station's clock.
    fn at_s(&self) -> Option<f64> {
        let fs = self.view.grid.fs_hz;
        (self.view.grid.actual && fs > 0.0).then(|| self.engine.frames_clocked() as f64 / fs)
    }

    /// One play of the burst, and its reading once it is over. False when the service
    /// has dropped the run.
    fn burst_step(&mut self) -> bool {
        match self.wait_to_play() {
            None => return false,
            Some(Waited::Cancelled) => {
                let _ = self.interrupted();
                return true;
            }
            Some(Waited::Interrupted) => return true,
            Some(Waited::Due) => {}
        }
        let from = self.engine.frames_clocked();
        let Some(r) = self.call("the check burst", |e| e.check_burst_step()) else {
            return true;
        };
        let frames = self.engine.frames_clocked().saturating_sub(from);
        self.burst_s += frames as f64 / self.view.grid.fs_hz;
        self.forward_log();
        self.name_shot_as(trec::burst_shot_label(self.burst_parts));
        self.burst_parts += 1;
        let mut stopped = None;
        let came = match r {
            Ok(BurstPart::Over(end)) => Part::Over(end),
            Ok(BurstPart::On) => Part::On,
            Ok(BurstPart::Stopped(why)) => {
                let trip = matches!(&why, Identified::Ended { end, .. } if end.trip.is_some());
                stopped = Some(why);
                if trip {
                    Part::Tripped
                } else {
                    Part::Failed("the check burst ended the run".into())
                }
            }
            Err(e) => Part::Failed(e.message),
        };
        #[cfg(debug_assertions)]
        stored_model::fault_injection::at(
            &self.view.title,
            self.seat.run(),
            self.seat.checking_after(),
            &came,
        );
        match (came.then(self.leaving()), stopped) {
            (Do::Judge(end), _) => self.burst_over(end),
            (Do::Leave, _) => {
                self.interrupted();
            }
            (Do::On, _) => {
                self.seat.plays(self.engine.burst_now());
                self.show_model();
            }
            (Do::Trip | Do::Fail(_), Some(why)) => self.identified(Ok(why)),
            (Do::Trip, None) => {}
            (Do::Fail(words), None) => self.end("fault", None, Some(words)),
        }
        true
    }

    /// A burst is over: judge it, write it down, and go on as its verdict says.
    fn burst_over(&mut self, end: BurstEnd) {
        match self.seat.over(end, self.leaving(), &*self.shared) {
            Next::Take(b) => {
                self.take_model(&b);
            }
            Next::Repeat => {
                if let Err(e) = self.begin_burst() {
                    let words = format!("The check burst could not be repeated: {}", e.message);
                    self.end("fault", None, Some(words));
                }
            }
            Next::Wait => {
                self.set(State::Review, "model_check");
                self.show_model();
            }
            Next::Done => self.end_completed(),
            Next::Leave => {
                self.interrupted();
            }
        }
    }

    /// Take the model in place of an identification, by what the burst measured of this
    /// setup, and go on as an identification does. Whether the run took it; one that did
    /// not is held or has ended.
    fn take_model(&mut self, burst: &CheckBurst) -> bool {
        let Ok(response) = self.seat.response() else {
            return false;
        };
        let Some(r) = self.call("taking the model", |e| e.adopt_model(&response, burst)) else {
            return false;
        };
        let took = matches!(r, Ok(Identified::Done { .. }));
        self.seat.taken(took, false, &*self.shared);
        self.seat.leave_answered(&mut self.view.open_holds);
        self.view.model = self.seat.json();
        self.forward_log();
        self.record_identification();
        self.identified(r);
        took
    }

    fn acknowledge_model(
        &mut self,
        reason: &str,
        by: &stored_model::Signed,
    ) -> Result<(), MethodError> {
        let live = self.view.state.is_live();
        let not_live = (!live).then(|| wrong_state(&self.view, "Acknowledging a check"));
        let burst = match self.seat.acknowledge(by, reason, not_live, &*self.shared)? {
            GoOn::Take(burst) => burst,
            GoOn::CheckAgain => return Ok(()),
            GoOn::GoOn => {
                self.go_on_compared();
                return Ok(());
            }
            GoOn::Identify => {
                self.set(State::Running, "sysid");
                return Ok(());
            }
        };
        if self.take_model(&burst) {
            return Ok(());
        }
        Err(stored_model::not_acknowledged())
    }

    /// A person has answered for how the identification compares with the model: the run goes
    /// on as its setup says, through the review it asks for or without one.
    fn go_on_compared(&mut self) {
        self.seat.leave_answered(&mut self.view.open_holds);
        self.view.model = self.seat.json();
        if !self.plan.cfg.review && self.view.phase == "awaiting_review" {
            self.proceed();
        }
    }

    /// Whether a stop or an abort was asked for from the socket's thread.
    fn leaving(&self) -> bool {
        self.shared.signals.aborting() || self.shared.signals.cancelled()
    }

    /// Ended by the operator's signal while a long call ran.
    fn interrupted(&mut self) -> bool {
        if self.shared.signals.aborting() {
            self.end_on_abort();
            true
        } else if self.shared.signals.cancelled() {
            self.end_on_stop();
            true
        } else {
            false
        }
    }

    // ---- between plays and playing -----------------------------------------------

    /// The next request, a deferred one first: waiting for one, for at most `wait`
    /// when given.
    fn next_cmd(&mut self, wait: Option<std::time::Duration>) -> Result<Cmd, RecvTimeoutError> {
        if let Some(cmd) = self.deferred.pop_front() {
            return Ok(cmd);
        }
        match wait {
            Some(d) => self.rx.recv_timeout(d),
            None => self.rx.recv().map_err(|_| RecvTimeoutError::Disconnected),
        }
    }

    /// The next request, a deferred one first, without waiting.
    fn try_next_cmd(&mut self) -> Result<Cmd, TryRecvError> {
        match self.deferred.pop_front() {
            Some(cmd) => Ok(cmd),
            None => self.rx.try_recv(),
        }
    }

    /// A freeze sent while a play ran waited behind it: take it now, before an
    /// end the play brought (the run's last play, a protection) closes the record,
    /// so that its entry names its sender. Every other request keeps its turn; a
    /// stop or an abort ends the looking, so a freeze sent after it is never
    /// applied ahead of it.
    fn take_freezes(&mut self) {
        while let Ok(cmd) = self.rx.try_recv() {
            match cmd {
                Cmd::Freeze { frozen, by } => self.freeze(frozen, &by),
                stop @ (Cmd::Stop { .. } | Cmd::Abort { .. }) => {
                    self.deferred.push_back(stop);
                    return;
                }
                other => self.deferred.push_back(other),
            }
        }
    }

    fn freeze(&mut self, frozen: bool, by: &str) {
        if matches!(self.view.state, State::Running | State::Review) {
            if self.call("freezing", |e| e.freeze(frozen)).is_none() {
                // The engine failed: the run has ended on the fault.
                return;
            }
            self.view.frozen = frozen;
            self.shared.add_log_data(
                "note",
                if frozen {
                    "the law's corrections are frozen; the drive in force replays"
                } else {
                    "the law's corrections resume"
                },
                Some(json!({"action": if frozen { "freeze" } else { "resume" },
                            "by": by})),
            );
            self.publish();
        }
    }

    /// Wait between plays: take requests, and when a play is due (in `auto`, or
    /// through a playback `twr.play` began) play it. False when the service has
    /// dropped the run.
    fn between_plays(&mut self) -> bool {
        let pos = self.engine.position();
        let due =
            self.seeded && !pos.holding && (self.plan.cfg.mode == TwrRunMode::Auto || pos.playing);
        if !due {
            match self.next_cmd(Some(rails::POLL)) {
                Ok(cmd) => self.handle(cmd),
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return false,
            }
            if self.view.state.is_live() {
                let _ = self.interrupted();
            }
            return true;
        }
        match self.wait_to_play() {
            None => return false,
            Some(Waited::Cancelled) => {
                let _ = self.interrupted();
            }
            Some(Waited::Interrupted) => {}
            Some(Waited::Due) => {
                if self.view.state == State::Running {
                    self.play_once(None);
                }
            }
        }
        true
    }

    /// Take what was asked before a play, and wait while plays are held. `None` when the
    /// service has dropped the run.
    fn wait_to_play(&mut self) -> Option<Waited> {
        let signals = self.shared.signals.clone();
        let mut gone = false;
        let waited = rails::wait_until(Instant::now(), &signals, || loop {
            match self.try_next_cmd() {
                Ok(cmd) => {
                    self.handle(cmd);
                    if self.view.state != State::Running {
                        return false;
                    }
                }
                Err(TryRecvError::Empty) => return true,
                Err(TryRecvError::Disconnected) => {
                    gone = true;
                    return false;
                }
            }
        });
        (!gone).then_some(waited)
    }

    fn may_iterate(&self) -> Result<(), MethodError> {
        if self.plan.cfg.mode == TwrRunMode::Auto {
            return Err(wrong_mode("An iteration"));
        }
        if self.view.state == State::Held {
            return Err(coherence_hold(
                &self.hold_message,
                self.view.identification.as_ref(),
            ));
        }
        let pos = self.engine.position();
        if !(self.view.state == State::Running
            && self.view.phase == "waiting"
            && self.seeded
            && !pos.playing)
        {
            return Err(wrong_state(&self.view, "An iteration"));
        }
        Ok(())
    }

    fn play_cmd(&mut self, by: &str) -> Result<(), MethodError> {
        if self.plan.cfg.mode == TwrRunMode::Auto {
            return Err(wrong_mode("Playback"));
        }
        if self.view.state == State::Held {
            return Err(coherence_hold(
                &self.hold_message,
                self.view.identification.as_ref(),
            ));
        }
        let pos = self.engine.position();
        if !(self.view.state == State::Running
            && matches!(self.view.phase, "waiting" | "holding")
            && self.seeded
            && !pos.playing)
        {
            return Err(wrong_state(&self.view, "Playback"));
        }
        if !pos.gated {
            return Err(not_converged(pos.level_db, self.plan.cfg.gate_pct));
        }
        let Some(r) = self.call("beginning playback", |e| e.begin_playback()) else {
            return Err(MethodError::internal("the run failed beginning playback"));
        };
        r?;
        self.shared.add_log_data(
            "note",
            format!("playback begins at {}", level_words(pos.level_db)),
            Some(json!({"action": "play",
                        "level_db": num(crate::shock::config::round(pos.level_db, 2)),
                        "by": by})),
        );
        Ok(())
    }

    fn play_once(&mut self, reply: Option<Reply<()>>) {
        let pos = self.engine.position();
        let index = self.data.row_count();
        let starting = Starting {
            index,
            playback: pos.playing,
            iteration: (!pos.playing).then_some(pos.at_level + 1),
        };
        self.data.start_play(starting, self.engine.frames_clocked());
        self.set(
            State::Running,
            if pos.playing { "playing" } else { "iterating" },
        );
        self.publish();
        if let Some(reply) = reply {
            let _ = reply.send(Ok(()));
        }
        let r = self.call("a play", |e| e.play());
        self.data.end_play(self.engine.frames_clocked());
        let Some(r) = r else {
            return;
        };
        self.forward_log();
        // The play's own lines first, then a freeze sent while it ran.
        self.take_freezes();
        if self.view.state == State::Finished {
            // A freeze failed in the engine and ended the run on the fault.
            return;
        }
        let played = match r {
            Ok(p) => p,
            Err(e) => {
                self.end("fault", None, Some(e.message));
                return;
            }
        };
        // The play into the record as it is judged: the play the run ended on and
        // a play cut short included.
        let (outcome, trip) = match (&played.cancelled_at, &played.end) {
            (Some(_), _) => (PlayOutcome::Cancelled, None),
            (None, Some(end)) => match &end.trip {
                Some(t) if t.play.is_some() => (PlayOutcome::Tripped, Some(t)),
                _ => (PlayOutcome::Judged, None),
            },
            (None, None) => (PlayOutcome::Judged, None),
        };
        let row = played.row.as_ref();
        let index = row
            .map(|r| r.index)
            .or(trip.and_then(|t| t.play))
            .unwrap_or(index);
        let facts = PlayFacts {
            index,
            level_db: row
                .map(|r| r.level_db)
                .or(trip.and_then(|t| t.at_level_db))
                .unwrap_or(pos.level_db),
            playback: row.map_or(starting.playback, |r| r.playback),
            iteration: row.map_or(starting.iteration, |r| r.iteration),
            row,
            outcome,
            trip,
            frames_done: played.cancelled_at,
        };
        let shot = self.name_shot(Some(&facts));
        let reached = row.is_some() || shot.is_some();
        if reached {
            self.record_play(&facts, shot);
        }
        self.record_law_calls();
        if let Some(done) = played.cancelled_at {
            self.cancelled = Some((index, done));
            if !self.interrupted() {
                self.end(
                    "fault",
                    None,
                    Some("A play was cancelled with no stop asked for.".into()),
                );
            }
            return;
        }
        // A play a protection cut short has no row; at full level it is the
        // play the test ended on.
        trec::outcome_cut(&mut self.full_plays, &facts);
        if let Some(row) = played.row {
            trec::outcome_push(&mut self.full_plays, &row);
            self.view.plays.done += 1;
            self.view.last_play = Some(row.clone());
            self.data.add_play(row, played.records);
            self.data.set_target(self.engine.level_target());
        }
        if let Some(end) = played.end {
            self.end_engine(end);
            return;
        }
        if self.interrupted() {
            return;
        }
        let holding = self.engine.position().holding;
        self.set(State::Running, if holding { "holding" } else { "waiting" });
        self.publish();
    }

    // ---- the record -----------------------------------------------------------------

    /// Open the run's record at arm: the folder claimed, `run.json`, `table.json`,
    /// `setup.json` and the law written before any sample, the log attached, and
    /// the reference and its target at full level. Refused `record_unwritable`
    /// when it cannot be written.
    #[allow(clippy::too_many_arguments)]
    fn open_record(
        &mut self,
        a: &super::engine::Armed,
        table: &ChannelTable,
        stored: &Stored,
        revision: u64,
        root: PathBuf,
        streams_off: Option<String>,
        (channels, structure): (Vec<String>, Option<String>),
    ) -> Result<(), MethodError> {
        let cfg = self.plan.cfg.clone();
        let armed_unix = now_unix();
        self.utc_offset_s = rec::utc_offset_s();
        self.run_uid = rec::run_uid(armed_unix, &self.plan.run_id);
        let station = self.engine.take_station_facts().ok_or_else(|| {
            MethodError::internal("the run's engine said nothing of its station at arm")
        })?;
        // The station as a model states it, and the model the run was given judged
        // against it and the rate it runs at.
        let as_model = stored_model::as_model(&station.station);
        let judged = self.seat.at_arm(
            &self.plan.run_id,
            &self.model_setup(a.fs_hz),
            table,
            (&as_model, structure),
            channels,
        )?;
        let streams_off = streams_off.or_else(|| {
            station
                .links
                .is_none()
                .then(|| "the run has no station whose blocks the record can take".to_owned())
        });
        self.control = table
            .channels
            .iter()
            .find(|c| c.enabled && c.role == ChannelRole::Control)
            .map_or((0, "g".to_owned()), |c| {
                (c.index, crate::table::unit_name(&c.units))
            });
        self.record_grid = (a.fs_hz, a.record_len, a.section_start);
        let law = self.view.law.as_ref().map_or(Value::Null, |l| {
            json!({"id": l.id, "name": l.name, "version": l.version,
                   "sha256": if l.sha256.is_empty() { Value::Null } else { Value::from(l.sha256.as_str()) },
                   "builtin": l.sha256.is_empty(), "params": cfg.law.params,
                   "guards": {"law_budget": cfg.law_budget, "law_misses": cfg.law_misses,
                              "max_peak_rise_db": cfg.max_peak_rise_db,
                              "max_bin_rise_db": cfg.max_bin_rise_db,
                              "first_drive_ratio": cfg.first_drive_ratio,
                              "alignment_frames": cfg.alignment_frames,
                              "rest_taper": true}})
        });
        let facts = trec::ArmFacts {
            run_id: &self.plan.run_id,
            run_uid: &self.run_uid,
            cfg: &cfg,
            derived: &self.plan.derived,
            table,
            revision,
            station: &station,
            stored,
            fs_hz: a.fs_hz,
            record_len: a.record_len,
            section_start: a.section_start,
            section_len: a.section_len,
            feasibility: &a.feasibility,
            law,
            armed_unix,
            utc_offset_s: self.utc_offset_s,
            model: judged
                .as_ref()
                .map(|m| ModelRun::<()>::new(m.clone()).json()),
            streams_off: streams_off.clone(),
        };
        let begin = trec::begin(&facts, root);
        self.shot_streams = (0..begin.streams.len()).collect();
        let shared = self.shared.clone();
        let run_id = self.plan.run_id.clone();
        let problem: ProblemFn = Box::new(move |words: String, data: Value| {
            shared.add_log_data("record", words.clone(), Some(data));
            let mut v = (*shared.view()).clone();
            if let Some(r) = v.record.as_mut() {
                r.problem = Some(words);
                shared.publish(&run_id, v);
            }
        });
        let record = RunRecord::open(begin, &self.plan.record, problem).map_err(|e| {
            refuse(
                "record_unwritable",
                format!(
                    "The run's record could not be written, so the run did not arm: {} ({}). \
                     Choose a data folder that can be written.",
                    e.path.display(),
                    e.reason
                ),
            )
            .with_detail(json!({"path": e.path.display().to_string(), "reason": e.reason}))
        })?;
        self.shared.attach_record(record.log());
        // The station's agent seat setting at the start, and each change while the
        // record is open (docs/agent-seat.md).
        if let Some((words, facts)) = self.plan.record.seat_entry() {
            self.shared.add_log_data("seat", words, Some(facts));
        }
        let seat_log = self.shared.clone();
        record.on_seat_change(move |words, facts| {
            seat_log.add_log_data("seat", words, Some(facts));
        });
        if let Some(why) = &streams_off {
            self.shared.add_log_data(
                "record",
                format!("the run's streams are not recorded: {why}"),
                Some(json!({"stream": null, "failed": why})),
            );
        }
        self.record_table = Some(table.clone());
        self.shots_named = 0;
        let target = self.engine.full_level_target();
        for (name, d, arrays) in trec::reference_results(
            stored,
            target
                .as_deref()
                .map(|t| (t, a.fs_hz, a.section_start, a.section_len)),
            cfg.envelope_alarm_frac,
            cfg.envelope_abort_frac,
            self.control.0,
        ) {
            record.put_result(&name, d, arrays, None);
        }
        self.view.record = Some(RecordRef {
            folder: record.folder().display().to_string(),
            streams: streams_off.is_none(),
            problem: None,
        });
        let armed = stored_model::Armed {
            run_uid: &self.run_uid,
            folder: record.folder(),
            armed_unix,
            utc_offset_s: self.utc_offset_s,
            source: station.source,
            station: as_model,
            build: &station.build,
            table,
        };
        let setup = self.model_setup(a.fs_hz);
        let grid = stored_model::Programmed {
            fs_hz: setup.fs_hz,
            nfft: setup.nfft(),
            setup: Arc::new(setup),
        };
        self.seat.armed(armed.run(), grid, judged);
        self.view.model = self.seat.json();
        self.record_status = Some(record.status());
        self.record = Some(record);
        Ok(())
    }

    fn frame(&self) -> Option<u64> {
        let f = self.shared.station_frame.load(Ordering::Relaxed);
        (f != NO_FRAME).then_some(f)
    }

    /// Name the shot the station's last start began, when it began one since the
    /// last named: the identification (`None`) or a play. The shot's ordinal, or
    /// `None` when nothing was played.
    fn name_shot(&mut self, play: Option<&PlayFacts<'_>>) -> Option<usize> {
        self.name_shot_as(trec::shot_label(play, self.record_grid.2))
    }

    fn name_shot_as(&mut self, label: Map<String, Value>) -> Option<usize> {
        let starts = self.engine.shots();
        if starts <= self.shots_named {
            return None;
        }
        self.shots_named = starts;
        let ordinal = (starts - 1) as usize;
        if let Some(r) = self.record.as_ref() {
            for &k in &self.shot_streams {
                r.label_shot(k, ordinal, label.clone());
            }
        }
        Some(ordinal)
    }

    /// What the high-pass of the run's own preparation did to its reference; `None`
    /// where one is set and the engine does not say what it did.
    fn highpass(&self) -> Option<super::reference::HighpassFacts> {
        let cfg = &self.plan.cfg;
        let effect = self.engine.highpass_effect();
        if effect.is_none() && cfg.shape.prep.highpass_hz.is_some() {
            return None;
        }
        let reference = &self.plan.derived["reference"];
        Some(super::reference::HighpassFacts {
            effect,
            units: reference["units"].as_str().unwrap_or_default().to_owned(),
            besides: super::reference::besides(&cfg.shape),
            already_hz: super::reference::already_highpassed(
                &cfg.notes,
                reference["name"].as_str().unwrap_or_default(),
            ),
        })
    }

    /// The pre-run checks, once the identification is done: the least error the run
    /// can reach against its gate, the full-level drive against its ceiling, and what
    /// the high-pass did to the waveform.
    fn prerun_checks(&mut self, coverage: Option<f64>) {
        let cfg = &self.plan.cfg;
        let checks = crate::prerun::twr::checks(&crate::prerun::twr::TwrFacts {
            coverage,
            band_hz: cfg.shape.band(cfg.sysid_band_hz),
            gate_pct: cfg.gate_pct,
            predicted_vpk: self.engine.full_level_vpk(),
            ceiling_vpk: cfg.drive_vpk_ceiling,
            auto: cfg.mode == TwrRunMode::Auto,
            highpass: self.highpass(),
        });
        self.shared.add_log_data(
            "feasibility",
            crate::prerun::log_text(&checks),
            Some(crate::prerun::log_data(&checks)),
        );
        self.view.checks = Some(std::sync::Arc::new(checks));
    }

    /// The identification's transfer function and coherence, and the lag every
    /// play is aligned at, once it is done.
    fn record_identification(&self) {
        let (Some(r), Some(table)) = (self.record.as_ref(), self.record_table.as_ref()) else {
            return;
        };
        if let Some(id) = self.engine.ident_record() {
            // The run identifies for itself or holds a model: never both.
            let held = (self.seat.content_hash()).filter(|_| self.seat.stands_in());
            for (name, d, arrays) in trec::identification_results(&id, table, held) {
                r.put_result(&name, d, arrays, None);
            }
        }
        if let (Some((lag, how)), Some(&drives)) = (self.engine.lag(), self.shot_streams.get(1)) {
            let mut patch = Map::new();
            patch.insert(
                "pipeline_lag_frames".into(),
                json!({"frames": num(lag), "how": how}),
            );
            r.patch_stream(drives, patch);
        }
    }

    /// One play into the record and the log: its results, and an entry with its
    /// level, error and how it ended.
    fn record_play(&self, p: &PlayFacts<'_>, shot: Option<usize>) {
        let frame = self.frame();
        let (described, line) = trec::play_result(p, shot, frame, self.control.0, &self.control.1);
        if let Some(r) = self.record.as_ref() {
            let (name, d, arrays) = described;
            r.put_result(&name, d, arrays, Some(line));
        }
        let kind = if p.playback { "playback" } else { "iteration" };
        let said = match (p.row, p.outcome) {
            (Some(row), _) => format!(
                "play {} ({kind} at {}): {} % rms error, {}{}",
                p.index,
                level_words(p.level_db),
                num(crate::shock::view::sig(row.rms_error_pct, 4)),
                if row.gated {
                    "met the gate"
                } else {
                    "above the gate"
                },
                if p.outcome == PlayOutcome::Tripped {
                    "; the run ended on it"
                } else {
                    ""
                }
            ),
            (None, PlayOutcome::Cancelled) => format!(
                "play {} ({kind} at {}) was cut short after {} frames",
                p.index,
                level_words(p.level_db),
                p.frames_done.unwrap_or(0)
            ),
            (None, _) => format!(
                "play {} ({kind} at {}) was cut short by a protection",
                p.index,
                level_words(p.level_db)
            ),
        };
        self.shared.add_log_data(
            "play",
            said,
            Some(json!({
                "play": p.index, "kind": kind,
                "level_db": num(crate::shock::config::round(p.level_db, 2)),
                "iteration": p.iteration,
                "rms_error_pct": p.row.map(|r| num(crate::shock::view::sig(r.rms_error_pct, 6))),
                "peak_error_pct": p.row.map(|r| num(crate::shock::view::sig(r.peak_error_pct, 6))),
                "spectral_error_db": p.row.map(|r| num(crate::shock::view::sig(r.spectral_error_db, 6))),
                "gated": p.row.map(|r| r.gated),
                "outcome": p.outcome.name(),
                "shot": shot,
            })),
        );
    }

    /// The law's calls since the last, into the record.
    fn record_law_calls(&mut self) {
        let calls = match self.call("the law's records", |e| e.take_law_calls()) {
            Some(c) => c,
            None => return,
        };
        let frame = self.frame();
        for call in &calls {
            let (described, line) =
                trec::law_call_result(call, self.law_calls, self.record_grid, frame);
            self.law_calls += 1;
            if let Some(r) = self.record.as_ref() {
                let (name, d, arrays) = described;
                r.put_result(&name, d, arrays, Some(line));
            }
        }
    }

    /// End the record: `end.json` with the run's end as its state reports it,
    /// then `complete`. Stop appending the log first, so the last entry is the end.
    fn finish_record(&mut self) {
        self.shared.detach_record();
        let Some(r) = self.record.take() else {
            return;
        };
        let mut end = Map::new();
        end.insert("run_uid".into(), Value::from(self.run_uid.as_str()));
        end.insert(
            "end".into(),
            self.view.end.as_ref().map_or(Value::Null, End::to_json),
        );
        end.insert("at_unix".into(), Value::from(now_unix()));
        end.insert(
            "station_frames".into(),
            Value::from(self.frame().unwrap_or(0)),
        );
        end.insert(
            "summary".into(),
            json!({"plays": self.data.row_count(), "playback_plays": self.view.plays.playback,
                   "law_calls": self.law_calls, "level_db": self.view.level_db,
                   "t_s": self.view.t_s}),
        );
        if let Some(model) = &self.view.model {
            end.insert("model".into(), (**model).clone());
        }
        crate::record::outcome::insert(&mut end, || {
            let state_end = self.view.end.as_ref().map_or(Value::Null, End::to_json);
            trec::outcome(
                &state_end,
                Some(
                    &self
                        .shared
                        .ended_by()
                        .unwrap_or_else(|| self.stopped_by.clone()),
                ),
                &self.full_plays,
                self.view.plays.playback,
                self.record_grid.0,
            )
            .judged_index(self.control.0)
        });
        r.finish(end);
    }

    fn level_cmd(&mut self, to: LevelMove, by: &str) -> Result<f64, MethodError> {
        // In `auto` a level moves only from the hold a failed gate leaves under the
        // `hold` policy.
        if self.plan.cfg.mode == TwrRunMode::Auto && self.view.phase != "holding" {
            return Err(wrong_mode("A level change"));
        }
        let pos = self.engine.position();
        let live = matches!(
            (self.view.state, self.view.phase),
            (State::Running, "waiting")
                | (State::Running, "holding")
                | (State::Review, "awaiting_review")
        ) && !pos.playing;
        if !live {
            return Err(wrong_state(&self.view, "A level change"));
        }
        let levels = &self.plan.cfg.levels_db;
        let (lo, hi) = (
            levels.first().copied().unwrap_or(0.0),
            levels.last().copied().unwrap_or(0.0),
        );
        let target = match to {
            LevelMove::Step(d) => pos.level_db + d,
            LevelMove::Rung(i) => *levels.get(i).ok_or_else(|| {
                MethodError::named(
                    ErrorCode::BadRequest,
                    "not_a_rung",
                    format!(
                        "The table has {} levels; rung {i} is not one.",
                        levels.len()
                    ),
                )
                .with_detail(
                    json!({"levels_db": levels.iter().map(|l| num(*l)).collect::<Vec<_>>()}),
                )
            })?,
        };
        if target < lo - 1e-9 || target > hi + 1e-9 {
            return Err(MethodError::named(
                ErrorCode::BadRequest,
                "not_a_rung",
                format!(
                    "{} dB is outside the table's levels ({} to {} dB).",
                    num(crate::shock::config::round(target, 2)),
                    num(lo),
                    num(hi)
                ),
            )
            .with_detail(
                json!({"levels_db": levels.iter().map(|l| num(*l)).collect::<Vec<_>>()}),
            ));
        }
        if let Some(vpk) = self.engine.predicted_vpk_at(target) {
            let ceiling = self.plan.cfg.drive_vpk_ceiling;
            if vpk > ceiling {
                return Err(refuse(
                    "drive_ceiling",
                    format!(
                        "The drive in force would need {} V pk at {}; the drive ceiling is {} V \
                         pk. The level and the drive are unchanged.",
                        num(crate::shock::view::sig(vpk, 4)),
                        level_words(target),
                        num(ceiling)
                    ),
                )
                .with_detail(json!({
                    "vpk": num(crate::shock::view::sig(vpk, 4)),
                    "ceiling_vpk": num(ceiling),
                    "level_db": num(crate::shock::config::round(target, 2)),
                })));
            }
        }
        let Some(r) = self.call("a level change", |e| e.set_level(to)) else {
            return Err(MethodError::internal("the run failed changing level"));
        };
        let level = r?;
        self.level_moved = true;
        self.data.set_target(self.engine.level_target());
        if self.view.phase == "holding" {
            self.set(State::Running, "waiting");
        }
        self.shared.add_log_data(
            "level",
            format!("level {}", level_words(level)),
            Some(json!({"action": "level",
                        "level_db": num(crate::shock::config::round(level, 2)), "by": by})),
        );
        Ok(level)
    }

    // ---- the end --------------------------------------------------------------------

    fn end_on_stop(&mut self) {
        let by = self
            .shared
            .ended_by()
            .unwrap_or_else(|| self.stopped_by.clone());
        let outcome = self.shared.stop_outcome().unwrap_or(self.stop_outcome);
        let message = match outcome {
            "safe_stop" if by == SHUTDOWN_BY => {
                "The service was shut down; the run took its controlled stop.".to_owned()
            }
            "safe_stop" if by == crate::session::LIMIT_BY => format!(
                "{}; the run took its controlled stop.",
                crate::session::LIMIT_WORDS
            ),
            "safe_stop" => format!(
                "Nobody held control for {} s; the run took its controlled stop.",
                num(self.plan.timeout_s.round())
            ),
            _ => format!("Stopped by {by}."),
        };
        let _ = guarded(|| self.engine.stop());
        self.end(outcome, None, Some(message));
    }

    fn end_on_abort(&mut self) {
        let by = self
            .shared
            .ended_by()
            .unwrap_or_else(|| self.stopped_by.clone());
        let engine = &mut self.engine;
        let reason = format!("aborted by {by}");
        let _ = guarded(|| engine.abort(&reason));
        self.end("operator_abort", None, Some(format!("Aborted by {by}.")));
    }

    /// End a completed run once the check after it is over.
    fn end_completed(&mut self) {
        self.end_engine(EngineEnd {
            outcome: "completed",
            message: String::new(),
            trip: None,
        });
    }

    fn end_engine(&mut self, end: EngineEnd) {
        if end.outcome == "completed" && self.after.is_none() && self.begin_after(&end.message) {
            return;
        }
        if end.outcome != "completed" {
            self.shared.add_log_data(
                "trip",
                end.message.clone(),
                Some(json!({"outcome": end.outcome,
                            "trip": end.trip.as_ref().map_or(Value::Null, Trip::to_json)})),
            );
        }
        let _ = guarded(|| self.engine.stop());
        self.end(end.outcome, end.trip, Some(end.message));
    }

    fn end(&mut self, outcome: &'static str, trip: Option<Trip>, message: Option<String>) {
        if self.view.state == State::Finished {
            return;
        }
        let tripped = trip.is_some();
        let after = self.after.take();
        // A stop during the check after the run ends the check: the test was complete.
        let cut_short = after.is_some() && matches!(outcome, "operator_stop" | "safe_stop");
        let outcome = if cut_short { "completed" } else { outcome };
        let message = match &after {
            Some(a) if outcome == "completed" => Some(a.message.clone()),
            Some(_) => message.map(|m| {
                format!("The test had completed, and the check after it was playing. {m}")
            }),
            None => message,
        };
        let phase = match outcome {
            "completed" | "operator_stop" | "safe_stop" => "stopped",
            _ => "aborted",
        };
        let mut message = message.unwrap_or_else(|| outcome.replace('_', " "));
        if tripped {
            self.seat.tripped(&message, self.burst_s, &*self.shared);
        }
        message.push_str(&self.seat.ended(self.burst_s, &*self.shared));
        // The controller's last lines before the end, so the end is the log's last.
        self.forward_log();
        let at_s = after.map_or_else(|| self.at_s(), |a| a.at_s);
        let (play, frames_done) = match self.cancelled {
            Some((i, done)) => (Some(i), Some(done)),
            None => (
                (self.view.plays.done > 0).then(|| self.view.plays.done - 1),
                None,
            ),
        };
        self.view.end = Some(End {
            outcome,
            message: message.clone(),
            at_s,
            level_db: self.view.level_db,
            play,
            frames_done,
            trip,
        });
        self.view.model = self.seat.json();
        self.set(State::Finished, phase);
        let by = matches!(outcome, "operator_stop" | "operator_abort" | "safe_stop").then(|| {
            self.shared
                .ended_by()
                .unwrap_or_else(|| self.stopped_by.clone())
        });
        self.shared.add_log_data(
            "state",
            format!("ended ({outcome}): {message}"),
            Some(json!({"outcome": outcome, "by": by,
                        "end": self.view.end.as_ref().map_or(Value::Null, End::to_json)})),
        );
        self.refresh();
        self.finish_record();
        // The station goes with the run: a finished run that kept its tasks
        // reserved refused the next module's arm (NI -50103, bench 2026-12-13).
        let _ = guarded(|| self.engine.release());
        self.lock = None;
        // Finished is said last: a start sent on it finds the station free.
        self.shared.publish(&self.plan.run_id, self.view.clone());
    }
}
