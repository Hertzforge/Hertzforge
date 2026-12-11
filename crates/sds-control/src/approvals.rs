//! Approvals and Gate 2 (schema/PROTOCOL.md, "Agent Seat", "Approvals"): what an
//! agent client at level 3 asked to run, what a person approved, which approval a
//! start uses, and what voids them.
//!
//! A request binds each run it covers to a module and a setup digest the service
//! computes ([`digest`]); the client never states one. A run request binds the
//! module's configured setup, or the setup it carries; a series request carries
//! each run's setup, to be applied in order. An agent's start is refused
//! `not_approved` unless an approved request's next run matches the module and the
//! setup configured now; that start uses the run up. Any setup change other than
//! applying the next approved run's own setup, and any channel table or station
//! change, voids every request ([`Approvals::void_all`]). Gate 2 ("Setup is
//! ready") is a person's; a channel table or station change clears it and no
//! approval is granted without it.
//!
//! Pure state: the service ([`crate::server::Service`]) does the events, the log
//! entries and the calls.

use crate::protocol::{ErrorCode, MethodError};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

/// A request's kind.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Run,
    Series,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Kind::Run => "run",
            Kind::Series => "series",
        }
    }

    pub fn from_name(s: &str) -> Option<Kind> {
        match s {
            "run" => Some(Kind::Run),
            "series" => Some(Kind::Series),
            _ => None,
        }
    }
}

/// One run a request covers.
#[derive(Debug, Clone, PartialEq)]
pub struct Step {
    pub module: String,
    /// The module's setup method (`random.configure`, `mimo_random.setup`).
    pub method: &'static str,
    /// The setup's digest ([`digest`]).
    pub digest: String,
    /// The setup the request carries, to be applied before the run starts; `None`
    /// for a run on the setup configured when the request was made.
    pub setup: Option<Value>,
    /// The setup's pre-run checks (its configure answer's warnings and validation),
    /// or null when not known.
    pub checks: Value,
    pub used: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    Pending,
    Approved,
}

/// A question a person asked about a request, and the agent's answer.
#[derive(Debug, Clone, PartialEq)]
pub struct Question {
    pub by: String,
    pub question: String,
    pub answer: Option<String>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Request {
    pub id: String,
    pub kind: Kind,
    /// The agent client's name, as the client states it (without "(agent)").
    pub agent: String,
    pub note: Option<String>,
    pub steps: Vec<Step>,
    pub state: State,
    pub approved_by: Option<String>,
    pub questions: Vec<Question>,
    /// The sequence a series request covers, by its name and digest
    /// ([`crate::sequence::Sequence::digest`]): its runs are the sequence's run
    /// steps, and loading any other sequence voids it.
    pub sequence: Option<(String, String)>,
}

impl Request {
    /// The run the next start uses, if any is left.
    pub fn next(&self) -> Option<(usize, &Step)> {
        self.steps.iter().enumerate().find(|(_, s)| !s.used)
    }

