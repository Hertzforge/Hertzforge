//! One configured Model Finder run: its view, its arm, and its own thread, which owns
//! the engine ([`hertzforge_model_finder::ModelFinder`]), the station and the record.
//!
//! The thread steps the engine one frame at a time and looks at its requests between
//! steps. A stop reaches a drive that is playing through the engine's ramp and an abort
//! through the station's own signal ([`Interruptible`]), so neither waits for a step.
//! The station's wrapper takes the drives to zero when it is dropped, so a thread that
//! ends any way at all leaves nothing playing.

use super::caller::{Over, Stored};
use super::ceiling::{self, For, Given, InForce};
use super::config::{protections_json, Overrides, Protection, Ready, WireFinder};
use super::records::{self, StartFacts};
use super::view::{self, Facts, Spectra};
use super::Cleared;
use crate::mimo::adapter::{hardware_law_gate, RunStation};
use crate::mimo::holds::{channels_of, Holds, FINDER};
use crate::mimo::model::{by_age, left_open, station_of};
use crate::protocol::{num, ErrorCode, MethodError};
use crate::pulse::rails::{guarded, now_unix, Shared};
use crate::random::backend::{self, Interruptible};
use crate::random::record as rrec;
use crate::record::tap::{self, Recording};
use crate::record::{folder_gone, LawFile, ProblemFn, RecordOptions, RecordStatus, RunRecord};
use crate::server::note_methods::append_to_folder;
use crate::station::{self, NiScanner, Selection};
use crate::stored_model::Signed;
use hertzforge_article_model::header::{
    GateBasis, Gates, Run as SourceRun, Software, Source, Time,
};
use hertzforge_article_model::holds::{Answer, Held};
use hertzforge_article_model::ledger::{
    Action, ActionKind, CheckKind, Checked, Entry, SetupState, Verdict,
};
use hertzforge_channel_table::ChannelTable;
use hertzforge_model_finder::{
    refusal, words, BurstOutcome, BurstRefusal, Decided, Ending, FinderError, FinderState, Hold,
    ModelFinder, Prediction, Refusal, Stated, StoppedAt, Trip,
};
use hertzforge_module_abi::StationClass;
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_random_laws::{CatalogEntry, MimoLawFactory};
use hertzforge_station::lock::{LockError, LockGuard};
use hertzforge_station::{BackendKind, StationBackend, StationSpec};
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicU8, Ordering};
use std::sync::{mpsc, Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

/// The outcome of a stop that was asked for.
pub const OPERATOR_STOP: &str = "operator_stop";
/// The hold before anything is driven, for one that a run before this left open.
pub const EARLIER_HOLD: &str = "earlier_hold";
/// How often a waiting thread looks at its requests.
const POLL: Duration = Duration::from_millis(20);
/// The most often the state goes out while nothing in it but the exposure changes.
const TICK: Duration = Duration::from_millis(250);
/// How long a call waits for the run's thread. A step is one frame's work.
const CALL_WAIT: Duration = Duration::from_secs(60);

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    match m.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    }
}

pub fn refuse(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message.into())
}

pub fn wrong_state(verb: &str, state: &str) -> MethodError {
    refuse(
        "wrong_state",
        format!("model_finder.{verb} does not apply while the run is {state}."),
    )
}

/// What the state shows: the whole `model_finder.status` object.
#[derive(Debug, Clone, PartialEq)]
pub struct FinderView {
    pub state: &'static str,
    pub json: Value,
}

impl FinderView {
    pub fn is_live(&self) -> bool {
        !matches!(self.state, "configured" | "finished")
    }

    fn set(&mut self, state: &'static str) {
        self.state = state;
        self.json["state"] = Value::from(state);
    }
}

/// `model_finder.status`.
pub fn state_json(v: Option<&FinderView>) -> Value {
    match v {
        None => json!({"run_id": null, "state": "none"}),
        Some(v) => v.json.clone(),
    }
}

/// What a person does at a hold.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Release {
    Continue,
    EndClimb,
}

impl Release {
    pub fn name(self) -> &'static str {
        match self {
            Release::Continue => "continue",
            Release::EndClimb => "end_climb",
        }
    }
}

type Reply = mpsc::Sender<Result<(), MethodError>>;

enum Cmd {
    Start {
        by: String,
        reply: Reply,
    },
    Release {
        /// The hold it was given for, by its number.
        hold: u64,
        action: Release,
        reason: String,
        by: Signed,
        reply: Reply,
    },
}

/// A stop or an abort asked for, and by whom.
#[derive(Debug, Clone, PartialEq)]
struct EndRequest {
    outcome: &'static str,
    by: String,
}

/// What an arm needs from the service.
pub struct ArmContext {
    /// The gate's word that the station may be driven.
    pub cleared: Cleared,
    /// The selected station's class, as the ceiling's rule sees it.
    pub class: StationClass,
    pub selection: Selection,
    pub scanner: Arc<dyn NiScanner>,
    /// The service's own address, by which the lock names it.
    pub bind: String,
    pub table: ChannelTable,
    /// The plant the simulator holds, if any.
    pub plant: Option<Arc<crate::sim_plant::PlantFile>>,
    /// The service's own data root, which has its register of holds and the hardware lock.
    pub data_root: PathBuf,
    pub records_root: PathBuf,
    pub revision: u64,
    pub devices: Vec<hertzforge_hal::DiscoveredDevice>,
    pub record: RecordOptions,
    pub sim_speed: f64,
    /// The factory of a law that is not built in, its record and its file.
    pub factory: Option<Arc<dyn MimoLawFactory>>,
    pub law: Option<(Value, Option<LawFile>)>,
    /// The catalog's entry for that law.
    pub law_entry: Option<CatalogEntry>,
    pub by: String,
}

impl ArmContext {
    /// How fast the run is paced, against the wall clock; 0 where the station has a clock of
    /// its own.
    fn pace(&self) -> f64 {
        match self.selection {
            Selection::Sim => self.sim_speed,
            _ => 0.0,
        }
    }
}

/// The service's handle on one configured run.
pub struct FinderRun {
    pub id: String,
    pub shared: Arc<Shared<FinderView>>,
    pub wire: WireFinder,
    pub ready: Ready,
    pub overrides: Overrides,
    /// The configuration's check, with its plan.
    pub check: Value,
    pub facts: Facts,
    /// The table it was configured on.
    pub table: ChannelTable,
    spectra: Mutex<Spectra>,
    signal: Arc<AtomicU8>,
    ramp: Mutex<Option<Arc<DriveRamp>>>,
    cmds: Mutex<Option<mpsc::Sender<Cmd>>>,
    /// Held by the start or release being answered, so the next one sees what it did.
    answering: Mutex<()>,
    request: Mutex<Option<EndRequest>>,
    /// The hold the run waits at, as the state names it, and why.
    hold: Mutex<Option<(&'static str, String)>>,
    /// The holds the run has come to so far: the number of the one it waits at, or of the last.
    holds: AtomicU64,
    over: Mutex<Option<Over>>,
    /// The engine of a run whose survey may be taken again.
    kept: Mutex<Option<Kept>>,
    /// A run that is over is being surveyed again.
    surveying: AtomicBool,
    publishing: Arc<Mutex<()>>,
    /// Response limits a configuration before this one had, and who took each out.
    pub limits_out: Vec<(u32, String)>,
    /// The ceiling a person typed for this run, as it stands.
    typed: Mutex<Option<InForce>>,
    /// Put around the simulator as the run opens it, so that a test can act on what the
    /// run reads and watch what it drives.
    #[cfg(test)]
    pub(super) around: Mutex<Option<Around>>,
    /// Called as the run's ending begins.
    #[cfg(test)]
    pub(super) ending: Mutex<Option<fn()>>,
}

#[cfg(test)]
pub(super) type Around =
    Box<dyn FnOnce(Box<dyn hertzforge_hal::Backend>) -> Box<dyn hertzforge_hal::Backend> + Send>;

/// What a run is configured from.
pub struct Configured {
    pub wire: WireFinder,
    pub ready: Ready,
    pub overrides: Overrides,
    pub check: Value,
    pub table: ChannelTable,
    pub source: &'static str,
    pub class: &'static str,
    /// The station needs a ceiling a person typed for the article.
    pub needs_ceiling: bool,
}

/// `ceiling` of the state.
fn ceiling_json(r: &Ready, o: &Overrides) -> Value {
    json!({"percent": num(100.0 * r.finder.ceiling_share),
           "changed": o.ceiling.as_ref().map(|(_, c)| c.to_json())})
}

/// The view a configured run starts from.
pub fn configured_view(run_id: &str, c: &Configured) -> FinderView {
    let mut ceiling = ceiling_json(&c.ready, &c.overrides);
    if c.needs_ceiling {
        ceiling["needed"] = Value::from(true);
    }
    if let Some(t) = &c.overrides.typed {
        ceiling["typed"] = InForce::new(t.clone()).json();
    }
    let facts = Facts::of(&c.ready, &c.table);
    let mut v = json!({
        "run_id": run_id, "title": c.wire.title, "source": c.source, "station_class": c.class,
        "state": "configured", "part": null, "plan": c.check["plan"],
        "identity": {"design": c.wire.stated.design, "unit": c.wire.stated.unit},
        "ceiling": ceiling,
        "protections": protections_json(&c.overrides),
        "hold": null, "released": [], "model": null, "model_problem": null, "record": null, "end": null,
    });
    merge(&mut v, view::unmeasured_json(&facts));
    FinderView {
        state: "configured",
        json: v,
    }
}

fn merge(v: &mut Value, more: Map<String, Value>) {
    if let Some(o) = v.as_object_mut() {
        o.extend(more);
    }
}

/// What the log says as a part begins.
fn part_words(part: &Value) -> Option<&'static str> {
    Some(match part.as_str()? {
        "noise" => "noise floor",
        "opening_survey_1" => "first opening survey",
        "opening_survey_2" => "second opening survey",
        "climb" => "the climb",
        "closing_survey" => "closing survey",
        _ => return None,
    })
}

impl FinderRun {
    pub fn new(id: String, shared: Arc<Shared<FinderView>>, c: Configured) -> FinderRun {
        let typed = c.overrides.typed.clone().map(InForce::new);
        FinderRun {
            facts: Facts::of(&c.ready, &c.table),
            id,
            shared,
            wire: c.wire,
            ready: c.ready,
            overrides: c.overrides,
            check: c.check,
            table: c.table,
            spectra: Mutex::new(Spectra::default()),
            signal: Arc::new(AtomicU8::new(backend::NONE)),
            ramp: Mutex::new(None),
            cmds: Mutex::new(None),
            answering: Mutex::new(()),
            request: Mutex::new(None),
            hold: Mutex::new(None),
            holds: AtomicU64::new(0),
            over: Mutex::new(None),
            kept: Mutex::new(None),
            surveying: AtomicBool::new(false),
            publishing: Arc::new(Mutex::new(())),
            limits_out: Vec::new(),
            typed: Mutex::new(typed),
            #[cfg(test)]
            around: Mutex::new(None),
            #[cfg(test)]
            ending: Mutex::new(None),
        }
    }

