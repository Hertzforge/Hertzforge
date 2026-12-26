//! Who acts, the two signatures and what each covers (docs/series.md, "The Two
//! Signatures"). A signature is a person's: there is no way to make one for an agent
//! or for the rules, and whether one stands is worked out each time it is asked.

use super::given::Given;
use super::tailored::Tailored;
use crate::sequence::{self, Sequence};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

/// Whether `name` can be read as a person's name: it has a letter or a digit, and nothing that
/// does not show or that turns the order of what does, which would let a record show another
/// name than the one typed. The two joiners some scripts write names with are let be.
pub fn is_a_name(name: &str) -> bool {
    let hidden = |c: char| {
        c.is_control()
            || matches!(c, '\u{200b}' | '\u{2060}'..='\u{2064}' | '\u{feff}' | '\u{ad}'
                | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'
                | '\u{200e}' | '\u{200f}' | '\u{61c}'
                | '\u{115f}' | '\u{1160}' | '\u{3164}' | '\u{ffa0}')
    };
    name.chars().any(char::is_alphanumeric) && !name.chars().any(hidden)
}

/// Whether two typed names are one: capitals and the spaces around and between their words do
/// not tell them apart.
pub fn same_name(a: &str, b: &str) -> bool {
    let plain = |n: &str| {
        let words: Vec<&str> = n.split_whitespace().collect();
        words.join(" ").to_lowercase()
    };
    plain(a) == plain(b)
}

/// Who acts. The caller knows a person from an agent by the seat, never by what a
/// client says of itself.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Actor {
    Person(String),
    Agent(String),
    /// The runner itself.
    Rules,
}

impl Actor {
    pub fn name(&self) -> &str {
        match self {
            Actor::Person(n) | Actor::Agent(n) => n,
            Actor::Rules => "the rules",
        }
    }

    /// The person's name, or the refusal: what only a person does.
    pub(super) fn person(&self, what: &str) -> Result<&str, Refused> {
        match self {
            Actor::Person(n) if is_a_name(n) => Ok(n),
            Actor::Person(_) => Err(Refused::new(
                "no_name",
                format!("{what} names a person, in letters that can be read."),
            )),
            _ => Err(Refused::new(
                "person_only",
                format!("{what} is a person's act; {} may not.", self.name()),
            )),
        }
    }
}

/// Who signs or releases: the person by their own name, and the name the station has for
/// the seat they hold. A caller that knows no seat leaves it out.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Signer {
    pub who: Actor,
    pub seat: Option<String>,
}

impl From<&Actor> for Signer {
    fn from(who: &Actor) -> Signer {
        Signer {
            who: who.clone(),
            seat: None,
        }
    }
}

impl From<&Signer> for Signer {
    fn from(s: &Signer) -> Signer {
        s.clone()
    }
}

/// A call refused: nothing changed. `reason` is for a program, `message` for a person.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refused {
    pub reason: &'static str,
    pub message: String,
}