    pub fn to_json(&self) -> Value {
        let mut v = json!({
            "id": self.id,
            "kind": self.kind.name(),
            "agent": self.agent,
            "note": self.note,
            "state": match self.state { State::Pending => "pending", State::Approved => "approved" },
            "approved_by": self.approved_by,
            "runs": self.steps.iter().map(|s| json!({
                "module": s.module, "digest": s.digest, "checks": s.checks, "used": s.used,
            })).collect::<Vec<_>>(),
            "questions": self.questions.iter().map(|q| json!({
                "by": q.by, "question": q.question, "answer": q.answer,
            })).collect::<Vec<_>>(),
        });
        if let (Some((name, digest)), Value::Object(m)) = (&self.sequence, &mut v) {
            m.insert("sequence".into(), json!({"name": name, "digest": digest}));
        }
        v
    }
}

/// The approval a started run is under: the module's verbs that drive are allowed
/// to the agent until that run ends.
#[derive(Debug, Clone, PartialEq)]
pub struct InForce {
    pub id: String,
    pub module: String,
    /// The run has been seen live; it has ended when it is next seen not live.
    pub seen_live: bool,
    /// The run is the last of a series: a hand-off for the series ends with it.
    pub ends_series: bool,
    /// The digest of the sequence its request is bound to, if any.
    pub sequence: Option<String>,
}

/// What a start used up.
#[derive(Debug, Clone, PartialEq)]
pub struct Used {
    pub id: String,
    /// The run's place in the request, from 0.
    pub run: usize,
    /// Runs left in the request after this one.
    pub left: usize,
}

#[derive(Debug, Default)]
pub struct Approvals {
    next_id: u64,
    pub requests: Vec<Request>,
    /// Gate 2: who said the setup is ready, while it stands.
    pub setup_ready: Option<String>,
    pub in_force: Option<InForce>,
    /// The hand-off the requests were made under: the agent client and the seat's
    /// lease for that hand-off. A take-back or another hand-off voids them.
    pub under: Option<(String, String)>,
    /// An agent's start checked and under way, the station not yet ready: what it
    /// was checked against. Anything that voids the approvals clears it, and the
    /// start is then stopped (schema/PROTOCOL.md, "Approvals").
    pub pending: Option<Pending>,
    /// How many times Gate 2 has been set ([`Approvals::ready_count`]).
    ready_count: u64,
}

/// An agent's start between its check and the drive.
#[derive(Debug, Clone, PartialEq)]
pub struct Pending {
    pub module: String,
    /// The setup's digest when the start uses an approval; `None` under the
    /// approval of the run in force.
    pub digest: Option<String>,
    /// The hand-off it was checked under.
    pub under: Option<(String, String)>,
}

fn refused(reason: &'static str, message: String, detail: Value) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message).with_detail(detail)
}

impl Approvals {
    /// A new pending request; its id.
    pub fn request(
        &mut self,
        kind: Kind,
        agent: &str,
        note: Option<String>,
        steps: Vec<Step>,
    ) -> &Request {
        self.next_id += 1;
        self.requests.push(Request {
            id: format!("r{}", self.next_id),
            kind,
            agent: agent.to_owned(),
            note,
            steps,
            state: State::Pending,
            approved_by: None,
            questions: Vec::new(),
            sequence: None,
        });
        self.requests.last().expect("just pushed")
    }

    /// A series request bound to the sequence `name` with `digest`.
    pub fn bind_sequence(&mut self, id: &str, name: &str, digest: &str) {
        if let Some(r) = self.requests.iter_mut().find(|r| r.id == id) {
            r.sequence = Some((name.to_owned(), digest.to_owned()));
        }
    }

    /// A sequence other than `digest` was loaded: every request bound to another
    /// sequence is void, and the run in force under one; their ids.
    pub fn void_other_sequences(&mut self, digest: &str) -> Vec<String> {
        let other = |r: &Request| r.sequence.as_ref().is_some_and(|(_, d)| d != digest);
        let mut ids: Vec<String> = self
            .requests
            .iter()
            .filter(|r| other(r))
            .map(|r| r.id.clone())
            .collect();
        self.requests.retain(|r| !other(r));
        if let Some(f) = self
            .in_force
            .as_ref()
            .filter(|f| f.sequence.as_deref().is_some_and(|d| d != digest))
        {
            if !ids.contains(&f.id) {
                ids.push(f.id.clone());
            }
            self.in_force = None;
        }
        ids
    }

    /// The approved request bound to the sequence with `digest`, none of its runs
    /// used yet: what an agent's `sequence.start` needs.
    pub fn sequence_approved(&self, digest: &str) -> Option<&Request> {
        self.requests.iter().find(|r| {
            r.state == State::Approved
                && r.sequence.as_ref().is_some_and(|(_, d)| d == digest)
                && r.steps.iter().all(|s| !s.used)
        })
    }

    /// Gate 2 has been set this many times: a person step waits for the next.
    pub fn ready_count(&self) -> u64 {
        self.ready_count
    }

    pub fn get(&self, id: &str) -> Result<&Request, MethodError> {
        self.requests.iter().find(|r| r.id == id).ok_or_else(|| {
            refused(
                "no_such_request",
                format!("There is no request {id} (it was never made, or it was used up, declined or voided)."),
                json!({"id": id}),
            )
        })
    }

