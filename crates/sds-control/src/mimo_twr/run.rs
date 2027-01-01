//! One configured MIMO TWR run, on its own thread, on the transient-run rails
//! ([`crate::pulse::rails`]).
//!
//! The thread owns the run's engine ([`hertzforge_mimo_twr::MimoTwrEngine`])
//! outright and drives it in the protocol's order: arm, identification and the
//! prediction, the prediction hold and its answers, the review, then plays (in
//! `auto` one after another, in `manual` on `mimo_twr.iterate`, `play` and
//! `level`), and the end. Nothing here is control math. Requests arrive as
//! [`Cmd`]s the thread takes between plays; stop and abort reach a play in
//! flight through the engine's own flags, raised by [`super::MtRun::signal`].
//! An absent controller holds the next play. Every engine call runs under
//! `catch_unwind`; a panic ends the run in the emergency stop. The thread's
//! whole loop runs under it too: a panic anywhere else on the thread (the
//! record, the figures, the view) takes the engine's emergency stop and ends
//! the run as a `fault` with the reason `run_thread`. At the end the
//! station is released (by the engine, before it reports the end), the record
//! is finished, then the hardware lock is dropped, and only then is the end
//! published.

use super::config::WireMt;
use super::laws::Chosen;
use super::record as mrec;
use super::subscribe::{Figures, IdentFigures};
use super::view::{self, phase_name, End, MtState, MtView};
use super::RunData;
use crate::protocol::{num, ErrorCode, MethodError};
use crate::pulse::rails::{guarded, now_unix, Shared};
use crate::random::record as rec;
use crate::random::run::NO_FRAME;
use crate::record::outcome;
use crate::record::{ProblemFn, RecordOptions, RecordStatus, RunRecord};
use crate::session::UNNAMED_SENDER;
use crate::station::{NiScanner, StationPlan};
use hertzforge_channel_table::ChannelTable;
use hertzforge_mimo_twr::{
    EngineError, HoldAnswer, LadderMode, LawFault, MimoTwrEngine, MimoTwrLaw, Outcome, Phase,
    PlayInputs, PlayOutputs, RunState, Setup, UnseenHoldChoice,
};
use hertzforge_module_abi::StationClass;
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, TryRecvError};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::oneshot;

/// Who stops a run when the service shuts down.
pub const SHUTDOWN_BY: &str = crate::random::run::SHUTDOWN_BY;

type Reply<T> = oneshot::Sender<Result<T, MethodError>>;

/// The engine's whole-record law call: the laws crate's, which splits the call
/// into segments when the setup has them.
pub fn whole_call(
    law: &mut dyn MimoTwrLaw,
    setup: &Setup,
    declared: &[String],
    inputs: &PlayInputs<'_>,
) -> Result<(Vec<f64>, Vec<PlayOutputs>), (usize, LawFault)> {
    hertzforge_mimo_twr_laws::call_whole(law, setup, declared, inputs)
        .map(|w| (w.drive, w.segments))
        .map_err(|m| (m.segment, m.fault))
}

/// What a run arms on, taken from the service when the request arrives.
pub struct ArmContext {
    pub table: ChannelTable,
    pub station: StationPlan,
    pub scanner: Arc<dyn NiScanner>,
    pub data_root: PathBuf,
    pub records_root: PathBuf,
    pub bind: String,
    pub law: Result<Chosen, MethodError>,
    pub reference: Arc<hertzforge_mimo_twr::ReferenceSet>,
    pub revision: u64,
    pub devices: Vec<hertzforge_hal::DiscoveredDevice>,
    /// The station class the law gate read; the class found at arm must be
    /// the same.
    pub gate_class: StationClass,
    /// The sender of the arm or the start, for its log entries.
    pub by: String,
}

/// A request to the run thread.
pub enum Cmd {
    Arm {
        ctx: Box<ArmContext>,
        reply: Reply<()>,
    },
    Start {
        ctx: Box<ArmContext>,
        reply: Reply<()>,
    },
    /// The prediction hold answered. In this and each command below, `by` is how
    /// the run log names the seat holder who sent it.
    ResolveHold {
        answers: Vec<HoldAnswer>,
        by: String,
        reply: Reply<()>,
    },
    /// The unseen drive's hold answered.
    ResolveUnseenHold {
        choice: UnseenHoldChoice,
        by: String,
        reply: Reply<()>,
    },
    Proceed {
        by: String,
        reply: Reply<()>,
    },
    /// A manual correction play (`iterate`) or the passed drive again (`play`).
    Play {
        repeat: bool,
        by: String,
        reply: Reply<()>,
    },
    /// A manual rung change: one down, one up, or to a rung.
    Level {
        to: LevelMove,
        by: String,
        reply: Reply<f64>,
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

/// A manual rung change, as `mimo_twr.level` asked it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LevelMove {
    Down,
    Up,
    /// The rung by its place on the ladder, from 0.
    Rung(usize),
}

/// The fixed facts of one run.
pub struct RunPlan {
    pub run_id: String,
    pub cfg: Arc<WireMt>,
    pub timeout_s: f64,
    pub derived: Value,
    pub record: RecordOptions,
    /// The stored reference set's facts, for the record's setup.
    pub reference: Value,
}

pub fn refuse(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message)
}

/// The guards a run on a hardware station passes before anything is opened: a
/// ceiling on every drive and the unseen drive's stops stated. Every station that
/// is not the simulator is hardware ([`StationPlan::is_hardware`]), so a station
/// kind added later is guarded without being named here.
pub fn hardware_station_guards(
    station: &StationPlan,
    config: &hertzforge_mimo_twr::MimoTwrConfig,
) -> Result<(), MethodError> {
    if station.is_hardware() {
        every_drive_has_a_ceiling(config)?;
        setup_states_its_unseen_guard(config)?;
    }
    Ok(())
}

/// On a hardware station every drive has a ceiling: without one the engine
/// bounds the drive at the hardware's full scale only. The simulator takes
/// a drive with none. Refused `ceiling_missing`, naming each drive and its
/// field.
pub fn every_drive_has_a_ceiling(
    config: &hertzforge_mimo_twr::MimoTwrConfig,
) -> Result<(), MethodError> {
    let missing: Vec<(usize, &str)> = config
        .channels
        .iter()
        .enumerate()
        .filter(|(_, c)| {
            c.role == hertzforge_mimo_twr::ChannelRole::Drive && c.ceiling_vpk.is_none()
        })
        .map(|(i, c)| (i, c.channel.as_str()))
        .collect();
    if missing.is_empty() {
        return Ok(());
    }
    let names: Vec<&str> = missing.iter().map(|m| m.1).collect();
    let message = format!(
        "A run on a hardware station needs a ceiling on every drive; {} {} {} none.",
        if names.len() == 1 { "drive" } else { "drives" },
        names.join(", "),
        if names.len() == 1 { "has" } else { "have" }
    );
    let errors: Vec<Value> = missing
        .iter()
        .map(|(i, ch)| {
            json!({
                "reason": "ceiling_missing",
                "field": format!("config.channels[{i}].ceiling_vpk"),
                "message": format!("Drive {ch} has no ceiling; a hardware station needs one."),
            })
        })
        .collect();
    Err(refuse("ceiling_missing", message)
        .with_detail(json!({"channels": names, "errors": errors})))
}

/// A run on a hardware station must state both of the unseen drive's stops
/// as numbers under 100 percent, as it must state a ceiling on every drive:
/// off is for the simulator, and a stop at 100 percent or more is off in
/// effect. Asked of every setup: with more drives than controls the guard
/// judges the in-band drive the controls do not see and all drive outside
/// the band; with as many controls as drives, or more, the drive outside the
/// band alone. Refused `unseen_guard_off`, naming each such stop and its
/// field.
pub fn setup_states_its_unseen_guard(
    config: &hertzforge_mimo_twr::MimoTwrConfig,
) -> Result<(), MethodError> {
    let count = |r| config.channels.iter().filter(|c| c.role == r).count();
    let (nd, nc) = (
        count(hertzforge_mimo_twr::ChannelRole::Drive),
        count(hertzforge_mimo_twr::ChannelRole::Control),
    );
    let l = &config.limits;
    if l.unseen_guard_stated() {
        return Ok(());
    }
    let off = l.unseen_stops_off();
    let errors: Vec<Value> = off
        .iter()
        .map(|k| {
            json!({
                "reason": "unseen_guard_off",
                "field": format!("config.limits.{k}"),
                "message": "The stop is off, or at 100 % or more, which never stops a play; a \
                            hardware station needs a number under 100.",
            })
        })
        .collect();
    let judged = if nd > nc {
        format!(
            "with more drives ({nd}) than controls ({nc}) the guard judges the drive the \
             controls do not see and the drive outside the band"
        )
    } else {
        format!("with {nd} drives and {nc} controls the guard judges the drive outside the band")
    };
    Err(refuse(
        "unseen_guard_off",
        format!(
            "A run on a hardware station needs both of the unseen drive's stops as numbers under \
             100 % ({judged}); {} {} off, or at 100 % or more, which is off in effect.",
            off.join(" and "),
            if off.len() == 1 { "is" } else { "are" }
        ),
    )
    .with_detail(json!({"fields": off, "errors": errors})))
}

/// The refusal of an answer to the unseen drive's hold that the engine
/// refused: a choice the hold does not offer is `choice_not_offered`; the
/// engine not held as the view says (or any other refusal) is
/// `wrong_state`, with the engine's state and phase when it gave them.
/// Nothing has changed in either case.
pub fn hold_answer_refusal(
    e: hertzforge_mimo_twr::EngineError,
    choice: UnseenHoldChoice,
) -> MethodError {
    match e {
        hertzforge_mimo_twr::EngineError::Hold(why) => refuse("choice_not_offered", sentence(&why))
            .with_detail(json!({"choice": choice.as_str()})),
        e => {
            let engine = match &e {
                hertzforge_mimo_twr::EngineError::WrongState(state, phase) => {
                    json!({"state": state, "phase": phase})
                }
                _ => Value::Null,
            };
            refuse("wrong_state", sentence(&e.to_string()))
                .with_detail(json!({"choice": choice.as_str(), "engine": engine}))
        }
    }
}

/// A law file's timed iterate, as the refusal's `detail` and the log
/// entry's `data` give it: milliseconds, rounded to 0.1.
fn timing_json(t: &hertzforge_mimo_twr::run::LawTiming) -> Value {
    let ms = |s: f64| (1e4 * s).round() / 10.0;
    json!({
        "took_ms": ms(t.took_s),
        "budget_ms": ms(t.budget_s),
        "limit_ms": ms(t.limit_s),
        "timings_ms": t.timings_s.iter().map(|s| ms(*s)).collect::<Vec<_>>(),
        "stopped": t.stopped,
        "unanswered": t.unanswered,
        "record_len": t.record_len,
        "segments": t.segments,
    })
}

