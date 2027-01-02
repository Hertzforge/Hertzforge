//! A test series run by rules, in the service (schema/PROTOCOL.md, "Series Run by Rules";
//! docs/series.md): the `series.*` methods, and the carrying out of each step the runner
//! ([`crate::series`]) gives.
//!
//! The runner decides and this does. Every call of a step goes through the same gate as a
//! person's own ([`Service::call`]), on the connection of the person who last signed,
//! started or released the series: when they no longer hold the seat the call is refused and
//! the series stops. A test and the checks around it are one run of the module: the check
//! before is its check burst, the run rests at its review hold while the rules decide, and
//! the check after is the one the module plays as the run ends.
//!
//! One series is loaded at a time. Its state is written before a step is carried out and
//! after it ([`crate::series_record`]); a step that cannot be recorded is not carried out.

use super::seat_methods::sequence_note_module;
use super::{Conn, Service};
use crate::judgment;
use crate::mimo::driver::StartContext;
use crate::mimo::setup::{self, MimoSetup, SetupContext};
use crate::protocol::{self, ErrorCode, MethodError};
use crate::seat::{self, Class};
use crate::seat_protected;
use crate::sequence::Problem;
use crate::series::given::{Allowed, ModelFrom, Start};
use crate::series::runner::{Reached, RunReport, Word};
use crate::series::{
    sheet, Act, Actor, Choice, Next, Outcome, Refused, Rule, Runner, Signer, State, StopAnswer,
    When,
};
use crate::series_parts::SeriesParts;
use crate::series_record::{Opened, SeriesRecord};
use crate::session::ConnId;
use crate::stored_model::CUT_SHORT;
use hertzforge_article_model::ledger::{Entry, Ledger};
use hertzforge_article_model::ArticleModel;
use hertzforge_mimo_random::service::CHECK_BURST_S;
use serde_json::{json, Map, Value};
use std::future::Future;
use std::path::{Component, Path, PathBuf};
use std::pin::Pin;
use std::sync::{Arc, Mutex, PoisonError, Weak};
use std::time::{Duration, Instant};
use tokio::sync::watch;

type CallFuture<'a> = std::pin::Pin<
    Box<
        dyn std::future::Future<Output = Result<(Value, crate::codec::Arrays), MethodError>>
            + Send
            + 'a,
    >,
>;

tokio::task_local! {
    /// Set while a call of the series' own is carried out.
    static SERIES: ();
}

const MODULE: &str = "mimo_random";
/// How often a step looks at its run.
const LOOK: Duration = Duration::from_millis(100);
/// How long a run's record may take to end after the run, and a held run to stop.
const ENDS: Duration = Duration::from_secs(30);
/// How long a check may take from its start to its reading: ten times what its burst plays.
const CHECKS: Duration = Duration::from_secs(10 * CHECK_BURST_S as u64);
/// How often what would stop a series that waits to be signed is looked at again.
const AHEAD: Duration = Duration::from_secs(5);
/// The most saved series a status names.
const SAVED: usize = 50;
/// The folders looked into for prepared series, at most.
const LOOKED: usize = 5000;

/// The loaded series.
#[derive(Default)]
pub(super) struct Slot {
    loaded: Option<Loaded>,
    /// Another time than [`CHECKS`] for a check, given by a test.
    check_limit: Option<Duration>,
    /// The most a run may start in whatever the rules allow, given by a test.
    start_limit: Option<Start>,
}

struct Loaded {
    runner: Runner,
    /// Written on threads that may wait and never with the slot locked: where both are held,
    /// the record is locked first.
    record: Arc<Mutex<SeriesRecord>>,
    /// The record's folder.
    folder: PathBuf,
    /// The writes of the record that nobody waits for.
    writing: usize,
    /// While a person's act is written: who asked for a stop since. It is taken once the act
    /// is in the record or refused.
    acting: Option<Vec<Actor>>,
    /// Somebody looks at `ahead` again from time to time.
    watched: bool,
    /// The folder it was prepared in.
    prepared: PathBuf,
    /// The person whose connection its calls are made on.
    owner: Option<Conn>,
    /// The lease that person's page holds the seat under: the same page come back on a new
    /// connection claims with it.
    lease: Option<String>,
    /// The connections that page had before it came back.
    pages: Vec<ConnId>,
    /// A task is carrying steps out.
    working: bool,
    held: Option<Held>,
    stop: watch::Sender<bool>,
    /// While a release is being carried out: whether somebody asked for a stop since.
    releasing: Option<bool>,
    /// What a person is shown of what waits to be signed, by its digest, or why it cannot be
    /// shown.
    sheet: Option<(String, Result<Value, String>)>,
    /// What is known now that would stop the series, by the digest of what waits to be signed.
    ahead: Option<(String, Vec<Value>)>,
    /// Each test's levels with their times, for a screen.
    levels: Vec<Value>,
}

/// The run a test and its checks belong to.
#[derive(Debug, Clone)]
struct Held {
    run_id: String,
    test: String,
    setup_digest: String,
    /// The checks of its status already answered with.
    taken: usize,
    /// It is not known to have ended.
    live: bool,
}

impl Loaded {
    fn new(runner: Runner, record: SeriesRecord, prepared: PathBuf, levels: Vec<Value>) -> Loaded {
        Loaded {
            runner,
            folder: record.folder().to_owned(),
            record: Arc::new(Mutex::new(record)),
            writing: 0,
            acting: None,
            watched: false,
            prepared,
            owner: None,
            lease: None,
            pages: Vec::new(),
            working: false,
            held: None,
            stop: watch::channel(false).0,
            releasing: None,
            sheet: None,
            ahead: None,
            levels,
        }
    }

    /// Take the stops asked for while a person's act was written. The act came first.
    /// `true` when one of them is news to the record.
    fn take_stops(&mut self, now: f64) -> bool {
        let had = self.runner.decisions().len();
        for by in self.acting.take().unwrap_or_default() {
            if self.runner.stop(&by, now) == StopAnswer::NotRunning
                && self.releasing.is_some()
                && self.runner.stopped().is_some()
            {
                self.runner.stop_release(&by, now);
                self.releasing = Some(true);
            }
        }
        self.runner.decisions().len() > had
    }

    /// Whether only the series may act on the station.
    fn guards(&self) -> bool {
        let at_check = self.held.as_ref().is_some_and(|h| h.live)
            && self.runner.stopped().map(|s| s.rule) != Some(Rule::RunHeld);
        self.working || self.runner.state() == State::Running || at_check
    }
}

/// A stop whose `go_on` takes the held run on.
fn keeps_run(rule: Rule) -> bool {
    matches!(
        rule,
        Rule::BeforeDrifted
            | Rule::BeforeCompared
            | Rule::BeforeAlarm
            | Rule::BeforeChanged
            | Rule::RunHeld
    )
}

fn refused(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message)
}

fn by_rule(r: Refused) -> MethodError {
    refused(r.reason, r.message)
}

fn no_series() -> MethodError {
    refused(
        "no_series",
        "No series is loaded. Load one on the Series board first.",
    )
}

fn not_recorded(why: String) -> MethodError {
    refused(
        "record_not_written",
        format!("The series' record could not be written, so nothing was done: {why}."),
    )
}

fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Why a check has no reading.
enum NoCheck {
    /// Its run ended before one was taken.
    Ended {
        how: String,
        why: String,
    },
    Failed(String),
}

impl From<String> for NoCheck {
    fn from(why: String) -> NoCheck {
        NoCheck::Failed(why)
    }
}

/// What a release does to the held run before it is carried out.
#[derive(Debug, Clone, Copy)]
enum First {
    End,
    Acknowledge,
}

impl First {
    fn words(self) -> &'static str {
        match self {
            First::End => "the held run is ended.",
            First::Acknowledge => "the check it holds at is acknowledged.",
        }
    }
}

/// A series read and checked, of which nothing is written yet.
struct Ready {
    runner: Runner,
    levels: Vec<Value>,
    source: Source,
}

enum Source {
    /// The folder of the saved series, and the one this was prepared in.
    Prepared(PathBuf, PathBuf),
    /// Taken up again, and by whom.
    Saved(Box<Opened>, Actor),
}

impl Ready {
    fn written(self) -> Result<Loaded, String> {
        let now = now_unix();
        let (record, prepared) = match self.source {
            Source::Prepared(root, prepared) => (
                SeriesRecord::create(&root, &self.runner, &prepared, now)?,
                prepared,
            ),
            Source::Saved(opened, by) => {
                let Opened {
                    mut record,
                    prepared,
                    ..
                } = *opened;
                record.save_after(Some(("resumed", json!({"by": by}))), &self.runner, now)?;
                (record, prepared)
            }
        };
        Ok(Loaded::new(self.runner, record, prepared, self.levels))
    }
}

fn stopped_meanwhile(more: &str) -> MethodError {
    refused(
        "stopped_meanwhile",
        format!(
            "Somebody asked for a stop while the release was being carried out, so the series \
             stays stopped. Release it again if it is to go on. {more}"
        )
        .trim_end(),
    )
}

/// A hold that stands on what a test uses (`why`), as what would stop the series.
fn open_hold(why: &str) -> (String, String) {
    let why = why.trim().trim_end_matches('.');
    (
        "open_hold".to_owned(),
        format!(
            "An earlier hold still waits for a person: {why}. Answer it on the MIMO Random screen: \
             load the model there in the mode Step, start, and acknowledge the check with your \
             name. A run in Compare plays no check and leaves the hold open.",
        ),
    )
}

/// What a step was doing when the module refused it, for the person the series stops for.
fn doing(method: &str) -> &'static str {
    match method {
        "mimo_random.setup" => "Applying the test's setup",
        "mimo_random.model.load" => "Loading the model",
        "mimo_random.model.check" => "Playing the low-level check",
        "mimo_random.start" => "Starting the run",
        "mimo_random.proceed" => "Going on from the review hold",
        "mimo_random.stop" => "Stopping the run",
        _ => "Reading the run",
    }
}

/// What a refusal says, or each error of a setup that was found wrong: the person at a stop
/// is not at the setup's own screen, where they are listed.
fn said_of(e: &MethodError) -> String {
    let errors = e.detail.as_ref().and_then(|d| d["errors"].as_array());
    let each: Vec<&str> = errors
        .into_iter()
        .flatten()
        .filter_map(|p| p["message"].as_str())
        .collect();
    if each.is_empty() {
        e.message.clone()
    } else {
        each.join(" ")
    }
}

fn words(method: &str, e: &MethodError) -> String {
    match e.reason {
        // A reloaded page is enough for this one, and the person who reads it can put it right.
        Some("not_controller") => LOST.to_owned(),
        Some(_) => format!("{} was refused: {}", doing(method), said_of(e)),
        None => format!("{} failed: {}", doing(method), e.message),
    }
}

/// What a call of a step answers when the person it is made for is no longer in control.
const LOST: &str = "The person the series goes on for is no longer in control.";

/// Whether a step came to nothing because nobody it could be carried out for was in control.
fn seat_was_lost(outcome: &Outcome) -> bool {
    matches!(
        outcome,
        Outcome::Failed { why } | Outcome::NotStarted { why } | Outcome::Held { why, .. }
            if why.contains(LOST)
    )
}

/// Why a step that is due is not carried out: nobody is in control, or `holder` is.
fn unattended(holder: Option<&str>) -> String {
    let who = match holder {
        Some(h) => format!("{h} is in control now, and did not start this series."),
        None => "Nobody is in control: the page that started the series was closed, reloaded or \
                 gave up control."
            .to_owned(),
    };
    format!(
        "{who} Nothing is being driven. To go on, take control and choose Go On With the Series."
    )
}

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

fn failed(why: impl Into<String>) -> Outcome {
    Outcome::Failed { why: why.into() }
}

fn bad_series(problems: &[Problem]) -> MethodError {
    let said: Vec<&str> = problems.iter().map(|p| p.message.as_str()).collect();
    refused(
        "bad_series",
        format!("The series cannot be loaded: {}", said.join(" ")),
    )
    .with_detail(json!({"problems": problems.iter().map(Problem::to_json).collect::<Vec<_>>()}))
}

fn not_built(problems: &[Problem]) -> MethodError {
    let said: Vec<&str> = problems.iter().map(|p| p.message.as_str()).collect();
    refused(
        "bad_plan",
        format!("The series cannot be built: {}", said.join(" ")),
    )
    .with_detail(json!({"problems": problems.iter().map(Problem::to_json).collect::<Vec<_>>()}))
}

/// Read files on a thread that may wait.
async fn read<T: Send + 'static>(f: impl FnOnce() -> T + Send + 'static) -> Result<T, String> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|e| format!("a read failed: {e}"))
}

/// The person's own name (`operator`), as they typed it; the seat's name is kept beside it.
/// `required` is whether the act is refused without one.
fn signer(
    params: &Map<String, Value>,
    seat: Signer,
    required: bool,
) -> Result<Signer, MethodError> {
    match protocol::named_str(params, "operator")?.map(str::trim) {
        Some(name) if name.chars().count() > 200 => Err(MethodError::bad_params(
            "operator",
            "A name is at most 200 characters.",
        )),
        Some(name) if !name.is_empty() => Ok(Signer {
            who: Actor::Person(name.to_owned()),
            ..seat
        }),
        _ if required => Err(refused("no_name", "Say who you are: type your own name.")),
        _ => Ok(seat),
    }
}

/// What a person is told when a series waits or is over. A record that lacks its last lines
/// is said with it: nothing else would show that the series and its record differ.
fn rest_words(
    state: State,
    why: Option<String>,
    unwritten: Option<&str>,
) -> Option<(&'static str, String)> {
    let (what, mut text) = match state {
        State::WaitingForSignature => (
            "waits for a signature",
            "Every test is tailored. A person reads the exact setups and signs them.".to_owned(),
        ),
        State::Unsigned => (
            "waits for a signature",
            "The channel table is not as it was signed. A person reads the series and signs it \
             again."
                .to_owned(),
        ),
        State::Stopped => ("stopped", why.unwrap_or_default()),
        State::Completed => ("is complete", "Every step is done.".to_owned()),
        _ => return None,
    };
    if let Some(e) = unwritten {
        text.push_str(&format!(
            " Its record could not be written and does not hold the last of what happened: {e}"
        ));
    }
    Some((what, text))
}

/// What a person said of the setup: `untouched`, `{"reason"}`.
fn untouched_of(params: &Map<String, Value>) -> Result<Option<String>, MethodError> {
    match params.get("untouched") {
        None | Some(Value::Null) => Ok(None),
        Some(v) => v
            .as_object()
            .filter(|o| o.len() == 1)
            .and_then(|o| o.get("reason")?.as_str())
            .map(|r| Some(r.to_owned()))
            .ok_or_else(|| {
                MethodError::bad_params("untouched", "\"untouched\" is {\"reason\": your words}.")
            }),
    }
}

