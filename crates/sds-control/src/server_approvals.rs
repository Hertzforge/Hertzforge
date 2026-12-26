//! Approvals and Gate 2 in the service (schema/PROTOCOL.md, "Agent Seat",
//! "Approvals"): `seat.request`, `seat.approve`, `seat.decline`, `seat.why`,
//! `seat.answer` and `seat.setup_ready`; the approval check on an agent's start;
//! what voids the approvals; and `run.outcome`, a run's end for an agent client on
//! another computer. The state is [`crate::approvals::Approvals`], kept in the
//! session.
//!
//! Every decision is an event to every connection and a note in a live run's log,
//! naming who sent it.

use super::seat_methods::{agent_name, note_live};
use super::sequence_methods::from_runner;
use super::{Conn, Inner, Service, DRIVE_METHODS};
use crate::approvals::{self, Kind, Step};
use crate::protocol::{ErrorCode, MethodError};
use crate::seat;
use crate::seat_protected;
use serde_json::{json, Map, Value};
use std::sync::Arc;

/// What a call changed that the approvals and Gate 2 depend on, taken before it.
pub(super) struct Marks {
    revision: u64,
    station: Value,
}

/// The module a method belongs to (`random.start` -> `random`).
fn module_of(method: &str) -> &str {
    method.split('.').next().unwrap_or(method)
}

/// A drive verb that begins a run: the one an approval is used by.
pub(super) fn begins_run(method: &str) -> bool {
    method.ends_with(".arm") || method.ends_with(".start")
}

fn bad(reason: &'static str, message: String, detail: Value) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message).with_detail(detail)
}

fn str_param<'a>(params: &'a Map<String, Value>, key: &str) -> Result<&'a str, MethodError> {
    params
        .get(key)
        .and_then(Value::as_str)
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| MethodError::bad_params(key, "a non-empty string is required"))
}

fn module_live(inner: &Inner, module: &str) -> bool {
    match module {
        "random" => inner.random_live(),
        "mimo_random" => inner.mimo_live(),
        "shock" => inner.shock_live(),
        "srs" => inner.srs_live(),
        "mimo_shock" => inner.mimo_shock_live(),
        "mimo_sine" => inner.mimo_sine_live(),
        "mimo_twr" => inner.mimo_twr_live(),
        "sine" => inner.sine_live(),
        "mixed" => inner.mixed_live(),
        "mimo_mixed" => inner.mimo_mixed_live(),
        "twr" => inner.twr_live(),
        "explorer" => inner.explorer_live(),
        "recorder" => inner.recorder_live(),
        "playback" => inner.playback_live(),
        "modal_test" => inner.modal_test_live(),
        "model_finder" => inner.model_finder_live(),
        _ => false,
    }
}

/// Refused `sequence_bound`: the approval is bound to a sequence, and only its
/// runner (`sequence.start`) uses it.
fn sequence_bound(method: &str, module: &str) -> MethodError {
    bad(
        "sequence_bound",
        format!(
            "{method} would use an approval bound to a sequence: its runs are made by the \
             series (sequence.start), with its person steps, waits and stop rules, never by \
             a direct call."
        ),
        json!({"method": method, "module": module}),
    )
}

/// How the session names a connection, and the person who handed the seat to an
/// agent by the name they held it under.
fn who(inner: &Inner, conn: &Conn) -> String {
    match inner.session.agent_seat() {
        Some(s) if s.handed_by.conn == conn.id => s.handed_by.name.clone(),
        _ => inner.session.client_name(conn.id, &conn.peer),
    }
}

impl Service {
    /// The digest of the setup `module` is configured with now, if it has one.
    fn current_digest(&self, module: &str) -> Option<String> {
        let p = seat_protected::of_module(module)?;
        let setup = self.baseline_of(p.method)?;
        Some(approvals::digest(module, &setup))
    }

    /// An agent's configure carrying exactly the setup of the next run of an
    /// approved request: the person approved the change, protected settings and all.
    pub(super) async fn approved_change(&self, method: &str, params: &Map<String, Value>) -> bool {
        let Some(p) = seat_protected::of(method) else {
            return false;
        };
        let Some(setup) = params.get(p.param).filter(|c| c.is_object()) else {
            return false;
        };
        if params.get("dry_run") == Some(&Value::Bool(true)) {
            return false;
        }
        let d = approvals::digest(module_of(method), setup);
        let inner = self.inner.lock().await;
        inner
            .session
            .approvals
            .approved_setup(method, &d, from_runner())
            .is_some()
    }

