//! The state machine (docs/series.md): which step comes next, what each outcome does,
//! and the record of it. Each rule's name is in [`super::rules`]; each is applied in
//! one place here.

use super::ending::{self, TestEnd};
use super::given::{Given, ModelFrom, OnFinding, Start, TwoPeople};
use super::rules::{Choice, Rule};
use super::signing::{self, Actor, Kept, Phase, Refused, Signature, Signer};
use super::tailored::{self, Prediction, Tailored};
use crate::sequence::Problem;
use hertzforge_article_model::check::Alarms;
use hertzforge_article_model::header::{Reading, Source};
use hertzforge_article_model::ledger::{
    ActionKind, CheckKind, Entry, Finding, Pattern, SetupState, Verdict,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

/// The most proposals agents may make at one stop, those replaced or put aside included.
pub const PROPOSALS: usize = 20;
/// The longest reason of a proposal, characters.
pub const PROPOSAL_WORDS: usize = 2000;

/// The state's own format, for [`Runner::save`].
pub const STATE_FORMAT: &str = "hertzforge-series-state/1";

/// Before or after a test.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum When {
    Before,
    After,
}

/// A step to carry out. The caller does exactly this and answers with its [`Outcome`].
#[derive(Debug, Clone, PartialEq)]
pub enum Act {
    /// Run Model Finder.
    FindModel { setup: Value, ceiling_percent: f64 },
    /// Read a stored model.
    TakeModel { content_hash: String },
    /// Ask Specify for a revision of a test's specification for this model.
    Tailor { test: String, model_hash: String },
    /// Have the control service predict a setup. Nothing is driven.
    Predict {
        test: String,
        module: String,
        setup: Value,
        model_hash: String,
        /// The model's level the revision was tailored to.
        level: u32,
    },
    /// Read the test's revision as it is now.
    ReadRevision { test: String },
    /// The low-level check. Before a test it is of the setup the test will run.
    Check {
        test: String,
        when: When,
        module: String,
        setup: Value,
        model_hash: String,
        level: u32,
        /// The most the test may start in. A reading only lowers it.
        most: Start,
        /// A person's word that nobody touched the setup since the model was measured.
        untouched: Option<Word>,
    },
    /// Run the test from the model and judge it by its recipes.
    RunTest {
        test: String,
        module: String,
        setup: Value,
        /// The setup's digest, as signed. The caller holds what it configures to it.
        setup_digest: String,
        model_hash: String,
        level: u32,
        start: Start,
    },
}

/// What a person said, and why.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Word {
    pub by: String,
    pub reason: String,
}

/// What a step came to.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "outcome", rename_all = "snake_case")]
// One is made for each step, minutes apart, and never held in number.
#[allow(clippy::large_enum_variant)]
pub enum Outcome {
    Model(ModelReport),
    /// Model Finder stopped at an abrupt step of its climb.
    Abrupt {
        why: String,
    },
    Tailored {
        revision: Tailored,
    },
    /// Specify gave no revision, or it cannot be read.
    NoRevision {
        why: String,
    },
    Predicted {
        prediction: Prediction,
    },
    Checked {
        model_hash: String,
        entry: Entry,
        /// What the module shows of the check beside its entry: each gauge's reading.
        #[serde(default, skip_serializing_if = "Value::is_null")]
        shown: Value,
    },
    Completed(RunReport),
    /// The checks before a run warned, or its start was refused. Nothing was driven.
    NotStarted {
        why: String,
    },
    /// The checks at a review hold warned, and the run is held there.
    Held {
        why: String,
        /// The run's folder.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        folder: Option<String>,
    },
    /// A run (Model Finder's or a test's) ended before its end: `how` is its outcome.
    Ended {
        how: String,
        why: String,
        /// The run's folder, when it left one.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        folder: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        reached: Option<Reached>,
    },
    /// The run of a check ended before the check was read: `how` is its outcome.
    CheckEnded {
        how: String,
        why: String,
    },
    /// Nobody was in control when the step was due. Nothing was driven.
    Unattended {
        why: String,
    },
    /// The step could not be carried out.
    Failed {
        why: String,
    },
}

/// What the article had of a run that ended early.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Reached {
    /// The level it ended at.
    pub level_db: Option<f64>,
    /// The time at full level.
    pub full_level_s: f64,
    /// The time at full level the test asks for.
    pub of_s: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ModelReport {
    pub content_hash: String,
    pub source: Source,
    pub design: String,
    pub unit: Option<String>,
    /// How Model Finder's closing check read. Of a stored model it is said and stops nothing.
    pub closing: Option<Verdict>,
    pub highest_db: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RunReport {
    pub run_uid: String,
    pub folder: String,
    /// The highest mode the run used.
    pub started: Start,
    /// The model it ended on, when it stored one.
    pub child_model: Option<String>,
    /// The analysis service's sealed verdicts, one for each recipe of the test in order.
    pub verdicts: Vec<Value>,
}

/// What carries the steps out: the control service, or a script in a test.
pub trait Station {
    fn carry_out(&mut self, act: &Act) -> Outcome;
    /// The time, Unix seconds.
    fn now(&self) -> f64;
}

/// Carry a series on with `station` until it needs a person or is over; what it needs.
pub fn drive(runner: &mut Runner, station: &mut dyn Station) -> Result<Next, Refused> {
    loop {
        match runner.begin() {
            Next::Act(act) => {
                let outcome = station.carry_out(&act);
                runner.answer(outcome, station.now())?;
            }
            next => return Ok(next),
        }
    }
}

/// What the caller does now.
#[derive(Debug, Clone, PartialEq)]
pub enum Next {
    Act(Box<Act>),
    /// A person signs: `digest` names what `shown` shows.
    Sign {
        phase: Phase,
        digest: String,
        shown: Value,
    },
    /// Signed and not started.
    Start,
    /// A person releases the stop.
    Stopped(Box<Stop>),
    Completed,
    Ended,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    Unsigned,
    Ready,
    Running,
    WaitingForSignature,
    Stopped,
    Completed,
    Ended,
}

impl State {
    pub fn name(self) -> &'static str {
        match self {
            State::Unsigned => "unsigned",
            State::Ready => "ready",
            State::Running => "running",
            State::WaitingForSignature => "waiting_for_signature",
            State::Stopped => "stopped",
            State::Completed => "completed",
            State::Ended => "ended",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "step", content = "test", rename_all = "snake_case")]
pub enum Step {
    Model,
    Tailor(usize),
    Sign,
    CheckBefore(usize),
    Run(usize),
    CheckAfter(usize),
}

impl Step {
    pub fn kind(self) -> &'static str {
        match self {
            Step::Model => "model",
            Step::Tailor(_) => "tailor",
            Step::Sign => "sign",
            Step::CheckBefore(_) => "check_before",
            Step::Run(_) => "run",
            Step::CheckAfter(_) => "check_after",
        }
    }

    pub fn test(self) -> Option<usize> {
        match self {
            Step::Model | Step::Sign => None,
            Step::Tailor(i) | Step::CheckBefore(i) | Step::Run(i) | Step::CheckAfter(i) => Some(i),
        }
    }

    /// Who acts, as the Series board says it.
    fn by(self) -> &'static str {
        match self {
            Step::Sign => "person",
            Step::Model | Step::CheckBefore(_) | Step::Run(_) => "run",
            Step::Tailor(_) => "rule",
            Step::CheckAfter(_) => "code",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Mark {
    Pending,
    Done,
    LeftOut,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
struct Place {
    at: Step,
    done: Mark,
    /// What it came to, in words.
    detail: String,
}

/// A stop, as a person is shown it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Stop {
    pub rule: Rule,
    /// The step's place, from 0.
    pub step: usize,
    pub test: Option<String>,
    pub why: Vec<String>,
    /// What the step answered.
    pub saw: Value,
    pub choices: Vec<Choice>,
    /// Who asked for the stop that ended the step, if somebody did.
    #[serde(default)]
    pub asked_by: Option<Actor>,
    /// What agents propose, one of each agent: none of it is a release.
    #[serde(default)]
    pub proposals: Vec<Proposal>,
}

/// An agent's proposal at a stop.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Proposal {
    /// Its entry in the record.
    pub seq: u64,
    pub by: String,
    pub at_unix: f64,
    pub choice: Choice,
    pub reason: String,
}

/// One entry of the record.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Decision {
    /// From 1.
    pub seq: u64,
    pub at_unix: f64,
    /// The step's place, from 0; none for the series as a whole.
    pub step: Option<usize>,
    pub kind: Option<String>,
    pub test: Option<String>,
    /// A rule's name, or `signed_series`, `signed_setups`, `started`, `stop_asked`,
    /// `release_given`, `release_not_done`, `released`, `table_changed`, `declared_untouched`, `proposed`, `put_aside`, `declined`, `put_down`,
    /// `series_completed`, `series_ended`.
    pub rule: String,
    pub by: Actor,
    /// The seat a person who signed or released held, as the station names it.
    #[serde(default)]
    pub seat: Option<String>,
    pub saw: Value,
    pub did: String,
    pub reason: Option<String>,
}

/// What a stop asked for came to.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StopAnswer {
    /// The series is stopped.
    Stopped,
    /// A step is under way: the caller stops it by the module's own stop, and the series
    /// stops with its outcome.
    AfterThisStep,
    /// Nothing was running.
    NotRunning,
}

/// How far a step has got: a tailoring has its revision and waits for the prediction; a
/// check before a test has read the revision.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Part {
    #[default]
    First,
    Predicting(Box<Tailored>),
    Checking,
}

