//! A sequence file (`*.hfseq.json`, schema/PROTOCOL.md, "Sequences"): the steps of
//! a series on one setup, the unit a series approval covers. The format is defined
//! in `schema/protocol.schema.json` (`sequenceFile`, and `schema/sequence.schema.json`
//! for a file on its own); this module reads it, checks it and takes its digest.
//!
//! Steps: `person` (a gate: a person says the setup is ready), `run` (a module's
//! setup, inline or from a file, with hooks in its schedule), `confirm` (a named
//! confirmation run and its pass criteria), `wait_for` (an instrument's condition,
//! with a timeout) and `action` (an instrument's command). Hook points: the series'
//! start and an abort (on the sequence); a test's start, a point in its schedule,
//! its end and an abort (on a run step).
//!
//! The `confirm`, `wait_for` and `action` steps, and a hook that acts on an
//! instrument, need a provider the service is given ([`Providers`]): confirmation
//! runs come from the analysis side, instruments from their own crate. Without one
//! the sequence is refused at validation with a named reason, never at run time.
//!
//! A series ends at the end of its setup: once a run has been made, a `person` step
//! is the next setup's gate, and nothing but another person step may follow it.
//!
//! Pure: the service ([`crate::server::Service`]) loads, approves and runs it.

use serde_json::{json, Map, Value};
use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;

/// The `format` every sequence file names.
pub const FORMAT: &str = "hertzforge-sequence/1";

/// A sequence file's name ends with this.
pub const SUFFIX: &str = ".hfseq.json";

/// Why a sequence cannot be loaded or started: the step (from 0) when one is to
/// blame, a reason a program can act on, and words.
#[derive(Debug, Clone, PartialEq)]
pub struct Problem {
    pub step: Option<usize>,
    pub reason: &'static str,
    pub message: String,
}

impl Problem {
    fn at(step: Option<usize>, reason: &'static str, message: impl Into<String>) -> Problem {
        Problem {
            step,
            reason,
            message: message.into(),
        }
    }

    pub fn to_json(&self) -> Value {
        json!({"step": self.step, "reason": self.reason, "message": self.message})
    }
}

/// Where a hook fires.
#[derive(Debug, Clone, PartialEq)]
pub enum HookAt {
    /// Before the first step (on the sequence).
    SeriesStart,
    /// Right after a run step's start (on a run step).
    TestStart,
    /// When a run step's run reaches a point in its schedule: seconds after its
    /// start, or a level (dB) its state reports reached (on a run step).
    Schedule {
        after_s: Option<f64>,
        level_db: Option<f64>,
    },
    /// When a run step's run has ended, however it ended (on a run step).
    RunEnd,
    /// When a run step's run ends other than completed, or the series stops before
    /// its end (on either).
    Abort,
}

impl HookAt {
    pub fn name(&self) -> &'static str {
        match self {
            HookAt::SeriesStart => "series_start",
            HookAt::TestStart => "test_start",
            HookAt::Schedule { .. } => "schedule",
            HookAt::RunEnd => "run_end",
            HookAt::Abort => "abort",
        }
    }
}

/// What a hook does.
#[derive(Debug, Clone, PartialEq)]
pub enum HookDo {
    /// A note in the run's log (or the series' entries when no run is live).
    Note(String),
    /// An instrument's command.
    Action {
        instrument: String,
        command: String,
        args: Value,
    },
}

#[derive(Debug, Clone, PartialEq)]
pub struct Hook {
    pub at: HookAt,
    pub act: HookDo,
}

/// One step.
#[derive(Debug, Clone, PartialEq)]
pub enum Step {
    Person {
        say: String,
    },
    Run {
        module: String,
        /// The setup, read from `setup_file` at load when the step names a file.
        setup: Value,
        setup_file: Option<String>,
        name: Option<String>,
        hooks: Vec<Hook>,
    },
    Confirm {
        name: String,
        criteria: Value,
    },
    WaitFor {
        instrument: String,
        condition: Value,
        timeout_s: f64,
        poll_s: f64,
    },
    Action {
        instrument: String,
        command: String,
        args: Value,
    },
}

