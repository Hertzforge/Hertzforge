//! The service's register of holds (`docs/article-model.md`): every hold a check of a stored
//! model raised, until a person has answered it.
//!
//! What changed is the article on its setup, so a hold is met by every start on that setup that
//! would not identify it anew: with any folder of the measurement, with another measurement, or
//! with a saved identification set. A model's ledger is beside its folder and knows nothing of
//! the others. The register is under the service's own data root, one file for each measurement.
//!
//! A hold of a Model Finder run is kept here too, in a file named by its run: it was raised on an
//! article on its setup, and there is a model of it only when the run has ended.

use crate::protocol::{ErrorCode, MethodError};
use crate::random::record::{drive_rows, input_rows};
use hertzforge_article_model::holds::{Answer, Held, Register, Use};
use hertzforge_article_model::ledger::Entry;
use hertzforge_article_model::{sha256, ArticleModel};
use hertzforge_capture::write_atomic;
use hertzforge_channel_table::{Channel, ChannelTable};
use std::fs::File;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

/// The simulator's kind.
const SIM: &str = "sim";
/// The register's folder under the data root.
pub const FOLDER: &str = "model_holds";
/// The register's file of one measurement.
#[derive(Debug, Clone, PartialEq)]
pub struct Holds {
    root: PathBuf,
    /// The hexadecimal digest that names the measurement; empty for a setup alone.
    key: String,
    /// The channels of the setup in front ([`channels_of`]).
    pub channels: Vec<String>,
}

/// Holds that the register could not take. While there is one, nothing starts from any
/// stored model, and nothing is driven on its channels ([`Holds::may_drive`]). The lock is
/// held over every change of the register too.
static WAITING: Mutex<Vec<(Holds, Held)>> = Mutex::new(Vec::new());

/// Whether the holds that wait are being tried again. It changes under their lock.
static TRYING: AtomicBool = AtomicBool::new(false);
/// How long between two tries.
const AGAIN: Duration = Duration::from_secs(2);

fn waiting() -> MutexGuard<'static, Vec<(Holds, Held)>> {
    WAITING.lock().unwrap_or_else(|e| e.into_inner())
}

/// Try the holds that wait under `root`, and keep those that still cannot be written. Another
/// service that hangs on to the register is not waited for longer than [`PATIENCE`]: they are
/// written all the same. Never called on a run's thread.
fn write_out(root: &Path) {
    // A data root that is not there now, on a disk that is away, is not made anew.
    if root.is_dir() {
        let _file = lock(root, PATIENCE).flatten();
        waiting().retain(|(h, held)| h.root != root || h.add(held).is_err());
    }
}

/// Try the holds that wait again and again until each one is written. Called under their lock.
fn keep_trying(all: &[(Holds, Held)]) {
    if all.is_empty() || TRYING.swap(true, Ordering::SeqCst) {
        return;
    }
    let again = || loop {
        std::thread::sleep(AGAIN);
        let mut roots: Vec<PathBuf> = waiting().iter().map(|(h, _)| h.root.clone()).collect();
        roots.sort();
        roots.dedup();
        roots.iter().for_each(|root| write_out(root));
        if waiting_is_over() {
            return;
        }
    };
    let name = "holds that wait".to_owned();
    if std::thread::Builder::new().name(name).spawn(again).is_err() {
        TRYING.store(false, Ordering::SeqCst);
    }
}

/// Whether nothing waits any more, and then nothing is tried again either.
fn waiting_is_over() -> bool {
    let all = waiting();
    if all.is_empty() {
        TRYING.store(false, Ordering::SeqCst);
    }
    all.is_empty()
}

/// The service with the data root `root` is about to end: its holds that wait are tried once
/// more. Answers in words what is lost with it, when anything is.
pub fn last_try(root: &Path) -> Option<String> {
    if !waiting().iter().any(|(h, _)| h.root == root) {
        return None;
    }
    write_out(root);
    let all = waiting();
    let lost: Vec<&str> = (all.iter().filter(|(h, _)| h.root == root))
        .map(|(_, held)| held.run_uid())
        .collect();
    (!lost.is_empty()).then(|| {
        format!(
            "the hold of {} could not be written to {} and is lost with the service: look at the \
             article before the next run",
            lost.join(" and "),
            root.join(FOLDER).display()
        )
    })
}

/// Write a file of the register, and read it again: it is kept only when it is there as it was
/// written.
fn write_verified(path: &Path, bytes: &[u8]) -> Result<(), String> {
    write_atomic(path, bytes).map_err(|e| e.to_string())?;
    read_back(path, bytes)
}

fn read_back(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let read =
        std::fs::read(path).map_err(|e| format!("what was written could not be read: {e}"))?;
    match read == bytes {
        true => Ok(()),
        false => Err(format!(
            "{} does not read as it was written",
            path.display()
        )),
    }
}