/// Everything the runner remembers beside the series itself.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Memory {
    signatures: Vec<Signature>,
    started: bool,
    ended: bool,
    completed: bool,
    steps: Vec<Place>,
    model: Option<ModelReport>,
    /// By test.
    kept: Vec<Option<Kept>>,
    part: Part,
    /// The burst of this check has been repeated.
    burst_repeated: bool,
    /// The last ledger entry judged, by its place in the model's ledger.
    last_entry: u64,
    /// The next test starts in Step.
    step_next: bool,
    /// The start mode of the test whose check before has passed.
    start: Option<Start>,
    /// That the setup is as the model was measured on it. The next signature or release
    /// gives it again or drops it: whoever was at the article may have touched it.
    untouched: Option<Word>,
    /// The step a person or a caller was given and has not answered.
    under_way: bool,
    stop_asked: Option<Actor>,
    stop: Option<Stop>,
    decisions: Vec<Decision>,
    /// How each test's last run ended, by test.
    #[serde(default)]
    ends: Vec<TestEnd>,
    /// What the check before each test's run read, by test.
    #[serde(default)]
    before: Vec<Option<Read>>,
    /// What the last check read.
    #[serde(default)]
    last_read: Option<Read>,
    /// What a protection of the article ended last beside a test, until a check is read.
    #[serde(default)]
    tripped: Option<String>,
    /// The channel table, as far as the signatures cover it ([`super::table`]).
    #[serde(default)]
    table: Value,
}

/// A check's reading, as far as a later one is compared with it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
struct Read {
    verdict: Verdict,
    value: Option<f64>,
}

/// A series being run.
#[derive(Debug, Clone, PartialEq)]
pub struct Runner {
    given: Given,
    m: Memory,
}

/// What an outcome does.
enum Does {
    /// The step is done.
    Goes(Rule, String),
    /// The step goes on to its next part.
    Part(Rule, String, Part),
    /// The same as `Part`, and not a decision of its own.
    Quietly(Part),
    /// The check's burst is played once more.
    Repeats(Rule),
    Stops(Rule, Vec<String>),
}

fn stops(rule: Rule, why: impl Into<String>) -> Does {
    Does::Stops(rule, vec![why.into()])
}

/// Why a finished run stops the series, each reason a sentence, and what the person does next.
fn to_person(rule: Rule, why: Vec<String>) -> Vec<String> {
    let mut said: Vec<String> = why
        .iter()
        .map(|w| {
            let w = w.trim().trim_end_matches('.');
            // A recipe keeps its name as it is written.
            match w.strip_prefix("the ") {
                Some(rest) => format!("The {rest}."),
                None => format!("{w}."),
            }
        })
        .collect();
    let choices: Vec<&str> = rule.choices().iter().map(|c| c.title()).collect();
    said.push(format!(
        "Read the run's report, then choose: {}.",
        choices.join(", ")
    ));
    said
}

impl Runner {
    /// A series, unsigned.
    pub fn new(raw: &Value) -> Result<Runner, Vec<Problem>> {
        let given = Given::read(raw)?;
        let n = given.tests.len();
        let mut steps = vec![Step::Model];
        steps.extend((0..n).map(Step::Tailor));
        steps.push(Step::Sign);
        steps
            .extend((0..n).flat_map(|i| [Step::CheckBefore(i), Step::Run(i), Step::CheckAfter(i)]));
        let steps = steps
            .into_iter()
            .map(|at| Place {
                at,
                done: Mark::Pending,
                detail: String::new(),
            })
            .collect();
        Ok(Runner {
            m: Memory {
                signatures: Vec::new(),
                started: false,
                ended: false,
                completed: false,
                steps,
                model: None,
                kept: vec![None; n],
                part: Part::First,
                burst_repeated: false,
                last_entry: 0,
                step_next: false,
                start: None,
                untouched: None,
                under_way: false,
                stop_asked: None,
                stop: None,
                decisions: Vec::new(),
                ends: vec![TestEnd::default(); n],
                before: vec![None; n],
                last_read: None,
                tripped: None,
                table: Value::Null,
            },
            given,
        })
    }

    pub fn given(&self) -> &Given {
        &self.given
    }

    pub fn decisions(&self) -> &[Decision] {
        &self.m.decisions
    }

    pub fn stopped(&self) -> Option<&Stop> {
        self.m.stop.as_ref()
    }

    pub fn signatures(&self) -> &[Signature] {
        &self.m.signatures
    }

    /// The revision kept of test `i`.
    pub fn kept(&self, i: usize) -> Option<&Kept> {
        self.m.kept.get(i)?.as_ref()
    }

    /// How test `i` ended: left out, or as its last run did.
    pub fn end_of(&self, i: usize) -> TestEnd {
        if self.m.steps[self.at(Step::Run(i))].done == Mark::LeftOut {
            TestEnd::LeftOut
        } else {
            self.m.ends.get(i).copied().unwrap_or_default()
        }
    }

    fn ends(&self) -> Vec<TestEnd> {
        (0..self.given.tests.len())
            .map(|i| self.end_of(i))
            .collect()
    }

    /// What the series came to, in words; none while it goes on.
    pub fn outcome(&self) -> Option<String> {
        match self.state() {
            State::Completed | State::Ended => {}
            _ => return None,
        }
        let declined = self.m.decisions.iter().rfind(|d| d.rule == "declined");
        if let Some(d) = declined.filter(|_| !self.m.started) {
            return Some(format!(
                "Ended: {} did not sign the series. Nothing was driven.",
                d.by.name()
            ));
        }
        let read = self.m.last_read.as_ref().map(|r| r.verdict);
        let article = read
            .filter(|v| matches!(v, Verdict::Drifted | Verdict::Changed))
            .map(words);
        let mut said = ending::sentence(&self.ends(), self.m.completed, article);
        if let Some(what) = &self.m.tripped {
            said += &format!(" A protection of the article ended {what}.");
        }
        Some(said)
    }

    pub fn model_report(&self) -> Option<&ModelReport> {
        self.m.model.as_ref()
    }

    /// The channel table the signatures cover.
    pub fn table(&self) -> &Value {
        &self.m.table
    }

    /// The channel table as it is now. When it is not the one that was signed, no signature
    /// stands from here on, also when it is put back: a person reads the series and signs it
    /// again before anything more is driven. `true` when it was changed. A step under way keeps
    /// the table it was given with.
    pub fn set_table(&mut self, table: Value, at_unix: f64) -> bool {
        if self.m.under_way || self.m.ended || self.m.completed || self.m.table == table {
            return false;
        }
        let was = std::mem::replace(&mut self.m.table, table);
        if self.m.signatures.iter().all(|s| s.void) {
            return true;
        }
        for s in &mut self.m.signatures {
            s.void = true;
        }
        self.m.untouched = None;
        let changes = super::table::changes(&was, &self.m.table);
        let words = format!(
            "The channel table is not as it was signed: {}. The signatures no longer stand, and \
             nothing more is driven until the series is read and signed again.",
            changes.join("; ")
        );
        self.record(
            at_unix,
            self.m.stop.as_ref().map(|s| s.step),
            "table_changed",
            Actor::Rules,
            json!({"was": was, "now": self.m.table}),
            words.clone(),
            None,
        );
        if let Some(stop) = &mut self.m.stop {
            stop.why.push(words);
        }
        let sign = self.at(Step::Sign);
        if self.m.steps[sign].done == Mark::Done {
            let left = self.tests_to_run();
            if !left.is_empty() {
                self.m.steps[sign].done = Mark::Pending;
                self.m.steps[sign].detail = String::new();
            }
            // What becomes of a test that has run is for the release to say.
            let ran = self.m.stop.as_ref().map(|s| self.m.steps[s.step].at);
            for i in left.into_iter().filter(|i| ran != Some(Step::Run(*i))) {
                self.redo_check_before(i);
            }
        }
        true
    }

    /// Say something more at the stop, once.
    pub fn say_at_stop(&mut self, words: &str) {
        if let Some(stop) = &mut self.m.stop {
            if !stop.why.iter().any(|w| w == words) {
                stop.why.push(words.to_owned());
            }
        }
    }

    /// Who gave the first signature that stands.
    fn first_signer(&self) -> Option<&str> {
        let mut standing = self.m.signatures.iter().rev().filter(|s| !s.void);
        let first = standing.find(|s| s.phase == Phase::Series);
        first.map(|s| s.by.as_str())
    }

    /// That one person gave both signatures, in words; none while two did, or one is missing.
    pub fn same_person(&self) -> Option<String> {
        let first = self.first_signer()?;
        let mut second = self
            .m
            .signatures
            .iter()
            .filter(|s| s.phase == Phase::Setups && !s.void);
        let same = second
            .next_back()
            .filter(|s| signing::same_name(first, &s.by))?;
        Some(format!(
            "Both signatures are by the same person, {}.",
            same.by
        ))
    }

    // ---- where it is -----------------------------------------------------------------

    fn signed_series(&self) -> bool {
        self.m
            .signatures
            .iter()
            .any(|s| s.stands_for_series(&self.given, &self.m.table))
    }

    /// Whether the last second signature covers test `i` as it is kept.
    fn signed_setup(&self, i: usize) -> bool {
        let last = self
            .m
            .signatures
            .iter()
            .rev()
            .find(|s| s.phase == Phase::Setups);
        match (last, &self.m.model, &self.m.kept[i]) {
            (Some(s), Some(model), Some(kept)) => {
                s.covers_setup(&self.given, &self.m.table, &model.content_hash, i, kept)
            }
            _ => false,
        }
    }

    /// The tests whose run is still to come: neither done nor left out.
    fn tests_to_run(&self) -> Vec<usize> {
        (0..self.given.tests.len())
            .filter(|i| self.m.steps[self.at(Step::Run(*i))].done == Mark::Pending)
            .collect()
    }

    fn at(&self, step: Step) -> usize {
        self.m
            .steps
            .iter()
            .position(|p| p.at == step)
            .expect("every step of every test is made in Runner::new")
    }

    /// The first step not done.
    fn current(&self) -> Option<usize> {
        self.m.steps.iter().position(|p| p.done == Mark::Pending)
    }

    pub fn state(&self) -> State {
        if self.m.ended {
            State::Ended
        } else if self.m.completed {
            State::Completed
        } else if self.m.stop.is_some() {
            State::Stopped
        } else if !self.signed_series() {
            State::Unsigned
        } else if !self.m.started {
            State::Ready
        } else if self
            .current()
            .is_some_and(|i| self.m.steps[i].at == Step::Sign)
        {
            State::WaitingForSignature
        } else {
            State::Running
        }
    }

    // ---- what comes next -------------------------------------------------------------