impl Step {
    pub fn kind(&self) -> &'static str {
        match self {
            Step::Person { .. } => "person",
            Step::Run { .. } => "run",
            Step::Confirm { .. } => "confirm",
            Step::WaitFor { .. } => "wait_for",
            Step::Action { .. } => "action",
        }
    }

    /// The step in a few words, for the log and the status.
    pub fn summary(&self) -> String {
        match self {
            Step::Person { say } => format!("a person: {say}"),
            Step::Run {
                module,
                name,
                setup_file,
                ..
            } => match (name, setup_file) {
                (Some(n), _) => format!("run {module}: {n}"),
                (None, Some(f)) => format!("run {module} from {f}"),
                (None, None) => format!("run {module}"),
            },
            Step::Confirm { name, .. } => format!("confirm {name}"),
            Step::WaitFor {
                instrument,
                timeout_s,
                ..
            } => format!(
                "wait for {instrument} (at most {} s)",
                crate::protocol::num(*timeout_s)
            ),
            Step::Action {
                instrument,
                command,
                ..
            } => format!("{instrument}: {command}"),
        }
    }
}

/// A sequence as loaded: its steps, the file as the service holds it (with every
/// run's setup in it, read from its file where it names one) and that's digest.
#[derive(Debug, Clone, PartialEq)]
pub struct Sequence {
    pub name: String,
    pub note: Option<String>,
    pub hooks: Vec<Hook>,
    pub steps: Vec<Step>,
    /// The sequence with every setup in it: what the digest covers.
    pub resolved: Value,
    /// SHA-256 (hex) of the resolved sequence as canonical JSON
    /// ([`crate::approvals::digest`] of module `sequence`).
    pub digest: String,
}

impl Sequence {
    /// The run steps' modules and setups, in order: the runs a series approval
    /// covers.
    pub fn runs(&self) -> Vec<(&str, &Value)> {
        self.steps
            .iter()
            .filter_map(|s| match s {
                Step::Run { module, setup, .. } => Some((module.as_str(), setup)),
                _ => None,
            })
            .collect()
    }

    pub fn steps_json(&self) -> Vec<Value> {
        self.steps
            .iter()
            .enumerate()
            .map(|(i, s)| json!({"index": i, "step": s.kind(), "summary": s.summary()}))
            .collect()
    }
}

/// A future a provider answers with.
pub type Answer<'a, T> = Pin<Box<dyn Future<Output = Result<T, String>> + Send + 'a>>;

/// A confirmation run's verdict: whether it passed, and the evidence it gives.
#[derive(Debug, Clone, PartialEq)]
pub struct Verdict {
    pub passed: bool,
    pub evidence: Value,
}

/// Where `confirm` steps are carried out: the confirmation runs a lab picks.
pub trait ConfirmProvider: Send + Sync {
    /// Whether it carries out the confirmation run `name`.
    fn knows(&self, name: &str) -> bool;
    /// Carry out `name` against `criteria`; `Err` when it could not be judged.
    fn confirm<'a>(&'a self, name: &'a str, criteria: &'a Value) -> Answer<'a, Verdict>;
}

/// Where `wait_for` and `action` steps, and instrument hooks, are carried out.
pub trait InstrumentProvider: Send + Sync {
    /// Whether the station has the instrument `name`.
    fn knows(&self, name: &str) -> bool;
    /// Send `command` with `args`; its answer.
    fn action<'a>(
        &'a self,
        instrument: &'a str,
        command: &'a str,
        args: &'a Value,
    ) -> Answer<'a, Value>;
    /// Whether `condition` holds now.
    fn condition<'a>(&'a self, instrument: &'a str, condition: &'a Value) -> Answer<'a, bool>;
    /// Whether `condition` is one the instrument `instrument` can judge, checked when
    /// the sequence is validated: `Err` with why not. A provider that cannot tell
    /// before it is asked accepts every condition.
    fn check_condition(&self, instrument: &str, condition: &Value) -> Result<(), String> {
        let _ = (instrument, condition);
        Ok(())
    }
    /// Whether `command` with `args` is one the instrument `instrument` takes,
    /// checked when the sequence is validated: `Err` with why not. A provider that
    /// cannot tell before it is asked accepts every action.
    fn check_action(&self, instrument: &str, command: &str, args: &Value) -> Result<(), String> {
        let _ = (instrument, command, args);
        Ok(())
    }
}