    /// How the run ended, once its record is closed.
    pub(super) fn over(&self) -> Option<Over> {
        lock(&self.over).clone()
    }

    /// The hold the run waits at now.
    pub(super) fn held_at(&self) -> Option<(&'static str, String)> {
        lock(&self.hold).clone()
    }

    pub fn view(&self) -> Arc<FinderView> {
        self.shared.view()
    }

    /// Publish `v`. A run that has finished stays finished unless it is surveyed again, and one that was asked to
    /// end shows it from then on, whichever thread is the last to publish.
    fn publish(&self, mut v: FinderView) {
        let _one = lock(&self.publishing);
        let now = self.view();
        if now.state == "finished" && !self.surveying.load(Ordering::SeqCst) {
            return;
        }
        if v.is_live() && self.requested().is_some() {
            v.set("stopping");
        }
        self.put_ceiling(&mut v);
        // One the record's writer has told of since `v` was read.
        let told = &now.json["record"]["problem"];
        let record = &v.json["record"];
        if told.is_string() && record.is_object() && record["problem"].is_null() {
            v.json["record"]["problem"] = told.clone();
        }
        if *now != v {
            self.shared.publish(&self.id, v);
        }
    }

    /// The typed ceiling as it stands now, into the state.
    fn put_ceiling(&self, v: &mut FinderView) {
        if let Some(t) = lock(&self.typed).as_ref() {
            v.json["ceiling"]["typed"] = t.json();
        }
    }

    /// Whether `class` may play this run, by the ceiling typed for it: `table` is the channel
    /// table as it is now.
    pub fn ceiling_rule(
        &self,
        class: StationClass,
        table: &ChannelTable,
    ) -> Result<(), MethodError> {
        let now = For::of(&self.wire, table);
        ceiling::rule(class, self.overrides.typed.as_ref(), &now)
    }

    /// The ceiling typed again while the run is on. A lower one holds from the next frame and
    /// waits for nothing. None raises it.
    pub fn type_ceiling(&self, given: Given) -> Result<(), MethodError> {
        if self.requested().is_some() {
            return Err(refuse("ending", "The run is ending."));
        }
        let by = given.by.to_string();
        let under = {
            let mut typed = lock(&self.typed);
            let Some(t) = typed.as_mut() else {
                return Err(wrong_state("set_ceiling", self.view().state));
            };
            let from = t.percent();
            if given.percent > from {
                return Err(refuse(
                    "ceiling_raise",
                    format!(
                        "The ceiling is {from} percent, and it is not raised once the run is \
                         armed. Press Stop, set up a new run and type the higher ceiling there. \
                         It can be lowered at any time."
                    ),
                ));
            }
            let Some(engine) = t.engine.clone() else {
                return Err(wrong_state("set_ceiling", self.view().state));
            };
            let cfg = &self.ready.finder;
            let survey = cfg.ceiling_db() - cfg.survey.below_ceiling_db;
            // The surveys cannot be played any lower, so the run stops. Its drives ramp down,
            // and the engine is held to this one once they are at zero.
            let under = 20.0 * (given.percent / 100.0).log10() < survey;
            if !under {
                engine.lower(given.percent / 100.0);
            }
            self.log_ceiling(&given);
            t.given.push(given);
            under
        };
        if under {
            self.shared.add_log(
                "note",
                "the new ceiling is under the level a survey is played at, so the run stops",
            );
            self.end(OPERATOR_STOP, &by);
        }
        self.publish((*self.view()).clone());
        Ok(())
    }

    fn log_ceiling(&self, g: &Given) {
        self.shared.add_log_data(
            "operator",
            format!(
                "ceiling lowered to {} percent by {}: {}",
                g.percent, g.by, g.reason
            ),
            Some(
                json!({"action": "set_ceiling", "ceiling_percent": g.percent, "by": g.by.name,
                       "seat": g.by.seat, "reason": g.reason}),
            ),
        );
    }

    pub fn mark_starting(&self) {
        let mut v = (*self.view()).clone();
        v.set("starting");
        self.publish(v);
    }

    fn requested(&self) -> Option<EndRequest> {
        lock(&self.request).clone()
    }

    /// Ask for the run's end: a stop ramps the drives down, an abort takes them to zero
    /// at once, and an abort overrides a stop under way.
    pub fn end(&self, outcome: &'static str, by: &str) {
        let abort = outcome == "aborted";
        {
            let mut r = lock(&self.request);
            if r.as_ref().is_some_and(|r| !abort || r.outcome == "aborted") {
                return;
            }
            *r = Some(EndRequest {
                outcome,
                by: by.to_owned(),
            });
        }
        self.shared.add_log_data(
            "operator",
            format!("{} asked by {by}", if abort { "abort" } else { "stop" }),
            Some(json!({"action": if abort { "abort" } else { "stop" }, "by": by})),
        );
        if abort {
            self.signal.store(backend::ABORT, Ordering::SeqCst);
        } else if let Some(r) = lock(&self.ramp).as_ref() {
            r.request_stop();
        }
        self.publish((*self.view()).clone());
    }

    /// Hand the run's thread a command that applies only in `state`. The state is looked at
    /// again here: a second start or release sent beside the first one would else wait unread
    /// while the climb goes on, and answer the next hold.
    fn call(
        &self,
        verb: &str,
        state: &str,
        make: impl FnOnce(Reply) -> Cmd,
    ) -> Result<(), MethodError> {
        let _alone = lock(&self.answering);
        if self.requested().is_some() {
            return Err(refuse("ending", "The run is ending."));
        }
        let now = self.view();
        if now.is_live() && now.state != state {
            return Err(wrong_state(verb, now.state));
        }
        let (tx, rx) = mpsc::channel();
        let sent = lock(&self.cmds)
            .as_ref()
            .is_some_and(|c| c.send(make(tx)).is_ok());
        if !sent {
            return Err(refuse("ending", "The run is ending."));
        }
        match rx.recv_timeout(CALL_WAIT) {
            Ok(r) => r,
            // The thread ended the run in place of answering.
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                Err(refuse("ending", "The run is ending."))
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {
                Err(MethodError::internal("the run did not answer in time"))
            }
        }
    }

    pub fn start(&self, by: String) -> Result<(), MethodError> {
        self.call("start", "armed", |reply| Cmd::Start { by, reply })
    }

    pub fn release(&self, action: Release, reason: String, by: Signed) -> Result<(), MethodError> {
        // Read before the state is: a hold that comes after it is not the one a person saw.
        let hold = self.holds.load(Ordering::SeqCst);
        self.call("release", "held", |reply| Cmd::Release {
            hold,
            action,
            reason,
            by,
            reply,
        })
    }

    /// The number of the hold the run waits at, or of the last.
    #[cfg(test)]
    pub(super) fn hold_number(&self) -> u64 {
        self.holds.load(Ordering::SeqCst)
    }

    /// Queue a release for the hold of this number and wait for no answer: what is left of a
    /// call that gave up.
    #[cfg(test)]
    pub(super) fn left_in_the_queue(&self, hold: u64, reason: &str, by: Signed) {
        let sent = lock(&self.cmds).as_ref().unwrap().send(Cmd::Release {
            hold,
            action: Release::Continue,
            reason: reason.into(),
            by,
            reply: mpsc::channel().0,
        });
        sent.unwrap();
    }

    /// `model_finder.frf` at two channels, by their places.
    pub fn frf(&self, gauge: usize, drive: usize) -> Option<Value> {
        let s = lock(&self.spectra);
        (!s.levels.is_empty()).then(|| view::frf_json(&self.facts, &s, gauge, drive))
    }

    /// `model_finder.frf_matrix`: of every level, or of those numbered in `only`. The
    /// error is a number no level has.
    pub fn frf_matrix(&self, only: Option<&[u64]>) -> Option<Result<Value, u64>> {
        let s = lock(&self.spectra);
        let n = s.levels.len();
        let levels: Result<Vec<usize>, u64> = match only {
            None => Ok((0..n).collect()),
            Some(l) => l
                .iter()
                .map(|k| usize::try_from(*k).ok().filter(|k| *k < n).ok_or(*k))
                .collect(),
        };
        (n > 0).then(|| levels.map(|l| view::frf_matrix_json(&self.facts, &s, &l)))
    }

    /// `model_finder.burst` for burst `n` (from 1).
    pub fn burst(&self, n: u64, gauge: usize) -> Option<Value> {
        let s = lock(&self.spectra);
        let k = usize::try_from(n).ok()?.checked_sub(1)?;
        (k < s.bursts.len()).then(|| view::burst_spectra_json(&self.facts, &s, k, gauge))
    }

    /// `model_finder.live` for the gauge at place `gauge`.
    pub fn live(&self, gauge: usize) -> Value {
        view::live_json(&self.facts, &lock(&self.spectra), gauge)
    }

    // ---- the arm ----------------------------------------------------------------------

    /// Open the station and the record on the run's own thread and wait until it is
    /// armed. A refusal leaves the run configured as it was.
    pub fn arm(self: &Arc<Self>, ctx: ArmContext) -> Result<(), MethodError> {
        let (tx, rx) = mpsc::channel();
        let (reply, answer) = mpsc::channel();
        *lock(&self.cmds) = Some(tx);
        let run = self.clone();
        let spawned = std::thread::Builder::new()
            .name(format!("model-finder {}", self.id))
            .spawn(move || run.thread(ctx, rx, reply));
        let r = match spawned {
            Err(e) => Err(MethodError::internal(format!(
                "the run's thread could not start: {e}"
            ))),
            Ok(_) => answer
                .recv()
                .unwrap_or_else(|_| Err(MethodError::internal("the run failed while arming"))),
        };
        if let Err(e) = &r {
            *lock(&self.cmds) = None;
            *lock(&self.ramp) = None;
            // A stop asked while arming met no run to end.
            *lock(&self.request) = None;
            self.signal.store(backend::NONE, Ordering::SeqCst);
            self.shared.add_log_data(
                "state",
                format!("arm refused: {}", e.message),
                Some(json!({"event": "refused", "reason": e.reason})),
            );
            let mut v = (*self.view()).clone();
            v.set("configured");
            v.json["record"] = Value::Null;
            self.publish(v);
        }
        r
    }

