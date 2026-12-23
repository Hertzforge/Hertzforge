//! The check ledger: every check made of one model, oldest first.
//!
//! It is kept with the project's listing of the model, outside the model's folder
//! and its hash, and only ever added to. [`Ledger::append`] adds an entry to a
//! stored ledger's text and leaves every byte of the earlier entries as it was;
//! [`Ledger::check_extends`] is the test a program makes before it puts a new
//! ledger in place of a stored one.

use crate::header::{Gates, Reading, Run, Source, Time};
use crate::json::{major_version, unknown_members, Json};
use crate::{model, need, rules, ModelError};
use hertzforge_capture::write_atomic;
use serde::{Deserialize, Serialize};
use std::path::Path;

/// The `format` this crate writes and reads.
pub const FORMAT: &str = "hertzforge-model-ledger/1";
const NAME: &str = "hertzforge-model-ledger";
const MAJOR: u64 = 1;
const MINOR: u64 = 0;

/// A model's checks.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Ledger {
    pub format: String,
    pub format_minor: u64,
    /// The model's `content_hash`.
    pub model: String,
    /// Oldest first.
    pub entries: Vec<Entry>,
}

/// One check.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    /// The entry's place, from 1. [`Ledger::append`] sets it.
    pub seq: u64,
    /// When the check was read.
    pub time: Time,
    pub kind: CheckKind,
    pub source: Source,
    /// The run the check belonged to; a ledger does not name its folder.
    pub run: Run,
    pub setup: SetupState,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub drive_rms_v: Option<Vec<f64>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub overall_db: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reading: Option<Reading>,
    /// The gates in force.
    pub gates: Gates,
    pub verdict: Verdict,
    /// What the change looks like. Empty when nothing changed.
    pub sorting: Vec<Finding>,
    pub action: Action,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CheckKind {
    /// The second opening survey against the first.
    OpeningRepeat,
    BeforeTest,
    AfterTest,
    Closing,
}

/// The setup against the model's.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SetupState {
    /// Same unit, declared untouched.
    Same,
    /// Same unit, touched since.
    Remounted,
    OtherUnit,
    /// A gauge moved, added or missing.
    Partial,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Verdict {
    /// Below the lower gate.
    Current,
    /// Between the gates.
    Drifted,
    /// Above the upper gate, or a resonance appeared or went.
    Changed,
    /// A gauge is missing or lost its coherence.
    NotJudgedSetup,
    /// The check's signal was cut short.
    NotJudgedBurst,
    /// Taken and not judged, because the setup is not the same.
    ComparedOnly,
}

impl Verdict {
    /// Whether the reading was judged against the gates.
    pub fn is_judged(self) -> bool {
        matches!(self, Verdict::Current | Verdict::Drifted | Verdict::Changed)
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Finding {
    pub pattern: Pattern,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub gauges: Option<Vec<Gauge>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub modes: Option<Vec<u32>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub gain_change_db: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub delay_change_s: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
}

/// What a change reads as.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Pattern {
    /// The article or its fixture.
    ResonanceMoved,
    /// The input: every gauge changed by one gain and no frequency moved.
    CommonGain,
    /// That sensor, its cable or its mounting.
    OneGauge,
    /// A sensor or the mounting.
    LowFrequencyDisagreement,
    /// The front end or its configuration.
    DelayChanged,
    GaugeMissing,
    CoherenceLost,
    /// A change that fits none of these.
    Unsorted,
}

/// A gauge of the model.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Gauge {
    pub channel: u32,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub node: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub direction: Option<String>,
}

/// What was done about a check.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Action {
    pub kind: ActionKind,
    /// The model stored as a result.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub child_model: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub person: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ActionKind {
    /// Nothing beyond the entry.
    Recorded,
    ModelUsed,
    /// The test ran its own level ladder.
    LadderRun,
    /// One louder burst was measured in place of the model.
    BurstRefresh,
    /// The check was run again; the repeat has its own entry.
    BurstRepeated,
    StoppedForPerson,
    /// A person let the run go on and gave a reason.
    AcceptedByPerson,
}

fn file_error(path: &Path, e: std::io::Error) -> ModelError {
    ModelError::File(format!("{}: {e}", path.display()))
}

fn unwritable(e: serde_json::Error) -> ModelError {
    ModelError::Rule(format!("the entry has no JSON form: {e}"))
}

impl Ledger {
    /// An empty ledger for the model named by `content_hash`.
    pub fn new(content_hash: &str) -> Result<Self, ModelError> {
        let ledger = Ledger {
            format: FORMAT.into(),
            format_minor: MINOR,
            model: content_hash.into(),
            entries: Vec::new(),
        };
        ledger.check()?;
        Ok(ledger)
    }