/// The register for one change of it: no other thread of this service and no other service on
/// the same data root changes it meanwhile, or the later one would write over a hold.
struct Alone {
    waiting: MutexGuard<'static, Vec<(Holds, Held)>>,
    _file: Option<File>,
}

/// The file in the register's folder that a service holds while it changes the register.
const LOCK_FILE: &str = "in-use.lock";
/// How often a change that waits for another service looks again.
const LOCK_WAIT: Duration = Duration::from_millis(10);
/// A change takes milliseconds, so one waits this many times for another. A run's thread asks
/// too, and a stop or an abort is answered after it.
const MOMENT: u32 = 10;
/// How often the hold that found the register in use looks again, on a thread of its own.
const PATIENCE: u32 = 200;

/// The lock on the register's folder; `None` when another service keeps it for `tries`. A disk
/// that takes no locks or a folder that takes no file gives `Some(None)`: the register is
/// written all the same.
fn lock(root: &Path, tries: u32) -> Option<Option<File>> {
    let folder = root.join(FOLDER);
    std::fs::create_dir_all(&folder).ok();
    let mut open = File::options();
    let file = open.create(true).truncate(false).write(true);
    let Ok(file) = file.open(folder.join(LOCK_FILE)) else {
        return Some(None);
    };
    for n in 0..tries {
        if n > 0 {
            std::thread::sleep(LOCK_WAIT);
        }
        match file.try_lock() {
            Ok(()) => return Some(Some(file)),
            Err(std::fs::TryLockError::WouldBlock) => {}
            Err(_) => return Some(None),
        }
    }
    None
}

/// The register for one change, or that another service has it. No thread is kept waiting for
/// [`WAITING`] meanwhile: the file is asked for first.
fn alone(root: &Path) -> Result<Alone, String> {
    let _file = lock(root, MOMENT).ok_or("another service is using it")?;
    Ok(Alone {
        waiting: waiting(),
        _file,
    })
}

/// Write what waits as soon as the other service is done with the register, without keeping
/// the caller. What cannot be written then is tried again and again.
fn write_soon(root: &Path) {
    let of = root.to_owned();
    let soon = move || {
        write_out(&of);
        keep_trying(&waiting());
    };
    let name = "hold to be written".to_owned();
    if std::thread::Builder::new().name(name).spawn(soon).is_err() {
        keep_trying(&waiting());
    }
}

fn refused(message: String) -> MethodError {
    MethodError::named(ErrorCode::Refused, "model_hold_not_recorded", message)
}

/// Words with no stop at their end.
fn unstopped(words: &str) -> &str {
    words.trim_end_matches('.')
}

/// The station's channels a setup uses, by names that only a person can change: the station's
/// kind and the front-end channel each row is bound to. A row that is not bound is named twice
/// with the station's devices: by the terminal it is played on, its place among the enabled
/// inputs or drives, which stays the same when the rows are numbered anew, and by its number.
/// The simulator plays by place whatever a row is bound to. Setups that share a name share the
/// channel. What an agent can write (a label, a node, the design, the order of the controls) is
/// in none of them. `used` are the rows' numbers.
pub fn channels_of(
    kind: &str,
    mut devices: Vec<String>,
    used: impl IntoIterator<Item = u32>,
    table: &ChannelTable,
) -> Vec<String> {
    devices.sort();
    let devices = devices.join("+");
    let terminal = |index: u32| {
        let of = |rows: Vec<&Channel>| rows.iter().position(|c| c.index == index);
        let input = of(input_rows(table)).map(|at| format!("{kind} {devices} input {at}"));
        input.or_else(|| of(drive_rows(table)).map(|at| format!("{kind} {devices} output {at}")))
    };
    let names = |index: u32| {
        let row = table.channels.iter().find(|c| c.index == index);
        let bound = row.and_then(|c| c.physical.as_ref());
        let bound = bound.map(|p| format!("{kind} {}/{}", p.device_id, p.channel));
        let by_place = bound.is_none() || kind == SIM;
        let number = bound
            .is_none()
            .then(|| format!("{kind} {devices} channel {index}"));
        [bound, terminal(index).filter(|_| by_place), number]
    };
    used.into_iter().flat_map(names).flatten().collect()
}

/// The holds there are for a measurement on a setup.
#[derive(Default)]
pub struct Met {
    /// Those that no person has answered.
    pub open: Vec<Held>,
    /// The runs whose holds the register has, answered or not.
    known: Vec<String>,
    /// Why a register cannot be used, so that a hold may be missed.
    pub problem: Option<String>,
}

impl Met {
    pub fn knows(&self, run_uid: &str) -> bool {
        self.known.iter().any(|k| k == run_uid)
    }
}

