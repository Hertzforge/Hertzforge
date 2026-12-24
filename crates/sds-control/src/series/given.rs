//! A series as it was given to the runner (`hertzforge-series-run/1`), and the one
//! place the Specify workspace's files are read: the test series
//! (`hertzforge-test-series/1`) and the tailoring policy
//! (`hertzforge-tailoring-policy/2`). Whatever changes in them changes here.

use super::tailored::Curve;
use crate::mimo::model::Mode;
use crate::sequence::{ConfirmStep, Problem};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

pub const FORMAT: &str = "hertzforge-series-run/1";
pub const SERIES_FORMAT: &str = "hertzforge-test-series/1";
pub const POLICY_FORMAT: &str = "hertzforge-tailoring-policy/2";

/// How a test starts from the model, the lower first.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Start {
    #[default]
    Step,
    StartAtLevel,
}

impl Start {
    pub fn mode(self) -> Mode {
        match self {
            Start::Step => Mode::Step,
            Start::StartAtLevel => Mode::StartAtLevel,
        }
    }

    pub fn name(self) -> &'static str {
        self.mode().name()
    }
}

/// What a check that is not Current and holds nothing does.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OnFinding {
    /// Stop for a person.
    #[default]
    Person,
    /// Go on in Step.
    Step,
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
            digest: None,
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
    pub start: Start,
    /// The reference at each control gauge, as issued.
    pub issued: Vec<Curve>,
    pub confirm: Vec<Recipe>,
    pub specification_sha256: String,
    pub control_law: String,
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
    start: Start,
    issued: Vec<Curve>,
    #[serde(default)]
    confirm: Vec<Recipe>,
}

// ---- the Specify workspace's files -----------------------------------------------------

#[derive(Deserialize)]
struct TestSeries {
    format: String,
    tests: Vec<SeriesTest>,
}

#[derive(Deserialize)]
struct SeriesTest {
    name: String,
    specification: Specification,
    control_law: String,
    pass_conditions: Vec<String>,
}

#[derive(Deserialize)]
struct Specification {
    sha256: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Allowed {
    NotAllowed,
    WithPerson,
    WithoutPerson,
}

/// The policy: its four classes, each with a state and its bounds.
#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Policy {
    format: String,
    pub by: String,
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

// ---- the whole --------------------------------------------------------------------------

/// A series the runner can carry out.
#[derive(Debug, Clone, PartialEq)]
pub struct Given {
    /// As it was given: what the first signature covers, members no reader here knows
    /// included.
    pub raw: Value,
    pub name: String,
    pub policy: Policy,
    pub design: String,
    pub unit: String,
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
    /// Read a series. Every problem is listed; any one refuses it. A problem's `step` is
    /// the test's place, from 0.
    pub fn read(raw: &Value) -> Result<Given, Vec<Problem>> {
        let form = |what: &str, e: serde_json::Error| {
            vec![problem(None, "bad_format", format!("{what}: {e}."))]
        };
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
                out.push(problem(
                    None,
                    "bad_format",
                    format!("It is \"{found}\", not \"{wanted}\"."),
                ));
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
        if policy.classes.reshape.state == Allowed::WithoutPerson {
            out.push(problem(
                None,
                "bad_policy",
                "The levels are reshaped only with a person.",
            ));
        }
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
        for (i, (t, said)) in f.tests.into_iter().zip(&series.tests).enumerate() {
            if ours_twice(&theirs, i) {
                out.push(problem(Some(i), "other_tests", "Two tests have one name."));
            }
            if !said.pass_conditions.is_empty() && t.confirm.is_empty() {
                out.push(problem(
                    Some(i),
                    "pass_condition_not_judged",
                    format!(
                        "{} states pass conditions and names no recipe that judges them.",
                        t.name
                    ),
                ));
            }
            if t.issued.is_empty() || t.issued.iter().any(|c| !c.is_sound()) {
                out.push(problem(
                    Some(i),
                    "no_issued_reference",
                    format!("{} does not state its issued reference whole.", t.name),
                ));
            }
            tests.push(Test {
                name: t.name,
                module: t.module,
                setup: t.setup,
                start: t.start,
                issued: t.issued,
                confirm: t.confirm,
                specification_sha256: said.specification.sha256.clone(),
                control_law: said.control_law.clone(),
            });
        }
        let given = Given {
            raw: raw.clone(),
            name: f.name,
            policy,
            design: f.design,
            unit: f.unit,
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