    /// What the caller does now. An act given is under way until it is answered, and is
    /// given again, the same, to a caller that asks again.
    pub fn begin(&mut self) -> Next {
        // A test is reached only under a signature that covers it as it is kept, whatever
        // the memory says of the signing step.
        if !self.m.under_way && self.m.stop.is_none() {
            let sign = self.at(Step::Sign);
            let uncovered = self.tests_to_run().iter().any(|i| !self.signed_setup(*i));
            if uncovered && self.m.steps[sign].done == Mark::Done {
                self.m.steps[sign].done = Mark::Pending;
                for i in self.tests_to_run() {
                    self.redo_check_before(i);
                }
            }
        }
        match self.state() {
            State::Ended => Next::Ended,
            State::Completed => Next::Completed,
            State::Ready => Next::Start,
            State::Stopped => {
                Next::Stopped(Box::new(self.m.stop.clone().expect("the state is stopped")))
            }
            State::Unsigned | State::WaitingForSignature => match self.to_sign() {
                Ok((phase, digest, shown)) => Next::Sign {
                    phase,
                    digest,
                    shown,
                },
                // Each revision kept makes a sequence, so only a state edited on disk gets
                // here: nothing to sign, and nothing to run.
                Err(why) => {
                    let i = self.at(Step::Sign);
                    let last = self.m.decisions.last().map_or(0.0, |d| d.at_unix);
                    self.stop_at(i, Rule::StepFailed, vec![why], Value::Null, last);
                    self.begin()
                }
            },
            State::Running => {
                let act = self.act();
                self.m.under_way = true;
                Next::Act(Box::new(act))
            }
        }
    }

    /// What waits for a person's signature: its phase, its digest and what is shown. Only
    /// called while a signature is waited for.
    fn to_sign(&self) -> Result<(Phase, String, Value), String> {
        if !self.signed_series() {
            let covered = signing::series_covered(&self.given, &self.m.table);
            let mut shown = self.given.raw.clone();
            shown["channel_table"] = self.m.table.clone();
            return Ok((Phase::Series, signing::first_digest(&covered), shown));
        }
        let (digest, shown) = self.setups_to_sign()?;
        Ok((Phase::Setups, digest, shown))
    }

    /// The digest of what waits to be signed now.
    pub fn due(&self) -> Option<String> {
        match self.state() {
            State::Unsigned | State::WaitingForSignature => self.to_sign().ok().map(|s| s.1),
            _ => None,
        }
    }

    /// The tests a signature given now is about: all of them at the first, those still to run
    /// at the second.
    pub fn to_show(&self) -> Vec<usize> {
        let left = self.tests_to_run();
        if (self.signed_series() || self.m.started) && !left.is_empty() {
            left
        } else {
            (0..self.given.tests.len()).collect()
        }
    }

    /// The current step's act. Only called while running, so there is one.
    fn act(&self) -> Act {
        let step = self.m.steps[self.current().expect("a running series has a step")].at;
        let model = || {
            self.m
                .model
                .as_ref()
                .expect("the model step is done before any other")
                .content_hash
                .clone()
        };
        let kept = |i: usize| {
            &self.m.kept[i]
                .as_ref()
                .expect("a signed test has its revision")
                .tailored
        };
        let test = |i: usize| self.given.tests[i].name.clone();
        let module = |i: usize| self.given.tests[i].module.clone();
        match step {
            Step::Model => match &self.given.model {
                ModelFrom::Find {
                    setup,
                    ceiling_percent,
                } => Act::FindModel {
                    setup: setup.clone(),
                    ceiling_percent: *ceiling_percent,
                },
                ModelFrom::Stored { content_hash } => Act::TakeModel {
                    content_hash: content_hash.clone(),
                },
            },
            Step::Tailor(i) => match &self.m.part {
                Part::Predicting(t) => Act::Predict {
                    test: test(i),
                    module: module(i),
                    setup: t.setup.clone(),
                    model_hash: model(),
                    level: t.level,
                },
                _ => Act::Tailor {
                    test: test(i),
                    model_hash: model(),
                },
            },
            Step::Sign => unreachable!("a series at its signing step is not running"),
            Step::CheckBefore(i) if self.m.part == Part::First => {
                Act::ReadRevision { test: test(i) }
            }
            Step::CheckBefore(i) | Step::CheckAfter(i) => Act::Check {
                test: test(i),
                when: if matches!(step, Step::CheckBefore(_)) {
                    When::Before
                } else {
                    When::After
                },
                module: module(i),
                setup: kept(i).setup.clone(),
                model_hash: model(),
                level: kept(i).level,
                most: self.most(
                    i,
                    if self.m.step_next {
                        Start::Step
                    } else {
                        Start::AtLevel
                    },
                ),
                untouched: self.m.untouched.clone(),
            },
            Step::Run(i) => {
                let t = kept(i);
                Act::RunTest {
                    test: test(i),
                    module: module(i),
                    setup: t.setup.clone(),
                    setup_digest: crate::approvals::digest(&self.given.tests[i].module, &t.setup),
                    model_hash: model(),
                    level: t.level,
                    start: self.start_allowed(i),
                }
            }
        }
    }

    /// The mode test `i` starts in: the lowest anything allows.
    fn start_allowed(&self, i: usize) -> Start {
        self.most(i, self.m.start.unwrap_or_default())
    }

    /// The lowest of `checked`, what was signed, and Step unless the model is of this very
    /// unit and a person says nobody has touched it since.
    fn most(&self, i: usize, checked: Start) -> Start {
        let own_unit = self
            .m
            .model
            .as_ref()
            .is_some_and(|m| m.unit.as_deref() == Some(self.given.unit.as_str()));
        let most = self.given.tests[i].start_mode.min(checked);
        if own_unit && self.m.untouched.is_some() {
            most
        } else {
            most.min(Start::Step)
        }
    }

    // ---- outcomes --------------------------------------------------------------------

    /// Take a step's outcome at `at_unix`. An outcome that does not answer the act given
    /// is refused and changes nothing.
    pub fn answer(&mut self, mut outcome: Outcome, at_unix: f64) -> Result<(), Refused> {
        if !self.m.under_way {
            return Err(Refused::new("not_running", "No step is under way."));
        }
        let at = self.current().expect("a step is under way");
        let step = self.m.steps[at].at;
        if let (Outcome::Tailored { revision }, Step::Tailor(i) | Step::CheckBefore(i)) =
            (&mut outcome, step)
        {
            revision.setup = self.given.tests[i].as_run(revision.setup.take());
        }
        let mut saw = serde_json::to_value(&outcome).unwrap_or(Value::Null);
        if let Outcome::Checked { entry, shown, .. } = &outcome {
            saw["decided"] = decided(entry, shown);
        }
        let how = match &outcome {
            Outcome::Ended { how, .. } | Outcome::CheckEnded { how, .. } => Some(how.clone()),
            Outcome::Failed { .. } => None,
            _ => Some(String::new()),
        };
        // A stop asked for beside what ended a run did not end it.
        let by_itself = how
            .as_deref()
            .is_some_and(|h| !h.is_empty() && !ending::by_request(h));
        // A check whose burst a limit ended is read too, and its entry says so.
        let limit = |f: &Finding| f.pattern == Pattern::LimitReached;
        let limited = matches!(&outcome,
            Outcome::Checked { entry, .. } if entry.sorting.iter().any(limit));
        let tripped = how.as_deref() == Some(ending::PROTECTION) || limited;
        if tripped && !matches!(step, Step::Run(_)) {
            self.m.tripped = Some(match step.test() {
                Some(i) => format!("the last check of {}", self.given.tests[i].name),
                None => "the measuring of its model".to_owned(),
            });
        } else if matches!(outcome, Outcome::Checked { .. }) {
            self.m.tripped = None;
        }
        let asked_by = self.m.stop_asked.clone();
        let mut does = self.judge(step, outcome)?;
        self.m.under_way = false;
        if let Step::Run(i) = step {
            let rule = match &does {
                Does::Goes(r, _) | Does::Part(r, ..) | Does::Repeats(r) | Does::Stops(r, _) => {
                    Some(*r)
                }
                Does::Quietly(_) => None,
            };
            let judged = !self.given.tests[i].recipes.is_empty();
            self.m.ends[i] = TestEnd::of(rule, how.as_deref(), judged, asked_by.as_ref());
        }
        // A step that ended because somebody asked says who, whoever's call stopped it. One that
        // stops for what it found says that first.
        let caused = !by_itself
            && matches!(
                does,
                Does::Stops(
                    Rule::RunEnded | Rule::StepFailed | Rule::BeforeFailed | Rule::ModelEnded,
                    _
                )
            );
        if let (Some(by), Does::Stops(_, why)) = (&asked_by, &mut does) {
            if caused {
                why.insert(0, asked_words(by));
            } else {
                why.push(format!("{} had also asked for a stop.", by.name()));
            }
        }
        let asked = asked_by.filter(|_| caused);
        match does {
            Does::Quietly(part) => self.m.part = part,
            Does::Part(rule, did, part) => {
                self.record(at_unix, Some(at), rule.name(), Actor::Rules, saw, did, None);
                self.m.part = part;
            }
            Does::Repeats(rule) => {
                self.m.burst_repeated = true;
                let did = "has the check repeated once".to_owned();
                self.record(at_unix, Some(at), rule.name(), Actor::Rules, saw, did, None);
            }
            Does::Goes(rule, did) => {
                self.record(
                    at_unix,
                    Some(at),
                    rule.name(),
                    Actor::Rules,
                    saw,
                    did.clone(),
                    None,
                );
                self.finish(at, did);
                self.complete_if_done(at_unix);
            }
            Does::Stops(rule, why) => {
                self.stop_at(at, rule, why, saw, at_unix);
                if let Some(stop) = &mut self.m.stop {
                    stop.asked_by = asked;
                }
            }
        }
        if let Some(by) = self.m.stop_asked.take() {
            if self.m.stop.is_none() && !self.m.completed && !self.m.ended {
                self.stop_for(&by, at_unix);
            }
        }
        Ok(())
    }

