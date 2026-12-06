//! The guards of a run on the simulator structures: a limit channel's trip,
//! an envelope abort, an input overload and a lost response mid-play, each
//! naming its channel and frame and ending every drive at zero inside the
//! stated frames; an operator's stop and abort mid-play, a dropped
//! controller; a law that misses its budget, traps or answers wrongly; and
//! the order at the end of a run.
//!
//! The stop's frames: the firer stops the station within the blocks it may
//! read ahead of its watch (7 at the default budget at 8192 Hz, 128-frame
//! blocks) from the end of the block the watch stopped on, and the
//! simulator's emergency ramp takes every drive to exactly zero 917 frames
//! after that; the firer's own tests
//! (`hertzforge-shock-host/tests/mimo_twr_play_watch.rs`) measure the ramp
//! on the drives themselves. Here the station's log gives the first part,
//! and that nothing more was written.

mod common;

use common::station::{Fault, Station};
use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::limits::MAX_ENVELOPE_ABORT_FRAC;
use hertzforge_mimo_twr::{
    HoldAnswer, HoldChoice, LawCallReport, LawDescriptor, LawFault, LawKind, LawManifest,
    MimoTwrConfig, MimoTwrEngine, MimoTwrLaw, MimoTwrLawFactory, Outcome, PlayInputs, PlayOutputs,
    Setup, ShotPath, StationFacts, TripKind,
};
use hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory;
use hertzforge_module_abi::StationClass;
use hertzforge_shock_common::law_guard::LawClock;
use hertzforge_shock_host::service::firer::{InputWatch, WatchedShot};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

const BLOCK: usize = 128;
const AHEAD: usize = 7;
const RAMP_FRAMES: usize = 917;
/// The read the faults start on in the first play: past the quiet frames
/// and the lead-in, inside the section.
const FAULT_READ: usize = 60;

fn engine(s: TwrStructure, cfg: MimoTwrConfig, law: Arc<dyn MimoTwrLawFactory>) -> MimoTwrEngine {
    MimoTwrEngine::new(cfg, Arc::new(reference(s, SECTION, 11)), law, whole).unwrap()
}

fn arm(e: &mut MimoTwrEngine, s: TwrStructure, st: &Station) {
    e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim)
        .unwrap();
}

/// The station was stopped hard in the first play within the stated read
/// ahead of the trip's frame, and nothing was written after.
fn stopped_within_bound(e: &MimoTwrEngine, st: &Station, at_frame: usize) -> usize {
    let rec = e.record();
    let first = played_before_runs(e) + 1;
    let log = st.log.lock().unwrap();
    assert_eq!(log.emergency_stops, 1, "{:?}", log.events);
    let (start, read) = log.at_emergency_stop[0];
    assert_eq!(start, first);
    let trip_row = rec.quiet_frames + rec.lag_frames + at_frame;
    let past = read.saturating_sub(trip_row);
    assert!(
        past <= BLOCK + (AHEAD - 1) * BLOCK,
        "{past} frames read past the trip's frame {at_frame}"
    );
    assert_eq!(log.written_after_emergency_stop, 0);
    past
}

#[test]
fn mimo_twr_a_limit_channel_on_the_article_trips_the_run_and_names_itself() {
    let s = TwrStructure::BaseArticle5x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    let bound = s.full_level_g_rms();
    for c in cfg.channels.iter_mut().filter(|c| c.channel == "4") {
        c.limit.as_mut().unwrap().peak = Some(bound);
    }
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    let tripped = match e.identify() {
        Err(_) => true,
        Ok(_) => {
            e.run_to_end().unwrap();
            false
        }
    };
    let end = e.end().unwrap().clone();
    let t = end.trip.clone().unwrap();
    eprintln!(
        "article limit: tripped in {}; {:?} at {:?}: {:.3} g against {bound:.3} g",
        if tripped { "identification" } else { "a play" },
        t.kind,
        t.at_frame,
        t.value
    );
    assert_eq!(end.outcome, Outcome::Aborted);
    assert_eq!(t.kind, TripKind::LimitPeak);
    assert_eq!(t.channel.as_deref(), Some("4"));
    assert!(t.value > bound && t.bound == bound);
    assert!(t.at_frame.is_some());
    assert!(end.detail.contains("channel 4"), "{}", end.detail);
    let log = st.log.lock().unwrap();
    assert_eq!(log.emergency_stops, 1);
    assert_eq!(log.written_after_emergency_stop, 0);
}

