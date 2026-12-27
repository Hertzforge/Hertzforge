//! The check ledger: every check made of one model, oldest first.
//!
//! It is kept with the project's listing of the model, outside the model's folder
//! and its hash, and only ever added to. [`Ledger::append`] adds an entry to a
//! stored ledger's text and leaves every byte of the earlier entries as it was;
//! [`Ledger::check_extends`] is the test a program makes before it puts a new
//! ledger in place of a stored one.

use crate::header::{Gates, Reading, Run, Source, Time};
use crate::json::{major_version, typed, Json};
use crate::{model, need, read_file, read_text, rules, ModelError, LONGEST_TEXT};
use hertzforge_capture::write_atomic;
use serde::{Deserialize, Serialize};
use std::path::Path;

/// The `format` this crate writes and reads.
pub const FORMAT: &str = "hertzforge-model-ledger/1";
const NAME: &str = "hertzforge-model-ledger";
const MAJOR: u64 = 1;
const MINOR: u64 = 1;

/// The mark a model's folder has of its checks: a file beside the header, outside the
/// `content_hash`, so that a ledger that was lost or left behind is missed.
pub const CHECKED_FILE: &str = "checked.json";
const CHECKED_FORMAT: &str = "hertzforge-model-checked/1";

#[derive(Serialize, Deserialize)]
struct CheckedMark {
    format: String,
    model: String,
    entries: u64,
}

/// What the mark in a model's folder says of its checks.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Marked {
    /// There is none: by the folder, the model was never checked.
    Never,
    /// Its ledger had this many entries.
    Entries(u64),
    /// There is one that is damaged or another model's, in words. The model was used, and how
    /// often is not known, so no ledger answers for it.
    Unknown(String),
}

/// The mark of the model in the folder `dir`.
pub fn marked(dir: &Path, model: &str) -> Marked {
    let text = match read_file(&dir.join(CHECKED_FILE), LONGEST_TEXT) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Marked::Never,
        Err(e) => return Marked::Unknown(format!("cannot be read: {e}")),
    };
    match serde_json::from_slice::<CheckedMark>(&text) {
        Ok(m) if m.format != CHECKED_FORMAT => {
            Marked::Unknown(format!("cannot be read: its format is {}", m.format))
        }
        Ok(m) if m.model != model => Marked::Unknown("is another model's".into()),
        Ok(m) => Marked::Entries(m.entries),
        Err(e) => Marked::Unknown(format!("cannot be read: {e}")),
    }
}

/// Mark the folder `dir` as the one of a model whose ledger has `entries` entries.
pub fn mark(dir: &Path, model: &str, entries: u64) -> Result<(), ModelError> {
    let path = dir.join(CHECKED_FILE);
    let text = serde_json::to_string_pretty(&CheckedMark {
        format: CHECKED_FORMAT.into(),
        model: model.into(),
        entries,
    })
    .map_err(unwritable)?;
    write_atomic(&path, (text + "\n").as_bytes()).map_err(|e| file_error(&path, e))
}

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
    pub checked: Checked,
    /// Who declared the setup untouched.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub declared_by: Option<String>,
    pub setup: SetupState,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub drive_rms_v: Option<Vec<f64>>,
    /// The largest value of each drive as played, in the order of `drive_rms_v`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub drive_peak_v: Option<Vec<f64>>,
    /// The largest value each of the model's gauges read.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gauge_peaks: Option<Vec<GaugePeak>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub overall_db: Option<f64>,
    /// Seconds the check drove the article.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub time_at_level_s: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reading: Option<Reading>,
    /// The gates in force.
    pub gates: Gates,
    pub verdict: Verdict,
    /// What the change looks like. Empty when nothing changed.
    pub sorting: Vec<Finding>,
    /// How far the change reaches.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub extent: Option<Extent>,
    /// What noise alone would make the worst third-octave band read.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub worst_band_noise: Option<f64>,
    pub action: Action,
}

/// The largest value of a gauge during a check, in the channel's own unit.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct GaugePeak {
    /// In the model.
    pub channel: u32,
    pub unit: String,
    pub peak: f64,
}

