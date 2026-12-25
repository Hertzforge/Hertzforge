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
    Confirm(ConfirmStep),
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
            Step::Confirm(c) => match c.version {
                Some(v) => format!("confirm {} v{v}", c.name),
                None => format!("confirm {}", c.name),
            },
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

/// The run folder a confirm step judges: a run step's of this series (by its
/// index), or a folder by its path (relative to the data folder, or absolute).
#[derive(Debug, Clone, PartialEq)]
pub enum RunRef {
    Step(usize),
    Path(String),
}

/// A confirm step: the confirmation run `name` (an analysis recipe's id) at a
/// pinned `version` (and, if given, `digest`), run on the folder `run` (by
/// default the last run step's before it) and the other folders `inputs` names,
/// with the recipe `parameters` the step gives. A pass criterion the parameters
/// loosen from the recipe's counts only when `loosen` names it. `criteria` is a
/// provider's own pass criteria (the recipes' are in the recipe).
#[derive(Debug, Clone, PartialEq)]
pub struct ConfirmStep {
    pub name: String,
    pub criteria: Value,
    pub version: Option<u64>,
    pub digest: Option<String>,
    pub run: Option<RunRef>,
    pub inputs: Vec<(String, RunRef)>,
    pub parameters: Map<String, Value>,
    pub loosen: Vec<String>,
}

/// A confirmation run's verdict: whether it passed, a line saying why, and the
/// evidence it gives (for a recipe, its sealed verdict whole).
#[derive(Debug, Clone, PartialEq)]
pub struct Verdict {
    pub passed: bool,
    pub summary: String,
    pub evidence: Value,
}

/// Where `confirm` steps are carried out: the confirmation runs a lab picks.
pub trait ConfirmProvider: Send + Sync {
    /// Whether it carries out the confirmation run `name`.
    fn knows(&self, name: &str) -> bool;
    /// What keeps `step` from being carried out, found before a series starts
    /// (each a reason and words); none by default.
    fn check<'a>(&'a self, step: &'a ConfirmStep) -> Answer<'a, Vec<(&'static str, String)>> {
        let _ = step;
        Box::pin(async { Ok(Vec::new()) })
    }
    /// Carry out `step` on the run folder `run` (and the folders `inputs` names,
    /// by input name); `Err` when it could not be judged.
    fn confirm<'a>(
        &'a self,
        step: &'a ConfirmStep,
        run: Option<&'a str>,
        inputs: &'a Map<String, Value>,
    ) -> Answer<'a, Verdict>;
}