    /// Gate 2 and an approval in force, for the seat's decision.
    pub(super) fn approval_standing(inner: &Inner) -> (bool, bool) {
        let a = &inner.session.approvals;
        (a.setup_ready.is_some(), a.any_approved())
    }

    /// An agent's drive verb: allowed under the approval of the run in force for
    /// its module; a start (`*.arm`, `*.start`) may use an unused approval matching
    /// the module and the setup configured now. `Ok(Some(digest))`: the call uses
    /// that approval once it is carried out.
    pub(super) async fn approval_check(&self, method: &str) -> Result<Option<String>, MethodError> {
        if !DRIVE_METHODS.contains(&method) {
            return Ok(None);
        }
        let module = module_of(method);
        let digest = self.current_digest(module);
        let inner = self.inner.lock().await;
        let a = &inner.session.approvals;
        let runner = from_runner();
        if a.in_force_for(module, module_live(&inner, module)) {
            // A sequence's run is its runner's: the agent's own drive verbs would
            // skip the series' checks (its warnings, its holds, its stop rules).
            if a.in_force.as_ref().is_some_and(|f| f.sequence.is_some()) && !runner {
                return Err(sequence_bound(method, module));
            }
            return Ok(None);
        }
        if begins_run(method) {
            if let Some(d) = digest.as_deref().filter(|d| a.can_start(module, d, runner)) {
                // The next run of a series: its hand-off's terms still hold (a
                // sequence's runner checks them at each step itself).
                if !runner {
                    if let Err((reason, why)) = self.series_hold(&inner) {
                        drop(inner);
                        self.tell(
                            crate::notify::Event::Person,
                            "Hertzforge: a series waits for a person".into(),
                            format!("The agent's next run was refused: {why}."),
                            json!({"why": reason, "method": method}),
                        );
                        return Err(bad(
                            reason,
                            format!(
                                "{method} starts no run: {why}. A person takes the seat back \
                                 or hands it off again."
                            ),
                            json!({"method": method, "module": module}),
                        ));
                    }
                }
                return Ok(Some(d.to_owned()));
            }
            if digest
                .as_deref()
                .is_some_and(|d| a.sequence_bound(module, d))
            {
                return Err(sequence_bound(method, module));
            }
        }
        Err(bad(
            "not_approved",
            format!(
                "{method} needs a person's approval of this run: no unused approval matches \
                 {module} on the setup configured now (seat.request, then a person's \
                 seat.approve)."
            ),
            json!({"method": method, "module": module, "digest": digest}),
        ))
    }

    /// Refused `start_pending` while an agent's start waits for the station.
    pub(super) async fn no_start_pending(&self, method: &str) -> Result<(), MethodError> {
        let inner = self.inner.lock().await;
        match &inner.session.approvals.pending {
            Some(p) => Err(bad(
                "start_pending",
                format!(
                    "An agent's start of {} is waiting for the station; {method} waits for \
                     its answer. A take-back or a stop is taken at once.",
                    p.module
                ),
                json!({"method": method, "module": p.module}),
            )),
            None => Ok(()),
        }
    }

    /// Before an agent's start is carried out, under the seat's lock: the start is
    /// pending, so the lock can be let go while the station is made ready. A second
    /// start meanwhile is refused `start_pending`.
    pub(super) async fn begin_start(
        &self,
        method: &str,
        uses: &Option<String>,
    ) -> Result<(), MethodError> {
        let mut inner = self.inner.lock().await;
        let under = inner.session.hand_off_key();
        let a = &mut inner.session.approvals;
        if let Some(p) = &a.pending {
            return Err(bad(
                "start_pending",
                format!("A start of {} is under way; wait for its answer.", p.module),
                json!({"method": method, "module": p.module}),
            ));
        }
        a.pending = Some(approvals::Pending {
            module: module_of(method).to_owned(),
            digest: uses.clone(),
            under,
        });
        self.seat_closing_for(&inner, module_of(method));
        Ok(())
    }

