//! Requests that wait behind a TWR play: the simulated engine, its play held until
//! the test has sent what it sends during it, so the order the run takes them in is
//! the test's, not the clock's. A freeze sent after a stop is never applied ahead of
//! it, a freeze's entry follows the play's own lines, and a freeze the engine fails
//! on ends the run without the play going on into a finished run.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::protocol::MethodError;
use sds_control::pulse::rails::Signals;
use sds_control::server::Service;
use sds_control::shock::record::{IdentRecord, StationFacts};
use sds_control::station::FixedScanner;
use sds_control::twr::engine::{
    ArmOutcome, ArmPlan, EngineContext, Identified, LevelMove, Played, Position, Proceeded,
    TwrEngine,
};
use sds_control::twr::sim::SimulatedEngine;
use sds_control::twr::view::{IdentFigures, MaskFigures, PlayRecords};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::{options, record_log, serve, Client};

const LONG: Duration = Duration::from_secs(30);
/// The line the held engine adds to the play's own lines as its play returns.
const PLAY_RETURNED: &str = "the held play returned";

/// What the test asks of the engine, and what the engine says back.
#[derive(Default)]
struct Gate {
    /// Hold the next play until `release`.
    hold: AtomicBool,
    /// A play is held.
    in_play: AtomicBool,
    release: AtomicBool,
    /// Panic on a freeze.
    fail_freeze: AtomicBool,
    /// While the play is held, lower a stop's signal once it is raised, and raise it
    /// again at the release: a request the service let through just before the stop
    /// was signalled then reaches the run behind the stop, as it can when the two
    /// cross. Without this the service refuses it as sent while stopping.
    cross_the_stop: AtomicBool,
    /// The stop's signal is lowered.
    stop_lowered: AtomicBool,
}

