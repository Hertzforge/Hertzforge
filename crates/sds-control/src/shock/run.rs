//! One configured classical shock run, on its own thread, on the transient-run
//! rails ([`crate::pulse::rails`]).
//!
//! The thread owns the run's engine ([`super::engine`]) outright and drives it in
//! the order the protocol states: arm, identification, the review hold, the seed,
//! then pulses (in `auto` at the time between pulses, in `manual` on
//! `shock.fire`), trains and bursts, and the end. Nothing here is control math.
//! Requests arrive as [`Cmd`]s the thread takes between pulses; while it waits for
//! the next pulse it keeps taking them. The thread publishes a view after every
//! step and puts each pulse's row and figures where the service reads them without
//! the thread.
//!
//! Stop and Abort reach a fire in flight through the run's cancel flag, raised by
//! the service before it queues the request. An absent controller raises the hold:
//! no pulse starts while it stands. Every engine call runs under `catch_unwind`; a
//! panic ends the run in the emergency stop. The station is held only while the
//! run is live.

use super::config::{Grid, WireShock};
use super::engine::{
    ArmOutcome, ArmPlan, EngineContext, EngineEnd, EngineFactory, Fired, Identified, LevelMove,
    Seeded, ShockEngine,
};
use super::record as srec;
use super::view::{End, RecordRef, ShockView, State, Trip};
use super::RunData;
use crate::protocol::{num, ErrorCode, MethodError};
use crate::pulse::rails::{self, guarded, now_unix, Shared, Waited};
use crate::random::record as rec;
use crate::random::run::NO_FRAME;
use crate::record::{ProblemFn, RecordStatus, RunRecord};
use crate::session::{Signed, UNNAMED_SENDER};
use crate::station::{NiScanner, StationPlan};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_shock_common::ShockRunMode;
use hertzforge_shock_host::ClassicalLawFactory;
use serde_json::{json, Map, Value};
use std::io::Write as _;
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::mpsc::{Receiver, RecvTimeoutError, TryRecvError};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::oneshot;

/// Who stops a run when the service shuts down.
pub const SHUTDOWN_BY: &str = crate::random::run::SHUTDOWN_BY;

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
    pub law: Result<Arc<dyn ClassicalLawFactory>, MethodError>,
    /// The values the law reports, as its manifest declares them.
    pub law_values: Vec<hertzforge_law_host::DiagnosticSpec>,
    /// The table's revision, for the run's record.
    pub revision: u64,
    /// The devices of the last scan, for the record's models and serial numbers.
    pub devices: Vec<hertzforge_hal::DiscoveredDevice>,
    /// The sender of the arm or the start, for its log entries.
    pub by: String,
    /// Who confirmed that the run may go above its test spec, where somebody has.
    pub above_spec_by: Option<String>,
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
    /// Fire one pulse; `by` is how the run log names the seat holder who sent it.
    Fire {
        by: String,
        reply: Reply<()>,
    },
    Level {
        to: LevelMove,
        by: String,
        reply: Reply<f64>,
    },
    Train {
        count: u32,
        spacing_s: f64,
        by: String,
        reply: Reply<()>,
    },
    Burst {
        by: String,
        reply: Reply<()>,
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
}

