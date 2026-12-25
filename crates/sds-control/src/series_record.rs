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
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

/// How long a save, or taking a series up, waits in all for a file another program holds.
const HELD_FOR: Duration = Duration::from_millis(500);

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

/// That a service has a series loaded, for as long as this is kept.
#[derive(Debug, Clone)]
pub struct InUse(
    /// None on a disk that takes no locks.
    #[allow(dead_code)]
    Option<Arc<File>>,
);

impl InUse {
    /// Take the series in `folder` for this service.
    fn take(folder: &Path, until: Instant) -> Result<InUse, Unreadable> {
        let path = folder.join(IN_USE);
        let mut open = File::options();
        open.create(true).truncate(false).write(true);
        let file =
            while_held(&path, until, || open.open(&path)).map_err(|e| unreadable(&path, e))?;
        loop {
            match file.try_lock() {
                Ok(()) => return Ok(InUse(Some(Arc::new(file)))),
                // A service that has just died or put the series down lets go in a moment.
                Err(TryLockError::WouldBlock) if Instant::now() < until => {
                    std::thread::sleep(Duration::from_millis(5));
                }
                Err(TryLockError::WouldBlock) => {
                    return Err(Unreadable {
                        reason: "series_in_use",
                        message: "Another control service has this series loaded. Put it down \
                                  there, or stop that service, before taking it up here."
                            .to_owned(),
                    })
                }
                Err(TryLockError::Error(_)) => return Ok(InUse(None)),
            }
        }
    }
}

