//! A series as it was given to the runner (`hertzforge-series-run/1`), and the one
//! place the Specify workspace's files are read: the test series
//! (`hertzforge-test-series/1`) and the tailoring policy
//! (`hertzforge-tailoring-policy/2`). Whatever changes in them changes here.

use super::runner::ModelReport;
use super::tailored::Curve;
use crate::judgment;
use crate::mimo::model::Mode;
use crate::sequence::{ConfirmStep, Problem};
use hertzforge_article_model::header::Source;
use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

pub const FORMAT: &str = "hertzforge-series-run/1";
/// What the format of a series that only plans its tests starts with, whichever its number.
const PLANNED: &str = "hertzforge-test-series/";
pub const SERIES_FORMAT: &str = "hertzforge-test-series/1";
pub const POLICY_FORMAT: &str = "hertzforge-tailoring-policy/2";

/// A test's `start_mode`: how much of the model its start takes, the least first.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Start {
    /// The model is compared, and the test identifies the system itself.
    Compare,
    /// The model is the starting identification, and the test climbs its own schedule.
    #[default]
    Step,
    /// The start-up schedule is skipped.
    AtLevel,
}

impl Start {
    pub fn mode(self) -> Mode {
        match self {
            Start::Compare => Mode::Compare,
            Start::Step => Mode::Step,
            Start::AtLevel => Mode::StartAtLevel,
        }
    }

    pub fn of(mode: Mode) -> Start {
        match mode {
            Mode::Compare => Start::Compare,
            Mode::Step => Start::Step,
            Mode::StartAtLevel => Start::AtLevel,
        }
    }

    /// Its name on a screen.
    pub fn title(self) -> &'static str {
        match self {
            Start::Compare => "Compare Only",
            Start::Step => "Start From the Model",
            Start::AtLevel => "Start at Level",
        }
    }

    /// How a test that is let go starts, in words.
    pub fn starts_words(self) -> &'static str {
        match self {
            Start::Compare => {
                "The test identifies the system itself, and the model is only compared."
            }
            Start::Step => "The test starts from the model and climbs its own start-up levels.",
            Start::AtLevel => "The test starts at level, with the model.",
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Start::Compare => "compare",
            Start::Step => "step",
            Start::AtLevel => "at_level",
        }
    }
}

/// What a check that is not Current and holds nothing does.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OnFinding {
    /// Stop for a person: what a series that does not say is read as, since nobody was
    /// shown the other.
    #[default]
    Person,
    /// Record it and go on in Step.
    Step,
}