#[test]
fn mimo_twr_an_envelope_abort_mid_play_ends_every_drive_at_zero_inside_the_stated_frames() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let kick = 3.0 * s.full_level_g_rms() as f32;
    let st = Station::new(station(s)).with_fault(
        first_play(s, &cfg),
        FAULT_READ,
        Fault::Offset {
            slot: 0,
            value: kick,
        },
    );
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let rep = e.play().unwrap().clone();
    let t = rep.trip.clone().expect("the play tripped");
    assert_eq!(t.kind, TripKind::Envelope);
    assert_eq!(t.channel.as_deref(), Some("0"));
    let at = t.at_frame.unwrap();
    assert!(t.value > t.bound);
    let end = e.end().unwrap();
    assert_eq!(end.outcome, Outcome::Aborted);
    let past = stopped_within_bound(&e, &st, at);
    eprintln!(
        "envelope: frame {at}, {:.3} against {:.3}; stopped {past} frames past it, at zero \
         {} frames after that",
        t.value, t.bound, RAMP_FRAMES
    );
}

#[test]
fn mimo_twr_an_input_overload_mid_play_stops_the_run_and_names_the_input() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    // The table's range is 100 g on every input: 99 g more on input 1.
    let st = Station::new(station(s)).with_fault(
        first_play(s, &cfg),
        FAULT_READ,
        Fault::Offset {
            slot: 1,
            value: 99.0,
        },
    );
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let t = e.play().unwrap().trip.clone().unwrap();
    assert_eq!(t.kind, TripKind::InputOverload);
    assert_eq!(t.channel.as_deref(), Some("1"));
    assert_eq!(t.bound, 98.0);
    assert!(t.value >= 98.0);
    stopped_within_bound(&e, &st, t.at_frame.unwrap());
}

#[test]
fn mimo_twr_a_trip_in_the_last_blocks_of_a_play_gets_its_one_emergency_stop() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    // How many reads a whole first play takes.
    let clean = Station::new(station(s));
    let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix"));
    arm(&mut e, s, &clean);
    e.identify().unwrap();
    e.play().unwrap();
    let reads = clean.log.lock().unwrap().reads;
    drop(e);
    for from in [reads - 1, reads] {
        let st = Station::new(station(s)).with_fault(
            first_play(s, &config(s, &r, "matrix")),
            from,
            Fault::Offset {
                slot: 1,
                value: 99.0,
            },
        );
        let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix"));
        arm(&mut e, s, &st);
        e.identify().unwrap();
        let t = e.play().unwrap().trip.clone();
        let log = st.log.lock().unwrap();
        eprintln!(
            "overload from read {from} of {reads}: {:?}, {:?}",
            t.as_ref().map(|t| t.kind),
            log.events
        );
        assert_eq!(t.unwrap().kind, TripKind::InputOverload, "read {from}");
        assert_eq!(log.emergency_stops, 1, "read {from}: {:?}", log.events);
        assert_eq!(log.written_after_emergency_stop, 0);
    }
}

#[test]
fn mimo_twr_a_control_that_stops_responding_mid_play_stops_the_run_by_name() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    // The envelope would see a lost response first; this test is of the
    // loss rule alone.
    cfg.tolerances.envelope_alarm_frac = MAX_ENVELOPE_ABORT_FRAC;
    cfg.tolerances.envelope_abort_frac = MAX_ENVELOPE_ABORT_FRAC;
    let st = Station::new(station(s)).with_fault(
        first_play(s, &cfg),
        FAULT_READ,
        Fault::Lost { slot: 2 },
    );
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let t = e.play().unwrap().trip.clone().unwrap();
    assert_eq!(t.kind, TripKind::ResponseLost);
    assert_eq!(t.channel.as_deref(), Some("2"));
    stopped_within_bound(&e, &st, t.at_frame.unwrap());
}

#[test]
fn mimo_twr_an_operator_abort_mid_play_ends_every_drive_at_zero_inside_the_stated_frames() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix"));
    let st = Station::new(station(s))
        .with_fault(
            first_play(s, &config(s, &r, "matrix")),
            FAULT_READ,
            Fault::Raise,
        )
        .raising(e.handles().abort);
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let t = e.play().unwrap().trip.clone().unwrap();
    assert_eq!(t.kind, TripKind::Operator);
    assert_eq!(e.end().unwrap().outcome, Outcome::OperatorAbort);
    // An abort is a command; the host names who sent it.
    assert_eq!(e.end().unwrap().detail, "aborted on command");
    // The abort is not on the record's time line: it is measured from the
    // read the operator raised it on.
    let first = played_before_runs(&e) + 1;
    let log = st.log.lock().unwrap();
    assert_eq!(log.emergency_stops, 1, "{:?}", log.events);
    let (start, read) = log.at_emergency_stop[0];
    assert_eq!(start, first);
    let past = read.saturating_sub(log.raised_at.unwrap());
    assert!(
        past <= BLOCK + (AHEAD - 1) * BLOCK,
        "{past} frames read past the abort"
    );
    assert_eq!(log.written_after_emergency_stop, 0);
}

