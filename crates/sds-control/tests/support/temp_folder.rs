//! The folders a test makes in the system's temporary folder, removed when the test passes.
//!
//! A test's folder is given to [`removed_after`], from the test's own thread, before it is made. It
//! is removed when that thread ends, after the test's runtime and whatever the test held. Where the
//! test failed (its thread panicked, a panic it caught too) the folder stays, and its path is
//! printed with the failure. Set `HERTZFORGE_KEEP_TEST_FOLDERS` to anything to keep them all.
#![allow(dead_code)]

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, Once};
use std::time::Duration;

/// Keeps every folder where it is set.
const KEEP: &str = "HERTZFORGE_KEEP_TEST_FOLDERS";

#[derive(Default)]
struct Folder {
    /// The tests running now that hold it: some share one for the process.
    holders: usize,
    /// One of its tests failed, so it stays.
    failed: bool,
}

/// Every folder given in this process. One that was removed stays listed: a thread of a service
/// that outlives its test can make it again, and the next test to end removes it then.
static FOLDERS: Mutex<BTreeMap<PathBuf, Folder>> = Mutex::new(BTreeMap::new());

fn folders() -> MutexGuard<'static, BTreeMap<PathBuf, Folder>> {
    FOLDERS.lock().unwrap_or_else(|e| e.into_inner())
}

/// The folders of the test this thread runs.
#[derive(Default)]
struct Held {
    folders: Vec<PathBuf>,
    failed: bool,
    panic_expected: bool,
}

thread_local! {
    static HELD: RefCell<Held> = RefCell::new(Held::default());
}

/// `folder`, to be removed when the test that asks ends, if it passed. Call it before the folder is
/// made, so that no other test's end takes a shared one away in between.
pub fn removed_after(folder: PathBuf) -> PathBuf {
    let temp = std::env::temp_dir();
    assert!(
        folder.starts_with(&temp) && folder != temp && !has_parent_steps(&folder),
        "{} is not a folder of a test's own in {}",
        folder.display(),
        temp.display()
    );
    keep_on_panic();
    HELD.with(|held| {
        let mut held = held.borrow_mut();
        if !held.folders.contains(&folder) {
            folders().entry(folder.clone()).or_default().holders += 1;
            held.folders.push(folder.clone());
        }
    });
    folder
}

/// The test that asks passes by panicking (`should_panic`), so a panic is no failure of it.
pub fn panic_expected() {
    HELD.with(|held| held.borrow_mut().panic_expected = true);
}

fn has_parent_steps(folder: &Path) -> bool {
    folder
        .components()
        .any(|c| matches!(c, std::path::Component::ParentDir))
}

/// The test harness catches a test's panic, so a thread that ends cannot tell that it had one: the
/// panic says so as it happens.
fn keep_on_panic() {
    static ONCE: Once = Once::new();
    ONCE.call_once(|| {
        let before = std::panic::take_hook();
        std::panic::set_hook(Box::new(move |info| {
            before(info);
            let _ = HELD.try_with(|held| {
                let Ok(mut held) = held.try_borrow_mut() else {
                    return;
                };
                if held.panic_expected || held.failed {
                    return;
                }
                held.failed = true;
                for folder in &held.folders {
                    eprintln!("the test's folder is kept: {}", folder.display());
                }
            });
        }));
    });
}

impl Drop for Held {
    fn drop(&mut self) {
        let keep = std::env::var_os(KEEP).is_some();
        {
            let mut all = folders();
            for folder in &self.folders {
                if let Some(held) = all.get_mut(folder) {
                    held.holders -= 1;
                    held.failed |= self.failed;
                }
            }
        }
        if keep || self.folders.is_empty() {
            return;
        }
        // A run's own threads can still be closing its files, and an open file cannot be removed on
        // every system: tried for two seconds.
        for _ in 0..40 {
            if remove_unheld() {
                return;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        eprintln!("a test's folder could not be removed: {:?}", self.folders);
    }
}

/// Remove every folder no running test holds and no failed one left; whether none is left. The list
/// is held throughout, so a test that asks for a shared folder waits and then makes it anew.
fn remove_unheld() -> bool {
    let mut done = true;
    for (folder, held) in folders().iter() {
        if held.holders == 0 && !held.failed && folder.exists() {
            done &= std::fs::remove_dir_all(folder).is_ok();
        }
    }
    done
}