impl Service {
    fn series_slot(&self) -> std::sync::MutexGuard<'_, Slot> {
        lock(&self.series)
    }

    /// Give the service what finds models and tailors tests, in place of the stand-in.
    pub fn set_series_parts(&self, parts: Arc<dyn SeriesParts>) {
        match self.series_parts.write() {
            Ok(mut p) => *p = parts,
            Err(p) => *p.into_inner() = parts,
        }
    }

    /// How long a check of a series may take, for a test.
    pub fn set_series_check_limit(&self, most: Duration) {
        self.series_slot().check_limit = Some(most);
    }

    /// A lower start than the rules allow, for a test: a run in a higher one does not go on.
    pub fn set_series_start_limit(&self, most: Start) {
        self.series_slot().start_limit = Some(most);
    }

    fn series_check_limit(&self) -> Duration {
        self.series_slot().check_limit.unwrap_or(CHECKS)
    }

    fn series_parts(&self) -> Arc<dyn SeriesParts> {
        match self.series_parts.read() {
            Ok(p) => p.clone(),
            Err(p) => p.into_inner().clone(),
        }
    }

    fn series_root(&self) -> PathBuf {
        self.opts.data_root.join("series")
    }

    /// `series.status`, and the data of `series.changed`.
    pub(super) fn series_status(&self) -> Value {
        match &self.series_slot().loaded {
            Some(l) => {
                let mut s = l.runner.status();
                if let Some(digest) = s["to_sign"]["digest"].as_str().map(str::to_owned) {
                    let sheet = l.sheet.as_ref().filter(|(d, _)| *d == digest);
                    let (sheet, not_shown) = match sheet.map(|(_, s)| s) {
                        Some(Ok(v)) => (v.clone(), Value::Null),
                        Some(Err(why)) => (Value::Null, json!(why)),
                        // Still being read.
                        None => (Value::Null, Value::Null),
                    };
                    let ahead = l.ahead.as_ref().filter(|(d, _)| *d == digest);
                    s["to_sign"]["would_stop"] = json!(ahead.map_or(&[][..], |(_, w)| w));
                    s["to_sign"]["sheet"] = sheet;
                    s["to_sign"]["not_shown"] = not_shown;
                }
                s["folder"] = json!(l.folder.file_name().map(|n| n.to_string_lossy()));
                let levels = l
                    .levels
                    .iter()
                    .cloned()
                    .chain(std::iter::repeat(Value::Null));
                for (t, levels) in s["tests"].as_array_mut().into_iter().flatten().zip(levels) {
                    t["levels"] = levels;
                }
                s["check_s"] = json!(CHECK_BURST_S);
                s["run_id"] = json!(l.held.as_ref().map(|h| &h.run_id));
                s["takes"] = json!(l.runner.takes(l.guards()));
                s
            }
            None => json!({
                "state": "none", "name": null, "digest": null, "step": null, "steps": [],
                "runs": {"done": 0, "of": 0}, "stops": 0, "model": null, "untouched": null,
                "stop": null, "to_sign": null, "started_unix": null, "started_by": null,
                "signatures": [], "folder": null, "given": null,
                "tests": [], "outcome": null, "same_person": null, "check_s": CHECK_BURST_S,
                "run_id": null, "takes": ["build", "load"],
            }),
        }
    }

    /// `series.list`: the series prepared in the data folder, and those loaded before.
    pub(super) async fn series_list(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &[])?;
        let (data, saved, parts) = (
            self.opts.data_root.clone(),
            self.series_root(),
            self.series_parts(),
        );
        read(move || {
            json!({"prepared": prepared_in(&data, &saved, parts.as_ref()), "saved": saved_in(&saved),
                   "models": crate::series_build::models_in(&data), "data_folder": data})
        })
        .await
        .map_err(|e| refused("record_unreadable", e))
    }

    fn series_changed(&self) {
        let status = self.series_status();
        self.emit("series.changed", status);
    }

    /// `series.record`.
    pub(super) fn series_record(&self, params: &Map<String, Value>) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["after"])?;
        let after = match params.get("after") {
            None | Some(Value::Null) => 0,
            Some(v) => v.as_u64().ok_or_else(|| {
                MethodError::bad_params("after", "\"after\" is the number of an entry.")
            })?,
        };
        let slot = self.series_slot();
        let l = slot.loaded.as_ref().ok_or_else(no_series)?;
        let all = l.runner.decisions();
        let entries: Vec<_> = all.iter().filter(|d| d.seq > after).collect();
        Ok(json!({"entries": entries, "last": all.len()}))
    }

    /// A series is carried out, or holds a run at a check.
    pub(super) fn series_has_the_station(&self) -> bool {
        let slot = self.series_slot();
        slot.loaded.as_ref().is_some_and(Loaded::guards)
    }

    /// Whether the computer's idle sleep is held off. Between two of its runs a series has no
    /// run live, and it goes on.
    #[cfg(target_os = "macos")]
    pub async fn keeps_awake(&self) -> bool {
        self.inner.lock().await.anything_live() || self.series_has_the_station()
    }

    /// While a series is carried out, or holds a run at a check, nothing else drives the
    /// station or changes what the run starts from. Reading and stopping always pass.
    pub(super) fn series_gate(
        &self,
        method: &str,
        params: &Map<String, Value>,
    ) -> Result<(), MethodError> {
        if method.starts_with("series.") || SERIES.try_with(|_| ()).is_ok() {
            return Ok(());
        }
        let acts = seat::classify(method).is_some_and(|m| {
            matches!(
                seat::call_class(m, params),
                Class::Run | Class::Prepare | Class::PersonOnly
            )
        });
        if !acts || !self.series_has_the_station() {
            return Ok(());
        }
        Err(refused(
            "series_running",
            format!(
                "{} waits: a test series has the station. Decide on the Series board: stop the \
                 series there, or release its stop.",
                plain_method(method)
            ),
        ))
    }

    /// The person at the seat, by the seat's name for them. Nobody else acts on a series.
    async fn series_person(&self, conn: &Conn, what: &str) -> Result<Signer, MethodError> {
        if let Some(c) = &conn.agent {
            return Err(refused(
                "person_only",
                format!("{what} is a person's act; {} may not.", c.name),
            ));
        }
        let inner = self.inner.lock().await;
        let s = &inner.session;
        if crate::session::carries_out(conn.id) {
            // An agent proposed it and this person approved it.
            let name = s.client_name(conn.id, &conn.peer);
            return Ok(Signer {
                who: Actor::Person(name.clone()),
                seat: Some(name),
            });
        }
        match s.holder() {
            Some(name) if s.is_controller(conn.id) && s.agent_seat().is_none() => Ok(Signer {
                who: Actor::Person(name.to_owned()),
                seat: Some(name.to_owned()),
            }),
            _ => Err(refused(
                "not_controller",
                format!(
                    "{what} is done by the person in control of the station. Take control first."
                ),
            )),
        }
    }

    /// Wait for the task that carried steps out to finish when the series no longer runs: it
    /// may still be stopping a held run, or writing the record.
    async fn series_at_rest(&self) -> Result<(), MethodError> {
        let until = Instant::now() + 2 * ENDS;
        loop {
            let ending = self.series_slot().loaded.as_ref().is_some_and(|l| {
                l.writing > 0
                    || l.acting.is_some()
                    || (l.working && l.runner.state() != State::Running)
            });
            if !ending {
                return Ok(());
            }
            if Instant::now() >= until {
                return Err(refused("series_running", "The series is still stopping."));
            }
            tokio::time::sleep(LOOK / 4).await;
        }
    }

    // ---- loading ------------------------------------------------------------------------

    /// `series.load`: the series prepared in a folder (`path`), or one that was saved
    /// (`resume`, its folder's name).
    pub(super) async fn series_load(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["path", "resume"])?;
        let by = self.series_person(conn, "Loading a series").await?;
        let _one = self.series_acts.lock().await;
        self.series_at_rest().await?;
        if let Some(l) = self.series_slot().loaded.as_ref().filter(|l| l.guards()) {
            // One stopped at a check keeps its run held, and a stop is refused to it.
            let message = if l.runner.stopped().is_some() {
                "A series is stopped with its test's run held. Release the stop first, for example \
                 with End the Series, and then load another."
            } else {
                "A series is under way. Stop it with Stop the Series, and then load another."
            };
            return Err(refused("series_running", message));
        }
        self.series_may_run().await?;
        let path = protocol::named_str(params, "path")?.map(str::to_owned);
        let resume = protocol::named_str(params, "resume")?.map(str::to_owned);
        let ready = match (path, resume) {
            (Some(path), None) => self.series_new(&path).await?,
            (None, Some(name)) => self.series_resumed(&name, by.who).await?,
            _ => {
                return Err(MethodError::bad_params(
                    "path",
                    "Name the folder the series was prepared in (\"path\") or a saved series \
                     (\"resume\"), one of them.",
                ))
            }
        };
        self.series_person(conn, "Loading a series").await?;
        // Nothing is written before here, and nothing is refused after it.
        let svc = self.clone();
        read(move || {
            let loaded = ready.written()?;
            svc.series_slot().loaded = Some(loaded);
            Ok(())
        })
        .await
        .and_then(|r| r)
        .map_err(not_recorded)?;
        self.series_show().await;
        self.series_changed();
        Ok(self.series_status())
    }

    /// Work out what a person is shown of what waits to be signed. `false` when it is not what
    /// was shown before.
    async fn series_show(self: &Arc<Self>) -> bool {
        self.series_retable().await;
        let of = |s: &Slot| {
            let r = &s.loaded.as_ref()?.runner;
            Some((r.clone(), r.due()?))
        };
        let Some((runner, digest)) = of(&self.series_slot()) else {
            return true;
        };
        let ahead = self.series_ahead(&runner).await;
        let sheet = self.series_sheet(&runner).await;
        let mut slot = self.series_slot();
        if of(&slot).map(|(_, d)| d).as_ref() != Some(&digest) {
            return false;
        }
        let Some(l) = slot.loaded.as_mut() else {
            return false;
        };
        let watch = !ahead.is_empty() && !std::mem::replace(&mut l.watched, true);
        l.ahead = Some((digest.clone(), ahead));
        let now = Some((digest, sheet));
        let same = l.sheet == now;
        l.sheet = now;
        drop(slot);
        if watch {
            tokio::spawn(Service::series_watch(Arc::downgrade(self)));
        }
        same
    }

    /// Look again at what would stop the series for as long as there is something: a hold is
    /// answered on another screen, and the analysis service comes back, without a word here.
    ///
    /// Boxed, because what it looks with starts it.
    fn series_watch(of: Weak<Service>) -> Pin<Box<dyn Future<Output = ()> + Send>> {
        Box::pin(async move {
            loop {
                tokio::time::sleep(AHEAD).await;
                let Some(svc) = of.upgrade() else { return };
                let stops = |s: &Slot| {
                    let l = s.loaded.as_ref()?;
                    let digest = l.runner.due()?;
                    let (_, a) = l.ahead.as_ref().filter(|(d, _)| *d == digest)?;
                    Some(a.clone())
                };
                let was = stops(&svc.series_slot()).filter(|a| !a.is_empty());
                if was.is_some() {
                    svc.series_look_ahead().await;
                    if stops(&svc.series_slot()) != was {
                        svc.series_changed();
                    }
                } else {
                    if let Some(l) = svc.series_slot().loaded.as_mut() {
                        l.watched = false;
                    }
                    return;
                }
            }
        })
    }

    /// The channel table as the signatures cover it: every row that is on, and every other one a
    /// test names.
    async fn series_table(&self, runner: &Runner) -> Value {
        let mut used: Vec<u64> = Vec::new();
        for t in &runner.given().tests {
            let lists = t.setup["channels"].as_object().into_iter().flatten();
            let named = lists.filter_map(|(_, v)| v.as_array()).flatten();
            used.extend(named.filter_map(|c| c["channel"].as_u64()));
        }
        let inner = self.inner.lock().await;
        let rows = inner.table.table.channels.iter();
        let rows = rows.filter(|c| c.enabled || used.contains(&u64::from(c.index)));
        rows.map(table_row).collect()
    }

    /// Hold the series to the channel table as it is now ([`Runner::set_table`]).
    async fn series_retable(self: &Arc<Self>) {
        let runner = self.series_slot().loaded.as_ref().map(|l| l.runner.clone());
        let Some(runner) = runner else { return };
        let table = self.series_table(&runner).await;
        let said = {
            let mut slot = self.series_slot();
            let Some(l) = slot.loaded.as_mut().filter(|l| l.acting.is_none()) else {
                return;
            };
            let had = l.runner.decisions().len();
            l.runner.set_table(table, now_unix());
            l.runner.decisions().len() > had
        };
        if said {
            if let Err(e) = self.series_save().await {
                eprintln!("series record: {e}");
            }
        }
    }

    /// Why a step may not drive now though it is signed: another kind of station, or another
    /// channel table. Asked right before and right after a run is started.
    async fn series_not_as_signed(&self) -> Result<(), String> {
        self.series_may_run().await.map_err(|e| e.message)?;
        let runner = self.series_slot().loaded.as_ref().map(|l| l.runner.clone());
        let Some(runner) = runner else {
            return Err("No series is loaded.".into());
        };
        if self.series_table(&runner).await == *runner.table() {
            Ok(())
        } else {
            Err("The channel table is not as it was signed, so nothing more was driven.".into())
        }
    }

    /// Write the series as it is now, after whatever is being written.
    async fn series_save(self: &Arc<Self>) -> Result<(), String> {
        let record = self.series_slot().loaded.as_ref().map(|l| l.record.clone());
        let Some(record) = record else { return Ok(()) };
        let svc = self.clone();
        read(move || {
            let mut kept = lock(&record);
            let runner = {
                let slot = svc.series_slot();
                match slot.loaded.as_ref() {
                    Some(l) if Arc::ptr_eq(&l.record, &record) => l.runner.clone(),
                    // Put down or taken up again meanwhile, with all of it written.
                    _ => return Ok(()),
                }
            };
            kept.save(&runner, now_unix())
        })
        .await
        .and_then(|r| r)
    }

    /// [`Self::series_save`] with nobody waiting for it: what it writes has been done already.
    fn series_save_later(self: &Arc<Self>) {
        let record = match self.series_slot().loaded.as_mut() {
            Some(l) => {
                l.writing += 1;
                l.record.clone()
            }
            None => return,
        };
        let svc = self.clone();
        tokio::spawn(async move {
            if let Err(e) = svc.series_save().await {
                eprintln!("series record: {e}");
            }
            if let Some(l) = svc.series_slot().loaded.as_mut() {
                if Arc::ptr_eq(&l.record, &record) {
                    l.writing -= 1;
                }
            }
        });
    }

    /// The channel table or the station changed: judge again what would stop the series, so a
    /// person who has put it right can sign. The sheet somebody may have read stays as it was
    /// read, and [`Self::series_sign`] tells them when it no longer holds; one that could not
    /// be shown was read by nobody and is made again.
    pub(super) async fn series_station_changed(self: &Arc<Self>) {
        {
            let _one = self.series_acts.lock().await;
            self.series_retable().await;
        }
        self.series_look_ahead().await;
        self.series_changed();
    }

    async fn series_look_ahead(self: &Arc<Self>) {
        let of = |s: &Slot| {
            let l = s.loaded.as_ref()?;
            let digest = l.runner.due()?;
            let unread = !matches!(&l.sheet, Some((d, Ok(_))) if *d == digest);
            Some((l.runner.clone(), digest, unread))
        };
        let Some((runner, digest, unread)) = of(&self.series_slot()) else {
            return;
        };
        if unread {
            self.series_show().await;
        } else {
            let ahead = self.series_ahead(&runner).await;
            let mut slot = self.series_slot();
            if of(&slot).map(|(_, d, _)| d).as_ref() != Some(&digest) {
                return;
            }
            let mut watch = false;
            if let Some(l) = slot.loaded.as_mut() {
                watch = !ahead.is_empty() && !std::mem::replace(&mut l.watched, true);
                l.ahead = Some((digest, ahead));
            }
            drop(slot);
            if watch {
                tokio::spawn(Service::series_watch(Arc::downgrade(self)));
            }
        }
    }

    /// What is known before anything is measured that would stop the series, each
    /// `{"test", "reason", "message"}`. [`Self::series_begin`] judges by the same rules when a
    /// test's turn comes.
    async fn series_ahead(&self, runner: &Runner) -> Vec<Value> {
        let given = runner.given();
        let mut out = Vec::new();
        let hash = match (runner.model_hash(), &given.model) {
            (Some(h), _) => Some(h.to_owned()),
            (None, ModelFrom::Stored { content_hash }) => Some(content_hash.clone()),
            (None, ModelFrom::Find { .. }) => None,
        };
        let prepared = self
            .series_slot()
            .loaded
            .as_ref()
            .map(|l| l.prepared.clone());
        let mut folder = None;
        if let (Some(hash), Some(at)) = (hash, prepared) {
            let parts = self.series_parts();
            let found = read(move || {
                let folder = parts.model(&at, &hash)?;
                Ok::<_, String>((crate::series_parts::report(&folder)?, folder))
            })
            .await
            .and_then(|r| r);
            let mut say = |reason, message: String| {
                out.push(json!({"test": null, "reason": reason, "message": message}));
            };
            match found {
                Err(e) => say(
                    "model_not_read",
                    format!("The article model cannot be read: {e}."),
                ),
                Ok((report, at)) => {
                    let wrong = given.not_the_model(&report);
                    if wrong.is_empty() {
                        folder = Some(at);
                    }
                    for w in wrong {
                        say("model_not_the_one", w);
                    }
                }
            }
        }
        for i in runner.to_show() {
            let (test, kept) = (&given.tests[i], runner.kept(i));
            let raw = kept.map_or(&test.setup, |k| &k.tailored.setup);
            let named = |(reason, message): (String, String)| json!({"test": test.name, "reason": reason, "message": message});
            if let Some(why) = self.series_not_the_issued(test).await {
                out.push(named((why.0.to_owned(), why.1)));
            }
            for (reason, message) in self.series_not_judged(test).await {
                out.push(named((reason.to_owned(), message)));
            }
            let (found, checked) = self.series_setup_stops(raw).await;
            out.extend(found.into_iter().map(named));
            let Some((setup, ctx)) = checked else {
                continue;
            };
            let (root, of, on) = (self.opts.data_root.clone(), setup.clone(), ctx.clone());
            let held = read(move || crate::mimo::adapter::held_on(&root, None, &of, &on)).await;
            out.extend(
                held.unwrap_or_else(|e| vec![e])
                    .into_iter()
                    .map(|w| named(open_hold(&w))),
            );
            let Some(folder) = &folder else {
                continue;
            };
            let asked = params([
                ("path", json!(folder.display().to_string())),
                ("identity", given.identity.clone()),
            ]);
            let root = self.opts.data_root.clone();
            let level = kept.map(|k| k.tailored.level as usize);
            let drives: Vec<u32> = setup.drives.iter().map(|d| d.channel).collect();
            let seen = read(move || {
                let mut asked = asked;
                if let Some(level) = level {
                    let path = asked["path"].as_str().unwrap_or_default();
                    let model = ArticleModel::read(Path::new(path)).map_err(|e| e.to_string())?;
                    let of = model.level(level).map_err(|e| e.to_string())?;
                    if let Some(db) = of.reached.overall_db {
                        asked.insert("level".into(), json!({"overall_db": db}));
                    }
                }
                crate::mimo::adapter::preview_model(&root, &asked, &ctx, Ok((setup, None)))
                    .map_err(|e| e.message)
            })
            .await
            .and_then(|r| r);
            let seen = match seen {
                Ok(v) => v,
                Err(e) => {
                    out.push(named(("model_not_read".into(), e)));
                    continue;
                }
            };
            // A test starts no higher than the model lets it, and lower than this it does not.
            let mode = test.start_mode.min(Start::Step).mode().name();
            let refusal = &seen["modes"][mode]["refusal"];
            let may_drop = kept.is_none()
                && given.policy.classes.feasibility.state != Allowed::NotAllowed
                && only_gauges_too_many(&seen["comparison"], &drives);
            if !refusal.is_null() && !(refusal["reason"] == "model_mismatch" && may_drop) {
                let word = |k: &str| refusal[k].as_str().unwrap_or_default().to_owned();
                out.push(named((word("reason"), word("message"))));
            }
            // Those of the model, wherever it was measured.
            let ledger = &seen["ledger"];
            let holds = ledger["open_holds"].as_array().into_iter().flatten();
            let whys = holds.filter_map(|h| h["why"].as_str());
            for w in whys.chain(ledger["problem"].as_str()) {
                let hold = named(open_hold(w));
                if !out.contains(&hold) {
                    out.push(hold);
                }
            }
        }
        out
    }

    /// Why nobody could judge a run of `test` by its recipes: found now, and not once the
    /// article has had the run.
    async fn series_not_judged(
        &self,
        test: &crate::series::given::Test,
    ) -> Vec<(&'static str, String)> {
        let provider = self.confirm_provider();
        let mut out = Vec::new();
        for r in &test.recipes {
            let step = r.step();
            if r.name == judgment::RECIPE {
                if let Err(e) = judgment::Terms::read(&r.parameters) {
                    out.push((
                        "confirm_parameter_unknown",
                        format!("Its pass conditions cannot be read: {e}"),
                    ));
                }
                continue;
            }
            let found = match provider.as_ref().filter(|p| p.knows(&step.name)) {
                Some(p) => p.check(&step).await,
                None => Err("nothing here carries it out".into()),
            };
            let nobody = |why: String| {
                format!(
                    "Nobody can judge its run by the recipe {}: {why}",
                    step.name
                )
            };
            match found {
                // The run is this series' own, and is still to come.
                Ok(found) => out.extend(
                    found
                        .into_iter()
                        .filter(|(reason, _)| *reason != "no_run_to_confirm")
                        .map(|(reason, why)| (reason, nobody(why))),
                ),
                Err(why) => out.push(("no_confirm_provider", nobody(format!("{why}.")))),
            }
        }
        out
    }

    /// What `mimo_random.setup` would say of `raw` that keeps a series from starting it, each
    /// a reason and its words; and the setup as it was read, where there is nothing.
    async fn series_setup_stops(
        &self,
        raw: &Value,
    ) -> (
        Vec<(String, String)>,
        Option<(Arc<MimoSetup>, StartContext)>,
    ) {
        match self.mimo_check(raw).await {
            Err(e) => {
                let reason = e.reason.unwrap_or("setup_not_read").to_owned();
                (vec![(reason, e.message)], None)
            }
            Ok((setup, _, v, ctx)) => {
                let v = v.to_json();
                let found = [&v["errors"], &v["warnings"]]
                    .into_iter()
                    .filter_map(Value::as_array)
                    .flatten()
                    .filter(|w| !seat::NOT_A_CHECK.iter().any(|n| w["reason"] == *n))
                    .map(|w| {
                        let word = |k: &str| w[k].as_str().unwrap_or_default().to_owned();
                        let (reason, message) = (word("reason"), word("message"));
                        let message = if reason == "reference_rank_above_drives" {
                            more_controls_than_drives(&setup)
                        } else {
                            message
                        };
                        (reason, message)
                    })
                    .collect::<Vec<_>>();
                let checked = found.is_empty().then_some((setup, ctx));
                (found, checked)
            }
        }
    }

    /// What a person reads before they sign: every test still to run, as its setup is read
    /// here, with the terms, the policy and the limits. A test that cannot be shown keeps the
    /// whole from being signed.
    async fn series_sheet(&self, runner: &Runner) -> Result<Value, String> {
        let units: Vec<(u32, String)> = {
            let inner = self.inner.lock().await;
            let rows = &inner.table.table.channels;
            rows.iter()
                .map(|c| (c.index, crate::table::unit_name(&c.units)))
                .collect()
        };
        let mut tests = Vec::new();
        for i in runner.to_show() {
            let given = runner.given();
            let kept = runner.kept(i);
            let raw = kept.map_or(&given.tests[i].setup, |k| &k.tailored.setup);
            let bad = |e: String| format!("{} cannot be shown: {e}.", given.tests[i].name);
            let (setup, names) = self.series_setup(raw).await.map_err(bad)?;
            let (setup, names, curves) = read(move || {
                let curves =
                    crate::series_predict::reference_curves(&setup, &|c| name_of(&names, c));
                (setup, names, curves)
            })
            .await
            .map_err(bad)?;
            let shown = sheet::Shown {
                setup: &setup,
                curves: &curves.map_err(bad)?,
                gauge: &|c| name_of(&names, c),
                unit: &|c| {
                    let u = units.iter().find(|(k, _)| *k == c);
                    u.map_or_else(String::new, |(_, u)| u.clone())
                },
            };
            tests.push(sheet::of_test(given, i, kept, &shown));
        }
        let prepared = (self.series_slot().loaded.as_ref()).map(|l| l.prepared.clone());
        let closing = match (&runner.given().model, prepared) {
            (ModelFrom::Stored { content_hash }, Some(at)) => {
                let (parts, hash) = (self.series_parts(), content_hash.clone());
                let folder = move || parts.model(&at, &hash).ok();
                read(move || folder().and_then(|f| crate::series_parts::closing_words(&f)))
                    .await
                    .ok()
                    .flatten()
            }
            _ => None,
        };
        Ok(sheet::whole(runner.given(), runner.table(), closing, tests))
    }

    /// A series is carried out on the simulator, and never beside a sequence.
    async fn series_may_run(&self) -> Result<(), MethodError> {
        let kind = self.inner.lock().await.stations.selected().kind();
        if kind != "sim" {
            return Err(refused(
                "series_simulator_only",
                "A series runs on the simulator only, and a hardware station is selected.",
            ));
        }
        if self.sequence_runs() {
            return Err(refused(
                "sequence_running",
                "A sequence is under way. Stop it first.",
            ));
        }
        Ok(())
    }

    /// `series.build`: a prepared series made from a person's plan. It signs nothing, loads
    /// nothing and plays nothing.
    pub(super) async fn series_build(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        use crate::series_build::{self as build, Model, Plan};
        MethodError::only_params(params, &["plan"])?;
        self.series_person(conn, "Building a series").await?;
        self.series_may_run().await?;
        let mut raw = params.get("plan").cloned().unwrap_or(Value::Null);
        let one = |step, reason, message: String| {
            not_built(&[Problem {
                step,
                reason,
                message,
            }])
        };
        let mut plan: Plan = serde_json::from_value(raw.clone()).map_err(|e| {
            one(
                None,
                "plan_not_read",
                format!("The plan cannot be read: {e}."),
            )
        })?;
        if plan.format != build::FORMAT {
            return Err(one(
                None,
                "plan_not_read",
                format!("The plan is not in the format {}.", build::FORMAT),
            ));
        }
        let at = build::folder_named(&self.opts.data_root, &plan.model.path);
        if !seat_protected::inside_roots(&at, std::slice::from_ref(&self.opts.data_root)) {
            return Err(MethodError::bad_params(
                "plan",
                "The article model is in a folder of the service's data folder.",
            ));
        }
        // Kept as every listing names it.
        raw["model"]["path"] = json!(build::named(&self.opts.data_root, &at));
        let mut problems = build::problems(&plan);
        let from = at.clone();
        let found = read(move || {
            hertzforge_article_model::ArticleModel::read(&at).map_err(|e| e.to_string())
        })
        .await
        .and_then(|r| r);
        // The setups are judged whatever the model is, so that all of it is said at once.
        let model = match found {
            Ok(m) if m.content_hash() == plan.model.content_hash => Some(m),
            other => {
                let message = match other {
                    Ok(_) => {
                        "The article model in that folder is not the one that was chosen.".into()
                    }
                    Err(e) => format!("The article model cannot be read: {e}."),
                };
                problems.push(Problem {
                    step: None,
                    reason: "model_not_read",
                    message,
                });
                None
            }
        };
        let mut curves = Vec::new();
        for (i, t) in plan.tests.iter().enumerate() {
            let played = build::played(&t.setup);
            let read = match self.series_setup(&played).await {
                Ok((setup, names)) => read(move || {
                    crate::series_predict::reference_curves(&setup, &|c| name_of(&names, c))
                })
                .await
                .and_then(|r| r),
                Err(e) => Err(e),
            };
            match read {
                Ok(c) => {
                    curves.push(c);
                    // What would stop the series later is not built into it.
                    for (_, message) in self.series_setup_stops(&played).await.0 {
                        problems.push(Problem {
                            step: Some(i),
                            reason: "would_stop",
                            message: format!("{}: {message}", t.name),
                        });
                    }
                }
                Err(e) => problems.push(Problem {
                    step: Some(i),
                    reason: "setup_not_read",
                    message: format!("{}: this setup cannot be used: {e}.", t.name),
                }),
            }
        }
        // A plan with no name is never built, and one that wants nothing else is judged to the
        // end: a person is told of all of it before they are told it is ready.
        let unnamed = plan.name.trim().is_empty();
        let Some(model) = model.filter(|_| problems.len() == usize::from(unnamed)) else {
            return Err(not_built(&problems));
        };
        if unnamed {
            plan.name = "Not named yet".to_owned();
        }
        let stamp = crate::random::record::utc_stamp(now_unix());
        let day = format!("{}-{}-{}", &stamp[..4], &stamp[4..6], &stamp[6..8]);
        let (series, revisions) = build::compose(&plan, &Model::of(&model), &curves, &day);
        // What the loader would refuse is refused here, before a file is written.
        if let Err(found) = Runner::new(&series) {
            problems.extend(found);
        }
        if !problems.is_empty() {
            return Err(not_built(&problems));
        }
        let data = self.opts.data_root.clone();
        let path = read(move || {
            let model = (from.as_path(), &model);
            build::write(&data, &plan.name, &raw, &series, &revisions, model)
        })
        .await
        .and_then(|r| r)
        .map_err(not_recorded)?;
        Ok(json!({"path": path}))
    }

    async fn series_new(&self, path: &str) -> Result<Ready, MethodError> {
        let prepared = crate::series_build::folder_named(&self.opts.data_root, path);
        let roots = [self.opts.data_root.clone(), self.opts.records_root()];
        if !seat_protected::inside_roots(&prepared, &roots) {
            return Err(MethodError::bad_params(
                "path",
                "A series is prepared in a folder of the service's data folder.",
            ));
        }
        let (parts, at) = (self.series_parts(), prepared.clone());
        let named = path.trim().trim_matches('/').to_owned();
        let none = if !prepared.is_dir() {
            Some(format!(
                "There is no folder \"{named}\" in the service's data folder."
            ))
        } else if !prepared.join(crate::series_record::GIVEN).is_file() {
            Some(format!(
                "The folder \"{named}\" holds no prepared series: it has no series.json."
            ))
        } else {
            None
        };
        let one = |reason, message: String| {
            bad_series(&[Problem {
                step: None,
                reason,
                message,
            }])
        };
        if let Some(why) = none.filter(|_| parts.in_files()) {
            return Err(one("series_unreadable", why));
        }
        let raw = read(move || parts.series(&at))
            .await
            .and_then(|r| r)
            .map_err(|e| one("series_unreadable", format!("It cannot be read: {e}.")))?;
        let mut runner = Runner::new(&raw).map_err(|p| bad_series(&p))?;
        let problems = self.series_problems(&runner).await;
        if !problems.is_empty() {
            return Err(bad_series(&problems));
        }
        let levels = self.series_levels(&runner).await;
        runner.set_table(self.series_table(&runner).await, now_unix());
        Ok(Ready {
            runner,
            levels,
            source: Source::Prepared(self.series_root(), prepared),
        })
    }

    /// Each test's levels in order, `[dB, seconds]`, the seconds null where a person steps it.
    async fn series_levels(&self, runner: &Runner) -> Vec<Value> {
        let mut all = Vec::new();
        for t in &runner.given().tests {
            all.push(match self.series_setup(&t.setup).await {
                Ok((s, _)) => sheet::levels(&s)
                    .into_iter()
                    .map(|(db, t)| json!([db, t]))
                    .collect(),
                Err(_) => Value::Null,
            });
        }
        all
    }

    async fn series_resumed(&self, name: &str, by: Actor) -> Result<Ready, MethodError> {
        let mut parts = Path::new(name).components();
        if !matches!(
            (parts.next(), parts.next()),
            (Some(Component::Normal(_)), None)
        ) {
            return Err(MethodError::bad_params(
                "resume",
                "\"resume\" is the name of a saved series' folder, as the list of saved series has it.",
            ));
        }
        let folder = self.series_root().join(name);
        // This service's own hold on it, when it is the one loaded.
        let mine = {
            let slot = self.series_slot();
            let l = slot.loaded.as_ref().filter(|l| l.folder == folder);
            l.map(|l| l.record.clone())
        };
        let opened = read(move || {
            let mine = mine.and_then(|r| lock(&r).in_use());
            SeriesRecord::open(&folder, mine)
        })
        .await
        .map_err(|e| refused("record_unreadable", e))?
        .map_err(|e| refused(e.reason, e.message))?;
        let now = now_unix();
        let mut runner = Runner::restore(&opened.state, now).map_err(|p| bad_series(&p))?;
        runner.interrupted(now);
        runner.set_table(self.series_table(&runner).await, now);
        // The reading of a check that the restart cut off is not in the series: its hold is.
        for why in self.series_open_holds(&runner, &opened.prepared).await {
            runner.say_at_stop(&why);
        }
        let levels = self.series_levels(&runner).await;
        Ok(Ready {
            runner,
            levels,
            source: Source::Saved(Box::new(opened), by),
        })
    }

    /// The holds that stand on what the tests still to run use, in words.
    async fn series_open_holds(&self, runner: &Runner, prepared: &Path) -> Vec<String> {
        let mut out: Vec<String> = Vec::new();
        for i in runner.to_show() {
            let kept = runner.kept(i);
            let raw = kept.map_or(&runner.given().tests[i].setup, |k| &k.tailored.setup);
            let Ok((setup, _, _, ctx)) = self.mimo_check(raw).await else {
                continue;
            };
            let (root, parts) = (self.opts.data_root.clone(), self.series_parts());
            let (at, hash) = (prepared.to_owned(), runner.model_hash().map(str::to_owned));
            let found = read(move || {
                let model = hash.and_then(|h| parts.model(&at, &h).ok());
                crate::mimo::adapter::held_on(&root, model.as_deref(), &setup, &ctx)
            });
            for w in found.await.unwrap_or_else(|e| vec![e]) {
                let (_, words) = open_hold(&w);
                if !out.contains(&words) {
                    out.push(words);
                }
            }
        }
        out
    }

    /// What the runner cannot see for itself: that this service carries the tests out, and
    /// that each issued reference is the one its setup plays.
    async fn series_problems(&self, runner: &Runner) -> Vec<Problem> {
        let mut out = Vec::new();
        for (i, t) in runner.given().tests.iter().enumerate() {
            let mut say = |reason, message: String| {
                out.push(Problem {
                    step: Some(i),
                    reason,
                    message,
                });
            };
            if t.module != MODULE {
                say(
                    "module_not_carried_out",
                    format!(
                        "{} is a {} test, and a series carries out MIMO Random tests only.",
                        t.name, t.module
                    ),
                );
                continue;
            }
            if let Some((reason, message)) = self.series_not_the_issued(t).await {
                say(reason, message);
            }
        }
        out
    }

    /// Whether the reference `t`'s setup plays, at the gauges the channel table has now, is not
    /// the issued one.
    async fn series_not_the_issued(
        &self,
        t: &crate::series::given::Test,
    ) -> Option<(&'static str, String)> {
        let curves = match self.series_setup(&t.setup).await {
            Ok((setup, names)) => read(move || {
                crate::series_predict::reference_curves(&setup, &|c| name_of(&names, c))
            })
            .await
            .and_then(|r| r),
            Err(e) => Err(e),
        };
        let curves = match curves {
            Ok(c) => c,
            Err(e) => {
                let message = format!("{}'s setup cannot be read: {e}.", t.name);
                return Some(("setup_not_read", message));
            }
        };
        let same = curves.len() == t.issued.len()
            && curves.iter().all(|c| {
                t.issued.iter().any(|w| {
                    w.gauge == c.gauge
                        && w.frequency_hz == c.frequency_hz
                        && w.psd
                            .iter()
                            .zip(&c.psd)
                            .all(|(a, b)| (a - b).abs() <= 1e-9 * a.abs().max(b.abs()))
                })
            });
        (!same).then(|| {
            let message = format!(
                "{}'s issued reference is not the one its setup plays, gauge by gauge and line by \
                 line.",
                t.name
            );
            ("issued_not_the_reference", message)
        })
    }

    /// A setup as a run reads it, and each channel's gauge by the channel table.
    async fn series_setup(&self, raw: &Value) -> Result<(MimoSetup, Vec<(u32, String)>), String> {
        let (table, kind) = {
            let inner = self.inner.lock().await;
            (inner.table.table.clone(), inner.stations.selected().kind())
        };
        let names = table
            .channels
            .iter()
            .map(|c| {
                let name = match (c.analysis.node, c.analysis.direction.as_str()) {
                    (Some(n), d) if !d.is_empty() => format!("{n}{d}"),
                    _ => c.description.clone(),
                };
                (c.index, name)
            })
            .collect();
        let raw = raw.clone();
        let (setup, report) = self
            .with_catalog(move |cat| {
                let lookup = |id: &str| cat.entry(id).map(|e| crate::laws::law_info(&e));
                let ctx = SetupContext {
                    table: &table,
                    selected_kind: kind,
                    law: &lookup,
                };
                setup::parse(&raw, &ctx)
            })
            .await
            .map_err(|e| e.message)?;
        if let Some(e) = report.errors.first() {
            return Err(e.message.trim_end_matches('.').to_owned());
        }
        Ok((setup, names))
    }

    // ---- what a person does -------------------------------------------------------------

    /// Do `act` to the loaded series, record it, and carry the series on if it now runs.
    ///
    /// The call may have waited for another, or for a run to stop, since it was let in: who
    /// holds the seat is asked again.
    async fn series_act(
        self: &Arc<Self>,
        conn: &Conn,
        what: &str,
        act: impl Fn(&mut Runner, f64) -> Result<(), Refused>,
    ) -> Result<(), MethodError> {
        self.series_person(conn, what).await?;
        let lease = self.inner.lock().await.session.lease_of(conn.id);
        let (svc, page) = (self.clone(), conn.clone());
        let work = self
            .series_commit(act, move |s| {
                s.loaded
                    .as_mut()
                    .is_some_and(|l| svc.series_goes_on(l, &page, lease))
            })
            .await?;
        if !work {
            self.series_show().await;
        }
        self.series_changed();
        Ok(())
    }

    /// Whose act it was, and the task that carries steps out when the series runs now.
    fn series_goes_on(
        self: &Arc<Self>,
        l: &mut Loaded,
        conn: &Conn,
        lease: Option<String>,
    ) -> bool {
        l.owner = Some(conn.clone());
        l.lease = lease;
        l.pages.clear();
        let work = l.runner.state() == State::Running && !l.working;
        if work {
            l.working = true;
            l.stop.send_replace(false);
            let svc = self.clone();
            tokio::spawn(async move { svc.series_work().await });
        }
        work
    }

    /// Do `act` to the loaded series and write it, or neither; then `then`. Refused, nothing was
    /// done. The slot is free while the record is written, so a stop never waits for it: one
    /// asked for meanwhile is taken right after the act. A caller that goes away changes nothing.
    async fn series_commit<T: Send + 'static>(
        self: &Arc<Self>,
        act: impl Fn(&mut Runner, f64) -> Result<(), Refused>,
        then: impl FnOnce(&mut Slot) -> T + Send + 'static,
    ) -> Result<T, MethodError> {
        let (record, after) = {
            let mut slot = self.series_slot();
            let l = slot.loaded.as_mut().ok_or_else(no_series)?;
            if l.releasing == Some(true) {
                return Err(stopped_meanwhile(""));
            }
            let mut after = l.runner.clone();
            act(&mut after, now_unix()).map_err(by_rule)?;
            l.acting = Some(Vec::new());
            (l.record.clone(), after)
        };
        let svc = self.clone();
        read(move || {
            let mut kept = lock(&record);
            let saved = kept.save(&after, now_unix());
            let mut slot = svc.series_slot();
            let ours = slot.loaded.as_mut();
            let Some(l) = ours.filter(|l| Arc::ptr_eq(&l.record, &record)) else {
                return Err("the series was put down meanwhile".to_owned());
            };
            if saved.is_ok() {
                l.runner = after;
            }
            let done = saved.map(|()| then(&mut slot));
            let stopped = slot
                .loaded
                .as_mut()
                .is_some_and(|l| l.take_stops(now_unix()));
            drop(slot);
            if stopped {
                svc.series_save_later();
            }
            done
        })
        .await
        .and_then(|r| r)
        .map_err(not_recorded)
    }

    /// `series.sign`.
    pub(super) async fn series_sign(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["digest", "operator", "untouched"])?;
        let seat = self.series_person(conn, "Signing a series").await?;
        let by = signer(params, seat, true)?;
        let _one = self.series_acts.lock().await;
        self.series_at_rest().await?;
        let digest = protocol::named_str(params, "digest")?.ok_or_else(|| {
            MethodError::bad_params("digest", "Name what is signed (\"digest\").")
        })?;
        let untouched = untouched_of(params)?;
        self.series_may_run().await?;
        if !self.series_show().await {
            self.series_changed();
            return Err(refused(
                "not_what_is_signed",
                "What is shown of the series has changed since it was read, for example with the \
                 channel table. Read it again.",
            ));
        }
        let sheet = {
            let slot = self.series_slot();
            match slot.loaded.as_ref().and_then(|l| l.sheet.clone()) {
                Some((_, Ok(sheet))) => sheet,
                Some((_, Err(why))) => {
                    return Err(refused(
                        "not_shown",
                        format!("What cannot be shown is not signed. {why}"),
                    ))
                }
                None => Value::Null,
            }
        };
        let ahead = {
            let slot = self.series_slot();
            let l = slot.loaded.as_ref();
            l.and_then(|l| l.ahead.clone()).map_or(vec![], |(_, w)| w)
        };
        if !ahead.is_empty() {
            self.series_changed();
            let said: Vec<String> = ahead.iter().map(stop_words).collect();
            return Err(refused(
                "would_stop",
                format!(
                    "This series would stop, so it is not signed until that is put right. {}",
                    said.join(" ")
                ),
            )
            .with_detail(json!({"would_stop": ahead})));
        }
        self.series_act(conn, "Signing a series", |r, now| {
            r.sign_shown(&by, digest, sheet.clone(), now)?;
            untouched
                .iter()
                .try_for_each(|why| r.declare_untouched(&by, why, now))
        })
        .await?;
        Ok(self.series_status())
    }

    /// `series.decline`: a person does not sign, the whole or (`test`) one test's revision.
    pub(super) async fn series_decline(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["operator", "test", "reason"])?;
        let seat = self.series_person(conn, "Declining to sign").await?;
        let by = signer(params, seat, true)?;
        let test = protocol::named_str(params, "test")?;
        let reason = protocol::named_str(params, "reason")?.unwrap_or("");
        let _one = self.series_acts.lock().await;
        self.series_at_rest().await?;
        self.series_act(conn, "Declining to sign", |r, now| {
            r.decline(&by, test, reason, now)
        })
        .await?;
        Ok(self.series_status())
    }

    /// `series.unload`: a person puts the series down. It stays saved as it is.
    pub(super) async fn series_unload(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["operator", "reason"])?;
        let seat = self.series_person(conn, "Putting a series down").await?;
        let by = signer(params, seat, true)?;
        let reason = protocol::named_str(params, "reason")?.unwrap_or("");
        let _one = self.series_acts.lock().await;
        self.series_at_rest().await?;
        {
            let slot = self.series_slot();
            let l = slot.loaded.as_ref().ok_or_else(no_series)?;
            if l.guards() {
                return Err(refused(
                    "series_running",
                    if l.runner.stopped().is_some() {
                        "The series is stopped with its test's run held. Release the stop first, \
                         for example with End the Series."
                    } else {
                        "The series is under way. Stop it first."
                    },
                ));
            }
        }
        self.series_commit(|r, now| r.put_down(&by, reason, now), |s| s.loaded = None)
            .await?;
        self.series_changed();
        Ok(self.series_status())
    }

    /// `series.start`.
    pub(super) async fn series_start(self: &Arc<Self>, conn: &Conn) -> Result<Value, MethodError> {
        let by = self.series_person(conn, "Starting a series").await?;
        let _one = self.series_acts.lock().await;
        self.series_at_rest().await?;
        self.series_may_run().await?;
        self.series_act(conn, "Starting a series", |r, now| r.start(&by.who, now))
            .await?;
        Ok(self.series_status())
    }

    /// `series.read`: the loaded series whole, with every stop it made; with `test`, that
    /// test's issued and tailored references.
    pub(super) fn series_read(&self, params: &Map<String, Value>) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["test"])?;
        let test = protocol::named_str(params, "test")?;
        let slot = self.series_slot();
        let l = slot.loaded.as_ref().ok_or_else(no_series)?;
        match test {
            None => {
                let mut v = l.runner.read_whole();
                v["folder"] = json!(l.folder.file_name().map(|n| n.to_string_lossy()));
                v["path"] = json!(l.folder.to_string_lossy());
                Ok(v)
            }
            Some(t) => l.runner.curves(t).ok_or_else(|| {
                refused("no_such_test", format!("The series has no test named {t}."))
            }),
        }
    }

    /// `series.propose`: an agent's proposal at a stop. A person decides on it.
    pub(super) async fn series_propose(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["choice", "reason"])?;
        let by = match &conn.agent {
            Some(c) => Actor::Agent(c.name.clone()),
            None => Actor::Person(
                self.inner
                    .lock()
                    .await
                    .session
                    .client_name(conn.id, &conn.peer),
            ),
        };
        let choice = protocol::named_str(params, "choice")?
            .and_then(Choice::from_name)
            .ok_or_else(|| {
                MethodError::bad_params("choice", "Name one of the stop's releases (\"choice\").")
            })?;
        let reason = protocol::named_str(params, "reason")?.unwrap_or("");
        let _one = self.series_acts.lock().await;
        self.series_note(|r, now| r.propose(&by, choice, reason, now))
            .await
    }

    /// `series.put_aside`: a person's no to a proposal. The stop stays.
    pub(super) async fn series_put_aside(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["proposal", "reason", "operator"])?;
        let seat = self.series_person(conn, "Putting a proposal aside").await?;
        let by = signer(params, seat, true)?;
        let proposal = seq_of(params, "proposal")?.ok_or_else(|| {
            MethodError::bad_params("proposal", "Name the proposal by its entry (\"proposal\").")
        })?;
        let reason = protocol::named_str(params, "reason")?.unwrap_or("");
        let _one = self.series_acts.lock().await;
        self.series_person(conn, "Putting a proposal aside").await?;
        self.series_note(|r, now| r.put_aside(&by, proposal, reason, now))
            .await
    }

    /// Write something into the record that carries nothing on.
    async fn series_note(
        self: &Arc<Self>,
        act: impl Fn(&mut Runner, f64) -> Result<(), Refused>,
    ) -> Result<Value, MethodError> {
        self.series_commit(act, |_| ()).await?;
        self.series_changed();
        Ok(self.series_status())
    }

    /// `run.judge`: whether a finished run met its pass conditions, in a series or not. The
    /// run is `folder`, or the last one of `module`.
    pub(super) async fn run_judge(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["folder", "module", "parameters"])?;
        let asked = match params.get("parameters") {
            None | Some(Value::Null) => Map::new(),
            Some(Value::Object(p)) => p.clone(),
            Some(_) => {
                return Err(MethodError::bad_params(
                    "parameters",
                    "\"parameters\" is an object: the pass conditions.",
                ))
            }
        };
        judgment::Terms::read(&asked).map_err(|e| MethodError::bad_params("parameters", e))?;
        let folder = match (
            protocol::named_str(params, "folder")?,
            protocol::named_str(params, "module")?,
        ) {
            (Some(f), None) => {
                let at = self.opts.records_root().join(f);
                let roots = [self.opts.data_root.clone(), self.opts.records_root()];
                if !seat_protected::inside_roots(&at, &roots) {
                    return Err(MethodError::bad_params(
                        "folder",
                        "A run's folder is one of the station's records.",
                    ));
                }
                at
            }
            (None, Some(m)) => {
                let last = self
                    .run_outcome(conn, &self::params([("module", json!(m))]))
                    .await?;
                match last["folder"].as_str() {
                    Some(f) => PathBuf::from(f),
                    None => {
                        return Err(refused(
                            "no_run",
                            format!("{m} has no recorded run to judge."),
                        ))
                    }
                }
            }
            _ => {
                return Err(MethodError::bad_params(
                    "folder",
                    "Name the run's folder (\"folder\") or the module whose last run it is \
                     (\"module\"), one of them.",
                ))
            }
        };
        let at = folder.clone();
        let mut v = read(move || judged(&at, &asked))
            .await
            .map_err(|e| MethodError::new(ErrorCode::Internal, e))?;
        v["folder"] = json!(folder.display().to_string());
        Ok(v)
    }

    /// `series.stop`: anybody's, at any time. A run under way gets its controlled stop.
    pub(super) async fn series_stop(self: &Arc<Self>, conn: &Conn) -> Result<Value, MethodError> {
        let by = match &conn.agent {
            Some(c) => Actor::Agent(c.name.clone()),
            None => {
                let inner = self.inner.lock().await;
                Actor::Person(inner.session.client_name(conn.id, &conn.peer))
            }
        };
        // The run is told first. A stop is taken whether or not it can be recorded, and it does
        // not wait for that.
        let new = {
            let mut slot = self.series_slot();
            let l = slot.loaded.as_mut().ok_or_else(no_series)?;
            let now = now_unix();
            let said = l.runner.decisions().len();
            if let Some(asked) = l.acting.as_mut() {
                asked.push(by);
            } else {
                match l.runner.stop(&by, now) {
                    // The person's release has yet to stop or go on with the held run. The
                    // series is stopped, and it stays so.
                    StopAnswer::NotRunning if l.releasing.is_some() => {
                        l.runner.stop_release(&by, now);
                        l.releasing = Some(true);
                    }
                    StopAnswer::NotRunning => {
                        return Err(refused("not_running", "No series is under way."))
                    }
                    StopAnswer::Stopped => {}
                    StopAnswer::AfterThisStep => {
                        l.stop.send_replace(true);
                    }
                }
            }
            l.runner.decisions().len() > said
        };
        if new {
            self.series_save_later();
        }
        self.series_changed();
        Ok(self.series_status())
    }

    /// `series.release`: a person's decision at a stop. Going on at a check whose run waits
    /// to be acknowledged is that acknowledgment.
    pub(super) async fn series_release(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(
            params,
            &["choice", "reason", "operator", "proposal", "untouched"],
        )?;
        let seat = self.series_person(conn, "Releasing a stop").await?;
        let _one = self.series_acts.lock().await;
        self.series_at_rest().await?;
        let choice = protocol::named_str(params, "choice")?
            .and_then(Choice::from_name)
            .ok_or_else(|| {
                MethodError::bad_params("choice", "Name one of the stop's releases (\"choice\").")
            })?;
        let reason = protocol::named_str(params, "reason")?
            .unwrap_or("")
            .to_owned();
        let untouched = untouched_of(params)?;
        // Going on after a stop somebody asked for needs no reason, and no name.
        let named = choice != Choice::Resume || untouched.is_some();
        let by = signer(params, seat, named)?;
        let proposal = seq_of(params, "proposal")?;
        if choice != Choice::End {
            self.series_may_run().await?;
        }
        let act = |r: &mut Runner, now: f64| {
            r.release_with(&by, choice, &reason, proposal, now)?;
            untouched
                .iter()
                .try_for_each(|why| r.declare_untouched(&by, why, now))
        };
        // Refused before anything is done to a held run, or written.
        let (rule, held) = {
            let slot = self.series_slot();
            let l = slot.loaded.as_ref().ok_or_else(no_series)?;
            act(&mut l.runner.clone(), now_unix()).map_err(by_rule)?;
            (
                l.runner.stopped().map(|s| s.rule),
                l.held.clone().filter(|h| h.live),
            )
        };
        let first = self
            .series_release_first(conn, choice, rule, held.as_ref())
            .await?;
        if let Some(l) = self.series_slot().loaded.as_mut() {
            l.releasing = Some(false);
        }
        let done = match first {
            None => self.series_act(conn, "Releasing a stop", act).await,
            Some(first) => {
                let given = |r: &mut Runner, now: f64| {
                    act(&mut r.clone(), now)?;
                    r.release_given(&by, choice, &reason, proposal, first.words(), now)
                };
                match self.series_commit(given, |_| ()).await {
                    Ok(()) => {
                        self.series_release_held(conn, first, &reason, &by, act)
                            .await
                    }
                    Err(e) => Err(e),
                }
            }
        };
        if let Some(l) = self.series_slot().loaded.as_mut() {
            l.releasing = None;
        }
        self.series_changed();
        done?;
        Ok(self.series_status())
    }

    /// What a release does first to the run held at the stop.
    async fn series_release_first(
        self: &Arc<Self>,
        conn: &Conn,
        choice: Choice,
        rule: Option<Rule>,
        held: Option<&Held>,
    ) -> Result<Option<First>, MethodError> {
        let Some(h) = held else {
            return Ok(None);
        };
        Ok(match self.series_run_status(conn, h).await {
            None => {
                self.series_run_over(&h.run_id);
                None
            }
            Some(_) if choice != Choice::GoOn => Some(First::End),
            Some(_) if rule == Some(Rule::RunHeld) => {
                return Err(refused(
                    "run_held",
                    "The test is still held. Take it on or stop it on the MIMO Random screen \
                     first.",
                ))
            }
            Some(st) if st["model"]["waiting"] == "acknowledge" => Some(First::Acknowledge),
            Some(_) => None,
        })
    }

    /// Carry a release out that is in the record already: `first` to the held run, then the
    /// release (`act`). When one of them fails, the series stays stopped, and the record and the
    /// reply say what was done and what was not.
    async fn series_release_held(
        self: &Arc<Self>,
        conn: &Conn,
        first: First,
        reason: &str,
        by: &Signer,
        act: impl Fn(&mut Runner, f64) -> Result<(), Refused>,
    ) -> Result<(), MethodError> {
        const NOTHING: &str = "Nothing was done to the held run, and its hold is still open.";
        const ENDED: &str = "The held run was ended. Its hold is still open, and the series stays \
                             stopped.";
        self.series_still_released(conn)
            .await
            .map_err(|e| self.series_not_released(e, NOTHING))?;
        let lease = self.inner.lock().await.session.lease_of(conn.id);
        match first {
            First::End => {
                if let Err(e) = self.series_end_held(conn).await {
                    let said =
                        "The held run was asked to stop and is not known to have ended. Its \
                                hold is still open, and the series stays stopped.";
                    return Err(self.series_not_released(e, said));
                }
                self.series_still_released(conn)
                    .await
                    .map_err(|e| self.series_not_released(e, ENDED))?;
            }
            First::Acknowledge => {
                // From here a stop is taken after the release, not instead of it.
                {
                    let mut slot = self.series_slot();
                    let l = slot.loaded.as_mut().ok_or_else(no_series)?;
                    if l.releasing == Some(true) {
                        return Err(stopped_meanwhile(NOTHING));
                    }
                    l.acting = Some(Vec::new());
                }
                let p = params([
                    ("reason", json!(reason)),
                    ("operator", json!(by.who.name())),
                ]);
                if let Err(e) = self
                    .series_call(conn, "mimo_random.model.acknowledge", &p)
                    .await
                {
                    if let Some(l) = self.series_slot().loaded.as_mut() {
                        l.take_stops(now_unix());
                    }
                    return Err(self.series_not_released(e, NOTHING));
                }
            }
        }
        let done = {
            let mut slot = self.series_slot();
            let l = slot.loaded.as_mut().ok_or_else(no_series)?;
            if l.releasing == Some(true) {
                Err(stopped_meanwhile(ENDED))
            } else {
                let done = act(&mut l.runner, now_unix()).map_err(by_rule);
                let work = done.is_ok() && self.series_goes_on(l, conn, lease);
                l.take_stops(now_unix());
                done.map(|()| work)
            }
        };
        self.series_save_later();
        let work = done?;
        if !work {
            // Signed again first, or over: nothing goes on from this hold.
            if let Err(e) = self.series_end_held(conn).await {
                eprintln!("series: the held run: {}", e.message);
            }
            self.series_show().await;
        }
        Ok(())
    }

    /// Whether the release under way may go on: the person still has the seat, and nobody asked
    /// for a stop since.
    async fn series_still_released(&self, conn: &Conn) -> Result<(), MethodError> {
        self.series_person(conn, "Releasing a stop").await?;
        match self.series_slot().loaded.as_ref().map(|l| l.releasing) {
            Some(Some(true)) => Err(stopped_meanwhile("")),
            Some(_) => Ok(()),
            None => Err(no_series()),
        }
    }

    /// `e`, with what was done of the release that it ended, which the record gets too.
    fn series_not_released(self: &Arc<Self>, mut e: MethodError, said: &str) -> MethodError {
        e.message = format!("{} {said}", e.message);
        // A stop that somebody asked for is in the record as that.
        if e.reason != Some("stopped_meanwhile") {
            if let Some(l) = self.series_slot().loaded.as_mut() {
                l.runner.release_not_done(&e.message, now_unix());
            }
            self.series_save_later();
        }
        e
    }

    // ---- carrying steps out -------------------------------------------------------------

    /// [`Service::call`] behind a box, as the series' own.
    fn series_call<'a>(
        self: &'a Arc<Self>,
        conn: &'a Conn,
        method: &'a str,
        params: &'a Map<String, Value>,
    ) -> CallFuture<'a> {
        Box::pin(SERIES.scope((), async move {
            let conn = self.series_page(conn);
            self.call(&conn, method, params).await
        }))
    }

    /// `conn`, or the connection its page came back on.
    fn series_page(&self, conn: &Conn) -> Conn {
        self.series_slot()
            .loaded
            .as_ref()
            .filter(|l| l.pages.contains(&conn.id))
            .and_then(|l| l.owner.clone())
            .unwrap_or_else(|| conn.clone())
    }

    /// A person claimed control with the lease `presented` and holds it under `lease` now.
    /// When it is the page the series goes on for, the series goes on for its new connection.
    pub(super) fn series_page_back(&self, conn: &Conn, presented: Option<&str>, lease: &str) {
        let mut slot = self.series_slot();
        let Some(l) = slot.loaded.as_mut() else {
            return;
        };
        let Some(was) = l.owner.as_ref().map(|o| o.id) else {
            return;
        };
        if presented.is_some() && presented == l.lease.as_deref() {
            if was != conn.id {
                l.pages.push(was);
                l.owner = Some(conn.clone());
            }
            l.lease = Some(lease.to_owned());
        }
    }

    /// The connection a step that is due is carried out on, or why there is none. A page whose
    /// connection dropped is waited for as long as its seat is kept.
    async fn series_in_control(&self, stop: &mut watch::Receiver<bool>) -> Result<Conn, String> {
        loop {
            let owner = self
                .series_slot()
                .loaded
                .as_ref()
                .and_then(|l| l.owner.clone());
            {
                let inner = self.inner.lock().await;
                let s = &inner.session;
                match owner {
                    Some(o) if s.is_controller(o.id) => return Ok(o),
                    _ if s.holder().is_some() && s.holder_conn().is_none() && !*stop.borrow() => {}
                    _ => return Err(unattended(s.holder())),
                }
            }
            look(stop).await;
        }
    }

    /// Carry the series on until it needs a person or is over.
    async fn series_work(self: Arc<Self>) {
        let (conn, unwritten) = loop {
            self.series_retable().await;
            let next = {
                let mut slot = self.series_slot();
                let Some(l) = slot.loaded.as_mut() else {
                    return;
                };
                let next = l.runner.begin();
                let Some(conn) = l.owner.clone() else {
                    l.working = false;
                    return;
                };
                match next {
                    Next::Act(act) => Ok((act, l.stop.subscribe())),
                    _ => Err(conn),
                }
            };
            // Under way on disk before it is carried out.
            let saved = self.series_save().await;
            let (act, stop) = match next {
                Ok(due) => due,
                Err(conn) => break (conn, saved.err()),
            };
            let act = saved.map(|()| act);
            self.series_changed();
            let outcome = match act {
                Ok(act) => self.series_attended(&act, stop).await,
                Err(e) => failed(format!(
                    "The series' record could not be written, so the step was not carried out: {e}"
                )),
            };
            self.series_answer(outcome).await;
        };
        self.series_show().await;
        self.series_changed();
        self.series_rest(&conn, unwritten).await;
    }

    /// Carry a step out for the person in control. With nobody in control when it is due, or
    /// when a call of it needed them, it is not carried out and says why.
    async fn series_attended(
        self: &Arc<Self>,
        act: &Act,
        mut stop: watch::Receiver<bool>,
    ) -> Outcome {
        let conn = match self.series_in_control(&mut stop).await {
            Ok(conn) => conn,
            Err(why) => return Outcome::Unattended { why },
        };
        let outcome = self.series_carry_out(&conn, act, stop).await;
        if !seat_was_lost(&outcome) {
            return outcome;
        }
        let holder = self.inner.lock().await.session.holder().map(str::to_owned);
        Outcome::Unattended {
            why: unattended(holder.as_deref()),
        }
    }

    /// Give the runner a step's outcome, record it, and note it in a run that is live.
    async fn series_answer(self: &Arc<Self>, outcome: Outcome) {
        let (name, new) = {
            let mut slot = self.series_slot();
            let Some(l) = slot.loaded.as_mut() else {
                return;
            };
            let now = now_unix();
            let had = l.runner.decisions().len();
            if let Err(r) = l.runner.answer(outcome, now) {
                // The executor answered another step: the series stops and says so.
                let why = format!("{} ({})", r.message, r.reason);
                if let Err(r) = l.runner.answer(failed(why), now) {
                    eprintln!("series: {}", r.message);
                }
            }
            (
                l.runner.given().name.clone(),
                l.runner.decisions()[had..].to_vec(),
            )
        };
        if let Err(e) = self.series_save().await {
            eprintln!("series record: {e}");
        }
        let inner = self.inner.lock().await;
        for d in new {
            sequence_note_module(
                &inner,
                MODULE,
                format!("series {name}: {} ({})", d.did, d.rule),
                json!({"action": "series", "series": name, "entry": d.seq, "step": d.step,
                       "test": d.test, "rule": d.rule, "by": d.by}),
            );
        }
        drop(inner);
        self.series_changed();
    }

    /// The series waits or is over: a held run nobody can go on with is stopped, and a
    /// person is told, also when the record could not take what happened (`unwritten`).
    async fn series_rest(self: &Arc<Self>, conn: &Conn, unwritten: Option<String>) {
        let (state, name, why, keep) = {
            let slot = self.series_slot();
            let Some(l) = slot.loaded.as_ref() else {
                return;
            };
            let stop = l.runner.stopped();
            (
                l.runner.state(),
                l.runner.given().name.clone(),
                stop.map(|s| s.why.join(" ")),
                stop.is_some_and(|s| keeps_run(s.rule)),
            )
        };
        if !keep {
            if let Err(e) = self.series_end_held(conn).await {
                eprintln!("series: the held run: {}", e.message);
            }
        }
        if let Some(l) = self.series_slot().loaded.as_mut() {
            l.working = false;
        }
        if let Some((what, text)) = rest_words(state, why, unwritten.as_deref()) {
            self.tell(
                crate::notify::Event::Person,
                format!("Hertzforge: series {name} {what}"),
                text,
                json!({"why": "series", "series": name, "state": state.name()}),
            );
        }
        self.series_changed();
    }

    fn series_held(&self) -> Option<Held> {
        self.series_slot().loaded.as_ref()?.held.clone()
    }

    fn series_hold_run(&self, held: Option<Held>) {
        let id = |h: &Option<Held>| h.as_ref().map(|h| h.run_id.clone());
        let other = {
            let mut slot = self.series_slot();
            let Some(l) = slot.loaded.as_mut() else {
                return;
            };
            let other = id(&l.held) != id(&held);
            l.held = held;
            other
        };
        // A screen tells the test's own run from the one before it by this.
        if other {
            self.series_changed();
        }
    }

    fn series_run_over(&self, run_id: &str) {
        if let Some(l) = self.series_slot().loaded.as_mut() {
            if let Some(h) = l.held.as_mut().filter(|h| h.run_id == run_id) {
                h.live = false;
            }
        }
    }

    /// A held run's status while it is live and still the module's run.
    async fn series_run_status(self: &Arc<Self>, conn: &Conn, held: &Held) -> Option<Value> {
        let (st, _) = self
            .series_call(conn, "mimo_random.status", &Map::new())
            .await
            .ok()?;
        (st["run_id"] == held.run_id.as_str()
            && !st["end"].is_object()
            && st["state"] != "finished")
            .then_some(st)
    }

    /// Stop the held run and wait for its end.
    async fn series_end_held(self: &Arc<Self>, conn: &Conn) -> Result<(), MethodError> {
        let Some(held) = self.series_held().filter(|h| h.live) else {
            return Ok(());
        };
        let until = Instant::now() + ENDS;
        let mut asked = false;
        while self.series_run_status(conn, &held).await.is_some() {
            if !asked {
                self.series_call(conn, "mimo_random.stop", &Map::new())
                    .await?;
                asked = true;
            }
            if Instant::now() >= until {
                return Err(refused(
                    "run_held",
                    "The held test did not stop. Stop it on the MIMO Random screen first.",
                ));
            }
            tokio::time::sleep(LOOK).await;
        }
        self.series_run_over(&held.run_id);
        Ok(())
    }

    async fn series_carry_out(
        self: &Arc<Self>,
        conn: &Conn,
        act: &Act,
        mut stop: watch::Receiver<bool>,
    ) -> Outcome {
        let (at, tests, identity) = {
            let slot = self.series_slot();
            let Some(l) = slot.loaded.as_ref() else {
                return failed("No series is loaded.");
            };
            let g = l.runner.given();
            (l.prepared.clone(), g.tests.clone(), g.identity.clone())
        };
        let parts = self.series_parts();
        let place = |name: &str| tests.iter().position(|t| t.name == name).unwrap_or(0);
        let done = match act {
            Act::FindModel {
                setup,
                ceiling_percent,
            } => {
                let (setup, ceiling) = (setup.clone(), *ceiling_percent);
                read(move || parts.find_model(&at, &setup, ceiling)).await
            }
            Act::TakeModel { content_hash } => {
                let hash = content_hash.clone();
                read(move || {
                    match parts
                        .model(&at, &hash)
                        .and_then(|f| crate::series_parts::report(&f))
                    {
                        Ok(m) => Outcome::Model(m),
                        Err(why) => failed(why),
                    }
                })
                .await
            }
            Act::Tailor { test, model_hash } => {
                let (i, hash) = (place(test), model_hash.clone());
                read(move || revision(parts.tailor(&at, i, &hash))).await
            }
            Act::ReadRevision { test } => {
                let i = place(test);
                read(move || revision(parts.revision(&at, i))).await
            }
            Act::Predict {
                test,
                module,
                setup,
                model_hash,
                level,
            } => {
                let digest = crate::approvals::digest(module, setup);
                let was = &tests[place(test)].setup;
                let both = match self.series_setup(setup).await {
                    Ok(s) => self.series_setup(was).await.map(|w| (s, w.0)),
                    Err(e) => Err(e),
                };
                let ((setup, names), was) = match both {
                    Ok(b) => b,
                    Err(e) => return failed(format!("The setup cannot be read: {e}")),
                };
                let (hash, level) = (model_hash.clone(), *level as usize);
                read(move || {
                    let predicted = parts.model(&at, &hash).and_then(|f| {
                        let model = ArticleModel::read(&f).map_err(|e| e.to_string())?;
                        crate::series_predict::predict(&setup, &was, digest, &model, level, &|c| {
                            name_of(&names, c)
                        })
                    });
                    match predicted {
                        Ok(prediction) => Outcome::Predicted { prediction },
                        Err(e) => failed(format!("The setup could not be predicted: {e}")),
                    }
                })
                .await
            }
            Act::Check {
                test,
                when,
                setup,
                model_hash,
                level,
                most,
                untouched,
                ..
            } => {
                let folder = {
                    let (at, hash, level) = (at.clone(), model_hash.clone(), *level as usize);
                    read(move || {
                        let folder = parts.model(&at, &hash)?;
                        let model = ArticleModel::read(&folder).map_err(|e| e.to_string())?;
                        let l = model.level(level).map_err(|e| e.to_string())?;
                        Ok::<_, String>((folder, l.reached.overall_db))
                    })
                    .await
                    .and_then(|r| r)
                };
                let (folder, overall_db) = match folder {
                    Ok(f) => f,
                    Err(e) => return failed(format!("The model cannot be read: {e}")),
                };
                let load = Load {
                    test,
                    setup,
                    folder: &folder,
                    model_hash,
                    level: *level,
                    overall_db,
                    identity: &identity,
                    untouched: untouched.as_ref(),
                };
                let checked = match when {
                    When::Before => self.series_check(conn, &load, *most, &mut stop).await,
                    When::After => self.series_check_after(conn, &load, *most, &mut stop).await,
                };
                Ok(match checked {
                    Ok((entry, shown)) => Outcome::Checked {
                        model_hash: model_hash.clone(),
                        entry,
                        shown,
                    },
                    Err(NoCheck::Ended { how, why }) => Outcome::CheckEnded { how, why },
                    Err(NoCheck::Failed(why)) => failed(why),
                })
            }
            Act::RunTest {
                test,
                setup_digest,
                start,
                ..
            } => {
                let i = place(test);
                Ok(self
                    .series_run(conn, &tests[i], setup_digest, *start, &mut stop)
                    .await)
            }
        };
        done.unwrap_or_else(failed)
    }

    /// A check before a test: the test's run, held at its check. A repeat is another burst of
    /// the same run.
    async fn series_check(
        self: &Arc<Self>,
        conn: &Conn,
        load: &Load<'_>,
        most: Start,
        stop: &mut watch::Receiver<bool>,
    ) -> Result<(Entry, Value), NoCheck> {
        let digest = crate::approvals::digest(MODULE, load.setup);
        if let Some(h) = self
            .series_held()
            .filter(|h| h.live && h.test == load.test && h.setup_digest == digest)
        {
            // The runner asks again only for a burst that could not be judged.
            if self.series_run_status(conn, &h).await.is_some() {
                return self.series_entry(conn, h, "before_test", stop).await;
            }
        }
        let held = self
            .series_begin(conn, load, most, true, digest, stop)
            .await?;
        self.series_entry(conn, held, "before_test", stop).await
    }

    /// A check after a test: the one its run played as it ended, or, when there is none
    /// left, a run of its own that is stopped once it has checked.
    async fn series_check_after(
        self: &Arc<Self>,
        conn: &Conn,
        load: &Load<'_>,
        most: Start,
        stop: &mut watch::Receiver<bool>,
    ) -> Result<(Entry, Value), NoCheck> {
        if let Some(h) = self.series_held().filter(|h| h.test == load.test) {
            self.series_hold_run(None);
            let (st, _) = self
                .series_call(conn, "mimo_random.status", &Map::new())
                .await
                .map_err(|e| words("mimo_random.status", &e))?;
            let after = st["model"]["checks"].as_array().and_then(|c| {
                c.iter()
                    .skip(h.taken)
                    .find(|c| c["kind"] == "after_test")
                    .cloned()
            });
            if let Some(c) = after.filter(|_| st["run_id"] == h.run_id.as_str()) {
                let shown = check_shown(&st, &c);
                return Ok((ledger_entry(&st, &c).await?, shown));
            }
        }
        let digest = crate::approvals::digest(MODULE, load.setup);
        let held = self
            .series_begin(conn, load, most.min(Start::Step), false, digest, stop)
            .await?;
        let entry = self.series_entry(conn, held, "before_test", stop).await;
        match self.series_end_held(conn).await {
            Ok(()) => self.series_hold_run(None),
            // What was read stands, whatever becomes of the run after it.
            Err(e) if entry.is_ok() => eprintln!("series: the held run: {}", e.message),
            Err(e) => return Err(e.message.into()),
        }
        entry
    }

    /// Set the test up, load the model and start: the run goes to its check and waits.
    async fn series_begin(
        self: &Arc<Self>,
        conn: &Conn,
        load: &Load<'_>,
        most: Start,
        check_after: bool,
        setup_digest: String,
        stop: &watch::Receiver<bool>,
    ) -> Result<Held, String> {
        let asked = || (*stop.borrow()).then_some("The check was stopped before it began.");
        if let Some(why) = asked() {
            return Err(why.into());
        }
        self.series_hold_run(None);
        let setup = params([("setup", load.setup.clone())]);
        let (answer, _) = self
            .series_call(conn, "mimo_random.setup", &setup)
            .await
            .map_err(|e| words("mimo_random.setup", &e))?;
        if seat::has_warnings(&answer, &Value::Null) {
            return Err(format!(
                "The pre-run checks of {} warn, so nothing was started: {}",
                load.test,
                warning_words(&answer)
            ));
        }
        let model = |mode: Start| {
            let mut p = params([
                ("path", json!(load.folder.display().to_string())),
                ("content_hash", json!(load.model_hash)),
                ("mode", json!(mode.mode().name())),
                ("identity", load.identity.clone()),
                ("check_after", json!(check_after)),
            ]);
            if let Some(db) = load.overall_db {
                p.insert("level".into(), json!({"overall_db": db}));
            }
            if let Some(w) = load.untouched {
                p.insert("untouched".into(), json!({"reason": w.reason}));
                p.insert("operator".into(), json!(w.by));
            }
            p
        };
        let mut loaded = self
            .series_call(conn, "mimo_random.model.load", &model(most))
            .await;
        // The module knows more that keeps a test from starting at level than the runner
        // does. The test then starts lower, never higher.
        if most == Start::AtLevel
            && loaded
                .as_ref()
                .is_err_and(|e| e.reason == Some("start_at_level_refused"))
        {
            loaded = self
                .series_call(conn, "mimo_random.model.load", &model(Start::Step))
                .await;
        }
        let (answer, _) = loaded.map_err(|e| words("mimo_random.model.load", &e))?;
        if answer["model"]["level"]["index"] != load.level {
            return Err(format!(
                "The module read level {} of the model, and the test was tailored to level {}.",
                answer["model"]["level"]["index"], load.level
            ));
        }
        self.series_not_as_signed().await?;
        if let Some(why) = asked() {
            return Err(why.into());
        }
        self.series_call(conn, "mimo_random.start", &Map::new())
            .await
            .map_err(|e| words("mimo_random.start", &e))?;
        let (st, _) = self
            .series_call(conn, "mimo_random.status", &Map::new())
            .await
            .map_err(|e| words("mimo_random.status", &e))?;
        let held = Held {
            run_id: st["run_id"].as_str().unwrap_or_default().to_owned(),
            test: load.test.to_owned(),
            setup_digest,
            taken: 0,
            live: true,
        };
        self.series_hold_run(Some(held.clone()));
        Ok(held)
    }

    /// The run's next check, once it is read. The burst is asked for when the run waits for
    /// one.
    async fn series_entry(
        self: &Arc<Self>,
        conn: &Conn,
        held: Held,
        kind: &str,
        stop: &mut watch::Receiver<bool>,
    ) -> Result<(Entry, Value), NoCheck> {
        let mut asked = false;
        let from = Instant::now();
        // Since when it holds for something other than this check.
        let mut rests: Option<Instant> = None;
        // Why the run was ended from here.
        let mut ending: Option<Option<String>> = None;
        loop {
            let (st, _) = self
                .series_call(conn, "mimo_random.status", &Map::new())
                .await
                .map_err(|e| words("mimo_random.status", &e))?;
            if st["run_id"] != held.run_id.as_str() {
                self.series_run_over(&held.run_id);
                return Err(NoCheck::Failed(
                    "The run that was checking is no longer the module's.".into(),
                ));
            }
            let model = &st["model"];
            // A reading that was taken comes first, whatever ended the run since. A burst that
            // was ended before it was read is written as a check too and is no reading: what
            // ended the run is said then, as when it ends before its burst.
            if let Some(c) = model["checks"].as_array().and_then(|c| c.get(held.taken)) {
                let entry = ledger_entry(&st, c).await;
                let cut = |e: &Entry| e.action.note.as_deref() == Some(CUT_SHORT);
                if !entry.as_ref().is_ok_and(cut) {
                    self.series_hold_run(Some(Held {
                        taken: held.taken + 1,
                        live: ending.is_none(),
                        ..held.clone()
                    }));
                    if c["kind"] != kind {
                        return Err(
                            format!("The run answered a check of kind {}.", c["kind"]).into()
                        );
                    }
                    return Ok((entry?, check_shown(&st, c)));
                }
            }
            if st["end"].is_object() || st["state"] == "finished" {
                self.series_run_over(&held.run_id);
                if let Some(Some(why)) = ending {
                    return Err(NoCheck::Failed(why));
                }
                return Err(NoCheck::Ended {
                    how: st["end"]["outcome"].as_str().unwrap_or("?").to_owned(),
                    why: ended_words(&st).await,
                });
            }
            if ending.is_some() {
                return Err(NoCheck::Failed("The check's run did not end.".into()));
            }
            // A loaded model says it waits for its check from the start; the run takes one
            // only once it holds for it, after its noise is measured.
            let due = st["phase"] == "model_check" && model["waiting"] == "check";
            let now = Instant::now();
            rests = (st["state"] == "review" && !due && !asked).then(|| rests.unwrap_or(now));
            let because = if *stop.borrow() {
                Some(None)
            } else if st["state"] == "review" && st["phase"] == "gate_failed" {
                Some(Some(
                    "The run's identification did not pass its gates.".to_owned(),
                ))
            } else if now >= from + self.series_check_limit()
                || rests.is_some_and(|t| now >= t + ENDS)
            {
                Some(Some(format!(
                    "The check was not read in the time it has: its run was {}, and it was ended.",
                    st["phase"].as_str().unwrap_or("?").replace('_', " ")
                )))
            } else {
                None
            };
            if because.is_some() {
                // Looked at once more after it: the reading may have been taken meanwhile.
                self.series_end_held(conn).await.map_err(|e| e.message)?;
                ending = because;
                continue;
            }
            if due && !asked {
                asked = true;
                if let Err(why) = self.series_not_as_signed().await {
                    ending = Some(Some(why));
                    self.series_end_held(conn).await.map_err(|e| e.message)?;
                    continue;
                }
                self.series_call(conn, "mimo_random.model.check", &Map::new())
                    .await
                    .map_err(|e| words("mimo_random.model.check", &e))?;
            }
            look(stop).await;
        }
    }

    /// The test itself: the run held at its check goes on from its review hold to its end,
    /// and its recipes judge it.
    async fn series_run(
        self: &Arc<Self>,
        conn: &Conn,
        test: &crate::series::given::Test,
        setup_digest: &str,
        start: Start,
        stop: &mut watch::Receiver<bool>,
    ) -> Outcome {
        let not_started = |why: String| Outcome::NotStarted { why };
        let held = self
            .series_held()
            .filter(|h| h.live && h.test == test.name && h.setup_digest == setup_digest);
        let Some(mut held) = held else {
            return not_started("The run that was checked for this test is gone.".into());
        };
        let status = |svc: &Arc<Self>| {
            let (svc, conn) = (svc.clone(), conn.clone());
            async move {
                svc.series_call(&conn, "mimo_random.status", &Map::new())
                    .await
                    .map(|(st, _)| st)
                    .map_err(|e| words("mimo_random.status", &e))
            }
        };
        let mode = |st: &Value| {
            st["model"]["mode_in_force"]
                .as_str()
                .and_then(crate::mimo::model::Mode::from_name)
                .map(Start::of)
        };
        let folder = |st: &Value| st["record"]["folder"].as_str().map(str::to_owned);
        let mut proceeded = false;
        let mut asked = false;
        let mut highest = Start::Compare;
        // How long the module may take to go on from a check the rules have passed.
        let answers = Instant::now() + ENDS;
        let st = loop {
            let st = match status(self).await {
                Ok(st) => st,
                Err(e) => return failed(e),
            };
            if st["run_id"] != held.run_id.as_str() {
                self.series_run_over(&held.run_id);
                return failed("Another run took the place of this one.");
            }
            if st["end"].is_object() || st["state"] == "finished" {
                break st;
            }
            if *stop.borrow() && !asked {
                asked = true;
                if let Err(e) = self
                    .series_call(conn, "mimo_random.stop", &Map::new())
                    .await
                {
                    return failed(words("mimo_random.stop", &e));
                }
            }
            if st["phase"] == "model_check"
                && st["model"]["waiting"].is_string()
                && !asked
                && Instant::now() >= answers
            {
                return Outcome::Held {
                    why: format!(
                        "The run still waits at its check for a person ({}).",
                        st["model"]["waiting"].as_str().unwrap_or("?")
                    ),
                    folder: folder(&st),
                };
            }
            if st["state"] == "review" && st["phase"] != "model_check" && !asked {
                // Every hold but the first is a person's.
                let mut warned = seat::hold_warnings(MODULE, &st);
                if seat::has_warnings(&Value::Null, &st) {
                    warned.push("its pre-run checks warn".into());
                }
                if st["phase"] != "awaiting_review" {
                    warned.push(format!("it holds at {}", st["phase"]));
                }
                if proceeded {
                    warned.push("it came back to its review hold".into());
                }
                if !warned.is_empty() {
                    return Outcome::Held {
                        why: format!("At the review hold: {}.", warned.join("; ")),
                        folder: folder(&st),
                    };
                }
                let limit = self.series_slot().start_limit;
                let start = limit.map_or(start, |l| start.min(l));
                match mode(&st) {
                    Some(m) if m <= start => {}
                    m => {
                        return not_started(format!(
                        "The run would start as \"{}\", and the rules allow \"{}\" at the most.",
                        m.map_or("a way that is not known", Start::title),
                        start.title()
                    ))
                    }
                }
                if let Err(why) = self.series_not_as_signed().await {
                    return not_started(why);
                }
                // An acknowledgment is a check of its own in the ledger, already judged.
                held.taken = st["model"]["checks"].as_array().map_or(0, Vec::len);
                self.series_hold_run(Some(held.clone()));
                if let Err(e) = self
                    .series_call(conn, "mimo_random.proceed", &Map::new())
                    .await
                {
                    return Outcome::Held {
                        why: words("mimo_random.proceed", &e),
                        folder: folder(&st),
                    };
                }
                proceeded = true;
            }
            if proceeded {
                highest = highest.max(mode(&st).unwrap_or(Start::Compare));
            }
            look(stop).await;
        };
        held.live = false;
        self.series_run_over(&held.run_id);
        let outcome = st["end"]["outcome"].as_str().unwrap_or("?").to_owned();
        if outcome != "completed" {
            return Outcome::Ended {
                how: outcome,
                why: ended_words(&st).await,
                folder: folder(&st),
                reached: reached(&st).await,
            };
        }
        self.series_judged(test, &st, highest.max(mode(&st).unwrap_or(Start::Compare)))
            .await
    }

    /// A completed run's record, and its recipes' verdicts.
    async fn series_judged(
        &self,
        test: &crate::series::given::Test,
        st: &Value,
        started: Start,
    ) -> Outcome {
        let Some(folder) = st["record"]["folder"].as_str().map(str::to_owned) else {
            return failed("The run left no record.");
        };
        let until = Instant::now() + ENDS;
        while !Path::new(&folder).join("end.json").is_file() {
            if Instant::now() >= until {
                return failed(format!("The record of {folder} did not end."));
            }
            tokio::time::sleep(LOOK).await;
        }
        let manifest = Path::new(&folder).join("run.json");
        let run_uid = read(move || crate::series_record::read_json(&manifest))
            .await
            .and_then(|r| r)
            .ok()
            .and_then(|m| m["run_uid"].as_str().map(str::to_owned))
            .unwrap_or_default();
        let provider = self.confirm_provider();
        let mut verdicts = Vec::new();
        for r in &test.recipes {
            let step = r.step();
            if r.name == judgment::RECIPE {
                let (at, asked) = (PathBuf::from(&folder), r.parameters.clone());
                let v = read(move || judged(&at, &asked)).await;
                verdicts.push(v.unwrap_or_else(|e| json!({"not_judged": e})));
                continue;
            }
            verdicts.push(match &provider {
                Some(p) if p.knows(&step.name) => {
                    match p.confirm(&step, Some(&folder), &Map::new()).await {
                        Ok(v) => v.evidence,
                        Err(e) => json!({"not_judged": e.to_string()}),
                    }
                }
                _ => json!({"not_judged": "nothing here carries this recipe out"}),
            });
        }
        Outcome::Completed(RunReport {
            run_uid,
            folder,
            started,
            child_model: None,
            verdicts,
        })
    }
}