/// The class that drives is the class the law gate read: a station that
/// changed between the two (simulated devices found real at arm) could
/// otherwise arm a law the gate passed for the other class. Refused
/// `station_changed`.
pub fn same_station_class(gate: StationClass, armed: StationClass) -> Result<(), MethodError> {
    if gate == armed {
        return Ok(());
    }
    let (g, a) = (
        crate::station::class_name(gate),
        crate::station::class_name(armed),
    );
    Err(refuse(
        "station_changed",
        format!(
            "The station changed after the law was gated: it was {g} and is {a} at arm. Select the station again."
        ),
    )
    .with_detail(json!({"gated": g, "armed": a})))
}

pub fn wrong_state(v: &MtView, verb: &str) -> MethodError {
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

pub fn wrong_mode(verb: &str, mode: &str) -> MethodError {
    refuse(
        "wrong_mode",
        format!("{verb} needs the manual ladder; this run is {mode}."),
    )
    .with_detail(json!({"mode": mode}))
}

fn outcome_name(o: Outcome) -> &'static str {
    match o {
        Outcome::Completed => "completed",
        Outcome::OperatorStop => "operator_stop",
        Outcome::OperatorAbort => "operator_abort",
        Outcome::SafeStop => "safe_stop",
        Outcome::Aborted => "aborted",
        Outcome::NotConverged => "not_converged",
        Outcome::LawFault => "law_fault",
        Outcome::Fault => "fault",
    }
}

fn sentence(s: &str) -> String {
    let d = s.trim();
    let mut c = d.chars();
    match c.next() {
        Some(f) => {
            let t = format!("{}{}", f.to_uppercase(), c.as_str());
            if t.ends_with('.') {
                t
            } else {
                format!("{t}.")
            }
        }
        None => String::new(),
    }
}

struct Actor {
    plan: RunPlan,
    shared: Arc<Shared<MtView>>,
    data: Arc<RunData>,
    engine: Option<MimoTwrEngine>,
    view: MtView,
    lock: Option<hertzforge_station::lock::LockGuard>,
    record: Option<RunRecord>,
    record_status: Option<Arc<RecordStatus>>,
    run_uid: String,
    utc_offset_s: Option<i64>,
    names: Option<mrec::Names>,
    /// What the run met at full level, for the outcome.
    outcome_tally: Option<mrec::OutcomeTally>,
    shots: Arc<AtomicU64>,
    shots_named: usize,
    rows_recorded: u64,
    law_calls_recorded: u64,
    started: Option<Instant>,
    /// Wall time from start to the end, s: the record's `summary.elapsed_s`.
    ended_at: Option<f64>,
    /// Station time at the end, s: the end's `at_s`.
    ended_station_s: Option<f64>,
    stop_outcome: &'static str,
    stopped_by: String,
    /// Plays the operator has asked for in `manual` and the thread owes.
    owed: u32,
    /// The law calls behind each drive: the segments a law file is called
    /// in, else 1.
    law_segments: usize,
    /// The engine's count of play records dropped, as last put on the
    /// timeline.
    records_dropped: u64,
    /// The plays judged when the operator last moved the rung: until the
    /// next play is judged, the rung is the one moved to, with no plays.
    rung_moved_at: Option<usize>,
    /// `results/prediction` is written: once, when the prediction is settled
    /// (not held, or the hold answered), or at the end as it stands.
    prediction_written: bool,
    /// Test only: raised at the first play to fail the station's reads.
    #[cfg(debug_assertions)]
    fail_station: Option<Arc<std::sync::atomic::AtomicBool>>,
}

/// Start the run thread. Returns once the thread exists; the run is
/// `configured`.
pub fn spawn(
    plan: RunPlan,
    initial: MtView,
    shared: Arc<Shared<MtView>>,
    data: Arc<RunData>,
    rx: Receiver<Cmd>,
) -> std::io::Result<std::thread::JoinHandle<()>> {
    let name = format!("mimo-twr-{}", plan.run_id);
    std::thread::Builder::new().name(name).spawn(move || {
        // Declared first, so dropped last: after the actor, whose engine
        // takes its emergency stop and whose lock is let go as it drops.
        let _last = LastWord {
            shared: shared.clone(),
            run_id: plan.run_id.clone(),
        };
        let mut a = Actor {
            plan,
            shared,
            data,
            engine: None,
            view: initial,
            lock: None,
            record: None,
            record_status: None,
            run_uid: String::new(),
            utc_offset_s: None,
            names: None,
            outcome_tally: None,
            shots: Arc::new(AtomicU64::new(0)),
            shots_named: 0,
            rows_recorded: 0,
            law_calls_recorded: 0,
            started: None,
            ended_at: None,
            ended_station_s: None,
            stop_outcome: "operator_stop",
            stopped_by: UNNAMED_SENDER.into(),
            owed: 0,
            law_segments: 1,
            records_dropped: 0,
            rung_moved_at: None,
            prediction_written: false,
            #[cfg(debug_assertions)]
            fail_station: None,
        };
        a.serve(rx);
    })
}

/// The run thread's last word: if the thread leaves while its published state
/// is still live (its own handling of a fault failed too), the state says the
/// run ended on a fault of the run thread, so stop, abort and configure are
/// answered truly. The actor, dropped before this, has already dropped the
/// engine (which takes its emergency stop) and the hardware lock.
struct LastWord {
    shared: Arc<Shared<MtView>>,
    run_id: String,
}

impl Drop for LastWord {
    fn drop(&mut self) {
        let v = self.shared.view();
        if !v.state.is_live() {
            return;
        }
        let mut v = (*v).clone();
        v.progress = None;
        v.end = Some(End {
            outcome: "fault",
            reason: RUN_THREAD.into(),
            message: "The run thread stopped on a fault; the run is over.".into(),
            trip: None,
            at_s: v.t_s,
        });
        v.state = MtState::Finished;
        v.phase = "aborted";
        self.shared.publish(&self.run_id, v);
    }
}

/// The reason of a run ended by a fault on the run thread outside an engine
/// call.
pub const RUN_THREAD: &str = "run_thread";

/// Test only: faults a test injects into a simulator run, to prove each
/// ends the run by name and lets the outputs go: a panic on the run thread
/// outside an engine call, a station whose reads fail mid-play, and an error
/// the engine returns from a play. Built into debug builds only (never a
/// release), and honoured only on the simulator, never on a hardware station.
#[cfg(debug_assertions)]
#[doc(hidden)]
pub mod fault_injection {
    use hertzforge_hal::{
        AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
    };
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::{Arc, Mutex};

    static RECORD_PLAY: Mutex<Vec<String>> = Mutex::new(Vec::new());
    static STATION_READS: Mutex<Vec<String>> = Mutex::new(Vec::new());
    static ENGINE_ERROR: Mutex<Vec<String>> = Mutex::new(Vec::new());

    fn add(list: &Mutex<Vec<String>>, title: &str) {
        list.lock()
            .unwrap_or_else(|p| p.into_inner())
            .push(title.to_owned());
    }

    fn take(list: &Mutex<Vec<String>>, title: &str, station_kind: &str) -> bool {
        if station_kind != "sim" {
            return false;
        }
        let mut runs = list.lock().unwrap_or_else(|p| p.into_inner());
        match runs.iter().position(|r| r == title) {
            Some(i) => {
                runs.remove(i);
                true
            }
            None => false,
        }
    }

    // Each is asked for by the run's title, which a test makes its own (run
    // ids repeat across the services of one test process).

    /// The next run titled `title` panics once on its thread as it records a
    /// play.
    pub fn panic_in_record_play(title: &str) {
        add(&RECORD_PLAY, title);
    }

    /// The next run titled `title` has a station that fails its reads part
    /// way through the first play.
    pub fn fail_station_reads_in_first_play(title: &str) {
        add(&STATION_READS, title);
    }

    /// The next run titled `title` has its first play return an engine error
    /// after it plays.
    pub fn engine_error_after_first_play(title: &str) {
        add(&ENGINE_ERROR, title);
    }

    pub(super) fn at_record_play(title: &str, station_kind: &str) {
        if take(&RECORD_PLAY, title, station_kind) {
            panic!("a fault injected by a test as the play was recorded");
        }
    }

    pub(super) fn engine_error(title: &str, station_kind: &str) -> bool {
        take(&ENGINE_ERROR, title, station_kind)
    }

    /// The station, wrapped to fail its reads once `fail` is raised, when the
    /// run asked for it; the flag the run raises at its first play.
    pub(super) fn station(
        title: &str,
        station_kind: &str,
        inner: Box<dyn Backend>,
    ) -> (Box<dyn Backend>, Option<Arc<AtomicBool>>) {
        if !take(&STATION_READS, title, station_kind) {
            return (inner, None);
        }
        let fail = Arc::new(AtomicBool::new(false));
        let b = FailingReads {
            inner,
            fail: fail.clone(),
            reads: 0,
        };
        (Box::new(b), Some(fail))
    }

    /// A station whose reads fail from the 20th read of a start once `fail`
    /// is raised.
    struct FailingReads {
        inner: Box<dyn Backend>,
        fail: Arc<AtomicBool>,
        reads: usize,
    }

    impl Backend for FailingReads {
        fn caps(&self) -> Caps {
            self.inner.caps()
        }
        fn open(&mut self) -> Result<(), HalError> {
            self.inner.open()
        }
        fn close(&mut self) -> Result<(), HalError> {
            self.inner.close()
        }
        fn take_warnings(&mut self) -> Vec<String> {
            self.inner.take_warnings()
        }
        fn configure(
            &mut self,
            table: &hertzforge_channel_table::ChannelTable,
            acq: &AcquisitionConfig,
        ) -> Result<ConfiguredActual, HalError> {
            self.inner.configure(table, acq)
        }
        fn arm(&mut self) -> Result<(), HalError> {
            self.inner.arm()
        }
        fn start(&mut self) -> Result<(), HalError> {
            self.reads = 0;
            self.inner.start()
        }
        fn stop(&mut self) -> Result<(), HalError> {
            self.inner.stop()
        }
        fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
            self.reads += 1;
            if self.fail.load(Ordering::SeqCst) && self.reads >= 20 {
                return Err(HalError::Io(
                    "a fault injected by a test: the station's read failed".into(),
                ));
            }
            self.inner.read_input(out)
        }
        fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
            self.inner.write_drive(drive)
        }
        fn output_space(&mut self) -> Option<usize> {
            self.inner.output_space()
        }
        fn input_overloads(&mut self) -> Vec<bool> {
            self.inner.input_overloads()
        }
        fn poll_status(&mut self) -> BackendStatus {
            self.inner.poll_status()
        }
        fn emergency_stop(&mut self) -> Result<(), HalError> {
            self.inner.emergency_stop()
        }
    }
}