impl Refused {
    pub(super) fn new(reason: &'static str, message: impl Into<String>) -> Refused {
        Refused {
            reason,
            message: message.into(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Phase {
    /// The series and its policy, before the article is measured.
    Series,
    /// The exact tailored setups, before the first test.
    Setups,
}

/// A person's signature on what `digest` names. `covered` is what was signed, for the
/// setups (the series is held by the runner and does not change).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Signature {
    pub phase: Phase,
    /// The person's own name.
    pub by: String,
    /// The seat they held.
    #[serde(default)]
    pub seat: Option<String>,
    pub at_unix: f64,
    pub digest: String,
    #[serde(default)]
    pub covered: Value,
    /// The channel table was changed since, so it stands for nothing.
    #[serde(default)]
    pub void: bool,
    /// What the person was shown of it in words.
    #[serde(default, skip_serializing_if = "Value::is_null")]
    pub sheet: Value,
}

/// A tailored revision the runner keeps, and the person who accepted it, if one had to.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Kept {
    pub tailored: Tailored,
    pub accepted_by: Option<String>,
    /// What of it the policy leaves to a person, in the words of its stop.
    #[serde(default)]
    pub outside: Vec<String>,
}

/// The series' own digest: everything it was given with.
pub fn series_digest(given: &Given) -> String {
    crate::approvals::digest("series", &given.raw)
}

/// What the first signature covers: the series, and the channel table it was read beside.
pub fn series_covered(given: &Given, table: &Value) -> Value {
    json!({"series": series_digest(given), "table": table})
}

/// The digest of [`series_covered`].
pub fn first_digest(covered: &Value) -> String {
    crate::approvals::digest("series_and_table", covered)
}

/// What the second signature says of one test.
pub fn setup_entry(given: &Given, i: usize, kept: &Kept) -> Value {
    let test = &given.tests[i];
    let t = &kept.tailored;
    json!({
        "test": test.name,
        "module": test.module,
        "revision": t.revision,
        "specification_sha256": t.specification_sha256,
        "derivation_sha256": t.derivation_sha256,
        "model": t.model_hash,
        "level": t.level,
        "controls": t.controls,
        "control_law": t.control_law,
        "start_mode": test.start_mode.name(),
        "setup": crate::approvals::digest(&test.module, &t.setup),
    })
}

/// The tests of `kept` as one sequence: each its run and the recipes that judge it.
/// The control service's own reader reads it, so a series runs nothing a sequence
/// could not.
pub fn sequence_of(given: &Given, kept: &[(usize, &Value)]) -> Result<Sequence, String> {
    let mut steps = Vec::new();
    for (i, setup) in kept {
        let test = &given.tests[*i];
        steps
            .push(json!({"step": "run", "module": test.module, "name": test.name, "setup": setup}));
        for c in &test.recipes {
            let mut step = json!({"step": "confirm", "name": c.name, "version": c.version,
                                  "parameters": c.parameters});
            if let Some(d) = &c.digest {
                step["digest"] = json!(d);
            }
            steps.push(step);
        }
    }
    let file = json!({"format": sequence::FORMAT, "name": given.name, "steps": steps});
    sequence::parse(&file, &|f| Err(format!("{f} is not read here"))).map_err(|p| {
        p.iter()
            .map(|p| p.message.clone())
            .collect::<Vec<_>>()
            .join(" ")
    })
}

/// What the second signature covers, for the tests still to run.
pub fn setups_covered(
    given: &Given,
    table: &Value,
    model: &str,
    kept: &[(usize, &Kept)],
) -> Result<Value, String> {
    let setups: Vec<(usize, &Value)> = kept.iter().map(|(i, k)| (*i, &k.tailored.setup)).collect();
    Ok(json!({
        "series": series_digest(given),
        "table": table,
        "model": model,
        "sequence": sequence_of(given, &setups)?.digest,
        "tests": kept.iter().map(|(i, k)| setup_entry(given, *i, k)).collect::<Vec<_>>(),
    }))
}

/// The digest of [`setups_covered`].
pub fn setups_digest(covered: &Value) -> String {
    crate::approvals::digest("series_setups", covered)
}

impl Signature {
    /// Whether this is the first signature and stands for `given` on `table`.
    pub fn stands_for_series(&self, given: &Given, table: &Value) -> bool {
        self.phase == Phase::Series
            && !self.void
            && !self.by.is_empty()
            && self.digest == first_digest(&self.covered)
            && self.covered == series_covered(given, table)
    }

    /// Whether this is the second signature and covers test `i` as `kept` on `model` and
    /// `table`.
    pub fn covers_setup(
        &self,
        given: &Given,
        table: &Value,
        model: &str,
        i: usize,
        kept: &Kept,
    ) -> bool {
        self.phase == Phase::Setups
            && !self.void
            && !self.by.is_empty()
            && self.digest == setups_digest(&self.covered)
            && self.covered["series"] == series_digest(given)
            && self.covered["table"] == *table
            && self.covered["model"] == model
            && self.covered["tests"]
                .as_array()
                .is_some_and(|t| t.contains(&setup_entry(given, i, kept)))
    }
}