/// What a call would do, for a person: its name says it in words.
fn plain_method(method: &str) -> String {
    let act = method
        .rsplit('.')
        .next()
        .unwrap_or(method)
        .replace('_', " ");
    let mut c = act.chars();
    let first = c.next().map(|f| f.to_uppercase().to_string());
    format!("\"{}{}\"", first.unwrap_or_default(), c.as_str())
}

/// The series prepared under `data`, in it or in one folder of it, the latest first.
fn prepared_in(data: &Path, saved: &Path, parts: &dyn SeriesParts) -> Vec<Value> {
    let folders = |at: &Path| -> Vec<PathBuf> {
        let all = std::fs::read_dir(at).into_iter().flatten().flatten();
        all.map(|f| f.path()).filter(|p| p.is_dir()).collect()
    };
    let holds = |at: &Path| at.join(crate::series_record::GIVEN).is_file();
    let mut found = Vec::new();
    for at in folders(data).into_iter().take(LOOKED) {
        if at == saved || at.join("run.json").is_file() {
            continue;
        }
        if holds(&at) {
            found.push(at);
        } else {
            let inside = folders(&at).into_iter().take(LOOKED);
            found.extend(inside.filter(|p| holds(p)));
        }
    }
    let mut out: Vec<Value> = found
        .iter()
        .map(|at| {
            let path = crate::series_build::named(data, at);
            let made = std::fs::metadata(at.join(crate::series_record::GIVEN))
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                .map(|d| d.as_secs_f64());
            let read = parts.series(at).and_then(|raw| {
                Runner::new(&raw)
                    .map_err(|p| p.first().map_or_else(String::new, |p| p.message.clone()))
            });
            let g = read.as_ref().ok().map(Runner::given);
            json!({"path": path, "at_unix": made,
                   "name": g.map(|g| &g.name), "design": g.map(|g| &g.design),
                   "unit": g.map(|g| &g.unit),
                   "tests": g.map(|g| g.tests.iter().map(|t| t.name.as_str()).collect::<Vec<_>>())
                             .unwrap_or_default(),
                   "problem": read.as_ref().err()})
        })
        .collect();
    out.sort_by(|a, b| {
        let at = |v: &Value| v["at_unix"].as_f64().unwrap_or(0.0);
        at(b).total_cmp(&at(a))
    });
    out.truncate(SAVED);
    out
}