/// A recipe's verdict (`recipe.run` on the analysis service) as a confirm step
/// judges it: `Ok` with a line saying so when it passed, `Err` with the reason
/// when it did not. It must be sealed and of the recipe, version and digest the
/// step names; `pass` passes, `fail` and `not_judged` (undetermined) do not; and
/// a pass on limits loosened from the recipe's counts only when the step's
/// `loosen` names every loosened one.
pub fn judge_recipe_verdict(step: &ConfirmStep, v: &Value) -> Result<String, String> {
    let name = &step.name;
    if !v["seal"].as_str().is_some_and(|s| !s.is_empty()) {
        return Err(format!(
            "the verdict of {name} is not sealed by the analysis service"
        ));
    }
    let recipe = &v["recipe"];
    if recipe["id"].as_str() != Some(name.as_str())
        || step
            .version
            .is_some_and(|w| recipe["version"].as_u64() != Some(w))
        || step
            .digest
            .as_deref()
            .is_some_and(|d| recipe["digest"].as_str() != Some(d))
    {
        return Err(format!(
            "the verdict is of {} version {} (digest {}), not the recipe the step pins",
            recipe["id"], recipe["version"], recipe["digest"]
        ));
    }
    let reasons = |v: &Value| -> String {
        v["reasons"]
            .as_array()
            .map(|r| {
                r.iter()
                    .filter_map(Value::as_str)
                    .collect::<Vec<_>>()
                    .join("; ")
            })
            .unwrap_or_default()
    };
    let counts = &v["counts"];
    let tally = format!(
        "{} passed, {} failed, {} not judged",
        counts["passed"], counts["failed"], counts["not_judged"]
    );
    match v["verdict"].as_str() {
        Some("pass") => {}
        Some("fail") => {
            let first: Vec<String> = v["checks"]
                .as_array()
                .map(|c| {
                    c.iter()
                        .filter(|c| c["result"] == "fail")
                        .take(3)
                        .map(|c| {
                            // A check of the whole run is on no channel.
                            let on = match (c["label"].as_str(), &c["channel"]) {
                                (Some(l), _) => format!(" on {l}"),
                                (None, Value::Null) => String::new(),
                                (None, ch) => format!(" on channel {ch}"),
                            };
                            format!(
                                "{}{on} ({} {} {}, measured {})",
                                c["criterion"].as_str().unwrap_or("?"),
                                c["measure"].as_str().unwrap_or("?"),
                                c["test"].as_str().unwrap_or("?"),
                                c["limit"],
                                c["measured"]
                            )
                        })
                        .collect()
                })
                .unwrap_or_default();
            return Err(format!("{name} failed ({tally}): {}", first.join("; ")));
        }
        Some("not_judged") => {
            return Err(format!(
                "{name} could not be judged, so it is undetermined ({tally}): {}",
                reasons(v)
            ))
        }
        other => return Err(format!("{name} gave no verdict the step knows ({other:?})")),
    }
    let loosened: Vec<String> = v["departures"]
        .as_array()
        .map(|d| {
            d.iter()
                // `changed` is a parameter the recipe calls neutral, `tightened` a stricter
                // one; any other departure weakens the check
                .filter(|d| d["kind"] != "tightened" && d["kind"] != "changed")
                .filter_map(|d| d["name"].as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default();
    if v["limits"] == "loosened" || !loosened.is_empty() {
        let unnamed: Vec<&String> = loosened
            .iter()
            .filter(|n| !step.loosen.contains(n))
            .collect();
        if loosened.is_empty() || !unnamed.is_empty() {
            return Err(format!(
                "{name} passed only on limits loosened from the recipe's that the step does not \
                 name in \"loosen\" ({}), so it counts as a failure",
                if unnamed.is_empty() {
                    "none named in the verdict".to_owned()
                } else {
                    unnamed
                        .iter()
                        .map(|s| s.as_str())
                        .collect::<Vec<_>>()
                        .join(", ")
                }
            ));
        }
        return Ok(format!(
            "{name} passed ({tally}) on limits the step loosens: {}",
            loosened.join(", ")
        ));
    }
    Ok(format!("{name} passed ({tally})"))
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

/// The run folder a confirm step's `run` or input names: a run step before it,
/// by index, or a path.
fn run_ref(
    v: &Value,
    i: usize,
    list: &[Value],
    what: &str,
    out: &mut Vec<Problem>,
) -> Option<RunRef> {
    let bad = |out: &mut Vec<Problem>| {
        out.push(Problem::at(
            Some(i),
            "bad_step",
            format!(
                "A confirm step's {what} is a run step before it (its index, from 0) or a run \
                 folder's path."
            ),
        ));
        None
    };
    match v {
        Value::Number(n) => match n.as_u64().map(|j| j as usize) {
            Some(j) if j < i && list[j]["step"] == "run" => Some(RunRef::Step(j)),
            _ => bad(out),
        },
        Value::String(p) if !p.trim().is_empty() => Some(RunRef::Path(p.trim().to_owned())),
        _ => bad(out),
    }
}

/// A confirm step's members but its name (the caller reads it).
fn confirm_step(
    s: &Map<String, Value>,
    i: usize,
    list: &[Value],
    out: &mut Vec<Problem>,
) -> Option<ConfirmStep> {
    let at = Some(i);
    let before = out.len();
    let version = match s.get("version") {
        None => None,
        Some(v) => match v.as_u64().filter(|v| *v >= 1) {
            Some(v) => Some(v),
            None => {
                out.push(Problem::at(
                    at,
                    "bad_step",
                    "A confirm step's \"version\" is a whole number from 1.",
                ));
                None
            }
        },
    };
    let digest = match s.get("digest") {
        None => None,
        Some(Value::String(d)) if !d.trim().is_empty() => Some(d.trim().to_owned()),
        Some(_) => {
            out.push(Problem::at(
                at,
                "bad_step",
                "A confirm step's \"digest\" is the recipe's digest (text).",
            ));
            None
        }
    };
    let run = match s.get("run") {
        Some(v) => run_ref(v, i, list, "\"run\"", out),
        // By default, the folder of the last run step before it.
        None => (0..i)
            .rev()
            .find(|j| list[*j]["step"] == "run")
            .map(RunRef::Step),
    };
    let mut inputs = Vec::new();
    match s.get("inputs") {
        None => {}
        Some(Value::Object(m)) => {
            for (k, v) in m {
                if let Some(r) = run_ref(v, i, list, &format!("input \"{k}\""), out) {
                    inputs.push((k.clone(), r));
                }
            }
        }
        Some(_) => out.push(Problem::at(
            at,
            "bad_step",
            "A confirm step's \"inputs\" maps an input's name to a run folder.",
        )),
    }
    let parameters = match s.get("parameters") {
        None => Map::new(),
        Some(Value::Object(m)) => m.clone(),
        Some(_) => {
            out.push(Problem::at(
                at,
                "bad_step",
                "A confirm step's \"parameters\" is an object.",
            ));
            Map::new()
        }
    };
    let mut loosen = Vec::new();
    match s.get("loosen") {
        None => {}
        Some(Value::Array(a)) => {
            for v in a {
                match v.as_str() {
                    Some(n) if parameters.contains_key(n) => loosen.push(n.to_owned()),
                    _ => out.push(Problem::at(
                        at,
                        "bad_step",
                        format!(
                            "A confirm step's \"loosen\" names parameters the step gives;                              {v} is not one of them."
                        ),
                    )),
                }
            }
        }
        Some(_) => out.push(Problem::at(
            at,
            "bad_step",
            "A confirm step's \"loosen\" is a list of parameter names.",
        )),
    }
    (out.len() == before).then(|| ConfirmStep {
        name: String::new(),
        criteria: s.get("criteria").cloned().unwrap_or_else(|| json!({})),
        version,
        digest,
        run,
        inputs,
        parameters,
        loosen,
    })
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
                    if m == "model_finder" {
                        // Its start does not arm it, and its holds are a person's to answer.
                        out.push(Problem::at(
                            at,
                            "module_not_carried_out",
                            "A sequence cannot run Model Finder, which is armed before it is \
                             started and may hold for a person. Take the step out and run Model \
                             Finder by itself, from its own screen.",
                        ));
                    } else if crate::seat_protected::of_module(m).is_none() {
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
                    &[
                        "step",
                        "name",
                        "criteria",
                        "version",
                        "digest",
                        "run",
                        "inputs",
                        "parameters",
                        "loosen",
                    ],
                    at,
                    "a confirm step",
                    &mut out,
                );
                let name = need("name", &mut out);
                confirm_step(s, i, list, &mut out)
                    .and_then(|c| name.map(|name| Step::Confirm(ConfirmStep { name, ..c })))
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
            Step::Confirm(ConfirmStep { name, .. }) => match &providers.confirm {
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
        fn confirm<'a>(
            &'a self,
            _: &'a ConfirmStep,
            _: Option<&'a str>,
            _: &'a Map<String, Value>,
        ) -> Answer<'a, Verdict> {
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

    fn confirm_of(v: &Value, i: usize) -> ConfirmStep {
        match &parse(v, &no_files).unwrap().steps[i] {
            Step::Confirm(c) => c.clone(),
            other => panic!("not a confirm step: {other:?}"),
        }
    }

    #[test]
    fn a_confirm_step_pins_its_recipe_and_names_its_run_folder() {
        let run = json!({"step": "run", "module": "random", "setup": {}});
        let v = seq(json!([
            run.clone(),
            run.clone(),
            {"step": "confirm", "name": "setup.truth_gauge", "version": 1,
             "parameters": {"gauge": 3, "level_tol_db": [-2, 2]}, "loosen": ["level_tol_db"]},
            {"step": "confirm", "name": "setup.signature", "version": 1, "run": 1,
             "inputs": {"reference_run": 0}},
            {"step": "confirm", "name": "setup.teds", "version": 1, "run": "old/run",
             "digest": "abc"}
        ]));
        let c = confirm_of(&v, 2);
        assert_eq!((c.version, c.run.clone()), (Some(1), Some(RunRef::Step(1))));
        assert_eq!(c.loosen, ["level_tol_db"]);
        assert_eq!(c.parameters["gauge"], 3);
        let c = confirm_of(&v, 3);
        assert_eq!(c.inputs, [("reference_run".to_owned(), RunRef::Step(0))]);
        let c = confirm_of(&v, 4);
        assert_eq!(c.run, Some(RunRef::Path("old/run".into())));
        assert_eq!(c.digest.as_deref(), Some("abc"));
        // Every member is in the digest: loosening a limit is another sequence.
        let one = parse(&v, &no_files).unwrap().digest;
        let mut more = v.clone();
        more["steps"][2]["loosen"] = json!([]);
        assert_ne!(parse(&more, &no_files).unwrap().digest, one);
        let mut other = v.clone();
        other["steps"][2]["parameters"]["level_tol_db"] = json!([-3, 3]);
        assert_ne!(parse(&other, &no_files).unwrap().digest, one);
        // A confirm step before any run names no folder of the series.
        let first = seq(json!([{"step": "confirm", "name": "setup.teds", "version": 1}, run]));
        assert_eq!(confirm_of(&first, 0).run, None);
    }

    #[test]
    fn a_confirm_steps_malformed_members_are_named() {
        let run = json!({"step": "run", "module": "random", "setup": {}});
        let with = |c: Value| seq(json!([run.clone(), c]));
        for bad in [
            json!({"step": "confirm", "name": "x.y", "version": 0}),
            json!({"step": "confirm", "name": "x.y", "run": 1}),
            json!({"step": "confirm", "name": "x.y", "run": 0, "inputs": {"a": 5}}),
            json!({"step": "confirm", "name": "x.y", "loosen": ["level_tol_db"]}),
            json!({"step": "confirm", "name": "x.y", "parameters": [1]}),
        ] {
            assert_eq!(reasons(&with(bad.clone())), ["bad_step"], "{bad}");
        }
        let after = seq(json!([
            {"step": "person", "say": "ready"},
            {"step": "confirm", "name": "x.y", "run": 0}, run
        ]));
        assert_eq!(reasons(&after), ["bad_step"], "a person step is no run");
    }

    fn verdict(v: &str, limits: &str, departures: Value) -> Value {
        json!({"recipe": {"id": "setup.truth_gauge", "version": 1, "digest": "d1"},
               "verdict": v, "limits": limits, "departures": departures,
               "counts": {"passed": 2, "failed": if v == "fail" { 1 } else { 0 },
                          "not_judged": 0},
               "reasons": ["the gauge reads nothing"],
               "checks": [{"criterion": "level", "channel": 3, "measure": "level_error_db",
                           "test": "within", "limit": [-1, 1], "measured": 3.5,
                           "result": if v == "fail" { "fail" } else { "pass" }}],
               "seal": "s"})
    }

    #[test]
    fn a_recipe_verdict_passes_only_sealed_of_its_recipe_and_on_its_limits() {
        let mut step = ConfirmStep {
            name: "setup.truth_gauge".into(),
            criteria: json!({}),
            version: Some(1),
            digest: Some("d1".into()),
            run: None,
            inputs: Vec::new(),
            parameters: Map::new(),
            loosen: Vec::new(),
        };
        assert!(judge_recipe_verdict(&step, &verdict("pass", "as_recipe", json!([]))).is_ok());
        assert!(judge_recipe_verdict(&step, &verdict("pass", "tightened", json!([]))).is_ok());
        let failed = judge_recipe_verdict(&step, &verdict("fail", "as_recipe", json!([])));
        assert!(failed.unwrap_err().contains("level on channel 3"));
        // A check of the whole run names no channel, and one with a label is named by it.
        let mut whole = verdict("fail", "as_recipe", json!([]));
        whole["checks"][0]["channel"] = Value::Null;
        let said = judge_recipe_verdict(&step, &whole).unwrap_err();
        assert!(said.contains("level (level_error_db"), "{said}");
        whole["checks"][0]["label"] = json!("3X+");
        let said = judge_recipe_verdict(&step, &whole).unwrap_err();
        assert!(said.contains("level on 3X+ (level_error_db"), "{said}");
        let undetermined =
            judge_recipe_verdict(&step, &verdict("not_judged", "as_recipe", json!([])));
        assert!(undetermined.unwrap_err().contains("undetermined"));
        let mut unsealed = verdict("pass", "as_recipe", json!([]));
        unsealed.as_object_mut().unwrap().remove("seal");
        assert!(judge_recipe_verdict(&step, &unsealed).is_err());
        let mut other = verdict("pass", "as_recipe", json!([]));
        other["recipe"]["version"] = json!(2);
        assert!(judge_recipe_verdict(&step, &other).is_err());
        other["recipe"]["version"] = json!(1);
        other["recipe"]["digest"] = json!("d2");
        assert!(judge_recipe_verdict(&step, &other).is_err());
        // Loosened: a failure unless the step names each loosened limit.
        let loose = verdict(
            "pass",
            "loosened",
            json!([{"name": "level_tol_db", "kind": "loosened"},
                   {"name": "gauge", "kind": "changed"}]),
        );
        let refused = judge_recipe_verdict(&step, &loose).unwrap_err();
        assert!(refused.contains("level_tol_db"), "{refused}");
        step.loosen = vec!["gauge".into()];
        assert!(judge_recipe_verdict(&step, &loose).is_err());
        step.loosen = vec!["level_tol_db".into()];
        assert!(judge_recipe_verdict(&step, &loose)
            .unwrap()
            .contains("loosens: level_tol_db"));
        // "loosened" with no departure named is no pass either.
        assert!(judge_recipe_verdict(&step, &verdict("pass", "loosened", json!([]))).is_err());
        // A departure neither tightened nor neutral (`changed`) weakens the check, whatever
        // `limits` says and whatever the kind is called.
        let odd = verdict(
            "pass",
            "as_recipe",
            json!([{"name": "stuck_frames", "kind": "widened"}]),
        );
        assert!(judge_recipe_verdict(&step, &odd)
            .unwrap_err()
            .contains("stuck_frames"));
        step.loosen = vec!["stuck_frames".into()];
        assert!(judge_recipe_verdict(&step, &odd).is_ok());
    }
}