    fn judge(&mut self, step: Step, outcome: Outcome) -> Result<Does, Refused> {
        let wrong = || {
            Err(Refused::new(
                "wrong_outcome",
                format!(
                    "That is not an outcome of the step under way ({}).",
                    step.kind()
                ),
            ))
        };
        Ok(match (step, outcome) {
            // A run that could not be followed to its end may have driven the article.
            (Step::Run(_), Outcome::Failed { why }) => {
                stops(Rule::RunEnded, format!("The run's end is not known: {why}"))
            }
            // The test has not begun, so it can be left out.
            (Step::CheckBefore(_), Outcome::Failed { why }) => stops(Rule::BeforeFailed, why),
            (Step::CheckBefore(_), Outcome::CheckEnded { how, why }) => {
                stops(Rule::BeforeFailed, check_ended_words(&how, &why))
            }
            (Step::CheckAfter(_), Outcome::CheckEnded { how, why }) => {
                stops(Rule::StepFailed, check_ended_words(&how, &why))
            }
            (_, Outcome::Failed { why }) => stops(Rule::StepFailed, why),
            (_, Outcome::Unattended { why }) => stops(Rule::SeatLost, why),
            (Step::Model, Outcome::Model(m)) => self.judge_model(m),
            (Step::Model, Outcome::Abrupt { why }) => stops(Rule::ModelAbrupt, why),
            (Step::Model, Outcome::Ended { how, why, .. }) => stops(
                Rule::ModelEnded,
                format!("Model Finder {}. {why}", ending::how_words(&how)),
            ),
            (Step::Tailor(_), Outcome::NoRevision { why }) if self.m.part == Part::First => {
                stops(Rule::NotTailored, why)
            }
            (Step::Tailor(i), Outcome::Tailored { revision }) if self.m.part == Part::First => {
                let wrong = tailored::judge_names(&self.given.tests[i], self.model(), &revision);
                if wrong.is_empty() {
                    Does::Quietly(Part::Predicting(Box::new(revision)))
                } else {
                    Does::Stops(Rule::TailoredRefused, wrong)
                }
            }
            (Step::Tailor(i), Outcome::Predicted { prediction }) => {
                let Part::Predicting(t) = &self.m.part else {
                    return wrong();
                };
                let t = (**t).clone();
                let test = &self.given.tests[i];
                let mut j = tailored::judge(&self.given, test, self.model(), &t, &prediction);
                if let Err(why) = signing::sequence_of(&self.given, &[(i, &t.setup)]) {
                    j.refused.push(why);
                }
                let n = t.changes.len();
                let changes = if n == 1 { "change" } else { "changes" };
                let words = format!("keeps {} with {n} {changes}", t.revision);
                if !j.refused.is_empty() {
                    Does::Stops(
                        Rule::TailoredRefused,
                        j.refused.into_iter().chain(j.person).collect(),
                    )
                } else {
                    self.m.kept[i] = Some(Kept {
                        tailored: t,
                        accepted_by: None,
                        outside: j.person.clone(),
                    });
                    if j.person.is_empty() {
                        Does::Goes(Rule::TailoredInside, words)
                    } else {
                        Does::Stops(Rule::TailoredForPerson, j.person)
                    }
                }
            }
            (Step::CheckBefore(_), Outcome::NoRevision { why }) if self.m.part == Part::First => {
                stops(
                    Rule::RevisionChanged,
                    format!("The revision cannot be read: {why}"),
                )
            }
            (Step::CheckBefore(i), Outcome::Tailored { revision })
                if self.m.part == Part::First =>
            {
                let signed = self.m.kept[i].as_ref().map(|k| &k.tailored);
                if signed == Some(&revision) && self.signed_setup(i) {
                    Does::Part(
                        Rule::RevisionAsSigned,
                        format!("{} is as signed; checks the article", revision.revision),
                        Part::Checking,
                    )
                } else {
                    let was = signed.map_or("none", |s| s.revision.as_str());
                    let why = if was == revision.revision {
                        format!(
                            "The revision read now has the name of the one signed ({was}), and \
                             what it holds is not what was signed."
                        )
                    } else {
                        format!(
                            "The revision read now ({}) is not the one signed ({was}).",
                            revision.revision
                        )
                    };
                    stops(Rule::RevisionChanged, why)
                }
            }
            (
                Step::CheckBefore(i),
                Outcome::Checked {
                    model_hash,
                    entry,
                    shown,
                },
            ) if self.m.part == Part::Checking => {
                self.judge_check(i, When::Before, &model_hash, &entry, &shown)
            }
            (
                Step::CheckAfter(i),
                Outcome::Checked {
                    model_hash,
                    entry,
                    shown,
                },
            ) => self.judge_check(i, When::After, &model_hash, &entry, &shown),
            (Step::Run(i), Outcome::Completed(r)) => self.judge_run(i, &r),
            (Step::Run(_), Outcome::NotStarted { why }) => stops(Rule::RunNotStarted, why),
            (Step::Run(_), Outcome::Held { why, folder }) => stops(
                Rule::RunHeld,
                format!(
                    "{why} The run is held: finish it or stop it before releasing the series.{}",
                    record_words(folder.as_deref())
                ),
            ),
            (
                Step::Run(_),
                Outcome::Ended {
                    how,
                    why,
                    folder,
                    reached,
                },
            ) => {
                let mut said = vec![format!(
                    "The run {}. {why}{}",
                    ending::how_words(&how),
                    record_words(folder.as_deref())
                )];
                said.extend(reached.iter().map(Reached::words));
                Does::Stops(Rule::RunEnded, said)
            }
            _ => return wrong(),
        })
    }

    /// The model's hash, once there is one.
    fn model(&self) -> &str {
        self.m
            .model
            .as_ref()
            .map_or("", |m| m.content_hash.as_str())
    }

    /// The hash of the model the series uses, once it has one.
    pub fn model_hash(&self) -> Option<&str> {
        self.m.model.as_ref().map(|m| m.content_hash.as_str())
    }

    fn judge_model(&mut self, m: ModelReport) -> Does {
        let stored = matches!(self.given.model, ModelFrom::Stored { .. });
        let why = self.given.not_the_model(&m);
        if !why.is_empty() {
            return Does::Stops(Rule::ModelNotTheOne, why);
        }
        let own = m.unit.as_deref() == Some(self.given.unit.as_str());
        let closing = (!stored && m.closing != Some(Verdict::Current)).then_some(m.closing);
        let hash = m.content_hash.clone();
        let read = match m.closing {
            Some(v) if stored && v != Verdict::Current => {
                format!(", whose own closing check read {}", words(v))
            }
            _ => String::new(),
        };
        self.m.model = Some(m);
        self.m.last_entry = 0;
        match closing {
            Some(None) => stops(Rule::ModelClosing, "Model Finder made no closing check."),
            Some(Some(v)) => stops(
                Rule::ModelClosing,
                format!("Model Finder's closing check read {}.", words(v)),
            ),
            None if own => Does::Goes(Rule::ModelCurrent, format!("uses model {hash}{read}")),
            None => Does::Goes(
                Rule::ModelOtherUnit,
                format!(
                    "uses model {hash} of another unit{read}; every test climbs its own start-up levels"
                ),
            ),
        }
    }

    fn judge_check(
        &mut self,
        i: usize,
        when: When,
        model_hash: &str,
        e: &Entry,
        shown: &Value,
    ) -> Does {
        let before = when == When::Before;
        let pick = |b: Rule, a: Rule| if before { b } else { a };
        // A module plays its check after a run once. One more is a check of its own, before
        // no test, which the ledger calls a check before one.
        let kind = e.kind == CheckKind::BeforeTest || (!before && e.kind == CheckKind::AfterTest);
        let other_unit = e
            .checked
            .unit_serial
            .as_ref()
            .is_some_and(|u| *u != self.given.unit);
        if model_hash != self.model()
            || !kind
            || e.source != Source::Sim
            || other_unit
            || e.seq <= self.m.last_entry
        {
            return stops(
                pick(Rule::BeforeNotThis, Rule::AfterNotThis),
                "The entry is not a new check of this unit, at this point, against this model.",
            );
        }
        self.m.last_entry = e.seq;
        let alarms = e.judgment().alarms();
        let held = e.action.kind == ActionKind::StoppedForPerson;
        let read = Read {
            verdict: e.verdict,
            value: e.reading.as_ref().map(worst),
        };
        let earlier = if before {
            self.m.before[i].replace(read.clone())
        } else {
            self.m.before[i].clone()
        };
        self.m.last_read = Some(read);
        let said = format!(
            "The check read {}{}.",
            words(e.verdict),
            reading_words(e, shown)
        );
        match e.verdict {
            Verdict::Changed if !before => {
                let (during, how) = during(earlier.as_ref(), e);
                let rule = if during {
                    Rule::AfterChangedDuring
                } else {
                    Rule::AfterChanged
                };
                Does::Stops(rule, vec![said, how])
            }
            Verdict::NotJudgedBurst if !self.m.burst_repeated => {
                Does::Repeats(pick(Rule::BeforeBurstAgain, Rule::AfterBurstAgain))
            }
            Verdict::NotJudgedBurst => Does::Stops(
                pick(Rule::BeforeBurst, Rule::AfterBurst),
                std::iter::once(said).chain(module_words(shown)).collect(),
            ),
            Verdict::NotJudgedSetup => Does::Stops(
                pick(Rule::BeforeSetupFault, Rule::AfterSetupFault),
                std::iter::once(said).chain(module_words(shown)).collect(),
            ),
            Verdict::Changed => stops(Rule::BeforeChanged, said),
            // The module holds a run for more than this check's alarms, such as an earlier hold
            // that nobody answered. The run cannot go on until a person does.
            _ if alarms.any() || (before && held) => Does::Stops(
                pick(Rule::BeforeAlarm, Rule::AfterAlarm),
                std::iter::once(said)
                    .chain(alarm_words(alarms))
                    .chain(module_words(shown).filter(|_| held))
                    .collect(),
            ),
            Verdict::Drifted if self.given.on_drifted == OnFinding::Person => {
                stops(pick(Rule::BeforeDrifted, Rule::AfterDrifted), said)
            }
            Verdict::ComparedOnly
                if self.given.on_compared == OnFinding::Person
                    || !matches!(e.setup, SetupState::Remounted | SetupState::OtherUnit) =>
            {
                Does::Stops(
                    pick(Rule::BeforeCompared, Rule::AfterCompared),
                    std::iter::once(said)
                        .chain(compared_words(e, shown))
                        .collect(),
                )
            }
            v => {
                let rule = match v {
                    Verdict::Current => pick(Rule::BeforeCurrent, Rule::AfterCurrent),
                    Verdict::Drifted => pick(Rule::BeforeDriftedStep, Rule::AfterDriftedStep),
                    _ => pick(Rule::BeforeComparedStep, Rule::AfterComparedStep),
                };
                let to_step = v != Verdict::Current;
                if before {
                    self.checked(to_step);
                    Does::Goes(
                        rule,
                        format!("{said} {}", self.start_allowed(i).starts_words()),
                    )
                } else {
                    self.m.step_next = to_step;
                    Does::Goes(
                        rule,
                        if to_step {
                            format!("{said} The next test starts from the model")
                        } else {
                            said
                        },
                    )
                }
            }
        }
    }

