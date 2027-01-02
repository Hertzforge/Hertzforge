//! The agent seat in the service (schema/PROTOCOL.md, "Agent Seat"): the gate every
//! agent connection's call passes, the refusals it logs, `seat.hand_off` and
//! `seat.take_back`, and the hand-off's run scope and stop conditions, run on the
//! orphan clock's tick.
//!
//! A person's call never passes through here: [`Service::call_with`] dispatches it
//! as it always has.

use super::{Conn, Inner, Service};
use crate::agent_client::{AgentClient, SiteCeiling};
use crate::codec::Arrays;
use crate::notify::Event;
use crate::protocol::{self, ErrorCode, MethodError};
use crate::seat::{self, Class, Level, Scope, Standing, StopOn};
use crate::seat_protected;
use crate::session::ConnId;
use crate::table;
use serde_json::{json, Map, Value};
use std::collections::{HashMap, HashSet};
use std::sync::Arc;
use std::time::Instant;

/// How a call is to be taken beyond its method and params.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct CallFlags {
    /// The call carries a change a person approved: an agent's configure may then
    /// change protected settings.
    pub person_approved: bool,
}

/// How the run log and the seat's events name an agent client.
pub fn agent_name(client: &AgentClient) -> String {
    format!("{} (agent)", client.name)
}

impl Service {
    /// Put a notification on the queue (`crate::notify`); never waits.
    pub(super) fn tell(&self, event: Event, title: String, text: String, data: Value) {
        self.opts.record.notify.notify(event, title, text, data);
    }

    /// Whether a series an agent holds the seat for may take its next step (or an
    /// agent start the next run of an approved series). `Ok` unless the agent holds
    /// a series scope and: handed off without walk-away, no person's connection has
    /// been open for [`super::ServiceOptions::person_grace`] (`person_absent`); or
    /// handed off for walk-away, the setting no longer allows it or has no channel
    /// it relies on, or the last [`crate::notify::LAPSE_AFTER`] alarm and run-end
    /// messages to every such channel were not delivered (`walk_away_lapsed`).
    pub(super) fn series_hold(&self, inner: &Inner) -> Result<(), (&'static str, String)> {
        let Some(a) = inner.session.agent_seat() else {
            return Ok(());
        };
        if a.scope != Scope::Series {
            return Ok(());
        }
        if a.walk_away {
            let summary = self.seat_summary();
            if let Some((_, words)) = summary.walk_away_refusal() {
                return Err((
                    "walk_away_lapsed",
                    format!("walk-away no longer holds: {words}"),
                ));
            }
            let notify = &self.opts.record.notify;
            if summary.walk_away_channels().all(|c| notify.lapsed(&c.name)) {
                return Err((
                    "walk_away_lapsed",
                    format!(
                        "walk-away no longer holds: the last {} alarm and run-end messages \
                         to every channel it relies on were not delivered",
                        crate::notify::LAPSE_AFTER
                    ),
                ));
            }
            return Ok(());
        }
        let gone = *self.people_gone();
        match gone {
            Some(t) if t.elapsed() >= self.opts.person_grace => Err((
                "person_absent",
                format!(
                    "no person has been connected to the service for {} s, and the series \
                     was not handed off for walk-away",
                    t.elapsed().as_secs()
                ),
            )),
            _ => Ok(()),
        }
    }

    /// What the notification queue dropped or discarded since the last look: an
    /// event to every connection and a note in every live run's log, each.
    pub(super) async fn notify_reports(&self) {
        let reports = self.opts.record.notify.take_reports();
        if reports.is_empty() {
            return;
        }
        let inner = self.inner.lock().await;
        for r in reports {
            let to = r["channel"]
                .as_str()
                .map_or(String::new(), |c| format!(" to channel {c}"));
            let text = format!(
                "notification {}{to} not sent: {} ({})",
                r["event"].as_str().unwrap_or_default(),
                r["why"].as_str().unwrap_or_default(),
                r["title"].as_str().unwrap_or_default()
            );
            let mut data = r.clone();
            data["action"] = json!("notification_dropped");
            note_live(&inner, text, data);
            self.emit("seat.notify_dropped", r);
        }
    }

