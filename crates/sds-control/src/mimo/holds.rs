//! The service's register of holds (`docs/article-model.md`): every hold a check of a stored
//! model raised, until a person has answered it, by what was measured and not by folder.
//!
//! A model's ledger is beside its folder, so a second folder of the same measurement knows
//! nothing of it. The register is under the service's own data root, one file for each
//! measurement, and every folder of that measurement meets the holds in it.

use crate::protocol::{ErrorCode, MethodError};
use hertzforge_article_model::holds::{Answer, Held, Register};
use hertzforge_article_model::{sha256, ArticleModel};
use hertzforge_capture::write_atomic;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard};

/// The register's folder under the data root.
pub const FOLDER: &str = "model_holds";
/// The register's file of one measurement.
#[derive(Debug, Clone, PartialEq)]
pub struct Holds {
    root: PathBuf,
    /// The hexadecimal digest that names it.
    key: String,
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

impl Holds {
    /// The register of what `m` states was measured, under the data root `root`. It is named by
    /// the run that measured it and the measured values, which one `content_hash` always has in
    /// common, and which stay the same when the same identification is stored with other words
    /// about the article.
    pub fn of(root: &Path, m: &ArticleModel) -> Holds {
        let h = m.header();
        let run = h.provenance.run.as_ref().map_or("", |r| r.run_uid.as_str());
        let name = sha256(format!("{run}\n{}", h.binary.sha256).as_bytes());
        Holds {
            root: root.to_owned(),
            key: name.trim_start_matches("sha256:").to_owned(),
        }
    }

    pub fn path(&self) -> PathBuf {
        self.root.join(FOLDER).join(format!("{}.json", self.key))
    }

    /// The register as it is; one that is not there holds nothing.
    pub fn read(&self) -> Result<Register, String> {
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

    /// Put in what a ledger has open and the register has not met. One it has met and closed
    /// stays closed: a copy of the ledger does not know that a person answered.
    fn learn(&self, beside: &[Held]) -> Result<(), String> {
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
             stored model until it can be.",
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

    /// A person's word closes every hold of the measurement, `beside` among them. Answers the
    /// register as it was, for [`Holds::put_back`].
    pub fn close(&self, beside: Vec<Held>, answer: Answer) -> Result<Register, MethodError> {
        self.gate(&beside)?;
        let _all = waiting();
        let closed = || {
            let before = self.usable()?;
            let mut r = before.clone();
            r.holds.iter_mut().for_each(|h| h.open = false);
            r.lost = None;
            r.answers.push(answer);
            self.write(&r).map(|()| before)
        };
        closed().map_err(|e: String| refused(self.cannot(&e)))
    }

    /// Nothing came of the acknowledgment: its holds are open again.
    pub fn put_back(&self, before: &Register) -> Result<(), String> {
        let mut all = waiting();
        let written = self.write(before);
        if written.is_err() {
            let open = before.holds.iter().filter(|h| h.open);
            all.extend(open.map(|h| (self.clone(), h.clone())));
        }
        written
    }
}

fn waits(held: &Held, e: &str) -> String {
    format!(
        "A check of the model in {} held its run {}, and the hold could not be written to the \
         service's register of holds. It held because {}. Nothing starts from a stored model until \
         it can be written: {}.",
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
