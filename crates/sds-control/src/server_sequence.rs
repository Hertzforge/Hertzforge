//! Sequences in the service (schema/PROTOCOL.md, "Sequences"): `sequence.load`,
//! `sequence.validate`, `sequence.start`, `sequence.status` and `sequence.stop`,
//! and the series runner.
//!
//! One sequence is loaded at a time ([`crate::sequence`] reads it). A series request
//! made with `"sequence": true` covers its run steps and is bound to its digest;
//! loading any other sequence voids it. An agent's start needs that request
//! approved and unused; a person holding the seat starts one as they start a run.
//!
//! The runner makes every call as the connection that started the series, through
//! the same gate as that connection's own calls: the seat, the level, the stop
//! conditions and the approval each still decide, and a refusal stops the series.
//! A series also stops on a warning in a run's pre-run checks (before it starts) or
//! at a review hold (the run is left at its hold for a person), on a run that ends
//! other than completed, and on `sequence.stop`. A `person` step clears Gate 2 and
//! waits for a person to say the setup is ready again.
//!
//! Every step and outcome is an entry naming its sender in the series' status and
//! in a run's log: in the log of the run being made, or, before a run is
//! configured, in the next run's; a run step's end reaches its run folder's log as
//! the record closes ([`crate::record::ClosingNotes`]).

use super::seat_methods::{
    agent_name, note_live, record_test, sequence_note_module, SEQUENCE_KIND,
};
use super::{Conn, Inner, Service};
use crate::protocol::{ErrorCode, MethodError};
use crate::record::ClosingNote;
use crate::seat;
use crate::seat_protected;
use crate::sequence::{
    self, ConfirmStep, Hook, HookAt, HookDo, Problem, Providers, RunRef, Sequence, Step,
};
use serde_json::{json, Map, Value};
use std::io::Write;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};

/// A call's answer, boxed ([`Service::call_erased`]).
type CallFuture<'a> = std::pin::Pin<
    Box<
        dyn std::future::Future<Output = Result<(Value, crate::codec::Arrays), MethodError>>
            + Send
            + 'a,
    >,
>;

tokio::task_local! {
    /// Set while the series runner's own call is carried out: an approval bound to a
    /// sequence is used only under it.
    static RUNNER: ();
}

/// Whether the call being carried out is the series runner's.
pub(super) fn from_runner() -> bool {
    RUNNER.try_with(|_| ()).is_ok()
}

/// The owner of the series' closing note.
const SEQUENCE_NOTE: &str = "sequence";

/// How often the runner looks at a run, a person's answer or a condition.
const LOOK: Duration = Duration::from_millis(100);

/// How long the runner waits for a run's approval to be seen ended.
const SETTLE: Duration = Duration::from_secs(5);

/// How long a confirm step waits for the record of the run it judges to end.
const RECORD_END: Duration = Duration::from_secs(30);

/// The loaded sequence and its series.
#[derive(Default)]
pub(super) struct Slot {
    loaded: Option<Sequence>,
    /// What the providers found against the loaded sequence when it was loaded
    /// (each confirm step's recipe asked of the analysis service).
    checked: Vec<Problem>,
    run: Option<Series>,
    stop: Option<tokio::sync::watch::Sender<bool>>,
}

/// A series under way or ended.
struct Series {
    digest: String,
    state: &'static str,
    current: Option<usize>,
    steps: Vec<(&'static str, Option<String>)>,
    stop_reason: Option<String>,
    started_by: String,
    entries: Vec<Value>,
    /// Entries made while no run's log takes them: written into the next run's
    /// log once it is configured.
    unlogged: Vec<(String, Value)>,
    /// The module of the run step being made, from its configure to its end.
    module: Option<String>,
    /// Who started it and the seat they held: the series stops once they no
    /// longer hold it.
    owner: Owner,
    /// The series' own log in the data folder (`sequences/`), each entry as it is
    /// made, so the whole series is on disk even when no run's log takes an entry.
    log: Option<PathBuf>,
    /// The next entry's number in that log.
    log_seq: u64,
    /// The seat was lost: a run being made is left to the person who has it.
    seat_lost: bool,
    /// The run of the step being made has ended: it needs the seat no more.
    run_ended: bool,
    /// Each run step's run folder, by step, once the run has ended.
    folders: std::collections::HashMap<usize, String>,
}

/// The connection that started a series and the seat it held then.
#[derive(Clone)]
struct Owner {
    conn: crate::session::ConnId,
    /// An agent client: it must keep this hand-off (`hand_off_key`) at the run level.
    agent: bool,
    key: Option<(String, String)>,
}

impl Owner {
    /// `Ok` while the owner holds the seat as it did at the start: a person still
    /// holding it, or the agent under the same hand-off, present, at the run level,
    /// no stop condition met.
    fn holds(&self, inner: &Inner) -> Result<(), String> {
        let s = &inner.session;
        if !self.agent {
            return match s.is_controller(self.conn) && s.agent_seat().is_none() {
                true => Ok(()),
                false => Err("the person who started it no longer holds the seat".into()),
            };
        }
        if s.hand_off_key() != self.key {
            return Err("the agent's hand-off ended (taken back, returned or handed again)".into());
        }
        if !s.is_controller(self.conn) {
            return Err("the agent's connection is gone".into());
        }
        match s.agent_seat() {
            Some(a) if a.level < seat::Level::Run => Err(format!(
                "the agent holds the seat at level {} ({}), below run",
                a.level.number(),
                a.level.name()
            )),
            Some(a) if a.suspended.is_some() => Err(format!(
                "a stop condition of the hand-off was met ({})",
                a.suspended.unwrap_or_default()
            )),
            Some(_) => Ok(()),
            None => Err("the agent no longer holds the seat".into()),
        }
    }
}

fn refused(reason: &'static str, message: String, detail: Value) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message).with_detail(detail)
}

fn problems_json(p: &[Problem]) -> Vec<Value> {
    p.iter().map(Problem::to_json).collect()
}

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// A refused call in the series' words.
fn words(method: &str, e: &MethodError) -> String {
    match e.reason {
        Some(r) => format!("{method} was refused ({r}): {}", e.message),
        None => format!("{method} failed: {}", e.message),
    }
}

impl Slot {
    fn status(&self) -> Value {
        let (name, digest) = match &self.loaded {
            Some(s) => (Value::from(s.name.as_str()), Value::from(s.digest.as_str())),
            None => (Value::Null, Value::Null),
        };
        let series = self
            .run
            .as_ref()
            .filter(|r| self.loaded.as_ref().is_some_and(|s| s.digest == r.digest));
        let state = match (&self.loaded, series) {
            (None, _) => "none",
            (Some(_), None) => "loaded",
            (Some(_), Some(r)) => r.state,
        };
        let steps: Vec<Value> = match &self.loaded {
            Some(s) => s
                .steps
                .iter()
                .enumerate()
                .map(|(i, st)| {
                    let (state, outcome) = series
                        .and_then(|r| r.steps.get(i).cloned())
                        .unwrap_or(("pending", None));
                    json!({"index": i, "step": st.kind(), "summary": st.summary(),
                           "state": state, "outcome": outcome})
                })
                .collect(),
            None => Vec::new(),
        };
        json!({
            "state": state,
            "name": name,
            "digest": digest,
            "step": series.and_then(|r| r.current),
            "steps": steps,
            "stop_reason": series.and_then(|r| r.stop_reason.clone()),
            "started_by": series.map(|r| r.started_by.clone()),
            "entries": series.map_or_else(Vec::new, |r| r.entries.clone()),
            "log": series.and_then(|r| r.log.as_ref().map(|p| p.display().to_string())),
        })
    }