/// A fire path that keeps only one of the engine's two abort paths: the
/// firer's cancel (the watch answers continue on every block) or the watch
/// (no cancel is passed on).
struct OnePath {
    inner: Box<dyn ShotPath>,
    cancel: bool,
}

impl ShotPath for OnePath {
    fn arm(&mut self, fs_hz: f64) -> Result<StationFacts, String> {
        self.inner.arm(fs_hz)
    }
    fn set_quiet_frames(&mut self, frames: usize) {
        self.inner.set_quiet_frames(frames)
    }
    fn watch_budget(&self, requested: Duration) -> Result<Duration, String> {
        self.inner.watch_budget(requested)
    }
    fn fire(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        cancel: Option<&AtomicBool>,
        watch: InputWatch,
    ) -> Result<WatchedShot, String> {
        if self.cancel {
            let blind = InputWatch::new(watch.lag_frames(), |_| {
                hertzforge_shock_host::service::firer::WatchVerdict::Continue
            })
            .with_budget(watch.budget());
            self.inner.fire(drive, n_drive, cancel, blind)
        } else {
            self.inner.fire(drive, n_drive, None, watch)
        }
    }
    fn stop(&mut self) -> Result<(), String> {
        self.inner.stop()
    }
    fn emergency_stop(&mut self) -> Result<(), String> {
        self.inner.emergency_stop()
    }
}

/// An operator abort mid-play through one path only; the station's calls
/// in the first play, in order.
fn abort_through(cancel: bool) -> Vec<&'static str> {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix"));
    let st = Station::new(station(s))
        .with_fault(
            first_play(s, &config(s, &r, "matrix")),
            FAULT_READ,
            Fault::Raise,
        )
        .raising(e.handles().abort);
    let firer = hertzforge_shock_host::BackendPulseFirer::new(
        st.clone(),
        table(s),
        StationClass::HertzforgeSim,
    )
    .unwrap();
    let path = OnePath {
        inner: Box::new(hertzforge_mimo_twr::FirerShot::new(firer)),
        cancel,
    };
    e.arm_with(Box::new(path), &table(s)).unwrap();
    e.identify().unwrap();
    let t = e.play().unwrap().trip.clone().unwrap();
    assert_eq!(t.kind, TripKind::Operator);
    assert_eq!(e.end().unwrap().outcome, Outcome::OperatorAbort);
    let first = played_before_runs(&e) + 1;
    let log = st.log.lock().unwrap();
    assert_eq!(log.emergency_stops, 1, "{:?}", log.events);
    let (start, read) = log.at_emergency_stop[0];
    assert_eq!(start, first);
    let past = read.saturating_sub(log.raised_at.unwrap());
    assert!(
        past <= BLOCK + (AHEAD - 1) * BLOCK,
        "{past} frames read past the abort"
    );
    assert_eq!(log.written_after_emergency_stop, 0);
    // The calls after the first play's start.
    let at = log
        .events
        .iter()
        .enumerate()
        .filter(|(_, e)| **e == "start")
        .nth(first - 1)
        .unwrap()
        .0;
    log.events[at + 1..].to_vec()
}

#[test]
fn mimo_twr_an_operator_abort_seen_by_the_watch_alone_stops_hard_first() {
    let calls = abort_through(false);
    eprintln!("watch path: {calls:?}");
    // The firer cut the play short with the emergency stop, before any
    // park.
    assert_eq!(calls.first(), Some(&"emergency_stop"), "{calls:?}");
}

#[test]
fn mimo_twr_an_operator_abort_seen_by_the_cancel_alone_parks_then_stops_hard() {
    let calls = abort_through(true);
    eprintln!("cancel path: {calls:?}");
    // The firer parked on its cancel; the engine's emergency stop came
    // after (single-output TWR's order).
    let park = calls.iter().position(|c| *c == "stop").unwrap();
    let hard = calls.iter().position(|c| *c == "emergency_stop").unwrap();
    assert!(park < hard, "{calls:?}");
}

