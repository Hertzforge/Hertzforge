//! Test only: hold a simulator run's thread between a check burst's outcome and what the run
//! does with it, so that a test can send a stop or an abort at exactly that moment. Built into
//! debug builds only, never a release, and honoured only on the simulator.

use super::seat::Part;
use crate::mimo::model::ArmedRun;
use hertzforge_article_model::header::Source;
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::Duration;

/// The outcome of a step a run is held at.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum At {
    /// The burst's result.
    Result,
    /// A protection's trip.
    Trip,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Stage {
    Asked,
    Reached,
    Released,
}

struct Shared {
    stage: Mutex<Stage>,
    changed: Condvar,
}

impl Shared {
    fn wait_for(&self, stage: Stage) -> bool {
        let now = self.stage.lock().unwrap_or_else(|p| p.into_inner());
        let until = |s: &mut Stage| *s != stage;
        let waited = (self.changed).wait_timeout_while(now, MOST, until);
        waited.is_ok_and(|(_, w)| !w.timed_out())
    }

    fn set(&self, stage: Stage) {
        *self.stage.lock().unwrap_or_else(|p| p.into_inner()) = stage;
        self.changed.notify_all();
    }
}

/// The longest either side waits for the other.
const MOST: Duration = Duration::from_secs(120);

/// A run that will be held, for the test that asked for it. The run goes on when this is
/// dropped.
pub struct Gate(Arc<Shared>, String);

impl Gate {
    /// Wait until the run is held.
    pub fn reached(&self) {
        let there = self.0.wait_for(Stage::Reached);
        assert!(there, "{} never came there", self.1);
    }
}

impl Drop for Gate {
    fn drop(&mut self) {
        self.0.set(Stage::Released);
    }
}

struct Asked {
    title: String,
    at: At,
    after: bool,
    gate: Arc<Shared>,
}

static ASKED: Mutex<Vec<Asked>> = Mutex::new(Vec::new());

fn asked() -> MutexGuard<'static, Vec<Asked>> {
    ASKED.lock().unwrap_or_else(|p| p.into_inner())
}

/// Hold the next run titled `title` once its burst comes to `at`; `after`: the burst after the
/// run. A test makes the title its own.
pub fn hold(title: &str, at: At, after: bool) -> Gate {
    let gate = Arc::new(Shared {
        stage: Mutex::new(Stage::Asked),
        changed: Condvar::new(),
    });
    asked().push(Asked {
        title: title.to_owned(),
        at,
        after,
        gate: gate.clone(),
    });
    Gate(gate, title.to_owned())
}

/// A step of a burst came to `came` in the run titled `title`.
pub fn at<E>(title: &str, run: Option<&ArmedRun>, after: bool, came: &Part<E>) {
    let at = match came {
        Part::Over(_) => At::Result,
        Part::Tripped => At::Trip,
        Part::On | Part::Failed(_) => return,
    };
    if run.is_none_or(|r| r.source != Source::Sim) {
        return;
    }
    let gate = {
        let mut all = asked();
        let here = |a: &Asked| a.title == title && a.at == at && a.after == after;
        let Some(i) = all.iter().position(here) else {
            return;
        };
        all.remove(i).gate
    };
    gate.set(Stage::Reached);
    gate.wait_for(Stage::Released);
}