    /// A check before a test let it go on, in Step or as high as the test may.
    fn checked(&mut self, to_step: bool) {
        let step = std::mem::take(&mut self.m.step_next) || to_step;
        self.m.start = Some(if step { Start::Step } else { Start::AtLevel });
    }

    fn judge_run(&self, i: usize, r: &RunReport) -> Does {
        let given = self.start_allowed(i);
        if r.started > given {
            return stops(
                Rule::RunAbove,
                format!(
                    "The run started \"{}\", and it was allowed \"{}\".",
                    r.started.title(),
                    given.title()
                ),
            );
        }
        let recipes = &self.given.tests[i].recipes;
        let mut passed = Vec::new();
        let mut failed = Vec::new();
        let mut open = Vec::new();
        for (n, recipe) in recipes.iter().enumerate() {
            match r.verdicts.get(n) {
                None => open.push(format!("{} gave no verdict", recipe.name)),
                Some(v) if v["not_judged"].is_string() => open.push(format!(
                    "{}: {}",
                    recipe.name,
                    v["not_judged"].as_str().unwrap_or("?")
                )),
                Some(v) => match crate::sequence::judge_recipe_verdict(&recipe.step(), v) {
                    Ok(words) => passed.push(words),
                    Err(words) if v["verdict"] == "not_judged" => open.push(words),
                    Err(words) => failed.push(words),
                },
            }
        }
        // The service's own rule is known to a person by what it asks, not by its recipe's name.
        for words in passed.iter_mut().chain(&mut failed).chain(&mut open) {
            *words = words.replace(crate::judgment::RECIPE, "the pass conditions");
        }
        if !failed.is_empty() {
            failed.extend(open);
            return Does::Stops(Rule::RunRecipe, to_person(Rule::RunRecipe, failed));
        }
        if !open.is_empty() {
            return Does::Stops(Rule::RunNotJudged, to_person(Rule::RunNotJudged, open));
        }
        let judged = if passed.is_empty() {
            "no rule judges it".to_owned()
        } else {
            passed.join("; ")
        };
        Does::Goes(
            Rule::RunCompleted,
            format!("The run completed; {judged}. Checks the article again"),
        )
    }

    // ---- moving on -------------------------------------------------------------------

    fn finish(&mut self, at: usize, detail: String) {
        self.m.steps[at].done = Mark::Done;
        self.m.steps[at].detail = detail;
        self.fresh_part();
    }

    fn fresh_part(&mut self) {
        self.m.part = Part::First;
        self.m.burst_repeated = false;
    }

    fn redo(&mut self, step: Step) {
        let at = self.at(step);
        self.m.steps[at].done = Mark::Pending;
        self.m.steps[at].detail = String::new();
        if let Step::Run(i) = step {
            self.m.ends[i] = TestEnd::default();
        }
        self.fresh_part();
    }

    /// Test `i` starts over from the check before it, so none runs on an old check. What
    /// held its last check to Step is kept for the next.
    fn redo_check_before(&mut self, i: usize) {
        let at = self.at(Step::CheckBefore(i));
        if self.m.steps[at].done == Mark::Done {
            if self.m.start == Some(Start::Step) {
                self.m.step_next = true;
            }
            self.redo(Step::CheckBefore(i));
        }
    }

    fn complete_if_done(&mut self, at_unix: f64) {
        // With no test left to run there is nothing to sign.
        let sign = self.at(Step::Sign);
        if self.m.steps[sign].done == Mark::Pending && self.tests_to_run().is_empty() {
            self.m.steps[sign].done = Mark::LeftOut;
        }
        if self.current().is_none() && !self.m.completed && !self.m.ended {
            // Completed is what every test did, and nothing a person said of it.
            if self.ends().iter().all(|e| *e == TestEnd::Completed) {
                self.m.completed = true;
            } else {
                self.m.ended = true;
            }
            self.record_end(at_unix);
        }
    }

    /// The last entry: what the series came to, test by test.
    fn record_end(&mut self, at_unix: f64) {
        let rule = if self.m.completed {
            "series_completed"
        } else {
            "series_ended"
        };
        let saw = json!({"tests": self.tests_shown()});
        let did = self.outcome().unwrap_or_default();
        self.record(at_unix, None, rule, Actor::Rules, saw, did, None);
    }

    /// Each test with how it ended.
    fn tests_shown(&self) -> Value {
        self.given
            .tests
            .iter()
            .zip(self.ends())
            .map(|(t, e)| json!({"test": t.name, "end": e, "words": e.words()}))
            .collect()
    }

    fn stop_at(&mut self, at: usize, rule: Rule, why: Vec<String>, saw: Value, at_unix: f64) {
        let did = format!("Stops for a person. {}", why.join(" "));
        self.record(
            at_unix,
            Some(at),
            rule.name(),
            Actor::Rules,
            saw.clone(),
            did.clone(),
            None,
        );
        self.m.steps[at].detail = did;
        self.m.stop = Some(Stop {
            rule,
            step: at,
            test: self.m.steps[at]
                .at
                .test()
                .map(|i| self.given.tests[i].name.clone()),
            why,
            saw,
            choices: rule.choices().to_vec(),
            asked_by: None,
            proposals: Vec::new(),
        });
    }

    fn stop_for(&mut self, by: &Actor, at_unix: f64) {
        self.stop_between(asked_words(by), at_unix);
        if let Some(stop) = &mut self.m.stop {
            stop.asked_by = Some(by.clone());
        }
    }

    fn stop_between(&mut self, why: String, at_unix: f64) {
        let at = self.current().unwrap_or(0);
        // Whatever the step had done is done again, and a check before is not relied on.
        self.fresh_part();
        self.stop_at(at, Rule::PersonStopped, vec![why], Value::Null, at_unix);
    }

    #[allow(clippy::too_many_arguments)]
    fn record(
        &mut self,
        at_unix: f64,
        step: Option<usize>,
        rule: &str,
        by: Actor,
        saw: Value,
        did: String,
        reason: Option<String>,
    ) {
        let at = step.map(|i| self.m.steps[i].at);
        self.m.decisions.push(Decision {
            seq: self.m.decisions.len() as u64 + 1,
            at_unix,
            step,
            kind: at.map(|s| s.kind().to_owned()),
            test: at
                .and_then(Step::test)
                .map(|i| self.given.tests[i].name.clone()),
            rule: rule.to_owned(),
            by,
            seat: None,
            saw,
            did,
            reason,
        });
    }

    /// Name the seat of the person who made the last entry.
    fn seat_of_last(&mut self, seat: &Option<String>) {
        if let Some(d) = self.m.decisions.last_mut() {
            d.seat.clone_from(seat);
        }
    }

    // ---- people ----------------------------------------------------------------------

    /// What the second signature covers now, by digest, and what the person is shown.
    fn setups_to_sign(&self) -> Result<(String, Value), String> {
        let (digest, _) = self.setups_covered()?;
        let tests: Vec<Value> = self
            .tests_to_run()
            .into_iter()
            .filter_map(|i| {
                let kept = self.m.kept[i].as_ref()?;
                let mut v = signing::setup_entry(&self.given, i, kept);
                v["changes"] = json!(kept.tailored.changes);
                v["outside"] = json!(kept.outside);
                v["accepted_by"] = json!(kept.accepted_by);
                Some(v)
            })
            .collect();
        Ok((
            digest,
            json!({"model": self.model(), "channel_table": self.m.table, "tests": tests}),
        ))
    }

    fn setups_covered(&self) -> Result<(String, Value), String> {
        let kept: Vec<(usize, &Kept)> = self
            .tests_to_run()
            .into_iter()
            .map(|i| self.m.kept[i].as_ref().map(|k| (i, k)))
            .collect::<Option<_>>()
            .ok_or("A test has no tailored revision.")?;
        let covered = signing::setups_covered(&self.given, &self.m.table, self.model(), &kept)?;
        Ok((signing::setups_digest(&covered), covered))
    }

    /// A person's signature on `digest`, which must be what is to be signed now.
    pub fn sign(
        &mut self,
        by: impl Into<Signer>,
        digest: &str,
        at_unix: f64,
    ) -> Result<(), Refused> {
        self.sign_shown(by, digest, Value::Null, at_unix)
    }