/// A series' folder, open for writing.
#[derive(Debug)]
pub struct SeriesRecord {
    folder: PathBuf,
    in_use: InUse,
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

/// Whether `e` says that another program has the file open and does not share it. On Windows a
/// backup or a virus scanner does so while it copies a file (os errors 32 and 33).
fn is_held(e: &std::io::Error) -> bool {
    cfg!(any(windows, debug_assertions)) && matches!(e.raw_os_error(), Some(32 | 33))
}

/// Do `act`, again and again until `until` while another program holds its file. Whatever else
/// goes wrong is answered at once.
fn while_held<T>(
    path: &Path,
    until: Instant,
    mut act: impl FnMut() -> std::io::Result<T>,
) -> std::io::Result<T> {
    loop {
        #[cfg(debug_assertions)]
        let done = held_for_a_test::ask(path).and_then(|()| act());
        #[cfg(not(debug_assertions))]
        let done = {
            let _ = path;
            act()
        };
        match done {
            Err(e) if is_held(&e) && Instant::now() < until => {
                std::thread::sleep(Duration::from_millis(5));
            }
            done => return done,
        }
    }
}

/// A JSON file, [`settled`].
pub fn read_json(path: &Path) -> Result<Value, String> {
    let words = |e: String| format!("{}: {e}", path.display());
    let text = std::fs::read_to_string(path).map_err(|e| words(e.to_string()))?;
    let v = serde_json::from_str(&text).map_err(|e| words(e.to_string()))?;
    settled(v).map_err(words)
}

fn write_through(path: &Path, text: &str, until: Instant) -> std::io::Result<()> {
    let mut f = while_held(path, until, || File::create(path))?;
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
        let until = Instant::now() + HELD_FOR;
        let started = InUse::take(&folder, until)
            .map_err(|e| e.message)
            .and_then(|in_use| {
                let given = runner.given().raw.to_string();
                write_through(&folder.join(GIVEN), &given, until).map_err(words)?;
                let mut record = SeriesRecord::empty(folder.clone(), in_use);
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

    fn empty(folder: PathBuf, in_use: InUse) -> SeriesRecord {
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
    pub fn in_use(&self) -> InUse {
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
        let until = Instant::now() + HELD_FOR;
        write_through(&path, &text, until).map_err(|e| format!("{}: {e}", path.display()))?;
        let data =
            json!({"decisions": new, "state": {"file": file, "sha256": hex(text.as_bytes())}});
        let lines: Vec<(&str, Value)> = first.into_iter().chain([("saved", data)]).collect();
        self.add(&lines, at_unix, until)?;
        self.decisions = runner.decisions().len();
        if let Some(old) = self.state.replace(path) {
            // One that stays is named by an earlier line, and nothing reads it.
            let _ = std::fs::remove_file(old);
        }
        self.summarize(runner, at_unix, until);
        Ok(())
    }

    /// One that cannot be written costs the list a line and the series nothing.
    fn summarize(&self, runner: &Runner, at_unix: f64, until: Instant) {
        let given = runner.given();
        let summary = json!({"name": given.name, "design": given.design, "unit": given.unit,
                             "state": runner.state().name(), "outcome": runner.outcome(),
                             "put_down": runner.decisions().last().is_some_and(|d| d.rule == "put_down"),
                             "at_unix": at_unix});
        let part = self.folder.join("summary.part");
        let _ = write_through(&part, &summary.to_string(), until).and_then(|()| {
            let to = self.folder.join(SUMMARY);
            while_held(&to, until, || std::fs::rename(&part, &to))
        });
    }

    /// Whether the file holds what was written to it and nothing of anybody else: a line added
    /// to another record would hide that it was changed. `true` when this service's last write
    /// was cut short and left something behind.
    fn untouched(&self, path: &Path, until: Instant) -> Result<bool, String> {
        let held = match while_held(path, until, || std::fs::read(path)) {
            Ok(b) => b,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Vec::new(),
            // Not read is not changed.
            Err(e) => return Err(e.to_string()),
        };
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
        self.add(&[(kind, data)], at_unix, Instant::now() + HELD_FOR)
    }

    fn add(&mut self, new: &[(&str, Value)], at_unix: f64, until: Instant) -> Result<(), String> {
        let path = self.folder.join(RECORD);
        let words = |e: String| format!("{}: {e}", path.display());
        let cut_short = self.untouched(&path, until).map_err(words)?;
        let (mut last, mut text) = (self.last.clone(), String::new());
        for (n, (kind, data)) in (self.lines + 1..).zip(new) {
            let body = json!({"n": n, "at_unix": at_unix, "kind": kind, "data": data,
                              "previous": last})
            .to_string();
            last = hex(body.as_bytes());
            text += &format!("{},\"sha256\":\"{last}\"}}\n", &body[..body.len() - 1]);
        }
        self.tried.clone_from(&text);
        let write = || -> std::io::Result<()> {
            if cut_short {
                let mut open = File::options();
                while_held(&path, until, || open.write(true).open(&path))?.set_len(self.bytes)?;
            }
            let mut open = File::options();
            let mut f = while_held(&path, until, || open.create(true).append(true).open(&path))?;
            f.write_all(text.as_bytes())?;
            f.sync_data()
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
        SeriesRecord::open(folder, Some(InUse(None)))
    }

    /// Read a series' folder and check every line and the state it names. `mine` is this
    /// service's own hold on it, when it has the series loaded already.
    pub fn open(folder: &Path, mine: Option<InUse>) -> Result<Opened, Unreadable> {
        let path = folder.join(RECORD);
        let until = Instant::now() + HELD_FOR;
        if !path.is_file() {
            return Err(unreadable(&path, "it is not there"));
        }
        let in_use = match mine {
            Some(m) => m,
            None => InUse::take(folder, until)?,
        };
        let until = Instant::now() + HELD_FOR;
        let text = while_held(&path, until, || std::fs::read_to_string(&path))
            .map_err(|e| unreadable(&path, e))?;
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
        let bytes = while_held(&file, until, || std::fs::read(&file)).map_err(|e| {
            if is_held(&e) {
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
        let state: Value = serde_json::from_slice(&bytes).map_err(|e| unreadable(&file, e))?;
        let given = folder.join(GIVEN);
        if let Err(e) = while_held(&given, until, || File::open(&given)) {
            if is_held(&e) {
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
        let in_use = InUse::take(&folder, Instant::now()).unwrap();
        let mut r = SeriesRecord::empty(folder, in_use);
        line(&mut r).unwrap();
        r
    }

    fn line(r: &mut SeriesRecord) -> Result<(), String> {
        r.append("saved", json!({}), 1.0)
    }

    fn lines(r: &SeriesRecord) -> usize {
        let text = std::fs::read_to_string(r.folder.join(RECORD)).unwrap();
        text.lines().count()
    }

    /// A backup that copies the record for a moment costs the series nothing; one that keeps it
    /// is said, nothing is written, and the next save goes on from there.
    #[test]
    fn a_record_another_program_holds_is_waited_for_a_short_time_and_then_refused() {
        let mut r = record("held");
        let path = r.folder.join(RECORD);
        hold(&path, 4);
        line(&mut r).unwrap();
        assert_eq!((left(&path), lines(&r)), (0, 2));

        hold(&path, u32::MAX);
        let from = Instant::now();
        let e = line(&mut r).unwrap_err();
        let took = from.elapsed();
        hold(&path, 0);
        assert!(e.contains("os error 32") && !e.contains("changed"), "{e}");
        assert!(took >= HELD_FOR && took < HELD_FOR * 10, "{took:?}");
        assert_eq!(lines(&r), 2, "nothing was written");
        line(&mut r).unwrap();
        assert_eq!(lines(&r), 3);
        std::fs::remove_dir_all(&r.folder).ok();
    }

    #[test]
    fn what_no_wait_can_mend_is_answered_at_once_and_not_called_a_change() {
        let mut tries = 0;
        let e = while_held(Path::new("none"), Instant::now() + HELD_FOR, || {
            tries += 1;
            Err::<(), _>(std::io::Error::from(std::io::ErrorKind::PermissionDenied))
        });
        assert!(e.is_err());
        assert_eq!(tries, 1);

        // A folder in the record's place cannot be read as a file on any system.
        let mut r = record("unread");
        let path = r.folder.join(RECORD);
        std::fs::remove_file(&path).unwrap();
        std::fs::create_dir(&path).unwrap();
        let e = line(&mut r).unwrap_err();
        assert!(!e.contains("changed"), "{e}");
        std::fs::remove_dir_all(&r.folder).ok();
    }

    /// Whatever stands behind what this service wrote is somebody's, unless it is what a write
    /// of its own left.
    #[test]
    fn only_what_this_services_own_write_left_is_taken_off() {
        let mut r = record("longer");
        let path = r.folder.join(RECORD);
        let mine = std::fs::read_to_string(&path).unwrap();
        let more = |t: &str| std::fs::write(&path, format!("{mine}{t}")).unwrap();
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
            assert_eq!(r.untouched(&path, Instant::now()), Ok(true));
        }
        line(&mut r).unwrap();
        assert_eq!(lines(&r), 2);
        std::fs::remove_dir_all(&r.folder).ok();
    }

    #[test]
    fn a_series_is_one_services_at_a_time() {
        let r = record("one-service");
        let now = || Instant::now() + Duration::from_millis(20);
        let e = InUse::take(&r.folder, now()).unwrap_err();
        assert_eq!(e.reason, "series_in_use");
        assert!(e.message.contains("Another control service"));
        // Its own hold goes on to the record that takes this one's place.
        let kept = r.in_use();
        let folder = r.folder.clone();
        drop(r);
        assert!(InUse::take(&folder, now()).is_err());
        drop(kept);
        InUse::take(&folder, now()).unwrap();
        std::fs::remove_dir_all(&folder).ok();
    }

    /// The same with a file really held: open for reading and shared with readers only, as a
    /// copy made by the system has it.
    #[cfg(windows)]
    #[test]
    fn a_record_a_copy_holds_on_windows_is_waited_for() {
        use std::os::windows::fs::OpenOptionsExt;
        const FILE_SHARE_READ: u32 = 1;
        let mut r = record("copied");
        let path = r.folder.join(RECORD);
        let hold_file = |path: &Path| {
            let mut o = std::fs::OpenOptions::new();
            o.read(true).share_mode(FILE_SHARE_READ).open(path).unwrap()
        };
        let hold = || hold_file(&path);
        let file = hold();
        let letting_go = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(100));
            drop(file);
        });
        line(&mut r).unwrap();
        letting_go.join().unwrap();
        assert_eq!(lines(&r), 2);

        let file = hold();
        let e = line(&mut r).unwrap_err();
        assert!(e.contains("os error 32"), "{e}");
        drop(file);
        line(&mut r).unwrap();
        assert_eq!(lines(&r), 3);

        // The same for a state file, which a save tried again writes over.
        let state = r.folder.join("state-4.json");
        std::fs::write(&state, "{").unwrap();
        let file = hold_file(&state);
        let short = || Instant::now() + Duration::from_millis(50);
        let e = write_through(&state, "{}", short()).unwrap_err();
        assert_eq!(e.raw_os_error(), Some(32));
        drop(file);
        write_through(&state, "{}", short()).unwrap();
        assert_eq!(std::fs::read_to_string(&state).unwrap(), "{}");
        std::fs::remove_dir_all(&r.folder).ok();
    }
}
