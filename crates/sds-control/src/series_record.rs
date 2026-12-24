//! A series' files in the data folder (docs/run-folder.md, "Series records"): its state,
//! written whole at each step, and its record, one JSON line for each time it was saved.
//!
//! Each line of the record carries the SHA-256 of the line before it and of itself, and
//! names the state file of its moment by hash. A record or a state edited by hand is
//! refused when the series is taken up again. The chain is no signature: somebody who works
//! out every hash again is not found out.

use crate::series::Runner;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::io::{Seek, Write};
use std::path::{Path, PathBuf};

/// The record's own format, in its first line.
pub const FORMAT: &str = "hertzforge-series-record/1";
pub const RECORD: &str = "record.jsonl";
/// The series as it was given.
pub const GIVEN: &str = "series.json";
/// What the series came to so far, for a list of the saved ones. No rule reads it and the
/// record does not cover it.
pub const SUMMARY: &str = "summary.json";

/// Why a saved series is not taken up: `reason` is for a program.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Unreadable {
    pub reason: &'static str,
    pub message: String,
}

fn altered(message: String) -> Unreadable {
    Unreadable {
        reason: "record_altered",
        message: format!("{message} The series is not taken up again."),
    }
}

fn unreadable(path: &Path, e: impl std::fmt::Display) -> Unreadable {
    Unreadable {
        reason: "record_unreadable",
        message: format!("{} cannot be read: {e}.", path.display()),
    }
}

/// A series' folder, open for writing.
#[derive(Debug)]
pub struct SeriesRecord {
    folder: PathBuf,
    /// The lines written, and the bytes they take.
    lines: u64,
    bytes: u64,
    last: String,
    /// The hash of every byte written so far.
    whole: Sha256,
    /// The decisions already in the record.
    decisions: usize,
    state: Option<PathBuf>,
}

/// What a folder held.
pub struct Opened {
    pub record: SeriesRecord,
    /// What [`Runner::save`] gave.
    pub state: Value,
    /// The folder the series was prepared in.
    pub prepared: PathBuf,
}

fn hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// `v` as a file gives it back. A number read from text may differ in its last place from
/// the one written, and a digest would then not be the same after a restart, so it is
/// written and read until it no longer changes.
pub fn settled(v: Value) -> Result<Value, String> {
    let mut v = v;
    for _ in 0..16 {
        let back: Value = serde_json::from_str(&v.to_string()).map_err(|e| e.to_string())?;
        if back == v {
            return Ok(v);
        }
        v = back;
    }
    Err("it has a number that does not read back as it is written".to_owned())
}

/// A JSON file, [`settled`].
pub fn read_json(path: &Path) -> Result<Value, String> {
    let words = |e: String| format!("{}: {e}", path.display());
    let text = std::fs::read_to_string(path).map_err(|e| words(e.to_string()))?;
    let v = serde_json::from_str(&text).map_err(|e| words(e.to_string()))?;
    settled(v).map_err(words)
}

fn write_through(path: &Path, text: &str) -> std::io::Result<()> {
    let mut f = std::fs::File::create(path)?;
    f.write_all(text.as_bytes())?;
    f.sync_data()
}

impl SeriesRecord {
    /// A new folder in `root`, `<UTC time>_<name>`, that no earlier series has.
    pub fn create(
        root: &Path,
        runner: &Runner,
        prepared: &Path,
        at_unix: f64,
    ) -> Result<SeriesRecord, String> {
        let words = |e: std::io::Error| format!("{}: {e}", root.display());
        std::fs::create_dir_all(root).map_err(words)?;
        let name: String = runner
            .given()
            .name
            .chars()
            .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
            .take(60)
            .collect();
        let base = format!("{}_{name}", crate::random::record::utc_stamp(at_unix));
        let mut n = 1;
        let folder = loop {
            let folder = root.join(if n == 1 {
                base.clone()
            } else {
                format!("{base}_{n}")
            });
            match std::fs::create_dir(&folder) {
                Ok(()) => break folder,
                Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => n += 1,
                Err(e) => return Err(words(e)),
            }
        };
        let given = &runner.given().raw;
        write_through(&folder.join(GIVEN), &given.to_string()).map_err(words)?;
        let mut record = SeriesRecord {
            folder,
            lines: 0,
            bytes: 0,
            last: String::new(),
            whole: Sha256::new(),
            decisions: 0,
            state: None,
        };
        let data = json!({"format": FORMAT, "name": runner.given().name, "source": "SIM",
                          "digest": crate::series::signing::series_digest(runner.given()),
                          "prepared": prepared.display().to_string()});
        record.append("opened", data, at_unix)?;
        record.save(runner, at_unix)?;
        Ok(record)
    }

    pub fn folder(&self) -> &Path {
        &self.folder
    }

    /// Write the runner's state and the decisions made since the last time. The state
    /// before it is deleted only once the record names the new one.
    pub fn save(&mut self, runner: &Runner, at_unix: f64) -> Result<(), String> {
        let new = runner.decisions().get(self.decisions..).unwrap_or(&[]);
        let text = runner.save().to_string();
        let file = format!("state-{}.json", self.lines + 1);
        let path = self.folder.join(&file);
        write_through(&path, &text).map_err(|e| format!("{}: {e}", path.display()))?;
        let data =
            json!({"decisions": new, "state": {"file": file, "sha256": hex(text.as_bytes())}});
        self.append("saved", data, at_unix)?;
        self.decisions = runner.decisions().len();
        if let Some(old) = self.state.replace(path) {
            // One that stays is named by an earlier line, and nothing reads it.
            let _ = std::fs::remove_file(old);
        }
        self.summarize(runner, at_unix);
        Ok(())
    }

