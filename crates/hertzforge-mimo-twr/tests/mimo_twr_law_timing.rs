//! A law file's iterate timed on the run's own record before the run: over
//! its budget it is refused with a plain message, within it the run goes on,
//! and a built-in law is not timed. The law clock is the engine's injected
//! one, so what is decided does not hang on this machine's speed; the
//! service's test of the same record on the wall clock is on the timing
//! list.

mod common;

use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{
    LawDescriptor, LawFault, LawKind, LawManifest, MimoTwrEngine, MimoTwrLaw, MimoTwrLawFactory,
    RunState, Setup,
};
use hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory;
use hertzforge_shock_common::law_guard::LawClock;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

/// The record the 24 x 12 plays in three segments for a law file.
const RECORD: usize = 65_536;

/// A law clock that moves `step_ms` at every reading: each call timed on
/// it takes exactly `step_ms`. Counts its readings.
struct Stepping {
    step_ms: u64,
    reads: AtomicU64,
}

impl Stepping {
    fn new(step_ms: u64) -> Arc<Self> {
        Arc::new(Stepping {
            step_ms,
            reads: AtomicU64::new(0),
        })
    }
}

impl LawClock for Stepping {
    fn now_s(&self) -> f64 {
        let k = self.reads.fetch_add(1, Ordering::SeqCst);
        1e-3 * (k * self.step_ms) as f64
    }
}

/// A law that counts the instances built of it.
struct Counted(Arc<dyn MimoTwrLawFactory>, Arc<AtomicUsize>);

impl MimoTwrLawFactory for Counted {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        self.1.fetch_add(1, Ordering::SeqCst);
        self.0.build(setup)
    }
    fn describe(&self) -> LawDescriptor {
        self.0.describe()
    }
    fn manifest(&self) -> LawManifest {
        self.0.manifest()
    }
    fn kind(&self) -> LawKind {
        self.0.kind()
    }
}

fn matrix_file() -> Arc<dyn MimoTwrLawFactory> {
    let loaded = law_host()
        .load_twr_mimo(&law_file("hertzforge_law_twr_mimo_matrix"))
        .unwrap();
    Arc::new(WasmTwrMimoLawFactory::new(
        loaded,
        vec![],
        Duration::from_secs(60),
    ))
}

/// An engine for the 24 x 12 on a record of [`RECORD`] frames under `law`,
/// not armed, its law timed on `clock`.
fn engine_24x12(law: Arc<dyn MimoTwrLawFactory>, clock: Arc<Stepping>) -> MimoTwrEngine {
    let s = TwrStructure::Linear24x12;
    let section = RECORD - (2.0 * LEAD_S * s.rate_hz()) as usize;
    let r = reference(s, section, 5);
    let mut cfg = config(s, &r, "matrix");
    cfg.ladder.rungs_db = vec![-6.0, 0.0];
    cfg.ladder.max_plays_per_rung = 1;
    MimoTwrEngine::new(cfg, Arc::new(r), law, whole)
        .unwrap()
        .with_clock(clock)
}

/// The 24 x 12 at 65 536 frames with the `matrix` law file, its iterate
/// taking 3420 ms (as it measured on the wall clock on 2026-12-02) against
/// the 2000 ms budget of an 8 s record: refused, with the time, the budget
/// and what to do, timed twice (the first over), the engine still
/// configured and nothing armed.
#[test]
fn mimo_twr_a_law_file_over_its_budget_on_the_run_s_record_is_refused_before_the_run() {
    let clock = Stepping::new(3420);
    let e = engine_24x12(matrix_file(), clock.clone());
    let t = e.time_law_file().expect("a law file is timed");
    eprintln!("{t:?}");
    assert_eq!(t.record_len, RECORD);
    assert_eq!(t.segments, 3);
    assert_eq!(t.budget_s, 2.0);
    assert_eq!(t.timings_s.len(), 2, "the first over, timed again");
    assert!(t.timings_s.iter().all(|s| (s - 3.42).abs() < 1e-9), "{t:?}");
    assert!(t.over_budget());
    assert_eq!(
        t.refusal().as_deref(),
        Some(
            "The control law matrix took 3420 ms for one iterate on this record (65536 frames \
             in 3 segments), over its budget of 2000 ms, so every call of the run would miss. \
             Use a shorter record, a smaller setup (fewer controls, drives or limit channels), \
             or a built-in law."
        )
    );
    // The seed and two iterates, each read twice.
    assert_eq!(clock.reads.load(Ordering::SeqCst), 6);
    assert_eq!(e.state().0, RunState::Configured);
    assert!(e.setup().is_none(), "the run's law is not built");
}

/// A first iterate over the budget and a second within it (a moment's load
/// on the machine): the better of the two is judged, and the law is not
/// refused. One within the budget at once is timed once.
#[test]
fn mimo_twr_a_law_file_inside_its_budget_is_timed_once_and_not_refused() {
    struct Loaded(AtomicU64);
    impl LawClock for Loaded {
        // Readings 0, 1 the seed, 2, 3 the first iterate, 4, 5 the second.
        fn now_s(&self) -> f64 {
            [0.0, 0.5, 1.0, 4.0, 5.0, 5.5][self.0.fetch_add(1, Ordering::SeqCst) as usize]
        }
    }
    let s = TwrStructure::Linear24x12;
    let section = RECORD - (2.0 * LEAD_S * s.rate_hz()) as usize;
    let r = reference(s, section, 5);
    let cfg = config(s, &r, "matrix");
    let e = MimoTwrEngine::new(cfg, Arc::new(r), matrix_file(), whole)
        .unwrap()
        .with_clock(Arc::new(Loaded(AtomicU64::new(0))));
    let t = e.time_law_file().expect("a law file is timed");
    assert_eq!(t.timings_s, vec![3.0, 0.5]);
    assert_eq!(t.took_s, 0.5);
    assert!(!t.over_budget() && t.refusal().is_none(), "{t:?}");

    let clock = Stepping::new(500);
    let e = engine_24x12(matrix_file(), clock.clone());
    let t = e.time_law_file().expect("a law file is timed");
    assert_eq!(t.timings_s, vec![0.5]);
    assert!(t.refusal().is_none(), "{t:?}");
    assert_eq!(clock.reads.load(Ordering::SeqCst), 4);
}

/// A built-in law is not timed: no instance is built for it and the clock
/// is not read, on the same record and setup the law file is refused on.
#[test]
fn mimo_twr_a_built_in_law_is_not_timed_before_the_run() {
    let built = Arc::new(AtomicUsize::new(0));
    let clock = Stepping::new(3420);
    let e = engine_24x12(
        Arc::new(Counted(builtin("matrix"), built.clone())),
        clock.clone(),
    );
    assert!(e.time_law_file().is_none());
    assert_eq!(built.load(Ordering::SeqCst), 0);
    assert_eq!(clock.reads.load(Ordering::SeqCst), 0);
    // The law file on the same run is built once, for the timing alone.
    let built = Arc::new(AtomicUsize::new(0));
    let e = engine_24x12(Arc::new(Counted(matrix_file(), built.clone())), clock);
    assert!(e.time_law_file().is_some());
    assert_eq!(built.load(Ordering::SeqCst), 1);
}