/// The series loaded before, the latest first, each with what it came to.
fn saved_in(root: &Path) -> Vec<Value> {
    let mut names: Vec<String> = std::fs::read_dir(root)
        .into_iter()
        .flatten()
        .flatten()
        .filter(|f| f.path().join(crate::series_record::RECORD).is_file())
        .map(|f| f.file_name().to_string_lossy().into_owned())
        .collect();
    names.sort_by(|a, b| b.cmp(a));
    names.truncate(SAVED);
    names
        .into_iter()
        .map(|folder| {
            let s = crate::series_record::read_json(
                &root.join(&folder).join(crate::series_record::SUMMARY),
            )
            .unwrap_or(Value::Null);
            json!({"folder": folder, "name": s["name"], "design": s["design"], "unit": s["unit"],
                   "state": s["state"], "put_down": s["put_down"] == true,
                   "outcome": s["outcome"], "at_unix": s["at_unix"]})
        })
        .collect()
}

/// The verdict on the run in `folder` ([`judgment`]). A record that cannot be read leaves
/// the run Not Judged and says why.
fn judged(folder: &Path, asked: &Map<String, Value>) -> Value {
    let read = judgment::Terms::read(asked)
        .and_then(|t| judgment::facts::read(folder, &t).map(|f| (t, f)));
    match read {
        Ok((terms, facts)) => judgment::judge(&facts, &terms, asked),
        Err(why) => judgment::not_judged(&why, asked),
    }
}