#[test]
fn mimo_twr_an_operator_stop_mid_play_lets_the_record_end_at_rest_then_parks() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix"));
    let st = Station::new(station(s))
        .with_fault(
            first_play(s, &config(s, &r, "matrix")),
            FAULT_READ,
            Fault::Raise,
        )
        .raising(e.handles().stop);
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let rep = e.play().unwrap().clone();
    // The play was judged whole, then the run stopped.
    assert!(rep.trip.is_none());
    assert!(rep.verdict.global_rms_error_pct.is_finite());
    assert_eq!(e.reports().len(), 1);
    assert_eq!(e.end().unwrap().outcome, Outcome::OperatorStop);
    let log = st.log.lock().unwrap();
    assert_eq!(log.emergency_stops, 0, "{:?}", log.events);
    assert!(log.stops >= 1);
}

#[test]
fn mimo_twr_a_dropped_controller_takes_every_drive_to_zero() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let st = Station::new(station(s));
    let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix"));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    e.play().unwrap();
    assert_eq!(st.log.lock().unwrap().emergency_stops, 0);
    drop(e);
    let log = st.log.lock().unwrap();
    assert_eq!(log.emergency_stops, 1, "{:?}", log.events);
    assert_eq!(log.written_after_emergency_stop, 0);
}

/// A clock on which every law call takes `step` seconds.
struct Slow {
    step: f64,
    calls: AtomicUsize,
}

impl LawClock for Slow {
    fn now_s(&self) -> f64 {
        self.calls.fetch_add(1, Ordering::SeqCst) as f64 * self.step
    }
}

fn calls(e: &MimoTwrEngine) -> Vec<LawCallReport> {
    e.reports()
        .iter()
        .filter_map(|r| r.law_call.clone())
        .collect()
}

#[test]
fn mimo_twr_a_law_over_its_budget_misses_and_the_first_solve_has_its_own() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    // The record is 2 s: a call's budget 0.25 x 4 s = 1 s, the first
    // solve's four times that. Every call takes 3 s.
    let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix")).with_clock(Arc::new(Slow {
        step: 3.0,
        calls: AtomicUsize::new(0),
    }));
    let st = Station::new(station(s));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    let c = calls(&e);
    assert_eq!((c[0].call.as_str(), c[0].used), ("seed", true));
    assert_eq!(c[0].budget_s, 4.0);
    for k in &c[1..] {
        assert_eq!(k.miss.as_deref(), Some("over_budget"));
        assert_eq!(k.budget_s, 1.0);
        assert!(!k.used);
    }
    // A miss holds the drive in force: every play played the seed's drive,
    // and three misses in a row end the run.
    assert_eq!(end.outcome, Outcome::LawFault);
    assert_eq!(end.trip.unwrap().kind, TripKind::LawFault);
    assert_eq!(e.reports().len(), 3);
    let drives = &e.record().rung_drives;
    assert!(drives.windows(2).all(|w| w[0].drive == w[1].drive));
}

fn misbehaving(mode: &str) -> Arc<dyn MimoTwrLawFactory> {
    let law = law_host()
        .load_twr_mimo(&law_file("law_fixture_twr_mimo_misbehave"))
        .unwrap();
    Arc::new(SeededBy {
        seed: builtin("matrix"),
        rest: Arc::new(WasmTwrMimoLawFactory::new(
            law,
            vec![hertzforge_law_host::Param {
                key: "mode".into(),
                value: hertzforge_law_host::ParamValue::Choice(mode.into()),
            }],
            Duration::from_secs(10),
        )),
    })
}

/// A law whose first drive is one law's and every later drive another's:
/// the misbehaving fixture's seed is a constant, which the response guards
/// would stop before any iterate was called.
struct SeededBy {
    seed: Arc<dyn MimoTwrLawFactory>,
    rest: Arc<dyn MimoTwrLawFactory>,
}

struct SeededLaw {
    seed: Box<dyn MimoTwrLaw + Send>,
    rest: Box<dyn MimoTwrLaw + Send>,
}

impl MimoTwrLaw for SeededLaw {
    fn name(&self) -> &str {
        self.rest.name()
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.seed.seed(inputs, out)
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.rest.iterate(inputs, out)
    }
}

impl MimoTwrLawFactory for SeededBy {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Ok(Box::new(SeededLaw {
            seed: self.seed.build(setup)?,
            rest: self.rest.build(setup)?,
        }))
    }
    fn describe(&self) -> LawDescriptor {
        self.rest.describe()
    }
    fn manifest(&self) -> LawManifest {
        // The values either law may report.
        let mut m = self.rest.manifest();
        for v in self.seed.manifest().values {
            if !m.values.contains(&v) {
                m.values.push(v);
            }
        }
        m
    }
    fn kind(&self) -> LawKind {
        self.rest.kind()
    }
}

