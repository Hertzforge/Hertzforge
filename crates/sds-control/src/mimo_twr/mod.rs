//! MIMO TWR through the protocol (schema/PROTOCOL.md, "MIMO TWR"): the
//! configuration, the reference set store, the run on the transient-run rails
//! driving the MIMO TWR engine, its views and record, the law choice and the
//! law check.

pub mod config;

pub mod law_check;
pub mod laws;
pub mod record;
pub mod reference;
pub mod run;
pub mod subscribe;
pub mod view;

use crate::pulse::rails::{Jobs, Shared};
use crate::random::run::LogEntry;
use hertzforge_mimo_twr::RunHandles;
use run::Cmd;
use serde_json::Value;
use std::sync::{Arc, Mutex, MutexGuard};
use view::{MtState, MtView};

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    match m.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    }
}

/// What the service reads of a run without its thread: every play's row, the
/// figures its display draws, and the engine's own stop and abort flags once
/// it is built.
#[derive(Default)]
pub struct RunData {
    rows: Mutex<Vec<Value>>,
    figures: Mutex<Arc<subscribe::Figures>>,
    handles: Mutex<Option<RunHandles>>,
}

impl RunData {
    /// The display's figures as they stand.
    pub fn figures(&self) -> Arc<subscribe::Figures> {
        lock(&self.figures).clone()
    }

    /// Change the display's figures; a reader keeps the figures it took.
    pub fn update_figures(&self, f: impl FnOnce(&mut subscribe::Figures)) {
        let mut g = lock(&self.figures);
        let mut next = (**g).clone();
        f(&mut next);
        *g = Arc::new(next);
    }

    pub fn add_row(&self, row: Value) {
        lock(&self.rows).push(row);
    }

    /// The rows from index `since`, and the index after the last.
    pub fn rows_since(&self, since: u64) -> (Vec<Value>, u64) {
        let rows = lock(&self.rows);
        let next = rows.len() as u64;
        let from = (since as usize).min(rows.len());
        (rows[from..].to_vec(), next)
    }

    pub fn row_count(&self) -> u64 {
        lock(&self.rows).len() as u64
    }

    pub fn set_handles(&self, h: Option<RunHandles>) {
        *lock(&self.handles) = h;
    }

    fn handles(&self) -> Option<RunHandles> {
        lock(&self.handles).clone()
    }
}

/// The service's handle on one configured run. Dropping it ends the run
/// thread, which releases anything the run holds (a dropped engine takes every
/// drive to zero); the service drops a run only when it is not live.
pub struct MtRun {
    pub id: String,
    pub shared: Arc<Shared<MtView>>,
    pub data: Arc<RunData>,
    /// The configuration as accepted, for `reset` and `config`.
    pub config: Value,
    /// Its derived values, as configure returned them.
    pub derived: Value,
    pub derived_full: Arc<config::Derived>,
    pub wire: Arc<config::WireMt>,
    pub jobs: Jobs<Cmd>,
}

impl MtRun {
    /// The view as published: a stop asked for shows as `stopping` until the
    /// run has ended, and the play in flight shows its frames.
    pub fn view(&self) -> Arc<MtView> {
        let v = self.shared.view();
        let stopping = self.shared.signals.cancelled() && v.state.is_live();
        let playing = v.state == MtState::Running && v.progress.is_some();
        if !stopping && !playing {
            return v;
        }
        let mut v = (*v).clone();
        if let Some((start, of)) = v.progress {
            let now = self
                .shared
                .station_frame
                .load(std::sync::atomic::Ordering::Relaxed);
            if now != crate::random::run::NO_FRAME {
                v.progress = Some((now.saturating_sub(start).min(of), of));
            }
        }
        if stopping {
            v.state = MtState::Stopping;
            v.phase = "stopping";
        }
        Arc::new(v)
    }

    pub fn log_since(&self, since: u64) -> (Vec<LogEntry>, u64) {
        self.shared.log_since(since)
    }

    /// Raise the run's stop (or abort) before the request is queued: on the
    /// rails, and on the engine's own flags, so a play in flight plays to its
    /// end (a stop) or is taken to zero at its next block (an abort).
    pub fn signal(&self, stop_outcome: Option<&'static str>, by: &str) {
        self.shared.set_ended_by(by);
        if let Some(o) = stop_outcome {
            self.shared.set_stop_outcome(o);
        }
        let abort = stop_outcome.is_none();
        self.shared.signals.raise(abort);
        if let Some(h) = self.data.handles() {
            let flag = if abort { &h.abort } else { &h.stop };
            flag.store(true, std::sync::atomic::Ordering::SeqCst);
        }
    }

    /// Hold the next play while nobody holds control, or release it.
    pub fn hold(&self, hold: bool) {
        self.shared.signals.set_hold(hold);
    }
}