/// The module's words on the end of its run, which call a control by its gauge's name, and the
/// frequency of that gauge's worst line where the record holds the spectrum judged. Which gauge it
/// was is the trip's own `control`, counted from 0, and never read from the words: a gauge may be
/// called anything, a number that is not its place among them.
async fn ended_words(st: &Value) -> String {
    let said = without_the_drivers_own(st["end"]["message"].as_str().unwrap_or(""));
    let trip = &st["end"]["trip"];
    let (Some(control), Some(worst_db), Some(folder)) = (
        trip["control"].as_u64().map(|n| n as usize),
        trip["worst_db"].as_f64(),
        st["record"]["folder"].as_str().map(PathBuf::from),
    ) else {
        return said;
    };
    let worst = read(move || judgment::facts::outside_abort(&folder, control))
        .await
        .unwrap_or_default();
    // Spectra of another moment than the trip's have another worst line.
    match worst.filter(|(_, db)| format!("{db:+.1}") == format!("{worst_db:+.1}")) {
        Some((hz, _)) => format!("{said} The worst line is at {hz} Hz."),
        None => said,
    }
}

/// A message without what a driver put in brackets for whoever works on it
/// (`[boundary: armed_ok=false ...]`): the run's own record keeps that.
fn without_the_drivers_own(said: &str) -> String {
    let mut out = said.to_owned();
    while let Some(from) = out.find(" [") {
        let to = out[from..].find(']').map(|n| from + n);
        match to.filter(|to| out[from..*to].contains('=')) {
            Some(to) => out.replace_range(from..=to, ""),
            None => break,
        }
    }
    out
}