/// The members of an entry that a check decides, from [`crate::check::Check::judgment`].
#[derive(Clone, Debug, PartialEq)]
pub struct Judgment {
    pub reading: Option<Reading>,
    pub gates: Gates,
    pub verdict: Verdict,
    pub sorting: Vec<Finding>,
    pub extent: Option<Extent>,
    pub worst_band_noise: Option<f64>,
}

impl Entry {
    /// Whether its reading names bands it could not judge, a member of minor version 1.
    fn has_bands(&self) -> bool {
        let r = self.reading.as_ref();
        r.is_some_and(|r| r.bands_not_judged.is_some())
    }

    /// Its check stopped the run for a person with something to look at, which stays open until
    /// a person has answered it.
    pub fn opens_hold(&self) -> bool {
        use Verdict::{Changed, NotJudgedBurst, NotJudgedSetup};
        let over =
            |f: &Finding| matches!(f.pattern, Pattern::OverPrediction | Pattern::LimitReached);
        // A check after a run may stop for what changed since the one before it, which the
        // reading against the model need not show.
        let changed_in_run = self.kind == CheckKind::AfterTest
            && !matches!(self.verdict, NotJudgedBurst | NotJudgedSetup);
        // Or for what changed since the model's refresh, which it then names.
        let since = self.action.child_model.is_some();
        self.action.kind == ActionKind::StoppedForPerson
            && (self.verdict == Changed
                || self.judgment().alarms().any()
                || self.sorting.iter().any(over)
                || changed_in_run
                || since)
    }

    /// What its check decided.
    pub fn judgment(&self) -> Judgment {
        Judgment {
            reading: self.reading.clone(),
            gates: self.gates,
            verdict: self.verdict,
            sorting: self.sorting.clone(),
            extent: self.extent.clone(),
            worst_band_noise: self.worst_band_noise,
        }
    }
}

/// How far a change reaches: the narrowest of these that holds all of it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Extent {
    /// No gauge, drive or band reads over the lower gate.
    Nowhere,
    OneGauge {
        gauge: Gauge,
    },
    OneDrive {
        /// The drive's channel.
        drive: u32,
    },
    /// Neighboring third-octave bands, by the nominal centers of the first and the last.
    OneBand {
        first_center_hz: f64,
        last_center_hz: f64,
    },
    /// More than one gauge, one drive and a few bands.
    Everywhere,
}