#[test]
fn mimo_twr_a_law_that_traps_or_answers_wrongly_misses_by_name_and_ends_the_run() {
    let s = TwrStructure::Linear4x4;
    for (mode, reason) in [("trap", "panicked"), ("nan", "non_finite")] {
        let r = reference(s, SECTION, 11);
        let mut e = engine(s, config(s, &r, "matrix"), misbehaving(mode));
        let st = Station::new(station(s));
        arm(&mut e, s, &st);
        e.identify().unwrap();
        let end = e.run_to_end().unwrap();
        let c = calls(&e);
        eprintln!(
            "{mode}: {} plays, misses {:?}; {:?} {}\n{}",
            e.reports().len(),
            c.iter().map(|k| k.miss.clone()).collect::<Vec<_>>(),
            end.outcome,
            end.detail,
            plays_line(&e)
        );
        assert!(c[0].used, "{mode}: the guest misbehaves on iterate only");
        assert!(
            c[1..].iter().all(|k| k.miss.as_deref() == Some(reason)),
            "{mode}"
        );
        assert_eq!(end.outcome, Outcome::LawFault, "{mode}");
        assert_eq!(e.reports().len(), 3, "{mode}");
        assert!(e
            .reports()
            .iter()
            .skip(1)
            .all(|p| p.law_fault.is_none() || p.law_fault.as_deref() == Some(reason)));
        // The station was parked, not stopped hard: nothing was in danger.
        assert_eq!(st.log.lock().unwrap().emergency_stops, 0, "{mode}");
    }
}

/// A fire path that says when it is released.
struct Told {
    inner: Box<dyn ShotPath>,
    log: Arc<Mutex<Vec<&'static str>>>,
}

impl ShotPath for Told {
    fn arm(&mut self, fs_hz: f64) -> Result<StationFacts, String> {
        self.inner.arm(fs_hz)
    }
    fn set_quiet_frames(&mut self, frames: usize) {
        self.inner.set_quiet_frames(frames)
    }
    fn watch_budget(&self, requested: Duration) -> Result<Duration, String> {
        self.inner.watch_budget(requested)
    }
    fn fire(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        cancel: Option<&AtomicBool>,
        watch: InputWatch,
    ) -> Result<WatchedShot, String> {
        self.inner.fire(drive, n_drive, cancel, watch)
    }
    fn stop(&mut self) -> Result<(), String> {
        let r = self.inner.stop();
        self.log.lock().unwrap().push("released");
        r
    }
    fn emergency_stop(&mut self) -> Result<(), String> {
        let r = self.inner.emergency_stop();
        self.log.lock().unwrap().push("released hard");
        r
    }
}

#[test]
fn mimo_twr_the_station_is_released_before_the_run_says_it_is_finished() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let log = Arc::new(Mutex::new(Vec::new()));
    let l2 = Arc::clone(&log);
    let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix"))
        .with_publisher(Box::new(move |_| l2.lock().unwrap().push("finished")));
    let firer = hertzforge_shock_host::BackendPulseFirer::new(
        station(s),
        table(s),
        StationClass::HertzforgeSim,
    )
    .unwrap();
    let told = Told {
        inner: Box::new(hertzforge_mimo_twr::FirerShot::new(firer)),
        log: Arc::clone(&log),
    };
    e.arm_with(Box::new(told), &table(s)).unwrap();
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    assert_eq!(end.outcome, Outcome::Completed, "{}", plays_line(&e));
    assert_eq!(*log.lock().unwrap(), vec!["released", "finished"]);
}

/// How a test's watch misbehaves on the first play.
#[derive(Clone, Copy, Debug)]
enum Misbehave {
    /// It answers its first block later than its budget.
    Late,
    /// It panics on its first block.
    Panics,
}

/// A fire path whose watch, on the fire numbered `at` (the first play),
/// misbehaves on its first block; every other fire is the engine's own.
struct BadWatch {
    inner: Box<dyn ShotPath>,
    at: usize,
    fires: usize,
    how: Misbehave,
}

impl ShotPath for BadWatch {
    fn arm(&mut self, fs_hz: f64) -> Result<StationFacts, String> {
        self.inner.arm(fs_hz)
    }
    fn set_quiet_frames(&mut self, frames: usize) {
        self.inner.set_quiet_frames(frames)
    }
    fn watch_budget(&self, requested: Duration) -> Result<Duration, String> {
        self.inner.watch_budget(requested)
    }
    fn fire(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        cancel: Option<&AtomicBool>,
        watch: InputWatch,
    ) -> Result<WatchedShot, String> {
        self.fires += 1;
        if self.fires != self.at {
            return self.inner.fire(drive, n_drive, cancel, watch);
        }
        let budget = watch.budget();
        let how = self.how;
        let mut first = true;
        let bad = InputWatch::new(watch.lag_frames(), move |_| {
            if std::mem::take(&mut first) {
                match how {
                    Misbehave::Late => std::thread::sleep(budget * 3 + Duration::from_millis(200)),
                    Misbehave::Panics => panic!("the watch failed on its first block"),
                }
            }
            hertzforge_shock_host::service::firer::WatchVerdict::Continue
        })
        .with_budget(budget);
        self.inner.fire(drive, n_drive, cancel, bad)
    }
    fn stop(&mut self) -> Result<(), String> {
        self.inner.stop()
    }
    fn emergency_stop(&mut self) -> Result<(), String> {
        self.inner.emergency_stop()
    }
}