    pub(super) fn peers(&self) -> std::sync::MutexGuard<'_, HashMap<ConnId, super::Peer>> {
        match self.peers.lock() {
            Ok(p) => p,
            Err(p) => p.into_inner(),
        }
    }

    pub(super) fn people_gone(&self) -> std::sync::MutexGuard<'_, Option<Instant>> {
        match self.people_gone.lock() {
            Ok(p) => p,
            Err(p) => p.into_inner(),
        }
    }

    /// The connections open now.
    pub(super) fn open_conns(&self) -> HashSet<ConnId> {
        self.peers().keys().copied().collect()
    }

    /// Set where the site's ceiling on agent levels comes from (the station
    /// setting); [`crate::agent_client::SeatOff`] until it is set.
    pub fn set_site_ceiling(&self, ceiling: Arc<dyn SiteCeiling>) {
        match self.site_ceiling.write() {
            Ok(mut c) => *c = ceiling,
            Err(p) => *p.into_inner() = ceiling,
        }
    }

    /// The site's ceiling now.
    pub fn site_level(&self) -> Level {
        self.site_ceiling_source().level()
    }

    /// Where the site's ceiling comes from now ([`Service::set_site_ceiling`]).
    pub(super) fn site_ceiling_source(&self) -> Arc<dyn SiteCeiling> {
        match self.site_ceiling.read() {
            Ok(c) => c.clone(),
            Err(p) => p.into_inner().clone(),
        }
    }

    /// While an agent holds the seat, the `level` that `session.state` and
    /// `session.changed` carry is the one its calls are held to now: the hand-off's,
    /// at most the site's and the client's ceilings. `handed_level` is the level
    /// handed off.
    pub(super) fn usable_level(&self, inner: &Inner, mut members: Value) -> Value {
        let Some(a) = inner.session.agent_seat() else {
            return members;
        };
        if let Some(m) = members.as_object_mut().filter(|m| m.contains_key("level")) {
            let usable = a.level.min(self.site_level()).min(a.client.ceiling);
            m.insert("level".into(), usable.number().into());
            m.insert("handed_level".into(), a.level.number().into());
        }
        members
    }

    fn baselines(&self) -> std::sync::MutexGuard<'_, HashMap<&'static str, Value>> {
        match self.baselines.lock() {
            Ok(b) => b,
            Err(p) => p.into_inner(),
        }
    }

    /// After a configure that was carried out (not a dry run), keep what it set: the
    /// protected settings an agent is held to are the ones last configured, even
    /// after the configuration is cleared.
    pub(super) fn keep_baseline(
        &self,
        method: &str,
        params: &Map<String, Value>,
        answer: &Value,
    ) -> Option<Value> {
        let p = seat_protected::of(method)?;
        if params.get("dry_run") == Some(&Value::Bool(true)) {
            return None;
        }
        let config = params.get(p.param).filter(|c| c.is_object())?;
        self.checks()
            .insert(p.method, seat_protected::checks_of(answer));
        let old = self.baselines().insert(p.method, config.clone());
        (old.as_ref() != Some(config)).then(|| config.clone())
    }

    /// The pre-run checks the last accepted setup of each setup method answered.
    pub(super) fn checks(&self) -> std::sync::MutexGuard<'_, HashMap<&'static str, Value>> {
        match self.checks.lock() {
            Ok(c) => c,
            Err(p) => p.into_inner(),
        }
    }

    /// The setup method's last accepted setup.
    pub(super) fn baseline_of(&self, method: &str) -> Option<Value> {
        self.baselines().get(method).cloned()
    }

    /// An agent connection's call: the gate, then the method, then what its answer
    /// means for the hand-off's stop conditions. Every refusal is told to every
    /// connection (`seat.refused`) and written to a live run's log.
    pub(super) async fn agent_call(
        self: &Arc<Self>,
        conn: &Conn,
        client: &AgentClient,
        method: &str,
        params: &Map<String, Value>,
        flags: CallFlags,
        serial: &mut Option<tokio::sync::MutexGuard<'_, ()>>,
    ) -> Result<(Value, Arrays), MethodError> {
        // A configure applying the next approved run's own setup carries the
        // person's approval, for that request only.
        let flags = CallFlags {
            person_approved: flags.person_approved || self.approved_change(method, params).await,
        };
        let uses = match self.agent_gate(conn, client, method, params, flags).await {
            Ok(class) => match self.warning_check(conn, method, class).await {
                Ok(()) => self.approval_check(method).await,
                Err(e) => Err(e),
            },
            Err(e) => Err(e),
        };
        let uses = match uses {
            Ok(u) => u,
            Err(e) => {
                self.agent_refused(client, method, &e).await;
                return Err(e);
            }
        };
        // A start is pending while the station is made ready, without the seat's
        // lock, so a take-back or a stop never waits behind it; it is checked again
        // before its approval is used.
        let starting =
            super::approval_methods::begins_run(method) && super::DRIVE_METHODS.contains(&method);
        if starting {
            if let Err(e) = self.begin_start(method, &uses).await {
                self.agent_refused(client, method, &e).await;
                return Err(e);
            }
            serial.take();
        }
        let word = match starting {
            true => self.approved_above_spec(method, uses.as_deref()).await,
            false => None,
        };
        let answer = super::approval_methods::with_above_spec_word(
            word,
            Box::pin(self.dispatch(conn, method, params)),
        )
        .await;
        if starting {
            if let Err(e) = self
                .finish_start(&agent_name(client), method, answer.is_ok())
                .await
            {
                self.agent_refused(client, method, &e).await;
                return Err(e);
            }
        }
        match &answer {
            Err(e) if e.code == ErrorCode::Refused => self.agent_refused(client, method, e).await,
            Ok((result, _)) => {
                self.agent_started(conn, method).await;
                self.agent_answered(conn, method, params, result).await
            }
            Err(_) => {}
        }
        answer
    }

    async fn agent_gate(
        &self,
        conn: &Conn,
        client: &AgentClient,
        method: &str,
        params: &Map<String, Value>,
        flags: CallFlags,
    ) -> Result<Class, MethodError> {
        let Some(entry) = seat::classify(method) else {
            return Err(seat::refuse(
                "unclassified",
                format!(
                    "{method} is not in the seat's method table, so an agent client may not \
                     send it."
                ),
                json!({"method": method}),
            ));
        };
        if entry.person_only {
            return Err(seat::refuse(
                "person_only",
                seat::person_only_words(method, params),
                json!({"method": method, "class": entry.class.name()}),
            ));
        }
        let class = seat::call_class(entry, params);
        if class == Class::Prepare && !flags.person_approved {
            let fields = self.protected_changes(method, params).await;
            if !fields.is_empty() {
                let remedy = if method == "channels.set" {
                    " Send the table with seat.request (kind \"table\", or with the runs that use \
                     it): a person verifies it and it is applied."
                } else {
                    " Ask for the run with this setup in it (seat.request with its config): once a \
                     person approves it, you may configure exactly that setup."
                };
                return Err(seat::refuse(
                    "protected_setting",
                    format!(
                        "An agent client may not change {} (abort limits, drive ceilings, \
                         clipping and the protections that stop a run stay as a person set \
                         them).{remedy}",
                        fields.join(", ")
                    ),
                    json!({"method": method, "fields": fields}),
                ));
            }
        }
        let standing = {
            let mut inner = self.inner.lock().await;
            // At call time, not only on the clock's tick: a run scope whose run has
            // ended is over, and a review hold meets the stop condition `hold`.
            let live = inner.any_live();
            let open = self.open_conns();
            self.end_run_scope(&mut inner, live, &open);
            let due = inner.session.is_controller(conn.id)
                && inner
                    .session
                    .agent_seat()
                    .is_some_and(|a| a.stop_on.hold && a.suspended.is_none())
                && at_review(&inner);
            if due {
                self.suspend(&mut inner, StopOn::HOLD, json!({"method": method}));
            }
            let holds = inner.session.is_controller(conn.id);
            let held = inner.session.agent_seat().filter(|_| holds);
            let (setup_ready, approved) = Service::approval_standing(&inner);
            Standing {
                level: held.map(|a| a.level.min(self.site_level()).min(client.ceiling)),
                suspended: held.and_then(|a| a.suspended),
                setup_ready,
                approved,
            }
        };
        seat::decide(method, class, params, standing)?;
        self.path_check(method, params)?;
        Ok(class)
    }

    /// The stop condition `warning`, at call time: an agent's run-class call while
    /// the module's pre-run checks have warnings (whoever configured it) meets it.
    async fn warning_check(
        self: &Arc<Self>,
        conn: &Conn,
        method: &str,
        class: Class,
    ) -> Result<(), MethodError> {
        if class != Class::Run {
            return Ok(());
        }
        let watching = {
            let inner = self.inner.lock().await;
            inner.session.is_controller(conn.id)
                && inner
                    .session
                    .agent_seat()
                    .is_some_and(|a| a.stop_on.warning && a.suspended.is_none())
        };
        if !watching {
            return Ok(());
        }
        let module = method.split('.').next().unwrap_or(method);
        let answer = seat_protected::of_module(module)
            .and_then(|p| self.checks().get(p.method).cloned())
            .unwrap_or(Value::Null);
        let state_method = if matches!(module, "mimo_random" | "model_finder") {
            format!("{module}.status")
        } else {
            format!("{module}.state")
        };
        let state = if seat::classify(&state_method).is_some() {
            Box::pin(self.dispatch(conn, &state_method, &Map::new()))
                .await
                .map(|(v, _)| v)
                .unwrap_or(Value::Null)
        } else {
            Value::Null
        };
        if !seat::has_warnings(&answer, &state) {
            return Ok(());
        }
        let mut inner = self.inner.lock().await;
        self.suspend(
            &mut inner,
            StopOn::WARNING,
            json!({"method": method, "module": module}),
        );
        let condition = StopOn::WARNING;
        Err(seat::refuse(
            "stop_condition",
            format!(
                "A stop condition of the hand-off was met ({condition}: {module}'s pre-run \
                 checks have warnings); a person decides what happens next."
            ),
            json!({"method": method, "condition": condition}),
        ))
    }

    /// An agent's start was carried out: its run is the one a run scope lasts for.
    async fn agent_started(&self, conn: &Conn, method: &str) {
        let begins = super::DRIVE_METHODS.contains(&method)
            && (method.ends_with(".arm") || method.ends_with(".start"));
        if !begins {
            return;
        }
        let mut inner = self.inner.lock().await;
        if !inner.session.is_controller(conn.id) {
            return;
        }
        if let Some(a) = inner.session.agent_seat_mut() {
            a.saw_run = true;
            a.run_module = method.split('.').next().map(str::to_owned);
        }
        self.sync_seat_closing(&inner);
    }

    /// A run scope's "seat returns" note, kept for the record of the run it lasts
    /// for, so the run folder's own log has it (the record closes on the run's
    /// thread before the service sees the end). Kept while an agent holds the seat
    /// for a run scope whose run has been seen; cleared when the hand-off ends any
    /// other way. Called wherever the seat changes (`session_changed`).
    pub(super) fn sync_seat_closing(&self, inner: &Inner) {
        let closing = &self.opts.record.closing;
        // The run it lasts for: the one seen, or the agent's start under way.
        let pending = inner.session.approvals.pending.as_ref().map(|p| &p.module);
        let module = inner
            .session
            .agent_seat()
            .and_then(|a| match a.scope {
                Scope::Run => match a.saw_run {
                    true => a.run_module.as_ref(),
                    false => pending,
                },
                // The series' last run: the one in force that ends it, or the start
                // under way that will.
                Scope::Series => {
                    let ap = &inner.session.approvals;
                    match &ap.in_force {
                        Some(f) if f.ends_series => Some(&f.module),
                        _ => ap.pending.as_ref().and_then(|p| {
                            let d = p.digest.as_deref()?;
                            ap.ends_series_if_started(&p.module, d).then_some(&p.module)
                        }),
                    }
                }
                _ => None,
            })
            .cloned();
        match module {
            Some(module) => self.seat_closing_for(inner, &module),
            None => closing.clear_standing(SEAT_NOTE),
        }
    }

    /// The run the seat's closing note is kept for has ended: the note stays for
    /// that run's record, which may close after the service sees the end.
    pub(super) fn seat_note_run_ended(&self) {
        self.opts.record.closing.mark_ended(SEAT_NOTE);
    }

    /// Keep the run scope's closing note for `module`'s run, while an agent holds
    /// the seat for a run scope: set before an agent's start is carried out, so a
    /// run that ends at once still has it.
    pub(super) fn seat_closing_for(&self, inner: &Inner, module: &str) {
        let Some(a) = inner
            .session
            .agent_seat()
            .filter(|a| matches!(a.scope, Scope::Run | Scope::Series))
        else {
            return;
        };
        let (text, data) = scope_end_note(a.scope, &agent_name(&a.client), &a.handed_by.name);
        self.opts.record.closing.set(
            SEAT_NOTE,
            Some(crate::record::ClosingNote {
                owner: SEAT_NOTE,
                kind: "note",
                test: record_test(module).to_owned(),
                text,
                data,
                ended: false,
            }),
        );
    }

    /// Every file or folder an agent's call names, read or written, must resolve
    /// inside the service's data root or records root ([`seat_protected::PATH_KEYS`]),
    /// and in nothing there that a person did or set at this station
    /// ([`seat_protected::KEPT`]).
    fn path_check(&self, method: &str, params: &Map<String, Value>) -> Result<(), MethodError> {
        let roots = [self.opts.data_root.clone(), self.opts.records_root()];
        let mut named = seat_protected::path_values(&Value::Object(params.clone()));
        // A series' folders are named from the data folder, as `series.list` gives them.
        if method == "seat.request"
            && (params.get("method").and_then(Value::as_str))
                .is_some_and(|m| m.starts_with("series."))
        {
            for (_, path) in &mut named {
                *path = roots[0].join(&*path).display().to_string();
            }
        }
        let outside: Vec<&(String, String)> = named
            .iter()
            .filter(|(_, p)| !seat_protected::inside_roots(std::path::Path::new(p), &roots))
            .collect();
        let Some((member, path)) = outside.first() else {
            let kept = named.iter().find_map(|(member, path)| {
                seat_protected::kept(std::path::Path::new(path), &roots[0])
                    .map(|what| (member, path, what))
            });
            let Some((member, path, what)) = kept else {
                return Ok(());
            };
            return Err(seat::refuse(
                "station_folder",
                format!(
                    "{}; {member} ({path}) is {what}.",
                    seat_protected::KEPT_REFUSED
                ),
                json!({"method": method, "param": member, "path": path}),
            ));
        };
        Err(seat::refuse(
            "path_outside_data_root",
            format!(
                "An agent client may name files only inside the service's data folder ({}); \
                 {member} ({path}) is not.",
                roots[0].display()
            ),
            json!({"method": method, "param": member, "path": path,
                   "params": outside.iter().map(|(m, _)| m.clone()).collect::<Vec<_>>()}),
        ))
    }

    /// The protected settings `params` would change, by path.
    async fn protected_changes(&self, method: &str, params: &Map<String, Value>) -> Vec<String> {
        if method == "channels.set" {
            let Some(Ok(new)) = params.get("channels").map(table::parse_rows) else {
                return Vec::new();
            };
            let inner = self.inner.lock().await;
            let rows = |t: &[hertzforge_channel_table::Channel]| -> Vec<Value> {
                t.iter()
                    .map(|c| serde_json::to_value(c).unwrap_or(Value::Null))
                    .collect()
            };
            let (before, after) = (rows(&inner.table.table.channels), rows(&new.channels));
            let mut fields = seat_protected::table_changes(&before, &after);
            for (method, setup) in self.baselines().iter() {
                fields.extend(seat_protected::renamed(method, setup, &before, &after));
            }
            return fields;
        }
        let Some(p) = seat_protected::of(method) else {
            return Vec::new();
        };
        let Some(new) = params.get(p.param).filter(|c| c.is_object()) else {
            return Vec::new();
        };
        let old = self.baselines().get(p.method).cloned();
        seat_protected::changes(p, old.as_ref(), new)
    }

    /// Tell every connection an agent's call was refused, and write it to a live
    /// run's log.
    pub(super) async fn agent_refused(&self, client: &AgentClient, method: &str, e: &MethodError) {
        let by = agent_name(client);
        let reason = e.reason.unwrap_or("refused");
        let inner = self.inner.lock().await;
        self.emit(
            "seat.refused",
            json!({
                "method": method, "reason": reason, "message": e.message, "by": by,
                "detail": e.detail.as_deref().cloned().unwrap_or(Value::Null),
            }),
        );
        if inner.any_live() {
            note_live(
                &inner,
                format!("{by} was refused {method} ({reason})"),
                json!({"action": "seat_refused", "by": by, "method": method, "reason": reason}),
            );
        }
    }

    /// The stop condition `warning`: an agent's carried-out setup, configure, arm or
    /// start whose answer has warnings.
    async fn agent_answered(
        &self,
        conn: &Conn,
        method: &str,
        params: &Map<String, Value>,
        result: &Value,
    ) {
        let class = seat::classify(method).map(|e| seat::call_class(e, params));
        if !matches!(class, Some(Class::Prepare | Class::Run)) {
            return;
        }
        let warned = [&result["warnings"], &result["validation"]["warnings"]]
            .iter()
            .any(|w| w.as_array().is_some_and(|a| !a.is_empty()));
        if !warned {
            return;
        }
        let mut inner = self.inner.lock().await;
        let due = inner.session.is_controller(conn.id)
            && inner
                .session
                .agent_seat()
                .is_some_and(|a| a.stop_on.warning && a.suspended.is_none());
        if due {
            self.suspend(&mut inner, StopOn::WARNING, json!({"method": method}));
        }
    }

    /// A stop condition was met: the agent's run-class verbs are suspended and the
    /// person is called. The run stays as it is.
    fn suspend(&self, inner: &mut Inner, condition: &'static str, detail: Value) {
        let Some(a) = inner.session.agent_seat_mut() else {
            return;
        };
        a.suspended = Some(condition);
        let (by, handed_by) = (agent_name(&a.client), a.handed_by.name.clone());
        self.emit(
            "seat.attention",
            json!({"condition": condition, "holder": by, "handed_by": handed_by,
                   "detail": detail}),
        );
        self.tell(
            Event::Person,
            format!("Hertzforge: a person is needed (stop condition {condition})"),
            format!(
                "A stop condition of the hand-off to {by} was met ({condition}); the agent \
                 may not drive until a person decides what happens next."
            ),
            json!({"why": "stop_condition", "condition": condition, "holder": by,
                   "handed_by": handed_by}),
        );
        if inner.any_live() {
            note_live(
                inner,
                format!(
                    "stop condition met ({condition}); {by} may not drive until a person decides"
                ),
                json!({"action": "seat_attention", "by": by, "condition": condition}),
            );
        }
        self.session_changed(inner);
    }

    /// The agent holding the seat released it (or closed its connection): the seat
    /// returns to the person who handed it off, if they are connected.
    pub(super) fn agent_released(
        &self,
        inner: &mut Inner,
        conn: &Conn,
        now: Instant,
        live: bool,
    ) -> bool {
        let by = inner.session.client_name(conn.id, &conn.peer);
        let open = self.open_conns();
        let changed = inner.session.return_seat(&|c| open.contains(&c), now, live);
        if changed && live {
            if inner.session.holder_conn().is_some() {
                note_live(
                    inner,
                    format!("{by} released the seat; it returns to the person who handed it off"),
                    json!({"action": "seat_released", "by": by}),
                );
            } else {
                let secs = crate::protocol::num(inner.session.timeout().as_secs_f64());
                note_live(
                    inner,
                    format!(
                        "{by} released the seat and the person who handed it off is gone; \
                         nobody holds control, and the run stops with its controlled stop \
                         in {secs} s unless control is claimed"
                    ),
                    json!({"action": "seat_released", "by": by, "to": Value::Null}),
                );
            }
        }
        if changed {
            let to = inner
                .session
                .holder_conn()
                .map(|c| inner.session.client_name(c, ""));
            self.tell_returned(&by, to.as_deref(), "released the seat");
            self.seat_returned(inner);
        }
        changed
    }

    /// A hand-back notification: the seat went back from `agent` to `to` (a person
    /// connected), or to nobody.
    pub(super) fn tell_returned(&self, agent: &str, to: Option<&str>, how: &str) {
        let text = match to {
            Some(to) => format!("{agent} {how}; the seat returns to {to}."),
            None => format!(
                "{agent} {how}; the person who handed it off is gone, so nobody holds \
                 control, and a live run stops with its controlled stop unless control \
                 is claimed."
            ),
        };
        self.tell(
            Event::HandBack,
            format!("Hertzforge: the seat came back from {agent}"),
            text,
            json!({"from": agent, "to": to, "how": how}),
        );
    }

    /// The seat just went back from an agent client: to the person who handed it off,
    /// when still connected, whose control is as after a claim (held runs resume, and
    /// the logs say who holds control again); otherwise to nobody, and the orphan
    /// clock (set by [`crate::session::Session::return_seat`] while a run is live) stops the run.
    pub(super) fn seat_returned(&self, inner: &Inner) {
        let Some(holder) = inner.session.holder_conn() else {
            return;
        };
        if inner.session.agent_seat().is_some() {
            return;
        }
        let who = inner.session.client_name(holder, "");
        self.control_back(inner, &who, true);
    }

    /// A person took the seat back from `agent` (a take-back or a claim).
    pub(super) fn taken_back(&self, inner: &Inner, conn: &Conn, agent: &str) {
        let by = inner.session.client_name(conn.id, &conn.peer);
        self.tell(
            Event::HandBack,
            format!("Hertzforge: {by} took the seat back from {agent} (agent)"),
            format!("{by} took the seat back from {agent} (agent); any run goes on under them."),
            json!({"from": format!("{agent} (agent)"), "to": by, "how": "take_back"}),
        );
        if inner.any_live() {
            note_live(
                inner,
                format!("{by} took the seat back from {agent} (agent); the run goes on"),
                json!({"action": "take_back", "by": by, "from": format!("{agent} (agent)")}),
            );
        }
    }

    /// `seat.hand_off`: the person holding the seat hands it to a connected agent
    /// client.
    pub(super) async fn seat_hand_off(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        if conn.agent.is_some() {
            return Err(seat::refuse(
                "person_only",
                "seat.hand_off is a person's verb.",
                json!({"method": "seat.hand_off"}),
            ));
        }
        let to = protocol::named_str(params, "to")?
            .filter(|t| !t.is_empty())
            .ok_or_else(|| {
                MethodError::bad_params("to", "A hand-off names the agent client (\"to\").")
            })?;
        let level = params
            .get("level")
            .and_then(Value::as_u64)
            .and_then(Level::from_number)
            .ok_or_else(|| MethodError::bad_params("level", "\"level\" is 0, 1, 2 or 3."))?;
        let scope = protocol::named_str(params, "scope")?
            .and_then(Scope::from_name)
            .ok_or_else(|| {
                MethodError::bad_params(
                    "scope",
                    "\"scope\" is \"run\", \"series\" or \"until_taken_back\".",
                )
            })?;
        let mut stop_on = StopOn::default();
        match params.get("stop_on") {
            None | Some(Value::Null) => {}
            Some(Value::Array(list)) => {
                for c in list {
                    match c.as_str() {
                        Some(StopOn::WARNING) => stop_on.warning = true,
                        Some(StopOn::HOLD) => stop_on.hold = true,
                        _ => {
                            return Err(MethodError::bad_params(
                                "stop_on",
                                "\"stop_on\" lists \"warning\" and \"hold\".",
                            ))
                        }
                    }
                }
            }
            Some(_) => {
                return Err(MethodError::bad_params(
                    "stop_on",
                    "\"stop_on\" is a list of \"warning\" and \"hold\".",
                ))
            }
        }
        let walk_away = match params.get("walk_away") {
            None | Some(Value::Null) => false,
            Some(Value::Bool(b)) => *b,
            Some(_) => {
                return Err(MethodError::bad_params(
                    "walk_away",
                    "\"walk_away\" is true or false.",
                ))
            }
        };
        if walk_away && scope != Scope::Series {
            return Err(MethodError::bad_params(
                "walk_away",
                "A walk-away hand-off is a series: \"scope\" is \"series\".",
            ));
        }
        if walk_away {
            let summary = self.seat_summary();
            if let Some((reason, words)) = summary.walk_away_refusal() {
                return Err(seat::refuse(
                    reason,
                    words,
                    json!({"walk_away": true, "allowed": summary.enabled && summary.walk_away,
                           "channels": summary.notify.len(),
                           "tested": summary.notify.iter().filter(|c| c.tested_ok()).count()}),
                ));
            }
        }
        let site = self.site_level();
        if level > site {
            return Err(seat::refuse(
                "above_site_ceiling",
                format!(
                    "The site allows agent clients up to level {}; level {} is above it.",
                    site.number(),
                    level.number()
                ),
                json!({"level": level.number(), "site_ceiling": site.number()}),
            ));
        }
        // The agent's connection is looked up under the service's lock: a connection
        // that closes is taken out of the peers before its goodbye takes this lock,
        // so the seat is never handed to a closed connection (and the session refuses
        // one it has seen close).
        let mut inner = self.inner.lock().await;
        let found = self
            .peers()
            .iter()
            .filter_map(|(id, p)| {
                p.agent
                    .as_ref()
                    .filter(|a| a.name == to)
                    .map(|a| (*id, a.clone(), p.addr.clone()))
            })
            .max_by_key(|(id, _, _)| *id);
        let Some((to_conn, client, addr)) = found else {
            return Err(seat::refuse(
                "agent_not_connected",
                format!("No agent client named \"{to}\" is connected."),
                json!({"to": to}),
            ));
        };
        if walk_away && same_computer(&addr) {
            return Err(seat::refuse(
                "walk_away_same_computer",
                format!(
                    "{to} is connected from this computer; an agent on the station itself is \
                     never handed a walk-away series (design section 4). Hand it a series \
                     with a person present."
                ),
                json!({"walk_away": true, "to": to}),
            ));
        }
        if level > client.ceiling {
            return Err(seat::refuse(
                "above_client_ceiling",
                format!(
                    "{to} is allowed up to level {}; level {} is above it.",
                    client.ceiling.number(),
                    level.number()
                ),
                json!({"level": level.number(), "client_ceiling": client.ceiling.number()}),
            ));
        }
        let by = inner.session.client_name(conn.id, &conn.peer);
        let name = agent_name(&client);
        inner
            .session
            .hand_off(conn.id, to_conn, client, level, scope, stop_on)?;
        let running = live_module(&inner);
        if let Some(a) = inner.session.agent_seat_mut() {
            // A run live at the hand-off is the run a run scope lasts for.
            a.saw_run = running.is_some();
            a.run_module = running.map(str::to_owned);
            a.walk_away = walk_away;
        }
        if inner.any_live() {
            note_live(
                &inner,
                format!(
                    "{by} handed the seat to {name} at level {} ({}{})",
                    level.number(),
                    scope.name(),
                    if walk_away { ", walk-away" } else { "" }
                ),
                json!({"action": "hand_off", "by": by, "to": name, "level": level.number(),
                       "scope": scope.name(), "stop_on": stop_on.names(),
                       "walk_away": walk_away}),
            );
        }
        self.session_changed(&inner);
        let state = self.usable_level(
            &inner,
            inner
                .session
                .state(conn.id, Instant::now(), inner.any_live()),
        );
        Ok(self.with_agent_seat(state))
    }

    /// `seat.clients`, a person's read: the installed agent clients by name, each
    /// with its ceiling and whether it is connected now, the agent listener's
    /// address, the site's ceiling, whether walk-away is allowed and the
    /// notification channels (name, kind, server, events, last test). Never a
    /// fingerprint or a secret.
    pub(super) fn seat_clients(&self, conn: &Conn) -> Result<Value, MethodError> {
        if conn.agent.is_some() {
            return Err(seat::refuse(
                "person_only",
                "seat.clients is a person's read; an agent client cannot send it.",
                json!({"method": "seat.clients"}),
            ));
        }
        let s = self.seat_summary();
        let connected: HashSet<String> = self
            .peers()
            .values()
            .filter_map(|p| p.agent.as_ref().map(|a| a.name.clone()))
            .collect();
        let clients: Vec<Value> = s
            .clients
            .iter()
            .map(|c| {
                json!({"name": c.name, "ceiling": c.ceiling,
                       "connected": connected.contains(&c.name)})
            })
            .collect();
        Ok(json!({
            "enabled": s.enabled,
            "site_ceiling": s.site_ceiling,
            "listen": s.listen.map(|a| a.to_string()),
            "clients": clients,
            "walk_away": s.walk_away,
            "notify": s.notify.iter().map(crate::notify::Channel::public_json)
                .collect::<Vec<_>>(),
        }))
    }

    /// `seat.take_back`: any person's connection takes the seat from the agent
    /// client holding it, with no consent from the agent. The run goes on under
    /// the person. A person's `session.claim` does the same.
    pub(super) async fn seat_take_back(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        if conn.agent.is_some() {
            return Err(seat::refuse(
                "person_only",
                "seat.take_back is a person's verb.",
                json!({"method": "seat.take_back"}),
            ));
        }
        if self.inner.lock().await.session.agent_seat().is_none() {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "no_agent_holds",
                "No agent client holds the seat; there is nothing to take back.",
            ));
        }
        let mut claim = Map::new();
        if let Some(name) = params.get("name") {
            claim.insert("name".into(), name.clone());
        }
        self.session_claim(conn, &claim).await
    }

    /// A run scope whose run has ended ends now: the seat returns to the person who
    /// handed it off, and the run's log says so. True when it ended.
    pub(super) fn end_run_scope(
        &self,
        inner: &mut Inner,
        live: bool,
        open: &HashSet<ConnId>,
    ) -> bool {
        let Some(a) = inner.session.agent_seat() else {
            return false;
        };
        if a.scope != Scope::Run || !a.saw_run || live {
            return false;
        }
        let (agent, handed_by, module) = (
            agent_name(&a.client),
            a.handed_by.name.clone(),
            a.run_module.clone(),
        );
        // The run's record may close before this is seen: its note was kept for the
        // record to close with ([`Service::sync_seat_closing`]), and stays for it.
        self.sync_seat_closing(inner);
        self.opts.record.closing.mark_ended(SEAT_NOTE);
        if let Some(m) = &module {
            self.sequence_run_ended(m);
        }
        if !inner
            .session
            .return_seat(&|c| open.contains(&c), Instant::now(), false)
        {
            return false;
        }
        if let Some(m) = module {
            let (text, data) = scope_end_note(Scope::Run, &agent, &handed_by);
            note_module(inner, &m, text, data);
        }
        self.tell_returned(&agent, Some(&handed_by), "reached the end of its run scope");
        self.session_changed(inner);
        true
    }

    /// On each orphan-clock tick: a run scope ends with its run, and the stop
    /// condition `hold` is met when a run reaches a review hold.
    pub(super) fn seat_tick(&self, inner: &mut Inner, live: bool, open: &HashSet<ConnId>) {
        let series_ended_module = self.approvals_tick(inner);
        let series_ended = series_ended_module.is_some();
        if let Some(m) = &series_ended_module {
            self.sequence_run_ended(m);
        }
        let Some(a) = inner.session.agent_seat() else {
            return;
        };
        if a.scope == Scope::Series && series_ended {
            let (agent, handed_by) = (agent_name(&a.client), a.handed_by.name.clone());
            let module = series_ended_module.clone();
            // The last run's record may close before this is seen: its note was kept
            // for the record to close with, and stays for it.
            self.sync_seat_closing(inner);
            self.opts.record.closing.mark_ended(SEAT_NOTE);
            if inner
                .session
                .return_seat(&|c| open.contains(&c), Instant::now(), live)
            {
                if let Some(m) = module {
                    let (text, data) = scope_end_note(Scope::Series, &agent, &handed_by);
                    note_module(inner, &m, text, data);
                }
                self.tell_returned(&agent, Some(&handed_by), "reached the end of its series");
                self.session_changed(inner);
            }
            return;
        }
        if a.scope == Scope::Run && live && !a.saw_run {
            let running = live_module(inner);
            if let Some(a) = inner.session.agent_seat_mut() {
                a.saw_run = true;
                a.run_module = running.map(str::to_owned);
            }
            self.sync_seat_closing(inner);
        }
        if self.end_run_scope(inner, live, open) {
            return;
        }
        let Some(a) = inner.session.agent_seat() else {
            return;
        };
        if a.stop_on.hold && a.suspended.is_none() && at_review(inner) {
            self.suspend(inner, StopOn::HOLD, json!({}));
        }
    }
}