/// The simulated engine, its play held at the gate.
struct Held {
    inner: SimulatedEngine,
    signals: Signals,
    gate: Arc<Gate>,
    log: Vec<(&'static str, String)>,
}

impl TwrEngine for Held {
    fn arm(&mut self, plan: ArmPlan) -> Result<ArmOutcome, MethodError> {
        self.inner.arm(plan)
    }
    fn identify(&mut self) -> Result<Identified, MethodError> {
        self.inner.identify()
    }
    fn proceed(&mut self) -> Result<Proceeded, MethodError> {
        self.inner.proceed()
    }
    fn play(&mut self) -> Result<Played, MethodError> {
        if self.gate.hold.swap(false, Ordering::SeqCst) {
            self.gate.in_play.store(true, Ordering::SeqCst);
            let t0 = Instant::now();
            let cross = self.gate.cross_the_stop.load(Ordering::SeqCst);
            while !self.gate.release.load(Ordering::SeqCst) && t0.elapsed() < LONG {
                if cross && self.signals.cancelled() {
                    self.signals.cancel.store(false, Ordering::SeqCst);
                    self.gate.stop_lowered.store(true, Ordering::SeqCst);
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            if self.gate.stop_lowered.load(Ordering::SeqCst) {
                self.signals.raise(false);
            }
        }
        let r = self.inner.play();
        self.log.push(("note", PLAY_RETURNED.into()));
        r
    }
    fn begin_playback(&mut self) -> Result<(), MethodError> {
        self.inner.begin_playback()
    }
    fn set_level(&mut self, to: LevelMove) -> Result<f64, MethodError> {
        self.inner.set_level(to)
    }
    fn predicted_vpk_at(&self, level_db: f64) -> Option<f64> {
        self.inner.predicted_vpk_at(level_db)
    }
    fn freeze(&mut self, frozen: bool) {
        if self.gate.fail_freeze.load(Ordering::SeqCst) {
            panic!("a freeze the test made fail");
        }
        self.inner.freeze(frozen)
    }
    fn stop(&mut self) {
        self.inner.stop()
    }
    fn abort(&mut self, reason: &str) {
        self.inner.abort(reason)
    }
    fn position(&self) -> Position {
        self.inner.position()
    }
    fn identification(&self) -> Option<IdentFigures> {
        self.inner.identification()
    }
    fn mask(&self) -> Option<MaskFigures> {
        self.inner.mask()
    }
    fn level_target(&self) -> Option<PlayRecords> {
        self.inner.level_target()
    }
    fn misses(&self) -> u32 {
        self.inner.misses()
    }
    fn frames_clocked(&self) -> u64 {
        self.inner.frames_clocked()
    }
    fn take_log(&mut self) -> Vec<(&'static str, String)> {
        let mut l = self.inner.take_log();
        l.append(&mut self.log);
        l
    }
    fn release(&mut self) {
        self.inner.release()
    }
    fn take_station_facts(&mut self) -> Option<StationFacts> {
        self.inner.take_station_facts()
    }
    fn shots(&self) -> u64 {
        self.inner.shots()
    }
    fn ident_record(&self) -> Option<IdentRecord> {
        self.inner.ident_record()
    }
    fn lag(&self) -> Option<(f64, &'static str)> {
        self.inner.lag()
    }
    fn full_level_target(&self) -> Option<Vec<f64>> {
        self.inner.full_level_target()
    }
    fn take_law_calls(&mut self) -> Vec<hertzforge_twr::TwrCallRecord> {
        self.inner.take_law_calls()
    }
}

fn service(gate: &Arc<Gate>) -> Arc<Service> {
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        1.0,
        LONG,
        Duration::from_secs(5),
    );
    let gate = gate.clone();
    o.twr_engine = Some(Arc::new(move |ctx: &EngineContext| {
        Box::new(Held {
            inner: SimulatedEngine::new(ctx.clone()),
            signals: ctx.signals.clone(),
            gate: gate.clone(),
            log: Vec::new(),
        }) as Box<dyn TwrEngine>
    }));
    Service::with_options(o)
}

fn row(index: u32, role: &str, description: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": description,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": if units == "V" { 1000 } else { 100 },
        "range_max": if units == "V" { 10 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// A 200 Hz triangle, 2048 samples at 12800 Hz, starting at rest: a time column.
fn reference_csv() -> String {
    let mut s = String::from("time_s,accel_g\n");
    for i in 0..2048 {
        let k = ((i + 16) % 64) as f64;
        let v = 0.25 * (1.0 - (k - 32.0).abs() / 16.0);
        s.push_str(&format!("{},{v}\n", i as f64 / 12_800.0));
    }
    s
}

async fn wait_twr(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let i = c
        .wait_for(what, LONG, |e| e.topic() == "twr.state" && pred(e.data()))
        .await;
    c.events[i].data().clone()
}

/// A manual run waiting between plays, then one correction play asked for and held
/// at the gate.
async fn into_a_held_play(gate: &Gate, c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control", "Control"), row(2, "drive", "Shaker")]}),
    )
    .await;
    let sha = c
        .ok("twr.reference.import", json!({"text": reference_csv()}))
        .await["reference"]["sha256"]
        .clone();
    let cfg = json!({
        "title": "Queued TWR",
        "reference": {"sha256": sha},
        "identification": {"duration_s": 0.4, "review": false},
        "schedule": {"mode": "manual", "levels_db": [-12, -6, 0], "max_iterations": 4},
        "run": {"schedule": "loop", "count": 2},
        "limits": {"drive_vpk_ceiling": 0.5}
    });
    c.ok("twr.configure", json!({"config": cfg})).await;
    c.ok("twr.start", json!({})).await;
    wait_twr(c, "waiting", |d| {
        d["state"] == "running" && d["phase"] == "waiting"
    })
    .await;
    gate.hold.store(true, Ordering::SeqCst);
    c.ok("twr.iterate", json!({})).await;
    let t0 = Instant::now();
    while !gate.in_play.load(Ordering::SeqCst) {
        assert!(t0.elapsed() < LONG, "the play was never held");
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
}

/// A freeze that reaches the run behind a stop, both while a play runs, is not
/// applied ahead of the stop: the run ends on the stop and the freeze finds it
/// finished.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_freeze_sent_behind_a_stop_is_not_applied_ahead_of_it() {
    let gate = Arc::new(Gate::default());
    let addr = serve(service(&gate)).await;
    let mut c = Client::connect(addr).await;
    gate.cross_the_stop.store(true, Ordering::SeqCst);
    into_a_held_play(&gate, &mut c).await;
    // The stop is answered once the run has taken it: from its own connection.
    let mut obs = Client::connect(addr).await;
    let stop = tokio::spawn(async move { obs.ok("twr.stop", json!({})).await });
    let t0 = Instant::now();
    while !gate.stop_lowered.load(Ordering::SeqCst) {
        assert!(t0.elapsed() < LONG, "the stop was never signalled");
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
    c.ok("twr.freeze", json!({"frozen": true})).await;
    gate.release.store(true, Ordering::SeqCst);
    stop.await.unwrap();
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
    let log = record_log(&end).await;
    assert!(
        !log.iter().any(|e| e["data"]["action"] == "freeze"),
        "the freeze sent after the stop was applied: {log:?}"
    );
}

/// A freeze sent during a play is logged after the play's own lines.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_freeze_sent_during_a_play_follows_the_plays_own_lines() {
    let gate = Arc::new(Gate::default());
    let addr = serve(service(&gate)).await;
    let mut c = Client::connect(addr).await;
    into_a_held_play(&gate, &mut c).await;
    c.ok("twr.freeze", json!({"frozen": true})).await;
    gate.release.store(true, Ordering::SeqCst);
    wait_twr(&mut c, "the play done", |d| {
        d["plays"]["done"] == 1 && d["phase"] == "waiting"
    })
    .await;
    c.ok("twr.stop", json!({})).await;
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    let log = record_log(&end).await;
    let at = |pred: &dyn Fn(&Value) -> bool| {
        log.iter()
            .position(pred)
            .unwrap_or_else(|| panic!("not in the log: {log:?}"))
    };
    let returned = at(&|e| e["text"] == PLAY_RETURNED);
    let frozen = at(&|e| e["data"]["action"] == "freeze");
    assert!(
        returned < frozen,
        "the freeze came before the play's lines: {log:?}"
    );
    assert_eq!(log[frozen]["data"]["by"], "Shell (controller)");
}

/// A freeze the engine fails on ends the run on the fault, and the play does not go
/// on into the finished run: it stays finished.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_freeze_that_faults_ends_the_run_and_the_play_goes_no_further() {
    let gate = Arc::new(Gate::default());
    let addr = serve(service(&gate)).await;
    let mut c = Client::connect(addr).await;
    into_a_held_play(&gate, &mut c).await;
    gate.fail_freeze.store(true, Ordering::SeqCst);
    c.ok("twr.freeze", json!({"frozen": true})).await;
    gate.release.store(true, Ordering::SeqCst);
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "fault", "{end}");
    // Nothing after the end: the run is not taken back to running.
    c.pump(Duration::from_millis(500)).await;
    let states: Vec<&Value> = c
        .events
        .iter()
        .filter(|e| e.topic() == "twr.state")
        .map(|e| e.data())
        .collect();
    let finished = states
        .iter()
        .position(|d| d["state"] == "finished")
        .unwrap();
    assert!(
        states[finished..].iter().all(|d| d["state"] == "finished"),
        "the run went on after its end: {:?}",
        &states[finished..]
    );
    let now = c.ok("twr.state", json!({})).await;
    assert_eq!(now["state"], "finished", "{now}");
    assert_eq!(now["plays"]["done"], 0, "{now}");
    let log = record_log(&end).await;
    assert!(
        !log.iter().any(|e| e["data"]["action"] == "freeze"),
        "a freeze the engine failed on was logged as made: {log:?}"
    );
    // Nor is the play judged into the log once the run has ended.
    let live = c.ok("twr.log", json!({})).await;
    let played: Vec<&Value> = live["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["kind"] == "play")
        .collect();
    assert!(
        played.is_empty(),
        "the play went on after the end: {played:?}"
    );
}