/// The fixed facts of one run.
pub struct RunPlan {
    pub run_id: String,
    pub cfg: Arc<WireShock>,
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

pub fn wrong_state(v: &ShockView, verb: &str) -> MethodError {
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

/// The refusal of a pulse before the time between pulses has passed.
pub fn not_yet(seconds: f64) -> MethodError {
    refuse(
        "not_yet",
        format!(
            "The next pulse may fire in {} s, when the time between pulses has passed.",
            num(super::config::round(seconds.max(0.0), 2))
        ),
    )
    .with_detail(json!({"seconds": num(super::config::round(seconds.max(0.0), 3))}))
}

/// The run thread's state.
struct Actor {
    plan: RunPlan,
    shared: Arc<Shared<ShockView>>,
    data: Arc<RunData>,
    engine: Box<dyn ShockEngine>,
    view: ShockView,
    lock: Option<hertzforge_station::lock::LockGuard>,
    /// How long one shot holds the station armed, s, for the log's words.
    shot_s: f64,
    /// A person confirmed that this run goes above its test spec.
    above_spec_confirmed: bool,
    started: Option<Instant>,
    ended_at: Option<f64>,
    /// When the last pulse started, as the engine stamped it once the device's
    /// clock ran (this thread's own moment of asking when the engine keeps none):
    /// the next is due a spacing later.
    last_start: Option<Instant>,
    seeded: bool,
    stop_outcome: &'static str,
    stopped_by: String,
    /// The run's record, from arm until the run ends.
    record: Option<RunRecord>,
    record_status: Option<Arc<RecordStatus>>,
    run_uid: String,
    utc_offset_s: Option<i64>,
    /// The streams the record holds, by their place in it: the inputs and the drive.
    shot_streams: Vec<usize>,
    /// Frames of a pulse's record before its main pulse, as played.
    pre_frames: usize,
    /// The identification's place among the streams' shots; the pulses follow it.
    ident_shot: usize,
    /// The control channel and its unit.
    control: (u32, String),
    /// Records written to `pulse_srs` so far.
    srs_records: usize,
    /// For the outcome: the pulses fired at full level, as judged.
    full_pulses: crate::record::outcome::Verdicts,
    /// The table the run armed with, for the record's channels.
    record_table: Option<ChannelTable>,
}

/// Start the run thread. Returns once the thread exists; the run is `configured`.
pub fn spawn(
    plan: RunPlan,
    initial: ShockView,
    shared: Arc<Shared<ShockView>>,
    data: Arc<RunData>,
    rx: Receiver<Cmd>,
) -> std::io::Result<std::thread::JoinHandle<()>> {
    let name = format!("shock-{}", plan.run_id);
    std::thread::Builder::new().name(name).spawn(move || {
        let ctx = EngineContext {
            signals: shared.signals.clone(),
            progress: shared.progress.clone(),
            sim_speed: plan.sim_speed,
            live: data.live.clone(),
        };
        let engine = (plan.engine)(&ctx);
        let mut a = Actor {
            plan,
            shared,
            data,
            engine,
            view: initial,
            lock: None,
            shot_s: 0.0,
            above_spec_confirmed: false,
            started: None,
            ended_at: None,
            last_start: None,
            seeded: false,
            stop_outcome: "operator_stop",
            stopped_by: UNNAMED_SENDER.into(),
            record: None,
            record_status: None,
            run_uid: String::new(),
            utc_offset_s: None,
            shot_streams: Vec::new(),
            pre_frames: 0,
            ident_shot: 0,
            control: (0, "g".into()),
            srs_records: 0,
            full_pulses: srec::outcome_pulses(),
            record_table: None,
        };
        a.run(rx);
    })
}

impl Actor {
    fn run(&mut self, rx: Receiver<Cmd>) {
        loop {
            match (self.view.state, self.view.phase) {
                (State::Running, "sysid") => self.identify(),
                (State::Running, _) => {
                    if !self.between_pulses(&rx) {
                        self.abandon();
                        return;
                    }
                }
                _ => match rx.recv() {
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
        self.lock = None;
        // The record keeps what it has, `complete: false`: the run did not end.
        self.shared.detach_record();
        self.record = None;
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
        if let Some(t0) = self.started {
            self.view.elapsed_s = Some(self.ended_at.unwrap_or_else(|| t0.elapsed().as_secs_f64()));
        }
        self.view.misses = self.engine.misses();
        // A finished run keeps the counts of its last pulse.
        if self.armed() || self.view.state == State::Finished {
            let p = self.engine.position();
            self.view.level_db = Some(p.level_db);
            self.view.rung = p.rung;
            self.view.pulses.at_level = p.at_level;
            self.view.pulses.of_level = p.of_level;
            self.view.pulses.passed = p.passed;
        }
        self.forward_log();
    }

    fn armed(&self) -> bool {
        matches!(
            self.view.state,
            State::Armed | State::Running | State::Review | State::Stopping
        )
    }

    fn forward_log(&mut self) {
        for (kind, text, data) in self.engine.take_log() {
            self.shared.add_log_data(kind, text, data);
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
    fn call<T>(&mut self, what: &str, f: impl FnOnce(&mut dyn ShockEngine) -> T) -> Option<T> {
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
            Cmd::Proceed { by, reply } => {
                let ok = self.view.state == State::Review;
                if !ok {
                    let _ = reply.send(Err(wrong_state(&self.view, "Proceeding")));
                    return;
                }
                self.shared.add_log_data(
                    "note",
                    format!("{by} reviewed identification and proceeded"),
                    Some(json!({"action": "proceed", "by": by})),
                );
                let _ = reply.send(Ok(()));
                self.seed();
            }
            Cmd::Fire { by, reply } => match self.may_fire("A fire") {
                Err(e) => {
                    let _ = reply.send(Err(e));
                }
                Ok(()) => {
                    let _ = reply.send(Ok(()));
                    self.shared.add_log_data(
                        "note",
                        format!("{by} fired a pulse"),
                        Some(json!({"action": "fire", "by": by})),
                    );
                    self.fire(|e| e.fire());
                }
            },
            Cmd::Level { to, by, reply } => {
                let r = self.level_cmd(to, &by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Train {
                count,
                spacing_s,
                by,
                reply,
            } => match self.may_fire("A train") {
                Err(e) => {
                    let _ = reply.send(Err(e));
                }
                Ok(()) => {
                    let _ = reply.send(Ok(()));
                    self.shared.add_log_data(
                        "note",
                        super::config::train_words(count, spacing_s, self.shot_s),
                        Some(
                            json!({"action": "train", "count": count, "spacing_s": spacing_s,
                                    "by": by}),
                        ),
                    );
                    self.fire(move |e| e.train(count, spacing_s));
                }
            },
            Cmd::Burst { by, reply } => match self.may_fire("A burst") {
                Err(e) => {
                    let _ = reply.send(Err(e));
                }
                Ok(()) => {
                    let _ = reply.send(Ok(()));
                    self.shared.add_log_data(
                        "note",
                        "gunfire burst",
                        Some(json!({"action": "burst", "by": by})),
                    );
                    self.fire(|e| e.burst());
                }
            },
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
        }
    }

    // ---- arm and start ---------------------------------------------------------

    fn arm_cmd(&mut self, ack: Option<Signed>, ctx: ArmContext) -> Result<(), MethodError> {
        match self.view.state {
            State::Configured | State::Blocked => {}
            State::Finished => return Err(self.finished_refusal()),
            _ => return Err(self.run_active()),
        }
        if ack.is_some() && self.view.state != State::Blocked {
            return Err(refuse(
                "override_not_needed",
                "The run is not blocked by feasibility; arm without an acknowledgement.",
            ));
        }
        self.arm(ack, ctx)
    }

    /// The operator confirmed that this run goes above the test spec: logged, and
    /// asked for once a run.
    fn confirm_above_spec(&mut self, by: &str) {
        let Some(above) = self.plan.cfg.test_spec().above() else {
            return;
        };
        if std::mem::replace(&mut self.above_spec_confirmed, true) {
            return;
        }
        self.shared.add_log_data(
            "note",
            format!("confirmed by {by}: {}", above.message()),
            Some(json!({"by": by, "above_spec": above.to_json()})),
        );
    }

    fn start_cmd(&mut self, ctx: ArmContext) -> Result<(), MethodError> {
        let by = ctx.by.clone();
        match self.view.state {
            State::Configured | State::Blocked => self.arm(None, ctx)?,
            State::Armed => {}
            State::Finished => return Err(self.finished_refusal()),
            _ => return Err(self.run_active()),
        }
        self.started = Some(Instant::now());
        self.set(State::Running, "sysid");
        let cfg = &self.plan.cfg;
        let at = match (cfg.sysid_drive_vrms, cfg.identification_peak_g()) {
            (Some(v), _) => format!("{} V rms", num(v)),
            (None, peak) => format!(
                "{} dB against the pulse ({} g peak), at most {} V pk,",
                num(cfg.sysid_level_db),
                num(super::config::round(peak.unwrap_or(0.0), 3)),
                num(cfg.drive_vpk_ceiling)
            ),
        };
        self.shared.add_log_data(
            "note",
            format!(
                "started; identification at {at} for {} s",
                num(cfg.sysid_duration_s)
            ),
            Some(
                json!({"action": "start", "drive_vrms": cfg.sysid_drive_vrms,
                        "level_db": cfg.sysid_drive_vrms.is_none().then_some(cfg.sysid_level_db),
                        "duration_s": cfg.sysid_duration_s, "by": by}),
            ),
        );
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
        if let Some(by) = &ctx.above_spec_by {
            self.confirm_above_spec(by);
        }
        let by = ctx.by.clone();
        let cfg = self.plan.cfg.clone();
        if let Some(above) = cfg
            .test_spec()
            .above()
            .filter(|_| !self.above_spec_confirmed)
        {
            return Err(above.unconfirmed());
        }
        let root = ctx.records_root.clone();
        // The streams are recorded unless the setup leaves them out or the disk is
        // already under its free-space floor.
        let streams_off = if !cfg.record_streams {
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
        let hardware = ctx.station.is_hardware();
        let plan = ArmPlan {
            cfg: cfg.clone(),
            table: ctx.table,
            station: ctx.station,
            scanner: ctx.scanner,
            data_root: ctx.data_root,
            bind: ctx.bind,
            law: ctx.law,
            law_values: ctx.law_values,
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
                    "Feasibility exceeded: the pulse asks more of the shaker than its ratings. \
                     Review it, or arm with an acknowledgement.",
                )
                .with_detail(json!({
                    "feasibility": {"verdict": feasibility.0, "message": feasibility.1}
                })))
            }
            ArmOutcome::Armed(a) => {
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
                if let Err(e) = self.open_record(&a, &table, ctx.revision, root, streams_off) {
                    self.engine.release();
                    return Err(e);
                }
                self.view.grid = Grid {
                    fs_hz: a.fs_hz,
                    record_len: a.record_len,
                    actual: true,
                };
                self.shot_s = super::config::shot_s(
                    a.record_len,
                    self.plan.cfg.fs_hz,
                    a.fs_hz,
                    hardware,
                    self.plan.sim_speed,
                );
                self.view.clock = Some("shared");
                self.view.station = a.station;
                self.view.streaming = true;
                self.lock = a.lock;
                self.set(State::Armed, "armed");
                self.shared.add_log_data(
                    "station",
                    format!(
                        "armed on {} at {} Hz, records of {} samples",
                        self.view.station.class,
                        num(super::config::round(a.fs_hz, 3)),
                        a.record_len
                    ),
                    Some(json!({"class": self.view.station.class, "fs_hz": a.fs_hz,
                                "record_len": a.record_len, "by": by})),
                );
                Ok(())
            }
        }
    }

    // ---- identification, review, seed --------------------------------------------

    fn identify(&mut self) {
        self.publish();
        let Some(r) = self.call("identification", |e| e.identify()) else {
            return;
        };
        // The controller's own lines first, so the log is in the order things
        // happened.
        self.forward_log();
        if self.interrupted() {
            return;
        }
        // The streams' first shots: the steps to the identification's level, then the
        // identification, whatever came of it.
        self.ident_shot = self.engine.identification_steps();
        for k in 0..self.ident_shot {
            self.label_shot(k, srec::level_step_label());
        }
        if !matches!(&r, Ok(Identified::Held { facts: None, .. })) {
            self.label_shot(self.ident_shot, srec::shot_label(None, self.pre_frames));
        }
        self.record_identification();
        if r.is_ok() {
            self.review_identification();
            self.prerun_checks();
        }
        match r {
            Err(e) => self.end("fault", None, Some(e.message)),
            Ok(Identified::Ended(end)) => self.end_engine(end),
            Ok(Identified::Held { facts, message }) => {
                self.view.identification = facts;
                // The identified system stays on screen, so the person can see the
                // lines it could not trust.
                self.data.set_identification(self.engine.identification());
                // The pre-run check names the lines and what to change; the
                // controller's own words only say the share.
                let message = self
                    .view
                    .checks
                    .as_ref()
                    .and_then(|c| c.iter().find(|c| c.code == "pulse_coverage"))
                    .filter(|c| c.severity == crate::prerun::Severity::Warning)
                    .map_or(message, |c| c.message.clone());
                self.end("held", None, Some(message));
            }
            Ok(Identified::Done { facts, review }) => {
                self.view.identification = Some(facts);
                self.data.set_identification(self.engine.identification());
                if review {
                    self.set(State::Review, "awaiting_review");
                    self.publish();
                } else {
                    self.seed();
                }
            }
        }
    }

    /// The identification's review: into the state, and into the log (so the record) whole.
    fn review_identification(&mut self) {
        let Some(review) = self.engine.review() else {
            return;
        };
        let shown = review.to_json();
        self.shared.add_log_data(
            "note",
            format!("identification review: {}", review.summary()),
            Some(json!({"action": "identification_review", "review": shown})),
        );
        self.view.review = Some(Arc::new(shown));
    }

    /// The pre-run checks, once the identification is done: into the state beside
    /// the arm's verdict, and into the log (so the record) whole.
    fn prerun_checks(&mut self) {
        let mut checks = self.engine.prerun_checks();
        if checks.is_empty() {
            checks.push(crate::prerun::none_apply("this run"));
        }
        self.shared.add_log_data(
            "feasibility",
            crate::prerun::log_text(&checks),
            Some(crate::prerun::log_data(&checks)),
        );
        self.view.checks = Some(std::sync::Arc::new(checks));
    }

    fn seed(&mut self) {
        let Some(r) = self.call("the law's seed", |e| e.seed()) else {
            return;
        };
        self.forward_log();
        if self.interrupted() {
            return;
        }
        match r {
            Err(e) => self.end("fault", None, Some(e.message)),
            Ok(Seeded::Ended(end)) => self.end_engine(end),
            Ok(Seeded::Ready(prediction)) => {
                self.view.prediction = Some(prediction);
                self.seeded = true;
                self.data.set_law(self.engine.law_values());
                self.set(State::Running, "waiting");
                self.shared.add_log_data(
                    "note",
                    format!(
                        "seeded; the predicted full-level drive is {} V pk",
                        num(super::config::round(prediction.drive_vpk, 4))
                    ),
                    Some(json!({"seeded": true, "drive_vpk": prediction.drive_vpk,
                                "drive_vpk_ceiling": prediction.drive_vpk_ceiling,
                                "drive_vpk_abort": prediction.drive_vpk_abort})),
                );
                self.publish();
            }
        }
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

    // ---- between pulses and firing -----------------------------------------------

    fn spacing(&self) -> Duration {
        Duration::from_secs_f64(self.plan.cfg.spacing_s())
    }

    fn next_due(&self) -> Instant {
        self.last_start
            .map_or_else(Instant::now, |t| t + self.spacing())
    }

    /// Wait between pulses: take requests, and in `auto` fire when the next pulse is
    /// due. False when the service has dropped the run.
    fn between_pulses(&mut self, rx: &Receiver<Cmd>) -> bool {
        let auto = self.plan.cfg.mode == ShockRunMode::Auto;
        if !auto || !self.seeded {
            self.data.set_next_due(self.seeded.then(|| self.next_due()));
            match rx.recv_timeout(rails::POLL) {
                Ok(cmd) => self.handle(cmd),
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return false,
            }
            if self.view.state.is_live() && self.interrupted() {
                return true;
            }
            return true;
        }
        let due = self.next_due();
        self.data.set_next_due(Some(due));
        // Ask the engine its lead ahead of the due time: the controller brings
        // the shot up and waits out the rest itself, so only the start lands on
        // the due time (`rails::lead_for`). The countdown still shows the due time.
        let lead = self.engine.lead().min(self.spacing());
        let ask = due.checked_sub(lead).unwrap_or(due);
        let signals = self.shared.signals.clone();
        let mut gone = false;
        let waited = rails::wait_until(ask, &signals, || loop {
            match rx.try_recv() {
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
        if gone {
            return false;
        }
        match waited {
            Waited::Cancelled => {
                let _ = self.interrupted();
            }
            Waited::Interrupted => {}
            Waited::Due => self.fire(|e| e.fire()),
        }
        true
    }

    /// Whether a pulse may fire now on the operator's word.
    fn may_fire(&self, verb: &str) -> Result<(), MethodError> {
        if self.plan.cfg.mode == ShockRunMode::Auto {
            return Err(wrong_mode(verb));
        }
        if !(self.view.state == State::Running && self.view.phase == "waiting" && self.seeded) {
            return Err(wrong_state(&self.view, verb));
        }
        let left = self.next_due().saturating_duration_since(Instant::now());
        if !left.is_zero() {
            return Err(not_yet(left.as_secs_f64()));
        }
        Ok(())
    }

    fn fire(&mut self, f: impl FnOnce(&mut dyn ShockEngine) -> Result<Fired, MethodError>) {
        self.last_start = Some(Instant::now());
        self.data.set_next_due(None);
        self.set(State::Running, "firing");
        self.publish();
        let Some(r) = self.call("a pulse", f) else {
            return;
        };
        self.forward_log();
        // The controller's own start time for the pulse: the next is due the time
        // between pulses after the device started, not after this thread asked.
        if let Some(t) = self.engine.last_pulse_start() {
            self.last_start = Some(t);
        }
        // Each pulse's bring-up, one line each in the service log (standard
        // error; not `eprintln!`, which panics once a parent's pipe is closed).
        for (index, b) in self.engine.take_bring_ups() {
            let _ = writeln!(
                std::io::stderr(),
                "sds-control: shock run {} pulse {index} bring-up: {}",
                self.plan.run_id,
                b.line()
            );
        }
        let fired = match r {
            Ok(f) => f,
            Err(e) => {
                self.end("fault", None, Some(e.message));
                return;
            }
        };
        self.view.pulses.fired += fired.rows.len() as u64;
        if let Some(last) = fired.rows.last() {
            self.view.last_pulse = Some(last.clone());
        }
        // Each pulse into the record as it is judged, the last included.
        self.record_pulses(&fired);
        self.data.add_pulses(fired.rows, fired.figures);
        self.data.set_law(self.engine.law_values());
        // The law moved the drive: the prediction is the drive in force's.
        if let Some(p) = self.engine.prediction() {
            self.view.prediction = Some(p);
        }
        if let Some(end) = fired.end {
            self.end_engine(end);
            return;
        }
        if self.interrupted() {
            return;
        }
        self.set(State::Running, "waiting");
        self.publish();
    }

    fn level_cmd(&mut self, to: LevelMove, by: &str) -> Result<f64, MethodError> {
        if self.plan.cfg.mode == ShockRunMode::Auto {
            return Err(wrong_mode("A level change"));
        }
        let live = matches!(
            (self.view.state, self.view.phase),
            (State::Running, "waiting") | (State::Review, _)
        );
        if !live {
            return Err(wrong_state(&self.view, "A level change"));
        }
        let levels = &self.plan.cfg.levels_db;
        let (lo, hi) = (
            levels.first().copied().unwrap_or(0.0),
            levels.last().copied().unwrap_or(0.0),
        );
        let target = match to {
            LevelMove::Step(d) => self.engine.position().level_db + d,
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
                    num(super::config::round(target, 2)),
                    num(lo),
                    num(hi)
                ),
            )
            .with_detail(
                json!({"levels_db": levels.iter().map(|l| num(*l)).collect::<Vec<_>>()}),
            ));
        }
        if let Some(vpk) = self.engine.predicted_vpk_at(target) {
            let abort = self.plan.cfg.drive_vpk_abort;
            if vpk > abort {
                return Err(refuse(
                    "drive_ceiling",
                    format!(
                        "The identified drive needs {} V pk at {} dB; the drive abort is {} V pk.",
                        num(super::config::round(vpk, 3)),
                        num(super::config::round(target, 2)),
                        num(abort)
                    ),
                )
                .with_detail(json!({
                    "vpk": num(super::config::round(vpk, 4)),
                    "abort_vpk": num(abort),
                    "level_db": num(super::config::round(target, 2)),
                })));
            }
        }
        let Some(r) = self.call("a level change", |e| e.set_level(to)) else {
            return Err(MethodError::internal("the run failed changing level"));
        };
        let level = r?;
        self.shared.add_log_data(
            "level",
            format!("level {} dB", num(super::config::round(level, 2))),
            Some(json!({"level_db": level, "action": match to {
                LevelMove::Step(d) => json!({"step_db": d}),
                LevelMove::Rung(i) => json!({"rung": i}),
            }, "by": by})),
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

    fn end_engine(&mut self, end: EngineEnd) {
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
        self.forward_log();
        let phase = match outcome {
            "aborted" | "operator_abort" | "fault" | "law_fault" => "aborted",
            "held" => "held",
            _ => "stopped",
        };
        self.ended_at = self.started.map(|t| t.elapsed().as_secs_f64());
        let message = message.unwrap_or_else(|| outcome.replace('_', " "));
        let pulse = (self.view.pulses.fired > 0).then(|| self.view.pulses.fired - 1);
        self.view.end = Some(End {
            outcome,
            message: message.clone(),
            at_s: self.ended_at,
            level_db: self.view.level_db,
            pulse,
            trip,
        });
        self.data.set_next_due(None);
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
        // Its figures, identification and law values are in the view already.
        let _ = guarded(|| self.engine.release());
        self.lock = None;
        // Finished is said last: a start sent on it finds the station free.
        self.shared.publish(&self.plan.run_id, self.view.clone());
    }

    // ---- the record -----------------------------------------------------------------

    /// Open the run's record at arm: the folder claimed, `run.json`, `table.json`,
    /// `setup.json` and the law written before any sample, the log attached, and
    /// the nominal pulse and the reference SRS with their bands. Refused
    /// `record_unwritable` when it cannot be written.
    fn open_record(
        &mut self,
        a: &super::engine::Armed,
        table: &ChannelTable,
        revision: u64,
        root: PathBuf,
        streams_off: Option<String>,
    ) -> Result<(), MethodError> {
        let cfg = self.plan.cfg.clone();
        let armed_unix = now_unix();
        self.utc_offset_s = rec::utc_offset_s();
        self.run_uid = rec::run_uid(armed_unix, &self.plan.run_id);
        let station = self.engine.take_station_facts().ok_or_else(|| {
            MethodError::internal("the run's engine said nothing of its station at arm")
        })?;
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
        let law = self.view.law.as_ref().map_or(Value::Null, |l| {
            json!({"id": l.id, "name": l.name, "version": l.version,
                   "sha256": if l.sha256.is_empty() { Value::Null } else { Value::from(l.sha256.as_str()) },
                   "builtin": l.sha256.is_empty(), "params": cfg.law.params,
                   "guards": {"law_budget": cfg.law_budget, "law_misses": cfg.law_misses,
                              "max_peak_rise_db": cfg.max_peak_rise_db,
                              "max_bin_rise_db": cfg.max_bin_rise_db,
                              "first_drive_ratio": cfg.first_drive_ratio,
                              "divergence_pulses": cfg.divergence_pulses}})
        });
        let facts = srec::ArmFacts {
            run_id: &self.plan.run_id,
            run_uid: &self.run_uid,
            cfg: &cfg,
            derived: &self.plan.derived,
            table,
            revision,
            station: &station,
            fs_hz: a.fs_hz,
            record_len: a.record_len,
            feasibility: &a.feasibility,
            law,
            armed_unix,
            utc_offset_s: self.utc_offset_s,
            streams_off: streams_off.clone(),
        };
        let begin = srec::begin(&facts, root);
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
        self.pre_frames = self.engine.shot_pre_frames();
        self.record_table = Some(table.clone());
        let reference = super::preview::reference(
            &cfg.pulse(),
            cfg.standard,
            a.fs_hz,
            Some((cfg.band_hz.0, cfg.sysid_nfft as usize)),
        );
        let srs = self.engine.reference_srs();
        for (name, d, arrays) in srec::reference_results(
            &reference,
            srs.as_ref().map(|(f, v)| (f.as_slice(), v.as_slice())),
            cfg.srs_band_tol_db,
            self.control.0,
            &self.control.1,
        ) {
            record.put_result(&name, d, arrays, None);
        }
        self.view.record = Some(RecordRef {
            folder: record.folder().display().to_string(),
            streams: streams_off.is_none(),
            problem: None,
        });
        self.record_status = Some(record.status());
        self.record = Some(record);
        Ok(())
    }

    fn frame(&self) -> Option<u64> {
        let f = self.shared.station_frame.load(Ordering::Relaxed);
        (f != NO_FRAME).then_some(f)
    }

    /// Name the streams' shot `ordinal`: the identification, or a pulse.
    fn label_shot(&self, ordinal: usize, label: Map<String, Value>) {
        let Some(r) = self.record.as_ref() else {
            return;
        };
        for &k in &self.shot_streams {
            r.label_shot(k, ordinal, label.clone());
        }
    }

    /// The identification's transfer function and coherence, once it is done.
    fn record_identification(&self) {
        let (Some(r), Some(table)) = (self.record.as_ref(), self.record_table.as_ref()) else {
            return;
        };
        let Some(id) = self.engine.ident_record() else {
            return;
        };
        for (name, d, arrays) in srec::identification_results(&id, table) {
            r.put_result(&name, d, arrays, None);
        }
    }

    /// Each pulse of a fire into the record: its shot named, its SRS, kinematics,
    /// verdicts, error and level.
    fn record_pulses(&mut self, fired: &Fired) {
        if self.record.is_none() {
            return;
        }
        let frame = self.frame();
        for (row, fig) in fired.rows.iter().zip(&fired.figures) {
            srec::outcome_push(&mut self.full_pulses, row);
            self.label_shot(
                self.ident_shot + 1 + row.index as usize,
                srec::shot_label(Some(row), self.pre_frames),
            );
            let kin = self.engine.pulse_kinematics(row.index);
            let results = srec::pulse_results(
                row,
                fig.srs.as_ref(),
                kin,
                self.srs_records,
                frame,
                self.control.0,
                &self.control.1,
            );
            let Some(r) = self.record.as_ref() else {
                return;
            };
            for ((name, d, arrays), line) in results {
                if name == "pulse_srs" {
                    self.srs_records += 1;
                }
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
            json!({"pulses_fired": self.view.pulses.fired, "pulses_passed": self.view.pulses.passed,
                   "elapsed_s": self.ended_at, "level_db": self.view.level_db}),
        );
        crate::record::outcome::insert(&mut end, || {
            let state_end = self.view.end.as_ref().map_or(Value::Null, End::to_json);
            srec::outcome(
                &state_end,
                Some(
                    &self
                        .shared
                        .ended_by()
                        .unwrap_or_else(|| self.stopped_by.clone()),
                ),
                &self.full_pulses,
                Some(self.control.0),
                self.view.pulses.fired,
            )
        });
        r.finish(end);
    }
}