/// How far a run that ended early came. `None` when its record does not say.
async fn reached(st: &Value) -> Option<Reached> {
    let folder = PathBuf::from(st["record"]["folder"].as_str()?);
    let until = Instant::now() + ENDS;
    while !folder.join("end.json").is_file() && Instant::now() < until {
        tokio::time::sleep(LOOK).await;
    }
    let level_db = st["end"]["level_db"].as_f64();
    read(move || {
        let terms = judgment::Terms::read(&Map::new()).ok()?;
        let facts = judgment::facts::read(&folder, &terms).ok()?;
        Some(Reached {
            level_db,
            full_level_s: facts.full_level_s.unwrap_or(0.0),
            of_s: facts.scheduled_s?,
        })
    })
    .await
    .ok()?
}

/// One row of the channel table as the signatures cover it ([`crate::series::table`]).
fn table_row(c: &hertzforge_channel_table::Channel) -> Value {
    let place = c
        .analysis
        .node
        .map(|n| format!("{n}{}", c.analysis.direction.as_str()));
    json!({
        "channel": c.index,
        "gauge": place.unwrap_or_else(|| c.description.clone()),
        "enabled": c.enabled,
        "role": crate::table::role_name(c.role),
        "interface": c.interface,
        "units": crate::table::unit_name(&c.units),
        "sensitivity_mv_per_eu": c.sensitivity_mv_per_eu,
        "range": c.range_max,
        "polarity": c.polarity,
        "abort": c.abort,
        "physical": c.physical,
        "limit": c.limit,
    })
}

