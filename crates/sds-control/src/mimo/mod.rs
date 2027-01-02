//! MIMO Random through the protocol (schema/PROTOCOL.md, "MIMO Random"): the setup
//! and its validation, the driver trait the service runs a MIMO test through, the
//! status and report objects, and the display quantities.
//!
//! - [`setup`]: the setup on the wire, parsed and checked against the channel table
//!   and the law catalog.
//! - [`check`]: the validation report (ranks, positive semi-definiteness,
//!   feasibility per drive, law shape admission).
//! - [`driver`]: [`driver::MimoRunDriver`], what the service needs from a run.
//! - [`adapter`]: [`adapter::ServiceDriver`], the controller's MIMO Random service
//!   behind the trait, on its own run thread: what a run uses.
//! - [`sim`]: [`sim::SimulatedMimoDriver`], a deterministic stand-in for wire tests
//!   that do not need the controller's service.
//! - [`view`]: the status, prediction and report objects.
//! - [`display`]: the display quantities, their selectors and decimation.
//! - [`record`]: what a run puts in its run folder (`docs/run-folder.md`).
//! - [`law_check`]: the check of a MIMO law on the simulated test articles before it
//!   drives hardware (`laws.check`).
//! - [`reference`]: the reference builders, readers and checks on the wire
//!   (`mimo_random.reference.*`).

pub mod adapter;
pub mod check;
pub mod display;
pub mod driver;
pub mod holds;
pub mod law_check;
pub mod limits;
pub mod model;
pub mod record;
pub mod reference;
pub mod saved_settings;
pub mod setup;
pub mod sim;
pub mod stored;
pub mod view;

use crate::protocol::MethodError;
use crate::random::config::Grid;
use crate::random::view::State;
use crate::random::view::StationRef;
use driver::{MimoRunDriver, MimoRunHandle, MimoStatus, StartContext, StartWait, StopOutcome};
use serde_json::Value;
use std::sync::{Arc, Mutex};

/// The service's handle on one MIMO setup and its run.
pub struct MimoRun {
    pub id: String,
    pub setup: Arc<setup::MimoSetup>,
    pub station: StationRef,
    pub grid: Grid,
    /// The setup's validation report, as `mimo_random.setup` returned it.
    pub validation: Value,
    driver: Mutex<Box<dyn MimoRunDriver>>,
    /// The driver's handle on its run, when it has one: the status, the stop and the
    /// abort go through it, without the lock on the driver.
    handle: Option<Arc<dyn MimoRunHandle>>,
}

impl MimoRun {
    pub fn new(
        id: String,
        setup: Arc<setup::MimoSetup>,
        station: StationRef,
        grid: Grid,
        validation: Value,
        driver: Box<dyn MimoRunDriver>,
    ) -> MimoRun {
        let handle = driver.handle();
        MimoRun {
            id,
            setup,
            station,
            grid,
            validation,
            driver: Mutex::new(driver),
            handle,
        }
    }

    /// Call the driver. Its methods return promptly, so the lock is short; a start
    /// is waited for outside it ([`Self::start`]).
    pub fn with<T>(&self, f: impl FnOnce(&mut dyn MimoRunDriver) -> T) -> T {
        let mut d = match self.driver.lock() {
            Ok(d) => d,
            Err(p) => p.into_inner(),
        };
        f(d.as_mut())
    }

    pub fn facts(&self) -> view::RunFacts<'_> {
        view::RunFacts {
            run_id: &self.id,
            setup: &self.setup,
            station: &self.station,
            grid: &self.grid,
            clock: None,
        }
    }

    /// Hand the start to the run; the caller waits for its answer with the lock let
    /// go.
    pub fn start(&self, ctx: &StartContext) -> Result<StartWait, MethodError> {
        self.with(|d| d.begin_start(ctx))
    }

    /// The driver's status, and the `mimo_random.status` object of it.
    pub fn status(&self) -> (MimoStatus, Value) {
        let s = match &self.handle {
            Some(h) => h.status(),
            None => self.with(|d| d.status()),
        };
        let v = view::status_json(Some((&self.facts(), &s)));
        (s, v)
    }

    /// The run's state.
    pub fn state(&self) -> State {
        match &self.handle {
            Some(h) => h.state(),
            None => self.with(|d| d.state()),
        }
    }

    /// Armed, running, holding for review or stopping.
    pub fn is_live(&self) -> bool {
        self.state().is_live()
    }

    /// The controlled stop.
    pub fn stop(&self, outcome: StopOutcome, by: &str) {
        match &self.handle {
            Some(h) => h.stop(outcome, by),
            None => self.with(|d| d.stop(outcome, by)),
        }
    }

    /// The abort.
    pub fn abort(&self, by: &str) {
        match &self.handle {
            Some(h) => h.abort(by),
            None => self.with(|d| d.abort(by)),
        }
    }

    /// The controlling client went without a goodbye.
    pub fn controller_lost(&self, name: &str) {
        match &self.handle {
            Some(h) => h.controller_lost(name),
            None => self.with(|d| d.controller_lost(name)),
        }
    }

    /// The controlling client came back within the timeout.
    pub fn controller_back(&self, name: &str) {
        match &self.handle {
            Some(h) => h.controller_back(name),
            None => self.with(|d| d.controller_back(name)),
        }
    }

    /// A note from the service for the run's log.
    pub fn note(&self, text: &str, data: &Value) {
        match &self.handle {
            Some(h) => h.note(text, data),
            None => self.with(|d| d.note(text, data)),
        }
    }

    /// A note for the run's log under a kind of its own (`agent_note`,
    /// `sequence`).
    pub fn note_as(&self, kind: &'static str, text: &str, data: &Value) {
        match &self.handle {
            Some(h) => h.note_as(kind, text, data),
            None => self.with(|d| d.note_as(kind, text, data)),
        }
    }

    /// The report object, once the run has finished.
    pub fn report(&self) -> Option<Value> {
        self.with(|d| d.report())
            .map(|r| view::report_json(&self.facts(), &r))
    }
}