    /// After an agent's start was carried out (`done`), the station ready: the
    /// approval and the hand-off it was checked under must still stand, or the run
    /// is stopped at once and the start refused `approval_void`. When they stand,
    /// the approval's run is used.
    pub(super) async fn finish_start(
        &self,
        client_name: &str,
        method: &str,
        done: bool,
    ) -> Result<(), MethodError> {
        let module = module_of(method);
        let mut inner = self.inner.lock().await;
        let key = inner.session.hand_off_key();
        let pending = inner.session.approvals.pending.take();
        if !done {
            // Nothing began: the run scope's note waits for a run it has seen.
            self.sync_seat_closing(&inner);
            return Ok(());
        }
        let standing = pending.as_ref().is_some_and(|p| {
            p.module == module
                && p.under == key
                && (p.digest.is_some()
                    || inner
                        .session
                        .approvals
                        .in_force_for(module, module_live(&inner, module)))
        });
        if !standing {
            let by = format!("{client_name}'s start, its approval void");
            self.safe_stop_all(inner, &by).await;
            return Err(bad(
                "approval_void",
                format!(
                    "The approval {method} was checked against was voided (a take-back, \
                     a change of the setup, the table or the station) before the run \
                     began; the run was stopped."
                ),
                json!({"method": method, "module": module}),
            ));
        }
        // The run began: it is the one a run scope lasts for, from now.
        if let Some(a) = inner.session.agent_seat_mut() {
            a.saw_run = true;
            a.run_module = Some(module.to_owned());
        }
        if let Some(digest) = pending.and_then(|p| p.digest) {
            self.use_approval(&mut inner, client_name, method, &digest);
        }
        self.sync_seat_closing(&inner);
        Ok(())
    }

    /// The agent's start was carried out: its approval's run is used.
    fn use_approval(&self, inner: &mut Inner, client_name: &str, method: &str, digest: &str) {
        let module = module_of(method);
        let Some(used) = inner.session.approvals.start(module, digest, from_runner()) else {
            return;
        };
        // A start was carried out: the run began, even one so short that it is over
        // already. An arm counts once the run is live.
        if method.ends_with(".start") || module_live(inner, module) {
            inner.session.approvals.seen_live();
        }
        let data = json!({"id": used.id, "run": used.run, "left": used.left, "module": module,
                          "digest": digest, "method": method, "by": client_name});
        self.emit("seat.approval_used", data.clone());
        note_live(
            inner,
            format!(
                "{client_name} started {module} under approval {} (run {}; {} left)",
                used.id,
                used.run + 1,
                used.left
            ),
            json!({"action": "approval_used", "by": client_name, "id": used.id, "run": used.run}),
        );
        self.session_changed(inner);
    }

    pub(super) async fn marks(&self) -> Marks {
        let inner = self.inner.lock().await;
        Marks {
            revision: inner.table.revision,
            station: inner.stations.selected_json(),
        }
    }

    /// After a call was carried out: a setup change other than the approved one
    /// voids every request; a channel table or station change voids them and clears
    /// Gate 2.
    pub(super) async fn after_change(
        &self,
        conn: &Conn,
        method: &str,
        params: &Map<String, Value>,
        setup_changed: Option<Value>,
        before: Marks,
    ) {
        let mut inner = self.inner.lock().await;
        let by = who(&inner, conn);
        let table = inner.table.revision != before.revision;
        let station = inner.stations.selected_json() != before.station;
        let mut reason = None;
        if let Some(setup) = setup_changed {
            let d = approvals::digest(module_of(method), &setup);
            if inner
                .session
                .approvals
                .approved_setup(method, &d, true)
                .is_none()
            {
                reason = Some(format!("the setup changed ({method})"));
            }
        }
        if seat_protected::changes_run_inputs(method, params) {
            reason = Some(format!("the run's inputs changed ({method})"));
        }
        if table || station {
            reason = Some(if table {
                "the channel table changed".to_owned()
            } else {
                "the station changed".to_owned()
            });
            if inner.session.approvals.clear_ready() {
                let why = reason.clone().unwrap_or_default();
                self.emit(
                    "seat.setup_ready",
                    json!({"ready": false, "by": by, "reason": why}),
                );
                note_live(
                    &inner,
                    format!("Gate 2 cleared: {why} ({by})"),
                    json!({"action": "setup_ready", "ready": false, "by": by}),
                );
                self.session_changed(&inner);
            }
        }
        let Some(reason) = reason else {
            return;
        };
        let starting = inner.session.approvals.pending.is_some();
        let ids = inner.session.approvals.void_all();
        if !ids.is_empty() {
            self.emit(
                "seat.approval_void",
                json!({"ids": ids, "reason": reason, "by": by}),
            );
            note_live(
                &inner,
                format!("{} voided: {reason} ({by})", ids.join(", ")),
                json!({"action": "approval_void", "ids": ids, "by": by}),
            );
            self.session_changed(&inner);
        }
        if starting {
            // An agent's start under way on what was just voided: stopped now.
            self.safe_stop_all(inner, &by).await;
        }
    }