/// Whether a connection from `addr` (`ip:port`) is from this computer: a loopback
/// address, an IPv4 one mapped into IPv6 included. An address that cannot be read
/// counts as this computer's.
fn same_computer(addr: &str) -> bool {
    addr.parse::<std::net::SocketAddr>()
        .map_or(true, |a| a.ip().to_canonical().is_loopback())
}

/// The owner of the seat's closing note ([`crate::record::ClosingNotes`]).
const SEAT_NOTE: &str = "seat";

/// The run log's words and data when a run scope ends with its run, or a series
/// scope with its series' last run.
fn scope_end_note(scope: Scope, agent: &str, handed_by: &str) -> (String, Value) {
    match scope {
        Scope::Series => (
            format!(
                "the series' last run ended, so {agent}'s series scope ended; the seat \
                 returns to {handed_by}"
            ),
            json!({"action": "series_scope_ended", "by": agent, "to": handed_by}),
        ),
        _ => (
            format!("the run ended, so {agent}'s run scope ended; the seat returns to {handed_by}"),
            json!({"action": "run_scope_ended", "by": agent, "to": handed_by}),
        ),
    }
}

/// The run folder's `test` for a module's run (`run.json`): the module's name, but
/// `classical_shock` for `shock`.
pub(super) fn record_test(module: &str) -> &str {
    match module {
        "shock" => "classical_shock",
        m => m,
    }
}