/// What was checked.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Checked {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub unit_serial: Option<String>,
    /// The setup's channels and station, from [`crate::header::Setup::sha256`].
    pub setup_sha256: String,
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
    /// A fault of the input or the setup and not the article: a gauge is missing, saturated or
    /// lost its coherence, or a gain of the drives explains the whole change.
    NotJudgedSetup,
    /// The check's signal was cut short, coherence is low on every gauge, or noise alone could
    /// have made the worst band.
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
    /// The article or its fixture; the verdict is `Changed`.
    ResonanceAppeared,
    ResonanceGone,
    /// The article or its fixture: a resonance kept its frequency, and its damping and peak
    /// changed.
    DampingChanged,
    /// The input: one gain on every gauge, or on one drive, and no frequency moved.
    CommonGain,
    /// That sensor, its cable or its mounting.
    OneGauge,
    /// A sensor or the mounting.
    LowFrequencyDisagreement,
    /// The front end or its configuration.
    DelayChanged,
    GaugeMissing,
    /// The gauge clipped.
    GaugeSaturated,
    CoherenceLost,
    /// A change that fits none of these.
    Unsorted,
    /// Fewer than half of the gauge's lines could be judged.
    GaugeNotJudged,
    /// That gauge or its setup: it read far over the model's prediction, and the burst was ended.
    OverPrediction,
    /// A response reached a limit of the test during the burst, or a protection ended the run
    /// there, and the burst was ended.
    LimitReached,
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
    /// The refresh of the model stored as a result; or the refresh a run stopped by, when
    /// the reading against the model itself shows no change.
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
            // The lowest that has what the ledger holds, so that older software reads it.
            format_minor: 0,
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
        let (ledger, unknown): (Ledger, _) = typed(&root, "the ledger")?;
        let newer = ledger.format_minor > MINOR;
        if !newer {
            model::refuse_unknown(&unknown)?;
        }
        ledger.check()?;
        Ok(ledger)
    }

    /// Read and check the ledger in the file `path`.
    pub fn read(path: &Path) -> Result<Self, ModelError> {
        Self::parse(&read_text(path).map_err(|e| file_error(path, e))?)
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

    /// The last entry, whatever it checked.
    pub fn last(&self) -> Option<&Entry> {
        self.entries.last()
    }

    /// The entry with the model's last verdict: the last one whose setup is the
    /// model's own. Any other is about another unit or mounting. `None` means the
    /// model has not been checked, which is not `current`.
    pub fn last_own(&self) -> Option<&Entry> {
        let mut entries = self.entries.iter().rev();
        entries.find(|e| e.setup == SetupState::Same)
    }

    /// The newest hold that no person has answered: a check that stopped its run for a person
    /// with something to look at ([`crate::check::Alarms`]), with no later entry in which a person
    /// accepted it. It counts on any unit, since a serial number is only what somebody stated.
    pub fn open_hold(&self) -> Option<&Entry> {
        self.open_holds().next()
    }

    /// Every hold that no person has answered, the newest first: one acceptance answers all
    /// that came before it.
    pub fn open_holds(&self) -> impl Iterator<Item = &Entry> {
        let newest = self.entries.iter().rev();
        newest
            .take_while(|e| e.action.kind != ActionKind::AcceptedByPerson)
            .filter(|e| e.opens_hold())
    }

    /// Add an entry to a stored ledger's text and return the new text. The entry's
    /// `seq` is set to its place. Every byte of the text up to the end of the last
    /// stored entry is kept as it is, but for `format_minor`, which rises to 1 with the
    /// first reading that names bands it could not judge. A ledger of a later minor version is refused,
    /// since it is not known in full, and so is an entry about any model but the
    /// ledger's: `model` is the `content_hash` of the model that was checked.
    pub fn append_text(stored: &str, model: &str, entry: &Entry) -> Result<String, ModelError> {
        let ledger = Self::parse(stored)?;
        need(model == ledger.model, || {
            format!(
                "the check was of the model {model} and the ledger is of {}; each model has its \
                 own ledger",
                ledger.model
            )
        })?;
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
        let mut text = format!("{kept}{comma}\n    {added}\n  {}", &stored[*end..]);
        if entry.has_bands() && ledger.format_minor == 0 {
            text = raised(&text)?;
        }
        Self::check_extends(stored, &text)?;
        Ok(text)
    }

    /// Add an entry to the ledger in the file `path` and return the ledger as it is
    /// now. The file is replaced whole, so a reader sees the old one or the new
    /// one. Two programs that append at once are the caller's to keep apart.
    pub fn append(path: &Path, model: &str, entry: &Entry) -> Result<Self, ModelError> {
        let stored = read_text(path).map_err(|e| file_error(path, e))?;
        let text = Self::append_text(&stored, model, entry)?;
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
            need(self.format_minor >= 1 || !e.has_bands(), || {
                format!(
                    "entry {}: bands_not_judged: minor version 0 has no such member",
                    i + 1
                )
            })?;
        }
        Ok(())
    }
}