    fn running(&self) -> bool {
        self.run
            .as_ref()
            .is_some_and(|r| matches!(r.state, "running" | "waiting_for_person"))
    }
}

impl Service {
    fn seq_slot(&self) -> std::sync::MutexGuard<'_, Slot> {
        match self.sequence.lock() {
            Ok(s) => s,
            Err(p) => p.into_inner(),
        }
    }

    /// Give the service the providers of confirmation runs and instruments a
    /// sequence's `confirm`, `wait_for` and `action` steps need (none by default:
    /// such a sequence is refused at validation).
    pub fn set_sequence_providers(&self, providers: Providers) {
        match self.sequence_providers.write() {
            Ok(mut p) => *p = providers,
            Err(p) => *p.into_inner() = providers,
        }
    }

    /// Give the service its provider of confirmation runs only, leaving the
    /// instrument provider as it is (so the order with the instruments' start
    /// does not matter).
    pub fn set_confirm_provider(&self, confirm: std::sync::Arc<dyn sequence::ConfirmProvider>) {
        match self.sequence_providers.write() {
            Ok(mut p) => p.confirm = Some(confirm),
            Err(p) => p.into_inner().confirm = Some(confirm),
        }
    }

    /// What the service's binary does as it starts: `confirm` becomes the provider
    /// of confirmation runs, then the station's instruments start from the list in
    /// its data folder ([`Service::start_instruments`], whose answer this is) and
    /// become the instrument provider. Both stay set, whichever is set first.
    pub fn start_sequence_providers(
        self: &std::sync::Arc<Self>,
        confirm: std::sync::Arc<dyn sequence::ConfirmProvider>,
    ) -> Result<usize, String> {
        self.set_confirm_provider(confirm);
        self.start_instruments()
    }

    /// Whether a sequence's series is under way.
    pub(super) fn sequence_runs(&self) -> bool {
        self.seq_slot().running()
    }

    /// What carries out a confirmation run, for a series' recipes too.
    pub(super) fn confirm_provider(&self) -> Option<Arc<dyn sequence::ConfirmProvider>> {
        self.providers().confirm
    }

    fn providers(&self) -> Providers {
        match self.sequence_providers.read() {
            Ok(p) => p.clone(),
            Err(p) => p.into_inner().clone(),
        }
    }

    fn sequence_changed(&self) {
        let status = self.seq_slot().status();
        self.emit("sequence.changed", status);
    }