/// The providers a service has (none by default).
#[derive(Clone, Default)]
pub struct Providers {
    pub confirm: Option<Arc<dyn ConfirmProvider>>,
    pub instruments: Option<Arc<dyn InstrumentProvider>>,
}

fn text(o: &Map<String, Value>, key: &str) -> Option<String> {
    o.get(key)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_owned)
}

fn number(o: &Map<String, Value>, key: &str) -> Option<f64> {
    o.get(key).and_then(Value::as_f64).filter(|x| x.is_finite())
}

fn unknown_members(
    o: &Map<String, Value>,
    allowed: &[&str],
    step: Option<usize>,
    what: &str,
    out: &mut Vec<Problem>,
) {
    for k in o.keys().filter(|k| !allowed.contains(&k.as_str())) {
        out.push(Problem::at(
            step,
            "unknown_member",
            format!(
                "{what} has no member \"{k}\" (it takes {}).",
                allowed.join(", ")
            ),
        ));
    }
}

fn hook(v: &Value, step: Option<usize>, allowed: &[&str], out: &mut Vec<Problem>) -> Option<Hook> {
    let where_ = if step.is_some() {
        "a run step"
    } else {
        "the sequence"
    };
    let Some(o) = v.as_object() else {
        out.push(Problem::at(step, "bad_hook", "A hook is an object."));
        return None;
    };
    unknown_members(o, &["at", "after_s", "level_db", "do"], step, "a hook", out);
    let at = match text(o, "at").as_deref() {
        Some(a) if allowed.contains(&a) => a.to_owned(),
        other => {
            out.push(Problem::at(
                step,
                "bad_hook",
                format!(
                    "A hook on {where_} is at one of {}; not {}.",
                    allowed.join(", "),
                    other.map_or("nothing".to_owned(), |a| format!("\"{a}\""))
                ),
            ));
            return None;
        }
    };
    let at = match at.as_str() {
        "series_start" => HookAt::SeriesStart,
        "test_start" => HookAt::TestStart,
        "run_end" => HookAt::RunEnd,
        "abort" => HookAt::Abort,
        _ => {
            let (after_s, level_db) = (number(o, "after_s"), number(o, "level_db"));
            if after_s.is_some() == level_db.is_some() || after_s.is_some_and(|s| s < 0.0) {
                out.push(Problem::at(
                    step,
                    "bad_hook",
                    "A schedule hook names one point: \"after_s\" (seconds from the start, 0 or \
                     more) or \"level_db\".",
                ));
                return None;
            }
            HookAt::Schedule { after_s, level_db }
        }
    };
    if !matches!(at, HookAt::Schedule { .. })
        && (o.contains_key("after_s") || o.contains_key("level_db"))
    {
        out.push(Problem::at(
            step,
            "bad_hook",
            "Only a schedule hook names \"after_s\" or \"level_db\".",
        ));
        return None;
    }
    let Some(d) = o.get("do").and_then(Value::as_object) else {
        out.push(Problem::at(
            step,
            "bad_hook",
            "A hook's \"do\" is {\"note\"} or {\"instrument\",\"command\",\"args\"}.",
        ));
        return None;
    };
    let act = if let Some(n) = text(d, "note") {
        unknown_members(d, &["note"], step, "a hook's note", out);
        HookDo::Note(n)
    } else {
        unknown_members(
            d,
            &["instrument", "command", "args"],
            step,
            "a hook's action",
            out,
        );
        match (text(d, "instrument"), text(d, "command")) {
            (Some(instrument), Some(command)) => HookDo::Action {
                instrument,
                command,
                args: d.get("args").cloned().unwrap_or_else(|| json!({})),
            },
            _ => {
                out.push(Problem::at(
                    step,
                    "bad_hook",
                    "A hook's action names its \"instrument\" and \"command\".",
                ));
                return None;
            }
        }
    };
    Some(Hook { at, act })
}

fn hooks(
    o: &Map<String, Value>,
    step: Option<usize>,
    allowed: &[&str],
    out: &mut Vec<Problem>,
) -> Vec<Hook> {
    match o.get("hooks") {
        None => Vec::new(),
        Some(Value::Array(a)) => a
            .iter()
            .filter_map(|h| hook(h, step, allowed, out))
            .collect(),
        Some(_) => {
            out.push(Problem::at(step, "bad_hook", "\"hooks\" is a list."));
            Vec::new()
        }
    }
}

