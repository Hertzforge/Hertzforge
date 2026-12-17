//! The station's sensor library: one file per accelerometer, keyed by its
//! serial number, holding the sensitivity in use and where it came from
//! (`schema/sensor-library.schema.json`).
//!
//! An entry changes only when a person accepts a new sensitivity from a sensor
//! record. Every change is a new version: the value it replaces moves to the
//! entry's history, the new version is first written once to its own file under
//! `versions/` (never replaced), and only then does the entry's file take it, by
//! a rename over the old file, so a reader sees the old entry or the new one and
//! never part of either. No value is lost: each one stays in the history and in
//! its version's file.
//!
//! Sensitivities are in mV/g. [`mv_per_eu`] converts one to a channel table
//! row's engineering unit, and refuses a unit it cannot.

use super::record::{Interface, Kind, SensorRecord};
use super::STANDARD_GRAVITY;
use crate::date::Date;
use serde::{Deserialize, Serialize};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

/// The file format this module reads and writes.
pub const LIBRARY_FORMAT: &str = "hertzforge-sensor-library/1";

/// Where each version of an entry is kept, under the library's folder.
pub const VERSIONS_DIR: &str = "versions";

/// One accepted sensitivity and the record it came from.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Accepted {
    pub sensitivity_mv_per_g: f64,
    /// The sensor record the value was accepted from.
    pub record_id: String,
    /// SHA-256 of that record's file.
    pub record_sha256: String,
    /// What the record is: a calibration or a check.
    pub kind: Kind,
    /// The day the record's points were measured.
    pub calibrated_on: Date,
    /// When the sensor is next due, as the record's acceptance states.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub due_on: Option<Date>,
    pub accepted_by: String,
    /// When, as an RFC 3339 time.
    pub accepted_at: String,
}

/// A sensor's entry.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Entry {
    pub format: String,
    pub serial: String,
    #[serde(default)]
    pub make: String,
    pub model: String,
    pub interface: Interface,
    /// 1 for the first value accepted, one more for each after.
    pub version: u32,
    /// The sensitivity in use.
    pub current: Accepted,
    /// The values it replaced, the oldest first.
    #[serde(default)]
    pub history: Vec<Accepted>,
}

fn positive(v: f64) -> bool {
    v.is_finite() && v > 0.0
}

impl Accepted {
    fn check(&self) -> Result<(), String> {
        if !positive(self.sensitivity_mv_per_g) {
            return Err("the sensitivity is not a positive number".into());
        }
        crate::record::check_record_id(&self.record_id)?;
        if self.record_sha256.len() != 64
            || !self.record_sha256.bytes().all(|b| b.is_ascii_hexdigit())
        {
            return Err("the record's SHA-256 is not 64 hexadecimal digits".into());
        }
        if self.accepted_by.trim().is_empty() {
            return Err("it does not name who accepted it".into());
        }
        if self.due_on.is_some_and(|d| d <= self.calibrated_on) {
            return Err("its due date is not after its calibration date".into());
        }
        Ok(())
    }

    /// The value a record's acceptance gives; refused for a record with none.
    pub fn from_record(record: &SensorRecord, sha256: &str) -> Result<Accepted, String> {
        let a = record.acceptance.as_ref().ok_or_else(|| {
            format!(
                "sensor record {:?} holds no accepted sensitivity",
                record.record_id
            )
        })?;
        let v = Accepted {
            sensitivity_mv_per_g: a.as_left_mv_per_g,
            record_id: record.record_id.clone(),
            record_sha256: sha256.to_owned(),
            kind: record.kind,
            calibrated_on: record.date,
            due_on: a.due_on,
            accepted_by: a.by.clone(),
            accepted_at: a.at.clone(),
        };
        v.check()?;
        Ok(v)
    }
}

impl Entry {
    /// Reads and checks an entry's text.
    pub fn from_json(text: &str) -> Result<Entry, String> {
        let e: Entry =
            serde_json::from_str(text).map_err(|e| format!("sensor library entry: {e}"))?;
        e.check()?;
        Ok(e)
    }

    /// The entry as its file holds it.
    pub fn to_json(&self) -> String {
        let mut s = serde_json::to_string_pretty(self).expect("an entry serializes");
        s.push('\n');
        s
    }