    /// Parse and check a ledger's text.
    pub fn parse(text: &str) -> Result<Self, ModelError> {
        let root = Json::parse(text)?;
        let major = major_version(&root, NAME)?;
        if major != MAJOR {
            return Err(ModelError::Version(format!(
                "the ledger is of major version {major} and this software reads {MAJOR}"
            )));
        }
        let value = root.to_value();
        let ledger: Ledger = serde_json::from_value(value.clone())
            .map_err(|e| ModelError::Rule(format!("the ledger: {e}")))?;
        let newer = ledger.format_minor > MINOR;
        if !newer {
            let known = serde_json::to_value(&ledger).map_err(unwritable)?;
            model::refuse_unknown(&unknown_members(&value, &known))?;
        }
        ledger.check()?;
        Ok(ledger)
    }

    /// Read and check the ledger in the file `path`.
    pub fn read(path: &Path) -> Result<Self, ModelError> {
        Self::parse(&std::fs::read_to_string(path).map_err(|e| file_error(path, e))?)
    }

    /// The ledger's text.
    pub fn to_text(&self) -> Result<String, ModelError> {
        self.check()?;
        let text = serde_json::to_string_pretty(self).map_err(unwritable)?;
        Ok(text + "\n")
    }

    /// Put the ledger in a new file. A ledger that is there is never replaced.
    pub fn create(&self, path: &Path) -> Result<(), ModelError> {
        if path.exists() {
            return Err(ModelError::Exists(format!(
                "{}: there is a ledger here already, and a ledger is only added to",
                path.display()
            )));
        }
        write_atomic(path, self.to_text()?.as_bytes()).map_err(|e| file_error(path, e))
    }

    /// The entry with the highest `seq`: the model's last verdict is its verdict.
    pub fn last(&self) -> Option<&Entry> {
        self.entries.last()
    }

    /// Add an entry to a stored ledger's text and return the new text. The entry's
    /// `seq` is set to its place. Every byte of the text up to the end of the last
    /// stored entry is kept as it is. A ledger of a later minor version is refused,
    /// since it is not known in full.
    pub fn append_text(stored: &str, entry: &Entry) -> Result<String, ModelError> {
        let ledger = Self::parse(stored)?;
        if ledger.format_minor > MINOR {
            return Err(ModelError::Version(format!(
                "the ledger is of format_minor {}, which this software knows only in part, so it \
                 does not write to it",
                ledger.format_minor
            )));
        }
        let mut entry = entry.clone();
        entry.seq = ledger.entries.len() as u64 + 1;
        entry.check()?;
        entry.check_judgment()?;
        let root = Json::parse(stored)?;
        let Some(Json::List(_, end)) = root.get("entries") else {
            return Err(ModelError::Rule("the ledger has no entries list".into()));
        };
        let kept = stored[..*end].trim_end();
        let comma = if ledger.entries.is_empty() { "" } else { "," };
        let added = serde_json::to_string_pretty(&entry).map_err(unwritable)?;
        let added = added.replace('\n', "\n    ");
        let text = format!("{kept}{comma}\n    {added}\n  {}", &stored[*end..]);
        Self::check_extends(stored, &text)?;
        Ok(text)
    }

    /// Add an entry to the ledger in the file `path` and return the ledger as it is
    /// now. The file is replaced whole, so a reader sees the old one or the new
    /// one. Two programs that append at once are the caller's to keep apart.
    pub fn append(path: &Path, entry: &Entry) -> Result<Self, ModelError> {
        let stored = std::fs::read_to_string(path).map_err(|e| file_error(path, e))?;
        let text = Self::append_text(&stored, entry)?;
        write_atomic(path, text.as_bytes()).map_err(|e| file_error(path, e))?;
        Self::parse(&text)
    }

    /// Refuse a new ledger whose first entries are not the stored one's. Both are
    /// compared as they are written, members this software does not know included.
    pub fn check_extends(stored: &str, new: &str) -> Result<(), ModelError> {
        Self::parse(stored)?;
        Self::parse(new)?;
        let (stored, new) = (Json::parse(stored)?, Json::parse(new)?);
        let form = |v: &Json| {
            let mut out = Vec::new();
            v.canonical(&mut out);
            out
        };
        let model = |v: &Json| v.get("model").map(form);
        need(model(&stored) == model(&new), || {
            "the new ledger is of another model than the stored one".into()
        })?;
        let entries = |v: &Json| match v.get("entries") {
            Some(Json::List(items, _)) => items.iter().map(form).collect(),
            _ => Vec::new(),
        };
        let (stored, new): (Vec<_>, Vec<_>) = (entries(&stored), entries(&new));
        need(new.len() >= stored.len(), || {
            format!(
                "the new ledger has {} entries and the stored one {}; an entry is never removed",
                new.len(),
                stored.len()
            )
        })?;
        let changed = stored.iter().zip(&new).position(|(a, b)| a != b);
        need(changed.is_none(), || {
            format!(
                "entry {} is not the stored one; an entry is never changed or reordered",
                changed.unwrap_or(0) + 1
            )
        })
    }

