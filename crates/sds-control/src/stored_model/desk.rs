//! The last check burst of a stored model in this session, kept for the next run: a
//! series then pays for one burst between two tests and not for two. It stands in for
//! a run's own check only while nothing can have moved the test article or the setup
//! since, and any doubt is a refusal.

use super::{Loaded, Test};
use hertzforge_article_model::ledger::{Checked, Verdict};
use hertzforge_dsp::check_burst::CheckBurst;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// How long after its burst a check can stand in for the next run's.
pub const RECENT_CHECK: Duration = Duration::from_secs(300);

/// A check that was judged and written down.
#[derive(Clone)]
pub struct Kept {
    pub burst: Box<CheckBurst>,
    pub verdict: Verdict,
    /// Its entry in the model's ledger.
    pub seq: u64,
    pub run_uid: String,
    pub at_unix: f64,
    /// It left its run, or the next one, waiting for a person.
    pub held: bool,
    pub model: String,
    pub level: usize,
    pub checked: Checked,
    pub test: Arc<Test>,
}

impl Kept {
    /// Why this is not a check of `on`, when it is not.
    fn other_than(&self, on: &Loaded) -> Option<&'static str> {
        let (a, b) = (&self.test, &on.test);
        if self.model != on.content_hash || self.level != on.level {
            Some("the last check was of another model or level")
        } else if self.checked != on.standing.checked {
            Some("the last check was on another unit or setup")
        } else if (a.module, a.grid, a.lines) != (b.module, b.grid, b.lines)
            || (&a.controls, &a.limits, &a.drives) != (&b.controls, &b.limits, &b.drives)
        {
            Some("the last check was on another test's lines or channels")
        } else if self.held {
            Some("the last check was left for a person")
        } else {
            None
        }
    }
}

/// The session's one kept check, and a count of everything that has driven since.
pub struct Desk<T> {
    drives: AtomicU64,
    last: Mutex<Option<(T, Instant, u64)>>,
}

pub type CheckDesk = Desk<Kept>;

impl<T> Default for Desk<T> {
    fn default() -> Desk<T> {
        Desk {
            drives: AtomicU64::new(0),
            last: Mutex::new(None),
        }
    }
}

impl<T: Clone> Desk<T> {
    /// Something drove the station, or may have.
    pub fn drove(&self) {
        self.drives.fetch_add(1, Ordering::SeqCst);
    }

    /// The station is another, or was selected again: no check was made on it.
    pub fn forget(&self) {
        if let Ok(mut last) = self.last.lock() {
            *last = None;
        }
    }

    /// Keep a check whose burst ended at `at`.
    pub fn keep(&self, check: T, at: Instant) {
        let drives = self.drives.load(Ordering::SeqCst);
        if let Ok(mut last) = self.last.lock() {
            *last = Some((check, at, drives));
        }
    }

    /// The kept check, when nothing has driven since and it is recent at `now`.
    fn fresh(&self, now: Instant) -> Result<T, String> {
        let last = self.last.lock().ok().and_then(|l| l.clone());
        let (check, at, drives) =
            last.ok_or("no check was made on this station in this session")?;
        if drives != self.drives.load(Ordering::SeqCst) {
            return Err("the station has driven since the last check".into());
        }
        let age = now.saturating_duration_since(at);
        if age > RECENT_CHECK {
            return Err(format!(
                "the last check was {:.0} s ago, and {:.0} s is the most",
                age.as_secs_f64(),
                RECENT_CHECK.as_secs_f64()
            ));
        }
        Ok(check)
    }
}

impl CheckDesk {
    /// The kept check, when it can stand in for a burst on `on` at `now`; or why not.
    pub fn recent(&self, on: &Loaded, now: Instant) -> Result<Kept, String> {
        let check = self.fresh(now)?;
        match check.other_than(on) {
            Some(why) => Err(why.into()),
            None => Ok(check),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_check_is_recent_until_five_minutes_or_a_drive() {
        let desk = Desk::default();
        let at = Instant::now();
        assert!(desk.fresh(at).unwrap_err().contains("no check"));
        desk.drove();
        desk.keep("check", at);
        assert_eq!(desk.fresh(at), Ok("check"));
        assert_eq!(desk.fresh(at + RECENT_CHECK), Ok("check"));
        let late = desk.fresh(at + RECENT_CHECK + Duration::from_secs(1));
        assert!(late.unwrap_err().contains("301 s ago"));
        desk.drove();
        assert!(desk.fresh(at).unwrap_err().contains("driven"));
        desk.keep("check", at);
        desk.forget();
        assert!(desk.fresh(at).unwrap_err().contains("no check"));
    }
}
