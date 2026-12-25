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

use super::driver::StartContext;
use super::setup::MimoSetup;
use crate::protocol::{ErrorCode, MethodError};
use crate::random::record::{drive_rows, input_rows};
use hertzforge_article_model::holds::{Answer, Held, Register, Use};
use hertzforge_article_model::ledger::Entry;
use hertzforge_article_model::{sha256, ArticleModel};
use hertzforge_capture::write_atomic;
use hertzforge_channel_table::{Channel, ChannelTable};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard};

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
/// stored model. The lock is held over every change of the register too.
static WAITING: Mutex<Vec<(Holds, Held)>> = Mutex::new(Vec::new());

fn waiting() -> MutexGuard<'static, Vec<(Holds, Held)>> {
    WAITING.lock().unwrap_or_else(|e| e.into_inner())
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
/// in none of them.
pub fn channels_of(setup: &MimoSetup, table: &ChannelTable, ctx: &StartContext) -> Vec<String> {
    let mut devices = ctx.selection.devices();
    devices.sort();
    channels_on(setup, table, ctx.kind, &devices.join("+"))
}

/// [`channels_of`] on a station of `kind` with `devices`.
pub fn channels_on(
    setup: &MimoSetup,
    table: &ChannelTable,
    kind: &str,
    devices: &str,
) -> Vec<String> {
    let used = (setup.controls.iter().map(|c| c.channel))
        .chain(setup.limits.iter().map(|l| l.channel))
        .chain(setup.drives.iter().map(|d| d.channel));
    let terminal = |index: u32| {
        let of = |rows: Vec<&Channel>| rows.iter().position(|c| c.index == index);
        let input = of(input_rows(table)).map(|at| format!("{kind} {devices} input {at}"));
        input.or_else(|| of(drive_rows(table)).map(|at| format!("{kind} {devices} output {at}")))
    };
    used.flat_map(|index| {
        let row = table.channels.iter().find(|c| c.index == index);
        let bound = row.and_then(|c| c.physical.as_ref());
        let bound = bound.map(|p| format!("{kind} {}/{}", p.device_id, p.channel));
        let by_place = bound.is_none() || kind == SIM;
        let number = bound
            .is_none()
            .then(|| format!("{kind} {devices} channel {index}"));
        [bound, terminal(index).filter(|_| by_place), number]
    })
    .flatten()
    .collect()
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
                let open = was.holds.iter().filter(|h| h.open);
                waiting.extend(open.map(|h| (of.clone(), h.clone())));
                result = Err(e);
            }
        }
        result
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

    /// The register to be added to. One that cannot be read is put aside under a name of its
    /// own, and the new one says so.
    fn usable(&self) -> Result<Register, String> {
        let why = match self.read() {
            Ok(r) => return Ok(r),
            Err(why) => why,
        };
        let path = self.path();
        let to = free_name(&path);
        std::fs::rename(&path, &to).map_err(|e| e.to_string())?;
        let mut new = Register::new(&self.key);
        new.lost = Some(format!("{why} It is kept as {}.", to.display()));
        self.write(&new)?;
        Ok(new)
    }

    fn write(&self, r: &Register) -> Result<(), String> {
        write_atomic(&self.path(), r.to_text()?.as_bytes()).map_err(|e| e.to_string())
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
        let _all = waiting();
        let begun = || {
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
        let _all = waiting();
        if let Ok(mut r) = self.read() {
            r.uses.retain(|u| u.folder != folder);
            self.write(&r).ok();
        }
    }

    /// Keep a hold. One that cannot be written waits, and [`Holds::gate`] refuses every start.
    pub fn raise(&self, held: Held) -> Result<(), String> {
        let mut all = waiting();
        let written = self.add(&held);
        if written.is_err() {
            all.push((self.clone(), held));
        }
        written
    }

    /// A start from a stored model is refused while a hold waits to be written, whichever model
    /// it is of, and while the register could not take one that this start may raise. `beside`
    /// is what the ledger beside the folder has open, which the register then has too.
    pub fn gate(&self, beside: &[Held]) -> Result<(), MethodError> {
        let mut all = waiting();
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

    /// Whether a file could be put in the register's folder, or that folder be made.
    fn can_write(&self) -> Result<(), String> {
        static PROBE: AtomicU64 = AtomicU64::new(0);
        let folder = self.root.join(FOLDER);
        let there = folder.symlink_metadata().is_ok();
        if there && !folder.is_dir() {
            return Err(format!("{} is not a folder", folder.display()));
        }
        let n = PROBE.fetch_add(1, Ordering::Relaxed);
        let name = format!("probe-{}-{n}", std::process::id());
        let probe = if there { &folder } else { &self.root }.join(name);
        write_atomic(&probe, b"").map_err(|e| e.to_string())?;
        std::fs::remove_file(&probe).map_err(|e| e.to_string())
    }

    /// A person's word closes every hold of the measurement and of the setup, `beside` among
    /// them. Answers the registers as they were, for [`Holds::put_back`].
    pub fn close(&self, beside: Vec<Held>, answer: Answer) -> Result<Before, MethodError> {
        self.gate(&beside)?;
        let mut all = waiting();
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
                before.put_back(&mut all).ok();
                Err(refused(self.cannot(&e)))
            }
        }
    }

    /// Nothing came of the acknowledgment: its holds are open again.
    pub fn put_back(before: &Before) -> Result<(), String> {
        before.put_back(&mut waiting())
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