    /// [`Runner::sign`], keeping what the person was shown of it in words (`sheet`).
    pub fn sign_shown(
        &mut self,
        by: impl Into<Signer>,
        digest: &str,
        mut sheet: Value,
        at_unix: f64,
    ) -> Result<(), Refused> {
        // The terms were shown beside the sheet; a report reads both from here.
        if let Some(o) = sheet.as_object_mut() {
            o.insert("terms".to_owned(), json!(self.given.terms()));
        }
        let Signer { who: by, seat } = by.into();
        let person = by.person("Signing a series")?.trim().to_owned();
        let (phase, wanted, covered) = match self.state() {
            State::Unsigned => {
                let covered = signing::series_covered(&self.given, &self.m.table);
                (Phase::Series, signing::first_digest(&covered), covered)
            }
            State::WaitingForSignature => {
                let (digest, covered) = self
                    .setups_covered()
                    .map_err(|why| Refused::new("nothing_to_sign", why))?;
                (Phase::Setups, digest, covered)
            }
            _ => {
                return Err(Refused::new(
                    "nothing_to_sign",
                    "The series waits for no signature.",
                ))
            }
        };
        if digest != wanted {
            return Err(Refused::new(
                "not_what_is_signed",
                "The digest signed is not that of what is to be signed now. Read it again.",
            ));
        }
        let first = self.first_signer().filter(|_| phase == Phase::Setups);
        let same = first.is_some_and(|f| signing::same_name(f, &person));
        if same && self.given.policy.two_people == TwoPeople::Required {
            return Err(Refused::new(
                "same_person",
                format!(
                    "{person} gave the first signature, and the policy asks for two people. \
                     Another person gives the second."
                ),
            ));
        }
        self.m.untouched = None;
        self.m.signatures.push(Signature {
            phase,
            by: person.clone(),
            seat: seat.clone(),
            at_unix,
            digest: wanted.clone(),
            covered,
            void: false,
            sheet,
        });
        let (rule, step) = match phase {
            Phase::Series => ("signed_series", None),
            Phase::Setups => ("signed_setups", Some(self.at(Step::Sign))),
        };
        let mut did = format!("Signed by {person}");
        if same {
            did.push_str(". Both signatures are by the same person");
        }
        self.record(
            at_unix,
            step,
            rule,
            by.clone(),
            json!({"digest": wanted}),
            did.clone(),
            None,
        );
        self.seat_of_last(&seat);
        if let Some(at) = step {
            self.finish(at, did);
            // Each test is checked under the signature it runs under.
            for i in self.tests_to_run() {
                self.redo_check_before(i);
            }
        }
        Ok(())
    }

    /// A person does not sign. The series ends before its first signature. At the second it
    /// stops: with `test` for that test's revision, which may then be tailored again or left
    /// out.
    pub fn decline(
        &mut self,
        by: impl Into<Signer>,
        test: Option<&str>,
        reason: &str,
        at_unix: f64,
    ) -> Result<(), Refused> {
        let Signer { who: by, seat } = by.into();
        let person = by.person("Declining to sign")?.trim().to_owned();
        let state = self.state();
        let (at, rule, what) = match (state, test) {
            (State::Unsigned, None) => (None, None, "the series".to_owned()),
            (State::WaitingForSignature, None) => (
                Some(self.at(Step::Sign)),
                Some(Rule::SigningDeclined),
                "the tailored revisions".to_owned(),
            ),
            (State::WaitingForSignature, Some(name)) => {
                let i = self
                    .tests_to_run()
                    .into_iter()
                    .find(|i| self.given.tests[*i].name == name)
                    .ok_or_else(|| {
                        Refused::new(
                            "no_such_test",
                            format!("No test named {name} waits for this signature."),
                        )
                    })?;
                (
                    Some(self.at(Step::Tailor(i))),
                    Some(Rule::RevisionDeclined),
                    format!("the revision of {name}"),
                )
            }
            (State::Unsigned, Some(_)) => {
                return Err(Refused::new(
                    "no_such_test",
                    "The first signature is of the series whole. Decline it whole.",
                ))
            }
            _ => {
                return Err(Refused::new(
                    "nothing_to_sign",
                    "The series waits for no signature.",
                ))
            }
        };
        let reason = reason.trim();
        self.record(
            at_unix,
            at,
            "declined",
            by,
            json!({"test": test}),
            format!("Does not sign {what}"),
            (!reason.is_empty()).then(|| reason.to_owned()),
        );
        self.seat_of_last(&seat);
        self.m.untouched = None;
        let (Some(at), Some(rule)) = (at, rule) else {
            self.m.ended = true;
            self.record_end(at_unix);
            return Ok(());
        };
        self.m.steps[at].done = Mark::Pending;
        let mut why = vec![format!("{person} did not sign {what}. Nothing is driven.")];
        if !reason.is_empty() {
            why.push(format!("The reason given: {reason}"));
        }
        self.stop_at(at, rule, why, Value::Null, at_unix);
        Ok(())
    }

    /// A person puts the series down: its record says so, and it is taken up again only by
    /// opening it.
    pub fn put_down(
        &mut self,
        by: impl Into<Signer>,
        reason: &str,
        at_unix: f64,
    ) -> Result<(), Refused> {
        let Signer { who: by, seat } = by.into();
        by.person("Putting a series down")?;
        if self.state() == State::Running {
            return Err(Refused::new(
                "series_running",
                "The series is under way. Stop it first.",
            ));
        }
        let did = if self.m.started {
            "Puts the series down. It stays as it is and can be opened again"
        } else {
            "Puts the series down. Nothing was driven"
        };
        let reason = reason.trim();
        self.record(
            at_unix,
            None,
            "put_down",
            by,
            Value::Null,
            did.to_owned(),
            (!reason.is_empty()).then(|| reason.to_owned()),
        );
        self.seat_of_last(&seat);
        Ok(())
    }

    /// A person's word that nobody has touched the article or its setup since the model was
    /// measured. It is given with a signature or a release and stands until the next one.
    pub fn declare_untouched(
        &mut self,
        by: impl Into<Signer>,
        reason: &str,
        at_unix: f64,
    ) -> Result<(), Refused> {
        let Signer { who: by, seat } = by.into();
        let by_name = by.person("Saying that the setup is untouched")?.to_owned();
        let reason = reason.trim();
        if reason.is_empty() {
            return Err(Refused::new(
                "no_reason",
                "That the setup is untouched is said with its reason.",
            ));
        }
        self.m.untouched = Some(Word {
            by: by_name,
            reason: reason.to_owned(),
        });
        self.record(
            at_unix,
            None,
            "declared_untouched",
            by.clone(),
            Value::Null,
            "Says the setup is as the model was measured on it".to_owned(),
            Some(reason.to_owned()),
        );
        self.seat_of_last(&seat);
        Ok(())
    }

    /// Start a signed series: a person, or an agent the caller has found may.
    pub fn start(&mut self, by: &Actor, at_unix: f64) -> Result<(), Refused> {
        match self.state() {
            State::Ready => {}
            State::Unsigned => return Err(Refused::new("not_signed", "The series is not signed.")),
            _ if self.m.started => {
                return Err(Refused::new(
                    "already_started",
                    "The series has been started.",
                ))
            }
            _ => return Err(Refused::new("not_signed", "The series is over, unsigned.")),
        }
        self.m.started = true;
        self.record(
            at_unix,
            None,
            "started",
            by.clone(),
            Value::Null,
            "The series starts".to_owned(),
            None,
        );
        Ok(())
    }

    /// Stop: anybody may, at any time, and it is never refused.
    pub fn stop(&mut self, by: &Actor, at_unix: f64) -> StopAnswer {
        if self.state() != State::Running {
            return StopAnswer::NotRunning;
        }
        if self.m.under_way && self.has_asked(by) {
            return StopAnswer::AfterThisStep;
        }
        let at = self.current();
        let did = match at.map(|i| self.m.steps[i].at) {
            Some(Step::Run(_)) if self.m.under_way => {
                "The test under way ramps down, and no further step begins"
            }
            _ if self.m.under_way => "The step under way is ended, and no further step begins",
            _ => "Stops",
        };
        self.record(
            at_unix,
            at,
            "stop_asked",
            by.clone(),
            Value::Null,
            did.to_owned(),
            None,
        );
        if self.m.under_way {
            self.m.stop_asked = Some(by.clone());
            StopAnswer::AfterThisStep
        } else {
            self.stop_for(by, at_unix);
            StopAnswer::Stopped
        }
    }

    /// Whether `by` has asked for the stop that is yet to be taken: asked again, it is one
    /// stop and one line of the record.
    fn has_asked(&self, by: &Actor) -> bool {
        self.m
            .decisions
            .iter()
            .rev()
            .take_while(|d| d.rule == "stop_asked")
            .any(|d| d.by == *by)
    }

    /// A stop asked for while a person's release of the last one is being carried out: the
    /// caller does not carry it out, and the series stays stopped.
    pub fn stop_release(&mut self, by: &Actor, at_unix: f64) {
        if self.has_asked(by) {
            return;
        }
        self.record(
            at_unix,
            self.m.stop.as_ref().map(|s| s.step),
            "stop_asked",
            by.clone(),
            Value::Null,
            "Stops the release under way: the series stays stopped".to_owned(),
            None,
        );
    }

    /// A person's release is taken and has yet to be carried out: `first` is done to the held run
    /// before. The stop stands until [`Runner::release_with`] is done too. Refused as that is.
    pub fn release_given(
        &mut self,
        by: &Signer,
        choice: Choice,
        reason: &str,
        proposal: Option<u64>,
        first: &str,
        at_unix: f64,
    ) -> Result<(), Refused> {
        self.clone()
            .release_with(by, choice, reason, proposal, at_unix)?;
        let reason = reason.trim();
        self.record(
            at_unix,
            self.m.stop.as_ref().map(|s| s.step),
            "release_given",
            by.who.clone(),
            json!({"choice": choice.name(), "proposal": proposal}),
            format!("Is to release the stop: {}. First {first}", choice.title()),
            (!reason.is_empty()).then(|| reason.to_owned()),
        );
        self.seat_of_last(&by.seat);
        Ok(())
    }

    /// A release that was given was not carried out: the stop stands, and `what` says what was
    /// done and what was not.
    pub fn release_not_done(&mut self, what: &str, at_unix: f64) {
        self.record(
            at_unix,
            self.m.stop.as_ref().map(|s| s.step),
            "release_not_done",
            Actor::Rules,
            Value::Null,
            what.to_owned(),
            None,
        );
    }

    /// Release a stop: a person's act, with a reason for all but `resume`.
    pub fn release(
        &mut self,
        by: impl Into<Signer>,
        choice: Choice,
        reason: &str,
        at_unix: f64,
    ) -> Result<(), Refused> {
        self.release_with(by, choice, reason, None, at_unix)
    }