    fn thread(self: Arc<Self>, ctx: ArmContext, cmds: mpsc::Receiver<Cmd>, reply: Reply) {
        let mut live = match guarded(|| self.open(ctx)) {
            Ok(Ok(live)) => live,
            Ok(Err(e)) => {
                let _ = reply.send(Err(e));
                return;
            }
            Err(why) => {
                let _ = reply.send(Err(MethodError::internal(format!(
                    "the run failed while arming: {why}"
                ))));
                return;
            }
        };
        let mut v = (*self.view()).clone();
        v.set("armed");
        v.json["record"] = live.record_json();
        self.publish(v);
        let _ = reply.send(Ok(()));
        let end = match guarded(|| self.drive(&mut live, &cmds)) {
            Ok(end) => end,
            Err(why) => End::new("failed", format!("The run failed: {why}."), true),
        };
        *lock(&self.cmds) = None;
        drop(cmds);
        let asked = end.clone();
        if let Err(why) = guarded(|| self.finish(live, end)) {
            self.broke_down(asked, &why);
        }
    }

    /// The end of a run whose ending itself broke down: the engine and the station went
    /// with it, and the state says so instead of staying where it was.
    fn broke_down(&self, mut end: End, why: &str) {
        lock(&self.spectra).live = None;
        let mut v = (*self.view()).clone();
        if v.state == "finished" {
            return;
        }
        end.message = format!(
            "{} Its ending broke down ({why}), so its record is not complete.",
            end.message
        );
        end.outcome = "failed";
        end.at_unix = now_unix();
        end.part = v.json["part"].clone();
        let problem = "The run's ending broke down, so no model was stored.";
        self.shared.add_log(
            "outcome",
            format!("ended ({}): {}", end.outcome, end.message),
        );
        self.shared.detach_record();
        v.set("finished");
        for key in ["part", "next", "hold", "model"] {
            v.json[key] = Value::Null;
        }
        v.json["model_problem"] = problem.into();
        v.json["end"] = end.to_json();
        self.publish(v);
        *lock(&self.over) = Some(Over {
            outcome: end.outcome,
            reason: end.reason,
            message: end.message,
            by: end.by,
            model: Err(problem.into()),
            closing: None,
            coming_back: false,
        });
    }

    /// The selected station, built for this run: the simulator with what it plays, or the
    /// hardware as every other test builds it, with the lock that keeps other programs off it.
    fn station(&self, ctx: &ArmContext) -> Result<Station, MethodError> {
        let fs = self.ready.loop_cfg.fs_hz;
        #[cfg_attr(not(debug_assertions), allow(unused_mut))]
        let (mut built, spec) = match &ctx.selection {
            Selection::Sim => {
                let sim = super::sim_station(ctx.plant.as_deref(), fs, &ctx.table)?;
                let spec = StationSpec {
                    sim,
                    ..StationSpec::default()
                };
                let built = hertzforge_station::try_build_station_backend(BackendKind::Sim, &spec);
                (built.map_err(station::build_refusal)?, Some(spec))
            }
            hardware => {
                let plan = station::hardware_plan(hardware, &ctx.table, fs)?;
                (station::build(&plan, &*ctx.scanner)?, None)
            }
        };
        // What was built is what the gate passed.
        if built.station != ctx.cleared.class() {
            return Err(refuse(
                "arm_refused",
                "The station is not the one that was selected. Scan for it and select it again.",
            ));
        }
        let hardware = match built.station.is_hardware() {
            false => None,
            true => Some(hold_hardware(ctx, &built.provenance.station_label)?),
        };
        #[cfg(debug_assertions)]
        {
            let title = &self.wire.title;
            built.backend = super::fault_injection::station(title, built.station, built.backend);
        }
        #[cfg(test)]
        if let Some(around) = lock(&self.around).take() {
            built.backend = around(built.backend);
        }
        Ok(Station {
            built,
            spec,
            hardware,
        })
    }

    /// The channels of the station `on` that the run uses, named as a start of any other test
    /// on them names them, so each meets the other's holds.
    pub(super) fn channels(&self, on: &Selection, table: &ChannelTable) -> Vec<String> {
        let setup = self.wire.first();
        let used = (setup.controls.iter().map(|c| c.channel))
            .chain(setup.limits.iter().map(|l| l.channel))
            .chain(setup.drives.iter().map(|d| d.channel));
        channels_of(on.kind(), on.devices(), used, table)
    }

