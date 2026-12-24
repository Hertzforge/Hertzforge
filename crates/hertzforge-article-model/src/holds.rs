//! The register of holds: what a check of a stored model stopped a run for, until a person has
//! answered it (`docs/article-model.md`).
//!
//! A program that checks models keeps one for each measurement, in a place of its own, since
//! the ledger beside one folder says nothing to another folder. Each hold names the channels
//! it was raised on, so that another measurement on the same setup meets it too.

use crate::ledger::Entry;
use serde::{Deserialize, Serialize};

const FORMAT: &str = "hertzforge-model-holds/1";

/// A check that held its run for a person.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Held {
    /// The `content_hash` of the model that was checked.
    pub model: String,
    /// The folder it was read from.
    pub folder: String,
    /// The entry's place in the ledger beside that folder, when it could be written there.
    pub seq: Option<u64>,
    /// The station's channels that the run it held used, by the station's own names.
    #[serde(default)]
    pub channels: Vec<String>,
    /// No person has answered it.
    pub open: bool,
    pub entry: Entry,
}

impl Held {
    pub fn run_uid(&self) -> &str {
        &self.entry.run.run_uid
    }

    pub fn why(&self) -> &str {
        let note = self.entry.action.note.as_deref();
        note.unwrap_or("of something that was not written down")
    }
}

/// A model that a run was armed with. Until the run has gone on or its hold is here, a hold
/// may be in the ledger beside the folder and nowhere else.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Use {
    pub model: String,
    pub folder: String,
    pub channels: Vec<String>,
}

/// A person's word, which closes every hold there is of the measurement and of the setup.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Answer {
    pub by: String,
    pub reason: String,
    pub unix: f64,
    pub folder: String,
    pub run_uid: String,
}

/// The holds of one measurement.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Register {
    format: String,
    measurement: String,
    /// Oldest first.
    pub holds: Vec<Held>,
    pub answers: Vec<Answer>,
    /// At most one for each folder.
    #[serde(default)]
    pub uses: Vec<Use>,
    /// Why an earlier register could not be read, until a person has answered that.
    pub lost: Option<String>,
}

impl Register {
    pub fn new(measurement: &str) -> Register {
        Register {
            format: FORMAT.into(),
            measurement: measurement.into(),
            holds: Vec::new(),
            answers: Vec::new(),
            uses: Vec::new(),
            lost: None,
        }
    }

    /// Read a register of `measurement`; another's is refused.
    pub fn parse(text: &[u8], measurement: &str) -> Result<Register, String> {
        let r: Register = serde_json::from_slice(text).map_err(|e| e.to_string())?;
        if r.format != FORMAT {
            return Err(format!("its format is {}", r.format));
        }
        if r.measurement != measurement {
            return Err("it is another measurement's".into());
        }
        Ok(r)
    }

    pub fn to_text(&self) -> Result<String, String> {
        let text = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
        Ok(text + "\n")
    }

    /// Whether the hold of this run is in it, answered or not.
    pub fn knows(&self, run_uid: &str) -> bool {
        self.holds.iter().any(|h| h.run_uid() == run_uid)
    }
}