    /// The requests and the approval in force belong to the hand-off they were made
    /// under: once the seat is taken back, handed off again or returned, they are
    /// void, and the event says so. True when an agent's start under way was among
    /// them: the caller stops it.
    pub(super) fn hand_off_void(&self, inner: &mut Inner, by: &str) -> bool {
        let key = inner.session.hand_off_key();
        let a = &mut inner.session.approvals;
        if a.under.is_none() || a.under == key {
            return false;
        }
        let starting = a.pending.is_some();
        let reason = if key.is_none() {
            "the agent's hand-off ended"
        } else {
            "the seat was handed off again"
        };
        a.under = None;
        let ids = a.void_all();
        if ids.is_empty() {
            return starting;
        }
        self.emit(
            "seat.approval_void",
            json!({"ids": ids, "reason": reason, "by": by}),
        );
        note_live(
            inner,
            format!("{} voided: {reason} ({by})", ids.join(", ")),
            json!({"action": "approval_void", "ids": ids, "by": by}),
        );
        self.session_changed(inner);
        starting
    }

    /// After a call: the approvals of a hand-off that is over are void, and an
    /// agent's start under way on them is stopped.
    pub(super) async fn after_seat(&self, conn: &Conn) {
        let mut inner = self.inner.lock().await;
        let by = who(&inner, conn);
        if self.hand_off_void(&mut inner, &by) {
            self.safe_stop_all(inner, &by).await;
        }
    }