/// The number of an entry in the record.
fn seq_of(params: &Map<String, Value>, name: &'static str) -> Result<Option<u64>, MethodError> {
    match params.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(v) => v.as_u64().map(Some).ok_or_else(|| {
            MethodError::bad_params(name, format!("\"{name}\" is the number of an entry."))
        }),
    }
}

/// What a check loads and starts.
struct Load<'a> {
    test: &'a str,
    setup: &'a Value,
    folder: &'a Path,
    model_hash: &'a str,
    level: u32,
    overall_db: Option<f64>,
    identity: &'a Value,
    untouched: Option<&'a Word>,
}

fn params<const N: usize>(members: [(&str, Value); N]) -> Map<String, Value> {
    members
        .into_iter()
        .map(|(k, v)| (k.to_owned(), v))
        .collect()
}

fn name_of(names: &[(u32, String)], channel: u32) -> String {
    names
        .iter()
        .find(|(c, _)| *c == channel)
        .map_or_else(|| format!("channel {channel}"), |(_, n)| n.clone())
}

fn revision(r: Result<crate::series::Tailored, String>) -> Outcome {
    match r {
        Ok(revision) => Outcome::Tailored { revision },
        Err(why) => Outcome::NoRevision { why },
    }
}

/// One entry of `would_stop` in words, its test named.
fn stop_words(w: &Value) -> String {
    let message = w["message"].as_str().unwrap_or_default();
    match w["test"].as_str() {
        Some(test) => format!("{test}: {message}"),
        None => message.to_owned(),
    }
}