/// The test a Model Finder run's holds are kept under.
pub const FINDER: &str = "model_finder";

/// Whether the hold of `entry` is a Model Finder run's, which has no model yet.
pub fn by_finder(entry: &Entry) -> bool {
    entry.run.test.as_str() == FINDER
}

/// The registers a person's word was written to, as they were before.
pub struct Before(Vec<(Holds, Register)>);

impl Before {
    /// Why an earlier register could not be read, when one could not.
    pub fn lost(&self) -> Option<&str> {
        self.0.iter().find_map(|(_, r)| r.lost.as_deref())
    }

    fn put_back(&self, waiting: &mut Vec<(Holds, Held)>) -> Result<(), String> {
        let mut result = Ok(());
        for (of, was) in &self.0 {
            if let Err(e) = of.write(was) {
                waiting.extend(Self::open(of, was));
                keep_trying(waiting);
                result = Err(e);
            }
        }
        result
    }

    fn open<'a>(of: &'a Holds, was: &'a Register) -> impl Iterator<Item = (Holds, Held)> + 'a {
        let open = was.holds.iter().filter(|h| h.open);
        open.map(|h| (of.clone(), h.clone()))
    }

    pub fn paths(&self) -> Vec<PathBuf> {
        self.0.iter().map(|(h, _)| h.path()).collect()
    }
}

impl Holds {
    /// The register of what `m` states was measured, under the data root `root`, asked for by a
    /// run on `channels` ([`channels_of`]). It is named by the run that measured it and the
    /// measured values, which one `content_hash` always has in common, and which stay the same
    /// when the same identification is stored with other words about the article.
    pub fn of(root: &Path, m: &ArticleModel, channels: Vec<String>) -> Holds {
        let h = m.header();
        let run = h.provenance.run.as_ref().map_or("", |r| r.run_uid.as_str());
        let name = sha256(format!("{run}\n{}", h.binary.sha256).as_bytes());
        Holds {
            root: root.to_owned(),
            key: name.trim_start_matches("sha256:").to_owned(),
            channels,
        }
    }

    /// The register of the holds of the Model Finder run `run_uid`, on `channels`.
    pub fn of_finder(root: &Path, run_uid: &str, channels: Vec<String>) -> Holds {
        let name = sha256(format!("{FINDER}\n{run_uid}").as_bytes());
        Holds {
            root: root.to_owned(),
            key: name.trim_start_matches("sha256:").to_owned(),
            channels,
        }
    }

    /// What is held on a setup, whichever measurement it was raised for.
    pub fn on(root: &Path, channels: Vec<String>) -> Holds {
        Holds {
            root: root.to_owned(),
            key: String::new(),
            channels,
        }
    }

    /// The register of what `m` states was measured, for the same setup.
    pub fn of_model(&self, m: &ArticleModel) -> Holds {
        Holds::of(&self.root, m, self.channels.clone())
    }

    /// The same register for a run on `channels`.
    pub fn on_channels(&self, channels: Vec<String>) -> Holds {
        Holds {
            channels,
            ..self.clone()
        }
    }

    /// Whether both are the register of one measurement, whatever each run's channels are.
    pub fn same_measurement(&self, other: &Holds) -> bool {
        (&self.root, &self.key) == (&other.root, &other.key)
    }

    fn path(&self) -> PathBuf {
        self.root.join(FOLDER).join(format!("{}.json", self.key))
    }

    /// Whether what `of` was raised for or used, on `channels`, is this measurement or this setup.
    fn concerns(&self, of: &Holds, channels: &[String]) -> bool {
        self.key == of.key || channels.iter().any(|c| self.channels.contains(c))
    }

    /// Every register there is, this measurement's among them when it has one.
    fn all(&self) -> Result<Vec<Holds>, String> {
        let folder = self.root.join(FOLDER);
        let bad = |e: std::io::Error| {
            format!(
                "The service's register of holds could not be read: {e} ({}).",
                folder.display()
            )
        };
        let files = match std::fs::read_dir(&folder) {
            Ok(files) => files,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
            Err(e) => return Err(bad(e)),
        };
        let mut all = Vec::new();
        for f in files {
            let name = f.map_err(bad)?.file_name();
            // Not one that was put aside, nor a file being written.
            let key = name.to_str().and_then(|n| n.strip_suffix(".json"));
            let key = key.filter(|k| k.len() == 64 && k.bytes().all(|b| b.is_ascii_hexdigit()));
            all.extend(key.map(|key| Holds {
                key: key.to_owned(),
                ..self.clone()
            }));
        }
        all.sort_by(|a, b| a.key.cmp(&b.key));
        Ok(all)
    }