    fn get_mut(&mut self, id: &str) -> Result<&mut Request, MethodError> {
        self.get(id)?;
        Ok(self
            .requests
            .iter_mut()
            .find(|r| r.id == id)
            .expect("found"))
    }

    /// A person approves a pending request. Refused without Gate 2.
    pub fn approve(&mut self, id: &str, by: &str) -> Result<&Request, MethodError> {
        if self.setup_ready.is_none() {
            self.get(id)?;
            return Err(refused(
                "setup_not_ready",
                "No approval is granted until a person says the setup is ready \
                 (seat.setup_ready)."
                    .into(),
                json!({"id": id}),
            ));
        }
        let r = self.get_mut(id)?;
        if r.state != State::Pending {
            return Err(refused(
                "not_pending",
                format!("Request {id} is already approved."),
                json!({"id": id}),
            ));
        }
        r.state = State::Approved;
        r.approved_by = Some(by.to_owned());
        Ok(r)
    }

    /// A person declines a request, pending or approved and not yet used up.
    pub fn decline(&mut self, id: &str) -> Result<Request, MethodError> {
        self.get(id)?;
        let at = self
            .requests
            .iter()
            .position(|r| r.id == id)
            .expect("found");
        let r = self.requests.remove(at);
        if self.in_force.as_ref().is_some_and(|f| f.id == id) {
            self.in_force = None;
        }
        Ok(r)
    }

    pub fn ask(&mut self, id: &str, by: &str, question: &str) -> Result<usize, MethodError> {
        let r = self.get_mut(id)?;
        r.questions.push(Question {
            by: by.to_owned(),
            question: question.to_owned(),
            answer: None,
        });
        Ok(r.questions.len() - 1)
    }

    /// The agent that made request `id` answers its latest open question (or adds
    /// a statement when none is open).
    pub fn answer(&mut self, id: &str, agent: &str, text: &str) -> Result<(), MethodError> {
        let r = self.get_mut(id)?;
        if r.agent != agent {
            return Err(refused(
                "not_your_request",
                format!(
                    "Request {id} is {}'s; only that agent client answers for it.",
                    r.agent
                ),
                json!({"id": id, "agent": r.agent}),
            ));
        }
        match r.questions.iter_mut().rev().find(|q| q.answer.is_none()) {
            Some(q) => q.answer = Some(text.to_owned()),
            None => r.questions.push(Question {
                by: String::new(),
                question: String::new(),
                answer: Some(text.to_owned()),
            }),
        }
        Ok(())
    }

    /// Gate 2 set by a person. False when it already stood.
    pub fn set_ready(&mut self, by: &str) -> bool {
        let was = self.setup_ready.replace(by.to_owned());
        if was.is_none() {
            self.ready_count += 1;
        }
        was.is_none()
    }

    /// Gate 2 cleared. False when it was not set.
    pub fn clear_ready(&mut self) -> bool {
        self.setup_ready.take().is_some()
    }

    /// Every request voided (a setup, channel table or station change); their ids.
    pub fn void_all(&mut self) -> Vec<String> {
        self.pending = None;
        let mut ids: Vec<String> = self.requests.drain(..).map(|r| r.id).collect();
        if let Some(f) = self.in_force.take() {
            if !ids.contains(&f.id) {
                ids.push(f.id);
            }
        }
        ids
    }

    /// The approved request whose next run carries exactly this setup for `method`:
    /// the configure that applies it is the approved change. A request bound to a
    /// sequence is its runner's alone (`runner`).
    pub fn approved_setup(&self, method: &str, digest: &str, runner: bool) -> Option<&Request> {
        self.requests.iter().find(|r| {
            r.state == State::Approved
                && (runner || r.sequence.is_none())
                && r.next().is_some_and(|(_, s)| {
                    s.setup.is_some() && s.method == method && s.digest == digest
                })
        })
    }

    /// Whether a start of `module` on the setup with `digest` has an unused approval
    /// the caller may use (`runner`: the sequence runner, which alone uses a request
    /// bound to a sequence).
    pub fn can_start(&self, module: &str, digest: &str, runner: bool) -> bool {
        self.startable(module, digest, runner).is_some()
    }

