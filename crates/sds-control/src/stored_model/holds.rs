//! The holds of earlier runs that no person has answered, for a run that may use no model.
//!
//! A hold is in the ledger beside the model it was raised on, which a run from scratch never
//! reads. So the service remembers, under its data root, which models it was given and on
//! which channels, and looks in their ledgers.

use super::ledger_path;
use hertzforge_article_model::Ledger;
use hertzforge_capture::write_atomic;
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

const FILE: &str = "stored_model_uses.json";
/// The oldest are forgotten past this many.
const MOST: usize = 200;
static WRITING: Mutex<()> = Mutex::new(());

/// A model a run was given.
#[derive(Debug, Clone, PartialEq)]
pub struct Use {
    pub folder: PathBuf,
    /// Its `content_hash`.
    pub model: String,
    /// The channels of the setup in front ([`channels_of`]).
    pub channels: Vec<String>,
}

/// The controls and drives of a setup, by the station's own names for them.
pub fn channels_of(kind: &str, devices: &[String], table: &ChannelTable) -> Vec<String> {
    let used = (table.channels.iter())
        .filter(|c| c.enabled && matches!(c.role, ChannelRole::Control | ChannelRole::Drive));
    used.map(|c| match &c.physical {
        Some(p) => format!("{kind} {}/{}", p.device_id, p.channel),
        None => format!("{kind} {} channel {}", devices.join("+"), c.index),
    })
    .collect()
}

fn read(root: &Path) -> Vec<Use> {
    let text = std::fs::read(root.join(FILE)).unwrap_or_default();
    let all: Vec<Value> = serde_json::from_slice(&text).unwrap_or_default();
    let used = |v: &Value| {
        let channels = v["channels"].as_array()?.iter();
        Some(Use {
            folder: v["folder"].as_str()?.into(),
            model: v["model"].as_str()?.to_owned(),
            channels: channels
                .filter_map(|c| Some(c.as_str()?.to_owned()))
                .collect(),
        })
    };
    all.iter().filter_map(used).collect()
}

/// Remember that a run on `used.channels` was given this model.
pub fn remember(root: &Path, used: Use) -> Result<(), String> {
    let _one = WRITING.lock().unwrap_or_else(|e| e.into_inner());
    let mut all = read(root);
    all.retain(|u| (&u.folder, &u.channels) != (&used.folder, &used.channels));
    all.push(used);
    all.drain(..all.len().saturating_sub(MOST));
    let shown = |u: &Use| {
        json!({"folder": u.folder.display().to_string(), "model": u.model,
               "channels": u.channels})
    };
    let all: Vec<Value> = all.iter().map(shown).collect();
    let text = serde_json::to_vec_pretty(&all).map_err(|e| e.to_string())?;
    write_atomic(&root.join(FILE), &text).map_err(|e| e.to_string())
}

/// Every hold that is open on any of `channels`, the oldest first, each as a ledger's
/// entry is shown and with the `path` of its model. A folder that is gone holds nothing.
pub fn open_on(root: &Path, channels: &[String]) -> Vec<Value> {
    let mut models: Vec<Use> = Vec::new();
    for u in read(root) {
        let here = u.channels.iter().any(|c| channels.contains(c));
        if here && !models.iter().any(|m| m.folder == u.folder) {
            models.push(u);
        }
    }
    let mut open: Vec<Value> = Vec::new();
    for u in models {
        let Ok(ledger) = Ledger::read(&ledger_path(&u.folder)) else {
            continue;
        };
        open.extend(ledger.open_holds().map(|e| {
            let mut v = super::hold_json(e);
            v["path"] = Value::from(u.folder.display().to_string());
            v
        }));
    }
    let at = |v: &Value| v["at_unix"].as_f64().unwrap_or(0.0);
    open.sort_by(|a, b| at(a).total_cmp(&at(b)));
    open
}