    /// `seat.request`: an agent client at level 3 asks to run (the setup configured
    /// now, or the one it carries) or to run a series (each run's setup carried).
    pub(super) async fn seat_request(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let Some(client) = &conn.agent else {
            return Err(bad(
                "agent_only",
                "seat.request is an agent client's; a person starts a run themselves.".into(),
                json!({}),
            ));
        };
        let kind = Kind::from_name(str_param(params, "kind")?)
            .ok_or_else(|| MethodError::bad_params("kind", "\"run\" or \"series\""))?;
        let note = params
            .get("note")
            .and_then(Value::as_str)
            .map(str::to_owned);
        // `before`: the setup the run follows (the series' previous run of the same
        // module), else the one configured now.
        let step = |module: &str,
                    setup: Option<&Value>,
                    before: Option<&Value>|
         -> Result<Step, MethodError> {
            let p = seat_protected::of_module(module).ok_or_else(|| {
                MethodError::bad_params("module", "a module with a setup (random, shock, ...)")
            })?;
            let now = self.baseline_of(p.method);
            let (digest, mut checks, carried) = match setup {
                Some(s) if s.is_object() => {
                    (approvals::digest(module, s), Value::Null, Some(s.clone()))
                }
                Some(_) => return Err(MethodError::bad_params("config", "an object")),
                None => {
                    let s = now.clone().ok_or_else(|| {
                        bad(
                            "not_configured",
                            format!("{module} has no setup configured to ask for."),
                            json!({"module": module}),
                        )
                    })?;
                    let checks = self.checks().get(p.method).cloned().unwrap_or(Value::Null);
                    (approvals::digest(module, &s), checks, None)
                }
            };
            if let Some(s) = &carried {
                let fields = seat_protected::changes(p, before.or(now.as_ref()), s);
                if !fields.is_empty() {
                    let mut m = Map::new();
                    m.insert("protected_changes".into(), json!(fields));
                    checks = Value::Object(m);
                }
            }
            Ok(Step {
                module: module.to_owned(),
                method: p.method,
                digest,
                setup: carried,
                checks,
                used: false,
            })
        };
        // A series bound to the loaded sequence: its run steps, its digest.
        let bound = match params.get("sequence") {
            None => None,
            Some(Value::Bool(true)) if kind == Kind::Series && !params.contains_key("runs") => {
                Some(self.sequence_to_request()?)
            }
            Some(_) => {
                return Err(MethodError::bad_params(
                    "sequence",
                    "true, with kind \"series\" and no runs (the loaded sequence's runs)",
                ))
            }
        };
        let steps = match (kind, &bound) {
            (Kind::Series, Some(seq)) => {
                let mut steps = Vec::new();
                let mut last: std::collections::HashMap<&str, &Value> = Default::default();
                for (module, config) in seq.runs() {
                    steps.push(step(module, Some(config), last.get(module).copied())?);
                    last.insert(module, config);
                }
                steps
            }
            (Kind::Run, _) => vec![step(
                str_param(params, "module")?,
                params.get("config"),
                None,
            )?],
            (Kind::Series, None) => {
                let runs = params
                    .get("runs")
                    .and_then(Value::as_array)
                    .filter(|r| !r.is_empty())
                    .ok_or_else(|| {
                        MethodError::bad_params("runs", "a non-empty list of {module, config}")
                    })?;
                let mut steps = Vec::new();
                let mut last: std::collections::HashMap<&str, &Value> = Default::default();
                for r in runs {
                    let module = r
                        .get("module")
                        .and_then(Value::as_str)
                        .ok_or_else(|| MethodError::bad_params("runs[].module", "a module name"))?;
                    let config = r.get("config").filter(|c| c.is_object()).ok_or_else(|| {
                        MethodError::bad_params("runs[].config", "each run's setup, an object")
                    })?;
                    steps.push(step(module, Some(config), last.get(module).copied())?);
                    last.insert(module, config);
                }
                steps
            }
        };
        let mut inner = self.inner.lock().await;
        let by = agent_name(client);
        let key = inner.session.hand_off_key();
        if inner.session.approvals.under != key {
            let _ = self.hand_off_void(&mut inner, &by);
        }
        inner.session.approvals.under = key;
        let r = inner
            .session
            .approvals
            .request(kind, &client.name, note, steps)
            .id
            .clone();
        if let Some(seq) = &bound {
            inner
                .session
                .approvals
                .bind_sequence(&r, &seq.name, &seq.digest);
        }
        let r = inner
            .session
            .approvals
            .get(&r)
            .map(|q| q.to_json())
            .unwrap_or(Value::Null);
        self.emit("seat.request", json!({"request": r, "by": by}));
        self.tell(
            crate::notify::Event::Person,
            format!("Hertzforge: {by} asks a person to approve"),
            format!(
                "{by} requested approval ({}); a person at the station reviews it, says the \
                 setup is ready and approves or declines.",
                r.get("id").and_then(Value::as_str).unwrap_or("a request")
            ),
            json!({"why": "approval_request", "by": by, "id": r.get("id"),
                   "kind": r.get("kind")}),
        );
        note_live(
            &inner,
            format!(
                "{by} requested {} {}",
                kind.name(),
                r["id"].as_str().unwrap_or("")
            ),
            json!({"action": "seat_request", "by": by, "id": r["id"]}),
        );
        self.session_changed(&inner);
        Ok(r)
    }

    fn person_only(conn: &Conn, method: &str) -> Result<(), MethodError> {
        match conn.agent {
            Some(_) => Err(seat::refuse(
                "person_only",
                format!("{method} is a person's decision; an agent client cannot send it."),
                json!({"method": method}),
            )),
            None => Ok(()),
        }
    }