    /// The station, the engine and the record, armed. Nothing is driven.
    fn open(&self, ctx: ArmContext) -> Result<Live, MethodError> {
        let fs = self.ready.loop_cfg.fs_hz;
        let arm_refused = |m: String| refuse("arm_refused", m);
        // A hold this run raises has to have a place.
        let channels = self.channels(&ctx.selection, &ctx.table);
        let on_setup = Holds::on(&ctx.data_root, channels.clone());
        on_setup.gate(&[])?;
        if let Some((id, _)) = &self.wire.law {
            hardware_law_gate(ctx.selection.kind(), id, ctx.law_entry.as_ref())?;
        }
        // As the service saw the station, before anything is opened, and as it was built.
        self.ceiling_rule(ctx.class, &ctx.table)?;
        self.ceiling_rule(ctx.cleared.class(), &ctx.table)?;
        let speed = ctx.pace();
        let Station {
            hardware,
            built,
            spec,
        } = self.station(&ctx)?;
        self.ceiling_rule(built.station, &ctx.table)?;
        let table = ctx.table;
        let station = built.backend;
        let caps = station.caps();
        let streams_off = if !self.wire.first().record.streams {
            Some("switched off in the setup".to_owned())
        } else {
            match hertzforge_capture::free_space_bytes_for(&ctx.records_root) {
                Ok(free) if free < ctx.record.free_space_floor_bytes => Some(format!(
                    "the disk had {} MB free, under the {} MB kept free",
                    free / 1_000_000,
                    ctx.record.free_space_floor_bytes / 1_000_000
                )),
                _ => None,
            }
        };
        let buffers = match streams_off {
            None => rrec::tap_buffers(fs, ctx.record.stream_buffer_s),
            Some(_) => 1,
        };
        let tap = |n: usize| tap::pair(n, rrec::TAP_BLOCK_FRAMES, buffers);
        let (inputs_tap, inputs_link) = tap(rrec::input_rows(&table).len());
        let (drives_tap, drives_link) = tap(rrec::drive_rows(&table).len());
        self.shared.station_frame.store(0, Ordering::SeqCst);
        let recorded = Recording::in_step(
            station,
            inputs_tap,
            drives_tap,
            self.shared.station_frame.clone(),
        );
        // The pace is kept here between steps, not by the station: a run waits at a hold.
        let backend = RunStation::wrap(
            Interruptible::wrap(recorded, self.signal.clone()),
            None,
            None,
        );
        let mut finder = ModelFinder::new(
            self.ready.finder.clone(),
            table.clone(),
            self.ready.loop_cfg.clone(),
            backend,
            built.station,
        )
        .map_err(|e| arm_refused(format!("The run could not be built: {e}.")))?;
        if let Some(f) = ctx.factory {
            finder = finder.with_law_factory(f);
        }
        finder
            .start()
            .map_err(|e| arm_refused(format!("The station refused to arm: {e}.")))?;
        *lock(&self.ramp) = finder.drive_ramp();
        if let Some(t) = lock(&self.typed).as_mut() {
            t.engine = finder.typed_ceiling();
        }

        // The record, before any sample is driven: refused here, the arm is refused and
        // the station is released with the engine.
        let started_unix = now_unix();
        let utc_offset_s = rrec::utc_offset_s();
        let run_uid = rrec::run_uid(started_unix, &self.id);
        let begin = records::begin(
            StartFacts {
                run_id: &self.id,
                run_uid: &run_uid,
                wire: &self.wire,
                check: &self.check,
                ceiling: self.view().json["ceiling"].clone(),
                protections: protections_json(&self.overrides),
                table: &table,
                revision: ctx.revision,
                class: built.station,
                sim: (spec.as_ref()).map_or(Value::Null, |s| station::sim_identity(&s.sim)),
                provenance: &built.provenance,
                devices: &ctx.devices,
                caps: &caps,
                started_unix,
                utc_offset_s,
                streams_off: streams_off.clone(),
                law: ctx.law,
            },
            ctx.records_root,
            (inputs_link, drives_link),
        );
        let station = station_of(&begin.manifest["station"])
            .map_err(|e| arm_refused(format!("The station cannot be named in a model: {e}.")))?;
        let build = begin.manifest["build"].clone();
        let shared = self.shared.clone();
        let (publishing, id) = (self.publishing.clone(), self.id.clone());
        // The record is closed after the state says finished, and that can fail too.
        let problem: ProblemFn = Box::new(move |words: String, data: Value| {
            shared.add_log_data("record", words.clone(), Some(data));
            let _one = lock(&publishing);
            let mut v = (*shared.view()).clone();
            if v.json["record"].is_object() {
                v.json["record"]["problem"] = words.into();
                shared.publish(&id, v);
            }
        });
        let record = RunRecord::open(begin, &ctx.record, problem).map_err(|e| {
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
        if let Some((words, facts)) = ctx.record.seat_entry() {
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
        let limit = &finder.full_level_limit()
            [self.facts.band.0 * self.facts.watched..self.facts.band.1 * self.facts.watched];
        let (name, d, arrays, line) = records::limit_result(&self.facts, limit);
        record.put_result(&name, d, arrays, line);
        lock(&self.spectra).limit = limit.to_vec();
        self.shared.add_log_data(
            "operator",
            format!("armed by {}", ctx.by),
            Some(json!({"action": "arm", "by": ctx.by})),
        );
        let folder = record.folder().to_path_buf();
        let word = |k: &str| build[k].as_str().map(str::to_owned);
        let stated = Stated {
            design: self.wire.stated.design.clone(),
            unit: self.wire.stated.unit.clone(),
            station,
            declared: self.wire.stated.declared.clone(),
            source: match station::source_of(built.station) {
                "SIM" => Source::Sim,
                _ => Source::Hardware,
            },
            measured: Time {
                unix: started_unix,
                utc_offset_s,
            },
            run: Some(SourceRun {
                run_uid: run_uid.clone(),
                test: FINDER.into(),
                folder: folder.file_name().map(|n| n.to_string_lossy().into_owned()),
            }),
            software: Software {
                version: word("version").unwrap_or_default(),
                commit: word("commit").filter(|c| !c.is_empty()),
                dirty: build["dirty"].as_bool(),
            },
            parent_model: None,
            simulated_structure: spec.map(|s| station::structure_name(&s.sim.plant)),
            typed: None,
        };
        Ok(Live {
            finder,
            status: record.status(),
            record,
            streams: streams_off.is_none(),
            lost: None,
            on_setup,
            left_open: false,
            broken_off: None,
            entered: None,
            told: false,
            origin: Origin {
                holds: Holds::of_finder(&ctx.data_root, &run_uid, channels),
                folder,
                run_uid,
                stated,
            },
            speed,
            bursts: Vec::new(),
            released: Vec::new(),
            notes: 0,
            sent: Instant::now(),
            seen: None,
            part: String::new(),
            started: None,
            hardware,
        })
    }

    // ---- the run --------------------------------------------------------------------------

    /// Run to an end. The drives are at zero when it returns, or go there as the engine
    /// is dropped.
    fn drive(&self, live: &mut Live, cmds: &mpsc::Receiver<Cmd>) -> End {
        // Armed: nothing is driven until the start.
        loop {
            if let Some(r) = self.requested() {
                return self.asked_end(live, &r);
            }
            if self.record_lost(live) {
                return lost_end();
            }
            match cmds.recv_timeout(POLL) {
                Ok(Cmd::Start { by, reply }) => {
                    // It may have been armed for long: a hold has to have a place now.
                    if let Err(e) = live.on_setup.gate(&[]) {
                        let _ = reply.send(Err(e));
                        continue;
                    }
                    self.shared.add_log_data(
                        "operator",
                        format!("started by {by}"),
                        Some(json!({"action": "start", "by": by})),
                    );
                    live.started = Some((Instant::now(), now_unix()));
                    self.tell(live, "running", true);
                    let _ = reply.send(Ok(()));
                    break;
                }
                Ok(Cmd::Release { reply, .. }) => {
                    let _ = reply.send(Err(wrong_state("release", "armed")));
                }
                Err(mpsc::RecvTimeoutError::Timeout) => {}
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    return End::new("failed", "The service dropped the run.", true)
                }
            }
        }
        if let Some(end) = self.held_before(live, cmds) {
            return end;
        }
        loop {
            let lost = self.record_lost(live);
            if let FinderState::Held(hold) = live.finder.state().clone() {
                if lost {
                    return lost_end();
                }
                match self.held(live, &hold, cmds) {
                    Some(end) => return end,
                    None => continue,
                }
            }
            // An abort outside a step: the signal has the station; end the run.
            if let Some(r) = self.requested().filter(|r| r.outcome == "aborted") {
                return self.asked_end(live, &r);
            }
            if lost {
                // The drives come down as at a stop, and the step that meets it ends the run.
                if let Some(ramp) = live.finder.drive_ramp() {
                    ramp.request_stop();
                }
            }
            let (began, frame) = (Instant::now(), self.frame());
            let stepped = live.finder.step(now_unix()).map(|_| ());
            // Before anything that can end the run is looked at.
            self.enter_hold(live);
            self.keep(live);
            if let Err(e) = stepped {
                live.finder.abort("the run could not go on");
                return match self.requested() {
                    Some(r) if r.outcome == "aborted" => aborted_end(&r),
                    _ => failed_end(&e),
                };
            }
            match live.finder.state() {
                FinderState::Done(ending) => {
                    let ending = ending.clone();
                    return self.done(live, &ending);
                }
                FinderState::Aborted(trip) => {
                    return self.trip_end(trip);
                }
                FinderState::Held(_) => {}
                _ => {
                    self.tell(live, "running", false);
                    self.pace(live.speed, began, frame);
                }
            }
        }
    }

    fn frame(&self) -> u64 {
        self.shared.station_frame.load(Ordering::Relaxed)
    }

    /// Wait until the frames a step played would have been over, watching for a request.
    fn pace(&self, speed: f64, began: Instant, from: u64) {
        if speed <= 0.0 {
            return;
        }
        let played = self.frame().saturating_sub(from) as f64 / self.ready.loop_cfg.fs_hz;
        let until = began + Duration::from_secs_f64((played / speed).min(60.0));
        while self.requested().is_none() {
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return;
            }
            std::thread::sleep(left.min(POLL));
        }
    }

    /// Wait for a person when a run before this one left a hold open on these channels, or
    /// the register cannot say. Nothing has been driven.
    fn held_before(&self, live: &mut Live, cmds: &mpsc::Receiver<Cmd>) -> Option<End> {
        let met = live.on_setup.met(None);
        let left = left_open(&by_age(met.open), met.problem.as_deref());
        if left.is_empty() {
            return None;
        }
        let reasons = left
            .iter()
            .map(|(_, words)| super::config::sentence(words))
            .collect();
        let message = "An earlier run on these channels was held and no person has acknowledged \
                       it. Nothing is driven until a person releases this run.";
        let actions = [Release::Continue];
        let words = (EARLIER_HOLD, message.to_owned(), reasons);
        self.wait_held(live, words, "noise", &actions, cmds)
    }

    /// Wait at `hold` for a person. `None`: go on.
    fn held(&self, live: &mut Live, hold: &Hold, cmds: &mpsc::Receiver<Cmd>) -> Option<End> {
        let words = view::hold_words(&self.facts, hold);
        let part = live.finder.decided().map_or("climb", |d| part_at(&d.at));
        let mut actions = vec![Release::Continue];
        // Ending the climb needs a climb to end and a model to store.
        if live.finder.opening().len() == 2 && live.finder.ending().is_none() {
            actions.push(Release::EndClimb);
        }
        // It is in the register by now: a run can end before a person is waited for.
        self.enter_hold(live);
        self.wait_held(live, words, part, &actions, cmds)
    }

    /// Put the hold the engine has decided on in the service's register, once, whatever else
    /// has become of the run or of its record.
    fn enter_hold(&self, live: &mut Live) {
        let Some(d) = live.finder.decided().cloned() else {
            return;
        };
        if live.entered.as_ref() == Some(&d) {
            return;
        }
        self.raise(&live.origin, &d);
        live.entered = Some(d);
        live.left_open = true;
    }

    fn raise(&self, of: &Origin, d: &Decided) {
        let held = self.to_register(of, d);
        if let Err(why) = of.holds.raise(held) {
            self.shared.add_log(
                "note",
                format!("the hold is not in the service's register of holds yet: {why}"),
            );
        }
    }

    /// What is said of a hold that was entered on `of` when nobody waited at it.
    fn hold_said(&self, d: &Decided) -> String {
        let (_, message, reasons) = view::hold_words(&self.facts, &d.hold);
        let first = message.split(". ").next().unwrap_or(&message);
        let first = first.trim_end_matches('.');
        format!("A hold was raised: {first}. {}", reasons.join(" "))
    }

    /// A hold as the service's register keeps it, for every start on its channels to meet.
    fn to_register(&self, of: &Origin, d: &Decided) -> Held {
        let hold = &d.hold;
        let part = part_at(&d.at);
        let (_, message, reasons) = &view::hold_words(&self.facts, hold);
        let first = message.split(". ").next().unwrap_or(message);
        let why = std::iter::once(first).chain(reasons.iter().map(String::as_str));
        let why: Vec<&str> = why.map(|w| w.trim_end_matches('.')).collect();
        let mut note = why.join(". ");
        if let Some(c) = note.get(..1).map(str::to_lowercase) {
            note.replace_range(..1, &c);
        }
        Held {
            model: String::new(),
            folder: of.folder.display().to_string(),
            seq: None,
            channels: of.holds.channels.clone(),
            open: true,
            entry: Entry {
                seq: 0,
                time: Time {
                    unix: now_unix(),
                    utc_offset_s: of.stated.measured.utc_offset_s,
                },
                kind: match part {
                    "opening_survey_1" | "opening_survey_2" => CheckKind::OpeningRepeat,
                    "closing_survey" => CheckKind::Closing,
                    _ => CheckKind::BeforeTest,
                },
                source: of.stated.source,
                run: SourceRun {
                    run_uid: of.run_uid.clone(),
                    test: FINDER.into(),
                    folder: None,
                },
                checked: Checked {
                    unit_serial: of.stated.unit.as_ref().map(|u| u.serial.clone()),
                    setup_sha256: String::new(),
                },
                declared_by: None,
                setup: SetupState::Same,
                drive_rms_v: None,
                drive_peak_v: None,
                gauge_peaks: None,
                overall_db: None,
                time_at_level_s: None,
                reading: None,
                gates: Gates {
                    current_below: 0.0,
                    changed_above: 0.0,
                    basis: GateBasis::Floor,
                },
                verdict: match hold {
                    Hold::Abrupt(_) | Hold::NotRepeatable | Hold::FarOver(_) => Verdict::Changed,
                    Hold::GaugeFell(_) | Hold::Overloaded(_) => Verdict::NotJudgedSetup,
                    Hold::NotJudged(_)
                    | Hold::NotReached { .. }
                    | Hold::SurveyOverLimit(_)
                    | Hold::BurstOverLimit(_) => Verdict::NotJudgedBurst,
                },
                sorting: Vec::new(),
                extent: None,
                worst_band_noise: None,
                action: Action {
                    kind: ActionKind::StoppedForPerson,
                    child_model: None,
                    person: None,
                    note: Some(note),
                },
            },
        }
    }

    /// Tell of a hold and wait there. It stays open for the next run unless it is released.
    fn wait_held(
        &self,
        live: &mut Live,
        (what, message, reasons): HoldWords,
        part: &'static str,
        actions: &[Release],
        cmds: &mpsc::Receiver<Cmd>,
    ) -> Option<End> {
        self.shared.add_log_data(
            "hold",
            format!("held: {message} {}", reasons.join(" ")),
            Some(json!({"hold": what, "reasons": reasons, "part": part})),
        );
        live.seen = None;
        self.holds.fetch_add(1, Ordering::SeqCst);
        let hold_json = json!({"what": what, "message": message, "reasons": reasons, "part": part,
                               "since_unix": num(now_unix()),
                               "actions": actions.iter().map(|a| a.name()).collect::<Vec<_>>()});
        lock(&self.spectra).live = None;
        let mut v = self.read(live, "held", None);
        v.json["part"] = Value::from(part);
        v.json["hold"] = hold_json;
        self.publish(v);
        let why = format!("{message} {}", reasons.join(" "));
        *lock(&self.hold) = Some((what, why.trim_end().to_owned()));
        live.left_open = true;
        live.told = true;
        let end = self.wait_at(live, what, actions, cmds);
        live.left_open = end.is_some();
        if end.is_none() {
            (live.entered, live.told) = (None, false);
        }
        *lock(&self.hold) = None;
        end
    }

    fn wait_at(
        &self,
        live: &mut Live,
        what: &'static str,
        actions: &[Release],
        cmds: &mpsc::Receiver<Cmd>,
    ) -> Option<End> {
        loop {
            if let Some(r) = self.requested() {
                return Some(self.asked_end(live, &r));
            }
            match cmds.recv_timeout(POLL) {
                Ok(Cmd::Start { reply, .. }) => {
                    let _ = reply.send(Err(wrong_state("start", "held")));
                }
                // One that its caller gave up waiting for is still in the queue, and may be
                // read at a later hold, which nobody has looked at.
                Ok(Cmd::Release {
                    hold, by, reply, ..
                }) if hold != self.holds.load(Ordering::SeqCst) => {
                    self.shared.add_log(
                        "note",
                        format!(
                            "a release by {by} was given for an earlier hold and is not taken \
                             for this one"
                        ),
                    );
                    let _ = reply.send(Err(refuse(
                        "wrong_state",
                        "The hold this release was given for is over.",
                    )));
                }
                Ok(Cmd::Release {
                    action,
                    reason,
                    by,
                    reply,
                    ..
                }) => {
                    if !actions.contains(&action) {
                        let _ = reply.send(Err(refuse(
                            "wrong_state",
                            "The climb cannot be ended here: it needs both opening surveys and \
                             a climb still under way.",
                        )));
                        continue;
                    }
                    // A person's word counts once the service has it, and closes every hold
                    // on these channels.
                    let earlier = what == EARLIER_HOLD;
                    let answer = Answer {
                        by: by.to_string(),
                        reason: reason.trim().to_owned(),
                        unix: now_unix(),
                        folder: live.origin.folder.display().to_string(),
                        run_uid: live.origin.run_uid.clone(),
                    };
                    let of = if earlier {
                        &live.on_setup
                    } else {
                        &live.origin.holds
                    };
                    let before = match of.close(Vec::new(), answer) {
                        Ok(before) => before,
                        Err(e) => {
                            let _ = reply.send(Err(e));
                            continue;
                        }
                    };
                    let climbing =
                        !matches!(what, "not_repeatable" | "survey_over_limit" | EARLIER_HOLD);
                    let held = live.finder.bursts().last().filter(|_| climbing);
                    let asked_db = held.map(|b| view::rounded(b.asked_db));
                    // The model keeps who let the climb go on, and why.
                    let noted = format!("{} (by {by})", reason.trim().trim_end_matches('.'));
                    let done = match action {
                        // The engine has not begun.
                        _ if earlier => Ok(()),
                        Release::Continue => live.finder.continue_with(&noted),
                        Release::EndClimb => live.finder.end_climb_because(&noted),
                    };
                    if let Err(e) = done {
                        if let Err(why) = Holds::put_back(&before) {
                            self.shared
                                .add_log("note", format!("the hold waits: {why}"));
                        }
                        let _ = reply.send(Err(MethodError::internal(e.to_string())));
                        continue;
                    }
                    self.shared.add_log_data(
                        "operator",
                        format!("released by {by} ({}): {reason}", action.name()),
                        Some(
                            json!({"action": "release", "release": action.name(), "hold": what,
                                    "reason": reason, "by": by.name, "seat": by.seat}),
                        ),
                    );
                    live.released
                        .push(json!({"hold": what, "asked_db": asked_db,
                                              "action": action.name(), "reason": reason, "by": by.name,
                                              "seat": by.seat, "at_unix": num(by.at_unix)}));
                    // What the engine noted of it is said already.
                    live.notes = live.finder.notes().len();
                    self.tell(live, "running", true);
                    let _ = reply.send(Ok(()));
                    return None;
                }
                Err(mpsc::RecvTimeoutError::Timeout) => {
                    if self.record_lost(live) {
                        return Some(lost_end());
                    }
                }
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    return Some(End::new("failed", "The service dropped the run.", true))
                }
            }
        }
    }