    /// [`Runner::release`], saying which agent's proposal (its entry in the record) the
    /// person took. The person's reason is their own either way.
    pub fn release_with(
        &mut self,
        by: impl Into<Signer>,
        choice: Choice,
        reason: &str,
        proposal: Option<u64>,
        at_unix: f64,
    ) -> Result<(), Refused> {
        let Signer { who: by, seat } = by.into();
        let person = by.person("Releasing a stop")?.trim().to_owned();
        let Some(stop) = self.m.stop.clone().filter(|_| !self.m.ended) else {
            return Err(Refused::new("not_stopped", "The series is not stopped."));
        };
        if !stop.choices.contains(&choice) {
            return Err(not_offered(choice, &stop));
        }
        if let Some(seq) = proposal {
            let made = stop.proposals.iter().find(|p| p.seq == seq);
            if made.is_none_or(|p| p.choice != choice) {
                return Err(Refused::new(
                    "not_proposed",
                    format!(
                        "No proposal {seq} to \"{}\" stands at this stop.",
                        choice.name()
                    ),
                ));
            }
        }
        let reason = reason.trim();
        if reason.is_empty() && choice != Choice::Resume {
            return Err(Refused::new(
                "no_reason",
                "A release is given with its reason.",
            ));
        }
        self.record(
            at_unix,
            Some(stop.step),
            "released",
            by.clone(),
            json!({"rule": stop.rule.name(), "choice": choice.name(), "proposal": proposal}),
            format!("Releases the stop: {}", choice.title()),
            (!reason.is_empty()).then(|| reason.to_owned()),
        );
        self.seat_of_last(&seat);
        self.m.stop = None;
        self.m.untouched = None;
        let step = self.m.steps[stop.step].at;
        match choice {
            Choice::End => {
                self.m.ended = true;
                self.record_end(at_unix);
            }
            Choice::Again => {
                self.redo(step);
                if let Step::Run(i) = step {
                    self.redo_check_before(i);
                }
            }
            Choice::Resume => {
                self.redo(step);
                if let Some(i) = self.current().and_then(|c| self.m.steps[c].at.test()) {
                    if matches!(step, Step::Run(_)) {
                        self.redo_check_before(i);
                    }
                }
            }
            Choice::TailorAgain => {
                let i = step.test().unwrap_or(0);
                self.m.kept[i] = None;
                self.redo(Step::Tailor(i));
                self.redo(Step::Sign);
            }
            Choice::LeaveOut => {
                if let Some(i) = step.test() {
                    // What held this test to Step holds the next: no check has read it gone.
                    let checked = self.m.steps[self.at(Step::CheckBefore(i))].done == Mark::Done;
                    if checked && self.m.start == Some(Start::Step) {
                        self.m.step_next = true;
                    }
                    for s in [
                        Step::Tailor(i),
                        Step::CheckBefore(i),
                        Step::Run(i),
                        Step::CheckAfter(i),
                    ] {
                        let at = self.at(s);
                        self.m.steps[at].done = Mark::LeftOut;
                        self.m.steps[at].detail = format!("Left out by {person}");
                    }
                    self.fresh_part();
                }
            }
            Choice::GoOn => {
                match step {
                    Step::Tailor(i) => {
                        if let Some(k) = &mut self.m.kept[i] {
                            k.accepted_by = Some(person.clone());
                        }
                    }
                    Step::CheckBefore(_) => self.checked(true),
                    Step::CheckAfter(_) => self.m.step_next = true,
                    _ => {}
                }
                // What was found stays beside who took it on.
                let detail = format!("{} {person} went on: {reason}", stop.why.join(" "));
                self.finish(stop.step, detail);
            }
        }
        if choice != Choice::End {
            self.complete_if_done(at_unix);
        }
        Ok(())
    }

    /// An agent's proposal at a stop, with its reason: a person reads it and decides. It
    /// takes the place of the same agent's last one, and changes nothing else.
    pub fn propose(
        &mut self,
        by: &Actor,
        choice: Choice,
        reason: &str,
        at_unix: f64,
    ) -> Result<(), Refused> {
        let Actor::Agent(name) = by else {
            return Err(Refused::new(
                "agent_only",
                "A proposal is an agent's. A person releases the stop.",
            ));
        };
        let at = self.m.decisions.len() as u64;
        let Some(stop) = self.m.stop.as_ref().filter(|_| !self.m.ended) else {
            return Err(Refused::new("not_stopped", "The series is not stopped."));
        };
        if !stop.choices.contains(&choice) {
            return Err(not_offered(choice, stop));
        }
        let reason = reason.trim();
        if reason.is_empty() {
            return Err(Refused::new(
                "no_reason",
                "A proposal is given with its reason.",
            ));
        }
        if reason.chars().count() > PROPOSAL_WORDS {
            return Err(Refused::new(
                "reason_too_long",
                format!("A proposal's reason is at most {PROPOSAL_WORDS} characters."),
            ));
        }
        if stop
            .proposals
            .iter()
            .any(|p| p.by == *name && p.choice == choice && p.reason == reason)
        {
            return Err(Refused::new(
                "already_proposed",
                "That proposal already stands at this stop.",
            ));
        }
        let made = self
            .m
            .decisions
            .iter()
            .rev()
            .take_while(|d| d.rule != stop.rule.name())
            .filter(|d| d.rule == "proposed")
            .count();
        if made >= PROPOSALS {
            return Err(Refused::new(
                "proposal_limit",
                format!("Agents have made {PROPOSALS} proposals at this stop. A person decides."),
            ));
        }
        let (rule, step) = (stop.rule, stop.step);
        self.record(
            at_unix,
            Some(step),
            "proposed",
            by.clone(),
            json!({"rule": rule.name(), "choice": choice.name()}),
            format!("Proposes to release the stop: {}", choice.title()),
            Some(reason.to_owned()),
        );
        if let Some(stop) = &mut self.m.stop {
            stop.proposals.retain(|p| p.by != *name);
            stop.proposals.push(Proposal {
                seq: at + 1,
                by: name.clone(),
                at_unix,
                choice,
                reason: reason.to_owned(),
            });
        }
        Ok(())
    }

    /// A person puts an agent's proposal aside. The stop stays.
    pub fn put_aside(
        &mut self,
        by: impl Into<Signer>,
        proposal: u64,
        reason: &str,
        at_unix: f64,
    ) -> Result<(), Refused> {
        let Signer { who: by, seat } = by.into();
        by.person("Putting a proposal aside")?;
        let stop = self.m.stop.as_ref().filter(|_| !self.m.ended);
        let made = stop.and_then(|s| {
            s.proposals
                .iter()
                .find(|p| p.seq == proposal)
                .map(|p| (s.step, s.rule, p.clone()))
        });
        let Some((step, rule, made)) = made else {
            return Err(Refused::new(
                "not_proposed",
                format!("No proposal {proposal} stands at this stop."),
            ));
        };
        let reason = reason.trim();
        self.record(
            at_unix,
            Some(step),
            "put_aside",
            by,
            json!({"rule": rule.name(), "choice": made.choice.name(), "proposal": proposal}),
            format!("Puts aside the proposal of {}", made.by),
            (!reason.is_empty()).then(|| reason.to_owned()),
        );
        self.seat_of_last(&seat);
        if let Some(stop) = &mut self.m.stop {
            stop.proposals.retain(|p| p.seq != proposal);
        }
        Ok(())
    }

    // ---- keeping and showing it --------------------------------------------------------

    /// The whole state, for a file. The decisions are in it.
    pub fn save(&self) -> Value {
        json!({"format": STATE_FORMAT, "given": self.given.raw, "memory": self.m})
    }

    /// The state [`Runner::save`] gave. A step that was under way did not come back, so
    /// the series stops there. Its signatures stand only as far as they cover what is read.
    pub fn restore(saved: &Value, at_unix: f64) -> Result<Runner, Vec<Problem>> {
        let bad = |message: String| {
            vec![Problem {
                step: None,
                reason: "bad_state",
                message,
            }]
        };
        if saved["format"] != STATE_FORMAT {
            return Err(bad(format!("It is not a {STATE_FORMAT} state.")));
        }
        let mut r = Runner::new(&saved["given"])?;
        let m = Memory::deserialize(&saved["memory"]).map_err(|e| bad(e.to_string()))?;
        let places = |m: &Memory| m.steps.iter().map(|p| p.at).collect::<Vec<_>>();
        let model_done =
            m.steps.first().is_some_and(|p| p.done == Mark::Pending) || m.model.is_some();
        let kept_done = m.steps.iter().all(|p| match p.at {
            Step::Tailor(i) => p.done != Mark::Done || m.kept.get(i).is_some_and(Option::is_some),
            _ => true,
        });
        if places(&m) != places(&r.m) || m.kept.len() != r.m.kept.len() || !model_done || !kept_done
        {
            return Err(bad("Its steps are not those of its series.".to_owned()));
        }
        r.m = m;
        r.m.ends.resize(r.given.tests.len(), TestEnd::default());
        r.m.before.resize(r.given.tests.len(), None);
        if std::mem::take(&mut r.m.under_way) {
            r.m.stop_asked = None;
            if let Some(at) = r.current() {
                let rule = match r.m.steps[at].at {
                    Step::Run(i) => {
                        r.m.ends[i] = TestEnd::EndNotKnown;
                        Rule::RunEnded
                    }
                    Step::CheckBefore(_) => Rule::BeforeFailed,
                    _ => Rule::StepFailed,
                };
                let why = "The service restarted during this step, and its end is not known.";
                r.stop_at(at, rule, vec![why.to_owned()], Value::Null, at_unix);
            }
        }
        Ok(r)
    }

    /// Stop a series read back between two steps: a run held for the next one ended with the
    /// service, and nobody is known to be at the station.
    pub fn interrupted(&mut self, at_unix: f64) {
        if self.state() == State::Running && !self.m.under_way {
            let why = "The service restarted between two steps.";
            self.stop_between(why.to_owned(), at_unix);
        }
    }

