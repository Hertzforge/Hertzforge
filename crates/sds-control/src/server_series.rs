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
use crate::series_record::{settled, SeriesRecord};
use crate::session::ConnId;
use hertzforge_article_model::ledger::{Entry, Ledger};
use hertzforge_article_model::ArticleModel;
use hertzforge_mimo_random::service::CHECK_BURST_S;
use serde_json::{json, Map, Value};
use std::path::{Component, Path, PathBuf};
use std::sync::Arc;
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
/// The most saved series a status names.
const SAVED: usize = 50;
/// The folders looked into for prepared series, at most.
const LOOKED: usize = 5000;

/// The loaded series.
#[derive(Default)]
pub(super) struct Slot {
    loaded: Option<Loaded>,
}

struct Loaded {
    runner: Runner,
    record: SeriesRecord,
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
    refused("no_series", "No series is loaded (series.load).")
}

fn not_recorded(why: String) -> MethodError {
    refused(
        "record_not_written",
        format!("The series' record could not be written, so nothing was done: {why}."),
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
        _ if required => Err(refused(
            "no_name",
            "Say who you are: type your own name (\"operator\").",
        )),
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
        match self.series.lock() {
            Ok(s) => s,
            Err(p) => p.into_inner(),
        }
    }

    /// Give the service what finds models and tailors tests, in place of the stand-in.
    pub fn set_series_parts(&self, parts: Arc<dyn SeriesParts>) {
        match self.series_parts.write() {
            Ok(mut p) => *p = parts,
            Err(p) => *p.into_inner() = parts,
        }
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
                        None => (Value::Null, json!("It is being read.")),
                    };
                    let ahead = l.ahead.as_ref().filter(|(d, _)| *d == digest);
                    s["to_sign"]["would_stop"] = json!(ahead.map_or(&[][..], |(_, w)| w));
                    s["to_sign"]["sheet"] = sheet;
                    s["to_sign"]["not_shown"] = not_shown;
                }
                s["folder"] = json!(l.record.folder().file_name().map(|n| n.to_string_lossy()));
                let levels = l
                    .levels
                    .iter()
                    .cloned()
                    .chain(std::iter::repeat(Value::Null));
                for (t, levels) in s["tests"].as_array_mut().into_iter().flatten().zip(levels) {
                    t["levels"] = levels;
                }
                s["check_s"] = json!(CHECK_BURST_S);
                s
            }
            None => json!({
                "state": "none", "name": null, "digest": null, "step": null, "steps": [],
                "runs": {"done": 0, "of": 0}, "stops": 0, "model": null, "untouched": null,
                "stop": null, "to_sign": null, "started_unix": null, "started_by": null,
                "signatures": [], "folder": null, "given": null,
                "tests": [], "outcome": null, "same_person": null, "check_s": CHECK_BURST_S,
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
        if !acts
            || !self
                .series_slot()
                .loaded
                .as_ref()
                .is_some_and(Loaded::guards)
        {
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
        match s.holder() {
            Some(name) if s.is_controller(conn.id) && s.agent_seat().is_none() => Ok(Signer {
                who: Actor::Person(name.to_owned()),
                seat: Some(name.to_owned()),
            }),
            _ => Err(refused(
                "not_controller",
                format!("{what} takes the seat: claim it first (session.claim)."),
            )),
        }
    }

    /// Wait for the task that carried steps out to finish when the series no longer runs: it
    /// may still be stopping a held run.
    async fn series_at_rest(&self) -> Result<(), MethodError> {
        let until = Instant::now() + 2 * ENDS;
        loop {
            let ending = self
                .series_slot()
                .loaded
                .as_ref()
                .is_some_and(|l| l.working && l.runner.state() != State::Running);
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
        &self,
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
                "A series is stopped with its test's run held. Release it (series.release), for \
                 example with \"end\", before loading another."
            } else {
                "A series is under way; stop it (series.stop) before loading another."
            };
            return Err(refused("series_running", message));
        }
        self.series_may_run().await?;
        let path = protocol::named_str(params, "path")?.map(str::to_owned);
        let resume = protocol::named_str(params, "resume")?.map(str::to_owned);
        let loaded = match (path, resume) {
            (Some(path), None) => self.series_new(&path).await?,
            (None, Some(name)) => self.series_resumed(&name, &by.who).await?,
            _ => {
                return Err(MethodError::bad_params(
                    "path",
                    "Name the folder the series was prepared in (\"path\") or a saved series \
                     (\"resume\"), one of them.",
                ))
            }
        };
        self.series_person(conn, "Loading a series").await?;
        self.series_slot().loaded = Some(loaded);
        self.series_show().await;
        self.series_changed();
        Ok(self.series_status())
    }

    /// Work out what a person is shown of what waits to be signed. `false` when it is not what
    /// was shown before.
    async fn series_show(&self) -> bool {
        let of = |s: &Slot| {
            let r = &s.loaded.as_ref()?.runner;
            Some((r.clone(), r.due()?))
        };
        let Some((runner, digest)) = of(&self.series_slot()) else {
            return true;
        };
        let (ahead, open) = self.series_ahead(&runner).await;
        let sheet = self.series_sheet(&runner).await.map(|mut s| {
            if let Some(lines) = s["model"].as_array_mut() {
                lines.extend(open.map(Value::from));
            }
            s
        });
        let mut slot = self.series_slot();
        if of(&slot).map(|(_, d)| d).as_ref() != Some(&digest) {
            return false;
        }
        let Some(l) = slot.loaded.as_mut() else {
            return false;
        };
        l.ahead = Some((digest.clone(), ahead));
        let now = Some((digest, sheet));
        let same = l.sheet == now;
        l.sheet = now;
        same
    }

    /// The channel table or the station changed: judge again what would stop the series, so a
    /// person who has put it right can sign. The sheet somebody may have read stays as it was
    /// read, and [`Self::series_sign`] tells them when it no longer holds; one that could not
    /// be shown was read by nobody and is made again.
    pub(super) async fn series_station_changed(&self) {
        let of = |s: &Slot| {
            let l = s.loaded.as_ref()?;
            let unread = !matches!(l.sheet, Some((_, Ok(_))));
            Some((l.runner.clone(), l.runner.due()?, unread))
        };
        let Some((runner, digest, unread)) = of(&self.series_slot()) else {
            return;
        };
        if unread {
            self.series_show().await;
        } else {
            let (ahead, _) = self.series_ahead(&runner).await;
            let mut slot = self.series_slot();
            if of(&slot).map(|(_, d, _)| d).as_ref() != Some(&digest) {
                return;
            }
            if let Some(l) = slot.loaded.as_mut() {
                l.ahead = Some((digest, ahead));
            }
        }
        self.series_changed();
    }

    /// What is known before anything is measured that would stop the series, each
    /// `{"test", "reason", "message"}`; and, in words, a check of its model that still waits
    /// for a person. [`Self::series_begin`] judges by the same rules when a test's turn comes.
    async fn series_ahead(&self, runner: &Runner) -> (Vec<Value>, Option<String>) {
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
                Ok::<_, String>((crate::series_parts::report(&folder, None)?, folder))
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
        let mut open = None;
        for i in runner.to_show() {
            let (test, kept) = (&given.tests[i], runner.kept(i));
            let raw = kept.map_or(&test.setup, |k| &k.tailored.setup);
            let named = |(reason, message): (String, String)| json!({"test": test.name, "reason": reason, "message": message});
            let (found, checked) = self.series_setup_stops(raw).await;
            out.extend(found.into_iter().map(named));
            let (Some((setup, ctx)), Some(folder)) = (checked, &folder) else {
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
            let ledger = &seen["ledger"];
            if !ledger["open_hold"].is_null() || !ledger["problem"].is_null() {
                open = Some(
                    "An earlier check of this model still waits for a person, so the first check \
                     of this series stops it for a person too."
                        .to_owned(),
                );
            }
        }
        (out, open)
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
                        (word("reason"), word("message"))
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
            let places = self.series_places(raw).await;
            let shown = sheet::Shown {
                setup: &setup,
                curves: &curves.map_err(bad)?,
                gauge: &|c| name_of(&names, c),
                unit: &|c| {
                    let u = units.iter().find(|(k, _)| *k == c);
                    u.map_or_else(String::new, |(_, u)| u.clone())
                },
            };
            let mut test = sheet::of_test(given, i, kept, &shown);
            test["places"] = places;
            tests.push(test);
        }
        Ok(sheet::whole(runner.given(), tests))
    }

    /// Where the channel table has each channel of `setup` now. A setup holds its reference and
    /// its limits by channel, and a person signs them by place.
    async fn series_places(&self, setup: &Value) -> Value {
        let inner = self.inner.lock().await;
        let used = setup["channels"]
            .as_object()
            .into_iter()
            .flat_map(|o| o.values());
        let mut used: Vec<u64> = used
            .filter_map(Value::as_array)
            .flatten()
            .filter_map(|c| c["channel"].as_u64())
            .collect();
        used.sort_unstable();
        used.dedup();
        let rows = &inner.table.table.channels;
        used.into_iter()
            .map(|c| {
                let row = rows.iter().find(|r| u64::from(r.index) == c);
                let at = row.and_then(|r| {
                    let node = r.analysis.node?;
                    Some(format!("{node}{}", r.analysis.direction.as_str()))
                });
                json!({"channel": c, "place": at})
            })
            .collect()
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
                "A sequence is under way; stop it (sequence.stop) first.",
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
        let mut raw = params.get("plan").cloned().unwrap_or(Value::Null);
        let one = |step, reason, message: String| {
            not_built(&[Problem {
                step,
                reason,
                message,
            }])
        };
        let plan: Plan = serde_json::from_value(raw.clone()).map_err(|e| {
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
        let model = read(move || {
            hertzforge_article_model::ArticleModel::read(&at).map_err(|e| e.to_string())
        })
        .await
        .and_then(|r| r)
        .map_err(|e| {
            one(
                None,
                "model_not_read",
                format!("The article model cannot be read: {e}."),
            )
        })?;
        if model.content_hash() != plan.model.content_hash {
            return Err(one(
                None,
                "model_not_read",
                "The article model in that folder is not the one that was chosen.".to_owned(),
            ));
        }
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
                    message: format!("{}'s setup cannot be used: {e}.", t.name),
                }),
            }
        }
        if !problems.is_empty() {
            return Err(not_built(&problems));
        }
        let stamp = crate::random::record::utc_stamp(now_unix());
        let day = format!("{}-{}-{}", &stamp[..4], &stamp[4..6], &stamp[6..8]);
        let (series, revisions) = build::compose(&plan, &Model::of(&model), &curves, &day);
        // What the loader would refuse is refused here, before a file is written.
        Runner::new(&series).map_err(|p| not_built(&p))?;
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

    async fn series_new(&self, path: &str) -> Result<Loaded, MethodError> {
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
        let raw = read(move || parts.series(&at).and_then(settled))
            .await
            .and_then(|r| r)
            .map_err(|e| one("series_unreadable", format!("It cannot be read: {e}.")))?;
        let runner = Runner::new(&raw).map_err(|p| bad_series(&p))?;
        let problems = self.series_problems(&runner).await;
        if !problems.is_empty() {
            return Err(bad_series(&problems));
        }
        let levels = self.series_levels(&runner).await;
        let (root, at) = (self.series_root(), prepared.clone());
        let (runner, record) = read(move || {
            let record = SeriesRecord::create(&root, &runner, &at, now_unix());
            (runner, record)
        })
        .await
        .map_err(not_recorded)?;
        Ok(Loaded {
            runner,
            record: record.map_err(not_recorded)?,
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

    async fn series_resumed(&self, name: &str, by: &Actor) -> Result<Loaded, MethodError> {
        let mut parts = Path::new(name).components();
        if !matches!(
            (parts.next(), parts.next()),
            (Some(Component::Normal(_)), None)
        ) {
            return Err(MethodError::bad_params(
                "resume",
                "\"resume\" is the name of a saved series' folder (series.list has them).",
            ));
        }
        let folder = self.series_root().join(name);
        let opened = read(move || SeriesRecord::open(&folder))
            .await
            .map_err(|e| refused("record_unreadable", e))?
            .map_err(|e| refused(e.reason, e.message))?;
        let now = now_unix();
        let mut runner = Runner::restore(&opened.state, now).map_err(|p| bad_series(&p))?;
        runner.interrupted(now);
        let levels = self.series_levels(&runner).await;
        let mut record = opened.record;
        record
            .append("resumed", json!({"by": by}), now)
            .and_then(|()| record.save(&runner, now))
            .map_err(not_recorded)?;
        Ok(Loaded {
            runner,
            record,
            prepared: opened.prepared,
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
        })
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
            let curves = match self.series_setup(&t.setup).await {
                Ok((setup, names)) => read(move || {
                    crate::series_predict::reference_curves(&setup, &|c| name_of(&names, c))
                })
                .await
                .and_then(|r| r),
                Err(e) => Err(e),
            };
            match curves {
                Err(e) => say(
                    "setup_not_read",
                    format!("{}'s setup cannot be read: {e}.", t.name),
                ),
                Ok(curves) => {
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
                    if !same {
                        say(
                            "issued_not_the_reference",
                            format!(
                                "{}'s issued reference is not the one its setup plays, gauge by \
                                 gauge and line by line.",
                                t.name
                            ),
                        );
                    }
                }
            }
        }
        out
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
        let work = {
            let mut slot = self.series_slot();
            let l = slot.loaded.as_mut().ok_or_else(no_series)?;
            if l.releasing == Some(true) {
                return Err(refused(
                    "stopped_meanwhile",
                    "Somebody asked for a stop while the release was being carried out, so the \
                     series stays stopped. Release it again if it is to go on.",
                ));
            }
            let now = now_unix();
            let mut after = l.runner.clone();
            act(&mut after, now).map_err(by_rule)?;
            l.record.save(&after, now).map_err(not_recorded)?;
            l.runner = after;
            l.owner = Some(conn.clone());
            l.lease = lease;
            l.pages.clear();
            let work = l.runner.state() == State::Running && !l.working;
            if work {
                l.working = true;
                l.stop.send_replace(false);
            }
            work
        };
        if work {
            let svc = self.clone();
            tokio::spawn(async move { svc.series_work().await });
        } else {
            self.series_show().await;
        }
        self.series_changed();
        Ok(())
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
        &self,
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
            let mut slot = self.series_slot();
            let l = slot.loaded.as_mut().ok_or_else(no_series)?;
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
            let now = now_unix();
            let mut after = l.runner.clone();
            after.put_down(&by, reason, now).map_err(by_rule)?;
            l.record.save(&after, now).map_err(not_recorded)?;
            slot.loaded = None;
        }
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
                v["folder"] = json!(l.record.folder().file_name().map(|n| n.to_string_lossy()));
                v["path"] = json!(l.record.folder().to_string_lossy());
                Ok(v)
            }
            Some(t) => l.runner.curves(t).ok_or_else(|| {
                refused("no_such_test", format!("The series has no test named {t}."))
            }),
        }
    }

    /// `series.propose`: an agent's proposal at a stop. A person decides on it.
    pub(super) async fn series_propose(
        &self,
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
    }

    /// `series.put_aside`: a person's no to a proposal. The stop stays.
    pub(super) async fn series_put_aside(
        &self,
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
    }

    /// Write something into the record that carries nothing on.
    fn series_note(
        &self,
        act: impl Fn(&mut Runner, f64) -> Result<(), Refused>,
    ) -> Result<Value, MethodError> {
        {
            let mut slot = self.series_slot();
            let l = slot.loaded.as_mut().ok_or_else(no_series)?;
            let now = now_unix();
            let mut after = l.runner.clone();
            act(&mut after, now).map_err(by_rule)?;
            l.record.save(&after, now).map_err(not_recorded)?;
            l.runner = after;
        }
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
    pub(super) async fn series_stop(&self, conn: &Conn) -> Result<Value, MethodError> {
        let by = match &conn.agent {
            Some(c) => Actor::Agent(c.name.clone()),
            None => {
                let inner = self.inner.lock().await;
                Actor::Person(inner.session.client_name(conn.id, &conn.peer))
            }
        };
        {
            let mut slot = self.series_slot();
            let l = slot.loaded.as_mut().ok_or_else(no_series)?;
            let now = now_unix();
            let said = l.runner.decisions().len();
            match l.runner.stop(&by, now) {
                // The person's release has yet to stop or go on with the held run. The series
                // is stopped, and it stays so.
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
            // A stop is taken whether or not it can be recorded.
            if l.runner.decisions().len() > said {
                if let Err(e) = l.record.save(&l.runner, now) {
                    eprintln!("series record: {e}");
                }
            }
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
        // Refused before anything is done to a held run.
        let (rule, held) = {
            let mut slot = self.series_slot();
            let l = slot.loaded.as_mut().ok_or_else(no_series)?;
            act(&mut l.runner.clone(), now_unix()).map_err(by_rule)?;
            l.releasing = Some(false);
            (
                l.runner.stopped().map(|s| s.rule),
                l.held.clone().filter(|h| h.live),
            )
        };
        let ready = self
            .series_release_held(conn, choice, &reason, &by, rule, held)
            .await;
        let done = match ready {
            Ok(()) => self.series_act(conn, "Releasing a stop", act).await,
            Err(e) => Err(e),
        };
        if let Some(l) = self.series_slot().loaded.as_mut() {
            l.releasing = None;
        }
        done?;
        Ok(self.series_status())
    }

    /// What a release does to the run held at the stop, before the release is carried out.
    async fn series_release_held(
        self: &Arc<Self>,
        conn: &Conn,
        choice: Choice,
        reason: &str,
        by: &Signer,
        rule: Option<Rule>,
        held: Option<Held>,
    ) -> Result<(), MethodError> {
        let Some(h) = held else {
            return Ok(());
        };
        match self.series_run_status(conn, &h).await {
            None => self.series_run_over(&h.run_id),
            Some(_) if choice != Choice::GoOn => self.series_end_held(conn).await?,
            Some(_) if rule == Some(Rule::RunHeld) => {
                return Err(refused(
                    "run_held",
                    "The run is still at its hold. Go on with it (mimo_random.proceed) or \
                     stop it (mimo_random.stop) first.",
                ))
            }
            Some(st) if st["model"]["waiting"] == "acknowledge" => {
                let p = params([("reason", json!(reason)), ("operator", json!(by.who.name()))]);
                self.series_call(conn, "mimo_random.model.acknowledge", &p)
                    .await?;
            }
            Some(_) => {}
        }
        Ok(())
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
            let (act, stop) = {
                let mut slot = self.series_slot();
                let Some(l) = slot.loaded.as_mut() else {
                    return;
                };
                let now = now_unix();
                let next = l.runner.begin();
                let Some(conn) = l.owner.clone() else {
                    l.working = false;
                    return;
                };
                let Next::Act(act) = next else {
                    break (conn, l.record.save(&l.runner, now).err());
                };
                // Under way on disk before it is carried out.
                let act = l.record.save(&l.runner, now).map(|()| act);
                (act, l.stop.subscribe())
            };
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
    async fn series_answer(&self, outcome: Outcome) {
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
            if let Err(e) = l.record.save(&l.runner, now) {
                eprintln!("series record: {e}");
            }
            (
                l.runner.given().name.clone(),
                l.runner.decisions()[had..].to_vec(),
            )
        };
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
        if let Some(l) = self.series_slot().loaded.as_mut() {
            l.held = held;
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
                    "The run did not stop. Stop it (mimo_random.stop) first.",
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
                        .and_then(|f| crate::series_parts::report(&f, None))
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
                let signed = self.series_slot().loaded.as_ref().and_then(|l| {
                    let setup = &l.runner.kept(i)?.tailored.setup;
                    Some((setup.clone(), l.runner.signed_places(test)?.clone()))
                });
                if let Some((setup, was)) = signed {
                    let why = moved_words(&was, &self.series_places(&setup).await);
                    if let Some(why) = why {
                        return Outcome::Replaced { why };
                    }
                }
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
                    Err(why) => failed(why),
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
    ) -> Result<(Entry, Value), String> {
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
        let held = self.series_begin(conn, load, most, true, digest).await?;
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
    ) -> Result<(Entry, Value), String> {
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
                return ledger_entry(&st, &c).await.map(|e| (e, shown));
            }
        }
        let digest = crate::approvals::digest(MODULE, load.setup);
        let held = self
            .series_begin(conn, load, most.min(Start::Step), false, digest)
            .await?;
        let entry = self.series_entry(conn, held, "before_test", stop).await;
        self.series_end_held(conn).await.map_err(|e| e.message)?;
        self.series_hold_run(None);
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
    ) -> Result<Held, String> {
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
    ) -> Result<(Entry, Value), String> {
        let mut asked = false;
        loop {
            let (st, _) = self
                .series_call(conn, "mimo_random.status", &Map::new())
                .await
                .map_err(|e| words("mimo_random.status", &e))?;
            if st["run_id"] != held.run_id.as_str() {
                self.series_run_over(&held.run_id);
                return Err("The run that was checking is no longer the module's.".into());
            }
            let model = &st["model"];
            if let Some(c) = model["checks"].as_array().and_then(|c| c.get(held.taken)) {
                self.series_hold_run(Some(Held {
                    taken: held.taken + 1,
                    ..held.clone()
                }));
                if c["kind"] != kind {
                    return Err(format!("The run answered a check of kind {}.", c["kind"]));
                }
                return ledger_entry(&st, c).await.map(|e| (e, check_shown(&st, c)));
            }
            if st["end"].is_object() || st["state"] == "finished" {
                self.series_run_over(&held.run_id);
                return Err(format!(
                    "The run ended \"{}\" before its check was read: {}",
                    st["end"]["outcome"].as_str().unwrap_or("?"),
                    st["end"]["message"].as_str().unwrap_or("")
                ));
            }
            if *stop.borrow() {
                self.series_end_held(conn).await.map_err(|e| e.message)?;
                return Err("The check was stopped.".into());
            }
            if st["state"] == "review" && matches!(st["phase"].as_str(), Some("gate_failed")) {
                return Err("The run's identification did not pass its gates.".into());
            }
            // A loaded model says it waits for its check from the start; the run takes one
            // only once it holds for it, after its noise is measured.
            if st["phase"] == "model_check" && model["waiting"] == "check" && !asked {
                asked = true;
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
                match mode(&st) {
                    Some(m) if m <= start => {}
                    m => {
                        return not_started(format!(
                            "The run would start in {}, and the rules allow {}.",
                            m.map_or("an unknown mode", Start::name),
                            start.name()
                        ))
                    }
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

/// The module's words on the end of its run, with a control it counts from 0 by its gauge's
/// name, and the frequency of the worst line where the record holds the spectrum judged.
async fn ended_words(st: &Value) -> String {
    let said = st["end"]["message"].as_str().unwrap_or("").to_owned();
    let Some((n, rest)) = said.strip_prefix("Control ").and_then(|r| {
        let end = r.find(|c: char| !c.is_ascii_digit())?;
        Some((r[..end].parse::<usize>().ok()?, r[end..].to_owned()))
    }) else {
        return said;
    };
    let Some(folder) = st["record"]["folder"].as_str().map(PathBuf::from) else {
        return format!("Control {}{rest}", n + 1);
    };
    let (name, worst) = read(move || judgment::facts::outside_abort(&folder, n))
        .await
        .unwrap_or_default();
    let who = name.map_or_else(
        || format!("Control {}", n + 1),
        |g| format!("{g} (Control {})", n + 1),
    );
    let at = worst
        .filter(|(_, db)| rest.contains(&format!("(worst {db:+.1} dB)")))
        .map_or(String::new(), |(hz, _)| {
            format!(" The worst line is at {hz} Hz.")
        });
    format!("{who}{rest}{at}")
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

/// Which channels are not where they were signed at, or none.
fn moved_words(signed: &Value, now: &Value) -> Option<String> {
    let at = |v: &Value| v.as_str().unwrap_or("no place").to_owned();
    let is_at = |v: &Value| match v.as_str() {
        Some(p) => format!("is at {p}"),
        None => "has no row with a node and a direction now".to_owned(),
    };
    let moved: Vec<String> = signed
        .as_array()?
        .iter()
        .filter_map(|s| {
            let here = now
                .as_array()?
                .iter()
                .find(|n| n["channel"] == s["channel"])?;
            (here["place"] != s["place"]).then(|| {
                format!(
                    "channel {} was signed at {} and {}",
                    s["channel"],
                    at(&s["place"]),
                    is_at(&here["place"])
                )
            })
        })
        .collect();
    (!moved.is_empty()).then(|| {
        format!(
            "The channel table is not as it was when the tests were signed: {}. Put it back, or \
             have the test tailored and signed again.",
            moved.join("; ")
        )
    })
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
    let seq = check["ledger_seq"]
        .as_u64()
        .ok_or("The check could not be written to the model's ledger.")?;
    let ledger = read(move || Ledger::read(&path))
        .await?
        .map_err(|e| format!("The model's ledger cannot be read: {e}"))?;
    ledger
        .entries
        .into_iter()
        .find(|e| e.seq == seq)
        .ok_or_else(|| format!("The model's ledger has no entry {seq}."))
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

    #[test]
    fn a_gauge_moved_or_gone_from_the_table_is_named_with_where_it_was() {
        let table = |second: Value| json!([{"channel": 1, "place": "1X+"}, {"channel": 2, "place": second}]);
        let signed = table(json!("2X+"));
        assert_eq!(moved_words(&signed, &signed), None);
        let said = |now: Value| moved_words(&signed, &table(now)).unwrap();
        assert!(said(json!("7X+")).contains("channel 2 was signed at 2X+ and is at 7X+."));
        let gone = said(Value::Null);
        assert!(
            gone.contains("channel 2 was signed at 2X+ and has no row"),
            "{gone}"
        );
        assert!(!gone.contains("channel 1"), "{gone}");
    }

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

    #[tokio::test]
    async fn the_control_that_ended_a_run_is_named_with_its_worst_line() {
        let at = std::env::temp_dir().join(format!("series-ended-words-{}", std::process::id()));
        std::fs::create_dir_all(at.join("results")).unwrap();
        let put = |name: &str, head: Value, values: &[f64]| {
            let path = |end: &str| at.join(format!("results/{name}.{end}"));
            std::fs::write(path("json"), head.to_string()).unwrap();
            let bin: Vec<u8> = values.iter().flat_map(|v| v.to_le_bytes()).collect();
            std::fs::write(path("bin"), bin).unwrap();
        };
        let array = |name: &str, offset: usize| json!({"name": name, "dtype": "f8", "shape": [2, 3], "offset": offset});
        put(
            "reference",
            json!({"channels": {"labels": ["control 1X+", "control 2X+"]},
                   "arrays": [array("abort_lower", 0), array("abort_upper", 48)]}),
            &[[0.25; 6], [4.0; 6]].concat(),
        );
        put(
            "control_spectra",
            json!({"abscissa": {"start": 100.0, "step": 2.0},
                   "arrays": [array("values", 0), array("error_db", 48)]}),
            &[1.0, 1.0, 1.0, 1.0, 5.0, 8.0, 0.0, 0.0, 0.0, 0.0, 7.0, 9.03],
        );
        std::fs::write(
            at.join("results/control_spectra.jsonl"),
            "{\"loop_index\":4}\n",
        )
        .unwrap();
        let of = |message: &str, folder: Value| json!({"end": {"message": message}, "record": {"folder": folder}});
        let folder = json!(at.display().to_string());
        let trip = "Control 1 was outside its abort lines on 2 of 3 lines (worst +9.0 dB).";
        assert_eq!(
            ended_words(&of(trip, folder.clone())).await,
            "2X+ (Control 2) was outside its abort lines on 2 of 3 lines (worst +9.0 dB). The \
             worst line is at 104 Hz."
        );
        // Spectra of another moment say nothing of this one.
        let other = trip.replace("+9.0", "+6.0");
        assert!(!ended_words(&of(&other, folder)).await.contains("104 Hz"));
        assert!(ended_words(&of(trip, Value::Null))
            .await
            .starts_with("Control 2 was outside"));
        let plain = "Stopped by A. Person.";
        assert_eq!(ended_words(&of(plain, Value::Null)).await, plain);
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
