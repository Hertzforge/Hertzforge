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
    PlayInputs, PlayKind, PlayOutputs, RunState, Setup,
};
use hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory;
use hertzforge_shock_common::law_guard::LawClock;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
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
    fn call_deadline_s(&self) -> Option<f64> {
        self.0.call_deadline_s()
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
fn engine_24x12(law: Arc<dyn MimoTwrLawFactory>, clock: Arc<dyn LawClock>) -> MimoTwrEngine {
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

/// A law clock that moves only when a [`Paced`] law is called: reading it
/// costs nothing. Counts its readings.
#[derive(Default)]
struct LawPaced {
    now_us: AtomicU64,
    reads: AtomicU64,
}

impl LawClock for LawPaced {
    fn now_s(&self) -> f64 {
        self.reads.fetch_add(1, Ordering::SeqCst);
        1e-6 * self.now_us.load(Ordering::SeqCst) as f64
    }
}

/// How long one call of a [`Paced`] law takes, microseconds: by its kind,
/// the iterate's number (from 0) and the segment.
type Pace = fn(PlayKind, usize, usize) -> u64;

/// `inner` as a law file whose every call (one per segment) moves `clock`
/// by `pace` first, and whose host holds each call to `deadline_s`; counts
/// the calls of each kind.
struct Paced {
    inner: Arc<dyn MimoTwrLawFactory>,
    clock: Arc<LawPaced>,
    pace: Pace,
    deadline_s: Option<f64>,
    calls: Arc<Mutex<Vec<(PlayKind, usize)>>>,
}

struct PacedLaw {
    inner: Box<dyn MimoTwrLaw + Send>,
    clock: Arc<LawPaced>,
    pace: Pace,
    iterates: usize,
    calls: Arc<Mutex<Vec<(PlayKind, usize)>>>,
}

impl PacedLaw {
    fn step(&mut self, kind: PlayKind, inputs: &PlayInputs<'_>) {
        if kind == PlayKind::Play && inputs.segment_index == 0 && inputs.play_index > 0 {
            self.iterates = inputs.play_index as usize - 1;
        }
        let us = (self.pace)(kind, self.iterates, inputs.segment_index);
        self.clock.now_us.fetch_add(us, Ordering::SeqCst);
        self.calls
            .lock()
            .unwrap()
            .push((kind, inputs.segment_index));
    }
}

impl MimoTwrLaw for PacedLaw {
    fn name(&self) -> &str {
        self.inner.name()
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.step(PlayKind::Seed, inputs);
        self.inner.seed(inputs, out)
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.step(PlayKind::Play, inputs);
        self.inner.iterate(inputs, out)
    }
}

impl MimoTwrLawFactory for Paced {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Ok(Box::new(PacedLaw {
            inner: self.inner.build(setup)?,
            clock: self.clock.clone(),
            pace: self.pace,
            iterates: 0,
            calls: self.calls.clone(),
        }))
    }
    fn describe(&self) -> LawDescriptor {
        self.inner.describe()
    }
    fn manifest(&self) -> LawManifest {
        self.inner.manifest()
    }
    fn kind(&self) -> LawKind {
        LawKind::LawFile
    }
    fn call_deadline_s(&self) -> Option<f64> {
        self.deadline_s
    }
}

type Calls = Arc<Mutex<Vec<(PlayKind, usize)>>>;

/// The 24 x 12 on a record of [`RECORD`] frames under the `matrix` law
/// file paced by `pace`: the engine, its clock and the law's calls.
fn paced_24x12(pace: Pace) -> (MimoTwrEngine, Arc<LawPaced>, Calls) {
    let clock = Arc::new(LawPaced::default());
    let calls: Calls = Arc::default();
    let law = Arc::new(Paced {
        inner: matrix_file(),
        clock: clock.clone(),
        pace,
        deadline_s: Some(60.0),
        calls: calls.clone(),
    });
    (engine_24x12(law, clock.clone()), clock, calls)
}

fn count(calls: &Calls, kind: PlayKind) -> usize {
    calls.lock().unwrap().iter().filter(|c| c.0 == kind).count()
}

/// The 24 x 12 at 65 536 frames with the `matrix` law file, its iterate
/// taking 3420 ms (as it measured on the wall clock on 2026-12-02), 1140 ms
/// for each of its three segments, against the 2000 ms budget of an 8 s
/// record: refused, with the time, the budget and what to do, timed twice
/// (the first over), the engine still configured and nothing armed. Each
/// iterate is stopped once it is past the budget, at 2280 ms: its third
/// segment is not called.
#[test]
fn mimo_twr_a_law_file_over_its_budget_on_the_run_s_record_is_refused_before_the_run() {
    let (e, clock, calls) = paced_24x12(|kind, _, _| match kind {
        PlayKind::Seed => 100_000,
        _ => 1_140_000,
    });
    let t = e.time_law_file().expect("a law file is timed");
    eprintln!("{t:?}");
    assert_eq!(t.record_len, RECORD);
    assert_eq!(t.segments, 3);
    assert_eq!(t.budget_s, 2.0);
    assert_eq!(t.limit_s, 2.0);
    assert_eq!(t.timings_s.len(), 2, "the first over, timed again");
    assert!(t.timings_s.iter().all(|s| (s - 2.28).abs() < 1e-9), "{t:?}");
    assert!(t.stopped && t.unanswered.is_none(), "{t:?}");
    assert!(t.over_budget());
    assert_eq!(
        t.refusal().as_deref(),
        Some(
            "The control law matrix was stopped after 2280 ms of one iterate on this record \
             (65536 frames in 3 segments), over its budget of 2000 ms, so every call of the run \
             would miss. Use a shorter record, a smaller setup (fewer controls, drives or limit \
             channels), or a built-in law."
        )
    );
    // The seed's three segments; two of each iterate's three.
    assert_eq!(count(&calls, PlayKind::Seed), 3);
    assert_eq!(count(&calls, PlayKind::Play), 4);
    // Each whole call read at its start, before its second and third
    // segments (an iterate stopped there), and at its end.
    assert_eq!(clock.reads.load(Ordering::SeqCst), 3 * 4);
    assert_eq!(e.state().0, RunState::Configured);
    assert!(e.setup().is_none(), "the run's law is not built");
}

/// A first iterate over the budget and a second within it (a moment's load
/// on the machine): the better of the two is judged, and the law is not
/// refused. One within the budget at once is timed once.
#[test]
fn mimo_twr_a_law_file_inside_its_budget_is_timed_once_and_not_refused() {
    // The first iterate's segments 1000 ms each, the second's 200, 200 and
    // 100 ms.
    let (e, _, _) = paced_24x12(|kind, iterate, seg| match (kind, iterate, seg) {
        (PlayKind::Seed, _, _) => 100_000,
        (_, 0, _) => 1_000_000,
        (_, _, 2) => 100_000,
        _ => 200_000,
    });
    let t = e.time_law_file().expect("a law file is timed");
    assert_eq!(t.timings_s, vec![3.0, 0.5]);
    assert_eq!(t.took_s, 0.5);
    assert!(!t.over_budget() && t.refusal().is_none(), "{t:?}");

    let (e, clock, calls) = paced_24x12(|_, _, _| 100_000);
    let t = e.time_law_file().expect("a law file is timed");
    assert!(
        (t.timings_s[0] - 0.3).abs() < 1e-9 && t.timings_s.len() == 1,
        "{t:?}"
    );
    assert!(t.refusal().is_none(), "{t:?}");
    assert_eq!(count(&calls, PlayKind::Play), 3);
    assert_eq!(clock.reads.load(Ordering::SeqCst), 4 + 4);
}

/// `matrix` as a law file on the 4 x 4's record (one call), paced by
/// `pace` and held by its host to `deadline_s` a call, every call after
/// the first that reaches `dies_at` (a call number, from 0, counting the
/// seed) answering `OverBudget` as a law stopped at its deadline does, and
/// every later call the same fault at once: the instance a deadline left
/// unusable.
fn on_4x4(pace: Pace, deadline_s: f64, dies_at: Option<usize>) -> (MimoTwrEngine, Calls) {
    struct Dies {
        inner: Box<dyn MimoTwrLaw + Send>,
        at: Option<usize>,
        calls: usize,
        deadline_s: f64,
        dead: Option<LawFault>,
    }
    impl Dies {
        fn call(&mut self) -> Result<(), LawFault> {
            if let Some(f) = &self.dead {
                return Err(f.clone());
            }
            self.calls += 1;
            if self.at == Some(self.calls - 1) {
                let f = LawFault::OverBudget {
                    took_s: self.deadline_s,
                    budget_s: self.deadline_s,
                };
                self.dead = Some(f.clone());
                return Err(f);
            }
            Ok(())
        }
    }
    impl MimoTwrLaw for Dies {
        fn name(&self) -> &str {
            self.inner.name()
        }
        fn seed(&mut self, i: &PlayInputs<'_>, o: &mut PlayOutputs) -> Result<(), LawFault> {
            self.call()?;
            self.inner.seed(i, o)
        }
        fn iterate(&mut self, i: &PlayInputs<'_>, o: &mut PlayOutputs) -> Result<(), LawFault> {
            self.call()?;
            self.inner.iterate(i, o)
        }
    }
    struct DiesFactory(Arc<dyn MimoTwrLawFactory>, Option<usize>, f64);
    impl MimoTwrLawFactory for DiesFactory {
        fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
            Ok(Box::new(Dies {
                inner: self.0.build(setup)?,
                at: self.1,
                calls: 0,
                deadline_s: self.2,
                dead: None,
            }))
        }
        fn describe(&self) -> LawDescriptor {
            self.0.describe()
        }
        fn manifest(&self) -> LawManifest {
            self.0.manifest()
        }
        fn kind(&self) -> LawKind {
            LawKind::LawFile
        }
    }
    let clock = Arc::new(LawPaced::default());
    let calls: Calls = Arc::default();
    let law = Arc::new(Paced {
        inner: Arc::new(DiesFactory(builtin("matrix"), dies_at, deadline_s)),
        clock: clock.clone(),
        pace,
        deadline_s: Some(deadline_s),
        calls: calls.clone(),
    });
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 5);
    let cfg = config(s, &r, "matrix");
    let e = MimoTwrEngine::new(cfg, Arc::new(r), law, whole)
        .unwrap()
        .with_clock(clock);
    (e, calls)
}