/// Whether a model cannot stand in for a test only because the test has gauges it does not
/// know, which tailoring may leave out of the control.
fn only_gauges_too_many(comparison: &Value, drives: &[u32]) -> bool {
    let rows = |k: &str| comparison["identity"][k].as_array().map_or(&[][..], |r| r);
    let test = rows("only_in_test");
    let why = comparison["cannot_stand_in_because"].as_array();
    !test.is_empty()
        && why.is_some_and(|w| w.len() == test.len())
        && !test
            .iter()
            .any(|r| drives.iter().any(|d| r["channel"] == *d))
}

/// What a person is told of a setup whose reference its drives cannot make line by line. Run by
/// hand, a person reads the warning and decides; a series starts no test whose checks warn.
fn more_controls_than_drives(setup: &MimoSetup) -> String {
    let count = |n: usize, one: &str| format!("{n} {one}{}", if n == 1 { "" } else { "s" });
    format!(
        "its reference asks for more than its drives can give at once ({}, {}), so each control \
         comes as near its level as they allow and no nearer. A series does not take that kind of \
         setup yet, because it starts no test whose checks warn. Run this setup by itself in MIMO \
         Random, or control no more gauges than there are drives.",
        count(setup.controls.len(), "control"),
        count(setup.drives.len(), "drive"),
    )
}

/// The warnings of a setup's answer that keep a test from starting, in words.
fn warning_words(answer: &Value) -> String {
    [&answer["warnings"], &answer["validation"]["warnings"]]
        .into_iter()
        .filter_map(Value::as_array)
        .flatten()
        .filter(|w| !seat::NOT_A_CHECK.iter().any(|n| w["reason"] == *n))
        .filter_map(|w| w["message"].as_str())
        .collect::<Vec<_>>()
        .join("; ")
}

/// A check as the status shows it, with what keeps its setup from being the model's.
fn check_shown(st: &Value, check: &Value) -> Value {
    let identity = &st["model"]["identity"];
    let mut because: Vec<String> = identity["not_same_because"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|w| w.as_str().map(str::to_owned))
        .collect();
    for (rows, says) in [
        (
            "only_in_model",
            "is a gauge of the model and not of this test",
        ),
        (
            "only_in_test",
            "is a gauge of this test and not of the model",
        ),
    ] {
        for r in identity[rows].as_array().into_iter().flatten() {
            if let Some(name) = r["label"].as_str().filter(|n| !n.trim().is_empty()) {
                because.push(format!("{name} {says}"));
            }
        }
    }
    let mut shown = check.clone();
    if check["setup"] != "same" && !because.is_empty() {
        shown["compared_because"] = json!(because);
    }
    shown
}

/// The ledger's entry of a check the status shows. The status is for a screen; the rules
/// judge the entry itself.
async fn ledger_entry(st: &Value, check: &Value) -> Result<Entry, String> {
    let path = PathBuf::from(st["model"]["ledger"].as_str().unwrap_or_default());
    let find = async {
        let seq = check["ledger_seq"]
            .as_u64()
            .ok_or("The check could not be written to the model's ledger.")?;
        let ledger = read(move || Ledger::read(&path))
            .await?
            .map_err(|e| format!("The model's ledger cannot be read: {e}"))?;
        let mut entries = ledger.entries.into_iter();
        entries
            .find(|e| e.seq == seq)
            .ok_or_else(|| format!("The model's ledger has no entry {seq}."))
    };
    find.await.map_err(|e: String| {
        let read = check["verdict"].as_str().unwrap_or("nothing");
        format!("The check read {}. {e}", read.replace('_', " "))
    })
}

/// Wait one look, or less when a stop is asked meanwhile.
async fn look(stop: &mut watch::Receiver<bool>) {
    if *stop.borrow() {
        tokio::time::sleep(LOOK).await;
    } else {
        let _ = tokio::time::timeout(LOOK, stop.changed()).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_mimo_random::report::{MimoTripKind, MimoTripRecord};

    #[test]
    fn a_person_is_told_when_the_record_lacks_the_end_of_the_series() {
        let of = |state, unwritten| rest_words(state, Some("why".into()), unwritten);
        for state in [State::Completed, State::Stopped, State::WaitingForSignature] {
            let (what, text) = of(state, Some("record.jsonl: no space")).unwrap();
            assert!(text.contains("could not be written") && text.contains("no space"));
            let (same, plain) = of(state, None).unwrap();
            assert!(what == same && text.starts_with(&plain) && !plain.contains("record"));
        }
        assert_eq!(of(State::Ended, Some("no space")), None);
    }

    #[test]
    fn a_refused_step_is_told_in_words_and_names_no_method() {
        for method in [
            "setup",
            "model.load",
            "model.check",
            "start",
            "proceed",
            "stop",
        ] {
            let method = format!("mimo_random.{method}");
            for e in [
                refused("wrong_state", "Not now."),
                MethodError::internal("Not now."),
            ] {
                let said = words(&method, &e);
                assert!(said.ends_with(": Not now."), "{said}");
                assert!(!said.contains(['_', '(']), "{said}");
                assert!(!said.starts_with("Reading"), "{method}: {said}");
            }
        }
    }

    #[test]
    fn a_setup_that_is_refused_says_each_error_of_it() {
        let found = json!({"errors": [{"reason": "a", "message": "No gauge at 2X+."},
                                      {"reason": "b", "message": "Drive 5 is off."}],
                           "warnings": [{"reason": "c", "message": "Only a warning."}]});
        assert_eq!(
            words(
                "mimo_random.setup",
                &refused("setup_invalid", "It has 2 errors.").with_detail(found)
            ),
            "Applying the test's setup was refused: No gauge at 2X+. Drive 5 is off."
        );
    }

    /// The state of a run that `control`, counted from 0, ended on the golden MIMO setup with its
    /// gauges called `gauges`: the words and the trip are the adapter's own. Its record is in a
    /// new folder, where each gauge is outside at a line of its own, 100 Hz for the first and
    /// 2 Hz more for each after it, all by 9.03 dB.
    fn tripped(test: &str, gauges: [&str; 4], control: usize, worst_db: f64) -> (PathBuf, Value) {
        let seed = include_str!("../../../schema/golden/seeds/mimo_random.json");
        let mut seed: Value = serde_json::from_str(seed).unwrap();
        for (row, gauge) in gauges.iter().enumerate() {
            seed["channels"][row]["description"] = json!(gauge);
        }
        let table = crate::table::parse_rows(&seed["channels"]).unwrap();
        let ctx = SetupContext {
            table: &table,
            selected_kind: "sim",
            law: &|_| None,
        };
        let (setup, _) = setup::parse(&seed["config"], &ctx).unwrap();
        let labels = setup.controlled_labels();
        assert_eq!(labels, gauges);

        let at = std::env::temp_dir().join(format!("series-{test}-{}", std::process::id()));
        std::fs::create_dir_all(at.join("results")).unwrap();
        let put = |name: &str, head: Value, values: &[f64]| {
            let path = |end: &str| at.join(format!("results/{name}.{end}"));
            std::fs::write(path("json"), head.to_string()).unwrap();
            let bin: Vec<u8> = values.iter().flat_map(|v| v.to_le_bytes()).collect();
            std::fs::write(path("bin"), bin).unwrap();
        };
        let array = |name: &str, offset: usize| json!({"name": name, "dtype": "f8", "shape": [4, 4], "offset": offset});
        put(
            "reference",
            json!({"channels": {"labels": labels},
                   "arrays": [array("abort_lower", 0), array("abort_upper", 128)]}),
            &[[0.25; 16], [4.0; 16]].concat(),
        );
        let own =
            |out: f64, within: f64| (0..16).map(move |i| if i % 5 == 0 { out } else { within });
        put(
            "control_spectra",
            json!({"abscissa": {"start": 100.0, "step": 2.0},
                   "arrays": [array("values", 0), array("error_db", 128)]}),
            &own(8.0, 1.0).chain(own(9.03, 0.0)).collect::<Vec<_>>(),
        );
        std::fs::write(
            at.join("results/control_spectra.jsonl"),
            "{\"loop_index\":4}\n",
        )
        .unwrap();

        let trip = MimoTripRecord {
            kind: MimoTripKind::Envelope {
                control,
                abort_lines: 2,
                judged: 4,
                worst_db,
                bands: None,
            },
            at_level_db: 0.0,
            at_loop: 4,
        };
        let st = json!({"end": {"message": trip.kind.words_with(&labels),
                                "trip": crate::mimo::adapter::trip_json(&trip, &setup)},
                        "record": {"folder": at.display().to_string()}});
        (at, st)
    }

    const NUMBERED: [&str; 4] = ["Control 1", "Control 2", "Control 3", "Control 4"];

    #[tokio::test]
    async fn a_trip_of_the_first_control_is_told_as_the_first_gauges() {
        let (at, st) = tripped("first-gauge", NUMBERED, 0, 9.03);
        assert_eq!(
            ended_words(&st).await,
            "Control 1 was outside its abort lines on 2 of 4 lines (worst +9.0 dB). The worst \
             line is at 100 Hz."
        );
        std::fs::remove_dir_all(&at).unwrap();
    }

    #[tokio::test]
    async fn a_trip_of_the_last_control_is_told_as_the_last_gauges() {
        let (at, st) = tripped("last-gauge", NUMBERED, 3, 9.03);
        assert_eq!(
            ended_words(&st).await,
            "Control 4 was outside its abort lines on 2 of 4 lines (worst +9.0 dB). The worst \
             line is at 106 Hz."
        );
        std::fs::remove_dir_all(&at).unwrap();
    }

    #[tokio::test]
    async fn a_gauge_called_by_its_place_is_named_with_its_worst_line() {
        let gauges = ["101Z+", "102Z+", "103Z+", "104Z+"];
        let (at, st) = tripped("placed-gauge", gauges, 2, 9.03);
        assert_eq!(
            ended_words(&st).await,
            "103Z+ was outside its abort lines on 2 of 4 lines (worst +9.0 dB). The worst line \
             is at 104 Hz."
        );
        std::fs::remove_dir_all(&at).unwrap();
    }

    #[tokio::test]
    async fn an_end_says_no_worst_line_its_record_does_not_hold() {
        // Spectra of another moment say nothing of this one.
        let (at, mut st) = tripped("no-worst-line", NUMBERED, 1, 6.0);
        let said = st["end"]["message"].as_str().unwrap().to_owned();
        assert!(said.starts_with("Control 2 was outside"), "{said}");
        assert_eq!(ended_words(&st).await, said);
        st["record"]["folder"] = Value::Null;
        assert_eq!(ended_words(&st).await, said);
        let plain = "Stopped by A. Person.";
        let st = json!({"end": {"message": plain, "trip": null}, "record": st["record"]});
        assert_eq!(ended_words(&st).await, plain);
        std::fs::remove_dir_all(&at).unwrap();
    }

    #[test]
    fn only_a_control_gauge_the_model_lacks_is_left_to_tailoring() {
        let of = |rows: &[u32], why: usize| {
            let rows: Vec<Value> = rows.iter().map(|c| json!({"channel": c})).collect();
            let c = json!({"identity": {"only_in_test": rows},
                           "cannot_stand_in_because": vec!["it differs"; why]});
            only_gauges_too_many(&c, &[5, 6])
        };
        assert!(of(&[1, 2], 2));
        assert!(!of(&[1, 5], 2), "a drive is not left out");
        assert!(!of(&[1], 2), "something else is wrong too");
        assert!(!of(&[], 1) && !of(&[], 0));
        assert!(!only_gauges_too_many(&Value::Null, &[]));
    }

    #[test]
    fn a_word_of_another_shape_is_refused_and_ends_nothing() {
        let of = |v: Value| untouched_of(&params([("untouched", v)]));
        assert_eq!(of(json!({"reason": "seen"})).unwrap(), Some("seen".into()));
        assert_eq!(of(Value::Null).unwrap(), None);
        for v in [
            json!({"why": "seen"}),
            json!({"reason": 3}),
            json!({"reason": "seen", "by": "x"}),
            json!({}),
            json!("seen"),
            json!([]),
        ] {
            let e = of(v.clone()).unwrap_err();
            assert!(e.message.contains("your words"), "{v}: {}", e.message);
        }
    }
}