    /// Whether the only approval a start of `module` on `digest` could use is bound
    /// to a sequence: the start is the sequence runner's (`sequence_bound`).
    pub fn sequence_bound(&self, module: &str, digest: &str) -> bool {
        self.startable(module, digest, true)
            .is_some_and(|at| self.requests[at].sequence.is_some())
    }

    /// Whether the start of `module` on `digest` would use the last run of a series:
    /// a series hand-off ends with that run.
    pub fn ends_series_if_started(&self, module: &str, digest: &str) -> bool {
        self.startable(module, digest, true).is_some_and(|at| {
            let r = &self.requests[at];
            r.kind == Kind::Series && r.steps.iter().filter(|s| !s.used).count() == 1
        })
    }

    fn startable(&self, module: &str, digest: &str, runner: bool) -> Option<usize> {
        self.requests.iter().position(|r| {
            r.state == State::Approved
                && (runner || r.sequence.is_none())
                && r.next()
                    .is_some_and(|(_, s)| s.module == module && s.digest == digest)
        })
    }

    /// A start of `module` on the setup with `digest` uses its approved run: the
    /// request's next run is marked used (a request used up is removed) and the run
    /// is in force until it ends. `runner`: as [`Approvals::can_start`].
    pub fn start(&mut self, module: &str, digest: &str, runner: bool) -> Option<Used> {
        let at = self.startable(module, digest, runner)?;
        let r = &mut self.requests[at];
        let (run, _) = r.next()?;
        r.steps[run].used = true;
        let left = r.steps.iter().filter(|s| !s.used).count();
        let id = r.id.clone();
        let sequence = r.sequence.as_ref().map(|(_, d)| d.clone());
        let ends_series = left == 0 && r.kind == Kind::Series;
        if left == 0 {
            self.requests.remove(at);
        }
        self.in_force = Some(InForce {
            id: id.clone(),
            module: module.to_owned(),
            seen_live: false,
            ends_series,
            sequence,
        });
        Some(Used { id, run, left })
    }

    /// The module's run started under an approval and not yet ended.
    /// `live`: the module's run is live now. A run seen live and live no more has
    /// ended, whether or not the clock has ticked since.
    pub fn in_force_for(&self, module: &str, live: bool) -> bool {
        self.in_force
            .as_ref()
            .is_some_and(|f| f.module == module && (live || !f.seen_live))
    }

    /// An approval stands: a run under one, or an approved request not used up.
    pub fn any_approved(&self) -> bool {
        self.in_force.is_some() || self.requests.iter().any(|r| r.state == State::Approved)
    }

    /// The run in force was seen live (its start was carried out), so its end is
    /// told apart from a run that has not begun.
    pub fn seen_live(&mut self) {
        if let Some(f) = self.in_force.as_mut() {
            f.seen_live = true;
        }
    }

    /// The orphan clock's tick: the run in force has ended once it has been seen
    /// live and is no longer: the run that ended.
    pub fn tick(&mut self, live: &dyn Fn(&str) -> bool) -> Option<InForce> {
        let f = self.in_force.as_mut()?;
        if live(&f.module) {
            f.seen_live = true;
            None
        } else if f.seen_live {
            self.in_force.take()
        } else {
            None
        }
    }