    /// The register as it is; one that is not there holds nothing.
    fn read(&self) -> Result<Register, String> {
        let bad = |e: String| {
            format!(
                "The service's register of holds could not be read: {e} ({}).",
                self.path().display()
            )
        };
        let text = match std::fs::read(self.path()) {
            Ok(text) => text,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                return Ok(Register::new(&self.key))
            }
            Err(e) => return Err(bad(e.to_string())),
        };
        Register::parse(&text, &self.key).map_err(bad)
    }

    /// What is held for this measurement or on this setup, but by the run `but`.
    pub fn met(&self, but: Option<&str>) -> Met {
        let mut met = Met::default();
        let all = match self.all() {
            Ok(all) => all,
            Err(why) => {
                met.problem = Some(why);
                Vec::new()
            }
        };
        for of in all {
            // One that cannot be read may have held anything.
            let r = match of.read() {
                Ok(r) => r,
                Err(why) => {
                    met.problem.get_or_insert(why);
                    continue;
                }
            };
            if let Some(why) = &r.lost {
                met.problem.get_or_insert(why.clone());
            }
            met.known
                .extend(r.holds.iter().map(|h| h.run_uid().to_owned()));
            let missed = self.missed(&of, &r).unwrap_or_else(|why| {
                met.problem.get_or_insert(why);
                Vec::new()
            });
            let open = r.holds.into_iter().filter(|h| h.open).chain(missed);
            met.open
                .extend(open.filter(|h| self.concerns(&of, &h.channels)));
        }
        let all = waiting();
        let here = all.iter().filter(|(h, _)| h.root == self.root);
        met.open.extend(
            here.filter(|(h, held)| self.concerns(h, &held.channels))
                .map(|(_, held)| held.clone()),
        );
        met.open.retain(|h| Some(h.run_uid()) != but);
        met
    }

    /// The holds that only a ledger took: those open beside a folder that a run used, and not in
    /// that measurement's register `r`; or why a ledger there cannot say.
    fn missed(&self, of: &Holds, r: &Register) -> Result<Vec<Held>, String> {
        let mut missed = Vec::new();
        for used in r.uses.iter().filter(|u| self.concerns(of, &u.channels)) {
            missed.extend(super::model::open_beside_use(used)?);
        }
        missed.retain(|h| !r.knows(h.run_uid()));
        Ok(missed)
    }

    /// The register to be added to. One that cannot be read is kept under a name of its own,
    /// and the new one says so. It stays in its place until the new one takes that in one step:
    /// a reader that met none, or a service that ended between, would take it that nothing was
    /// held.
    fn usable(&self) -> Result<Register, String> {
        let why = match self.read() {
            Ok(r) => return Ok(r),
            Err(why) => why,
        };
        let path = self.path();
        let to = free_name(&path);
        // A second name takes no reading of the file. Not every disk gives one.
        let named = std::fs::hard_link(&path, &to);
        let kept = named.or_else(|_| std::fs::copy(&path, &to).map(drop));
        let moved = kept.is_err();
        if moved {
            // What is no file, or cannot be read at all, can only be moved.
            std::fs::remove_file(&to).ok();
            std::fs::rename(&path, &to).map_err(|e| e.to_string())?;
        }
        let mut new = Register::new(&self.key);
        new.lost = Some(format!("{why} It is kept as {}.", to.display()));
        if let Err(e) = self.write(&new) {
            // The next try has to find it.
            match moved {
                true => std::fs::rename(&to, &path).ok(),
                false => std::fs::remove_file(&to).ok(),
            };
            return Err(e);
        }
        Ok(new)
    }

    fn write(&self, r: &Register) -> Result<(), String> {
        write_verified(&self.path(), r.to_text()?.as_bytes())
    }

    /// Put a hold in the register, open.
    fn add(&self, held: &Held) -> Result<(), String> {
        let mut r = self.usable()?;
        r.holds.retain(|h| h.run_uid() != held.run_uid());
        r.holds.push(held.clone());
        self.write(&r)
    }

    /// Put in what a ledger has open and the register has not met: `beside` the folder in front,
    /// and beside every folder a run used without its hold being kept here. One the register has
    /// met and closed stays closed: a copy of the ledger does not know that a person answered.
    fn learn(&self, beside: &[Held]) -> Result<(), String> {
        for of in self.all()? {
            let Ok(mut r) = of.read() else { continue };
            // A ledger that cannot be used holds by itself, until a person's word.
            let missed = self.missed(&of, &r).unwrap_or_default();
            if !missed.is_empty() {
                r.holds.extend(missed);
                of.write(&r)?;
            }
        }
        if beside.is_empty() {
            return Ok(());
        }
        let mut r = self.usable()?;
        let known = r.holds.len();
        for held in beside {
            if !r.knows(held.run_uid()) {
                r.holds.push(held.clone());
            }
        }
        match r.holds.len() == known {
            true => Ok(()),
            false => self.write(&r),
        }
    }

    /// A run is armed with the model in `folder`: the register says so before anything is played,
    /// so a hold that only the ledger can take is found later.
    pub fn begin(&self, model: &str, folder: &str) -> Result<(), MethodError> {
        let begun = || {
            let _alone = alone(&self.root)?;
            let mut r = self.usable()?;
            r.uses.retain(|u| u.folder != folder);
            r.uses.push(Use {
                model: model.to_owned(),
                folder: folder.to_owned(),
                channels: self.channels.clone(),
            });
            self.write(&r)
        };
        begun().map_err(|e: String| refused(self.cannot(&e)))
    }

    /// The run with the model in `folder` went on, so its check left nothing to be found. When
    /// this cannot be written the ledger is looked at once more than it needs to be.
    pub fn went_on(&self, folder: &str) {
        let Ok(_alone) = alone(&self.root) else {
            return;
        };
        if let Ok(mut r) = self.read() {
            r.uses.retain(|u| u.folder != folder);
            self.write(&r).ok();
        }
    }

    /// Keep a hold. One that cannot be written waits, [`Holds::gate`] refuses every start, and it
    /// is tried again until it is written. While another service has the register, the hold is
    /// written by a thread of its own, so the run that raised it can be stopped meanwhile.
    pub fn raise(&self, held: Held) -> Result<(), String> {
        let mut alone = match alone(&self.root) {
            Ok(alone) => alone,
            Err(why) => {
                waiting().push((self.clone(), held));
                write_soon(&self.root);
                return Err(why);
            }
        };
        let all = &mut alone.waiting;
        let written = self.add(&held);
        if written.is_err() {
            all.push((self.clone(), held));
            keep_trying(all);
        }
        written
    }

    /// The hold that the run `run_uid` left is entry `seq` of its model's ledger. When this
    /// cannot be written the hold stands without its place.
    pub fn placed(&self, run_uid: &str, seq: u64) {
        let here =
            |(h, held): &&mut (Holds, Held)| h.root == self.root && held.run_uid() == run_uid;
        for (_, held) in waiting().iter_mut().filter(here) {
            held.seq = Some(seq);
        }
        let Ok(_alone) = alone(&self.root) else {
            return;
        };
        if let Ok(mut r) = self.read() {
            if let Some(h) = r.holds.iter_mut().find(|h| h.run_uid() == run_uid) {
                h.seq = Some(seq);
                self.write(&r).ok();
            }
        }
    }

    /// Refuse to drive the channels of this setup while a hold raised on any of them could be
    /// written nowhere: the next service would not know of it. Each start tries it once more,
    /// so it goes on as soon as a person has made the register's folder writable.
    pub fn may_drive(&self) -> Result<(), MethodError> {
        if !self.waits() {
            return Ok(());
        }
        let ours = |(h, held): &(Holds, Held)| {
            h.root == self.root && held.channels.iter().any(|c| self.channels.contains(c))
        };
        let not_now = |held: &Held, e: &str| {
            refused(format!(
                "{} Nothing is driven on this setup's channels until then: make {} \
                 writable, and start again.",
                waits(held, e),
                self.root.join(FOLDER).display()
            ))
        };
        let mut alone = match alone(&self.root) {
            Ok(alone) => alone,
            Err(e) => {
                return match waiting().iter().find(|w| ours(w)) {
                    Some((_, held)) => Err(not_now(held, &e)),
                    None => Ok(()),
                }
            }
        };
        let all = &mut alone.waiting;
        while let Some(at) = all.iter().position(ours) {
            let (holds, held) = &all[at];
            if let Err(e) = holds.add(held) {
                return Err(not_now(held, &e));
            }
            all.remove(at);
        }
        Ok(())
    }

    /// A start from a stored model is refused while a hold waits to be written, whichever model
    /// it is of, and while the register could not take one that this start may raise. `beside`
    /// is what the ledger beside the folder has open, which the register then has too.
    pub fn gate(&self, beside: &[Held]) -> Result<(), MethodError> {
        let mut alone = alone(&self.root).map_err(|e| refused(self.cannot(&e)))?;
        let all = &mut alone.waiting;
        while let Some(at) = all.iter().position(|(h, _)| h.root == self.root) {
            let (holds, held) = &all[at];
            if let Err(e) = holds.add(held) {
                return Err(refused(waits(held, &e)));
            }
            all.remove(at);
        }
        self.can_write()
            .and_then(|()| self.learn(beside))
            .map_err(|e| refused(self.cannot(&e)))
    }

    /// Why nothing can start from a stored model now, in words. It changes nothing.
    pub fn not_recorded(&self) -> Option<String> {
        let all = waiting();
        match all.iter().find(|(h, _)| h.root == self.root) {
            Some((_, held)) => Some(waits(held, "it has not been tried again since")),
            None => self.can_write().err().map(|e| self.cannot(&e)),
        }
    }

    /// Whether a hold waits to be written.
    pub fn waits(&self) -> bool {
        waiting().iter().any(|(h, _)| h.root == self.root)
    }

    fn cannot(&self, e: &str) -> String {
        format!(
            "The service's register of holds in {} cannot be written: {}. Nothing starts from a \
             stored model, and no Model Finder run is armed, until it can be.",
            self.root.join(FOLDER).display(),
            unstopped(e)
        )
    }

    /// Whether a file of a register's size can be written to its folder and read again, or to
    /// where that folder will be made.
    fn can_write(&self) -> Result<(), String> {
        const PROBE_BYTES: usize = 16 * 1024;
        static PROBE: AtomicU64 = AtomicU64::new(0);
        let folder = self.root.join(FOLDER);
        let there = folder.symlink_metadata().is_ok();
        if there && !folder.is_dir() {
            return Err(format!("{} is not a folder", folder.display()));
        }
        let n = PROBE.fetch_add(1, Ordering::Relaxed);
        let name = format!("probe-{}-{n}", std::process::id());
        let probe = if there { &folder } else { &self.root }.join(name);
        let written = write_verified(&probe, &[b' '; PROBE_BYTES]);
        let removed = std::fs::remove_file(&probe).map_err(|e| e.to_string());
        written.and(removed)
    }

    /// A person's word closes every hold of the measurement and of the setup, `beside` among
    /// them. Answers the registers as they were, for [`Holds::put_back`].
    pub fn close(&self, beside: Vec<Held>, answer: Answer) -> Result<Before, MethodError> {
        self.gate(&beside)?;
        let mut alone = alone(&self.root).map_err(|e| refused(self.cannot(&e)))?;
        let all = &mut alone.waiting;
        let mut before = Vec::new();
        let mut closed = || {
            let mut files = self.all()?;
            if !self.key.is_empty() && !files.iter().any(|h| h.key == self.key) {
                files.push(self.clone());
            }
            for of in files {
                let was = of.usable()?;
                let mut r = was.clone();
                let met = |h: &Held| h.open && self.concerns(&of, &h.channels);
                let nothing = was.lost.is_none()
                    && !was.holds.iter().any(met)
                    && self.missed(&of, &was).is_ok();
                if nothing && of.key != self.key {
                    continue;
                }
                (r.holds.iter_mut().filter(|h| met(h))).for_each(|h| h.open = false);
                r.uses.retain(|u| !self.concerns(&of, &u.channels));
                r.lost = None;
                r.answers.push(answer.clone());
                of.write(&r)?;
                before.push((of, was));
            }
            Ok(())
        };
        let closed: Result<(), String> = closed();
        let before = Before(before);
        match closed {
            Ok(()) => Ok(before),
            Err(e) => {
                // All of them or none.
                before.put_back(all).ok();
                Err(refused(self.cannot(&e)))
            }
        }
    }

    /// Nothing came of the acknowledgment: its holds are open again.
    pub fn put_back(before: &Before) -> Result<(), String> {
        match before.0.first() {
            Some((of, _)) => match alone(&of.root) {
                Ok(mut alone) => before.put_back(&mut alone.waiting),
                Err(why) => {
                    let all = before.0.iter();
                    waiting().extend(all.flat_map(|(of, was)| Before::open(of, was)));
                    write_soon(&of.root);
                    Err(why)
                }
            },
            None => Ok(()),
        }
    }
}