/// A run is at a review hold.
fn at_review(inner: &Inner) -> bool {
    macro_rules! review {
        ($($run:ident),*) => {
            false $(|| inner.$run.as_ref().is_some_and(|s| s.view().state.name() == "review"))*
        };
    }
    inner
        .mimo
        .as_ref()
        .is_some_and(|m| m.state().name() == "review")
        || review!(
            random, shock, srs, mimo_shock, mimo_sine, mimo_twr, sine, mixed, mimo_mixed, twr
        )
}

/// Write a note to the log of every live run that keeps one through its shared
/// log (MIMO Random's log is the controller's own and takes no note).
pub(super) fn note_live(inner: &Inner, text: String, data: Value) {
    note_runs(inner, "note", &text, &data, &mut |_, live| live);
}

/// Write a note to module `module`'s run log, live or just ended (an ended run's
/// log keeps it in the service; its record may have closed).
pub(super) fn note_module(inner: &Inner, module: &str, text: String, data: Value) {
    note_runs(inner, "note", &text, &data, &mut |m, _| m == module);
}

/// Write an agent's note (kind `agent_note`) to the log of every live run, or of
/// `module`'s run when it is live: the modules written to.
pub(super) fn agent_note_live(
    inner: &Inner,
    module: Option<&str>,
    allowed: &dyn Fn(&str) -> bool,
    text: &str,
    data: &Value,
) -> Vec<&'static str> {
    let mut wrote = Vec::new();
    note_runs(
        inner,
        AGENT_NOTE,
        text,
        data,
        &mut |m: &'static str, live| {
            let yes = live && module.is_none_or(|x| x == m) && allowed(m);
            if yes {
                wrote.push(m);
            }
            yes
        },
    );
    wrote
}