    /// One that cannot be written costs the list a line and the series nothing.
    fn summarize(&self, runner: &Runner, at_unix: f64) {
        let given = runner.given();
        let summary = json!({"name": given.name, "design": given.design, "unit": given.unit,
                             "state": runner.state().name(), "outcome": runner.outcome(),
                             "put_down": runner.decisions().last().is_some_and(|d| d.rule == "put_down"),
                             "at_unix": at_unix});
        let part = self.folder.join("summary.part");
        let _ = write_through(&part, &summary.to_string())
            .and_then(|()| std::fs::rename(&part, self.folder.join(SUMMARY)));
    }

    /// Whether the file still holds what was written to it: a line added to another record, or
    /// to what is left of this one, would hide that it was changed.
    fn untouched(&self, path: &Path) -> Result<(), String> {
        if self.lines == 0 {
            return Ok(());
        }
        let held = std::fs::read(path).ok();
        let same = held
            .as_deref()
            .and_then(|b| b.get(..usize::try_from(self.bytes).ok()?))
            .is_some_and(|b| Sha256::digest(b) == self.whole.clone().finalize());
        if same {
            Ok(())
        } else {
            Err("it was changed or removed since the series last wrote to it".to_owned())
        }
    }

    /// One line. What a write cut short left behind is taken off first.
    pub fn append(&mut self, kind: &str, data: Value, at_unix: f64) -> Result<(), String> {
        let path = self.folder.join(RECORD);
        let body = json!({"n": self.lines + 1, "at_unix": at_unix, "kind": kind, "data": data,
                          "previous": self.last})
        .to_string();
        let sha = hex(body.as_bytes());
        let line = format!("{},\"sha256\":\"{sha}\"}}\n", &body[..body.len() - 1]);
        let write = || -> std::io::Result<()> {
            let mut f = std::fs::OpenOptions::new()
                .create(true)
                .truncate(false)
                .write(true)
                .open(&path)?;
            f.set_len(self.bytes)?;
            f.seek(std::io::SeekFrom::End(0))?;
            f.write_all(line.as_bytes())?;
            f.sync_data()
        };
        self.untouched(&path)
            .and_then(|()| write().map_err(|e| e.to_string()))
            .map_err(|e| format!("{}: {e}", path.display()))?;
        self.whole.update(line.as_bytes());
        self.lines += 1;
        self.bytes += line.len() as u64;
        self.last = sha;
        Ok(())
    }

    /// Read a series' folder and check every line and the state it names.
    pub fn open(folder: &Path) -> Result<Opened, Unreadable> {
        let path = folder.join(RECORD);
        let text = std::fs::read_to_string(&path).map_err(|e| unreadable(&path, e))?;
        let mut record = SeriesRecord {
            folder: folder.to_path_buf(),
            lines: 0,
            bytes: 0,
            last: String::new(),
            whole: Sha256::new(),
            decisions: 0,
            state: None,
        };
        let mut prepared = None;
        let mut state = None;
        // A last line without its end was being written as the service stopped.
        for line in text.split_inclusive('\n').filter(|l| l.ends_with('\n')) {
            let n = record.lines + 1;
            let bad = || altered(format!("Line {n} of {} was changed.", path.display()));
            let (body, sha) = line
                .trim_end_matches('\n')
                .strip_suffix("\"}")
                .and_then(|l| l.rsplit_once(",\"sha256\":\""))
                .ok_or_else(bad)?;
            let body = format!("{body}}}");
            let v: Map<String, Value> = serde_json::from_str(&body).map_err(|_| bad())?;
            if hex(body.as_bytes()) != sha || v["n"] != n || v["previous"] != record.last.as_str() {
                return Err(bad());
            }
            let data = &v["data"];
            match v["kind"].as_str() {
                Some("opened") if data["format"] == FORMAT => {
                    prepared = data["prepared"].as_str().map(PathBuf::from);
                }
                Some("saved") => {
                    record.decisions += data["decisions"].as_array().map_or(0, Vec::len);
                    state = Some(data["state"].clone());
                }
                _ => {}
            }
            record.lines = n;
            record.bytes += line.len() as u64;
            record.last = sha.to_owned();
            record.whole.update(line.as_bytes());
        }
        let (Some(prepared), Some(named)) = (prepared, state) else {
            return Err(unreadable(&path, "it holds no saved series"));
        };
        let file = folder.join(named["file"].as_str().unwrap_or("?"));
        let bytes = std::fs::read(&file).map_err(|_| {
            altered(format!(
                "The record's last line names {}, which is not there.",
                file.display()
            ))
        })?;
        if named["sha256"] != hex(&bytes).as_str() {
            return Err(altered(format!("{} was changed.", file.display())));
        }
        let state: Value = serde_json::from_slice(&bytes).map_err(|e| unreadable(&file, e))?;
        let given = folder.join(GIVEN);
        if read_json(&given).ok().as_ref() != Some(&state["given"]) {
            return Err(altered(format!(
                "{} is not the series the record is of.",
                given.display()
            )));
        }
        record.state = Some(file);
        Ok(Opened {
            record,
            state,
            prepared,
        })
    }
}