    fn check(&self) -> Result<(), ModelError> {
        rules::hash("model", &self.model)?;
        for (i, e) in self.entries.iter().enumerate() {
            need(e.seq == i as u64 + 1, || {
                format!(
                    "entry {} has the seq {}; seq counts from 1 with no gaps",
                    i + 1,
                    e.seq
                )
            })?;
            e.check()?;
        }
        Ok(())
    }
}

impl Entry {
    /// The rules of the schema for one entry.
    fn check(&self) -> Result<(), ModelError> {
        let at = format!("entry {}", self.seq);
        rules::time(&format!("{at}: time"), &self.time)?;
        rules::text(&format!("{at}: run.run_uid"), &self.run.run_uid)?;
        rules::text(&format!("{at}: run.test"), &self.run.test)?;
        need(self.run.folder.is_none(), || {
            format!("{at}: run.folder is not a member of a ledger's run")
        })?;
        if let Some(volts) = &self.drive_rms_v {
            need(!volts.is_empty(), || {
                format!("{at}: drive_rms_v is empty; it is left out when it is not known")
            })?;
            for &x in volts {
                rules::not_negative(&format!("{at}: drive_rms_v"), x)?;
            }
        }
        if let Some(r) = &self.reading {
            rules::reading(&format!("{at}: reading"), r)?;
        }
        rules::gates(&format!("{at}: gates"), &self.gates)?;
        let judged = self.verdict.is_judged();
        need(
            self.reading.is_some() || !(judged || self.verdict == Verdict::ComparedOnly),
            || format!("{at}: a verdict of {:?} needs a reading", self.verdict),
        )?;
        need(!judged || self.setup == SetupState::Same, || {
            format!(
                "{at}: a check is judged only when the setup is the same, and it is {:?}",
                self.setup
            )
        })?;
        for f in &self.sorting {
            f.check(&format!("{at}: sorting"))?;
        }
        let a = &self.action;
        rules::opt_hash(&format!("{at}: action.child_model"), &a.child_model)?;
        rules::opt_text(&format!("{at}: action.person"), &a.person)?;
        rules::opt_text(&format!("{at}: action.note"), &a.note)?;
        let accepted = a.kind == ActionKind::AcceptedByPerson;
        need(
            !accepted || (a.person.is_some() && a.note.is_some()),
            || format!("{at}: an acceptance names the person and the reason (note)"),
        )
    }

    /// The verdict is the one the gates give, which a reader takes the writer's
    /// word for. `changed` is not judged by the gates alone: a resonance that
    /// appeared or went is a change at any reading.
    fn check_judgment(&self) -> Result<(), ModelError> {
        let at = format!("entry {}", self.seq);
        rules::gates_in_order(&format!("{at}: gates"), &self.gates)?;
        let Some(reading) = self.reading.as_ref().filter(|_| self.verdict.is_judged()) else {
            return need(
                self.verdict != Verdict::ComparedOnly || self.setup != SetupState::Same,
                || format!("{at}: a check on the same setup is judged, not only compared"),
            );
        };
        let value = reading.worst_third_octave.value;
        let gates = self.gates.judge(value);
        need(
            self.verdict == gates || self.verdict == Verdict::Changed,
            || {
                format!(
                    "{at}: the verdict is {:?} and a reading of {value} is {gates:?} by the gates",
                    self.verdict
                )
            },
        )
    }
}

impl Gates {
    /// What the gates make of a reading's worst third-octave band: `Current` below
    /// the lower one, `Changed` above the upper one, and `Drifted` otherwise.
    pub fn judge(&self, worst_third_octave: f64) -> Verdict {
        if worst_third_octave < self.current_below {
            Verdict::Current
        } else if worst_third_octave > self.changed_above {
            Verdict::Changed
        } else {
            Verdict::Drifted
        }
    }
}

impl Finding {
    fn check(&self, at: &str) -> Result<(), ModelError> {
        if let Some(gauges) = &self.gauges {
            need(!gauges.is_empty(), || format!("{at}.gauges is empty"))?;
            for g in gauges {
                rules::counted(&format!("{at}.gauges.channel"), g.channel.into())?;
                rules::degree_of_freedom(&format!("{at}.gauges"), g.node, g.direction.as_deref())?;
            }
        }
        if let Some(modes) = &self.modes {
            need(!modes.is_empty(), || format!("{at}.modes is empty"))?;
            rules::distinct(&format!("{at}.modes"), modes)?;
            for &m in modes {
                rules::counted(&format!("{at}.modes"), m.into())?;
            }
        }
        rules::opt_text(&format!("{at}.note"), &self.note)
    }
}