/// The first play's end on a station whose play ends in a fault, and the
/// station's log.
fn first_play_ends_on_a_station_fault(
    e: &mut MimoTwrEngine,
    st: &Station,
    what: &str,
) -> hertzforge_mimo_twr::RunEnd {
    e.identify().unwrap();
    let rep = e.play().unwrap().clone();
    let end = e.end().cloned().unwrap_or_else(|| {
        panic!(
            "{what}: the run did not end; play 1 {:?}\n{}",
            rep.trip,
            plays_line(e)
        )
    });
    eprintln!("{what}: {:?} {} ({})", end.outcome, end.reason, end.detail);
    // The play is reported as tripped on the station, not judged.
    let t = rep.trip.expect("the play names its trip");
    assert_eq!(t.kind, TripKind::Station, "{what}");
    assert_eq!(end.outcome, Outcome::Fault, "{what}");
    assert_eq!(end.reason, "station", "{what}");
    assert_eq!(end.trip.as_ref().unwrap().kind, TripKind::Station, "{what}");
    // The outputs are let go, taken to zero by an emergency stop, and
    // nothing was written after it; nothing more plays.
    assert!(!e.holds_outputs(), "{what}");
    let log = st.log.lock().unwrap();
    assert!(log.emergency_stops >= 1, "{what}: {:?}", log.events);
    assert_eq!(log.written_after_emergency_stop, 0, "{what}");
    let starts = log.starts;
    drop(log);
    assert!(e.play().is_err(), "{what}: a play after the end");
    assert_eq!(st.log.lock().unwrap().starts, starts, "{what}");
    end
}

/// A watch that answers late, or fails, on the first play ends the run on a
/// station fault that says so; the play is not judged as if it had played.
#[test]
fn mimo_twr_a_late_or_failed_watch_mid_play_ends_the_run_on_a_station_fault() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    for how in [Misbehave::Late, Misbehave::Panics] {
        let st = Station::new(station(s));
        let mut e = engine(s, cfg.clone(), builtin("matrix"));
        let firer = hertzforge_shock_host::BackendPulseFirer::new(
            st.clone(),
            table(s),
            StationClass::HertzforgeSim,
        )
        .unwrap();
        let path = BadWatch {
            inner: Box::new(hertzforge_mimo_twr::FirerShot::new(firer)),
            at: first_play(s, &cfg),
            fires: 0,
            how,
        };
        e.arm_with(Box::new(path), &table(s)).unwrap();
        let what = format!("{how:?}");
        let end = first_play_ends_on_a_station_fault(&mut e, &st, &what);
        let word = match how {
            Misbehave::Late => "Late",
            Misbehave::Panics => "Failed",
        };
        assert!(end.detail.contains("watch"), "{what}: {}", end.detail);
        assert!(end.detail.contains(word), "{what}: {}", end.detail);
    }
}

/// A station whose read fails mid-play ends the run on a station fault.
#[test]
fn mimo_twr_a_station_that_fails_mid_play_ends_the_run_on_a_station_fault() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let st = Station::new(station(s)).with_fault(first_play(s, &cfg), FAULT_READ, Fault::Fail);
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    let end = first_play_ends_on_a_station_fault(&mut e, &st, "a failed read");
    assert!(end.detail.contains("read failed"), "{}", end.detail);
}

/// A station that declares no output cover cannot bound how long a play may
/// hold a write, so it is refused when it is armed, by name, before
/// anything plays: no start, no frame written, and the run is not armed.
#[test]
fn mimo_twr_a_station_with_no_declared_output_cover_is_refused_before_anything_plays() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let st = Station::new(station(s)).without_cover();
    let mut e = engine(s, config(s, &r, "matrix"), builtin("matrix"));
    let got = e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim);
    let err = got.expect_err("a station with no cover was armed");
    eprintln!("{err}");
    assert_eq!(err.reason(), "station", "{err}");
    assert!(err.to_string().contains("no output cover"), "{err}");
    assert_ne!(e.state().0, hertzforge_mimo_twr::RunState::Armed);
    assert!(e.identify().is_err());
    let log = st.log.lock().unwrap();
    assert_eq!(log.starts, 0, "{:?}", log.events);
    assert!(log.peak_written.is_empty());
}