    /// Whether the record is no longer whole; the first look that sees it is logged.
    fn record_lost(&self, live: &mut Live) -> bool {
        if live.lost.is_none() {
            live.lost = live.look();
            if let Some(why) = &live.lost {
                let words = format!("the run ends because its record is incomplete: {why}");
                self.shared.add_log_data(
                    "record",
                    words,
                    Some(json!({"reason": RECORD_INCOMPLETE})),
                );
            }
        }
        live.lost.is_some()
    }

    /// The end of a run that a trip ended, whoever asked for an end as well. An abort asked
    /// for reaches the engine as a trip of its station; a protection of the engine's own is
    /// never one.
    pub(super) fn trip_end(&self, trip: &Trip) -> End {
        let own = matches!(
            trip,
            Trip::Kinematic { .. } | Trip::DriveRms { .. } | Trip::OverCeiling { .. }
        );
        if let Trip::Station(all) = trip {
            let asked = all.contains(hertzforge_hal::RUN_ABORT_SIGNAL_REFUSAL);
            let words = match self.requested().filter(|_| asked) {
                Some(r) => format!(
                    "the station stopped on the abort that {} asked for: {all}",
                    r.by
                ),
                None => format!("the station's fault: {all}"),
            };
            self.shared.add_log("note", words);
        }
        match self.requested() {
            Some(r) if r.outcome == "aborted" && !own => aborted_end(&r),
            _ => End::new("tripped", trip_words(trip), true),
        }
    }

    /// Who or what ended what was playing: its name, the person, and words after "It was".
    fn broken_off_by(&self, live: &Live) -> (&'static str, Option<String>, String) {
        let own = matches!(
            live.finder.state(),
            FinderState::Aborted(
                Trip::Kinematic { .. } | Trip::DriveRms { .. } | Trip::OverCeiling { .. }
            )
        );
        match self.requested() {
            _ if own => (
                "protection",
                None,
                "ended by a protection of the run".into(),
            ),
            Some(r) if r.outcome == "aborted" => {
                ("abort", Some(r.by.clone()), format!("aborted by {}", r.by))
            }
            _ if live.lost.is_some() => {
                let words = "stopped because the run's record is incomplete";
                ("record", None, words.into())
            }
            Some(r) => ("stop", Some(r.by.clone()), format!("stopped by {}", r.by)),
            None => ("fault", None, "ended by a fault".into()),
        }
    }

    /// The end a person or the service asked for.
    fn asked_end(&self, live: &mut Live, r: &EndRequest) -> End {
        if r.outcome == "aborted" {
            live.finder.abort("abort asked");
            self.enter_hold(live);
            self.keep(live);
            return aborted_end(r);
        }
        // Armed or held, with the drives at zero.
        if !live.finder.idle() {
            if let Some(ramp) = live.finder.drive_ramp() {
                ramp.request_stop();
            }
            let stepped = live.finder.step(now_unix()).map(|_| ());
            self.enter_hold(live);
            self.keep(live);
            if let FinderState::Aborted(trip) = live.finder.state() {
                return self.trip_end(trip);
            }
            if let Err(e) = stepped {
                return failed_end(&e);
            }
        }
        stopped_end(r, "the drives were at zero")
    }

    /// The end of a run the engine ended by itself.
    fn done(&self, live: &Live, ending: &Ending) -> End {
        let at_ceiling = || {
            match view::highest_db(&live.finder, &self.facts) {
                // Less than the tenth it is written to is at the ceiling.
                Some(db) if db < -0.05 => format!(
                    "The climb ended with the level {}, the highest that was measured.",
                    view::under_ceiling(db)
                ),
                Some(_) => "Every level was measured.".to_owned(),
                None => "No level was reached; the model holds the survey alone.".to_owned(),
            }
        };
        let climb = |outcome, reason, message: String| {
            let mut end = End::new(outcome, message, false);
            end.reason = Some(reason);
            end
        };
        // The person who released the hold that ended the climb.
        let released = |mut end: End, by: &dyn Fn(&Value) -> bool| {
            let last = live.released.iter().find(|r| by(r));
            end.by = last.and_then(|r| r["by"].as_str()).map(str::to_owned);
            end
        };
        match ending {
            Ending::Completed => End::new("completed", at_ceiling(), false),
            Ending::NotReached { .. } => climb("completed", "not_reached", at_ceiling()),
            Ending::Budget { .. } => climb(
                "budget",
                "exposure_budget",
                "The next level would have passed the exposure budget, so the climb ended.".into(),
            ),
            Ending::MostBursts { bursts, .. } => climb(
                "budget",
                "most_bursts",
                format!(
                    "The climb had played {}, the most a run may play, and ended before its \
                     next level.",
                    words::count(*bursts, "burst")
                ),
            ),
            Ending::Refused(why) => {
                let mut end = End::new(
                    "refused_level",
                    format!(
                        "The next level was refused before it was played: {}",
                        refusal::words(why)
                    ),
                    false,
                );
                end.reason = why.first().map(burst_refusal_name);
                end
            }
            Ending::FarOver(_) => released(
                climb(
                    "climb_ended",
                    "far_over",
                    "A burst read far over a response limit, so no higher level was played.".into(),
                ),
                &|r| r["hold"] == "far_over",
            ),
            Ending::GaugeFell(g) => {
                let name = if g.limited {
                    "limit_gauge"
                } else {
                    "control_gauge"
                };
                let words = format!("{} No higher level was played.", view::fell_words(g));
                released(climb("climb_ended", name, words), &|r| r["hold"] == name)
            }
            Ending::EndedAtHold => released(
                climb(
                    "climb_ended",
                    "ended_at_hold",
                    "The climb was ended at a hold.".into(),
                ),
                &|r| r["action"] == Release::EndClimb.name(),
            ),
            Ending::CeilingLowered => climb(
                "climb_ended",
                "ceiling_lowered",
                "A person lowered the ceiling, and no level over it was played.".into(),
            ),
            Ending::Stopped => match self.requested() {
                Some(r) if r.outcome == "aborted" => aborted_end(&r),
                Some(r) => stopped_end(&r, "the drives were ramped down"),
                None if live.lost.is_some() => lost_end(),
                None => End::new(
                    "failed",
                    "The run was stopped and nobody asked for it.",
                    true,
                ),
            },
            Ending::Failed(e) => failed_end(e),
        }
    }

    // ---- what is told and kept -------------------------------------------------------------

    /// Take what the engine has finished since the last look: its bursts, its levels'
    /// spectra and its notes, into the state, the record and the log.
    fn keep(&self, live: &mut Live) {
        if let Some(t) = lock(&self.typed).as_mut() {
            let share = 100.0 * self.ready.finder.ceiling_share;
            let highest = live.finder.highest_played();
            t.highest_percent = highest.map(|db| share * 10f64.powf(db / 20.0));
        }
        let (m, f) = (&live.finder, &self.facts);
        let hands = view::hands(m.bursts());
        while live.bursts.len() < m.bursts().len() {
            let k = live.bursts.len();
            let mut line = view::burst_json(m, f, k, hands[k].0);
            let ended = matches!(
                m.state(),
                FinderState::Aborted(_) | FinderState::Done(Ending::Stopped)
            );
            let off = matches!(
                m.bursts()[k].outcome,
                BurstOutcome::Stopped | BurstOutcome::Cut { .. }
            );
            if ended && off && m.bursts()[k].level.is_none() {
                live.broken_off = Some(k);
            }
            if m.bursts()[k].outcome == BurstOutcome::Stopped {
                line["outcome"]["message"] = Value::from(format!(
                    "It was {} after {:.1} s, before its level was measured. The level is not in \
                     the model.",
                    self.broken_off_by(live).2,
                    m.bursts()[k].time_s
                ));
            }
            let spectra = view::burst_spectra(m, f, k, hands[k].0);
            let (name, d, arrays, record) = records::burst_result(f, &line, &spectra);
            live.record.put_result(&name, d, arrays, record);
            lock(&self.spectra).bursts.push(spectra);
            let verdict = line["verdict"]["label"].as_str();
            self.shared.add_log_data(
                "burst",
                format!(
                    "burst {} {}: {}{}",
                    k + 1,
                    view::under_ceiling(m.bursts()[k].asked_db),
                    line["outcome"]["message"].as_str().unwrap_or(""),
                    verdict.map_or(String::new(), |v| format!(" {v}.")),
                ),
                Some(json!({"burst": k + 1, "outcome": line["outcome"]["what"],
                            "verdict": line["verdict"]["what"]})),
            );
            live.bursts.push(line);
        }
        let kept = lock(&self.spectra).levels.len();
        for k in kept..m.levels().len() {
            let s = view::level_spectra(m, f, k);
            lock(&self.spectra).levels.push(s);
        }
        for part in ["opening_survey_2", "closing_survey"] {
            let mut s = lock(&self.spectra);
            if s.surveys.iter().all(|(p, _)| *p != part) {
                s.surveys
                    .extend(view::survey_spectra(m, f, part).map(|x| (part, x)));
            }
        }
        for words in m.notes().iter().skip(live.notes) {
            self.shared.add_log("note", words.clone());
        }
        live.notes = m.notes().len();
    }