/// The hook points on the sequence and on a run step.
pub const SERIES_HOOKS: &[&str] = &["series_start", "abort"];
pub const RUN_HOOKS: &[&str] = &["test_start", "schedule", "run_end", "abort"];

/// Read a sequence. `setup_file` reads a run step's setup file (the service
/// resolves the path and checks where it may read). Every problem in the file is
/// listed; any one refuses the load.
pub fn parse(
    file: &Value,
    setup_file: &dyn Fn(&str) -> Result<Value, String>,
) -> Result<Sequence, Vec<Problem>> {
    let mut out = Vec::new();
    let Some(o) = file.as_object() else {
        return Err(vec![Problem::at(
            None,
            "bad_format",
            "A sequence is a JSON object.",
        )]);
    };
    unknown_members(
        o,
        &["format", "name", "note", "hooks", "steps"],
        None,
        "a sequence",
        &mut out,
    );
    if o.get("format").and_then(Value::as_str) != Some(FORMAT) {
        out.push(Problem::at(
            None,
            "bad_format",
            format!("A sequence names \"format\": \"{FORMAT}\"."),
        ));
    }
    let name = text(o, "name");
    if name.is_none() {
        out.push(Problem::at(None, "no_name", "A sequence has a \"name\"."));
    }
    let note = text(o, "note");
    let series_hooks = hooks(o, None, SERIES_HOOKS, &mut out);
    let empty = Vec::new();
    let list = match o.get("steps") {
        Some(Value::Array(a)) if !a.is_empty() => a,
        _ => {
            out.push(Problem::at(
                None,
                "no_steps",
                "A sequence has a non-empty \"steps\" list.",
            ));
            &empty
        }
    };
    let mut resolved = file.clone();
    let mut steps = Vec::new();
    for (i, v) in list.iter().enumerate() {
        let at = Some(i);
        let Some(s) = v.as_object() else {
            out.push(Problem::at(at, "bad_step", "A step is an object."));
            continue;
        };
        let kind = s.get("step").and_then(Value::as_str).unwrap_or("");
        let need = |key: &str, out: &mut Vec<Problem>| -> Option<String> {
            let t = text(s, key);
            if t.is_none() {
                out.push(Problem::at(
                    at,
                    "bad_step",
                    format!("A {kind} step names its \"{key}\"."),
                ));
            }
            t
        };
        let step = match kind {
            "person" => {
                unknown_members(s, &["step", "say"], at, "a person step", &mut out);
                need("say", &mut out).map(|say| Step::Person { say })
            }
            "run" => {
                unknown_members(
                    s,
                    &["step", "module", "name", "setup", "setup_file", "hooks"],
                    at,
                    "a run step",
                    &mut out,
                );
                let module = need("module", &mut out);
                if let Some(m) = module.as_deref() {
                    if crate::seat_protected::of_module(m).is_none() {
                        out.push(Problem::at(
                            at,
                            "unknown_module",
                            format!("\"{m}\" is not a module with a setup (random, sine, ...)."),
                        ));
                    }
                }
                let file = text(s, "setup_file");
                let setup = match (s.get("setup"), &file) {
                    (Some(c), None) if c.is_object() => Some(c.clone()),
                    (None, Some(f)) => match setup_file(f) {
                        Ok(c) if c.is_object() => {
                            resolved["steps"][i]["setup"] = c.clone();
                            Some(c)
                        }
                        Ok(_) => {
                            out.push(Problem::at(
                                at,
                                "setup_file_unreadable",
                                format!("{f} does not hold a setup (a JSON object)."),
                            ));
                            None
                        }
                        Err(why) => {
                            out.push(Problem::at(
                                at,
                                "setup_file_unreadable",
                                format!("{f}: {why}"),
                            ));
                            None
                        }
                    },
                    _ => {
                        out.push(Problem::at(
                            at,
                            "no_setup",
                            "A run step has its setup: \"setup\" (an object) or \"setup_file\", \
                             not both.",
                        ));
                        None
                    }
                };
                let run_hooks = hooks(s, at, RUN_HOOKS, &mut out);
                match (module, setup) {
                    (Some(module), Some(setup)) => Some(Step::Run {
                        module,
                        setup,
                        setup_file: file,
                        name: text(s, "name"),
                        hooks: run_hooks,
                    }),
                    _ => None,
                }
            }
            "confirm" => {
                unknown_members(
                    s,
                    &["step", "name", "criteria"],
                    at,
                    "a confirm step",
                    &mut out,
                );
                need("name", &mut out).map(|name| Step::Confirm {
                    name,
                    criteria: s.get("criteria").cloned().unwrap_or_else(|| json!({})),
                })
            }
            "wait_for" => {
                unknown_members(
                    s,
                    &["step", "instrument", "condition", "timeout_s", "poll_s"],
                    at,
                    "a wait_for step",
                    &mut out,
                );
                let instrument = need("instrument", &mut out);
                let condition = s.get("condition").filter(|c| c.is_object()).cloned();
                let timeout_s = number(s, "timeout_s").filter(|t| *t > 0.0);
                let poll_s = match s.get("poll_s") {
                    None => Some(0.5),
                    Some(_) => number(s, "poll_s").filter(|p| *p > 0.0),
                };
                if condition.is_none() || timeout_s.is_none() || poll_s.is_none() {
                    out.push(Problem::at(
                        at,
                        "bad_step",
                        "A wait_for step names its \"condition\" (an object) and \"timeout_s\" \
                         (seconds, more than 0); \"poll_s\" is more than 0.",
                    ));
                }
                match (instrument, condition, timeout_s, poll_s) {
                    (Some(instrument), Some(condition), Some(timeout_s), Some(poll_s)) => {
                        Some(Step::WaitFor {
                            instrument,
                            condition,
                            timeout_s,
                            poll_s,
                        })
                    }
                    _ => None,
                }
            }
            "action" => {
                unknown_members(
                    s,
                    &["step", "instrument", "command", "args"],
                    at,
                    "an action step",
                    &mut out,
                );
                match (need("instrument", &mut out), need("command", &mut out)) {
                    (Some(instrument), Some(command)) => Some(Step::Action {
                        instrument,
                        command,
                        args: s.get("args").cloned().unwrap_or_else(|| json!({})),
                    }),
                    _ => None,
                }
            }
            other => {
                out.push(Problem::at(
                    at,
                    "bad_step",
                    format!(
                        "\"step\" is person, run, confirm, wait_for or action; not \"{other}\"."
                    ),
                ));
                None
            }
        };
        steps.extend(step);
    }
    // The series ends at the end of its setup.
    let mut ran = false;
    let mut next_setup = false;
    for (i, s) in steps.iter().enumerate() {
        match s {
            Step::Person { .. } if ran => next_setup = true,
            Step::Person { .. } => {}
            _ if next_setup => {
                out.push(Problem::at(
                    Some(i),
                    "after_end_of_setup",
                    "A series ends at the end of its setup: after the person step that follows \
                     a run, only person steps may come (a new setup is a new sequence).",
                ));
                break;
            }
            Step::Run { .. } => ran = true,
            _ => {}
        }
    }
    if out.is_empty() && !ran {
        out.push(Problem::at(
            None,
            "no_run_step",
            "A sequence has at least one run step: it is the series a person approves.",
        ));
    }
    if !out.is_empty() {
        return Err(out);
    }
    let digest = crate::approvals::digest("sequence", &resolved);
    Ok(Sequence {
        name: name.unwrap_or_default(),
        note,
        hooks: series_hooks,
        steps,
        resolved,
        digest,
    })
}