impl Actor {
    /// The thread's loop, under `catch_unwind`: a panic outside an engine
    /// call (the engine's own are caught in [`Self::call`]) ends the run on a
    /// fault that names the run thread, and the thread goes on answering, so
    /// the service is never left with a run that says it is live.
    fn serve(&mut self, rx: Receiver<Cmd>) {
        loop {
            match guarded(|| self.run(&rx)) {
                Ok(()) => return,
                Err(words) => self.thread_fault(&words),
            }
        }
    }

    /// End the run after a panic on the run thread outside an engine call:
    /// the drives first (the engine's emergency stop, confirmed by the engine
    /// letting the outputs go, else the engine is dropped, which takes it),
    /// then the end, the record closed with the reason, the lock, and the end
    /// published. Each step is guarded on its own, so one that fails does not
    /// keep the next from running.
    fn thread_fault(&mut self, words: &str) {
        let published_end = self.shared.view().state == MtState::Finished;
        self.shared.signals.raise(true);
        let held = |e: &MimoTwrEngine| guarded(|| e.holds_outputs()).unwrap_or(true);
        let had_outputs = self.engine.as_ref().is_some_and(held);
        if let Some(e) = self.engine.as_mut() {
            if e.end().is_none() {
                let _ = guarded(|| e.abort());
            }
        }
        let still_held = self.engine.as_ref().is_some_and(held);
        if still_held {
            // Dropping the engine takes its emergency stop.
            self.engine = None;
        }
        let drives = if had_outputs {
            "every drive was taken to zero by the engine's emergency stop"
        } else {
            "no drive was held"
        };
        let _ = guarded(|| {
            self.shared.add_log_data(
                "trip",
                format!("the run thread stopped on a fault outside the engine: {words}; {drives}"),
                Some(
                    json!({"outcome": "fault", "reason": RUN_THREAD, "fault": words,
                            "emergency_stop": if had_outputs { "taken" } else { "not_needed" },
                            "engine_dropped": still_held}),
                ),
            )
        });
        if published_end {
            return;
        }
        let message = format!(
            "The run thread stopped on a fault outside the engine: {}",
            sentence(words)
        );
        if self.view.state != MtState::Finished {
            let ended = guarded(|| self.end("fault", RUN_THREAD.into(), message.clone(), None));
            if ended.is_ok() && self.shared.view().state == MtState::Finished {
                return;
            }
        }
        // The end began and did not finish: close what is left of it.
        if self.view.end.is_none() {
            self.view.end = Some(End {
                outcome: "fault",
                reason: RUN_THREAD.into(),
                message,
                trip: None,
                at_s: self.ended_station_s,
            });
        }
        self.view.progress = None;
        self.view.state = MtState::Finished;
        self.view.phase = "aborted";
        if self.record.is_some() && guarded(|| self.finish_record()).is_err() {
            self.record = None;
        }
        self.shared.detach_record();
        self.lock = None;
        if guarded(|| self.publish()).is_err() {
            self.shared.publish(&self.plan.run_id, self.view.clone());
        }
    }