/// A law file whose seed runs into its host's deadline answers nothing,
/// and every later call answers the same fault at once: the run would end
/// on its seed. The timing refuses it, though its iterate "takes" no time,
/// and does not time an iterate.
#[test]
fn mimo_twr_a_law_file_whose_seed_hits_its_deadline_is_refused_before_the_run() {
    let (e, calls) = on_4x4(
        |kind, _, _| {
            if kind == PlayKind::Seed {
                10_000_000
            } else {
                0
            }
        },
        10.0,
        Some(0),
    );
    let t = e.time_law_file().expect("a law file is timed");
    eprintln!("{t:?}");
    assert_eq!((t.segments, t.budget_s), (1, 1.0));
    assert!(t.over_budget(), "{t:?}");
    assert!(t.timings_s.is_empty(), "{t:?}");
    let m = t.refusal().unwrap();
    assert!(
        m.starts_with(
            "The control law matrix did not answer its seed: the control law took 10000.0 ms, \
             over its 10000.0 ms budget, on this record (16384 frames in one call), so the run would miss it too."
        ),
        "{m}"
    );
    assert_eq!(count(&calls, PlayKind::Play), 0);
    assert_eq!(e.state().0, RunState::Configured);
}

/// A law file whose first iterate runs into its host's deadline (here
/// 500 ms, under the 1000 ms budget) answers nothing: refused, not passed
/// on the time it took to be stopped, and not timed again.
#[test]
fn mimo_twr_a_law_file_whose_iterate_hits_its_deadline_is_refused_before_the_run() {
    let (e, calls) = on_4x4(
        |kind, _, _| if kind == PlayKind::Seed { 0 } else { 500_000 },
        0.5,
        Some(1),
    );
    let t = e.time_law_file().expect("a law file is timed");
    eprintln!("{t:?}");
    assert_eq!((t.budget_s, t.limit_s), (1.0, 0.5));
    assert_eq!(t.timings_s, vec![0.5]);
    assert!(t.over_budget(), "{t:?}");
    assert!(
        t.unanswered
            .as_deref()
            .is_some_and(|u| u.starts_with("an iterate: the control law took 500.0 ms")),
        "{t:?}"
    );
    assert_eq!(count(&calls, PlayKind::Play), 1);
}