/// What the sequence needs that the service has not been given: a provider for
/// its confirm, wait_for and action steps and its instrument hooks, and the
/// confirmation runs and instruments those providers know.
pub fn provider_problems(seq: &Sequence, providers: &Providers) -> Vec<Problem> {
    let mut out = Vec::new();
    let instrument =
        |step: Option<usize>, name: &str, out: &mut Vec<Problem>| match &providers.instruments {
            None => out.push(Problem::at(
                step,
                "no_instrument_provider",
                format!(
                    "The station has no instrument provider, so nothing can act on or wait for \
                     \"{name}\"."
                ),
            )),
            Some(p) if !p.knows(name) => out.push(Problem::at(
                step,
                "unknown_instrument",
                format!("The station has no instrument \"{name}\"."),
            )),
            Some(_) => {}
        };
    let action =
        |step: Option<usize>, n: &str, command: &str, args: &Value, out: &mut Vec<Problem>| {
            instrument(step, n, out);
            if let Some(p) = providers.instruments.as_ref().filter(|p| p.knows(n)) {
                if let Err(why) = p.check_action(n, command, args) {
                    out.push(Problem::at(
                        step,
                        "bad_action",
                        format!("The action \"{command}\" on \"{n}\" cannot be sent: {why}"),
                    ));
                }
            }
        };
    let hook_action = |step: Option<usize>, h: &Hook, out: &mut Vec<Problem>| {
        if let HookDo::Action {
            instrument: n,
            command,
            args,
        } = &h.act
        {
            action(step, n, command, args, out);
        }
    };
    for h in &seq.hooks {
        hook_action(None, h, &mut out);
    }
    for (i, s) in seq.steps.iter().enumerate() {
        let at = Some(i);
        match s {
            Step::Confirm { name, .. } => match &providers.confirm {
                None => out.push(Problem::at(
                    at,
                    "no_confirm_provider",
                    format!(
                        "The station has no provider of confirmation runs, so \"{name}\" cannot \
                         be carried out."
                    ),
                )),
                Some(p) if !p.knows(name) => out.push(Problem::at(
                    at,
                    "unknown_confirmation",
                    format!("No confirmation run \"{name}\" is provided."),
                )),
                Some(_) => {}
            },
            Step::WaitFor {
                instrument: n,
                condition,
                ..
            } => {
                instrument(at, n, &mut out);
                if let Some(p) = providers.instruments.as_ref().filter(|p| p.knows(n)) {
                    if let Err(why) = p.check_condition(n, condition) {
                        out.push(Problem::at(
                            at,
                            "bad_condition",
                            format!("The wait for \"{n}\" cannot be judged: {why}"),
                        ));
                    }
                }
            }
            Step::Action {
                instrument: n,
                command,
                args,
            } => action(at, n, command, args, &mut out),
            Step::Run { hooks, .. } => {
                for h in hooks {
                    hook_action(at, h, &mut out);
                }
            }
            Step::Person { .. } => {}
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn no_files(_: &str) -> Result<Value, String> {
        Err("no files here".into())
    }

    fn seq(steps: Value) -> Value {
        json!({"format": FORMAT, "name": "Z axis", "steps": steps})
    }

    fn reasons(v: &Value) -> Vec<&'static str> {
        match parse(v, &no_files) {
            Ok(_) => Vec::new(),
            Err(p) => p.iter().map(|p| p.reason).collect(),
        }
    }

    #[test]
    fn a_person_run_run_sequence_reads_and_its_digest_follows_every_edit() {
        let v = seq(json!([
            {"step": "person", "say": "Fixture torqued"},
            {"step": "run", "module": "random", "setup": {"level": 1},
             "hooks": [{"at": "test_start", "do": {"note": "started"}},
                       {"at": "schedule", "after_s": 2, "do": {"note": "two seconds"}}]},
            {"step": "run", "module": "random", "setup": {"level": 2}}
        ]));
        let s = parse(&v, &no_files).unwrap();
        assert_eq!(s.steps.len(), 3);
        assert_eq!(s.runs().len(), 2);
        assert_eq!(s.digest, crate::approvals::digest("sequence", &v));
        let mut edited = v.clone();
        edited["steps"][2]["setup"]["level"] = json!(3);
        assert_ne!(parse(&edited, &no_files).unwrap().digest, s.digest);
        let mut renamed = v.clone();
        renamed["name"] = json!("Z axis again");
        assert_ne!(parse(&renamed, &no_files).unwrap().digest, s.digest);
    }

    #[test]
    fn a_setup_file_is_read_into_the_digest() {
        let v = seq(json!([{"step": "run", "module": "random", "setup_file": "a.json"}]));
        let one = parse(&v, &|_| Ok(json!({"level": 1}))).unwrap();
        let two = parse(&v, &|_| Ok(json!({"level": 2}))).unwrap();
        assert_ne!(one.digest, two.digest, "the file's content is covered");
        assert_eq!(one.resolved["steps"][0]["setup"], json!({"level": 1}));
        assert_eq!(reasons(&v), ["setup_file_unreadable"]);
    }

    #[test]
    fn each_malformed_part_is_named() {
        assert_eq!(reasons(&json!([])), ["bad_format"]);
        let mut v = seq(json!([{"step": "run", "module": "random", "setup": {}}]));
        v["format"] = json!("other/1");
        assert_eq!(reasons(&v), ["bad_format"]);
        assert_eq!(reasons(&seq(json!([]))), ["no_steps"]);
        assert_eq!(
            reasons(&seq(
                json!([{"step": "run", "module": "nothing", "setup": {}}])
            )),
            ["unknown_module"]
        );
        assert_eq!(
            reasons(&seq(json!([{"step": "run", "module": "random"}]))),
            ["no_setup"]
        );
        assert_eq!(reasons(&seq(json!([{"step": "dance"}]))), ["bad_step"]);
        assert_eq!(
            reasons(&seq(json!([{"step": "person", "say": "ready"}]))),
            ["no_run_step"]
        );
        assert_eq!(
            reasons(&seq(
                json!([{"step": "run", "module": "random", "setup": {},
                                 "hooks": [{"at": "series_start", "do": {"note": "x"}}]}])
            )),
            ["bad_hook"]
        );
        assert_eq!(
            reasons(&seq(
                json!([{"step": "run", "module": "random", "setup": {},
                                 "hooks": [{"at": "schedule", "do": {"note": "x"}}]}])
            )),
            ["bad_hook"]
        );
        assert_eq!(
            reasons(&seq(
                json!([{"step": "run", "module": "random", "setup": {}, "levl": 1}])
            )),
            ["unknown_member"]
        );
        assert_eq!(
            reasons(&seq(json!([{"step": "wait_for", "instrument": "chamber",
                                 "condition": {}},
                                {"step": "run", "module": "random", "setup": {}}]))),
            ["bad_step"]
        );
    }

    #[test]
    fn the_series_ends_at_the_end_of_its_setup() {
        let run = json!({"step": "run", "module": "random", "setup": {}});
        let person = json!({"step": "person", "say": "next setup"});
        let list = |l: &[&Value]| seq(Value::Array(l.iter().map(|v| (*v).clone()).collect()));
        assert!(reasons(&list(&[&person, &run, &run, &person, &person])).is_empty());
        assert_eq!(
            reasons(&list(&[&run, &person, &run])),
            ["after_end_of_setup"]
        );
    }

    struct Knows(&'static str);
    impl ConfirmProvider for Knows {
        fn knows(&self, name: &str) -> bool {
            name == self.0
        }
        fn confirm<'a>(&'a self, _: &'a str, _: &'a Value) -> Answer<'a, Verdict> {
            Box::pin(async { Err("not here".into()) })
        }
    }

    #[test]
    fn steps_that_need_a_provider_are_refused_without_one_by_name() {
        let v = seq(json!([
            {"step": "confirm", "name": "low_level_probe"},
            {"step": "wait_for", "instrument": "chamber", "condition": {"stable_c": 25},
             "timeout_s": 600},
            {"step": "action", "instrument": "chamber", "command": "set", "args": {"c": 25}},
            {"step": "run", "module": "random", "setup": {},
             "hooks": [{"at": "run_end", "do": {"instrument": "recorder", "command": "stop"}}]}
        ]));
        let s = parse(&v, &no_files).unwrap();
        let p: Vec<_> = provider_problems(&s, &Providers::default())
            .iter()
            .map(|p| (p.step, p.reason))
            .collect();
        assert_eq!(
            p,
            [
                (Some(0), "no_confirm_provider"),
                (Some(1), "no_instrument_provider"),
                (Some(2), "no_instrument_provider"),
                (Some(3), "no_instrument_provider"),
            ]
        );
        let with = Providers {
            confirm: Some(Arc::new(Knows("polarity"))),
            instruments: None,
        };
        assert_eq!(
            provider_problems(&s, &with)[0].reason,
            "unknown_confirmation"
        );
    }
}