/// A play that alarms and then trips keeps its alarms in its report: with
/// an alarm band tight enough that the play alarms from its first blocks,
/// a kick at read 60 that aborts it leaves a report with both the trip and
/// the alarms before it.
#[test]
fn mimo_twr_a_tripped_plays_report_keeps_its_alarms() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    cfg.tolerances.envelope_alarm_frac = 0.001;
    let kick = 3.0 * s.full_level_g_rms() as f32;
    let st = Station::new(station(s)).with_fault(
        first_play(s, &cfg),
        FAULT_READ,
        Fault::Offset {
            slot: 0,
            value: kick,
        },
    );
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let rep = e.play().unwrap().clone();
    let t = rep.trip.clone().expect("the play tripped");
    eprintln!("{:?}; {} alarms", t.kind, rep.alarms.len());
    assert_eq!(t.kind, TripKind::Envelope);
    assert!(
        !rep.alarms.is_empty(),
        "the tripped play's alarms were lost"
    );
    assert!(rep
        .alarms
        .iter()
        .all(|a| a.at_frame.unwrap_or(0) <= t.at_frame.unwrap()));
}

/// A limit channel's running rms trips the run on the engine path, by
/// name: on the article, channel 4's running rms bound at a quarter of its
/// full-level rms (its peak bound left far off).
#[test]
fn mimo_twr_a_limit_channels_running_rms_trips_the_run_by_name() {
    let s = TwrStructure::BaseArticle5x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    let bound = 0.25 * s.full_level_g_rms();
    for c in cfg.channels.iter_mut().filter(|c| c.channel == "4") {
        let l = c.limit.as_mut().unwrap();
        l.peak = None;
        l.running_rms = Some(bound);
    }
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    if e.identify().is_ok() {
        e.run_to_end().unwrap();
    }
    let end = e.end().unwrap().clone();
    let t = end.trip.clone().expect("a trip");
    eprintln!(
        "{:?} {:?} at {:?}: {:.4} against {bound:.4}; {}",
        end.outcome, t.kind, t.at_frame, t.value, end.detail
    );
    assert_eq!(end.outcome, Outcome::Aborted);
    assert_eq!(t.kind, TripKind::LimitRms);
    assert_eq!(t.channel.as_deref(), Some("4"));
    assert!(t.value > bound && t.bound == bound);
    assert!(end.detail.contains("channel 4"), "{}", end.detail);
    let log = st.log.lock().unwrap();
    assert_eq!(log.emergency_stops, 1);
    assert_eq!(log.written_after_emergency_stop, 0);
}

/// The tall 6x3, held at its prediction, with the controls in `widen`
/// answered "widen that control's tolerance" (a gate 10 points over the
/// unreachable part) and every other held control "judge against the
/// reachable reference", armed on `st` and ready for its first play. The
/// widened channels come back with the engine.
fn tall_answered(
    cfg: &MimoTwrConfig,
    st: &Station,
    widen: &[usize],
) -> (MimoTwrEngine, Vec<String>) {
    let s = TwrStructure::Tall6x3;
    let mut e = engine(s, cfg.clone(), builtin("matrix"));
    arm(&mut e, s, st);
    let p = e.identify().unwrap().clone();
    assert!(p.held);
    let mut widened = Vec::new();
    let answers: Vec<HoldAnswer> = p
        .controls
        .iter()
        .enumerate()
        .filter(|(_, c)| c.held)
        .map(|(i, c)| {
            let choice = if widen.contains(&i) {
                widened.push(c.channel.clone());
                HoldChoice::WidenTolerance {
                    gate_pct: c.unreachable_pct + 10.0,
                }
            } else {
                HoldChoice::JudgeReachable
            };
            HoldAnswer {
                channel: c.channel.clone(),
                choice,
            }
        })
        .collect();
    e.resolve_hold(&answers).unwrap();
    (e, widened)
}

/// The abort band entered for a control watched about its full reference:
/// the abort fraction of its reference's peak about the mean, at the rung.
fn entered_abort_band(e: &MimoTwrEngine, cfg: &MimoTwrConfig, c: usize, rung_db: f64) -> f64 {
    let all = e.reference_full();
    let n = all.len() / e.prediction().unwrap().controls.len();
    let own = &all[c * n..(c + 1) * n];
    let m = own.iter().sum::<f64>() / n as f64;
    let pk = own.iter().fold(0.0f64, |a, v| a.max((v - m).abs()));
    cfg.tolerances.envelope_abort_frac * pk * 10f64.powf(rung_db / 20.0)
}