    /// Refuses an entry that cannot be used one way.
    pub fn check(&self) -> Result<(), String> {
        let err = |e: String| format!("sensor library entry {:?}: {e}", self.serial);
        if self.format != LIBRARY_FORMAT {
            return Err(err(format!(
                "format {:?}, expected {LIBRARY_FORMAT:?}",
                self.format
            )));
        }
        if self.serial.trim().is_empty() || self.model.trim().is_empty() {
            return Err(err("the sensor's model and serial are both needed".into()));
        }
        self.current
            .check()
            .map_err(|e| err(format!("the current value: {e}")))?;
        for (i, h) in self.history.iter().enumerate() {
            h.check()
                .map_err(|e| err(format!("history entry {}: {e}", i + 1)))?;
        }
        if self.version as usize != self.history.len() + 1 {
            return Err(err(format!(
                "version {} with {} earlier values; a version is one more than the values it \
                 replaced",
                self.version,
                self.history.len()
            )));
        }
        Ok(())
    }

    /// Every record id the entry has taken a value from, the oldest first.
    pub fn record_ids(&self) -> Vec<&str> {
        self.history
            .iter()
            .chain(std::iter::once(&self.current))
            .map(|a| a.record_id.as_str())
            .collect()
    }
}

/// The file name an entry is kept under: the serial, with every character but
/// letters, digits, `-`, `_` and `.` as `_`, and a leading `.` as `_`. Two
/// serials that make the same name (or the same name on a file system that does
/// not tell case apart) cannot both be kept; the second is refused.
pub fn file_stem(serial: &str) -> String {
    let mut s: String = serial
        .trim()
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.') {
                c
            } else {
                '_'
            }
        })
        .collect();
    if s.starts_with('.') {
        s.replace_range(..1, "_");
    }
    let upper = s.split('.').next().unwrap_or("").to_ascii_uppercase();
    let reserved = ["CON", "PRN", "AUX", "NUL"].contains(&upper.as_str())
        || ((upper.starts_with("COM") || upper.starts_with("LPT"))
            && upper.len() == 4
            && upper.as_bytes()[3].is_ascii_digit());
    if reserved {
        s.insert(0, '_');
    }
    s.truncate(120);
    s
}

/// An entry read from its file.
#[derive(Debug, Clone, PartialEq)]
pub struct Stored {
    pub entry: Entry,
    pub path: PathBuf,
}

/// What a library folder held.
#[derive(Debug, Default, Clone, PartialEq)]
pub struct Loaded {
    pub entries: Vec<Stored>,
    /// Files that are not usable entries, each with the reason.
    pub refused: Vec<(PathBuf, String)>,
}

impl Loaded {
    pub fn by_serial(&self, serial: &str) -> Option<&Stored> {
        self.entries
            .iter()
            .find(|s| s.entry.serial == serial.trim())
    }
}

fn read_entry(path: &Path) -> Result<Entry, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("cannot be read: {e}"))?;
    Entry::from_json(&text)
}

/// Reads every entry in `dir` (its `*.json` files, not its folders). A folder
/// that does not exist holds nothing.
pub fn load(dir: &Path) -> Loaded {
    let mut out = Loaded::default();
    let rd = match fs::read_dir(dir) {
        Ok(r) => r,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return out,
        Err(e) => {
            out.refused
                .push((dir.to_path_buf(), format!("the folder cannot be read: {e}")));
            return out;
        }
    };
    let mut paths: Vec<PathBuf> = rd
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.is_file() && p.extension().is_some_and(|x| x == "json"))
        .filter(|p| {
            !p.file_name()
                .is_some_and(|n| n.to_string_lossy().starts_with('.'))
        })
        .collect();
    paths.sort();
    for path in paths {
        match read_entry(&path) {
            Ok(entry) => {
                let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or("");
                if stem != file_stem(&entry.serial) {
                    let why = format!("holds serial {:?} under another name", entry.serial);
                    out.refused.push((path, why));
                } else {
                    out.entries.push(Stored { entry, path });
                }
            }
            Err(e) => out.refused.push((path, e)),
        }
    }
    out
}

