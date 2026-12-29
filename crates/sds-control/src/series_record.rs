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
use std::fs::{File, TryLockError};
use std::io::{ErrorKind, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

/// The record's own format, in its first line.
pub const FORMAT: &str = "hertzforge-series-record/1";
pub const RECORD: &str = "record.jsonl";
/// The series as it was given.
pub const GIVEN: &str = "series.json";
/// What the series came to so far, for a list of the saved ones. No rule reads it and the
/// record does not cover it.
pub const SUMMARY: &str = "summary.json";
/// Held by the one service that has the series loaded. The system lets go of it when that
/// service dies.
pub const IN_USE: &str = "in-use.lock";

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

/// The lock on a series' folder; None on a disk that takes no locks.
type Lock = Option<Arc<File>>;

/// That a service has a series loaded, for as long as this is kept.
#[derive(Debug, Clone)]
pub struct InUse {
    lock: Lock,
    /// The record, open for as long as the series is loaded and read and written through this
    /// alone. On Windows nobody else can write to it, take its place or shut this service out of
    /// it meanwhile. One at a time has it, since a read and a write share its place in the file.
    record: Arc<Mutex<File>>,
}

impl InUse {
    /// Take the series in `folder`, which has a record, for this service.
    fn take(folder: &Path) -> Result<InUse, Unreadable> {
        InUse::with(InUse::lock(folder)?, folder, false)
    }

    /// The record in `folder`, a `new` one or the one there, beside the lock on the folder.
    fn with(lock: Lock, folder: &Path, new: bool) -> Result<InUse, Unreadable> {
        let path = folder.join(RECORD);
        let mut open = File::options();
        open.read(true).write(true).create_new(new);
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            const FILE_SHARE_READ: u32 = 1;
            open.share_mode(FILE_SHARE_READ);
        }
        let file = free(&path, || open.open(&path)).map_err(|e| Unreadable {
            reason: "record_unreadable",
            message: format!("{} cannot be opened to go on with: {e}.", path.display()),
        })?;
        let record = Arc::new(Mutex::new(file));
        Ok(InUse { lock, record })
    }

    fn record(&self) -> MutexGuard<'_, File> {
        self.record.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn lock(folder: &Path) -> Result<Lock, Unreadable> {
        let path = folder.join(IN_USE);
        let mut open = File::options();
        open.create(true).truncate(false).write(true);
        let file = free(&path, || open.open(&path)).map_err(|e| unreadable(&path, e))?;
        match file.try_lock() {
            Ok(()) => Ok(Some(Arc::new(file))),
            Err(TryLockError::WouldBlock) => Err(Unreadable {
                reason: "series_in_use",
                message: "Another control service has this series loaded. Put it down there, or \
                          stop that service, before taking it up here."
                    .to_owned(),
            }),
            Err(TryLockError::Error(_)) => Ok(None),
        }
    }
}