    /// The acts a person in control may send as the series stands, by their methods' names, for a
    /// screen: each is refused by its state while it is not here. `on_station` is whether the
    /// series has the station, running or with a run held. A stop is anybody's. Loading,
    /// building, signing, starting and any release but `end` also need the simulator.
    pub fn takes(&self, on_station: bool) -> Vec<&'static str> {
        let state = self.state();
        let mut takes = vec!["build"];
        if !on_station && state != State::Running {
            takes.extend(["load", "unload"]);
        }
        match state {
            State::Unsigned | State::WaitingForSignature => takes.extend(["sign", "decline"]),
            State::Ready => takes.push("start"),
            State::Running => takes.push("stop"),
            State::Stopped => {
                takes.push("release");
                if self.stopped().is_some_and(|s| !s.proposals.is_empty()) {
                    takes.push("put_aside");
                }
            }
            State::Completed | State::Ended => {}
        }
        takes
    }

    /// The series for the Series board.
    pub fn status(&self) -> Value {
        let stopped_at = self.m.stop.as_ref().map(|s| s.step);
        let state = self.state();
        let current = match state {
            State::Running | State::WaitingForSignature | State::Stopped => {
                stopped_at.or(self.current())
            }
            _ => None,
        };
        let steps: Vec<Value> = self
            .m
            .steps
            .iter()
            .enumerate()
            .map(|(i, p)| {
                let shown = match p.done {
                    _ if stopped_at == Some(i) => "stopped",
                    Mark::Done => "done",
                    Mark::LeftOut => "left_out",
                    // Once the series has ended nothing waits: it ended at the first step
                    // not done, and those after it were not run.
                    Mark::Pending if state == State::Ended && self.current() == Some(i) => {
                        "stopped"
                    }
                    Mark::Pending if state == State::Ended => "left_out",
                    Mark::Pending if self.m.under_way && current == Some(i) => "running",
                    Mark::Pending => "pending",
                };
                json!({"index": i, "step": p.at.kind(), "by": p.at.by(), "state": shown,
                       "test": p.at.test().map(|t| &self.given.tests[t].name),
                       "detail": p.detail})
            })
            .collect();
        json!({
            "state": state.name(),
            "name": self.given.name,
            "digest": signing::series_digest(&self.given),
            "step": current,
            "steps": steps,
            // A test is done when its run completed at its level and passed.
            "runs": {"done": self.ends().iter().filter(|e| **e == TestEnd::Completed).count(),
                     "of": self.given.tests.len()},
            "tests": self.tests_shown(),
            "outcome": self.outcome(),
            "same_person": self.same_person(),
            "stops": self.m.decisions.iter()
                .filter(|d| Rule::ALL.iter().any(|r| r.name() == d.rule && !r.choices().is_empty()))
                .count(),
            "model": self.m.model.as_ref().map(|m| &m.content_hash),
            "untouched": self.m.untouched,
            "stop": self.m.stop,
            "to_sign": match state {
                State::Unsigned | State::WaitingForSignature => self.to_sign().ok(),
                _ => None,
            }
            .map(|(phase, digest, shown)| {
                json!({"phase": phase, "digest": digest, "shown": shown,
                       "terms": self.given.terms(), "would_stop": [], "sheet": null, "not_shown": null})
            }),
            // What the first signature covers, short enough to come with each status.
            "given": {"design": self.given.design, "unit": self.given.unit,
                      "policy": super::sheet::policy(&self.given), "terms": self.given.terms()},
            "started_unix": self.m.decisions.iter()
                .find(|d| d.rule == "started").map(|d| d.at_unix),
            "started_by": self.m.decisions.iter()
                .find(|d| d.rule == "started").map(|d| &d.by),
            "signatures": self.m.signatures.iter()
                .map(|s| json!({"phase": s.phase, "by": s.by, "seat": s.seat, "at_unix": s.at_unix,
                                "digest": s.digest, "void": s.void}))
                .collect::<Vec<_>>(),
        })
    }
}

/// Where a run's record is, by its folder's name, as the end of a sentence's paragraph.
fn record_words(folder: Option<&str>) -> String {
    folder.map_or(String::new(), |f| {
        let name = f.rsplit(['/', '\\']).next().unwrap_or(f);
        format!(" Its record is {name}.")
    })
}

fn not_offered(choice: Choice, stop: &Stop) -> Refused {
    Refused::new(
        "not_offered",
        format!(
            "\"{}\" is not offered at this stop. It offers {}.",
            choice.title(),
            stop.choices
                .iter()
                .map(|c| c.title())
                .collect::<Vec<_>>()
                .join(", ")
        ),
    )
}

pub fn words(v: Verdict) -> &'static str {
    match v {
        Verdict::Current => "Current",
        Verdict::Drifted => "Drifted",
        Verdict::Changed => "Changed",
        Verdict::NotJudgedSetup => "Not Judged (Setup)",
        Verdict::NotJudgedBurst => "Not Judged (Burst)",
        Verdict::ComparedOnly => "Compared Only",
    }
}

fn alarm_words(a: Alarms) -> impl Iterator<Item = String> {
    [
        (a.over_upper_gate, "The reading is over the upper gate."),
        (a.common_gain, "One gain on the drives explains the change."),
        (a.one_gauge, "The change is at one gauge."),
        (a.resonance, "A resonance has come or gone."),
    ]
    .into_iter()
    .filter(|(is, _)| *is)
    .map(|(_, w)| w.to_owned())
}

fn check_ended_words(how: &str, why: &str) -> String {
    format!(
        "The check's run {} before the check was read. {why}",
        ending::how_words(how)
    )
}

fn asked_words(by: &Actor) -> String {
    format!("Stopped at the request of {}.", by.name())
}

/// The larger of the whole's worst band and the worst gauge's: what the gates judge.
fn worst(r: &Reading) -> f64 {
    let gauge = r.worst_gauge.as_ref().map_or(0.0, |g| g.value);
    r.worst_third_octave.value.max(gauge)
}

/// A reading is the change of the response as a share of it.
fn percent(value: f64) -> String {
    format!("{:.1} percent", 100.0 * value)
}

/// Why a check of this setup can only compare, and what doing it again would lead to.
fn compared_words(e: &Entry, shown: &Value) -> Vec<String> {
    let because = match e.setup {
        SetupState::Same => return module_words(shown).collect(),
        SetupState::Remounted => {
            "It could only compare: the setup is not known to be the one the model was measured \
             on, untouched since."
        }
        SetupState::OtherUnit => {
            "It could only compare: the model is of another unit of the same design."
        }
        SetupState::Partial => {
            "It could only compare: a gauge of the model was moved or is missing, or one was added."
        }
    };
    let named = shown["compared_because"].as_array();
    std::iter::once(because.to_owned())
        .chain(
            named
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .map(|w| format!("{}.", upper_first(w.trim_end_matches('.')))),
        )
        .chain(std::iter::once(
            match e.setup {
                SetupState::Remounted if e.declared_by.is_none() => {
                    "Done again without the statement that nobody has touched the setup, the step \
                     gives the same result."
                }
                _ => {
                    "Done again as the setup is, the step gives the same result: what differs has \
                     to be put right first, or the article measured again."
                }
            }
            .to_owned(),
        ))
        .collect()
}

fn upper_first(w: &str) -> String {
    let mut c = w.chars();
    c.next()
        .map_or_else(String::new, |f| f.to_uppercase().chain(c).collect())
}

/// The module's own words on a check it could not judge.
fn module_words(shown: &Value) -> impl Iterator<Item = String> {
    let said = shown["message"].as_str().map(str::trim).unwrap_or_default();
    (!said.is_empty()).then(|| said.to_owned()).into_iter()
}

fn reading_words(e: &Entry, shown: &Value) -> String {
    let Some(r) = &e.reading else {
        return String::new();
    };
    let whole = &r.worst_third_octave;
    let (hz, at) = match &r.worst_gauge {
        Some(g) if g.value > whole.value => (
            g.center_hz,
            format!(" of {}", gauge_words(shown, g.channel)),
        ),
        _ => (whole.center_hz, String::new()),
    };
    let aside = r.bands_words().map(|b| format!("; {b}"));
    format!(
        ": the response differs from the model's by {} in the worst third-octave band{at}, at \
         {hz:.0} Hz{}",
        percent(worst(r)),
        aside.unwrap_or_default()
    )
}

/// The number the verdict was made on, with the gauge it is of by its name; null when nothing was
/// read. The board and the report show this one beside the verdict.
fn decided(e: &Entry, shown: &Value) -> Value {
    let Some(d) = e.judgment().decided() else {
        return Value::Null;
    };
    let gauge = d.channel.map(|c| gauge_words(shown, c));
    let mut v = json!(d);
    v["gauge"] = json!(gauge);
    v
}

/// A gauge by its name, or by its channel where the module gave none.
fn gauge_words(shown: &Value, channel: u32) -> String {
    let all = shown["gauges"].as_array();
    let named = all
        .into_iter()
        .flatten()
        .find(|g| g["channel"] == channel)
        .and_then(|g| g["label"].as_str())
        .filter(|l| !l.trim().is_empty());
    named.map_or_else(|| format!("the gauge on channel {channel}"), str::to_owned)
}

/// Whether the check after a test shows more change than the one before it, by more than a
/// reading that is still Current may have; and both readings in words.
fn during(before: Option<&Read>, after: &Entry) -> (bool, String) {
    let (Some(b), Some(a)) = (
        before.and_then(|b| b.value),
        after.reading.as_ref().map(worst),
    ) else {
        return (
            false,
            "No reading from before this test is there to compare it with.".to_owned(),
        );
    };
    let both = format!("{} before this test, {} after it", percent(b), percent(a));
    if a - b > after.gates.current_below {
        (
            true,
            format!("{both}: the article changed during the test."),
        )
    } else {
        (
            false,
            format!("{both}: most of the change was there before this test."),
        )
    }
}

impl Reached {
    fn words(&self) -> String {
        let level = self
            .level_db
            .map_or(String::new(), |db| format!("It had reached {db:.1} dB. "));
        format!(
            "{level}The article had {:.1} s at full level of the {:.1} s the test asks for. \
             Running it again adds {:.1} s at full level to the {:.1} s already given.",
            self.full_level_s, self.of_s, self.of_s, self.full_level_s
        )
    }
}