/// A control whose tolerance was widened at the hold is watched about its
/// full reference with both bands grown, frame by frame, by its unreachable
/// part: a run doing what was chosen is not aborted on it. On the tall
/// 6x3 with every held control widened, no play trips the envelope on a
/// widened control.
#[test]
fn mimo_twr_a_widened_tall_run_is_not_aborted_by_the_envelope_on_a_widened_control() {
    let s = TwrStructure::Tall6x3;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let st = Station::new(station(s));
    let (mut e, widened) = tall_answered(&cfg, &st, &[0, 1, 2, 3, 4, 5]);
    assert!(!widened.is_empty());
    let end = e.run_to_end().unwrap();
    eprintln!(
        "tall 6x3, widened {widened:?}: {:?} ({}: {})\n{}",
        end.outcome,
        end.reason,
        end.detail,
        plays_line(&e)
    );
    assert!(!e.reports().is_empty());
    for rep in e.reports() {
        if let Some(t) = &rep.trip {
            assert!(
                !(t.kind == TripKind::Envelope
                    && widened
                        .iter()
                        .any(|w| Some(w.as_str()) == t.channel.as_deref())),
                "play {}: {t:?}",
                rep.play_index
            );
        }
    }
}

/// In one tall 6x3 run with controls 0 to 2 widened and 3 to 5 judged
/// against their reachable reference: a kick on control 4, not widened,
/// trips the envelope at the band entered, the same band as when no
/// control is widened; a kick on control 1, widened, past its grown band
/// still trips it, against a band over the one entered.
#[test]
fn mimo_twr_a_control_not_widened_keeps_its_band_and_a_widened_one_still_aborts_past_its_grown_band(
) {
    let s = TwrStructure::Tall6x3;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let kick = 3.0 * s.full_level_g_rms() as f32;
    let kicked = |slot: usize, widen: &[usize]| {
        let st = Station::new(station(s)).with_fault(
            first_play(s, &cfg),
            FAULT_READ,
            Fault::Offset { slot, value: kick },
        );
        let (mut e, _) = tall_answered(&cfg, &st, widen);
        let rep = e.play().unwrap().clone();
        let t = rep.trip.clone().expect("the play tripped");
        eprintln!(
            "kick on {slot}, widened {widen:?}: {:?} on {:?} at {:?}, {:.4} against {:.4}",
            t.kind, t.channel, t.at_frame, t.value, t.bound
        );
        assert_eq!(t.kind, TripKind::Envelope);
        assert_eq!(t.channel.as_deref(), Some(slot.to_string().as_str()));
        assert!(t.value > t.bound);
        assert_eq!(e.end().unwrap().outcome, Outcome::Aborted);
        (e, rep.rung_db, t)
    };
    // Not widened: the band entered, whatever is widened elsewhere.
    let (_, _, mixed) = kicked(4, &[0, 1, 2]);
    let (_, _, none) = kicked(4, &[]);
    assert_eq!(mixed.bound, none.bound);
    // Widened: still aborts, against a band grown past the one entered.
    let (e, rung_db, t) = kicked(1, &[0, 1, 2]);
    let entered = entered_abort_band(&e, &cfg, 1, rung_db);
    assert!(t.bound > entered, "{} against {entered}", t.bound);
}

/// A watch that answers late during the IDENTIFICATION ends the run with an error
/// that says so. The error said only "the run ended: station", so a law check that
/// ended this way under a loaded host printed "the identification ended the run: the
/// station: the run ended: station" with the cause lost (sds-control lib test,
/// 2026-12-04); the run's end had the detail and the error did not.
#[test]
fn mimo_twr_a_late_watch_in_the_identification_names_itself_in_the_error() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let st = Station::new(station(s));
    let mut e = engine(s, cfg.clone(), builtin("matrix"));
    let firer = hertzforge_shock_host::BackendPulseFirer::new(
        st.clone(),
        table(s),
        StationClass::HertzforgeSim,
    )
    .unwrap();
    let path = BadWatch {
        inner: Box::new(hertzforge_mimo_twr::FirerShot::new(firer)),
        at: 1, // the identification's first fire
        fires: 0,
        how: Misbehave::Late,
    };
    e.arm_with(Box::new(path), &table(s)).unwrap();
    let err = e
        .identify()
        .expect_err("a late watch ends the identification");
    let text = err.to_string();
    assert_eq!(err.reason(), "station", "{text}");
    assert!(text.contains("Late"), "the error names the cause: {text}");
}