/// The run log's kind of an agent client's note: never written by the controller,
/// never counted as an operator's or the controller's event.
pub const AGENT_NOTE: &str = "agent_note";

/// The run log's kind of a sequence's entry (a step, an outcome, a hook): the
/// series' record, never counted as an operator's action.
pub const SEQUENCE_KIND: &str = "sequence";

/// Write a sequence's entry (kind `sequence`) to module `module`'s run log.
pub(super) fn sequence_note_module(inner: &Inner, module: &str, text: String, data: Value) {
    note_runs(inner, SEQUENCE_KIND, &text, &data, &mut |m, _| m == module);
}

fn note_runs(
    inner: &Inner,
    kind: &'static str,
    text: &str,
    data: &Value,
    which: &mut dyn FnMut(&'static str, bool) -> bool,
) {
    macro_rules! note {
        ($($run:ident),*) => {$(
            if let Some(s) = &inner.$run {
                if which(stringify!($run), s.view().state.is_live()) {
                    s.shared.add_log_data(kind, text.to_owned(), Some(data.clone()));
                }
            }
        )*};
    }
    note!(
        random, shock, srs, mimo_shock, mimo_sine, mimo_twr, sine, mixed, mimo_mixed, twr,
        explorer, recorder, playback
    );
    // MIMO Random's log is the controller's own; the note goes in through its run.
    if let Some(m) = &inner.mimo {
        if which("mimo_random", m.is_live()) {
            match kind {
                "note" => m.note(text, data),
                k => m.note_as(k, text, data),
            }
        }
    }
    if let Some(s) = &inner.modal_test {
        if which("modal_test", s.view().is_live()) {
            s.shared
                .add_log_data(kind, text.to_owned(), Some(data.clone()));
        }
    }
    if let Some(s) = &inner.model_finder {
        if which("model_finder", s.view().is_live()) {
            s.shared
                .add_log_data(kind, text.to_owned(), Some(data.clone()));
        }
    }
}

/// Every module whose run is live now.
pub(super) fn live_modules(inner: &Inner) -> Vec<&'static str> {
    let mut out = Vec::new();
    macro_rules! live {
        ($($run:ident),*) => {$(
            if inner.$run.as_ref().is_some_and(|s| s.view().state.is_live()) {
                out.push(stringify!($run));
            }
        )*};
    }
    live!(
        random, shock, srs, mimo_shock, mimo_sine, mimo_twr, sine, mixed, mimo_mixed, twr,
        explorer, recorder, playback
    );
    if inner
        .modal_test
        .as_ref()
        .is_some_and(|s| s.view().is_live())
    {
        out.push("modal_test");
    }
    if inner.model_finder_live() {
        out.push("model_finder");
    }
    if inner.mimo_live() {
        out.push("mimo_random");
    }
    out
}

/// The module whose run is live, if one is.
fn live_module(inner: &Inner) -> Option<&'static str> {
    macro_rules! live {
        ($($run:ident),*) => {$(
            if inner.$run.as_ref().is_some_and(|s| s.view().state.is_live()) {
                return Some(stringify!($run));
            }
        )*};
    }
    live!(
        random, shock, srs, mimo_shock, mimo_sine, mimo_twr, sine, mixed, mimo_mixed, twr,
        explorer, recorder, playback
    );
    if inner
        .modal_test
        .as_ref()
        .is_some_and(|s| s.view().is_live())
    {
        return Some("modal_test");
    }
    if inner.model_finder_live() {
        return Some("model_finder");
    }
    inner.mimo_live().then_some("mimo_random")
}