/// A law file whose iterate answers in 900 ms, under its 1000 ms budget but
/// over its host's 800 ms deadline a call: judged against the smaller of
/// the two and refused, twice timed. The run's budget is unchanged.
#[test]
fn mimo_twr_a_law_file_is_judged_against_the_smaller_of_its_budget_and_its_deadline() {
    let (e, _) = on_4x4(
        |kind, _, _| if kind == PlayKind::Seed { 0 } else { 900_000 },
        0.8,
        None,
    );
    let t = e.time_law_file().expect("a law file is timed");
    eprintln!("{t:?}");
    assert_eq!((t.segments, t.budget_s, t.limit_s), (1, 1.0, 0.8));
    assert_eq!(t.deadline_s, Some(0.8));
    assert_eq!(t.timings_s.len(), 2, "{t:?}");
    assert!(t.timings_s.iter().all(|s| (s - 0.9).abs() < 1e-9), "{t:?}");
    assert!(
        t.over_budget() && !t.stopped && t.unanswered.is_none(),
        "{t:?}"
    );
    let m = t.refusal().unwrap();
    assert!(
        m.contains("took 900 ms for one iterate on this record (16384 frames in one call)")
            && m.contains(
                "over the 800 ms its calls may take (its budget of 1000 ms, held to the host's \
             deadline of 800 ms a call)"
            ),
        "{m}"
    );
    // The same law with a deadline over its budget: judged on the budget,
    // and kept.
    let (e, _) = on_4x4(
        |kind, _, _| if kind == PlayKind::Seed { 0 } else { 900_000 },
        10.0,
        None,
    );
    let t = e.time_law_file().expect("a law file is timed");
    assert_eq!(t.limit_s, 1.0);
    assert!(t.refusal().is_none(), "{t:?}");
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