    fn run(&mut self, rx: &Receiver<Cmd>) {
        loop {
            let auto = self.plan.cfg.config.ladder.mode == LadderMode::Auto;
            match (self.view.state, self.view.phase) {
                (MtState::Running, "sysid") => self.identify(),
                (MtState::Running, _) if auto || self.owed > 0 => {
                    if !self.between_plays(rx) {
                        self.abandon();
                        return;
                    }
                    if self.view.state == MtState::Running {
                        self.play();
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

    /// Before a play: take every queued request, and wait while the hold
    /// stands. False when the service dropped the run.
    fn between_plays(&mut self, rx: &Receiver<Cmd>) -> bool {
        loop {
            match rx.try_recv() {
                Ok(cmd) => {
                    self.handle(cmd);
                    if self.view.state != MtState::Running {
                        return true;
                    }
                }
                Err(TryRecvError::Disconnected) => return false,
                Err(TryRecvError::Empty) => {}
            }
            if self.shared.signals.cancelled() {
                // The queued stop or abort is on its way; take it.
                match rx.recv_timeout(Duration::from_millis(50)) {
                    Ok(cmd) => {
                        self.handle(cmd);
                        if self.view.state != MtState::Running {
                            return true;
                        }
                    }
                    Err(RecvTimeoutError::Disconnected) => return false,
                    Err(RecvTimeoutError::Timeout) => {}
                }
                continue;
            }
            if !self.shared.signals.held() {
                return true;
            }
            match rx.recv_timeout(Duration::from_millis(100)) {
                Ok(cmd) => {
                    self.handle(cmd);
                    if self.view.state != MtState::Running {
                        return true;
                    }
                }
                Err(RecvTimeoutError::Disconnected) => return false,
                Err(RecvTimeoutError::Timeout) => {}
            }
        }
    }

    /// The service dropped this run: release anything held, the drive first.
    fn abandon(&mut self) {
        if self.view.state.is_live() {
            self.shared.signals.raise(true);
            if let Some(e) = self.engine.as_mut() {
                let _ = guarded(|| e.abort());
            }
        }
        self.engine = None;
        self.lock = None;
        self.shared.detach_record();
        self.record = None;
    }

    /// Station time since arm, s: the frames the station has clocked over the
    /// rate, as TWR's elapsed time is. On the simulator it runs ahead of the
    /// wall clock.
    fn station_s(&self) -> f64 {
        let f = self.shared.station_frame.load(Ordering::Relaxed);
        if f == NO_FRAME || self.view.fs_hz <= 0.0 {
            0.0
        } else {
            f as f64 / self.view.fs_hz
        }
    }

    fn publish(&mut self) {
        if let (Some(status), Some(Value::Object(r))) =
            (self.record_status.as_ref(), self.view.record.as_mut())
        {
            r.insert(
                "problem".into(),
                status.problem().map_or(Value::Null, Value::from),
            );
        }
        if self.started.is_some() {
            self.view.t_s = Some(self.ended_station_s.unwrap_or_else(|| self.station_s()));
        }
        self.position();
        self.shared.publish(&self.plan.run_id, self.view.clone());
    }

    /// The state, the rung and the counts from the engine.
    fn position(&mut self) {
        let Some(e) = self.engine.as_ref() else {
            return;
        };
        let (state, phase) = e.state();
        if self.view.state != MtState::Finished && self.view.progress.is_none() {
            let st = match state {
                RunState::Unconfigured | RunState::Configured => MtState::Configured,
                RunState::Blocked => MtState::Blocked,
                RunState::Armed => MtState::Armed,
                RunState::Running => MtState::Running,
                RunState::Review => MtState::Review,
                RunState::Held => MtState::Held,
                RunState::Stopping => MtState::Stopping,
                // The end is the thread's to publish, after the lock.
                RunState::Finished => self.view.state,
            };
            // The engine stays in review until its first play; a run the
            // operator has sent on shows as running from the moment it is.
            let proceeded = state == RunState::Review && self.view.state == MtState::Running;
            if state != RunState::Finished && self.view.phase != "sysid" && !proceeded {
                self.view.state = st;
                self.view.phase = match phase {
                    Phase::Iterating
                        if self.plan.cfg.config.ladder.mode == LadderMode::Manual
                            && !e.reports().is_empty() =>
                    {
                        "waiting"
                    }
                    p => phase_name(p),
                };
            }
        }
        let reports = e.reports();
        let cfg = &self.plan.cfg.config;
        self.view.plays.done = reports.len() as u64;
        self.view.plays.repeats = reports
            .iter()
            .filter(|p| p.kind == hertzforge_mimo_twr::PlayKind::Repeat)
            .count() as u64;
        self.view.plays.of_rung = cfg.ladder.max_plays_per_rung;
        self.view.plays.of_repeats = match cfg.ladder.repeats {
            hertzforge_mimo_twr::Repeats::Once => Some(1),
            hertzforge_mimo_twr::Repeats::Count { count } => Some(u64::from(count)),
            hertzforge_mimo_twr::Repeats::Duration { .. } => None,
        };
        let moved = self.rung_moved_at == Some(reports.len());
        if let Some(last) = reports.last() {
            if !moved {
                self.view.plays.at_rung = last.plays_at_rung;
                self.view.level_db = Some(last.rung_db);
                self.view.rung = self
                    .view
                    .levels_db
                    .iter()
                    .position(|x| (x - last.rung_db).abs() < 1e-9);
            }
            self.view.misses = last.law_misses;
            self.view.alarm = !last.alarms.is_empty();
        }
    }

    fn set(&mut self, state: MtState, phase: &'static str) {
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
    fn call<T>(&mut self, what: &str, f: impl FnOnce(&mut MimoTwrEngine) -> T) -> Option<T> {
        let engine = self.engine.as_mut()?;
        match guarded(|| f(engine)) {
            Ok(t) => Some(t),
            Err(words) => {
                self.shared.signals.raise(true);
                if let Some(e) = self.engine.as_mut() {
                    let _ = guarded(|| e.abort());
                }
                self.end(
                    "fault",
                    "fault".into(),
                    format!("The run stopped on a fault in {what}: {words}"),
                    None,
                );
                None
            }
        }
    }

    fn handle(&mut self, cmd: Cmd) {
        match cmd {
            Cmd::Arm { ctx, reply } => {
                let r = self.arm_cmd(*ctx, false);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Start { ctx, reply } => {
                let r = self.arm_cmd(*ctx, true);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::ResolveHold { answers, by, reply } => {
                let r = self.resolve_hold(answers, &by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::ResolveUnseenHold { choice, by, reply } => {
                let r = self.resolve_unseen_hold(choice, &by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Proceed { by, reply } => {
                let r = self.proceed(&by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Play { repeat, by, reply } => {
                let r = self.manual_play(repeat, &by);
                let _ = reply.send(r);
            }
            Cmd::Level { to, by, reply } => {
                let r = self.level(to, &by);
                self.publish();
                let _ = reply.send(r);
            }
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

    fn arm_cmd(&mut self, ctx: ArmContext, start: bool) -> Result<(), MethodError> {
        let by = ctx.by.clone();
        match self.view.state {
            MtState::Configured => self.arm(ctx)?,
            MtState::Armed if start => {}
            MtState::Finished => return Err(self.finished_refusal()),
            _ => return Err(self.run_active()),
        }
        if start {
            self.started = Some(Instant::now());
            self.set(MtState::Running, "sysid");
            let p = self
                .engine
                .as_ref()
                .and_then(|e| e.identification_plan().ok());
            self.shared.add_log_data(
                "note",
                format!(
                    "started; identification on {} lines, about {} s",
                    p.map_or(0, |p| p.grid_points),
                    num(p.map_or(0.0, |p| (p.seconds * 10.0).round() / 10.0))
                ),
                Some(json!({"action": "start", "plan": p, "by": by})),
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
        }
        Ok(())
    }

    fn arm(&mut self, ctx: ArmContext) -> Result<(), MethodError> {
        let by = ctx.by.clone();
        let chosen = ctx.law?;
        let cfg = self.plan.cfg.clone();
        let root = ctx.records_root.clone();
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
        let mut engine = MimoTwrEngine::new(
            cfg.config.clone(),
            ctx.reference.clone(),
            chosen.factory.clone(),
            whole_call,
        )
        .map_err(|e| refuse("arm_refused", format!("The run could not be built: {e}.")))?;
        hardware_station_guards(&ctx.station, &cfg.config)?;
        // A law file is timed on this run's record before anything is
        // opened, on every station; a built-in law is not.
        let law_timing = engine.time_law_file();
        if let Some(t) = &law_timing {
            if let Some(m) = t.refusal() {
                return Err(refuse("law_over_budget", m).with_detail(timing_json(t)));
            }
        }
        let built = crate::station::build(&ctx.station, &*ctx.scanner)?;
        same_station_class(ctx.gate_class, built.station)?;
        let hardware = built.station.is_hardware();
        let lock = if hardware {
            Some(
                crate::station::acquire_hardware(
                    &ctx.data_root,
                    &ctx.bind,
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
                    hertzforge_station::lock::LockError::Io(m) => refuse("arm_refused", m),
                })?,
            )
        } else {
            None
        };
        let class = built.station;
        let provenance = built.provenance.clone();
        let caps = built.backend.caps();
        let buffers = if streams_off.is_none() {
            rec::tap_buffers(cfg.config.fs_hz, self.plan.record.stream_buffer_s)
        } else {
            1
        };
        let (inputs_tap, inputs_link) = crate::record::tap::pair(
            rec::input_rows(&ctx.table).len(),
            rec::TAP_BLOCK_FRAMES,
            buffers,
        );
        let (drives_tap, drives_link) = crate::record::tap::pair(
            rec::drive_rows(&ctx.table).len(),
            rec::TAP_BLOCK_FRAMES,
            buffers,
        );
        self.shots = Arc::new(AtomicU64::new(0));
        // The scope: every input the station reads, copied into a fixed ring
        // under a lock the loop only tries (MIMO Sine's time tap).
        #[cfg(debug_assertions)]
        let inner = {
            let kind = ctx.station.kind();
            let (b, fail) = fault_injection::station(&self.view.title, kind, built.backend);
            self.fail_station = fail;
            b
        };
        #[cfg(not(debug_assertions))]
        let inner = built.backend;
        let timed = crate::mimo_sine::time::TimeTap::wrap(
            inner,
            self.data.scope.clone(),
            rec::input_rows(&ctx.table).len(),
        );
        let backend = crate::srs::record::ShotRecording::wrap_send(
            timed,
            inputs_tap,
            drives_tap,
            self.shared.station_frame.clone(),
            self.shots.clone(),
        );
        let station_facts = crate::shock::record::StationFacts {
            source: crate::station::source_of(class),
            station: rec::station_member(class, &provenance, &ctx.devices, &caps),
            sim: rec::sim_value(&ctx.station, class),
            build: rec::build_value(provenance.core_build),
            output_latency: match &caps.output_buffer {
                Some(b) => json!({"frames": b.min_lookahead_frames, "how": "declared"}),
                None => json!({"frames": null, "how": "unknown"}),
            },
            links: Some((inputs_link, drives_link)),
        };
        engine.set_law_check(chosen.check.clone());
        let table = ctx.table.clone();
        engine.arm(backend, ctx.table, class).map_err(|e| {
            refuse(
                "arm_refused",
                format!("The station could not be armed: {e}."),
            )
        })?;
        let law_json = json!({
            "id": chosen.facts.id, "name": chosen.facts.identity.name,
            "version": chosen.facts.identity.version,
            "sha256": if chosen.facts.builtin { Value::Null } else { Value::from(chosen.facts.id.as_str()) },
            "builtin": chosen.facts.builtin,
            "params": super::laws::params_json(&chosen.facts.params),
            "params_given": cfg.config.law.params,
            "shapes": super::laws::shapes_json(&chosen.facts),
            "changes_model": chosen.facts.changes_model,
            "segmented": chosen.facts.segmented,
            "check": chosen.check,
            "guards": serde_json::to_value(&cfg.config.limits).unwrap_or(Value::Null),
        });
        // The state names the law as armed: its name, version and file.
        self.view.law = json!({
            "id": chosen.facts.id, "name": chosen.facts.identity.name,
            "version": chosen.facts.identity.version, "sha256": law_json["sha256"],
            "params": cfg.config.law.params,
        });
        self.law_segments = match (
            self.plan.derived["segmenting"]["count"].as_u64(),
            chosen.facts.builtin,
        ) {
            (Some(n), false) => n as usize,
            _ => 1,
        };
        let law_file = chosen
            .file
            .clone()
            .map(|bytes| (chosen.facts.id.clone(), bytes));
        if let Err(e) = self.open_record(
            &engine,
            &table,
            ctx.revision,
            &station_facts,
            root,
            streams_off,
            law_json,
            law_file,
        ) {
            let _ = guarded(|| engine.stop());
            drop(lock);
            return Err(e);
        }
        let rec_ = engine.record();
        self.view.fs_hz = rec_.fs_hz;
        self.view.actual = true;
        self.view.source = Some(crate::station::source_of(class));
        self.view.station = crate::shock::view::StationRef {
            kind: ctx.station.kind(),
            class: crate::station::class_name(class),
            devices: provenance
                .device_ids
                .iter()
                .cloned()
                .zip(provenance.serials.iter().cloned())
                .collect(),
        };
        if !matches!(ctx.station, StationPlan::Sim { .. }) {
            self.view.structure = None;
        }
        self.view.streaming = true;
        self.data.set_handles(Some(engine.handles()));
        let figures = figures_of(&cfg, &table, &self.plan.derived, &engine);
        self.data.update_figures(|f| *f = figures);
        self.lock = lock;
        self.engine = Some(engine);
        self.set(MtState::Armed, "armed");
        self.shared.add_log_data(
            "station",
            format!(
                "armed on {} at {} Hz, records of {} frames, {} controls, {} drives",
                self.view.station.class,
                num(self.view.fs_hz),
                self.view.record_len,
                self.view.controls,
                self.view.drives
            ),
            Some(
                json!({"class": self.view.station.class, "fs_hz": self.view.fs_hz,
                        "record_len": self.view.record_len, "controls": self.view.controls,
                        "drives": self.view.drives, "source": self.view.source, "by": by}),
            ),
        );
        if let Some(t) = law_timing {
            self.shared.add_log_data(
                "law",
                format!(
                    "the law file's iterate took {} ms on this record, within its budget of {} ms",
                    num((1e3 * t.took_s).round()),
                    num((1e3 * t.limit_s).round())
                ),
                Some(timing_json(&t)),
            );
        }
        Ok(())
    }

    fn interrupted(&mut self) -> bool {
        if self.view.state == MtState::Finished {
            return true;
        }
        if self.engine.as_ref().is_some_and(|e| e.end().is_some()) {
            self.end_engine();
            return true;
        }
        if self.shared.signals.aborting() {
            self.end_on_abort();
            return true;
        }
        if self.shared.signals.cancelled() {
            self.end_on_stop();
            return true;
        }
        false
    }

    fn identify(&mut self) {
        self.publish();
        let r = self.call("identification", |e| e.identify().map(|_| ()));
        self.name_shots("identification", None);
        self.record_identification();
        let Some(r) = r else {
            return;
        };
        if self.interrupted() {
            return;
        }
        if let Err(e) = r {
            self.end_on_error("identification", &e);
            return;
        }
        let Some((state, phase)) = self.engine.as_ref().map(|e| e.state()) else {
            return;
        };
        self.view.identification = self.identification_json();
        self.view.prediction = self
            .engine
            .as_ref()
            .and_then(|e| e.prediction())
            .map(view::prediction_json);
        self.record_prediction();
        match (state, phase) {
            (RunState::Held, Phase::PredictionHold) => {
                let held: Vec<String> = self
                    .engine
                    .as_ref()
                    .and_then(|e| e.prediction())
                    .map(|p| {
                        p.controls
                            .iter()
                            .filter(|c| c.held)
                            .map(|c| c.channel.clone())
                            .collect()
                    })
                    .unwrap_or_default();
                self.set(MtState::Held, "prediction_hold");
                self.shared.add_log_data(
                    "hold",
                    format!(
                        "the prediction holds the run: controls {} cannot reach their gate",
                        held.join(", ")
                    ),
                    Some(json!({"hold": "prediction", "channels": held})),
                );
            }
            (RunState::Held, _) => {
                self.set(MtState::Held, "coherence_hold");
                self.shared.add_log_data(
                    "hold",
                    "identification did not reach its coherence; nothing drives until reset",
                    Some(json!({"hold": "coherence"})),
                );
            }
            _ => {
                self.set(MtState::Review, "awaiting_review");
                self.shared.add_log_data(
                    "note",
                    "identification passed; the prediction is shown for review",
                    Some(json!({"action": "identified"})),
                );
            }
        }
        self.publish();
    }

    fn resolve_hold(&mut self, answers: Vec<HoldAnswer>, by: &str) -> Result<(), MethodError> {
        if !(self.view.state == MtState::Held && self.view.phase == "prediction_hold") {
            return Err(wrong_state(&self.view, "Answering the hold"));
        }
        let held: Vec<String> = self
            .engine
            .as_ref()
            .and_then(|e| e.prediction())
            .map(|p| {
                p.controls
                    .iter()
                    .filter(|c| c.held)
                    .map(|c| c.channel.clone())
                    .collect()
            })
            .unwrap_or_default();
        for (i, a) in answers.iter().enumerate() {
            if !held.contains(&a.channel) {
                return Err(MethodError::bad_params(
                    &format!("answers[{i}].channel"),
                    format!("Control {} is not held.", a.channel),
                ));
            }
            if answers[..i].iter().any(|b| b.channel == a.channel) {
                return Err(MethodError::bad_params(
                    &format!("answers[{i}].channel"),
                    format!("Control {} has two answers.", a.channel),
                ));
            }
        }
        if let Some(missing) = held
            .iter()
            .find(|h| !answers.iter().any(|a| &a.channel == *h))
        {
            return Err(MethodError::bad_params(
                "answers",
                format!("Control {missing} is held and needs an answer."),
            ));
        }
        let r = self
            .call("the hold's answer", |e| {
                e.resolve_hold(&answers).map(|_| ())
            })
            .ok_or_else(|| self.finished_refusal())?;
        r.map_err(|e| MethodError::bad_params("answers", sentence(&e.to_string())))?;
        self.shared.add_log_data(
            "operator",
            format!("the prediction hold answered for {}", held.join(", ")),
            Some(json!({"action": "resolve_hold", "by": by,
                        "answers": serde_json::to_value(&answers).unwrap_or(Value::Null)})),
        );
        self.view.prediction = self
            .engine
            .as_ref()
            .and_then(|e| e.prediction())
            .map(view::prediction_json);
        self.record_prediction();
        self.set(MtState::Review, "awaiting_review");
        Ok(())
    }

    /// The unseen drive held the run before a play: the play was not sent.
    /// The hold is shown with its reason and its choices, and put on the
    /// timeline.
    fn hold_on_unseen_drive(&mut self) {
        let Some((h, wide)) = self
            .engine
            .as_ref()
            .and_then(|e| e.unseen_hold().cloned().map(|h| (h, e.judges_in_band())))
        else {
            return;
        };
        let message = sentence(&hertzforge_mimo_twr::unseen_detail(
            &h.trip,
            h.rung_db,
            h.reading.as_ref(),
            wide,
        ));
        self.view.unseen_hold = Some(view::unseen_hold_json(&h, message.clone()));
        self.set(MtState::Held, "unseen_drive_hold");
        self.shared.add_log_data(
            "hold",
            message,
            Some(json!({"hold": "unseen_drive", "play": h.play_index,
                        "level_db": num(h.rung_db), "trip": view::trip_json(&h.trip),
                        "choices": h.choices.iter().map(|c| c.as_str()).collect::<Vec<_>>()})),
        );
    }

    /// The unseen drive's hold answered: the last drive played again at once
    /// at the lower of the rung it was played at and the rung in force, down
    /// with it to one rung below that (the next play is the operator's), or
    /// the end; no answer raises the level. A replay or a
    /// rung down that moves the run's rung is a `level` entry on the
    /// timeline. A choice the hold does not offer is refused and changes
    /// nothing.
    fn resolve_unseen_hold(
        &mut self,
        choice: UnseenHoldChoice,
        by: &str,
    ) -> Result<(), MethodError> {
        if !(self.view.state == MtState::Held && self.view.phase == "unseen_drive_hold") {
            return Err(wrong_state(&self.view, "Answering the hold"));
        }
        let r = self
            .call("the hold's answer", |e| e.resolve_unseen_hold(choice))
            .ok_or_else(|| self.finished_refusal())?;
        r.map_err(|e| hold_answer_refusal(e, choice))?;
        if choice == UnseenHoldChoice::End {
            // The answer ends the run (its safe stop): the end is the sender's.
            self.stopped_by = by.to_owned();
        }
        self.shared.add_log_data(
            "operator",
            format!(
                "the unseen drive hold answered: {}",
                choice.as_str().replace('_', " ")
            ),
            Some(json!({"action": "resolve_hold", "hold": "unseen_drive",
                        "by": by, "choice": choice.as_str()})),
        );
        self.view.unseen_hold = None;
        if self.interrupted() {
            return Ok(());
        }
        if choice == UnseenHoldChoice::End {
            return Ok(());
        }
        // The rung the engine plays the answer at: the one the last drive
        // was played at, or the one below it.
        let from = self.view.rung.unwrap_or(0);
        let to_db = self.engine.as_ref().map(|e| e.next_rung_db());
        let rung = to_db
            .and_then(|db| {
                self.view
                    .levels_db
                    .iter()
                    .position(|l| (l - db).abs() <= 1e-9)
            })
            .unwrap_or(from);
        if rung != from {
            let (from_db, level) = (
                self.view.levels_db.get(from).copied().unwrap_or(0.0),
                self.view.levels_db.get(rung).copied().unwrap_or(0.0),
            );
            self.view.rung = Some(rung);
            self.view.level_db = Some(level);
            self.view.plays.at_rung = 0;
            self.rung_moved_at = self.engine.as_ref().map(|e| e.reports().len());
            let (action, words) = match choice {
                UnseenHoldChoice::RungDown => (
                    "rung_down",
                    "rung down: below the level the last drive was played at",
                ),
                _ => (
                    "rung_jump",
                    "back to the level the last drive was played at, to replay it",
                ),
            };
            self.shared.add_log_data(
                "level",
                format!(
                    "{words}: from {} dB to {} dB; the next play is there",
                    num(from_db),
                    num(level)
                ),
                Some(json!({"action": action, "by": by, "from_rung": from,
                            "rung": rung, "from_db": num(from_db),
                            "level_db": num(level)})),
            );
        }
        match choice {
            UnseenHoldChoice::ReplayLast => {
                let playing = self
                    .engine
                    .as_ref()
                    .is_some_and(|e| e.state().1 == Phase::Playing);
                self.set(
                    MtState::Running,
                    if playing { "playing" } else { "iterating" },
                );
                self.owed = 1;
            }
            UnseenHoldChoice::RungDown => self.set(MtState::Running, "waiting"),
            UnseenHoldChoice::End => {}
        }
        Ok(())
    }

    fn proceed(&mut self, by: &str) -> Result<(), MethodError> {
        if self.view.state != MtState::Review {
            return Err(wrong_state(&self.view, "Proceeding"));
        }
        if let Some(d) = self
            .engine
            .as_ref()
            .and_then(|e| e.prediction())
            .and_then(|p| p.drives.iter().find(|d| d.over_ceiling).cloned())
        {
            return Err(refuse(
                "drive_vpk",
                format!(
                    "Drive {} is predicted at {} V peak at full level, over its ceiling of {} V; \
                     lower the reference or raise the ceiling.",
                    d.channel,
                    num((d.peak_v * 100.0).round() / 100.0),
                    num(d.ceiling_v)
                ),
            )
            .with_detail(json!({"channel": d.channel, "peak_v": num(d.peak_v),
                                "ceiling_v": num(d.ceiling_v)})));
        }
        self.shared.add_log_data(
            "operator",
            format!("{by} proceeded: the first rung plays"),
            Some(json!({"action": "proceed", "by": by})),
        );
        self.set(MtState::Running, "iterating");
        if self.plan.cfg.config.ladder.mode == LadderMode::Manual {
            self.owed = 1;
        }
        Ok(())
    }

    fn manual_play(&mut self, repeat: bool, by: &str) -> Result<(), MethodError> {
        let verb = if repeat { "A play" } else { "An iteration" };
        let phase = self.engine.as_ref().map(|e| e.state().1);
        let ok = self.view.state == MtState::Running
            && self.owed == 0
            && matches!(
                (repeat, phase),
                (false, Some(Phase::Iterating)) | (true, Some(Phase::Holding | Phase::Playing))
            );
        if !ok {
            return Err(wrong_state(&self.view, verb));
        }
        self.shared.add_log_data(
            "operator",
            if repeat {
                "play: the passed drive again"
            } else {
                "iterate: a correction play"
            },
            Some(json!({"action": if repeat { "play" } else { "iterate" }, "by": by})),
        );
        self.owed = 1;
        Ok(())
    }

    /// A manual rung change between plays: down to any lower rung, up only
    /// to the next once the rung in force has passed (the engine's ladder
    /// rules). Each move is on the timeline as a `level` entry the operator made.
    fn level(&mut self, to: LevelMove, by: &str) -> Result<f64, MethodError> {
        let between = self
            .engine
            .as_ref()
            .is_some_and(|e| matches!(e.state().1, Phase::Iterating | Phase::Holding));
        if self.view.state != MtState::Running || !between || self.owed > 0 {
            return Err(wrong_state(&self.view, "A rung change"));
        }
        let from = self.view.rung.unwrap_or(0);
        let rung = match to {
            LevelMove::Down => from.saturating_sub(1),
            LevelMove::Up => from + 1,
            LevelMove::Rung(i) => i,
        };
        let (Some(&from_db), Some(&level)) =
            (self.view.levels_db.get(from), self.view.levels_db.get(rung))
        else {
            return Err(refuse("not_a_rung", "That rung is not on the ladder."));
        };
        let r = self
            .call("the rung change", |e| match to {
                LevelMove::Down => e.rung_down(),
                LevelMove::Up => e.advance(),
                LevelMove::Rung(_) => e.jump_to_rung(level),
            })
            .ok_or_else(|| self.finished_refusal())?;
        r.map_err(|e| match e {
            hertzforge_mimo_twr::EngineError::Ladder(why) => {
                refuse("level_not_available", sentence(&why))
                    .with_detail(json!({"rung": from, "asked": rung}))
            }
            hertzforge_mimo_twr::EngineError::WrongState(..) if to == LevelMove::Up => refuse(
                "level_not_available",
                format!(
                    "The rung at {} dB has not passed: the ladder goes up after a pass.",
                    num(from_db)
                ),
            )
            .with_detail(json!({"rung": from, "asked": rung})),
            e => refuse("wrong_state", sentence(&e.to_string())),
        })?;
        self.view.rung = Some(rung);
        self.view.level_db = Some(level);
        self.view.plays.at_rung = 0;
        self.rung_moved_at = self.engine.as_ref().map(|e| e.reports().len());
        let action = match to {
            LevelMove::Down => "rung_down",
            LevelMove::Up => "rung_up",
            LevelMove::Rung(_) => "rung_jump",
        };
        let words = match to {
            LevelMove::Down => "rung down",
            LevelMove::Up => "rung up",
            LevelMove::Rung(_) => "go to rung",
        };
        self.shared.add_log_data(
            "level",
            format!(
                "{words}: from {} dB to {} dB; the next play is there",
                num(from_db),
                num(level)
            ),
            Some(
                json!({"action": action, "by": by, "from_rung": from, "rung": rung,
                        "from_db": num(from_db), "level_db": num(level)}),
            ),
        );
        Ok(level)
    }

    /// One play, judged, and everything it leaves.
    fn play(&mut self) {
        self.owed = self.owed.saturating_sub(1);
        if self.interrupted() {
            return;
        }
        let phase = self.engine.as_ref().map(|e| e.state().1);
        self.view.phase = match phase {
            Some(Phase::Playing) => "playing",
            _ => "iterating",
        };
        let start = self.shared.station_frame.load(Ordering::Relaxed);
        self.view.progress = Some((
            if start == NO_FRAME { 0 } else { start },
            self.view.record_len as u64,
        ));
        self.publish();
        let drive_full = self.engine.as_ref().and_then(|e| e.record().last_drive);
        let reports_before = self.engine.as_ref().map_or(0, |e| e.reports().len());
        #[cfg(debug_assertions)]
        if let Some(f) = self.fail_station.take() {
            f.store(true, Ordering::SeqCst);
        }
        let r = self.call("a play", |e| e.play().map(|p| p.play_index));
        #[cfg(debug_assertions)]
        let r = match r {
            Some(Ok(_))
                if fault_injection::engine_error(&self.view.title, self.view.station.kind) =>
            {
                Some(Err(EngineError::Config(
                    "a fault injected by a test after the play".into(),
                )))
            }
            r => r,
        };
        self.view.progress = None;
        let Some(r) = r else {
            return;
        };
        // The play's report, when it left one (a stop or an abort that cut
        // it short leaves none), and its measured record, taken before the
        // next play replaces it.
        let last = self
            .engine
            .as_ref()
            .filter(|e| e.reports().len() > reports_before)
            .and_then(|e| e.reports().last().cloned());
        let record = self.take_play_record(last.as_ref());
        self.name_shots(
            if last.is_some() { "play" } else { "unjudged" },
            last.as_ref(),
        );
        if let Some(p) = &last {
            if r.as_ref().is_ok_and(|i| *i == p.play_index) || p.trip.is_some() {
                let nd = self.view.drives;
                let s = 10f64.powf(p.rung_db / 20.0);
                // The drive the play played: its record's, else the drive in
                // force before it (the first play's is the law's seed, made
                // inside the play, and is known then only when it passed).
                let played = drive_full
                    .or_else(|| {
                        self.engine.as_ref().and_then(|e| {
                            e.record()
                                .rung_drives
                                .into_iter()
                                .find(|r| r.play_index == p.play_index)
                                .map(|r| r.drive)
                        })
                    })
                    .filter(|d| nd > 0 && d.len() % nd == 0);
                let facts = view::PlayFacts {
                    drive_vpk: match &record {
                        Some(rec) => view::record_peaks(&rec.drives, rec.drive_ids.len(), false)
                            .into_iter()
                            .collect(),
                        None => played
                            .as_deref()
                            .map_or_else(Vec::new, |d| view::drive_peaks(d, nd, p.rung_db)),
                    },
                    limit_peak: match &record {
                        Some(rec) => view::record_peaks(&rec.limits, rec.limit_ids.len(), true)
                            .into_iter()
                            .map(Some)
                            .collect(),
                        None => vec![None; self.view.limits],
                    },
                    start_frame: (start != NO_FRAME).then_some(start),
                    frames: self.view.record_len,
                    fs_hz: self.view.fs_hz,
                    segments: self.law_segments,
                };
                let drawn = match &record {
                    Some(rec) => Some(Arc::new(rec.drives.clone())),
                    None => played.map(|d| Arc::new(d.iter().map(|v| v * s).collect())),
                };
                let kept = record.clone();
                self.data.update_figures(|f| {
                    if drawn.is_some() {
                        f.drive = drawn;
                    }
                    f.last = kept;
                    f.last_errors = Default::default();
                });
                if let Some(rec) = record {
                    self.data.add_record(p.play_index.saturating_sub(1), rec);
                }
                self.record_play(p, &facts);
            }
        }
        if let Err(e) = r {
            let held = matches!(e, EngineError::UnseenDrive(_))
                && self
                    .engine
                    .as_ref()
                    .is_some_and(|e| e.state().1 == Phase::UnseenDriveHold);
            if held {
                self.owed = 0;
                self.hold_on_unseen_drive();
                self.publish();
            } else if !self.interrupted() {
                self.end_on_error("a play", &e);
            }
            return;
        }
        if self.interrupted() {
            return;
        }
        self.publish();
    }

    /// Take the engine's play records; the one of `p`, if it left one. A
    /// record the engine dropped because it was not taken before the next
    /// play is put on the timeline.
    fn take_play_record(
        &mut self,
        p: Option<&hertzforge_mimo_twr::PlayReport>,
    ) -> Option<Arc<hertzforge_mimo_twr::PlayRecord>> {
        let e = self.engine.as_mut()?;
        let taken = e.take_play_records();
        let dropped = e.play_records_dropped();
        if let Some(words) = dropped_note(self.records_dropped, dropped) {
            self.shared.add_log_data(
                "record",
                words,
                Some(json!({"play_records_dropped": dropped,
                            "new": dropped - self.records_dropped})),
            );
            self.records_dropped = dropped;
        }
        let p = p?;
        taken
            .into_iter()
            .rev()
            .find(|r| r.play_index == p.play_index)
            .map(Arc::new)
    }

    fn end_on_error(&mut self, what: &str, e: &EngineError) {
        if self.engine.as_ref().is_some_and(|e| e.end().is_some()) {
            self.end_engine();
            return;
        }
        if let Some(en) = self.engine.as_mut() {
            let _ = guarded(|| en.abort());
        }
        self.end(
            "fault",
            e.reason().to_owned(),
            format!("The run stopped in {what}: {}", sentence(&e.to_string())),
            None,
        );
    }

    fn end_on_stop(&mut self) {
        let by = self
            .shared
            .ended_by()
            .unwrap_or_else(|| self.stopped_by.clone());
        let outcome = self.shared.stop_outcome().unwrap_or(self.stop_outcome);
        let (reason, message) = match outcome {
            "safe_stop" if by == SHUTDOWN_BY => (
                "shutdown",
                "The service was shut down; the run took its controlled stop.".to_owned(),
            ),
            "safe_stop" if by == crate::session::LIMIT_BY => (
                "instrument_limit",
                format!(
                    "{}; the run took its controlled stop.",
                    crate::session::LIMIT_WORDS
                ),
            ),
            "safe_stop" => (
                "orphan",
                format!(
                    "Nobody held control for {} s; the run took its controlled stop.",
                    num(self.plan.timeout_s.round())
                ),
            ),
            _ => ("operator", format!("Stopped by {by}.")),
        };
        if let Some(e) = self.engine.as_mut() {
            if e.end().is_none() {
                let _ = guarded(|| e.stop());
            }
        }
        self.end(outcome, reason.into(), message, None);
    }

    fn end_on_abort(&mut self) {
        let by = self
            .shared
            .ended_by()
            .unwrap_or_else(|| self.stopped_by.clone());
        if let Some(e) = self.engine.as_mut() {
            if e.end().is_none() {
                let _ = guarded(|| e.abort());
            }
        }
        self.end(
            "operator_abort",
            "operator".into(),
            format!("Aborted by {by}."),
            None,
        );
    }

    /// The engine has ended the run: say how. An operator's stop or abort the
    /// engine ended a play on is the operator's.
    fn end_engine(&mut self) {
        let Some(end) = self.engine.as_ref().and_then(|e| e.end().cloned()) else {
            return;
        };
        match end.outcome {
            Outcome::OperatorAbort => return self.end_on_abort_ended(end.trip),
            Outcome::OperatorStop => return self.end_on_stop(),
            _ => {}
        }
        if end.outcome != Outcome::Completed {
            self.shared.add_log_data(
                "trip",
                end.detail.clone(),
                Some(
                    json!({"outcome": outcome_name(end.outcome), "reason": end.reason,
                            "trip": end.trip.as_ref().map(view::trip_json)}),
                ),
            );
        }
        let message = {
            // The engine names a trip by its kind's key; the message says it
            // in words.
            let detail = match &end.trip {
                Some(t) => end
                    .detail
                    .replace(t.kind.as_str(), &t.kind.as_str().replace('_', " ")),
                None => end.detail.clone(),
            };
            let s = sentence(&detail);
            if s.is_empty() {
                outcome_name(end.outcome).replace('_', " ")
            } else {
                s
            }
        };
        self.end(
            outcome_name(end.outcome),
            end.reason.clone(),
            message,
            end.trip,
        );
    }

    fn end_on_abort_ended(&mut self, trip: Option<hertzforge_mimo_twr::Trip>) {
        let by = self
            .shared
            .ended_by()
            .unwrap_or_else(|| self.stopped_by.clone());
        self.end(
            "operator_abort",
            "operator".into(),
            format!("Aborted by {by}."),
            trip,
        );
    }

    /// Record the end: the records are written, the hardware lock is dropped,
    /// and only then is the end published.
    fn end(
        &mut self,
        outcome: &'static str,
        reason: String,
        message: String,
        trip: Option<hertzforge_mimo_twr::Trip>,
    ) {
        if self.view.state == MtState::Finished {
            return;
        }
        let phase = match outcome {
            "aborted" | "operator_abort" | "fault" => "aborted",
            _ => "stopped",
        };
        if let Some(e) = self.engine.as_mut() {
            if e.end().is_none() && !matches!(e.state().0, RunState::Configured) {
                let _ = guarded(|| e.stop());
            }
        }
        let outputs = self.let_outputs_go();
        self.ended_at = self.started.map(|t| t.elapsed().as_secs_f64());
        self.ended_station_s = self.started.map(|_| self.station_s());
        self.view.progress = None;
        self.position();
        self.view.end = Some(End {
            outcome,
            reason,
            message: message.clone(),
            trip,
            at_s: self.ended_station_s,
        });
        self.name_shots("unjudged", None);
        self.set(MtState::Finished, phase);
        let by = matches!(outcome, "operator_stop" | "operator_abort" | "safe_stop").then(|| {
            self.shared
                .ended_by()
                .unwrap_or_else(|| self.stopped_by.clone())
        });
        self.shared.add_log_data(
            "state",
            format!("ended ({outcome}): {message}"),
            Some(json!({"outcome": outcome, "by": by, "outputs": outputs,
                        "end": self.view.end.as_ref().map_or(Value::Null, End::to_json)})),
        );
        self.finish_record();
        let mut lock = self.lock.take();
        release_then_publish(&mut lock, || self.publish());
    }

    /// At the end: confirm the engine has let the station's outputs go. If it
    /// still holds them, take its emergency stop; if that does not let them
    /// go, drop the engine, which takes it. What it took: `released` (the
    /// engine's own end let them go), `emergency_stop`, or `engine_dropped`.
    fn let_outputs_go(&mut self) -> &'static str {
        let held = |e: &MimoTwrEngine| guarded(|| e.holds_outputs()).unwrap_or(true);
        if !self.engine.as_ref().is_some_and(held) {
            return "released";
        }
        if let Some(e) = self.engine.as_mut() {
            let _ = guarded(|| e.abort());
        }
        if !self.engine.as_ref().is_some_and(held) {
            return "emergency_stop";
        }
        self.engine = None;
        "engine_dropped"
    }

    // ---- the record ----------------------------------------------------------

    #[allow(clippy::too_many_arguments)]
    fn open_record(
        &mut self,
        engine: &MimoTwrEngine,
        table: &ChannelTable,
        revision: u64,
        station: &crate::shock::record::StationFacts,
        root: PathBuf,
        streams_off: Option<String>,
        law: Value,
        law_file: Option<(String, Vec<u8>)>,
    ) -> Result<(), MethodError> {
        let cfg = self.plan.cfg.clone();
        let armed_unix = now_unix();
        self.utc_offset_s = rec::utc_offset_s();
        self.run_uid = rec::run_uid(armed_unix, &self.plan.run_id);
        let er = engine.record();
        let facts = mrec::ArmFacts {
            run_id: &self.plan.run_id,
            run_uid: &self.run_uid,
            w: &cfg,
            derived: &self.plan.derived,
            table,
            revision,
            station,
            fs_hz: er.fs_hz,
            record_len: er.record_len,
            law,
            law_file,
            reference: &self.plan.reference,
            armed_unix,
            utc_offset_s: self.utc_offset_s,
            streams_off: streams_off.clone(),
        };
        let begin = mrec::begin(&facts, root);
        let shared = self.shared.clone();
        let run_id = self.plan.run_id.clone();
        let problem: ProblemFn = Box::new(move |words: String, data: Value| {
            shared.add_log_data("record", words.clone(), Some(data));
            let mut v = (*shared.view()).clone();
            if let Some(Value::Object(r)) = v.record.as_mut() {
                r.insert("problem".into(), Value::from(words));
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
        let names = mrec::Names::of(&cfg, table, er.fs_hz, er.record_len);
        let monitors = engine.monitor_references_full();
        for (name, d, arrays) in mrec::reference_results(engine.reference_full(), &monitors, &names)
        {
            record.put_result(&name, d, arrays, None);
        }
        self.outcome_tally = Some(mrec::OutcomeTally::new(&cfg));
        self.names = Some(names);
        self.prediction_written = false;
        self.shots_named = 0;
        self.rows_recorded = 0;
        self.law_calls_recorded = 0;
        self.view.record = Some(json!({"folder": record.folder().display().to_string(),
                                       "streams": streams_off.is_none(), "problem": null}));
        self.record_status = Some(record.status());
        self.record = Some(record);
        Ok(())
    }

    /// Name the streams' shots begun and not yet named: the last as `what`.
    fn name_shots(&mut self, what: &str, last: Option<&hertzforge_mimo_twr::PlayReport>) {
        let begun = self.shots.load(Ordering::Relaxed) as usize;
        let quiet = self.engine.as_ref().map_or(0, |e| e.record().quiet_frames);
        // The identification plays its probe, a check play for each step up
        // it took, then its estimate; one that did not finish has no estimate.
        let checks = self
            .engine
            .as_ref()
            .and_then(|e| e.record().identification.map(|i| i.steps.len()));
        if let Some(r) = self.record.as_ref() {
            while self.shots_named < begun {
                let k = self.shots_named;
                let label = if what == "identification" {
                    mrec::identification_shot_label(k, checks, quiet)
                } else if k + 1 == begun {
                    mrec::shot_label(what, last, quiet)
                } else {
                    mrec::shot_label("unjudged", None, quiet)
                };
                for stream in 0..2 {
                    r.label_shot(stream, k, label.clone());
                }
                self.shots_named += 1;
            }
        }
        self.shots_named = self.shots_named.max(begun);
    }

    fn identification_json(&self) -> Option<Value> {
        let e = self.engine.as_ref()?;
        let rec = e.record();
        let id = rec.identification?;
        let m = &id.model;
        let lines = m.lines().max(1);
        let nc = id.trusted_pct.len().max(1);
        let mean = |c: usize| -> f64 {
            let s = &m.coherence[c * lines..((c + 1) * lines).min(m.coherence.len())];
            s.iter().sum::<f64>() / s.len().max(1) as f64
        };
        Some(json!({
            "grid_points": id.grid_points, "grid_df_hz": num(id.grid_df_hz),
            "level_db": num(id.level_db), "level_rule": id.level_rule.as_str(),
            "passed": e.state().0 != RunState::Held
                || matches!(e.state().1, Phase::PredictionHold | Phase::UnseenDriveHold),
            "coherence_mean": (0..nc).map(|c| num(mean(c))).collect::<Vec<_>>(),
            "trusted_frac": id.trusted_pct.iter().map(|p| num(p / 100.0)).collect::<Vec<_>>(),
            "condition_max": num(m.condition.iter().copied().filter(|x| x.is_finite())
                                   .fold(f64::NAN, f64::max)),
            "lag_frames": rec.lag_frames,
        }))
    }

    fn record_identification(&self) {
        let (Some(r), Some(names), Some(e)) = (
            self.record.as_ref(),
            self.names.as_ref(),
            self.engine.as_ref(),
        ) else {
            return;
        };
        if let Some(id) = e.record().identification {
            let (controls, limits) = {
                let f = self.data.figures();
                (f.controls.clone(), f.limits.clone())
            };
            let figures = IdentFigures::of_model(&id.model, &controls, &limits, id.coherence_floor);
            self.data
                .update_figures(|f| f.identification = Some(Arc::new(figures)));
            for (name, d, arrays) in mrec::identification_results(&id, names) {
                r.put_result(&name, d, arrays, None);
            }
        }
    }

    fn record_prediction(&mut self) {
        // The display's envelope and gates follow the prediction and the
        // hold's answers.
        if let Some(e) = self.engine.as_ref() {
            let env = envelope_of(e).map(Arc::new);
            let gates: Option<Vec<f64>> = e
                .prediction()
                .map(|p| p.controls.iter().map(|c| c.gate_pct).collect());
            self.data.update_figures(|f| {
                f.envelope = env;
                if let Some(g) = gates {
                    f.gates = g;
                }
            });
        }
        // A held prediction is written once answered, with its answers (the
        // record writes a result once), or at the end as it stands.
        if self
            .engine
            .as_ref()
            .and_then(|e| e.prediction())
            .is_some_and(|p| !p.held)
        {
            self.write_prediction();
        }
    }

    fn write_prediction(&mut self) {
        if self.prediction_written {
            return;
        }
        let (Some(r), Some(e)) = (self.record.as_ref(), self.engine.as_ref()) else {
            return;
        };
        let er = e.record();
        if let Some(p) = &er.prediction {
            let (name, d, arrays) = mrec::prediction_result(p, &er.hold_answers);
            r.put_result(&name, d, arrays, None);
            self.prediction_written = true;
        }
    }

    fn record_play(&mut self, p: &hertzforge_mimo_twr::PlayReport, facts: &view::PlayFacts) {
        #[cfg(debug_assertions)]
        fault_injection::at_record_play(&self.view.title, self.view.station.kind);
        let row = view::play_row(p, &self.view.levels_db, facts);
        self.data.add_row(row.clone());
        self.view.last_play = Some(row.clone());
        self.shared.add_log_data(
            "play",
            format!(
                "play {} at {} dB: {} ({} % global rms error)",
                p.play_index,
                num(p.rung_db),
                if p.trip.is_some() {
                    "tripped"
                } else if p.verdict.passed {
                    "passed"
                } else {
                    "not passed"
                },
                num((p.verdict.global_rms_error_pct * 10.0).round() / 10.0)
            ),
            Some(json!({"play": p.play_index, "rung_db": num(p.rung_db),
                        "passed": p.verdict.passed,
                        "trip": p.trip.as_ref().map(view::trip_json),
                        "alarms": p.alarms.iter().map(view::trip_json).collect::<Vec<_>>()})),
        );
        if let Some(c) = &p.law_call {
            if let Some(miss) = &c.miss {
                self.shared.add_log_data(
                    "law",
                    format!("the law missed its call: {miss}"),
                    Some(json!({"play": p.play_index, "miss": miss,
                                "segment": c.miss_segment})),
                );
            }
        }
        let (Some(r), Some(names)) = (self.record.as_ref(), self.names.as_ref()) else {
            return;
        };
        if let Some(t) = self.outcome_tally.as_mut() {
            t.push(p, names.record_len);
        }
        let ((name, d, arrays), line) = mrec::play_result(p, &row, names, self.rows_recorded);
        r.put_result(&name, d, arrays, Some(line));
        self.rows_recorded += 1;
        if let Some(((name, d, arrays), line)) = mrec::law_call_result(p, self.law_calls_recorded) {
            r.put_result(&name, d, arrays, Some(line));
            self.law_calls_recorded += 1;
        }
    }

    /// End the record: the drives, `end.json` with the run's end and the
    /// engine's record of the run, then `complete`.
    fn finish_record(&mut self) {
        self.write_prediction();
        self.shared.detach_record();
        let Some(r) = self.record.take() else {
            return;
        };
        let er = self.engine.as_ref().map(|e| e.record());
        if let (Some(er), Some(names)) = (&er, self.names.as_ref()) {
            for (name, d, arrays) in
                mrec::drives_results(&er.rung_drives, er.last_drive.as_deref(), names)
            {
                r.put_result(&name, d, arrays, None);
            }
        }
        let mut engine_json = er
            .as_ref()
            .and_then(|e| serde_json::to_value(e).ok())
            .unwrap_or(Value::Null);
        if let Value::Object(m) = &mut engine_json {
            // The arrays are results of their own.
            m.remove("last_drive");
            if let Some(Value::Array(rs)) = m.get_mut("rung_drives") {
                for x in rs.iter_mut() {
                    if let Value::Object(x) = x {
                        x.remove("drive");
                    }
                }
            }
            if let Some(Value::Object(id)) = m.get_mut("identification") {
                id.remove("model");
            }
        }
        let mut end = Map::new();
        end.insert("run_uid".into(), Value::from(self.run_uid.as_str()));
        end.insert(
            "end".into(),
            self.view.end.as_ref().map_or(Value::Null, End::to_json),
        );
        end.insert("at_unix".into(), Value::from(now_unix()));
        let f = self.shared.station_frame.load(Ordering::Relaxed);
        end.insert(
            "station_frames".into(),
            Value::from(if f == NO_FRAME { 0 } else { f }),
        );
        end.insert(
            "summary".into(),
            json!({"plays": self.view.plays.done, "repeats": self.view.plays.repeats,
                   "elapsed_s": self.ended_at, "level_db": self.view.level_db,
                   "law_calls": self.law_calls_recorded, "law_misses": self.view.misses,
                   "shots": self.shots_named}),
        );
        end.insert("engine".into(), engine_json);
        let ended = end.get("end").cloned().unwrap_or(Value::Null);
        let by = self
            .shared
            .ended_by()
            .unwrap_or_else(|| self.stopped_by.clone());
        let fs_hz = self.names.as_ref().map(|n| n.fs_hz);
        let tally = self.outcome_tally.take();
        outcome::insert(&mut end, || {
            mrec::outcome(&ended, Some(&by), tally.as_ref(), fs_hz)
        });
        r.finish(end);
    }
}

/// Drop the hardware lock, then publish: a run started the moment the end
/// arrives finds the station free.
/// The display's figures of a run armed on `table`: its channels by kind,
/// their units and gates, the band, and the reference as conditioned.
fn figures_of(
    cfg: &WireMt,
    table: &ChannelTable,
    derived: &Value,
    engine: &MimoTwrEngine,
) -> Figures {
    use hertzforge_mimo_twr::ChannelRole as R;
    let c = &cfg.config;
    let of = |role: R| -> Vec<String> {
        c.channels
            .iter()
            .filter(|u| u.role == role)
            .map(|u| u.channel.clone())
            .collect()
    };
    let rec_ = engine.record();
    let band = |i: usize| derived["band_hz"][i].as_f64().unwrap_or(rec_.band_hz[i]);
    Figures {
        fs_hz: rec_.fs_hz,
        record_len: rec_.record_len,
        controls: of(R::Control),
        monitors: of(R::Monitor),
        limits: of(R::Limit),
        drives: of(R::Drive),
        units: table
            .channels
            .iter()
            .map(|r| (r.index.to_string(), r.units.name()))
            .collect(),
        gates: c
            .channels
            .iter()
            .filter(|u| u.role == R::Control)
            .map(|u| u.gate_pct.unwrap_or(c.tolerances.gate_pct))
            .collect(),
        band_hz: [band(0), band(1)],
        reference_full: Arc::new(engine.reference_full().to_vec()),
        identification: None,
        drive: None,
        monitor_refs: Arc::new(monitor_refs(&of(R::Monitor), engine)),
        envelope: None,
        limit_bounds: c
            .channels
            .iter()
            .filter(|u| u.role == R::Limit)
            .map(|u| {
                u.limit.unwrap_or(hertzforge_mimo_twr::LimitBound {
                    peak: None,
                    running_rms: None,
                    rms_window_s: 0.1,
                })
            })
            .collect(),
        input_slots: rec::input_rows(table)
            .iter()
            .enumerate()
            .map(|(k, r)| (r.index.to_string(), k))
            .collect(),
        last: None,
        section: [rec_.section_start, rec_.section_len],
        last_errors: Default::default(),
    }
}

/// Each monitor's reference at full level, in `monitors`' order; empty for
/// a monitor given none.
pub fn monitor_refs(monitors: &[String], engine: &MimoTwrEngine) -> Vec<Vec<f64>> {
    let given = engine.monitor_references_full();
    monitors
        .iter()
        .map(|m| {
            given
                .iter()
                .find(|(id, _)| *id == m.as_str())
                .map_or_else(Vec::new, |(_, r)| r.to_vec())
        })
        .collect()
}

/// The envelope each control is watched by, at full level, taken from the
/// engine (the one its watch is given, so the figure never shows a band the
/// watch does not use): about the control's reference, or its reachable
/// reference when it is judged against that; the bands a fraction of the
/// engine's peak; a widened control's bands grown at each frame by the
/// engine's widening. `None` before the prediction.
pub fn envelope_of(engine: &MimoTwrEngine) -> Option<super::subscribe::EnvelopeFigures> {
    let controls = engine.envelope()?;
    let t = &engine.record().config.tolerances;
    let mut e = super::subscribe::EnvelopeFigures {
        alarm_frac: t.envelope_alarm_frac,
        abort_frac: t.envelope_abort_frac,
        ..Default::default()
    };
    for c in controls {
        e.target_full.extend_from_slice(&c.target);
        e.peak_full.push(c.peak);
        e.widening_full.push(c.widening);
        e.basis.push(c.basis.as_str());
    }
    Some(e)
}

/// The timeline's words when the engine's count of dropped play records has
/// risen from `seen` to `now`.
pub fn dropped_note(seen: u64, now: u64) -> Option<String> {
    (now > seen).then(|| {
        let n = now - seen;
        format!(
            "{n} play record{} dropped before it was taken; its inputs and drives are in the \
             streams",
            if n == 1 { " was" } else { "s were" }
        )
    })
}

fn release_then_publish(
    lock: &mut Option<hertzforge_station::lock::LockGuard>,
    publish: impl FnOnce(),
) {
    *lock = None;
    publish();
}

#[cfg(test)]
mod tests {
    use super::*;

    /// An answer to the unseen drive's hold the engine refuses: a choice
    /// not offered is `choice_not_offered`, the engine not so held is
    /// `wrong_state` with the engine's state, never the other's reason.
    #[test]
    fn mimo_twr_a_hold_answer_out_of_state_is_refused_wrong_state_not_choice_not_offered() {
        use hertzforge_mimo_twr::{EngineError, Phase};
        let c = UnseenHoldChoice::ReplayLast;
        let e = hold_answer_refusal(EngineError::Hold("replay_last is not offered".into()), c);
        assert_eq!(e.reason, Some("choice_not_offered"), "{}", e.message);
        let detail = e.detail.as_deref().cloned().unwrap_or_default();
        assert_eq!(detail["choice"], "replay_last");
        let e = hold_answer_refusal(
            EngineError::WrongState(RunState::Running, Phase::Iterating),
            c,
        );
        assert_eq!(e.reason, Some("wrong_state"), "{}", e.message);
        let detail = e.detail.as_deref().cloned().unwrap_or_default();
        assert_eq!(
            (
                &detail["choice"],
                &detail["engine"]["state"],
                &detail["engine"]["phase"]
            ),
            (
                &json!("replay_last"),
                &json!("running"),
                &json!("iterating")
            ),
            "{detail}"
        );
    }

    /// The hardware guards (a ceiling on every drive, the unseen drive's stops)
    /// bind every station that is not the simulator: NI, the DT9837A and LAN-XI,
    /// emulated or physical. The simulator takes a drive with no ceiling.
    ///
    /// RED-MUTATION: guard only `StationPlan::Ni` (the rule before the DT9837A
    /// was added) and the DT9837A plan arms with no ceiling on its drive.
    #[test]
    fn mimo_twr_every_hardware_station_needs_a_ceiling_on_every_drive() {
        use crate::mimo_twr::law_check::{config, reference, structure};
        let spec = hertzforge_mimo_twr_laws::check::MimoTwrCheckCase::LimitChannel.spec();
        let s = structure(&spec).unwrap();
        let r = reference(&spec, s);
        let c = config(&spec, s, &r, "matrix", 1.0);
        assert!(c.channels.iter().any(
            |ch| ch.role == hertzforge_mimo_twr::ChannelRole::Drive && ch.ceiling_vpk.is_none()
        ));
        let fs_hz = c.fs_hz;
        let plans = [
            StationPlan::Ni {
                devices: vec!["Dev1".into()],
                inputs: vec![],
                outputs: vec![],
                fs_hz,
            },
            StationPlan::Dt9837 {
                device: "DT0".into(),
                inputs: vec![],
                outputs: vec![],
                fs_hz,
                acknowledged: true,
            },
            StationPlan::Lanxi {
                addresses: vec!["192.168.1.20".into()],
                sync: Default::default(),
                inputs: vec![],
                outputs: vec![],
                fs_hz,
                acknowledged: true,
            },
        ];
        for plan in &plans {
            let e = hardware_station_guards(plan, &c).expect_err("no ceiling on a drive");
            assert_eq!(e.reason, Some("ceiling_missing"), "{plan:?}: {}", e.message);
        }
        assert!(hardware_station_guards(&StationPlan::sim(fs_hz), &c).is_ok());
    }

    /// A station class found at arm other than the one the law gate read
    /// refuses the arm by name, saying both; the same class arms.
    #[test]
    fn mimo_twr_a_station_class_changed_between_the_law_gate_and_arm_refuses_the_arm() {
        use StationClass as C;
        let all = [
            C::HertzforgeSim,
            C::NiSimulated,
            C::NiReal,
            C::Dt9837Emulated,
            C::Dt9837Real,
            C::LanxiEmulated,
            C::LanxiReal,
        ];
        for gate in all {
            for armed in all {
                let r = same_station_class(gate, armed);
                if gate == armed {
                    assert!(r.is_ok(), "{gate:?} at both");
                    continue;
                }
                let e = r.unwrap_err();
                assert_eq!(e.reason, Some("station_changed"), "{gate:?} then {armed:?}");
                let detail = e.detail.as_deref().cloned().unwrap_or_default();
                for (key, c) in [("gated", gate), ("armed", armed)] {
                    let name = crate::station::class_name(c);
                    assert_eq!(detail[key], name, "{gate:?} then {armed:?}: {detail}");
                    assert!(e.message.contains(name), "{}", e.message);
                }
            }
        }
    }

    #[test]
    fn mimo_twr_the_lock_is_free_when_the_end_is_published() {
        let dir = std::env::temp_dir().join(format!("hf_mimo_twr_lock_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let mut lock =
            Some(hertzforge_station::lock::acquire(&dir, "127.0.0.1:0", "station").unwrap());
        let mut free_at_publish = None;
        release_then_publish(&mut lock, || {
            free_at_publish =
                Some(hertzforge_station::lock::acquire(&dir, "127.0.0.1:0", "other").is_ok());
        });
        assert_eq!(free_at_publish, Some(true));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn mimo_twr_a_dropped_play_record_is_put_on_the_timeline_once() {
        assert_eq!(dropped_note(0, 0), None);
        assert_eq!(dropped_note(2, 2), None);
        assert_eq!(
            dropped_note(0, 1).as_deref(),
            Some("1 play record was dropped before it was taken; its inputs and drives are in the streams")
        );
        assert!(dropped_note(1, 3)
            .unwrap()
            .starts_with("2 play records were dropped"));
    }
}