impl OnFinding {
    pub fn name(self) -> &'static str {
        match self {
            OnFinding::Person => "person",
            OnFinding::Step => "step",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
pub enum ModelFrom {
    /// Measure the article, to a share of the highest response any test asks for.
    Find {
        setup: Value,
        ceiling_percent: f64,
    },
    Stored {
        content_hash: String,
    },
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Recipe {
    pub name: String,
    pub version: u64,
    /// The recipe's digest: a verdict of another is not taken.
    #[serde(default)]
    pub digest: Option<String>,
    #[serde(default)]
    pub parameters: Map<String, Value>,
}

impl Recipe {
    /// As the step of a sequence that judges a run with it.
    pub fn step(&self) -> ConfirmStep {
        ConfirmStep {
            name: self.name.clone(),
            criteria: Value::Null,
            version: Some(self.version),
            digest: self.digest.clone(),
            run: None,
            inputs: Vec::new(),
            parameters: self.parameters.clone(),
            loosen: Vec::new(),
        }
    }
}

/// A test: how the control service runs it, and what the test series says of it.
#[derive(Debug, Clone, PartialEq)]
pub struct Test {
    pub name: String,
    pub module: String,
    pub setup: Value,
    pub start_mode: Start,
    /// The reference at each control gauge, as issued.
    pub issued: Vec<Curve>,
    pub recipes: Vec<Recipe>,
    pub specification_sha256: String,
    pub control_law: String,
    /// Whether the run records its inputs because a pass condition is read from them.
    pub records_inputs: bool,
}

impl Test {
    /// `setup` as the series runs it: with its recording on where the test needs it.
    pub(super) fn as_run(&self, mut setup: Value) -> Value {
        if self.records_inputs {
            record_inputs(&mut setup);
        }
        setup
    }
}

/// Turn a setup's recording on (`record.streams`, on when it is left out).
fn record_inputs(setup: &mut Value) {
    if let Some(streams) = setup.pointer_mut("/record/streams") {
        *streams = Value::Bool(true);
    }
}

/// Whether a test's limit gauges are judged, or may be once the test is tailored: the
/// control service reads a MIMO Random run's from its recorded inputs.
fn judges_limits(t: &TestFile, policy: &Policy) -> bool {
    let has = t.setup["channels"]["limits"]
        .as_array()
        .is_some_and(|l| !l.is_empty());
    let may = policy
        .classes
        .notches
        .bands
        .iter()
        .any(|b| b.limit_channel.is_some());
    t.module == "mimo_random"
        && (has || may)
        && t.recipes.iter().any(|r| r.name == judgment::RECIPE)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct File {
    format: String,
    name: String,
    series: Value,
    policy: Value,
    source: String,
    design: String,
    unit: String,
    #[serde(default)]
    identity: Option<Value>,
    #[serde(default)]
    run_by: Option<RunBy>,
    model: ModelFrom,
    #[serde(default)]
    on_drifted: OnFinding,
    #[serde(default)]
    on_compared: OnFinding,
    tests: Vec<TestFile>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TestFile {
    name: String,
    module: String,
    setup: Value,
    #[serde(default)]
    start_mode: Start,
    issued: Vec<Curve>,
    #[serde(default)]
    recipes: Vec<Recipe>,
}

/// Who runs a series: a term of it that a person signs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
enum RunBy {
    Person,
    Runner,
}

// ---- the Specify workspace's files -----------------------------------------------------
//
// `hertzforge-test-series/2` and `hertzforge-tailoring-policy/3` are read here when they are
// on a branch this can be tested against. Version 2 carries `on_drifted`, `on_compared` and
// `run_by` itself, and `module`, `start_mode`, `setup` and `recipes` on each of its tests: this
// is where they take the place of the members of `File` and `TestFile` of the same names, and
// the only place. The hashes of a specification, a derivation and an issued revision are
// Specify's own: they are compared as text and never worked out here.

/// The formats to come, refused by name until then.
const NOT_READ_YET: [&str; 2] = ["hertzforge-test-series/2", "hertzforge-tailoring-policy/3"];

#[derive(Deserialize)]
struct TestSeries {
    format: String,
    /// The policy it was written under.
    #[serde(default)]
    policy: Option<Named>,
    tests: Vec<SeriesTest>,
}

#[derive(Deserialize)]
struct SeriesTest {
    name: String,
    specification: Specification,
    control_law: String,
    pass_conditions: Vec<String>,
    levels: Vec<LevelRun>,
}

#[derive(Deserialize)]
struct Specification {
    sha256: String,
}

#[derive(Deserialize)]
struct Named {
    sha256: String,
}

/// A level of a test, relative to its specification, and the time at it.
#[derive(Debug, Clone, Copy, PartialEq, Deserialize)]
struct LevelRun {
    db: f64,
    duration_s: f64,
}

/// A policy's own hash, as the Specify workspace works it out: the SHA-256 of the policy as
/// Python writes canonical JSON.
pub fn policy_sha256(policy: &Value) -> String {
    let mut text = String::new();
    canonical(policy, &mut text);
    Sha256::digest(text.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

fn canonical(v: &Value, out: &mut String) {
    match v {
        Value::Object(m) => {
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort();
            for (i, k) in keys.into_iter().enumerate() {
                out.push(if i == 0 { '{' } else { ',' });
                out.push_str(&Value::from(k.as_str()).to_string());
                out.push(':');
                canonical(&m[k], out);
            }
            out.push_str(if m.is_empty() { "{}" } else { "}" });
        }
        Value::Array(a) => {
            for (i, x) in a.iter().enumerate() {
                out.push(if i == 0 { '[' } else { ',' });
                canonical(x, out);
            }
            out.push_str(if a.is_empty() { "[]" } else { "]" });
        }
        Value::Number(n) if n.is_f64() => out.push_str(&python_number(n.as_f64().unwrap_or(0.0))),
        other => out.push_str(&other.to_string()),
    }
}

/// A double as Python writes it: the shortest digits that name it, with an exponent below
/// 1e-4 and from 1e16.
fn python_number(x: f64) -> String {
    let e = format!("{x:e}");
    let (digits, exponent) = e.split_once('e').unwrap_or((&e, "0"));
    let exponent: i32 = exponent.parse().unwrap_or(0);
    if x != 0.0 && !(-4..16).contains(&exponent) {
        let sign = if exponent < 0 { '-' } else { '+' };
        return format!("{digits}e{sign}{:02}", exponent.abs());
    }
    let plain = x.to_string();
    if plain.contains('.') {
        plain
    } else {
        plain + ".0"
    }
}

/// Whether a MIMO Random setup's schedule plays `levels`: each in its place for its time, and
/// before them nothing but start-up steps below the first.
fn plays(setup: &Value, levels: &[LevelRun]) -> bool {
    let schedule = &setup["schedule"];
    let steps = schedule["levels"].as_array().map_or(&[][..], Vec::as_slice);
    let last = steps.len().saturating_sub(1);
    let found: Vec<(Option<f64>, Option<f64>)> = steps
        .iter()
        .enumerate()
        .map(|(i, l)| {
            let time = if i == last {
                &schedule["full_level_s"]
            } else {
                &l["dwell_s"]
            };
            (l["db"].as_f64(), time.as_f64())
        })
        .collect();
    let Some(before) = found.len().checked_sub(levels.len()) else {
        return false;
    };
    let near = |a: Option<f64>, b: f64| a.is_some_and(|a| (a - b).abs() <= 1e-9 * b.abs().max(1.0));
    !levels.is_empty()
        && found[before..]
            .iter()
            .zip(levels)
            .all(|((db, time), l)| near(*db, l.db) && near(*time, l.duration_s))
        && found[..before]
            .iter()
            .all(|(db, _)| db.is_some_and(|db| db < levels[0].db))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Allowed {
    NotAllowed,
    WithPerson,
    WithoutPerson,
}

/// Whether the two signatures are of two people (`two_people`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TwoPeople {
    /// A second signature under the first one's name is refused: what a policy that does not
    /// say is read as.
    #[default]
    Required,
    NotRequired,
}

impl TwoPeople {
    pub fn name(self) -> &'static str {
        match self {
            TwoPeople::Required => "required",
            TwoPeople::NotRequired => "not_required",
        }
    }
}

/// The policy: its four classes, each with a state and its bounds.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Policy {
    format: String,
    pub by: String,
    #[serde(default)]
    pub two_people: TwoPeople,
    pub classes: Classes,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Classes {
    pub feasibility: Feasibility,
    pub notches: Notches,
    pub reference: CrossTerms,
    pub reshape: Reshape,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Feasibility {
    pub state: Allowed,
    /// Those a control set may be chosen from.
    pub gauges: Vec<String>,
    pub response_share: f64,
    pub drive_share: f64,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Notches {
    pub state: Allowed,
    pub bands: Vec<NotchBand>,
    pub most: Option<usize>,
    pub never: Vec<[f64; 2]>,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NotchBand {
    pub low: f64,
    /// `None`: every frequency above.
    pub high: Option<f64>,
    pub owner: String,
    pub limit_channel: Option<String>,
    pub deepest_db: f64,
    pub widest_octaves: f64,
    pub basis: String,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CrossTerms {
    pub state: Allowed,
    pub bands: Vec<CrossBand>,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CrossBand {
    pub low: f64,
    pub high: f64,
    pub coherence: [f64; 2],
    pub phase_deg: [f64; 2],
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reshape {
    pub state: Allowed,
    pub gauges: Vec<String>,
    pub bands: Vec<ReshapeBand>,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReshapeBand {
    pub low: f64,
    pub high: f64,
    pub up_db: f64,
    pub down_db: f64,
}

/// What of the policy's bounds cannot be meant. A band written high to low holds no line, so
/// a `never` band written so would let every notch by without a word.
fn unsound(c: &Classes) -> Vec<String> {
    let mut out = Vec::new();
    let mut band = |what: &str, low: f64, high: Option<f64>| {
        if !(low >= 0.0 && high.is_none_or(|h| h > low)) {
            let high = high.map_or("no end".to_owned(), |h| format!("{h} Hz"));
            out.push(format!(
                "{what} from {low} Hz to {high} is not a band: it goes from the lower frequency \
                 to the higher."
            ));
        }
    };
    for [low, high] in &c.notches.never {
        band("The band no notch may reach into,", *low, Some(*high));
    }
    for b in &c.notches.bands {
        band("The band agreed for notches,", b.low, b.high);
    }
    for b in &c.reference.bands {
        band("The band agreed for cross terms,", b.low, Some(b.high));
    }
    for b in &c.reshape.bands {
        band("The band agreed for a level,", b.low, Some(b.high));
    }
    let negative = c.feasibility.response_share < 0.0
        || c.feasibility.drive_share < 0.0
        || c.notches
            .bands
            .iter()
            .any(|b| b.deepest_db < 0.0 || b.widest_octaves < 0.0)
        || c.reshape
            .bands
            .iter()
            .any(|b| b.up_db < 0.0 || b.down_db < 0.0);
    if negative {
        out.push("A bound of the policy is below 0; each is a size, 0 or more.".to_owned());
    }
    out
}

/// What each term of a series means, in the words a person signs: its name, its value and
/// the words (docs/series.md, "The Terms a Person Signs").
pub const TERMS: [(&str, &str, &str); 10] = [
    (
        "on_drifted",
        "step",
        "If the low-level check before or after a test reads Drifted (the response has moved \
                 by more than the lower gate and less than the upper gate, with no alarm), the series \
                 goes on without a person. The test that follows does not start at level: it starts \
                 from the stored model and climbs its own start-up schedule under its own control and \
                 aborts. The stored model is not changed. The reading, its worst band and its worst \
                 gauge are recorded.",
    ),
    (
        "on_drifted",
        "person",
        "A Drifted reading stops the series for a person, who may go on (in Step), repeat the \
                 check, leave the test out, or end the series.",
    ),
    (
        "on_compared",
        "step",
        "If the unit on the table is not the unit the model was measured on, or the setup was \
                 not declared untouched since, the check can only compare and gives no verdict. With \
                 no alarm, the series goes on without a person, and every test starts from the stored \
                 model and climbs its own start-up schedule. No test starts at level.",
    ),
    (
        "on_compared",
        "person",
        "A compare-only check stops the series for a person, who may go on (in Step), repeat \
                 the check, leave the test out, or end the series.",
    ),
    (
        "start_mode",
        "compare",
        "The model is checked and shown, and the test identifies the system itself in its \
                 usual way. The model takes no part in the control.",
    ),
    (
        "start_mode",
        "step",
        "The stored model is the test's starting identification. The test climbs its own \
                 start-up schedule. Allowed after a check that reads Current or Drifted, or a \
                 compare-only check with no alarm.",
    ),
    (
        "start_mode",
        "at_level",
        "The test skips its start-up schedule and engages at 6 dB under full level with the \
                 stored model, compares the response with the model there, and falls back to its own \
                 schedule if more than 3 percent of any control's lines are more than 3 dB out. \
                 Allowed only after a check that reads Current, on the unit the model was measured \
                 on, with the setup declared untouched by a person. The runner lowers `at_level` to \
                 `step` by rule when any of those does not hold, and never raises a mode above the \
                 one signed.",
    ),
    (
        "record_inputs",
        "on",
        "The test records its inputs, because whether a limit gauge stayed inside its limit is \
                 read from them. Where the prepared setup, or its tailored revision, has the \
                 recording off, the series turns it on, and the setup signed here has it on. \
                 Recording changes nothing that is played.",
    ),
    (
        "two_people",
        "required",
        "The two signatures are given by two people. A second signature under the name of the \
                 first is refused. Names are compared as they are typed, without regard to capitals \
                 or spaces around them; a typed name is a person's statement and no proof of who \
                 typed it.",
    ),
    (
        "two_people",
        "not_required",
        "One person may give both signatures. When the names are the same, the record, the board \
                 and the report say that both signatures are by the same person.",
    ),
];

// ---- members nobody here knows ------------------------------------------------------------

/// The members a test series and a policy may have, by where they are; `*` stands for each
/// item of a list. A signature on a member the runner does not know would promise what nothing
/// holds it to, so one is refused by name. The signatures the Specify workspace kept and its
/// list of who chose what are its own history, and are not looked into.
const KNOWN: [(&str, &[&str]); 22] = [
    (
        "series",
        &[
            "format",
            "title",
            "notes",
            "environment",
            "created",
            "software",
            "tests",
            "policy",
            "envelope",
            "signatures",
            "chosen",
        ],
    ),
    ("series.policy", &["name", "sha256"]),
    (
        "series.tests.*",
        &[
            "name",
            "event",
            "kind",
            "required_s",
            "specification",
            "derivation",
            "controls",
            "article_model",
            "axis",
            "control_law",
            "levels",
            "pass_conditions",
            "source",
            "note",
        ],
    ),
    (
        "series.tests.*.specification",
        &["name", "object", "revision", "sha256"],
    ),
    ("series.tests.*.derivation", &["name", "sha256"]),
    (
        "series.tests.*.article_model",
        &["name", "model_hash", "level"],
    ),
    ("series.tests.*.levels.*", &["db", "duration_s"]),
    (
        "policy",
        &["format", "by", "at", "basis", "classes", "two_people"],
    ),
    (
        "policy.classes",
        &["feasibility", "notches", "reference", "reshape"],
    ),
    (
        "policy.classes.feasibility",
        &["state", "gauges", "response_share", "drive_share"],
    ),
    (
        "policy.classes.notches",
        &["state", "bands", "most", "never"],
    ),
    (
        "policy.classes.notches.bands.*",
        &[
            "low",
            "high",
            "owner",
            "limit_channel",
            "deepest_db",
            "widest_octaves",
            "basis",
        ],
    ),
    ("policy.classes.reference", &["state", "bands"]),
    (
        "policy.classes.reference.bands.*",
        &["low", "high", "coherence", "phase_deg"],
    ),
    ("policy.classes.reshape", &["state", "gauges", "bands"]),
    (
        "policy.classes.reshape.bands.*",
        &["low", "high", "up_db", "down_db"],
    ),
    // The run's own file, whose reader refuses the rest itself.
    (
        "",
        &[
            "format",
            "name",
            "series",
            "policy",
            "source",
            "design",
            "unit",
            "identity",
            "run_by",
            "model",
            "on_drifted",
            "on_compared",
            "tests",
        ],
    ),
    (
        "tests.*",
        &["name", "module", "setup", "start_mode", "issued", "recipes"],
    ),
    (
        "tests.*.recipes.*",
        &["name", "version", "digest", "parameters"],
    ),
    ("tests.*.issued.*", &["gauge", "frequency_hz", "psd"]),
    ("model", &["find", "stored"]),
    ("model.find", &["setup", "ceiling_percent"]),
];

/// Every member of `v` that [`KNOWN`] does not list, by its whole name.
fn unknown_members(v: &Value) -> Vec<String> {
    fn look(v: &Value, pattern: &str, at: &str, out: &mut Vec<String>) {
        let under = |a: &str, b: &str| {
            if a.is_empty() {
                b.to_owned()
            } else {
                format!("{a}.{b}")
            }
        };
        match v {
            Value::Object(m) => {
                let Some((_, known)) = KNOWN.iter().find(|(p, _)| *p == pattern) else {
                    return;
                };
                for (k, x) in m {
                    if known.contains(&k.as_str()) {
                        look(x, &under(pattern, k), &under(at, k), out);
                    } else {
                        out.push(under(at, k));
                    }
                }
            }
            Value::Array(a) => {
                for (i, x) in a.iter().enumerate() {
                    look(x, &under(pattern, "*"), &format!("{at}[{i}]"), out);
                }
            }
            _ => {}
        }
    }
    let mut out = Vec::new();
    look(v, "", "", &mut out);
    out
}

// ---- the whole --------------------------------------------------------------------------

/// A series the runner can carry out.
#[derive(Debug, Clone, PartialEq)]
pub struct Given {
    /// As it was given, with the recording on where a test needs it: what the first
    /// signature covers.
    pub raw: Value,
    pub name: String,
    pub policy: Policy,
    pub design: String,
    pub unit: String,
    /// What is on the station, as a run's own model load is told it.
    pub identity: Value,
    pub model: ModelFrom,
    pub on_drifted: OnFinding,
    pub on_compared: OnFinding,
    pub tests: Vec<Test>,
}

fn problem(step: Option<usize>, reason: &'static str, message: impl Into<String>) -> Problem {
    Problem {
        step,
        reason,
        message: message.into(),
    }
}

impl Given {
    /// Why the model `m` is not the one this series runs with, a sentence each.
    pub fn not_the_model(&self, m: &ModelReport) -> Vec<String> {
        let mut why = Vec::new();
        let other =
            matches!(&self.model, ModelFrom::Stored { content_hash: h } if *h != m.content_hash);
        if m.content_hash.is_empty() || other {
            why.push("It is not the model the series was signed with.".to_owned());
        }
        if m.design != self.design {
            why.push(format!(
                "It is of design {}, and the series is for {}.",
                m.design, self.design
            ));
        }
        if m.source != Source::Sim {
            why.push("Its source is not the series' (SIM).".to_owned());
        }
        why
    }

    /// The terms this series is signed with, each with its words.
    pub fn terms(&self) -> Value {
        let term = |test: Option<&str>, name: &str, value: &str| {
            let words = TERMS
                .iter()
                .find(|(n, v, _)| *n == name && *v == value)
                .map(|(_, _, words)| words);
            json!({"term": name, "value": value, "test": test, "words": words})
        };
        let mut all = vec![
            term(None, "on_drifted", self.on_drifted.name()),
            term(None, "on_compared", self.on_compared.name()),
            term(None, "two_people", self.policy.two_people.name()),
        ];
        for t in &self.tests {
            all.push(term(Some(&t.name), "start_mode", t.start_mode.name()));
            if t.records_inputs {
                all.push(term(Some(&t.name), "record_inputs", "on"));
            }
        }
        Value::from(all)
    }

    /// Read a series. Every problem is listed; any one refuses it. A problem's `step` is
    /// the test's place, from 0.
    pub fn read(raw: &Value) -> Result<Given, Vec<Problem>> {
        let form = |what: &str, e: serde_json::Error| {
            vec![problem(None, "bad_format", format!("{what}: {e}."))]
        };
        // Another kind of file is named as what it is, not by the members this one has not.
        match raw["format"].as_str() {
            Some(f) if f.starts_with(PLANNED) => {
                return Err(vec![problem(
                    None,
                    "format_not_read_yet",
                    format!(
                        "This is a test series as Specify writes it (\"{f}\"). The Test Series \
                         board does not load that yet: the file is a record of the series. The \
                         board loads \"{FORMAT}\", which Build a Series makes. To run the \
                         tests, build the series there from the setups saved for them."
                    ),
                )]);
            }
            Some(f) if f != FORMAT => {
                return Err(vec![problem(
                    None,
                    "bad_format",
                    format!("It is \"{f}\", not \"{FORMAT}\"."),
                )]);
            }
            _ => {}
        }
        let unknown = unknown_members(raw);
        if !unknown.is_empty() {
            return Err(vec![problem(
                None,
                "unknown_member",
                format!(
                    "It has {} this software does not know, so nobody can sign for {}: {}.",
                    if unknown.len() == 1 {
                        "a member"
                    } else {
                        "members"
                    },
                    if unknown.len() == 1 { "it" } else { "them" },
                    unknown.join(", ")
                ),
            )]);
        }
        let f = File::deserialize(raw).map_err(|e| form("The series run", e))?;
        let series = TestSeries::deserialize(&f.series).map_err(|e| form("Its test series", e))?;
        let policy = Policy::deserialize(&f.policy).map_err(|e| form("Its policy", e))?;
        let mut out = Vec::new();
        for (found, wanted) in [
            (&f.format, FORMAT),
            (&series.format, SERIES_FORMAT),
            (&policy.format, POLICY_FORMAT),
        ] {
            if found != wanted {
                out.push(if NOT_READ_YET.contains(&found.as_str()) {
                    problem(
                        None,
                        "format_not_read_yet",
                        format!("\"{found}\" is not read yet, only \"{wanted}\"."),
                    )
                } else {
                    problem(
                        None,
                        "bad_format",
                        format!("It is \"{found}\", not \"{wanted}\"."),
                    )
                });
            }
        }
        if f.source != "SIM" {
            out.push(problem(
                None,
                "simulator_only",
                format!("A series runs on the simulator only, not on {}.", f.source),
            ));
        }
        if f.name.trim().is_empty() || f.design.trim().is_empty() || f.unit.trim().is_empty() {
            out.push(problem(
                None,
                "no_name",
                "A series names itself, the article's design and the unit.",
            ));
        }
        if f.run_by == Some(RunBy::Person) {
            out.push(problem(
                None,
                "run_by_person",
                "The series says a person runs it (run_by), so the runner does not.",
            ));
        }
        if !f.series["envelope"].is_null() {
            out.push(problem(
                None,
                "envelope_not_held",
                "The test series states an envelope, and the runner does not \
                 hold its tests to one yet.",
            ));
        }
        // The series names its policy by hash, so another one cannot be put beside it.
        match &series.policy {
            None => out.push(problem(
                None,
                "no_policy_named",
                "The test series names no tailoring policy.",
            )),
            Some(p) if p.sha256 != policy_sha256(&f.policy) => out.push(problem(
                None,
                "other_policy",
                "The policy is not the one the test series names by its hash.",
            )),
            Some(_) => {}
        }
        let identity = f
            .identity
            .unwrap_or_else(|| json!({"design": {"name": f.design}, "unit": {"serial": f.unit}}));
        if identity["design"]["name"] != f.design.as_str()
            || identity["unit"]["serial"] != f.unit.as_str()
        {
            out.push(problem(
                None,
                "other_identity",
                "Its identity names another design or unit than the series does.",
            ));
        }
        if policy.classes.reshape.state == Allowed::WithoutPerson {
            out.push(problem(
                None,
                "bad_policy",
                "The levels are reshaped only with a person.",
            ));
        }
        out.extend(
            unsound(&policy.classes)
                .into_iter()
                .map(|why| problem(None, "bad_policy", why)),
        );
        if let ModelFrom::Find {
            ceiling_percent, ..
        } = &f.model
        {
            if !(*ceiling_percent > 0.0 && *ceiling_percent <= 100.0) {
                out.push(problem(
                    None,
                    "bad_ceiling",
                    "Model Finder's ceiling is over 0 and at most 100 percent of the highest \
                     response a test asks for.",
                ));
            }
        }
        let theirs: Vec<&str> = series.tests.iter().map(|t| t.name.as_str()).collect();
        let ours: Vec<&str> = f.tests.iter().map(|t| t.name.as_str()).collect();
        if ours.is_empty() {
            out.push(problem(None, "no_tests", "A series has at least one test."));
        }
        if ours != theirs {
            out.push(problem(
                None,
                "other_tests",
                "The tests are not those of the test series, in its order.",
            ));
        }
        let mut tests = Vec::new();
        let mut signed = raw.clone();
        for (i, (mut t, said)) in f.tests.into_iter().zip(&series.tests).enumerate() {
            if ours_twice(&theirs, i) {
                out.push(problem(Some(i), "other_tests", "Two tests have one name."));
            }
            if !said.pass_conditions.is_empty() && t.recipes.is_empty() {
                out.push(problem(
                    Some(i),
                    "pass_condition_not_judged",
                    format!(
                        "{} states pass conditions and names no recipe that judges them.",
                        t.name
                    ),
                ));
            }
            for r in t.recipes.iter().filter(|r| r.name == judgment::RECIPE) {
                let bad = if r.version != judgment::VERSION {
                    Some(format!(
                        "{} is version {} here, and {} names version {}.",
                        r.name,
                        judgment::VERSION,
                        t.name,
                        r.version
                    ))
                } else {
                    judgment::Terms::read(&r.parameters).err()
                };
                if let Some(why) = bad {
                    out.push(problem(Some(i), "bad_pass_conditions", why));
                }
            }
            if t.issued.is_empty() || t.issued.iter().any(|c| !c.is_sound()) {
                out.push(problem(
                    Some(i),
                    "no_issued_reference",
                    format!("{} does not state its issued reference whole.", t.name),
                ));
            }
            let gauges: Vec<&str> = t.issued.iter().map(|c| c.gauge.as_str()).collect();
            if (0..gauges.len()).any(|k| ours_twice(&gauges, k)) {
                out.push(problem(
                    Some(i),
                    "no_issued_reference",
                    format!("{} states two issued references for one gauge.", t.name),
                ));
            }
            if t.name.trim().is_empty() {
                out.push(problem(Some(i), "no_name", "A test has a name."));
            }
            let schedule = t.module == "mimo_random" && t.setup.is_object();
            let mode = &t.setup["schedule"]["mode"];
            if schedule && !mode.is_null() && mode != "auto" {
                out.push(problem(
                    Some(i),
                    "manual_levels",
                    format!(
                        "{}'s setup leaves its levels to a person (schedule.mode), and in a series \
                         nobody steps them: it would stay at its first.",
                        t.name
                    ),
                ));
            }
            // A run takes a full-level time of 0 or less as no time at all, and never ends.
            if said.levels.iter().any(|l| l.duration_s <= 0.0) {
                out.push(problem(
                    Some(i),
                    "no_level_time",
                    format!(
                        "{} states a level without a time above 0 s, and a run without one goes on \
                         until somebody stops it.",
                        t.name
                    ),
                ));
            }
            if schedule && !plays(&t.setup, &said.levels) {
                out.push(problem(
                    Some(i),
                    "other_levels",
                    format!(
                        "{}'s setup does not play the levels and times the test series states.",
                        t.name
                    ),
                ));
            }
            if t.module == "mimo_random" && t.setup["identification"]["review"] == false {
                out.push(problem(
                    Some(i),
                    "no_review_hold",
                    format!(
                        "{}'s setup does not hold for review (identification.review), so the \
                         test would start before the check was judged by the series' rules.",
                        t.name
                    ),
                ));
            }
            let records_inputs = judges_limits(&t, &policy);
            if records_inputs {
                record_inputs(&mut t.setup);
                record_inputs(&mut signed["tests"][i]["setup"]);
            }
            tests.push(Test {
                records_inputs,
                name: t.name,
                module: t.module,
                setup: t.setup,
                start_mode: t.start_mode,
                issued: t.issued,
                recipes: t.recipes,
                specification_sha256: said.specification.sha256.clone(),
                control_law: said.control_law.clone(),
            });
        }
        let given = Given {
            raw: signed,
            name: f.name,
            policy,
            design: f.design,
            unit: f.unit,
            identity,
            model: f.model,
            on_drifted: f.on_drifted,
            on_compared: f.on_compared,
            tests,
        };
        if out.is_empty() {
            let setups: Vec<(usize, &Value)> =
                given.tests.iter().map(|t| &t.setup).enumerate().collect();
            if let Err(why) = super::signing::sequence_of(&given, &setups) {
                out.push(problem(None, "not_a_sequence", why));
            }
        }
        if out.is_empty() {
            Ok(given)
        } else {
            Err(out)
        }
    }
}

fn ours_twice(names: &[&str], i: usize) -> bool {
    names[..i].contains(&names[i])
}