    /// The burst or the survey the end of the run broke off; null when it broke off none.
    fn left_out(&self, live: &Live) -> Value {
        let (ended_by, by, how) = self.broken_off_by(live);
        let (m, f) = (&live.finder, &self.facts);
        let (what, part, burst, asked_db, time_s, highest) = match (live.broken_off, m.broken_off())
        {
            (Some(k), _) => {
                let b = &m.bursts()[k];
                let what = format!("the burst {}", view::under_ceiling(b.asked_db));
                let line = &live.bursts[k];
                let (asked, highest) = (line["asked_db"].clone(), line["highest"].clone());
                (what, "climb", Some(k + 1), asked, b.time_s, highest)
            }
            (None, Some((state, time_s))) => {
                let (which, part) = match state {
                    FinderState::ClosingSurvey => ("closing", "closing_survey"),
                    FinderState::OpeningSurvey(2) => ("second opening", "opening_survey_2"),
                    _ => ("first opening", "opening_survey_1"),
                };
                let what = format!("the {which} survey");
                (what, part, None, Value::Null, time_s, Value::Null)
            }
            (None, None) => return Value::Null,
        };
        let mut message = format!("{LEFT_OUT}{what}. It was {how} after {time_s:.1} s of drive.");
        if let Some(b) = live.broken_off.and_then(|k| m.bursts()[k].highest) {
            message = format!("{message} {}", view::highest_words(f, &b));
        }
        json!({"part": part, "burst": burst, "asked_db": asked_db, "time_s": num(time_s),
               "highest": highest, "ended_by": ended_by, "by": by, "message": message})
    }

    fn read(&self, live: &Live, state: &'static str, next: Option<&Prediction>) -> FinderView {
        let over = state == "finished";
        let mut v = (*self.view()).clone();
        merge(
            &mut v.json,
            view::measured_json(&live.finder, &self.facts, &live.bursts, over),
        );
        v.json["part"] = match live.finder.state() {
            _ if over => Value::Null,
            FinderState::Noise => Value::from("noise"),
            FinderState::OpeningSurvey(n) => Value::from(view::survey_part(*n)),
            FinderState::Climb => Value::from("climb"),
            FinderState::ClosingSurvey => Value::from("closing_survey"),
            _ => Value::Null,
        };
        v.json["next"] = next.map_or(Value::Null, |p| view::prediction_json(&self.facts, p));
        let (elapsed, unix) = live.started.map_or((0.0, None), |(at, unix)| {
            (at.elapsed().as_secs_f64(), Some(unix))
        });
        v.json["clock"]["elapsed_s"] = num(elapsed);
        v.json["clock"]["started_unix"] = unix.map_or(Value::Null, num);
        v.json["hold"] = Value::Null;
        v.json["released"] = live.released.clone().into();
        v.json["record"] = live.record_json();
        v.set(state);
        self.put_ceiling(&mut v);
        v
    }

    /// Publish the state when a part or a burst ended, `now`, or once a [`TICK`].
    fn tell(&self, live: &mut Live, state: &'static str, now: bool) {
        let m = &live.finder;
        let mark = (
            m.state().clone(),
            m.bursts().len(),
            m.opening().len(),
            m.levels().len(),
        );
        let changed = live.seen.as_ref() != Some(&mark);
        if !(now || changed || live.sent.elapsed() >= TICK) {
            return;
        }
        live.seen = Some(mark);
        live.sent = Instant::now();
        // A burst that cannot be worked out ends the run at its own step, by name.
        let next = live.finder.next_burst().ok().flatten();
        let mut v = self.read(live, state, next.as_ref());
        if changed && next.is_some() {
            // The levels to come, from the model as it is now.
            let coming = live.finder.outlook().unwrap_or_default();
            view::predict_rows(&mut v.json["plan"], &self.facts, &coming);
        }
        let part = v.json["part"].clone();
        let part_now = match live.finder.state() {
            FinderState::Noise => "noise",
            FinderState::OpeningSurvey(n) => view::survey_part(*n),
            FinderState::ClosingSurvey => "closing_survey",
            _ => "climb",
        };
        lock(&self.spectra).live =
            view::live_spectra(&live.finder, &self.facts, part_now, next.as_ref());
        if let Some((name, words)) = part.as_str().zip(part_words(&part)) {
            if live.part != name {
                live.part = name.to_owned();
                self.shared
                    .add_log_data("part", words, Some(json!({"part": name})));
            }
        }
        self.publish(v);
    }

    /// Store the model, close the record and publish the end.
    fn finish(&self, mut live: Live, mut end: End) {
        self.enter_hold(&mut live);
        #[cfg(test)]
        if let Some(act) = lock(&self.ending).take() {
            act();
        }
        if !live.finder.idle() {
            // The record is finished whatever the station does.
            if let Err(why) = guarded(|| live.finder.abort("the run ended")) {
                end.message = format!("{} The stop broke down: {why}.", end.message);
                end.outcome = "failed";
            }
        }
        // The abort may have met a cut.
        self.enter_hold(&mut live);
        self.keep(&mut live);
        end.left_out = self.left_out(&live);
        if let Some(words) = end.left_out["message"].as_str() {
            live.finder.note(words);
            self.keep(&mut live);
        }
        end.stopped_at = live.finder.stopped_at();
        end.part = self.view().json["part"].clone();
        if let Some(d) = live
            .entered
            .as_ref()
            .filter(|_| live.left_open && !live.told)
        {
            let said = self.hold_said(d);
            let what = view::hold_words(&self.facts, &d.hold).0;
            self.shared.add_log_data(
                "hold",
                format!("held as the run ended: {said}"),
                Some(json!({"hold": what, "part": part_at(&d.at)})),
            );
            end.message = format!("{} {said}", end.message);
        }
        if live.left_open {
            end.message = format!("{} {STAYS_OPEN}", end.message);
        }
        if let Some((part, time_s)) = live.finder.broken_off() {
            let which = match part {
                FinderState::ClosingSurvey => "closing",
                FinderState::OpeningSurvey(2) => "second opening",
                _ => "first opening",
            };
            end.message = format!(
                "{} The {which} survey was not finished: it had driven for {time_s:.1} s. It is \
                 not in the model.",
                end.message
            );
        }
        let recorded = !live.origin.holds.waits();
        if live.left_open && !recorded {
            end.message = format!("{} {NOT_KEPT}", end.message);
        }
        if live.left_open {
            let (what, part) = match &live.entered {
                Some(d) => (view::hold_words(&self.facts, &d.hold).0, part_at(&d.at)),
                None => (EARLIER_HOLD, "noise"),
            };
            end.hold = json!({"what": what, "part": part, "recorded": recorded});
        }
        self.settle_ceiling();
        // The drives are at zero: the folder may be looked at from here.
        if live.lost.is_none()
            && matches!(live.origin.folder.join("run.json").try_exists(), Ok(false))
        {
            live.lost = Some(folder_gone(&live.origin.folder));
        }
        self.record_lost(&mut live);
        if let Some(why) = &live.lost {
            let cut = why.trim_end_matches('.');
            end.message = format!("{} The run's record is incomplete: {cut}.", end.message);
            end.reason.get_or_insert(RECORD_INCOMPLETE);
            // The climb may be whole, and what was measured in it is not kept.
            if matches!(
                end.outcome,
                "completed" | "budget" | "refused_level" | "climb_ended"
            ) {
                end.outcome = "failed";
                end.reason = Some(RECORD_INCOMPLETE);
            }
        }
        lock(&self.spectra).live = None;
        let mut v = self.read(&live, "finished", None);
        let (model, problem) = match guarded(|| self.store(&live, &end)) {
            Ok(Ok(m)) => (m, Value::Null),
            Ok(Err(why)) => (Value::Null, Value::from(why)),
            Err(why) => (
                Value::Null,
                Value::from(format!("The model was not stored: {why}.")),
            ),
        };
        if let Some(why) = problem.as_str() {
            self.shared
                .add_log("model", format!("no model was stored: {why}"));
        } else {
            self.shared.add_log_data(
                "model",
                format!(
                    "model stored: {}",
                    model["content_hash"].as_str().unwrap_or("")
                ),
                Some(json!({"content_hash": model["content_hash"], "folder": model["folder"]})),
            );
        }
        let stored = match &problem {
            Value::String(why) => Err(why.clone()),
            _ => Ok(Stored {
                folder: live.origin.folder.join("model"),
                content_hash: model["content_hash"].as_str().unwrap_or_default().into(),
            }),
        };
        let closing = live.finder.closing();
        let over = Over {
            outcome: end.outcome,
            reason: end.reason,
            message: end.message.clone(),
            by: end.by.clone(),
            model: stored,
            closing: closing.map(|c| c.last().1.verdict),
            coming_back: closing.is_some_and(|c| c.coming_back),
        };
        v.json["model"] = model;
        v.json["model_problem"] = problem;
        end.at_unix = now_unix();
        v.json["end"] = end.to_json();
        let (name, d, arrays, line) = records::outcome_result(&v.json);
        live.record.put_result(&name, d, arrays, line);
        self.shared.add_log_data(
            "outcome",
            format!("ended ({}): {}", end.outcome, end.message),
            Some(
                json!({"outcome": end.outcome, "emergency_stop": end.emergency_stop, "by": end.by}),
            ),
        );
        self.shared.detach_record();
        let map = records::end_map(&live.origin.run_uid, &v.json, Some(self.frame()));
        // The station goes first: it is stopped and the taps are closed.
        let Live {
            // First, so that it is let go of last on every way out of here.
            hardware,
            mut finder,
            record,
            status,
            origin,
            lost,
            ..
        } = live;
        let stopped = guarded(|| finder.release_station());
        if let Err(why) = &stopped {
            let words = format!("{} The station's stop broke down: {why}.", end.message);
            self.shared.add_log("note", words.clone());
            v.json["end"]["message"] = Value::from(words);
        }
        // A survey taken again is added to the record, so there has to be a whole one.
        if stopped.is_ok() && lost.is_none() && finder.may_survey_again() {
            *lock(&self.kept) = Some(Kept {
                finder,
                status,
                origin,
                again: Vec::new(),
            });
        } else {
            if let Some(closing) = v.json["closing"].as_object_mut() {
                closing.insert("may_survey_again".into(), Value::from(false));
            }
            let _ = guarded(|| drop(finder));
        }
        drop(hardware);
        record.finish_whole(map, lost.as_deref());
        self.publish(v);
        *lock(&self.over) = Some(over);
    }

