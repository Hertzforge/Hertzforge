//! A Model Finder run as one step of something larger, such as a series of tests:
//! [`find_model`] arms a configured run, starts it, waits for its end and says what it
//! found. [`CallerStop`] stops it from any other thread, as a person's stop does.

use super::run::{ArmContext, FinderRun, OPERATOR_STOP};
use hertzforge_article_model::ledger::Verdict;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::Duration;

/// How often the waiting thread looks at the run. A stop does not wait for it.
const LOOK: Duration = Duration::from_millis(20);

/// A stop that can be asked for before, while and after a run is under way. Every clone is
/// the same stop.
#[derive(Clone, Default)]
pub struct CallerStop(Arc<Mutex<Asked>>);

#[derive(Default)]
struct Asked {
    by: Option<String>,
    run: Option<Arc<FinderRun>>,
}

impl CallerStop {
    fn inner(&self) -> MutexGuard<'_, Asked> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Stop the step in the name of `by`. A drive that is playing starts to ramp down at
    /// the station's next block, and a run that is not armed yet drives nothing. Does not
    /// wait for the end.
    pub fn stop(&self, by: &str) {
        let run = {
            let mut a = self.inner();
            a.by.get_or_insert_with(|| by.to_owned());
            a.run.clone()
        };
        if let Some(run) = run {
            run.end(OPERATOR_STOP, by);
        }
    }

    pub fn asked(&self) -> bool {
        self.inner().by.is_some()
    }

    /// From now on a stop reaches `run`. False when one was asked for already.
    fn reaches(&self, run: &Arc<FinderRun>) -> bool {
        let mut a = self.inner();
        a.run = a.by.is_none().then(|| run.clone());
        a.run.is_some()
    }

    fn let_go(&self) {
        self.inner().run = None;
    }
}

/// The model a run stored.
#[derive(Debug, Clone, PartialEq)]
pub struct Stored {
    pub folder: PathBuf,
    pub content_hash: String,
}

/// How a run ended.
#[derive(Debug, Clone, PartialEq)]
pub enum Found {
    /// The climb was measured and the closing survey judged.
    Model {
        stored: Stored,
        closing: Option<Verdict>,
        /// The article was still on its way back from the climb when the last closing
        /// survey was taken: `closing` is not Current, and may be after a rest.
        coming_back: bool,
        /// The climb ended before its top level, and why, by the name `end.reason` has.
        short: Option<&'static str>,
    },
    /// The run came to a hold, which only a person may release, and was ended there.
    Held {
        /// The hold as the protocol names it: `abrupt`, `not_judged` and so on.
        what: &'static str,
        why: String,
        /// The levels measured before the hold.
        stored: Option<Stored>,
    },
    /// A stop or an abort, by the caller or by a person.
    Stopped {
        by: Option<String>,
        aborted: bool,
        why: String,
        stored: Option<Stored>,
    },
    /// It did not arm, it could not go on, or its model was not stored.
    Failed { why: String },
}

/// Arm `run`, start it and wait for its end, on a thread that may wait. At a hold the run
/// is ended, since the caller cannot look at the article.
pub fn find_model(run: &Arc<FinderRun>, ctx: ArmContext, by: &str, stop: &CallerStop) -> Found {
    let found = if stop.reaches(run) {
        carry_out(run, ctx, by, stop)
    } else {
        not_started(stop)
    };
    stop.let_go();
    found
}

fn not_started(stop: &CallerStop) -> Found {
    Found::Stopped {
        by: stop.inner().by.clone(),
        aborted: false,
        why: "Model Finder was stopped before it was armed.".into(),
        stored: None,
    }
}

fn carry_out(run: &Arc<FinderRun>, ctx: ArmContext, by: &str, stop: &CallerStop) -> Found {
    if let Err(e) = run.arm(ctx) {
        if stop.asked() {
            return not_started(stop);
        }
        return Found::Failed { why: e.message };
    }
    if let Err(e) = run.start(by.to_owned()) {
        // A run that is ending already says how at its end.
        if e.reason != Some("ending") {
            run.end("aborted", by);
            return Found::Failed { why: e.message };
        }
    }
    let mut held = None;
    loop {
        if let Some(over) = run.over() {
            return over.found(held);
        }
        if held.is_none() && !stop.asked() {
            held = run.held_at();
            if held.is_some() {
                run.end(OPERATOR_STOP, by);
            }
        }
        std::thread::sleep(LOOK);
    }
}

/// A run that is over, as [`FinderRun`] keeps it.
#[derive(Debug, Clone)]
pub(super) struct Over {
    pub outcome: &'static str,
    pub reason: Option<&'static str>,
    pub message: String,
    pub by: Option<String>,
    pub model: Result<Stored, String>,
    pub closing: Option<Verdict>,
    pub coming_back: bool,
}

impl Over {
    fn found(self, held: Option<(&'static str, String)>) -> Found {
        let stopped = self.outcome == OPERATOR_STOP;
        let aborted = self.outcome == "aborted";
        match (held, self.model) {
            (Some((what, why)), model) if stopped => Found::Held {
                what,
                why,
                stored: model.ok(),
            },
            (_, model) if stopped || aborted => Found::Stopped {
                by: self.by,
                aborted,
                why: self.message,
                stored: model.ok(),
            },
            _ if matches!(self.outcome, "failed" | "tripped") => {
                Found::Failed { why: self.message }
            }
            (_, Err(why)) => Found::Failed { why },
            (_, Ok(stored)) => Found::Model {
                stored,
                closing: self.closing,
                coming_back: self.coming_back,
                short: self.reason,
            },
        }
    }
}