    /// Read the sequence `params` names: inline (`sequence`) or from a file
    /// (`path`, a `*.hfseq.json`). A run step's `setup_file` is read relative to
    /// the sequence file's folder (the data folder for an inline sequence); an
    /// agent client's must lie inside the service's data or records folder, and
    /// neither it nor a confirm step's folder in what a person keeps there
    /// ([`seat_protected::KEPT`]).
    fn read_sequence(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Result<Sequence, Vec<Problem>>, MethodError> {
        let (file, base) = match (params.get("sequence"), params.get("path")) {
            (Some(s), None) if s.is_object() => (s.clone(), self.opts.data_root.clone()),
            (None, Some(Value::String(p))) => {
                if !p.ends_with(sequence::SUFFIX) {
                    return Err(MethodError::bad_params(
                        "path",
                        format!("a sequence file (*{})", sequence::SUFFIX),
                    ));
                }
                let path = self.opts.data_root.join(p);
                let text = std::fs::read_to_string(&path).map_err(|e| {
                    refused(
                        "sequence_unreadable",
                        format!("{} cannot be read: {e}", path.display()),
                        json!({"path": p}),
                    )
                })?;
                let file: Value = serde_json::from_str(&text).map_err(|e| {
                    refused(
                        "sequence_unreadable",
                        format!("{} is not JSON: {e}", path.display()),
                        json!({"path": p}),
                    )
                })?;
                let base = path
                    .parent()
                    .map_or_else(|| self.opts.data_root.clone(), |d| d.to_path_buf());
                (file, base)
            }
            _ => {
                return Err(MethodError::bad_params(
                    "sequence",
                    "the sequence (an object) or its file (\"path\"), one of them",
                ))
            }
        };
        let roots = [self.opts.data_root.clone(), self.opts.records_root()];
        let agent = conn.agent.is_some();
        let kept = |p: &std::path::Path| {
            agent
                .then(|| seat_protected::kept(p, &self.opts.data_root))
                .flatten()
        };
        let read = |f: &str| -> Result<Value, String> {
            let path = base.join(f);
            if agent && !seat_protected::inside_roots(&path, &roots) {
                return Err(
                    "an agent client reads setups only inside the service's data \
                            folder"
                        .into(),
                );
            }
            if let Some(what) = kept(&path) {
                return Err(format!("{}; it is {what}", seat_protected::KEPT_REFUSED));
            }
            let text = std::fs::read_to_string(&path).map_err(|e| e.to_string())?;
            serde_json::from_str(&text).map_err(|e| format!("not JSON: {e}"))
        };
        let parsed = sequence::parse(&file, &read);
        // A confirm step's folders are checked here, where who names them is known.
        let mut named = Vec::new();
        for (i, s) in parsed.iter().flat_map(|s| s.steps.iter().enumerate()) {
            let Step::Confirm(c) = s else { continue };
            for r in c.run.iter().chain(c.inputs.iter().map(|(_, r)| r)) {
                let RunRef::Path(p) = r else { continue };
                if let Some(what) = kept(&self.opts.data_root.join(p)) {
                    named.push(Problem {
                        step: Some(i),
                        reason: "station_folder",
                        message: format!("{}; {p} is {what}.", seat_protected::KEPT_REFUSED),
                    });
                }
            }
        }
        Ok(if named.is_empty() { parsed } else { Err(named) })
    }

    /// `sequence.load`: read a sequence and hold it; any other sequence's series
    /// approvals are void.
    pub(super) async fn sequence_load(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        if self.seq_slot().running() {
            return Err(refused(
                "sequence_running",
                "A series is under way; stop it (sequence.stop) before loading another \
                 sequence."
                    .into(),
                json!({}),
            ));
        }
        let seq = self.read_sequence(conn, params)?.map_err(|p| {
            refused(
                "bad_sequence",
                format!(
                    "The sequence cannot be loaded: {}",
                    p.iter()
                        .map(|p| p.message.as_str())
                        .collect::<Vec<_>>()
                        .join(" ")
                ),
                json!({"problems": problems_json(&p)}),
            )
        })?;
        let mut problems = sequence::provider_problems(&seq, &self.providers());
        let checked = self.confirm_checks(&seq).await;
        problems.extend(checked.iter().cloned());
        let answer_steps = seq.steps_json();
        let (name, digest) = (seq.name.clone(), seq.digest.clone());
        {
            let mut slot = self.seq_slot();
            slot.loaded = Some(seq);
            slot.checked = checked;
            slot.run = None;
        }
        let mut inner = self.inner.lock().await;
        let by = match &conn.agent {
            Some(c) => agent_name(c),
            None => inner.session.client_name(conn.id, &conn.peer),
        };
        let voided = inner.session.approvals.void_other_sequences(&digest);
        if !voided.is_empty() {
            let reason = "the sequence changed (sequence.load)";
            self.emit(
                "seat.approval_void",
                json!({"ids": voided, "reason": reason, "by": by}),
            );
            note_live(
                &inner,
                format!("{} voided: {reason} ({by})", voided.join(", ")),
                json!({"action": "approval_void", "ids": voided, "by": by}),
            );
            self.session_changed(&inner);
        }
        drop(inner);
        self.sequence_changed();
        Ok(json!({
            "name": name, "digest": digest, "valid": problems.is_empty(),
            "problems": problems_json(&problems), "steps": answer_steps, "voided": voided,
        }))
    }

    /// `sequence.validate`: check the sequence given (`sequence` or `path`), or the
    /// one loaded, without loading it.
    pub(super) async fn sequence_validate(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let read = if params.contains_key("sequence") || params.contains_key("path") {
            self.read_sequence(conn, params)?
        } else {
            match &self.seq_slot().loaded {
                Some(s) => Ok(s.clone()),
                None => return Err(no_sequence()),
            }
        };
        Ok(match read {
            Ok(seq) => {
                let mut p = sequence::provider_problems(&seq, &self.providers());
                p.extend(self.confirm_checks(&seq).await);
                json!({"valid": p.is_empty(), "digest": seq.digest, "problems": problems_json(&p)})
            }
            Err(p) => json!({"valid": false, "digest": Value::Null, "problems": problems_json(&p)}),
        })
    }

    /// `sequence.status`.
    pub(super) fn sequence_status(&self) -> Value {
        self.seq_slot().status()
    }

    /// `sequence.start`: run the loaded sequence's series. An agent client needs a
    /// person's approval of a series request bound to it (`seat.request` with
    /// `"sequence": true`), none of its runs used.
    /// The loaded sequence, for a series request bound to it (seat.request with
    /// `"sequence": true`): refused when none is loaded or it cannot run here.
    pub(super) fn sequence_to_request(&self) -> Result<Sequence, MethodError> {
        let (seq, checked) = {
            let slot = self.seq_slot();
            (
                slot.loaded.clone().ok_or_else(no_sequence)?,
                slot.checked.clone(),
            )
        };
        let mut problems = sequence::provider_problems(&seq, &self.providers());
        problems.extend(checked);
        if !problems.is_empty() {
            return Err(refused(
                "sequence_invalid",
                format!(
                    "The sequence cannot run here: {}",
                    problems
                        .iter()
                        .map(|p| p.message.as_str())
                        .collect::<Vec<_>>()
                        .join(" ")
                ),
                json!({"problems": problems_json(&problems)}),
            ));
        }
        Ok(seq)
    }

    pub(super) async fn sequence_start(
        self: &Arc<Self>,
        conn: &Conn,
    ) -> Result<Value, MethodError> {
        let (seq, checked) = {
            let slot = self.seq_slot();
            if slot.running() {
                return Err(refused(
                    "sequence_running",
                    "The series is under way already.".into(),
                    json!({}),
                ));
            }
            (
                slot.loaded.clone().ok_or_else(no_sequence)?,
                slot.checked.clone(),
            )
        };
        let mut problems = sequence::provider_problems(&seq, &self.providers());
        problems.extend(checked);
        if !problems.is_empty() {
            return Err(refused(
                "sequence_invalid",
                format!(
                    "The sequence cannot run here: {}",
                    problems
                        .iter()
                        .map(|p| p.message.as_str())
                        .collect::<Vec<_>>()
                        .join(" ")
                ),
                json!({"problems": problems_json(&problems)}),
            ));
        }
        let (by, owner) = {
            let inner = self.inner.lock().await;
            let owner = Owner {
                conn: conn.id,
                agent: conn.agent.is_some(),
                key: inner.session.hand_off_key(),
            };
            let by = match &conn.agent {
                Some(c) => {
                    if inner
                        .session
                        .approvals
                        .sequence_approved(&seq.digest)
                        .is_none()
                    {
                        return Err(refused(
                            "not_approved",
                            format!(
                                "sequence.start needs a person's approval of this sequence's \
                                 series: no approved, unused series request is bound to \
                                 \"{}\" as loaded now (seat.request with \"sequence\": true, \
                                 then a person's seat.approve).",
                                seq.name
                            ),
                            json!({"digest": seq.digest}),
                        ));
                    }
                    agent_name(c)
                }
                None => {
                    if !inner.session.is_controller(conn.id) {
                        return Err(refused(
                            "not_controller",
                            "A person starts a series while holding the seat.".into(),
                            json!({}),
                        ));
                    }
                    inner.session.client_name(conn.id, &conn.peer)
                }
            };
            if let Err(why) = owner.holds(&inner) {
                return Err(refused(
                    "not_controller",
                    format!("sequence.start needs the seat held at the run level: {why}."),
                    json!({}),
                ));
            }
            (by, owner)
        };
        let log = self.sequence_log_path(&seq);
        let (tx, rx) = tokio::sync::watch::channel(false);
        {
            let mut slot = self.seq_slot();
            slot.run = Some(Series {
                digest: seq.digest.clone(),
                state: "running",
                current: None,
                steps: vec![("pending", None); seq.steps.len()],
                stop_reason: None,
                started_by: by.clone(),
                entries: Vec::new(),
                unlogged: Vec::new(),
                module: None,
                owner,
                log,
                log_seq: 0,
                seat_lost: false,
                run_ended: false,
                folders: std::collections::HashMap::new(),
            });
            slot.stop = Some(tx);
        }
        let svc = self.clone();
        let conn = conn.clone();
        tokio::spawn(async move { svc.run_series(conn, seq, by, rx).await });
        Ok(self.sequence_status())
    }

    /// `sequence.stop`: the series stops; a run it is making is stopped with its
    /// controlled stop.
    pub(super) async fn sequence_stop(&self, conn: &Conn) -> Result<Value, MethodError> {
        let by = match &conn.agent {
            Some(c) => agent_name(c),
            None => {
                let inner = self.inner.lock().await;
                inner.session.client_name(conn.id, &conn.peer)
            }
        };
        let slot = self.seq_slot();
        if !slot.running() {
            return Err(refused(
                "not_running",
                "No series is under way.".into(),
                json!({}),
            ));
        }
        if let Some(tx) = &slot.stop {
            let _ = tx.send(true);
        }
        let mut status = slot.status();
        status["stop_reason"] = json!(format!("sequence.stop by {by}"));
        drop(slot);
        let mut slot = self.seq_slot();
        if let Some(r) = slot.run.as_mut() {
            r.stop_reason
                .get_or_insert(format!("sequence.stop by {by}"));
        }
        Ok(status)
    }

    // ---- the runner -------------------------------------------------------------

    /// [`Service::call`] behind a box: the runner's calls come back through the
    /// dispatch that started it, so its future names no type of its own.
    fn call_erased<'a>(
        self: &'a Arc<Self>,
        conn: &'a Conn,
        method: &'a str,
        params: &'a Map<String, Value>,
    ) -> CallFuture<'a> {
        Box::pin(RUNNER.scope((), self.call(conn, method, params)))
    }

    /// An entry of the series: in its status, and in the log of the run being made
    /// (or the next one's).
    async fn seq_entry(&self, seq: &Sequence, step: Option<usize>, text: String, by: &str) {
        self.seq_entry_with(seq, step, text, by, Map::new()).await;
    }

    /// [`Service::seq_entry`] with more members for its data (a run's folder).
    async fn seq_entry_with(
        &self,
        seq: &Sequence,
        step: Option<usize>,
        text: String,
        by: &str,
        more: Map<String, Value>,
    ) {
        let mut data = json!({"action": "sequence", "sequence": seq.name, "step": step, "by": by});
        data.as_object_mut().expect("an object").extend(more);
        let at_unix = now_unix();
        let module = {
            let mut slot = self.seq_slot();
            let Some(r) = slot.run.as_mut() else { return };
            r.entries
                .push(json!({"at_unix": at_unix, "step": step, "text": text, "by": by}));
            if let Some(path) = &r.log {
                let line = json!({"seq": r.log_seq, "at_unix": at_unix, "kind": SEQUENCE_KIND,
                                  "digest": seq.digest, "text": text, "data": data});
                r.log_seq += 1;
                if let Err(e) = append_line(path, &line) {
                    // The series goes on; its status and the runs' logs still say it.
                    eprintln!("sequence log {}: {e}", path.display());
                }
            }
            if r.module.is_none() {
                r.unlogged.push((text.clone(), data.clone()));
            }
            r.module.clone()
        };
        if let Some(m) = module {
            let inner = self.inner.lock().await;
            sequence_note_module(&inner, &m, text, data);
        }
        self.sequence_changed();
    }

    /// The series' own log: `sequences/<UTC start>_<name>.jsonl` in the data folder.
    fn sequence_log_path(&self, seq: &Sequence) -> Option<PathBuf> {
        let dir = self.opts.data_root.join("sequences");
        std::fs::create_dir_all(&dir).ok()?;
        let name: String = seq
            .name
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
            .take(60)
            .collect();
        let stamp = crate::random::record::utc_stamp(now_unix());
        let mut path = dir.join(format!("{stamp}_{name}.jsonl"));
        let mut n = 1;
        while path.exists() {
            n += 1;
            path = dir.join(format!("{stamp}_{name}_{n}.jsonl"));
        }
        Some(path)
    }

    /// The run of `module` ended, as the seat's scope saw it (a run scope's run, a
    /// series approval's last run): if it is the series' current run, its step
    /// needs the seat no more, so the scope's end is no loss of the seat.
    pub(super) fn sequence_run_ended(&self, module: &str) {
        if let Some(r) = self.seq_slot().run.as_mut() {
            if r.module.as_deref() == Some(module) {
                r.run_ended = true;
            }
        }
    }

    /// After any change of the seat (`session_changed`): a series whose owner no
    /// longer holds the seat stops at once, unless only person steps are left (they
    /// need no seat). A run it is making is left to the person who has the seat.
    pub(super) fn sequence_seat_check(&self, inner: &Inner) {
        let mut slot = self.seq_slot();
        let Some(seq) = slot.loaded.clone() else {
            return;
        };
        if !slot.running() {
            return;
        }
        let Some(r) = slot.run.as_mut() else { return };
        if r.stop_reason.is_some() || !needs_seat(&seq, r.current, r.run_ended) {
            return;
        }
        let Err(why) = r.owner.holds(inner) else {
            return;
        };
        r.stop_reason = Some(format!("the seat was lost: {why}"));
        r.seat_lost = true;
        if let Some(tx) = &slot.stop {
            let _ = tx.send(true);
        }
    }

    /// `Ok` while the series' owner holds the seat as at its start; otherwise the
    /// series is stopped with the reason, which is the `Err`.
    async fn owner_check(&self) -> Result<(), String> {
        let inner = self.inner.lock().await;
        let (owner, needed) = {
            let slot = self.seq_slot();
            match (slot.run.as_ref(), slot.loaded.as_ref()) {
                (Some(r), Some(seq)) => (r.owner.clone(), needs_seat(seq, r.current, r.run_ended)),
                _ => return Err("no series".into()),
            }
        };
        if !needed {
            return Ok(());
        }
        match owner.holds(&inner) {
            Ok(()) => Ok(()),
            Err(why) => {
                let mut slot = self.seq_slot();
                let words = format!("the seat was lost: {why}");
                if let Some(r) = slot.run.as_mut() {
                    r.stop_reason.get_or_insert(words.clone());
                    r.seat_lost = true;
                }
                if let Some(tx) = &slot.stop {
                    let _ = tx.send(true);
                }
                Err(words)
            }
        }
    }

    /// At each step's start, for a series an agent runs: what its hand-off needs
    /// still holds ([`Service::series_hold`]: a person present, or walk-away still
    /// allowed and its channels delivering). Otherwise the series stops here, with
    /// the reason, and a live run it made is left to finish under its own rules.
    async fn hand_off_check(&self) -> Result<(), String> {
        let agent_owned = self.seq_slot().run.as_ref().is_some_and(|r| r.owner.agent);
        if !agent_owned {
            return Ok(());
        }
        let held = {
            let inner = self.inner.lock().await;
            self.series_hold(&inner)
        };
        let Err((_, why)) = held else {
            return Ok(());
        };
        if let Some(r) = self.seq_slot().run.as_mut() {
            r.stop_reason.get_or_insert(why.clone());
        }
        Err(why)
    }

    /// `fut`, unless the series is stopped first: then it is dropped (a wait or a
    /// provider's call is cancelled) and the `Err` is the stop's reason.
    async fn unless_stopped<T>(
        &self,
        stop: &mut tokio::sync::watch::Receiver<bool>,
        fut: impl std::future::Future<Output = Result<T, String>>,
    ) -> Result<T, String> {
        if Self::stopping(stop) {
            return Err(self.stop_words());
        }
        let stopped = async {
            loop {
                if *stop.borrow_and_update() {
                    return;
                }
                if stop.changed().await.is_err() {
                    std::future::pending::<()>().await;
                }
            }
        };
        tokio::select! {
            r = fut => r,
            () = stopped => Err(self.stop_words()),
        }
    }

    fn set_step(&self, i: usize, state: &'static str, outcome: Option<String>) {
        let mut slot = self.seq_slot();
        if let Some(r) = slot.run.as_mut() {
            if r.current != Some(i) {
                r.run_ended = false;
            }
            r.current = Some(i);
            if let Some(s) = r.steps.get_mut(i) {
                *s = (state, outcome);
            }
        }
    }

    fn set_state(&self, state: &'static str) {
        if let Some(r) = self.seq_slot().run.as_mut() {
            r.state = state;
        }
        self.sequence_changed();
    }

    fn stopping(stop: &tokio::sync::watch::Receiver<bool>) -> bool {
        *stop.borrow()
    }

    /// Wait one look, or less if the series is stopped meanwhile.
    async fn look(stop: &mut tokio::sync::watch::Receiver<bool>) {
        let _ = tokio::time::timeout(LOOK, stop.changed()).await;
    }

    async fn run_series(
        self: Arc<Self>,
        conn: Conn,
        seq: Sequence,
        by: String,
        mut stop: tokio::sync::watch::Receiver<bool>,
    ) {
        let n = seq.steps.len();
        self.seq_entry(
            &seq,
            None,
            format!(
                "sequence {} started ({n} steps, digest {})",
                seq.name,
                &seq.digest[..12]
            ),
            &by,
        )
        .await;
        let mut result = self
            .fire(
                &conn,
                &seq,
                None,
                &seq.hooks,
                |a| *a == HookAt::SeriesStart,
                &by,
                Some(&mut stop),
            )
            .await;
        if result.is_ok() {
            for i in 0..n {
                if Self::stopping(&stop) {
                    result = Err(self.stop_words());
                    break;
                }
                if let Err(why) = self.hand_off_check().await {
                    result = Err(why);
                    break;
                }
                self.set_step(i, "running", None);
                self.seq_entry(
                    &seq,
                    Some(i),
                    format!("step {} of {n}: {}", i + 1, seq.steps[i].summary()),
                    &by,
                )
                .await;
                let r = self.run_step(&conn, &seq, i, &by, &mut stop).await;
                match &r {
                    Ok(outcome) => self.set_step(i, "done", outcome.clone()),
                    Err(why) => self.set_step(i, "failed", Some(why.clone())),
                }
                if let Err(why) = r {
                    result = Err(why);
                    break;
                }
            }
        }
        match result {
            Ok(()) => {
                self.seq_entry(&seq, None, format!("sequence {} completed", seq.name), &by)
                    .await;
                if let Some(r) = self.seq_slot().run.as_mut() {
                    r.current = None;
                }
                self.set_state("completed");
            }
            Err(why) => {
                // Abort hooks after a stop: each still needs the owner's seat.
                let _ = self
                    .fire(
                        &conn,
                        &seq,
                        None,
                        &seq.hooks,
                        |a| *a == HookAt::Abort,
                        &by,
                        None,
                    )
                    .await;
                self.seq_entry(
                    &seq,
                    None,
                    format!("sequence {} stopped: {why}", seq.name),
                    &by,
                )
                .await;
                self.tell(
                    crate::notify::Event::Person,
                    format!("Hertzforge: sequence {} stopped", seq.name),
                    format!(
                        "Sequence {} stopped: {why}. A person decides what happens next.",
                        seq.name
                    ),
                    json!({"why": "series_stopped", "sequence": seq.name, "reason": why}),
                );
                if let Some(r) = self.seq_slot().run.as_mut() {
                    r.stop_reason.get_or_insert(why);
                }
                self.set_state("stopped");
            }
        }
        self.seq_slot().stop = None;
    }

    fn stop_words(&self) -> String {
        self.seq_slot()
            .run
            .as_ref()
            .and_then(|r| r.stop_reason.clone())
            .unwrap_or_else(|| "sequence.stop".into())
    }

    /// One step; `Ok` with its outcome when the series goes on.
    async fn run_step(
        self: &Arc<Self>,
        conn: &Conn,
        seq: &Sequence,
        i: usize,
        by: &str,
        stop: &mut tokio::sync::watch::Receiver<bool>,
    ) -> Result<Option<String>, String> {
        let providers = self.providers();
        match &seq.steps[i] {
            Step::Person { say } => self.person_step(seq, i, say, by, stop).await.map(|_| None),
            Step::Run { .. } => self.run_run_step(conn, seq, i, by, stop).await.map(Some),
            Step::Confirm(c) => {
                let p = providers
                    .confirm
                    .ok_or("no provider of confirmation runs")?;
                self.confirm_step(seq, i, c, p, by, stop).await.map(Some)
            }
            Step::WaitFor {
                instrument,
                condition,
                timeout_s,
                poll_s,
            } => {
                let p = providers.instruments.ok_or("no instrument provider")?;
                let until = Instant::now() + Duration::from_secs_f64(*timeout_s);
                loop {
                    if Self::stopping(stop) {
                        return Err(self.stop_words());
                    }
                    self.owner_check().await?;
                    let holds = self
                        .unless_stopped(stop, async {
                            p.condition(instrument, condition)
                                .await
                                .map_err(|e| format!("{instrument} could not be read: {e}"))
                        })
                        .await?;
                    if holds {
                        self.seq_entry(
                            seq,
                            Some(i),
                            format!("{instrument}: the condition holds"),
                            by,
                        )
                        .await;
                        return Ok(Some("held".into()));
                    }
                    if Instant::now() >= until {
                        return Err(format!(
                            "{instrument}: the condition did not hold within {} s",
                            crate::protocol::num(*timeout_s)
                        ));
                    }
                    let _ = tokio::time::timeout(Duration::from_secs_f64(*poll_s), stop.changed())
                        .await;
                }
            }
            Step::Action {
                instrument,
                command,
                args,
            } => {
                let p = providers.instruments.ok_or("no instrument provider")?;
                self.owner_check().await?;
                let answer = self
                    .unless_stopped(stop, async {
                        p.action(instrument, command, args)
                            .await
                            .map_err(|e| format!("{instrument}: {command} failed: {e}"))
                    })
                    .await?;
                self.seq_entry(
                    seq,
                    Some(i),
                    format!("{instrument}: {command} answered {answer}"),
                    by,
                )
                .await;
                Ok(Some("done".into()))
            }
        }
    }

    /// The folder a confirm step's reference names: a run step's of this series
    /// (once its record has ended), or a path in the data folder.
    fn confirm_folder(&self, r: &RunRef) -> Result<PathBuf, String> {
        match r {
            RunRef::Step(j) => self
                .seq_slot()
                .run
                .as_ref()
                .and_then(|s| s.folders.get(j).cloned())
                .map(PathBuf::from)
                .ok_or_else(|| format!("step {} made no run folder", j + 1)),
            RunRef::Path(p) => {
                let path = self.opts.data_root.join(p);
                let roots = [self.opts.data_root.clone(), self.opts.records_root()];
                if !seat_protected::inside_roots(&path, &roots) {
                    return Err(format!(
                        "{} is not a folder inside the service's data or records folder",
                        path.display()
                    ));
                }
                Ok(path)
            }
        }
    }

    /// The run folder a confirm step judges: a run this series made. A step's index
    /// names one; a path must be the folder of one of this series' runs, so a step
    /// cannot judge an old run in place of the one the series just made.
    fn judged_folder(&self, name: &str, r: &RunRef) -> Result<PathBuf, String> {
        let path = self.confirm_folder(r)?;
        if let RunRef::Path(_) = r {
            let ours: Vec<PathBuf> = self
                .seq_slot()
                .run
                .as_ref()
                .map(|s| s.folders.values().map(PathBuf::from).collect())
                .unwrap_or_default();
            let same = |a: &PathBuf| {
                a == &path
                    || matches!((a.canonicalize(), path.canonicalize()),
                                (Ok(x), Ok(y)) if x == y)
            };
            if !ours.iter().any(same) {
                return Err(format!(
                    "confirmation {name}: {} is not a run this series made; a confirm step \
                     judges a run of its own series",
                    path.display()
                ));
            }
        }
        Ok(path)
    }

    /// What the confirm steps of `seq` cannot do here: a folder named by path that is
    /// not in the data or records folder, and what the confirmation provider finds
    /// (its recipe, version, digest and parameters).
    async fn confirm_checks(&self, seq: &Sequence) -> Vec<Problem> {
        let provider = self.providers().confirm;
        let mut out = Vec::new();
        for (i, s) in seq.steps.iter().enumerate() {
            let Step::Confirm(c) = s else { continue };
            for r in c.run.iter().chain(c.inputs.iter().map(|(_, r)| r)) {
                if let RunRef::Path(_) = r {
                    if let Err(e) = self.confirm_folder(r) {
                        out.push(Problem {
                            step: Some(i),
                            reason: "confirm_folder_outside",
                            message: format!("{e}."),
                        });
                    }
                }
            }
            let Some(p) = provider.as_ref().filter(|p| p.knows(&c.name)) else {
                continue;
            };
            match p.check(c).await {
                Ok(found) => out.extend(found.into_iter().map(|(reason, message)| Problem {
                    step: Some(i),
                    reason,
                    message,
                })),
                Err(e) => out.push(Problem {
                    step: Some(i),
                    reason: "confirm_provider_unreachable",
                    message: e,
                }),
            }
        }
        out
    }

    /// A confirm step: the confirmation run on the folder it names, once that
    /// run's record has ended. Its verdict and evidence go into the series' log,
    /// the run log (the next run's) and the judged folder's own log; anything but
    /// a pass stops the series.
    async fn confirm_step(
        &self,
        seq: &Sequence,
        i: usize,
        c: &ConfirmStep,
        p: Arc<dyn sequence::ConfirmProvider>,
        by: &str,
        stop: &mut tokio::sync::watch::Receiver<bool>,
    ) -> Result<String, String> {
        let name = &c.name;
        let run = match &c.run {
            Some(r) => Some(self.judged_folder(name, r)?),
            None => None,
        };
        let mut inputs = Map::new();
        for (k, r) in &c.inputs {
            let f = self.confirm_folder(r)?;
            inputs.insert(k.clone(), json!(f.display().to_string()));
        }
        // A run's record ends (end.json) a moment after the run does.
        if let Some(f) = &run {
            let until = Instant::now() + RECORD_END;
            while !f.join("end.json").is_file() {
                if Self::stopping(stop) {
                    return Err(self.stop_words());
                }
                if Instant::now() >= until {
                    return Err(format!(
                        "confirmation {name}: the record of {} did not end within {} s",
                        f.display(),
                        RECORD_END.as_secs()
                    ));
                }
                Self::look(stop).await;
            }
        }
        self.owner_check().await?;
        let folder = run.as_ref().map(|f| f.display().to_string());
        let v = self
            .unless_stopped(stop, async {
                p.confirm(c, folder.as_deref(), &inputs)
                    .await
                    .map_err(|e| format!("confirmation {name} could not be judged: {e}"))
            })
            .await;
        let (passed, text, evidence) = match &v {
            Ok(v) => (
                v.passed,
                format!("confirmation {}", v.summary),
                v.evidence.clone(),
            ),
            Err(e) => (false, e.clone(), Value::Null),
        };
        let mut more = Map::new();
        more.insert("confirmation".into(), json!(name));
        more.insert("version".into(), json!(c.version));
        more.insert("passed".into(), json!(passed));
        more.insert("folder".into(), json!(folder));
        more.insert("verdict".into(), evidence.clone());
        self.seq_entry_with(seq, Some(i), text.clone(), by, more)
            .await;
        if let Some(f) = &run {
            let mut entry = Map::new();
            entry.insert("at_unix".into(), json!(now_unix()));
            entry.insert("frame".into(), Value::Null);
            entry.insert("kind".into(), json!(SEQUENCE_KIND));
            entry.insert("text".into(), json!(text));
            entry.insert(
                "data".into(),
                json!({"action": "confirmation", "sequence": seq.name, "step": i, "by": by,
                       "confirmation": name, "version": c.version, "passed": passed,
                       "verdict": evidence}),
            );
            if let Err(e) = super::note_methods::append_to_folder(f, entry) {
                eprintln!("confirmation {name}: the run folder's log: {e}");
            }
        }
        match v {
            Ok(v) if v.passed => Ok("passed".into()),
            Ok(v) => Err(format!("confirmation {}", v.summary)),
            Err(e) => Err(e),
        }
    }

    /// A person step: Gate 2 is cleared, and the series waits for a person to say
    /// the setup is ready.
    async fn person_step(
        &self,
        seq: &Sequence,
        i: usize,
        say: &str,
        by: &str,
        stop: &mut tokio::sync::watch::Receiver<bool>,
    ) -> Result<(), String> {
        let since = {
            let inner = &mut *self.inner.lock().await;
            let reason = format!("the sequence asks a person: {say}");
            if inner.session.approvals.clear_ready() {
                self.emit(
                    "seat.setup_ready",
                    json!({"ready": false, "by": by, "reason": reason}),
                );
                self.session_changed(inner);
            }
            inner.session.approvals.ready_count()
        };
        self.set_state("waiting_for_person");
        self.tell(
            crate::notify::Event::Person,
            format!("Hertzforge: sequence {} needs a person", seq.name),
            format!(
                "Step {} of sequence {} asks a person: {say}. The series waits until a person \
                 says the setup is ready.",
                i + 1,
                seq.name
            ),
            json!({"why": "person_step", "sequence": seq.name, "step": i, "say": say}),
        );
        let who = loop {
            if Self::stopping(stop) {
                return Err(self.stop_words());
            }
            {
                let inner = self.inner.lock().await;
                let a = &inner.session.approvals;
                if a.ready_count() > since {
                    if let Some(who) = a.setup_ready.clone() {
                        break who;
                    }
                }
            }
            Self::look(stop).await;
        };
        self.set_state("running");
        self.seq_entry(seq, Some(i), format!("{who} said the setup is ready"), &who)
            .await;
        Ok(())
    }

    /// A run step: its setup configured, its start, its review holds, its hooks and
    /// its end. `Ok` with the run's outcome when it completed.
    async fn run_run_step(
        self: &Arc<Self>,
        conn: &Conn,
        seq: &Sequence,
        i: usize,
        by: &str,
        stop: &mut tokio::sync::watch::Receiver<bool>,
    ) -> Result<String, String> {
        let Step::Run {
            module,
            setup,
            hooks,
            ..
        } = &seq.steps[i]
        else {
            return Err("not a run step".into());
        };
        let n = seq.steps.len();
        let p = seat_protected::of_module(module).ok_or("not a module with a setup")?;
        let mut params = Map::new();
        params.insert(p.param.into(), setup.clone());
        let svc = self;
        let answer = svc
            .call_erased(conn, p.method, &params)
            .await
            .map_err(|e| words(p.method, &e))?
            .0;
        // The run's log takes the series' entries from here.
        let unlogged = {
            let mut slot = self.seq_slot();
            match slot.run.as_mut() {
                Some(r) => {
                    r.module = Some(module.clone());
                    r.run_ended = false;
                    std::mem::take(&mut r.unlogged)
                }
                None => Vec::new(),
            }
        };
        {
            let inner = self.inner.lock().await;
            for (text, data) in unlogged {
                sequence_note_module(&inner, module, text, data);
            }
        }
        let result = self
            .drive_run_step(conn, seq, i, module, &answer, hooks, by, stop)
            .await;
        if let Some(r) = self.seq_slot().run.as_mut() {
            r.module = None;
        }
        let ended = match &result {
            Ok(o) => format!("step {} of {n} ended: the run {o}", i + 1),
            Err(why) => format!("step {} of {n} stopped the series: {why}", i + 1),
        };
        // The run's folder, so the series' log leads to each run's record.
        let mut more = Map::new();
        let state_method = state_method_of(module);
        if let Ok((st, _)) = self.call_erased(conn, &state_method, &Map::new()).await {
            if let Some(f) = st["record"]["folder"].as_str() {
                more.insert("folder".into(), json!(f));
                if let Some(r) = self.seq_slot().run.as_mut() {
                    r.folders.insert(i, f.to_owned());
                }
            }
        }
        // Only a run that ended and lets the series go on; a step that stops the series
        // starts no next step, and a held run keeps its record open.
        let has_record = result.is_ok() && more.contains_key("folder");
        self.seq_entry_with(seq, Some(i), ended, by, more).await;
        // The step's closing note is the run record's to take when it closes. The
        // record can close after the service has seen the run end (a slow disk), and
        // the next step's note would replace this one before it was taken: the run's
        // log would end without its step's end and the next run's would have none.
        // So the next step waits for this record to take its note.
        if has_record {
            self.opts.record.closing.mark_ended(SEQUENCE_NOTE);
            let until = Instant::now() + RECORD_END;
            while self.opts.record.closing.get(SEQUENCE_NOTE).is_some() && Instant::now() < until {
                tokio::time::sleep(LOOK).await;
            }
        }
        // The run's approval is seen ended before the next run starts.
        let until = Instant::now() + SETTLE;
        while Instant::now() < until {
            let inner = self.inner.lock().await;
            if inner.session.approvals.in_force.is_none() {
                break;
            }
            drop(inner);
            tokio::time::sleep(LOOK).await;
        }
        result
    }

    #[allow(clippy::too_many_arguments)]
    async fn drive_run_step(
        self: &Arc<Self>,
        conn: &Conn,
        seq: &Sequence,
        i: usize,
        module: &str,
        answer: &Value,
        hooks: &[Hook],
        by: &str,
        stop: &mut tokio::sync::watch::Receiver<bool>,
    ) -> Result<String, String> {
        let n = seq.steps.len();
        if seat::has_warnings(answer, &Value::Null) {
            return Err(format!(
                "warning: {module}'s pre-run checks warn, so the run was not started"
            ));
        }
        self.opts.record.closing.set(
            SEQUENCE_NOTE,
            Some(ClosingNote {
                owner: SEQUENCE_NOTE,
                kind: SEQUENCE_KIND,
                test: record_test(module).to_owned(),
                text: format!(
                    "sequence {}: step {} of {n} ({}) ended{}",
                    seq.name,
                    i + 1,
                    seq.steps[i].summary(),
                    if i + 1 == n {
                        "; it is the last step"
                    } else {
                        ""
                    }
                ),
                data: json!({"action": "sequence_step_end", "sequence": seq.name, "step": i,
                             "by": by}),
                ended: false,
            }),
        );
        let svc = self;
        let start = format!("{module}.start");
        if let Err(e) = svc.call_erased(conn, &start, &Map::new()).await {
            self.opts.record.closing.set(SEQUENCE_NOTE, None);
            return Err(words(&start, &e));
        }
        let started = Instant::now();
        self.seq_entry(seq, Some(i), format!("{module} started"), by)
            .await;
        self.fire(
            conn,
            seq,
            Some(i),
            hooks,
            |a| *a == HookAt::TestStart,
            by,
            Some(&mut *stop),
        )
        .await?;
        let state_method = state_method_of(module);
        let mut fired = vec![false; hooks.len()];
        let mut proceeded = false;
        let st = loop {
            if !Self::stopping(stop) {
                let _ = self.owner_check().await;
            }
            if Self::stopping(stop) {
                // A run the series was making when its seat was lost is the seat
                // holder's now; otherwise it is stopped with its controlled stop.
                let lost = self.seq_slot().run.as_ref().is_some_and(|r| r.seat_lost);
                if !lost {
                    let m = format!("{module}.stop");
                    if let Err(e) = svc.call_erased(conn, &m, &Map::new()).await {
                        self.seq_entry(seq, Some(i), words(&m, &e), by).await;
                    }
                }
                return Err(self.stop_words());
            }
            let st = svc
                .call_erased(conn, &state_method, &Map::new())
                .await
                .map_err(|e| words(&state_method, &e))?
                .0;
            if st["state"] == "finished" || st["end"].is_object() {
                if let Some(r) = self.seq_slot().run.as_mut() {
                    r.run_ended = true;
                }
                break st;
            }
            if st["state"] == "review" && !proceeded {
                let held = seat::hold_warnings(module, &st);
                if seat::has_warnings(answer, &st) || !held.is_empty() {
                    return Err(format!(
                        "warning at the review hold: {module}'s checks warn ({}); the run \
                         is left at its hold for a person",
                        if held.is_empty() {
                            "its pre-run checks".to_owned()
                        } else {
                            held.join("; ")
                        }
                    ));
                }
                let m = format!("{module}.proceed");
                svc.call_erased(conn, &m, &Map::new())
                    .await
                    .map_err(|e| format!("{}; the run is left at its hold", words(&m, &e)))?;
                proceeded = true;
                self.seq_entry(
                    seq,
                    Some(i),
                    format!("{module} proceeded from its review hold"),
                    by,
                )
                .await;
            }
            for (k, h) in hooks.iter().enumerate() {
                if fired[k] {
                    continue;
                }
                if let HookAt::Schedule { after_s, level_db } = h.at {
                    let due = after_s.is_some_and(|s| started.elapsed().as_secs_f64() >= s)
                        || level_db.is_some_and(|l| {
                            ["live_level_db", "level_db"]
                                .iter()
                                .filter_map(|k| st[*k].as_f64())
                                .any(|x| x >= l)
                        });
                    if due {
                        fired[k] = true;
                        self.act(conn, seq, Some(i), h, by, Some(&mut *stop))
                            .await?;
                    }
                }
            }
            Self::look(stop).await;
        };
        let outcome = st["end"]["outcome"].as_str().unwrap_or("ended").to_owned();
        self.fire(
            conn,
            seq,
            Some(i),
            hooks,
            |a| *a == HookAt::RunEnd,
            by,
            Some(&mut *stop),
        )
        .await?;
        if outcome != "completed" {
            let _ = self
                .fire(conn, seq, Some(i), hooks, |a| *a == HookAt::Abort, by, None)
                .await;
            return Err(format!("the run ended {outcome}"));
        }
        Ok(outcome)
    }

    /// Carry out every hook at the point `at` picks, in order.
    /// `stop`: the series' stop, which cancels an instrument's answer awaited;
    /// `None` for the abort hooks, carried out after a stop.
    #[allow(clippy::too_many_arguments)]
    async fn fire(
        &self,
        conn: &Conn,
        seq: &Sequence,
        step: Option<usize>,
        hooks: &[Hook],
        at: impl Fn(&HookAt) -> bool,
        by: &str,
        mut stop: Option<&mut tokio::sync::watch::Receiver<bool>>,
    ) -> Result<(), String> {
        for h in hooks.iter().filter(|h| at(&h.at)) {
            self.act(conn, seq, step, h, by, stop.as_deref_mut())
                .await?;
        }
        Ok(())
    }

    /// One hook. An instrument's command is sent only while the series' owner
    /// holds the seat as at the start, checked just before it is sent.
    async fn act(
        &self,
        _conn: &Conn,
        seq: &Sequence,
        step: Option<usize>,
        h: &Hook,
        by: &str,
        stop: Option<&mut tokio::sync::watch::Receiver<bool>>,
    ) -> Result<(), String> {
        let at = h.at.name();
        match &h.act {
            HookDo::Note(text) => {
                self.seq_entry(seq, step, format!("hook {at}: {text}"), by)
                    .await;
                Ok(())
            }
            HookDo::Action {
                instrument,
                command,
                args,
            } => {
                let p = self
                    .providers()
                    .instruments
                    .ok_or("no instrument provider")?;
                if let Err(why) = self.owner_check().await {
                    let text = format!("hook {at}: {instrument}: {command} not sent: {why}");
                    self.seq_entry(seq, step, text, by).await;
                    return Err(why);
                }
                let call = async {
                    p.action(instrument, command, args)
                        .await
                        .map_err(|e| e.to_string())
                };
                let r = match stop {
                    Some(stop) => {
                        if Self::stopping(stop) {
                            return Err(self.stop_words());
                        }
                        self.unless_stopped(stop, call).await
                    }
                    None => call.await,
                };
                let text = match &r {
                    Ok(a) => format!("hook {at}: {instrument}: {command} answered {a}"),
                    Err(e) => format!("hook {at}: {instrument}: {command} failed: {e}"),
                };
                self.seq_entry(seq, step, text.clone(), by).await;
                r.map(|_| ()).map_err(|_| text)
            }
        }
    }
}

/// The method that reads `module`'s run state.
fn state_method_of(module: &str) -> String {
    match module {
        "mimo_random" | "model_finder" => format!("{module}.status"),
        m => format!("{m}.state"),
    }
}

/// Whether the series still needs its owner's seat: a step other than a person's
/// is left (the current one counts until its run has ended).
fn needs_seat(seq: &Sequence, current: Option<usize>, run_ended: bool) -> bool {
    let from = current.unwrap_or(0);
    seq.steps
        .iter()
        .enumerate()
        .skip(from)
        .any(|(i, s)| !matches!(s, Step::Person { .. }) && !(Some(i) == current && run_ended))
}

/// Append one JSON line to `path`, written through.
fn append_line(path: &std::path::Path, line: &Value) -> std::io::Result<()> {
    let mut bytes = serde_json::to_vec(line)?;
    bytes.push(b'\n');
    let mut f = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)?;
    f.write_all(&bytes)?;
    f.sync_data()
}

fn no_sequence() -> MethodError {
    refused(
        "no_sequence",
        "No sequence is loaded (sequence.load).".into(),
        json!({}),
    )
}