    // ---- a survey after the run ------------------------------------------------------------

    /// Whether the survey may be taken again, as the state says it.
    pub fn may_survey_again(&self) -> bool {
        self.view().json["closing"]["may_survey_again"] == true
    }

    /// The run is about to be surveyed again: a stop from here on is for the survey.
    pub fn mark_again(&self) {
        *lock(&self.request) = None;
        self.signal.store(backend::NONE, Ordering::SeqCst);
        self.surveying.store(true, Ordering::SeqCst);
        self.mark_starting();
    }

    /// Take the survey once more, on a thread of its own, and wait until it has begun. A
    /// refusal leaves the run finished as it was.
    pub fn survey_again(self: &Arc<Self>, ctx: ArmContext, by: Signed) -> Result<(), MethodError> {
        let (reply, answer) = mpsc::channel();
        let run = self.clone();
        let spawned = std::thread::Builder::new()
            .name(format!("model-finder {} again", self.id))
            .spawn(move || run.again_thread(ctx, by, reply));
        match spawned {
            Err(e) => {
                self.finished_again((*self.view()).clone());
                Err(MethodError::internal(format!(
                    "the survey's thread could not start: {e}"
                )))
            }
            Ok(_) => answer
                .recv()
                .unwrap_or_else(|_| Err(MethodError::internal("the survey failed as it began"))),
        }
    }

    /// The run is finished again, with `v`.
    fn finished_again(&self, mut v: FinderView) {
        let _one = lock(&self.publishing);
        *lock(&self.ramp) = None;
        lock(&self.spectra).live = None;
        v.set("finished");
        v.json["part"] = Value::Null;
        self.put_ceiling(&mut v);
        self.shared.publish(&self.id, v);
        self.surveying.store(false, Ordering::SeqCst);
    }

    fn again_thread(&self, ctx: ArmContext, by: Signed, reply: Reply) {
        let mut v = (*self.view()).clone();
        let refused = |mut v: FinderView, e: MethodError, lost: bool| {
            if lost {
                v.json["closing"]["may_survey_again"] = Value::from(false);
            }
            self.shared
                .add_log("survey_again", format!("survey refused: {}", e.message));
            self.finished_again(v);
            let _ = reply.send(Err(e));
        };
        let Some(mut kept) = lock(&self.kept).take() else {
            let e = refuse("nothing_to_survey", "What this run measured is gone.");
            return refused(v, e, true);
        };
        // Kept out here, so that a fault in the beginning does not let go of it before the
        // station.
        let mut hardware = None;
        match guarded(|| self.begin_again(&mut kept, &ctx, &mut hardware)) {
            Ok(Ok(())) => {}
            Ok(Err(e)) => {
                *lock(&self.kept) = Some(kept);
                drop(hardware);
                return refused(v, e, false);
            }
            Err(why) => {
                let e = MethodError::internal(format!("the survey failed as it began: {why}"));
                // The station goes with the engine, and then the lock.
                drop(kept);
                drop(hardware);
                return refused(v, e, true);
            }
        }
        self.shared.add_log_data(
            "operator",
            format!("survey taken again by {by}"),
            Some(json!({"action": "survey_again", "by": by.name, "seat": by.seat})),
        );
        self.tell_again(&kept.finder, &v);
        let _ = reply.send(Ok(()));
        let failed = guarded(|| self.play_again(&mut kept, &v, ctx.pace())).err();
        self.settle_ceiling();
        let held = kept.finder.decided().cloned();
        if let Some(d) = &held {
            self.raise(&kept.origin, d);
        }
        let mut entry = match (&failed, kept.finder.surveys_again().last()) {
            (None, Some(a)) => {
                let after =
                    a.survey.started_unix - v.json["end"]["at_unix"].as_f64().unwrap_or(0.0);
                let ended = self.requested().filter(|_| a.outcome.is_err()).map(|r| {
                    let how = if r.outcome == "aborted" {
                        "aborted"
                    } else {
                        "stopped"
                    };
                    format!("It was {how} by {}.", r.by)
                });
                view::again_json(&self.facts, a, after, &by, ended)
            }
            (why, _) => {
                // The engine cannot be used after a fault in it.
                let why = why.as_deref().unwrap_or("no survey was played");
                self.shared
                    .add_log("survey_again", format!("the survey failed: {why}"));
                v.json["closing"]["may_survey_again"] = Value::from(false);
                // The station goes with the engine, and then the lock.
                drop(kept);
                drop(hardware);
                return self.finished_again(v);
            }
        };
        // The engine let go of the station as the survey ended.
        drop(hardware);
        if let Some(d) = &held {
            let mut words = format!(
                "{} {} {STAYS_OPEN}",
                entry["message"].as_str().unwrap_or(""),
                self.hold_said(d)
            );
            if kept.origin.holds.waits() {
                words = format!("{words} {NOT_KEPT}");
            }
            entry["message"] = words.into();
        }
        self.shared
            .add_log("survey_again", entry["message"].as_str().unwrap_or(""));
        kept.again.push(entry.clone());
        if let Err(why) = append_again(&kept, &entry) {
            let words = format!("The survey taken again is not in the run's log: {why}.");
            self.shared.add_log("record", words.clone());
            v.json["record"]["problem"] = Value::from(words);
        }
        self.measured_again(&kept.finder, &mut v);
        view::add_again(&mut v.json["closing"], &kept.again);
        *lock(&self.kept) = Some(kept).filter(|k| k.finder.may_survey_again());
        self.finished_again(v);
    }

    /// The station opened again and the survey begun on it, with the lock on its hardware in
    /// `held`. Nothing is driven yet.
    fn begin_again(
        &self,
        kept: &mut Kept,
        ctx: &ArmContext,
        held: &mut Option<LockGuard>,
    ) -> Result<(), MethodError> {
        // A hold this survey raises has to have a place, as at an arm.
        kept.origin.holds.gate(&[])?;
        let finder = &mut kept.finder;
        let Station {
            hardware, built, ..
        } = self.station(ctx)?;
        *held = hardware;
        self.ceiling_rule(built.station, &ctx.table)?;
        // Its samples are not kept: the record's streams are closed.
        let tap = |n: usize| tap::pair(n, rrec::TAP_BLOCK_FRAMES, 1).0;
        self.shared.station_frame.store(0, Ordering::SeqCst);
        let recorded = Recording::in_step(
            built.backend,
            tap(rrec::input_rows(&ctx.table).len()),
            tap(rrec::drive_rows(&ctx.table).len()),
            self.shared.station_frame.clone(),
        );
        let backend = RunStation::wrap(
            Interruptible::wrap(recorded, self.signal.clone()),
            None,
            None,
        );
        finder
            .survey_again(backend, now_unix())
            .map_err(|e| refuse("arm_refused", format!("The station refused to arm: {e}.")))?;
        *lock(&self.ramp) = finder.drive_ramp();
        // One asked for before there was a ramp to ask it of.
        if let (Some(_), Some(ramp)) = (self.requested(), finder.drive_ramp()) {
            ramp.request_stop();
        }
        Ok(())
    }

    fn play_again(&self, kept: &mut Kept, was: &FinderView, speed: f64) {
        let finder = &mut kept.finder;
        let mut sent = Instant::now();
        loop {
            // The engine is only aborted while the survey is on: the run itself has ended.
            if finder.idle() {
                return;
            }
            if self.requested().is_some_and(|r| r.outcome == "aborted") {
                return finder.abort("abort asked");
            }
            let (began, frame) = (Instant::now(), self.frame());
            if let (Err(e), false) = (finder.step(now_unix()).map(|_| ()), finder.idle()) {
                finder.abort(&e.to_string());
            }
            if sent.elapsed() >= TICK && !finder.idle() {
                sent = Instant::now();
                self.tell_again(finder, was);
            }
            self.pace(speed, began, frame);
        }
    }

    /// The members of the state a survey taken again adds to.
    fn measured_again(&self, finder: &ModelFinder, v: &mut FinderView) {
        let bursts = v.json["bursts"].as_array().cloned().unwrap_or_default();
        let mut now = view::measured_json(finder, &self.facts, &bursts, true);
        for k in ["progress", "surveys", "exposure"] {
            v.json[k] = now.remove(k).unwrap_or_default();
        }
        v.json["clock"]["driven_s"] = v.json["exposure"]["driven_s"].clone();
    }

    fn tell_again(&self, finder: &ModelFinder, was: &FinderView) {
        lock(&self.spectra).live =
            view::live_spectra(finder, &self.facts, view::SURVEY_AGAIN, None);
        let mut v = was.clone();
        v.set("running");
        v.json["part"] = Value::from(view::SURVEY_AGAIN);
        let now = finder.surveying_again().map_or(0.0, |s| s.time_s);
        let driven = v.json["clock"]["driven_s"].as_f64().unwrap_or(0.0);
        v.json["clock"]["driven_s"] = num(driven + now);
        v.json["clock"]["left_s"] = num((self.facts.planned_s.0 - now).max(0.0));
        self.publish(v);
    }

