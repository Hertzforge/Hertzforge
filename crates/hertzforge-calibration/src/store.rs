//! A station's records on disk: `calibration/` in the station's data folder,
//! one `<record_id>.json` per record.
//!
//! Records are written once and never replaced: writing a record whose file
//! already exists is refused. A file that cannot be read as a record is left
//! where it is and reported, with the reason, rather than skipped in silence.
//! Each record read carries the SHA-256 of its file's bytes, the identity a run
//! cites it by.

use crate::record::Record;
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

/// The folder a station's records live in.
pub fn dir(data_root: &Path) -> PathBuf {
    data_root.join("calibration")
}

/// A record read from its file.
#[derive(Debug, Clone, PartialEq)]
pub struct Stored {
    pub record: Record,
    /// SHA-256 of the file's bytes, in lower-case hexadecimal.
    pub sha256: String,
    pub path: PathBuf,
}

/// What a folder held.
#[derive(Debug, Default, Clone, PartialEq)]
pub struct Loaded {
    pub records: Vec<Stored>,
    /// Files that are not usable records, each with the reason.
    pub refused: Vec<(PathBuf, String)>,
}

impl Loaded {
    /// The records alone.
    pub fn records(&self) -> Vec<Record> {
        self.records.iter().map(|s| s.record.clone()).collect()
    }

    pub fn by_id(&self, record_id: &str) -> Option<&Stored> {
        self.records
            .iter()
            .find(|s| s.record.record_id == record_id)
    }
}

fn hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// Reads every `*.json` in `dir`. A folder that does not exist holds nothing.
pub fn load(dir: &Path) -> Loaded {
    let mut out = Loaded::default();
    let entries = match fs::read_dir(dir) {
        Ok(e) => e,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return out,
        Err(e) => {
            out.refused
                .push((dir.to_path_buf(), format!("the folder cannot be read: {e}")));
            return out;
        }
    };
    let mut paths: Vec<PathBuf> = entries
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.extension().is_some_and(|x| x == "json"))
        .collect();
    paths.sort();
    for path in paths {
        let bytes = match fs::read(&path) {
            Ok(b) => b,
            Err(e) => {
                out.refused.push((path, format!("cannot be read: {e}")));
                continue;
            }
        };
        let text = match std::str::from_utf8(&bytes) {
            Ok(t) => t,
            Err(_) => {
                out.refused.push((path, "is not UTF-8 text".into()));
                continue;
            }
        };
        match Record::from_json(text) {
            Ok(record) => {
                let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or("");
                if stem != record.record_id {
                    let why = format!("holds record {:?} under another name", record.record_id);
                    out.refused.push((path, why));
                } else {
                    out.records.push(Stored {
                        record,
                        sha256: hex(&bytes),
                        path,
                    });
                }
            }
            Err(e) => out.refused.push((path, e)),
        }
    }
    out
}

/// Writes a new record. Refuses a record that does not check, and a record id
/// already on file.
pub fn write_new(dir: &Path, record: &Record) -> Result<Stored, String> {
    record.check()?;
    let (path, sha256) = write_once(dir, &record.record_id, &record.to_json())?;
    Ok(Stored {
        record: record.clone(),
        sha256,
        path,
    })
}

/// The folder a station's sensor records live in, under its records'.
pub fn sensor_dir(data_root: &Path) -> PathBuf {
    dir(data_root).join("sensors")
}

/// The folder a station's sensor library lives in (`crate::sensor::library`):
/// `sensors/` in its data folder.
pub fn library_dir(data_root: &Path) -> PathBuf {
    data_root.join("sensors")
}

/// Writes a new sensor record (`crate::sensor::record`) under the same rule as a
/// station record: one that does not check is refused, and so is a record id
/// already on file. Gives the file's path and the SHA-256 of its bytes.
pub fn write_new_sensor(
    dir: &Path,
    record: &crate::sensor::SensorRecord,
) -> Result<(PathBuf, String), String> {
    record.check()?;
    write_once(dir, &record.record_id, &record.to_json())
}

/// `<dir>/<record_id>.json`, created new: never replaces a file.
fn write_once(dir: &Path, record_id: &str, text: &str) -> Result<(PathBuf, String), String> {
    fs::create_dir_all(dir).map_err(|e| format!("cannot make {}: {e}", dir.display()))?;
    let path = dir.join(format!("{record_id}.json"));
    let mut f = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&path)
        .map_err(|e| {
            if e.kind() == std::io::ErrorKind::AlreadyExists {
                format!(
                    "calibration record {record_id:?} already exists; a record is never replaced"
                )
            } else {
                format!("cannot write {}: {e}", path.display())
            }
        })?;
    f.write_all(text.as_bytes())
        .and_then(|_| f.sync_all())
        .map_err(|e| format!("cannot write {}: {e}", path.display()))?;
    Ok((path, hex(text.as_bytes())))
}