/// The entry for `serial`, if the library has one. An entry file that cannot
/// be read, or holds another serial, is an error, not an absence.
pub fn find(dir: &Path, serial: &str) -> Result<Option<Stored>, String> {
    let path = dir.join(format!("{}.json", file_stem(serial)));
    if !path.exists() {
        return Ok(None);
    }
    let entry = read_entry(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    if entry.serial != serial.trim() {
        return Err(format!(
            "{} holds serial {:?}, and serial {:?} would be kept under the same name; the \
             library cannot keep both",
            path.display(),
            entry.serial,
            serial.trim()
        ));
    }
    Ok(Some(Stored { entry, path }))
}

/// Takes the sensitivity a person accepted in `record` (whose file's SHA-256 is
/// `sha256`) into the library in `dir`: a new entry for a serial it does not
/// have, otherwise the next version of the entry, the value it replaces kept in
/// its history. Refused for a record with no acceptance, a record the entry has
/// already taken, and an entry file that cannot be read. Gives the entry as
/// written.
pub fn accept(dir: &Path, record: &SensorRecord, sha256: &str) -> Result<Stored, String> {
    record.check()?;
    let value = Accepted::from_record(record, sha256)?;
    let s = &record.sensor;
    let serial = s.serial.trim().to_owned();
    let entry = match find(dir, &serial)? {
        None => Entry {
            format: LIBRARY_FORMAT.into(),
            serial: serial.clone(),
            make: s.make.clone(),
            model: s.model.clone(),
            interface: s.interface,
            version: 1,
            current: value,
            history: Vec::new(),
        },
        Some(old) => {
            let old = old.entry;
            if old.record_ids().contains(&record.record_id.as_str()) {
                return Err(format!(
                    "the library entry for serial {serial:?} has already taken record {:?}",
                    record.record_id
                ));
            }
            let mut history = old.history;
            history.push(old.current);
            Entry {
                format: LIBRARY_FORMAT.into(),
                serial: serial.clone(),
                make: s.make.clone(),
                model: s.model.clone(),
                interface: s.interface,
                version: old.version + 1,
                current: value,
                history,
            }
        }
    };
    entry.check()?;
    let path = write_version(dir, &entry)?;
    Ok(Stored { entry, path })
}

/// Writes the entry's version file once, then the entry's own file by a rename.
fn write_version(dir: &Path, entry: &Entry) -> Result<PathBuf, String> {
    let stem = file_stem(&entry.serial);
    let text = entry.to_json();
    let versions = dir.join(VERSIONS_DIR).join(&stem);
    fs::create_dir_all(&versions)
        .map_err(|e| format!("cannot make {}: {e}", versions.display()))?;
    let kept = versions.join(format!("v{}.json", entry.version));
    let mut f = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&kept)
        .map_err(|e| {
            if e.kind() == std::io::ErrorKind::AlreadyExists {
                format!(
                    "version {} of serial {:?} is already on file; the entry changed while this \
                     one was being written",
                    entry.version, entry.serial
                )
            } else {
                format!("cannot write {}: {e}", kept.display())
            }
        })?;
    f.write_all(text.as_bytes())
        .and_then(|_| f.sync_all())
        .map_err(|e| format!("cannot write {}: {e}", kept.display()))?;
    let path = dir.join(format!("{stem}.json"));
    let tmp = dir.join(format!(".{stem}.json.v{}.tmp", entry.version));
    let written = (|| {
        let mut t = fs::File::create(&tmp)?;
        t.write_all(text.as_bytes())?;
        t.sync_all()?;
        fs::rename(&tmp, &path)
    })();
    if let Err(e) = written {
        let _ = fs::remove_file(&tmp);
        return Err(format!(
            "cannot write {}: {e}; version {} is kept in {}",
            path.display(),
            entry.version,
            kept.display()
        ));
    }
    Ok(path)
}

/// A sensitivity in mV/g in the engineering unit `unit` of a channel table row
/// (its unit name, as the table writes it): mV/g, mV/(m/s²), mV/(mm/s²) or
/// mV/(in/s²). Any other unit is refused: an accelerometer's sensitivity has no
/// meaning in it.
pub fn mv_per_eu(mv_per_g: f64, unit: &str) -> Result<f64, String> {
    // Units of acceleration per g.
    let per_g = match unit {
        "g" => 1.0,
        "m/s**2" | "m/s^2" => STANDARD_GRAVITY,
        "mm/s**2" | "mm/s^2" => STANDARD_GRAVITY * 1000.0,
        "in/s**2" | "in/s^2" => STANDARD_GRAVITY / 0.0254,
        other => {
            return Err(format!(
                "a sensitivity in mV/g does not convert to mV per {other:?}; the row's unit is \
                 not one of acceleration this converts (g, m/s**2, mm/s**2, in/s**2)"
            ))
        }
    };
    Ok(mv_per_g / per_g)
}