    /// The model stored in the run's folder, or why there is none.
    fn store(&self, live: &Live, end: &End) -> Result<Value, String> {
        if matches!(end.outcome, "aborted" | "tripped" | "failed") {
            return Err(match end.outcome {
                "aborted" => "An aborted run stores no model.",
                "tripped" => "A run ended by a protection stores no model.",
                _ => "A run that failed stores no model.",
            }
            .into());
        }
        if live.lost.is_some() {
            return Err("The run's record is incomplete, so no model is stored.".into());
        }
        if live.finder.opening().len() < 2 {
            return Err(
                "The run ended before both opening surveys were measured, so there is no model."
                    .into(),
            );
        }
        let dir = live.origin.folder.join("model");
        let mut stated = live.origin.stated.clone();
        let offset = stated.measured.utc_offset_s;
        stated.typed = lock(&self.typed).as_ref().map(|t| t.stored(offset));
        let model = live
            .finder
            .store(&dir, &stated)
            .map_err(|e| super::config::sentence(&e.to_string()))?;
        let h = model.header();
        let design = &live.origin.stated.design;
        let highest = view::highest_db(&live.finder, &self.facts);
        // The survey alone: its level is the plan's first row.
        let highest = highest.map_or(self.check["plan"]["rows"][0]["response_db"].clone(), |db| {
            num(db + self.facts.ceiling_db)
        });
        Ok(json!({
            "folder": dir.display().to_string(), "content_hash": h.content_hash,
            "made_by": "model_finder", "design": design, "unit": live.origin.stated.unit,
            "levels": live.finder.levels().len(), "highest_db": highest,
            "reached_db": num(h.validity.highest.overall_db),
            "band_hz": self.facts.band_hz().map(num), "df_hz": num(self.facts.df_hz),
            "stored_unix": num(now_unix()),
        }))
    }

    /// Hold the engine to the ceiling typed last, now that its drives are at zero.
    fn settle_ceiling(&self) {
        if let Some(t) = lock(&self.typed).as_ref() {
            t.settle();
        }
    }

    /// Whether `p` is on in this run.
    pub fn protected(&self, p: Protection) -> bool {
        self.overrides.on(p)
    }
}

/// A run's station. The lock comes first, so that it is let go of after the station.
struct Station {
    hardware: Option<LockGuard>,
    built: StationBackend,
    /// What the simulator plays; none on hardware.
    spec: Option<StationSpec>,
}

/// Take the lock on the station's hardware, as every test that drives it does.
fn hold_hardware(ctx: &ArmContext, label: &str) -> Result<LockGuard, MethodError> {
    hertzforge_station::lock::acquire(&ctx.data_root, &ctx.bind, label).map_err(|e| match e {
        LockError::Held(h) => refuse(
            "hardware_busy",
            format!(
                "Another program holds the station's hardware: {}",
                h.advice()
            ),
        ),
        LockError::Io(m) => refuse("arm_refused", format!("The station refused to arm: {m}")),
    })
}

/// A hold's name, what the state says of it and why.
type HoldWords = (&'static str, String, Vec<String>);

type Mark = (FinderState, usize, usize, usize);

/// How the words on what the end of a run broke off begin, in a stored model's notes too. The
/// analysis side knows such a note by it (`core.article_model_reading.LEFT_OUT`).
const LEFT_OUT: &str = "Not finished, left out: ";

/// Said of a hold that was not released.
const STAYS_OPEN: &str = "The hold stays open on these channels until a person acknowledges it.";

/// Said of a hold the register could not take.
const NOT_KEPT: &str =
    "It could not be written to the service's register of holds. Until it can be, no test drives \
     these channels, no Model Finder run is armed and nothing starts from a stored model.";

/// The part of the run a hold was decided in.
fn part_at(at: &FinderState) -> &'static str {
    match at {
        FinderState::Noise => "noise",
        FinderState::OpeningSurvey(n) => view::survey_part(*n),
        FinderState::ClosingSurvey | FinderState::SurveyAgain => "closing_survey",
        _ => "climb",
    }
}

/// Where a run's holds are kept, and what is said there of the run.
struct Origin {
    /// The register of the run's own holds.
    holds: Holds,
    folder: PathBuf,
    run_uid: String,
    stated: Stated,
}

/// What the run's thread owns.
struct Live {
    finder: ModelFinder,
    record: RunRecord,
    status: Arc<RecordStatus>,
    streams: bool,
    /// Why the record is not whole, from the moment it was seen.
    lost: Option<String>,
    /// The holds open on the run's channels, whoever raised them.
    on_setup: Holds,
    /// What this run's own holds are kept under.
    origin: Origin,
    /// There is a hold that no person released.
    left_open: bool,
    /// The burst the end of the run broke off, by its place.
    broken_off: Option<usize>,
    /// The hold of this run that is in the register.
    entered: Option<Decided>,
    /// The run has waited at it and told of it.
    told: bool,
    speed: f64,
    /// Each burst as the state says it.
    bursts: Vec<Value>,
    /// Each hold a person released.
    released: Vec<Value>,
    notes: usize,
    sent: Instant,
    seen: Option<Mark>,
    /// The part the log last named.
    part: String,
    /// When a person started it: on this process's clock, and in Unix seconds.
    started: Option<(Instant, f64)>,
    /// The lock on the station's hardware, last so that it is let go of after the station.
    hardware: Option<LockGuard>,
}

impl Live {
    fn record_json(&self) -> Value {
        json!({"folder": self.origin.folder.display().to_string(), "streams": self.streams,
               "problem": self.lost.clone().or_else(|| self.status.problem())})
    }

    /// What the writer told of. This thread drives, so it touches no file itself.
    fn look(&self) -> Option<String> {
        // Other tests go on without their record; this one does not.
        let told = self.status.problem()?;
        Some(told.replace(" The run goes on.", ""))
    }
}

/// What is kept of a run that is over, for a survey taken again.
struct Kept {
    finder: ModelFinder,
    status: Arc<RecordStatus>,
    origin: Origin,
    /// The surveys taken again so far, as the state says them.
    again: Vec<Value>,
}

/// Add a survey taken again to the log of the run's folder, once its record is closed.
fn append_again(kept: &Kept, entry: &Value) -> Result<(), String> {
    let until = Instant::now() + CALL_WAIT;
    while !kept.status.finished() {
        if Instant::now() > until {
            return Err("the record is still being closed".into());
        }
        std::thread::sleep(POLL);
    }
    let line = json!({"at_unix": num(now_unix()), "frame": null, "kind": "survey_again",
                      "text": entry["message"], "data": entry});
    let Value::Object(line) = line else {
        return Ok(());
    };
    append_to_folder(&kept.origin.folder, line).map(|_| ())
}

/// How a run ended.
#[derive(Debug, Clone, PartialEq)]
pub(super) struct End {
    pub(super) outcome: &'static str,
    /// What ended it, by the name the protocol gives that.
    reason: Option<&'static str>,
    message: String,
    emergency_stop: bool,
    by: Option<String>,
    at_unix: f64,
    /// Where in its frame the station was when the drives went to zero at once.
    stopped_at: Option<StoppedAt>,
    /// The part the run was in, as the state named it last; null before its first.
    part: Value,
    /// The hold it leaves open on its channels; null when it leaves none.
    hold: Value,
    /// The burst or the survey it broke off; null when it broke off none.
    left_out: Value,
}

impl End {
    fn new(outcome: &'static str, message: impl Into<String>, emergency_stop: bool) -> End {
        End {
            outcome,
            reason: None,
            message: message.into(),
            emergency_stop,
            by: None,
            at_unix: 0.0,
            stopped_at: None,
            part: Value::Null,
            hold: Value::Null,
            left_out: Value::Null,
        }
    }

    fn to_json(&self) -> Value {
        json!({"outcome": self.outcome, "reason": self.reason, "message": self.message,
               "emergency_stop": self.emergency_stop, "by": self.by, "at_unix": num(self.at_unix),
               "stopped_at": self.stopped_at.map(|s| json!({"samples": s.samples, "of": s.of})),
               "part": self.part, "hold": self.hold, "left_out": self.left_out})
    }
}

/// `end.reason` of a run that could not go on.
fn failure_name(e: &FinderError) -> Option<&'static str> {
    Some(match e {
        FinderError::Refused(why) => match why {
            Refusal::PoorCoherence { .. } => "poor_coherence",
            Refusal::LimitInNoise { .. } => "limit_in_noise",
            Refusal::LimitGaugeSilent { .. } => "limit_gauge",
            Refusal::ControlUnderLimit { .. }
            | Refusal::ControlSilent { .. }
            | Refusal::ControlLow { .. } => "control_gauge",
            Refusal::SurveyLineOver { .. } => "survey_line_over",
            Refusal::SurveyTooLow { .. } => "survey_too_low",
        },
        FinderError::Law(_) => "law_failed",
        FinderError::Numbers(_) => "not_worked_out",
        FinderError::Station(_) => "station_failed",
        // Faults of this program, not of a run.
        FinderError::Config(_) | FinderError::BadState(_) => return None,
    })
}

/// `end.reason` of a climb whose next burst was refused.
fn burst_refusal_name(why: &BurstRefusal) -> &'static str {
    match why {
        BurstRefusal::DriveCeiling { .. } => "drive_ceiling",
        BurstRefusal::ResponseLimit { .. } => "response_limit",
        BurstRefusal::ShakerRating { .. } => "shaker_rating",
    }
}

/// The end of a run the engine could not go on with.
fn failed_end(e: &FinderError) -> End {
    let message = super::config::sentence(&format!("the run could not go on: {e}"));
    let mut end = End::new("failed", message, true);
    end.reason = failure_name(e);
    end
}

/// `end.reason` of a run whose folder did not keep what it recorded.
const RECORD_INCOMPLETE: &str = "record_incomplete";

/// The end of a run that stopped because its record failed. Why is added as it is ended.
fn lost_end() -> End {
    let mut end = End::new(
        "failed",
        "The run was stopped and its drives brought to zero.",
        false,
    );
    end.reason = Some(RECORD_INCOMPLETE);
    end
}

fn aborted_end(r: &EndRequest) -> End {
    let mut end = End::new(
        "aborted",
        format!("Aborted by {}: the drives went to zero at once.", r.by),
        true,
    );
    end.by = Some(r.by.clone());
    end
}

fn stopped_end(r: &EndRequest, drives: &str) -> End {
    let mut end = End::new(r.outcome, format!("Stopped by {}: {drives}.", r.by), false);
    end.by = Some(r.by.clone());
    end
}

fn trip_words(t: &Trip) -> String {
    super::config::sentence(&match t {
        Trip::Station(m) | Trip::Host(m) => {
            // What the engine adds for its own diagnosis is in the log.
            let said = m.split(" [boundary:").next().unwrap_or(m);
            let said = said.trim_start_matches("engine backend error: ");
            format!("the station stopped the run: {said}")
        }
        Trip::Kinematic {
            channel,
            axis,
            value,
            limit,
        } => format!("channel {channel} passed its {axis} limit: {value:.3} against {limit:.3}"),
        Trip::DriveRms {
            channel,
            rms_v,
            limit_v,
        } => {
            format!("drive {channel} passed its abort level: {rms_v:.4} V rms against {limit_v:.4}")
        }
        Trip::OverCeiling {
            asked_db,
            ceiling_db,
        } => {
            let percent = |db: &f64| 100.0 * 10f64.powf(db / 20.0);
            format!(
                "a level of {:.1} percent was about to be played over the ceiling of {:.1} percent \
                 that a person typed, and was not played",
                percent(asked_db),
                percent(ceiling_db)
            )
        }
    })
}