    /// The members `session.state` and `session.changed` gain, or null when there is
    /// nothing to say (no request, Gate 2 not set): those messages are then as before.
    pub fn members(&self) -> Value {
        if self.requests.is_empty() && self.setup_ready.is_none() && self.in_force.is_none() {
            return Value::Null;
        }
        json!({
            "setup_ready": self.setup_ready.is_some(),
            "requests": self.requests.iter().map(Request::to_json).collect::<Vec<_>>(),
            "approval_in_force": self.in_force.as_ref().map(|f| json!({"id": f.id, "module": f.module})),
        })
    }
}

/// A setup's digest: SHA-256 (hex) of the module and the setup as canonical JSON
/// (object members sorted by name at every depth).
pub fn digest(module: &str, setup: &Value) -> String {
    let text = canonical(&json!({"module": module, "setup": setup}));
    let mut h = Sha256::new();
    h.update(text.as_bytes());
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

fn canonical(v: &Value) -> String {
    match v {
        Value::Object(m) => {
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort();
            let body: Vec<String> = keys
                .into_iter()
                .map(|k| format!("{}:{}", Value::from(k.as_str()), canonical(&m[k])))
                .collect();
            format!("{{{}}}", body.join(","))
        }
        Value::Array(a) => format!(
            "[{}]",
            a.iter().map(canonical).collect::<Vec<_>>().join(",")
        ),
        other => other.to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn step(module: &str, setup: Value, carried: bool) -> Step {
        Step {
            module: module.into(),
            method: "random.configure",
            digest: digest(module, &setup),
            setup: carried.then_some(setup),
            checks: Value::Null,
            used: false,
        }
    }

    #[test]
    fn the_digest_does_not_depend_on_member_order() {
        let a: Value =
            serde_json::from_str(r#"{"a":1,"b":{"c":2,"d":[1,{"e":3,"f":4}]}}"#).unwrap();
        let b: Value =
            serde_json::from_str(r#"{"b":{"d":[1,{"f":4,"e":3}],"c":2},"a":1}"#).unwrap();
        assert_eq!(digest("random", &a), digest("random", &b));
        assert_ne!(digest("random", &a), digest("shock", &a));
        assert_ne!(digest("random", &a), digest("random", &json!({"a": 2})));
    }

    #[test]
    fn no_approval_without_gate_2_and_a_start_uses_its_run_once() {
        let mut a = Approvals::default();
        let id = a
            .request(
                Kind::Run,
                "Bench",
                None,
                vec![step("random", json!({"x": 1}), false)],
            )
            .id
            .clone();
        let d = digest("random", &json!({"x": 1}));
        assert!(
            !a.can_start("random", &d, false),
            "a pending request starts nothing"
        );
        assert_eq!(
            a.approve(&id, "Operator").unwrap_err().reason,
            Some("setup_not_ready")
        );
        assert!(a.set_ready("Operator"));
        a.approve(&id, "Operator").unwrap();
        assert!(
            !a.can_start("random", &digest("random", &json!({"x": 2})), false),
            "another setup"
        );
        assert!(!a.can_start("shock", &d, false), "another module");
        let used = a.start("random", &d, false).unwrap();
        assert_eq!((used.run, used.left), (0, 0));
        assert!(a.in_force_for("random", false), "armed, not yet live");
        assert!(
            a.start("random", &d, false).is_none(),
            "a run approval is used once"
        );
        a.seen_live();
        assert!(a.in_force_for("random", true));
        assert!(
            !a.in_force_for("random", false),
            "ended before the clock's tick"
        );
        // The run goes live and ends: nothing is in force.
        assert!(a.tick(&|_| true).is_none());
        assert!(
            !a.tick(&|_| false).unwrap().ends_series,
            "a run, not a series"
        );
        assert!(!a.in_force_for("random", true));
    }

    #[test]
    fn voiding_names_the_approval_of_the_run_in_force() {
        let mut a = Approvals::default();
        a.set_ready("Operator");
        let s = step("random", json!({"x": 1}), false);
        let d = s.digest.clone();
        let id = a
            .request(Kind::Run, "Bench agent", None, vec![s])
            .id
            .clone();
        a.approve(&id, "Operator").unwrap();
        a.start("random", &d, false).unwrap();
        assert!(a.requests.is_empty(), "the run request is used up");
        assert_eq!(a.void_all(), vec![id]);
        assert!(!a.in_force_for("random", true));
    }

    #[test]
    fn a_series_is_used_in_order_and_voided_by_a_change() {
        let mut a = Approvals::default();
        a.set_ready("Operator");
        let (one, two) = (json!({"level": 1}), json!({"level": 2}));
        let id = a
            .request(
                Kind::Series,
                "Bench",
                Some("two levels".into()),
                vec![
                    step("random", one.clone(), true),
                    step("random", two.clone(), true),
                ],
            )
            .id
            .clone();
        a.approve(&id, "Operator").unwrap();
        let (d1, d2) = (digest("random", &one), digest("random", &two));
        assert!(
            a.approved_setup("random.configure", &d2, false).is_none(),
            "the second is not next"
        );
        assert!(a.approved_setup("random.configure", &d1, false).is_some());
        assert!(!a.can_start("random", &d2, false), "in order");
        assert_eq!(a.start("random", &d1, false).unwrap().left, 1);
        assert!(a.approved_setup("random.configure", &d2, false).is_some());
        assert_eq!(a.start("random", &d2, false).unwrap().left, 0);
        assert!(a.requests.is_empty(), "a used-up request is gone");
        assert!(a.tick(&|_| true).is_none());
        assert!(
            a.tick(&|_| false).unwrap().ends_series,
            "the series' last run ended"
        );

        let id = a
            .request(Kind::Series, "Bench", None, vec![step("random", one, true)])
            .id
            .clone();
        a.approve(&id, "Operator").unwrap();
        assert_eq!(a.void_all(), vec![id]);
        assert!(!a.can_start("random", &d1, false));
    }

    #[test]
    fn a_sequence_bound_series_is_voided_by_another_sequence_only() {
        let mut a = Approvals::default();
        a.set_ready("Operator");
        let one = json!({"level": 1});
        let id = a
            .request(
                Kind::Series,
                "Bench",
                None,
                vec![step("random", one.clone(), true)],
            )
            .id
            .clone();
        a.bind_sequence(&id, "Z axis", "d1");
        let plain = a
            .request(Kind::Run, "Bench", None, vec![step("random", one, false)])
            .id
            .clone();
        assert!(a.sequence_approved("d1").is_none(), "pending");
        a.approve(&id, "Operator").unwrap();
        assert_eq!(a.sequence_approved("d1").unwrap().id, id);
        assert!(a.sequence_approved("d2").is_none());
        assert!(a.void_other_sequences("d1").is_empty(), "the same sequence");
        assert_eq!(a.void_other_sequences("d2"), vec![id]);
        assert_eq!(a.requests.len(), 1, "an unbound request stands");
        assert_eq!(a.requests[0].id, plain);
        let n = a.ready_count();
        a.clear_ready();
        a.set_ready("Operator");
        assert_eq!(a.ready_count(), n + 1);
        assert!(!a.set_ready("Operator"), "already set");
        assert_eq!(a.ready_count(), n + 1);
    }

    #[test]
    fn a_sequence_bound_approval_is_the_runners_alone() {
        let mut a = Approvals::default();
        a.set_ready("Operator");
        let one = json!({"level": 1});
        let d = digest("random", &one);
        let id = a
            .request(Kind::Series, "Bench", None, vec![step("random", one, true)])
            .id
            .clone();
        a.bind_sequence(&id, "Z axis", "d1");
        a.approve(&id, "Operator").unwrap();
        assert!(a.approved_setup("random.configure", &d, false).is_none());
        assert!(!a.can_start("random", &d, false), "not the runner");
        assert!(a.sequence_bound("random", &d));
        assert!(a.start("random", &d, false).is_none());
        assert!(a.ends_series_if_started("random", &d));
        assert!(a.approved_setup("random.configure", &d, true).is_some());
        let used = a.start("random", &d, true).unwrap();
        assert_eq!(used.left, 0);
        assert_eq!(a.in_force.as_ref().unwrap().sequence.as_deref(), Some("d1"));
    }

    #[test]
    fn decline_why_and_answer() {
        let mut a = Approvals::default();
        let id = a
            .request(
                Kind::Run,
                "Bench",
                None,
                vec![step("random", json!({}), false)],
            )
            .id
            .clone();
        a.ask(&id, "Operator", "why this level?").unwrap();
        assert_eq!(
            a.answer(&id, "Other", "x").unwrap_err().reason,
            Some("not_your_request")
        );
        a.answer(&id, "Bench", "the spec says so").unwrap();
        assert_eq!(
            a.get(&id).unwrap().questions[0].answer.as_deref(),
            Some("the spec says so")
        );
        a.decline(&id).unwrap();
        assert_eq!(a.get(&id).unwrap_err().reason, Some("no_such_request"));
        assert!(a.members().is_null(), "nothing left to say");
    }
}