/// A series' folder, open for writing.
#[derive(Debug)]
pub struct SeriesRecord {
    folder: PathBuf,
    /// None when the folder was only looked at.
    in_use: Option<InUse>,
    /// The lines last tried, written or not.
    tried: String,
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
/// the one written, and a digest would then not be the same after a restart, so each is
/// written and read until it no longer changes. Some go back and forth between two, and
/// of those the lower is taken: whichever of them a file holds, the same one is read.
pub fn settled(mut v: Value) -> Result<Value, String> {
    match &mut v {
        Value::Array(a) => {
            for e in a {
                *e = settled(e.take())?;
            }
        }
        Value::Object(o) => {
            for (_, e) in o.iter_mut() {
                *e = settled(e.take())?;
            }
        }
        Value::Number(n) if n.is_f64() => return settled_number(n),
        _ => {}
    }
    Ok(v)
}

fn settled_number(n: &serde_json::Number) -> Result<Value, String> {
    let mut seen = vec![Value::Number(n.clone())];
    for _ in 0..16 {
        let last = &seen[seen.len() - 1];
        let back: Value = serde_json::from_str(&last.to_string()).map_err(|e| e.to_string())?;
        if let Some(from) = seen.iter().position(|s| *s == back) {
            let low = |a: &Value, b: &Value| {
                let f = |v: &Value| v.as_f64().unwrap_or(0.0);
                f(a).total_cmp(&f(b))
            };
            return Ok(seen.drain(from..).min_by(low).unwrap_or(back));
        }
        seen.push(back);
    }
    Err("it has a number that does not read back as it is written".to_owned())
}

/// Do `act` on the file at `path`. A file another program holds is an error like any other and is
/// not waited for: nothing here may hold up a stop. A debug build can say one is held.
fn free<T>(path: &Path, act: impl FnOnce() -> std::io::Result<T>) -> std::io::Result<T> {
    #[cfg(debug_assertions)]
    held_for_a_test::ask(path)?;
    #[cfg(not(debug_assertions))]
    let _ = path;
    act()
}

/// A JSON file, [`settled`].
pub fn read_json(path: &Path) -> Result<Value, String> {
    let words = |e: String| format!("{}: {e}", path.display());
    let text = std::fs::read_to_string(path).map_err(|e| words(e.to_string()))?;
    let v = serde_json::from_str(&text).map_err(|e| words(e.to_string()))?;
    settled(v).map_err(words)
}

/// The bytes of the open record `file`, from its start.
fn whole(file: &mut File) -> std::io::Result<Vec<u8>> {
    let mut held = Vec::new();
    file.rewind()?;
    file.read_to_end(&mut held)?;
    Ok(held)
}

/// Whether `path` still leads to the open `file`. One that was removed, or that another file took
/// the place of, would take lines that nobody can read.
#[cfg(unix)]
fn still_at(file: &File, path: &Path) -> std::io::Result<bool> {
    use std::os::unix::fs::MetadataExt;
    let there = match std::fs::metadata(path) {
        Ok(m) => m,
        Err(e) if e.kind() == ErrorKind::NotFound => return Ok(false),
        Err(e) => return Err(e),
    };
    let ours = file.metadata()?;
    Ok((ours.dev(), ours.ino()) == (there.dev(), there.ino()))
}

/// On Windows an open record cannot be removed, renamed or replaced.
#[cfg(not(unix))]
fn still_at(_: &File, _: &Path) -> std::io::Result<bool> {
    Ok(true)
}

fn write_through(path: &Path, text: &str) -> std::io::Result<()> {
    let mut f = free(path, || File::create(path))?;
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
                Err(e) if e.kind() == ErrorKind::AlreadyExists => n += 1,
                Err(e) => return Err(words(e)),
            }
        };
        let started = InUse::lock(&folder)
            .map_err(|e| e.message)
            .and_then(|lock| {
                let given = runner.given().raw.to_string();
                write_through(&folder.join(GIVEN), &given).map_err(words)?;
                let in_use = InUse::with(lock, &folder, true).map_err(|e| e.message)?;
                let mut record = SeriesRecord::empty(folder.clone(), Some(in_use));
                let data = json!({"format": FORMAT, "name": runner.given().name, "source": "SIM",
                                  "digest": crate::series::signing::series_digest(runner.given()),
                                  "prepared": prepared.display().to_string()});
                record.save_after(Some(("opened", data)), runner, at_unix)?;
                Ok(record)
            });
        if started.is_err() {
            // Made here a moment ago, and it holds no series.
            let _ = std::fs::remove_dir_all(&folder);
        }
        started
    }

    fn empty(folder: PathBuf, in_use: Option<InUse>) -> SeriesRecord {
        SeriesRecord {
            folder,
            in_use,
            tried: String::new(),
            lines: 0,
            bytes: 0,
            last: String::new(),
            whole: Sha256::new(),
            decisions: 0,
            state: None,
        }
    }

    /// This service's hold on the series, for taking the same one up again.
    pub fn in_use(&self) -> Option<InUse> {
        self.in_use.clone()
    }

    pub fn folder(&self) -> &Path {
        &self.folder
    }

    /// Write the runner's state and the decisions made since the last time. The state
    /// before it is deleted only once the record names the new one.
    pub fn save(&mut self, runner: &Runner, at_unix: f64) -> Result<(), String> {
        self.save_after(None, runner, at_unix)
    }

    /// [`SeriesRecord::save`], with the line `first` before it: both are written, or neither.
    pub fn save_after(
        &mut self,
        first: Option<(&str, Value)>,
        runner: &Runner,
        at_unix: f64,
    ) -> Result<(), String> {
        let new = runner.decisions().get(self.decisions..).unwrap_or(&[]);
        let text = runner.save().to_string();
        let file = format!("state-{}.json", self.lines + 1 + u64::from(first.is_some()));
        let path = self.folder.join(&file);
        write_through(&path, &text).map_err(|e| format!("{}: {e}", path.display()))?;
        let data =
            json!({"decisions": new, "state": {"file": file, "sha256": hex(text.as_bytes())}});
        let lines: Vec<(&str, Value)> = first.into_iter().chain([("saved", data)]).collect();
        self.add(&lines, at_unix)?;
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
        let _ = write_through(&part, &summary.to_string()).and_then(|()| {
            let to = self.folder.join(SUMMARY);
            free(&to, || std::fs::rename(&part, &to))
        });
    }

    /// Whether the file holds what was written to it and nothing of anybody else: a line added
    /// to another record would hide that it was changed. `true` when this service's last write
    /// was cut short and left something behind.
    fn untouched(&self, file: &mut File) -> Result<bool, String> {
        // Not read is not changed.
        let read = still_at(file, &self.folder.join(RECORD)).and_then(|there| {
            if there {
                whole(file)
            } else {
                Ok(Vec::new())
            }
        });
        let held = read.map_err(|e| e.to_string())?;
        let mine = usize::try_from(self.bytes)
            .ok()
            .and_then(|n| held.split_at_checked(n))
            .filter(|(b, _)| Sha256::digest(b) == self.whole.clone().finalize());
        match mine {
            Some((_, more)) if self.tried.as_bytes().starts_with(more) => Ok(!more.is_empty()),
            Some(_) => Err("somebody else wrote to it since the series last did".to_owned()),
            None => Err("it was changed or removed since the series last wrote to it".to_owned()),
        }
    }

    /// One line. What a write cut short left behind is taken off first.
    pub fn append(&mut self, kind: &str, data: Value, at_unix: f64) -> Result<(), String> {
        self.add(&[(kind, data)], at_unix)
    }

    fn add(&mut self, new: &[(&str, Value)], at_unix: f64) -> Result<(), String> {
        let path = self.folder.join(RECORD);
        let words = |e: String| format!("{}: {e}", path.display());
        let Some(in_use) = self.in_use.clone() else {
            return Err(words("the series was only looked at".to_owned()));
        };
        let mut file = in_use.record();
        let cut_short = self.untouched(&mut file).map_err(words)?;
        let (mut last, mut text) = (self.last.clone(), String::new());
        for (n, (kind, data)) in (self.lines + 1..).zip(new) {
            let body = json!({"n": n, "at_unix": at_unix, "kind": kind, "data": data,
                              "previous": last})
            .to_string();
            last = hex(body.as_bytes());
            text += &format!("{},\"sha256\":\"{last}\"}}\n", &body[..body.len() - 1]);
        }
        self.tried.clone_from(&text);
        let mut write = || -> std::io::Result<()> {
            if cut_short {
                file.set_len(self.bytes)?;
            }
            file.seek(SeekFrom::Start(self.bytes))?;
            file.write_all(text.as_bytes())?;
            file.sync_data()
        };
        write().map_err(|e| words(e.to_string()))?;
        self.whole.update(text.as_bytes());
        self.lines += new.len() as u64;
        self.bytes += text.len() as u64;
        self.last = last;
        Ok(())
    }

    /// What a series' folder holds, only to look at it: nothing is written, and a service that
    /// has the series loaded keeps it.
    pub fn look(folder: &Path) -> Result<Opened, Unreadable> {
        let path = SeriesRecord::path(folder)?;
        let held = free(&path, || std::fs::read(&path)).map_err(|e| unreadable(&path, e))?;
        SeriesRecord::read(folder, None, held)
    }

    /// The record in `folder`, which has one.
    fn path(folder: &Path) -> Result<PathBuf, Unreadable> {
        let path = folder.join(RECORD);
        if path.is_file() {
            Ok(path)
        } else {
            Err(unreadable(&path, "it is not there"))
        }
    }

    /// Read a series' folder and check every line and the state it names. `mine` is this
    /// service's own hold on it, when it has the series loaded already.
    pub fn open(folder: &Path, mine: Option<InUse>) -> Result<Opened, Unreadable> {
        let path = SeriesRecord::path(folder)?;
        let cannot = |e| unreadable(&path, e);
        let in_use = match mine {
            Some(m) if still_at(&m.record(), &path).map_err(cannot)? => m,
            Some(m) => InUse::with(m.lock, folder, false)?,
            None => InUse::take(folder)?,
        };
        let held = whole(&mut in_use.record()).map_err(cannot)?;
        SeriesRecord::read(folder, Some(in_use), held)
    }

    /// Check every line of the record that `held` is, and the state it names.
    fn read(folder: &Path, in_use: Option<InUse>, held: Vec<u8>) -> Result<Opened, Unreadable> {
        let path = folder.join(RECORD);
        let text = String::from_utf8(held).map_err(|e| unreadable(&path, e))?;
        let mut record = SeriesRecord::empty(folder.to_path_buf(), in_use);
        let mut prepared = None;
        let mut state = None;
        // A last line without its end was being written as the service stopped.
        for line in text.split_inclusive('\n') {
            if !line.ends_with('\n') {
                record.tried = line.to_owned();
                continue;
            }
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
        let bytes = free(&file, || std::fs::read(&file)).map_err(|e| {
            if e.kind() != ErrorKind::NotFound {
                return unreadable(&file, e);
            }
            altered(format!(
                "The record's last line names {}, which is not there.",
                file.display()
            ))
        })?;
        if named["sha256"] != hex(&bytes).as_str() {
            return Err(altered(format!("{} was changed.", file.display())));
        }
        let state = serde_json::from_slice(&bytes).map_err(|e| unreadable(&file, e))?;
        // As the series was read: the neighbor of a number that never settles is that number.
        let state = settled(state).map_err(|e| unreadable(&file, e))?;
        let given = folder.join(GIVEN);
        if let Err(e) = free(&given, || File::open(&given)) {
            if e.kind() != ErrorKind::NotFound {
                return Err(unreadable(&given, e));
            }
        }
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

/// Test only: files that another program is said to hold, as Windows says it. Built into debug
/// builds only.
#[cfg(debug_assertions)]
#[doc(hidden)]
pub mod held_for_a_test {
    use std::collections::HashMap;
    use std::path::{Path, PathBuf};
    use std::sync::{Mutex, MutexGuard, PoisonError};

    /// How many more times each file, or any file of a folder, is found held.
    static HELD: Mutex<Option<HashMap<PathBuf, u32>>> = Mutex::new(None);

    fn held() -> MutexGuard<'static, Option<HashMap<PathBuf, u32>>> {
        HELD.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Hold `path`, a file or a folder's files, for the next `times`.
    pub fn hold(path: &Path, times: u32) {
        held()
            .get_or_insert_default()
            .insert(path.to_owned(), times);
    }

    /// How many times are left.
    pub fn left(path: &Path) -> u32 {
        let of = held();
        of.as_ref()
            .and_then(|h| h.get(path).copied())
            .unwrap_or_default()
    }

    pub(super) fn ask(path: &Path) -> std::io::Result<()> {
        let mut all = held();
        let on = [Some(path), path.parent()];
        for at in on.into_iter().flatten() {
            let n = all.as_mut().and_then(|h| h.get_mut(at));
            if let Some(n) = n.filter(|n| **n > 0) {
                *n -= 1;
                return Err(std::io::Error::from_raw_os_error(32));
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::held_for_a_test::{hold, left};
    use super::*;

    fn record(name: &str) -> SeriesRecord {
        let name = format!("series-record-{name}-{}", std::process::id());
        let folder = std::env::temp_dir().join(name);
        std::fs::remove_dir_all(&folder).ok();
        std::fs::create_dir_all(&folder).unwrap();
        let in_use = InUse::with(InUse::lock(&folder).unwrap(), &folder, true).unwrap();
        let mut r = SeriesRecord::empty(folder, Some(in_use));
        line(&mut r).unwrap();
        r
    }

    /// Wait until no lock is left on a series that was put down. On macOS a program that another
    /// test starts has a copy of every open file until it has begun, and the lock with it.
    fn let_go(folder: &Path) {
        let file = File::options()
            .write(true)
            .open(folder.join(IN_USE))
            .unwrap();
        let started = std::time::Instant::now();
        while let Err(e) = file.try_lock() {
            assert!(matches!(e, TryLockError::WouldBlock), "{e}");
            assert!(started.elapsed().as_secs() < 10, "still locked");
            std::thread::sleep(std::time::Duration::from_millis(1));
        }
        // By name: closed, it would stay locked for as long as such a copy is open.
        file.unlock().unwrap();
    }

    fn line(r: &mut SeriesRecord) -> Result<(), String> {
        r.append("saved", json!({}), 1.0)
    }

    fn lines(r: &SeriesRecord) -> usize {
        let text = std::fs::read_to_string(r.folder.join(RECORD)).unwrap();
        text.lines().count()
    }

    /// Read as text, this number and its neighbor turn into each other for ever. It is one a stored
    /// model held: the model was then on no list of the series board.
    #[test]
    fn a_number_that_never_settles_reads_the_same_whichever_way_a_file_holds_it() {
        let (a, b) = ("-2.391738419532595e-9", "-2.3917384195325952e-9");
        let read = |t: &str| settled(serde_json::from_str(&format!("{{\"s\":[{t}, 1]}}")).unwrap());
        let one = read(a).unwrap();
        assert_eq!(one, read(b).unwrap());
        let again = serde_json::from_str(&one.to_string()).unwrap();
        assert_eq!(settled(again).unwrap(), one, "written and read again");
        assert_eq!(one["s"][1], json!(1));
    }

    /// A program that would hold the record from being opened again stops no series that is loaded:
    /// it is not opened again.
    #[test]
    fn a_loaded_series_is_written_whoever_would_hold_its_record() {
        let mut r = record("held");
        let path = r.folder.join(RECORD);
        hold(&path, u32::MAX);
        line(&mut r).unwrap();
        assert_eq!(left(&path), u32::MAX, "it was opened again");
        assert_eq!(lines(&r), 2);
        let folder = r.folder.clone();
        drop(r);
        std::fs::remove_dir_all(&folder).ok();
    }

    /// One held as the series is taken up is refused at once, in the system's own words and not as
    /// one that was changed. Nothing of the series is kept from the next try.
    #[test]
    fn a_record_another_program_holds_is_refused_at_once_with_the_systems_reason() {
        let r = record("held-first");
        let (folder, path) = (r.folder.clone(), r.folder.join(RECORD));
        drop(r);
        let_go(&folder);
        hold(&path, u32::MAX);
        let e = InUse::take(&folder).unwrap_err();
        assert_eq!(e.reason, "record_unreadable");
        assert!(e.message.contains("os error 32"), "{}", e.message);
        assert_eq!(left(&path), u32::MAX - 1, "it was tried once");
        hold(&path, 0);
        let_go(&folder);
        InUse::take(&folder).unwrap();
        std::fs::remove_dir_all(&folder).ok();
    }

    /// A record nobody can get at is not one that was changed.
    #[cfg(unix)]
    #[test]
    fn a_record_that_cannot_be_read_is_not_called_changed() {
        let mut r = record("unread");
        let aside = r.folder.with_extension("aside");
        std::fs::rename(&r.folder, &aside).unwrap();
        std::os::unix::fs::symlink(&r.folder, &r.folder).unwrap();
        let e = line(&mut r).unwrap_err();
        std::fs::remove_file(&r.folder).unwrap();
        assert!(!e.contains("changed"), "{e}");
        std::fs::rename(&aside, &r.folder).unwrap();
        line(&mut r).unwrap();
        assert_eq!(lines(&r), 2);
        std::fs::remove_dir_all(&r.folder).ok();
    }

    /// An open file that was removed or replaced still takes lines, which nobody would read.
    #[cfg(unix)]
    #[test]
    fn a_record_that_was_replaced_takes_no_line() {
        let mut r = record("replaced");
        let path = r.folder.join(RECORD);
        let copy = r.folder.join("copy");
        std::fs::copy(&path, &copy).unwrap();
        std::fs::rename(&copy, &path).unwrap();
        let e = line(&mut r).unwrap_err();
        assert!(e.contains("changed or removed"), "{e}");
        assert_eq!(lines(&r), 1);
        std::fs::remove_file(&path).unwrap();
        assert!(line(&mut r).is_err());
        std::fs::remove_dir_all(&r.folder).ok();
    }

    /// Whatever stands behind what this service wrote is somebody's, unless it is what a write
    /// of its own left.
    #[test]
    fn only_what_this_services_own_write_left_is_taken_off() {
        let mut r = record("longer");
        let path = r.folder.join(RECORD);
        let mine = std::fs::read_to_string(&path).unwrap();
        // Through the open file: on Windows nobody else can write to it.
        let file = r.in_use().unwrap();
        let more = |t: &str| {
            let mut file = file.record();
            file.set_len(0).unwrap();
            file.rewind().unwrap();
            file.write_all(format!("{mine}{t}").as_bytes()).unwrap();
        };
        for theirs in ["{\"n\":2}\n", "{\"n\":2", "\n"] {
            more(theirs);
            let e = line(&mut r).unwrap_err();
            assert!(e.contains("somebody else"), "{e}");
            let left = std::fs::read_to_string(&path).unwrap();
            assert_eq!(left, format!("{mine}{theirs}"));
        }
        more("");
        // As a write that failed part of the way, or at its very end, leaves it.
        r.tried = "{\"n\":2, a whole line}\n".to_owned();
        for part in [5, r.tried.len()] {
            more(&r.tried[..part]);
            assert_eq!(r.untouched(&mut file.record()), Ok(true));
        }
        line(&mut r).unwrap();
        assert_eq!(lines(&r), 2);
        let folder = r.folder.clone();
        drop((r, file));
        std::fs::remove_dir_all(&folder).ok();
    }

    #[test]
    fn a_series_is_one_services_at_a_time() {
        let r = record("one-service");
        let e = InUse::take(&r.folder).unwrap_err();
        assert_eq!(e.reason, "series_in_use");
        assert!(e.message.contains("Another control service"));
        // Its own hold goes on to the record that takes this one's place.
        let kept = r.in_use();
        let folder = r.folder.clone();
        drop(r);
        assert!(InUse::take(&folder).is_err());
        drop(kept);
        let_go(&folder);
        InUse::take(&folder).unwrap();
        std::fs::remove_dir_all(&folder).ok();
    }

    /// The same with a file really held: open for reading and shared with readers only, as a
    /// copy made by the system has it. A series that is loaded cannot be held so, nor its record
    /// changed or taken away, and everybody may read it.
    #[cfg(windows)]
    #[test]
    fn a_loaded_series_keeps_its_record_from_a_copy_on_windows() {
        use std::os::windows::fs::OpenOptionsExt;
        const FILE_SHARE_READ: u32 = 1;
        let mut r = record("copied");
        let path = r.folder.join(RECORD);
        let hold_file = |path: &Path| {
            let mut o = std::fs::OpenOptions::new();
            o.read(true).share_mode(FILE_SHARE_READ).open(path)
        };
        assert_eq!(hold_file(&path).unwrap_err().raw_os_error(), Some(32));
        assert!(std::fs::write(&path, "").is_err());
        assert!(std::fs::remove_file(&path).is_err());
        assert!(std::fs::rename(&path, r.folder.join("other")).is_err());
        line(&mut r).unwrap();
        assert_eq!(lines(&r), 2);

        // Held before the series is taken up, it refuses that.
        let folder = r.folder.clone();
        drop(r);
        let file = hold_file(&path).unwrap();
        let e = InUse::take(&folder).unwrap_err();
        assert_eq!(e.reason, "record_unreadable");
        assert!(e.message.contains("os error 32"), "{}", e.message);
        drop(file);
        InUse::take(&folder).unwrap();

        // The same for a state file, which a save tried again writes over.
        let state = folder.join("state-4.json");
        std::fs::write(&state, "{").unwrap();
        let file = hold_file(&state).unwrap();
        let e = write_through(&state, "{}").unwrap_err();
        assert_eq!(e.raw_os_error(), Some(32));
        drop(file);
        write_through(&state, "{}").unwrap();
        assert_eq!(std::fs::read_to_string(&state).unwrap(), "{}");
        std::fs::remove_dir_all(&folder).ok();
    }
}