/// A ledger's text of minor version 0 with minor version 1 in its place. No other member of a
/// ledger has the name, and in a text a quote is written with a backslash.
fn raised(text: &str) -> Result<String, ModelError> {
    const NAME: &str = "\"format_minor\"";
    let after = text.find(NAME).map(|at| at + NAME.len());
    let zero = after.and_then(|from| Some(from + text[from..].find('0')?));
    let at = zero.ok_or_else(|| ModelError::Rule("the ledger has no format_minor".into()))?;
    Ok(format!("{}1{}", &text[..at], &text[at + 1..]))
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
        rules::opt_text(
            &format!("{at}: checked.unit_serial"),
            &self.checked.unit_serial,
        )?;
        rules::hash(
            &format!("{at}: checked.setup_sha256"),
            &self.checked.setup_sha256,
        )?;
        rules::opt_text(&format!("{at}: declared_by"), &self.declared_by)?;
        if let Some(s) = self.time_at_level_s {
            rules::not_negative(&format!("{at}: time_at_level_s"), s)?;
        }
        let drives = [
            ("drive_rms_v", &self.drive_rms_v),
            ("drive_peak_v", &self.drive_peak_v),
        ];
        for (name, volts) in drives {
            let Some(volts) = volts else { continue };
            need(!volts.is_empty(), || {
                format!("{at}: {name} is empty; it is left out when it is not known")
            })?;
            for &x in volts {
                rules::not_negative(&format!("{at}: {name}"), x)?;
            }
        }
        for g in self.gauge_peaks.iter().flatten() {
            rules::text(&format!("{at}: gauge_peaks.unit"), &g.unit)?;
            rules::not_negative(&format!("{at}: gauge_peaks.peak"), g.peak)?;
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
        let compared = self.verdict == Verdict::ComparedOnly;
        need(!compared || self.setup != SetupState::Same, || {
            format!("{at}: compared_only is for a setup that is not the same")
        })?;
        for f in &self.sorting {
            f.check(&format!("{at}: sorting"))?;
        }
        match &self.extent {
            Some(Extent::OneGauge { gauge }) => gauge.check(&format!("{at}: extent.gauge"))?,
            Some(Extent::OneDrive { drive }) => {
                rules::counted(&format!("{at}: extent.drive"), (*drive).into())?;
            }
            Some(Extent::OneBand {
                first_center_hz,
                last_center_hz,
            }) => {
                rules::positive(&format!("{at}: extent.first_center_hz"), *first_center_hz)?;
                rules::positive(&format!("{at}: extent.last_center_hz"), *last_center_hz)?;
            }
            Some(Extent::Nowhere | Extent::Everywhere) | None => {}
        }
        if let Some(x) = self.worst_band_noise {
            rules::not_negative(&format!("{at}: worst_band_noise"), x)?;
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

    /// What a reader takes the writer's word for: the verdict is the one the
    /// reading and the gates give, and a setup is the same only with the unit known.
    /// That the serial number is the model's own is the caller's to see to, since a
    /// ledger does not hold the model.
    fn check_judgment(&self) -> Result<(), ModelError> {
        let at = format!("entry {}", self.seq);
        rules::gates_in_order(&format!("{at}: gates"), &self.gates)?;
        let own = matches!(self.kind, CheckKind::OpeningRepeat | CheckKind::Closing);
        need(
            own || self.setup != SetupState::Same || self.checked.unit_serial.is_some(),
            || format!("{at}: the setup is not known to be the same without a unit serial"),
        )?;
        let Some(reading) = self.reading.as_ref().filter(|_| self.verdict.is_judged()) else {
            return Ok(());
        };
        let found = self.gates.judge(reading);
        need(self.gates.gives(reading, self.verdict), || {
            format!(
                "{at}: the verdict is {:?} and the reading, {} in its worst third octave{}, gives \
                 {found:?}",
                self.verdict,
                reading.worst_third_octave.value,
                match &reading.worst_gauge {
                    Some(g) => format!(" and {} at channel {}", g.value, g.channel),
                    None => String::new(),
                }
            )
        })?;
        let came_or_went = |f: &Finding| {
            matches!(
                f.pattern,
                Pattern::ResonanceAppeared | Pattern::ResonanceGone
            )
        };
        need(
            self.verdict == Verdict::Changed || !self.sorting.iter().any(came_or_went),
            || format!("{at}: a resonance that appeared or went is changed"),
        )
    }
}

impl Gauge {
    fn check(&self, at: &str) -> Result<(), ModelError> {
        rules::counted(&format!("{at}.channel"), self.channel.into())?;
        rules::degree_of_freedom(at, self.node, self.direction.as_deref())
    }
}

impl Finding {
    fn check(&self, at: &str) -> Result<(), ModelError> {
        if let Some(gauges) = &self.gauges {
            need(!gauges.is_empty(), || format!("{at}.gauges is empty"))?;
            for g in gauges {
                g.check(&format!("{at}.gauges"))?;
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