    /// `seat.approve`, `seat.decline`, `seat.why`, `seat.setup_ready`: a person's,
    /// from any person connection, holding the seat or not.
    pub(super) async fn seat_decide(
        &self,
        conn: &Conn,
        method: &str,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        Self::person_only(conn, method)?;
        let mut inner = self.inner.lock().await;
        let by = who(&inner, conn);
        let a = &mut inner.session.approvals;
        let (topic, data, text) = match method {
            "seat.setup_ready" => {
                let ready = params.get("ready").and_then(Value::as_bool).unwrap_or(true);
                let changed = if ready {
                    a.set_ready(&by)
                } else {
                    a.clear_ready()
                };
                if !changed {
                    return Ok(json!({"ready": ready, "changed": false}));
                }
                (
                    "seat.setup_ready",
                    json!({"ready": ready, "by": by, "reason": Value::Null}),
                    if ready {
                        format!("{by} marked the setup ready (Gate 2)")
                    } else {
                        format!("{by} cleared the setup's readiness (Gate 2)")
                    },
                )
            }
            "seat.approve" => {
                let id = str_param(params, "id")?;
                let r = a.approve(id, &by)?.to_json();
                (
                    "seat.approved",
                    json!({"id": id, "by": by, "request": r}),
                    format!("{by} approved {id}"),
                )
            }
            "seat.decline" => {
                let id = str_param(params, "id")?;
                let reason = params.get("reason").and_then(Value::as_str).unwrap_or("");
                a.decline(id)?;
                (
                    "seat.declined",
                    json!({"id": id, "by": by, "reason": reason}),
                    format!("{by} declined {id}: {reason}"),
                )
            }
            _ => {
                let id = str_param(params, "id")?;
                let question = str_param(params, "question")?;
                a.ask(id, &by, question)?;
                (
                    "seat.why",
                    json!({"id": id, "by": by, "question": question}),
                    format!("{by} asked about {id}: {question}"),
                )
            }
        };
        self.emit(topic, data.clone());
        note_live(
            &inner,
            text,
            json!({"action": topic.trim_start_matches("seat."), "by": by}),
        );
        self.session_changed(&inner);
        Ok(data)
    }

    /// `seat.answer`: the agent that made a request answers a person's question.
    pub(super) async fn seat_answer(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let Some(client) = &conn.agent else {
            return Err(bad(
                "agent_only",
                "seat.answer is the requesting agent client's.".into(),
                json!({}),
            ));
        };
        let id = str_param(params, "id")?;
        let text = str_param(params, "text")?;
        let mut inner = self.inner.lock().await;
        inner.session.approvals.answer(id, &client.name, text)?;
        let by = agent_name(client);
        let data = json!({"id": id, "by": by, "text": text});
        self.emit("seat.answer", data.clone());
        note_live(
            &inner,
            format!("{by} answered about {id}: {text}"),
            json!({"action": "answer", "by": by, "id": id}),
        );
        self.session_changed(&inner);
        Ok(data)
    }

    /// The orphan clock's tick: the run in force has ended. True when the last run
    /// of a series ended (a series hand-off then ends).
    pub(super) fn approvals_tick(&self, inner: &mut Inner) -> Option<String> {
        // The approvals are taken out while the runs are looked at.
        let mut a = std::mem::take(&mut inner.session.approvals);
        let ended = a.tick(&|m: &str| module_live(inner, m));
        inner.session.approvals = a;
        match ended {
            Some(f) => {
                // A series' last run: its record may still be closing, so the seat's
                // note for it is marked as that run's before the change is told.
                // Telling it clears a note still standing once no approval is in
                // force, and the record would then close without it.
                if f.ends_series {
                    self.seat_note_run_ended();
                }
                self.session_changed(inner);
                f.ends_series.then_some(f.module)
            }
            None => None,
        }
    }

    /// `run.outcome {module}`: the module's last run, as its record's `end.json`
    /// says, with the run's folder, so an agent client on another computer needs no
    /// access to the station's disk.
    pub(super) async fn run_outcome(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let module = str_param(params, "module")?;
        let state_method = if matches!(module, "mimo_random" | "model_finder") {
            format!("{module}.status")
        } else {
            format!("{module}.state")
        };
        if seat::classify(&state_method).is_none() {
            return Err(MethodError::bad_params(
                "module",
                "a module that keeps run records",
            ));
        }
        let (state, _) = Box::pin(self.dispatch(conn, &state_method, &Map::new())).await?;
        let folder = state
            .get("record")
            .and_then(|r| r.get("folder"))
            .and_then(Value::as_str)
            .map(str::to_owned);
        let end = match &folder {
            Some(f) => {
                let path = std::path::Path::new(f).join("end.json");
                std::fs::read(&path)
                    .ok()
                    .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
            }
            None => None,
        };
        Ok(json!({
            "module": module,
            "state": state.get("state").cloned().unwrap_or(Value::Null),
            "folder": folder,
            "complete": end.is_some(),
            "end": end,
        }))
    }
}