fn waits(held: &Held, e: &str) -> String {
    if by_finder(&held.entry) {
        return format!(
            "The Model Finder run {} was held because {}, and the hold could not be written to the \
             service's register of holds. Nothing starts from a stored model, and no Model Finder \
             run is armed, until it can be written: {}.",
            held.run_uid(),
            unstopped(super::model::own_reason(held)),
            unstopped(e)
        );
    }
    format!(
        "A check of the model in {} held its run {}, and the hold could not be written to the \
         service's register of holds. It held because {}. Nothing starts from a stored model, and \
         no Model Finder run is armed, until it can be written: {}.",
        held.folder,
        held.run_uid(),
        unstopped(super::model::own_reason(held)),
        unstopped(e)
    )
}

/// Beside `path`, the first name for a file that cannot be used: `<path>.unusable-1.json`.
pub fn free_name(path: &Path) -> PathBuf {
    (1..)
        .map(|n| path.with_extension(format!("unusable-{n}.json")))
        .find(|p| p.symlink_metadata().is_err())
        .unwrap_or_else(|| path.to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_article_model::Ledger;
    use hertzforge_channel_table::{Channel, PhysicalChannelRef};

    const MODEL: &str = "sha256:0000000000000000000000000000000000000000000000000000000000000000";

    fn held(run: &str, channels: &[String]) -> Held {
        let ledger = include_str!("../../../../schema/golden/model_ledger.json");
        let mut entry = Ledger::parse(ledger).unwrap().entries.remove(0);
        entry.run.run_uid = run.into();
        Held {
            model: MODEL.into(),
            folder: "models/bracket".into(),
            seq: None,
            channels: channels.to_vec(),
            open: true,
            entry,
        }
    }

    fn root(name: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!("holds-{name}-{}", std::process::id()));
        std::fs::remove_dir_all(&root).ok();
        std::fs::create_dir_all(&root).unwrap();
        root
    }

    fn register(root: &Path, channels: &[&str]) -> Holds {
        Holds {
            root: root.to_owned(),
            key: "0".repeat(64),
            channels: channels.iter().map(|c| c.to_string()).collect(),
        }
    }

    fn runs(h: &Holds) -> Vec<String> {
        let met = h.met(None);
        assert!(met.problem.is_none(), "{:?}", met.problem);
        met.open.iter().map(|h| h.run_uid().to_owned()).collect()
    }

    /// A hold is on the station's inputs and outputs, so a table that numbers the same ones
    /// otherwise meets it, and one that gives their numbers to others does not.
    #[test]
    fn a_hold_is_met_by_the_same_channels_under_other_numbers() {
        let table = |of: &[(u32, &str)]| {
            let mut t = ChannelTable::new();
            for (index, channel) in of {
                let mut c = Channel::new(*index);
                c.physical = Some(PhysicalChannelRef::new("Dev1", *channel));
                t.channels.push(c);
            }
            let used: Vec<u32> = of.iter().map(|c| c.0).collect();
            channels_of("bench", vec!["Dev1".into()], used, &t)
        };
        let root = root("numbers");
        let first = table(&[(1, "ai0"), (2, "ai1"), (3, "ao0")]);
        let mut h = register(&root, &[]);
        h.channels.clone_from(&first);
        h.raise(held("r-1", &first)).unwrap();
        for (numbers, met) in [
            (table(&[(7, "ai0"), (8, "ai1"), (9, "ao0")]), 1),
            (table(&[(1, "ai4"), (2, "ai5"), (3, "ao1")]), 0),
        ] {
            assert_eq!(runs(&Holds::on(&root, numbers)).len(), met);
        }
        std::fs::remove_dir_all(root).ok();
    }

    /// While another service on the same data root has the register, a hold is kept without a
    /// wait and is met at once. It is written when the other is done, and what the other wrote
    /// meanwhile stays.
    #[test]
    fn a_hold_raised_while_another_service_has_the_register_is_written_after_it() {
        let root = root("two");
        let h = register(&root, &["a"]);
        h.raise(held("r-1", &h.channels)).unwrap();
        let in_file = || {
            let r = h.read().unwrap();
            let mut runs: Vec<String> = r.holds.iter().map(|h| h.run_uid().to_owned()).collect();
            runs.sort();
            runs
        };
        let other = File::open(root.join(FOLDER).join(LOCK_FILE)).unwrap();
        other.lock().unwrap();
        let mut theirs = h.read().unwrap();
        assert!(h.raise(held("r-2", &h.channels)).is_err());
        h.placed("r-2", 7);
        assert_eq!(in_file(), ["r-1"]);
        assert_eq!(runs(&h), ["r-1", "r-2"]);
        for e in [
            h.may_drive().unwrap_err(),
            h.gate(&[]).unwrap_err(),
            h.begin(MODEL, "models/bracket").unwrap_err(),
        ] {
            assert_eq!(e.reason, Some("model_hold_not_recorded"));
            assert!(e.message.contains("another service"), "{}", e.message);
        }
        theirs.holds.push(held("r-3", &h.channels));
        h.write(&theirs).unwrap();
        drop(other);
        written(&h);
        assert_eq!(in_file(), ["r-1", "r-2", "r-3"]);
        let seq = |r: &Register| r.holds.iter().find(|h| h.run_uid() == "r-2").unwrap().seq;
        assert_eq!(seq(&h.read().unwrap()), Some(7));
        h.may_drive().unwrap();

        // One that never lets go of it does not keep the hold from the file.
        let other = File::open(root.join(FOLDER).join(LOCK_FILE)).unwrap();
        other.lock().unwrap();
        assert!(h.raise(held("r-4", &h.channels)).is_err());
        written(&h);
        assert_eq!(in_file(), ["r-1", "r-2", "r-3", "r-4"]);
        drop(other);
        std::fs::remove_dir_all(root).ok();
    }

    /// A hold that met a busy register, and could not be written when the other service was done
    /// either, is tried again without a start.
    #[test]
    fn a_hold_that_met_a_busy_register_is_tried_until_it_is_written() {
        let root = root("busy-then-full");
        let h = register(&root, &["a"]);
        let name = h.path().file_name().unwrap().to_string_lossy().into_owned();
        // Where the register's file would be written first.
        let in_the_way = root.join(FOLDER).join(format!(".{name}.tmp"));
        std::fs::create_dir_all(&in_the_way).unwrap();
        let other = File::create(root.join(FOLDER).join(LOCK_FILE)).unwrap();
        other.lock().unwrap();
        assert!(h.raise(held("r-1", &h.channels)).is_err());
        drop(other);
        std::thread::sleep(Duration::from_millis(500));
        assert!(h.waits());
        std::fs::remove_dir(&in_the_way).unwrap();
        written(&h);
        assert_eq!(h.read().unwrap().holds[0].run_uid(), "r-1");
        std::fs::remove_dir_all(root).ok();
    }

    fn written(h: &Holds) {
        let began = std::time::Instant::now();
        while h.waits() {
            assert!(began.elapsed() < Duration::from_secs(30), "never written");
            std::thread::sleep(LOCK_WAIT);
        }
    }

    /// A hold that could be written nowhere stops every drive on its channels, and on no
    /// others, until it is written, which the next start tries.
    #[test]
    fn a_hold_that_cannot_be_written_stops_the_drive_on_its_channels() {
        let root = root("nowhere");
        let folder = root.join(FOLDER);
        std::fs::write(&folder, "in the way").unwrap();
        let h = register(&root, &["a", "b"]);
        assert!(h.raise(held("r-1", &h.channels)).is_err());
        let beside = register(&root, &["b", "c"]);
        for _ in 0..2 {
            let e = beside.may_drive().unwrap_err();
            assert!(e.message.contains("Nothing is driven"), "{}", e.message);
        }
        register(&root, &["c"]).may_drive().unwrap();
        std::fs::remove_file(&folder).unwrap();
        beside.may_drive().unwrap();
        assert_eq!(runs(&beside), ["r-1"]);
        std::fs::remove_dir_all(root).ok();
    }

    /// A folder that takes a file and does not keep it is no place for a hold.
    #[test]
    fn a_file_that_is_not_there_as_written_is_not_kept() {
        let dir = std::env::temp_dir().join(format!("sds-holds-{}", std::process::id()));
        let file = dir.join("kept");
        assert_eq!(write_verified(&file, b"words"), Ok(()));
        std::fs::write(&file, b"wor").unwrap();
        assert!(read_back(&file, b"words").is_err());
        std::fs::remove_file(&file).unwrap();
        assert!(read_back(&file, b"words").is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    /// A register that cannot be read may have held anything. While no new one can be started
    /// in its place it stays where it is, for the next try to find.
    #[test]
    fn a_register_is_not_put_aside_when_no_new_one_can_be_written() {
        let dir = std::env::temp_dir().join(format!("sds-holds-aside-{}", std::process::id()));
        let of = Holds::of_finder(&dir, "a run", Vec::new());
        let path = of.path();
        // Where the new file would be written first.
        let name = path.file_name().unwrap().to_string_lossy().into_owned();
        let in_the_way = dir.join(FOLDER).join(format!(".{name}.tmp"));
        std::fs::create_dir_all(&in_the_way).unwrap();
        std::fs::write(&path, "{").unwrap();
        assert!(of.usable().is_err());
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "{");
        std::fs::remove_dir(&in_the_way).unwrap();
        assert!(of.usable().unwrap().lost.is_some());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    /// A start asks for the holds while another run's register is put aside: it meets the one
    /// that cannot be read or the new one that says so, and never none.
    #[test]
    fn a_register_that_is_put_aside_is_never_missed_by_a_reader() {
        let dir = root("replaced");
        let of = Holds::of_finder(&dir, "a run", Vec::new());
        let path = of.path();
        std::fs::create_dir_all(dir.join(FOLDER)).unwrap();
        std::fs::write(&path, "{").unwrap();
        let done = AtomicBool::new(false);
        let missed = std::thread::scope(|s| {
            let reader = s.spawn(|| {
                let mut missed = 0;
                while !done.load(Ordering::SeqCst) {
                    let read = std::fs::read(&path);
                    missed +=
                        u32::from(read.is_err_and(|e| e.kind() == std::io::ErrorKind::NotFound));
                }
                missed
            });
            for n in 1..=50 {
                let made = of.usable().map(|r| r.lost.is_some());
                // On Windows a file that is being read may not be replaced; the next try is.
                assert!(made == Ok(true) || cfg!(windows), "{n}: {made:?}");
                std::fs::write(&path, "{").ok();
            }
            done.store(true, Ordering::SeqCst);
            reader.join().unwrap()
        });
        assert_eq!(missed, 0);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
