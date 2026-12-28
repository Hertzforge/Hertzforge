//! MIMO Random through the protocol on the controller's own run service (the wire
//! adapter, `src/mimo/adapter.rs`), on the simulator's cross-coupled 4 by 4 modal
//! plant, over a real loopback WebSocket: a whole run from setup to full level and a
//! ramped stop, an abort on the ladder, a lost controller ending in the safe stop, a
//! law fault ending in a controlled stop, setups refused before anything runs, and a
//! start while the station is built (a slow NI build): stopped, withdrawn, and
//! answering the screens meanwhile. Each test asserts the states and events the
//! shell sees.

mod support;

use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_law_host::{LawIdentity, Param};
use hertzforge_random_laws::{ChoiceError, LawBudgets, MimoLawFactory};
use hertzforge_sdm::law::{
    LawError, MimoControlLaw, MimoInput, MimoLoopInputs, MimoLoopOutputs, MimoSetup, MimoShape,
};
use hertzforge_sdm::{HermitianStack, C64};
use hertzforge_station::StationBuildError;
use sds_control::mimo::adapter::{self, AdapterOptions};
use sds_control::server::{Service, ServiceOptions};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{assert_requested_end, logged, options, record_log, serve, Client};

const LONG: Duration = Duration::from_secs(600);
const FS: f64 = 4096.0;
const NPTS: usize = 2048;
const BAND: (f64, f64) = (160.0, 1500.0);

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

/// The service with the real MIMO driver, the simulator at `speed` simulated
/// seconds per wall second (0: unpaced).
fn real_options(speed: f64, timeout: Duration, heartbeat: Duration) -> ServiceOptions {
    let mut o = options(no_driver(), speed, timeout, heartbeat);
    o.mimo_driver = None;
    o
}

fn row(index: u32, role: &str, description: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": description,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": if units == "V" { 1000 } else { 100 },
        "range_max": if units == "V" { 10 } else { 5000 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// Controls 1 to 4, drives 5 to 8: the size of the simulator's 4 by 4 plant.
fn four_by_four() -> Value {
    let mut rows: Vec<Value> = (1..=4)
        .map(|i| row(i, "control", &format!("Control {i}")))
        .collect();
    rows.extend((5..=8).map(|k| row(k, "drive", &format!("Shaker {}", k - 4))));
    Value::from(rows)
}

/// A deterministic generator for the drive's mixing matrix.
struct Rng(u64);

impl Rng {
    fn sym(&mut self) -> f64 {
        self.0 = self
            .0
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        2.0 * ((self.0 >> 11) as f64 / (1u64 << 53) as f64) - 1.0
    }
}

/// A reference the plant can reach: `H X H^H` with the plant's exact FRF and a
/// partially coherent drive of `vrms` per drive, packed on the grid's band lines.
fn reachable_reference(vrms: f64) -> Value {
    let plant = StandardPlant::Modal4x4.build();
    let df = FS / NPTS as f64;
    let lines = NPTS / 2 + 1;
    let h = plant.model.analytic_frf(lines, df, FS);
    let (lo, hi) = (
        (BAND.0 / df).round() as usize,
        (BAND.1 / df).round() as usize + 1,
    );
    let bw = (hi - lo) as f64 * df;
    let n = 4;
    let mut rng = Rng(0xD21E ^ 0x9E37_79B9_7F4A_7C15);
    let a: Vec<C64> = (0..n * n).map(|_| C64::new(rng.sym(), rng.sym())).collect();
    let psd = vrms * vrms / bw;
    let x = |i: usize, j: usize| {
        let mut s = C64::new(0.0, 0.0);
        for k in 0..n {
            s += a[i * n + k] * a[j * n + k].conj();
        }
        let mut v = s * (0.4 / n as f64);
        if i == j {
            v += C64::new(0.6, 0.0);
        }
        v * psd
    };
    let (mut freqs, mut re, mut im) = (Vec::new(), Vec::new(), Vec::new());
    for line in lo..hi {
        freqs.push(line as f64 * df);
        for r in 0..n {
            for c in r..n {
                let mut acc = C64::new(0.0, 0.0);
                for p in 0..n {
                    for q in 0..n {
                        acc += h.get(line, r, p) * x(p, q) * h.get(line, c, q).conj();
                    }
                }
                re.push(acc.re);
                im.push(if r == c { 0.0 } else { acc.im });
            }
        }
    }
    assert_eq!(re.len(), freqs.len() * HermitianStack::packed_len(n));
    json!({"kind": "inline", "freqs_hz": freqs, "n": n, "re": re, "im": im})
}

fn setup(levels: Value, full_level_s: f64, review: bool) -> Value {
    let mut s = json!({
        "title": "Four-Axis Random",
        "channels": {
            "controls": (1..=4).map(|c| json!({"channel": c, "alarm_db": [3, 3], "abort_db": [6, 6]})).collect::<Vec<_>>(),
            "drives": (5..=8).map(|d| json!({"channel": d, "ceiling_vrms": 5, "abort_vrms": null})).collect::<Vec<_>>(),
        },
        "space": {"kind": "physical"},
        "reference": reachable_reference(0.5),
        "law": {"id": "pinv_closed", "params": {}},
        "estimation": {"fs_hz": FS, "n_pts": NPTS, "frames_per_loop": 16, "window": "hann",
                        "overlap": 0.5, "memory_loops": 4},
        "identification": {"level_db": -20, "frames": 64, "noise_frames": 16,
                           "coherence_floor": 0.5, "condition_limit": 1000, "review": review},
        "control": {"frf": "hold", "level_ramp_s": 0, "shutdown_ramp_s": 2, "max_loops_out": 5},
        "schedule": {"mode": "auto", "levels": levels, "full_level_s": full_level_s},
        "backend": {"kind": "sim"},
    });
    // A debug build of the linear algebra is many times slower than release; the
    // law's time budget is the design's in release and the whole loop in a debug
    // test run, as the service's own convergence tests have it (a 12 by 6 seed on
    // a loaded CI runner overran a quarter of the loop). A test of the budget sets
    // its own after this.
    if cfg!(debug_assertions) {
        s["control"]["law_budget"] = json!(1.0);
    }
    s
}

async fn controller(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": four_by_four()}),
    )
    .await;
}

async fn wait_mimo(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let i = c
        .wait_for(what, LONG, |e| {
            e.topic() == "mimo_random.status" && pred(e.data())
        })
        .await;
    c.events[i].data().clone()
}

fn phases(c: &Client) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for e in c.of_topic("mimo_random.status") {
        let p = e.data()["phase"].as_str().unwrap_or("").to_owned();
        if out.last() != Some(&p) {
            out.push(p);
        }
    }
    out
}

fn assert_every_status_valid(schema: &Schema, c: &Client) {
    for e in c.of_topic("mimo_random.status") {
        schema.assert_valid(&e.msg, None);
        schema.assert_valid(e.data(), Some("mimoStatus"));
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_real_run_goes_from_setup_to_full_level_and_a_ramped_stop() {
    let schema = Schema::load();
    // Paced, so the two-second stop ramp is seen on the wire as it happens.
    let svc = Service::with_options(real_options(
        8.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    let set = c
        .ok(
            "mimo_random.setup",
            json!({"setup": setup(json!([{"db": -6, "dwell_s": 0}, {"db": 0}]), 600.0, true)}),
        )
        .await;
    schema.assert_valid(&set, Some("mimoSetupResult"));
    assert_eq!(set["validation"]["ok"], true);
    let started = c.ok("mimo_random.start", json!({})).await;
    schema.assert_valid(&started, Some("mimoStatus"));
    assert_eq!(started["state"], "running");

    // Identification, the gates and the prediction, then the review hold.
    let review = wait_mimo(&mut obs, "the review hold", |d| {
        d["phase"] == "awaiting_review"
    })
    .await;
    assert_eq!(review["state"], "review");
    assert_eq!(review["gates"]["passed"], true, "{review}");
    assert!(review["gates"]["coherence_min"].as_f64().unwrap() > 0.9);
    let pred = &review["prediction"];
    assert_eq!(pred["iteration"], 1);
    assert_eq!(pred["drives_pass"], true);
    assert_eq!(pred["drive_rms_v"].as_array().unwrap().len(), 4);
    // The prediction iterates on the controller's law, and the parameters can change.
    let p = c.ok("mimo_random.iterate_prediction", json!({})).await;
    assert_eq!(p["prediction"]["iteration"], 2);
    let p = c
        .ok(
            "mimo_random.iterate_prediction",
            json!({"law": {"id": "pinv_closed", "params": {"convergence": 0.5}}}),
        )
        .await;
    assert_eq!(p["prediction"]["iteration"], 1, "a changed law starts over");

    // A display subscription is answered from the run's own measurements.
    let sub = obs
        .ok(
            "mimo_random.subscribe",
            json!({"rate_hz": 5, "plots": [
                {"id": "p0", "quantity": "psd", "index": 0, "points": 256},
                {"id": "ce", "quantity": "coh_error", "rows": "all", "points": 256},
                {"id": "fr", "quantity": "frf", "pair": [1, 2], "points": 256}
            ]}),
        )
        .await;
    assert_eq!(sub["plots"].as_array().unwrap().len(), 3);

    let engaged = c.ok("mimo_random.proceed", json!({})).await;
    assert_eq!(engaged["state"], "running");
    let full = wait_mimo(&mut obs, "full level", |d| d["phase"] == "full_level").await;
    assert_eq!(full["control_error_db"].as_array().unwrap().len(), 4);
    assert_eq!(full["drive_rms_v"].as_array().unwrap().len(), 4);
    assert_eq!(full["caps"].as_array().unwrap().len(), 4);
    // A loop or two at full level, then the observer stops it.
    let at = full["loop"].as_u64().unwrap();
    wait_mimo(&mut obs, "a loop at full level", |d| {
        d["loop"].as_u64().unwrap_or(0) >= at + 2
    })
    .await;
    let i = obs
        .wait_for("a data frame", LONG, |e| {
            e.topic() == "mimo_random.data"
                && e.data()["plots"]
                    .as_array()
                    .is_some_and(|p| p.iter().all(|p| !p["views"].as_array().unwrap().is_empty()))
        })
        .await;
    schema.assert_valid(&obs.events[i].msg, None);
    let stopping = obs.ok("mimo_random.stop", json!({})).await;
    assert!(
        matches!(stopping["state"].as_str(), Some("stopping" | "finished")),
        "{stopping}"
    );
    let done = wait_mimo(&mut obs, "the end", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "operator_stop", "{done}");
    assert_eq!(done["phase"], "stopped");
    // The finished run shows the last loop at level, not the stop ramp's last frame: its
    // drives read what they ran at full level (HMI pass, 2026-12-14).
    let at_level: Vec<f64> = obs
        .of_topic("mimo_random.status")
        .into_iter()
        .rfind(|e| e.data()["phase"] == "full_level")
        .map(|e| {
            e.data()["drive_rms_v"]
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_f64().unwrap())
                .collect()
        })
        .expect("a status at full level");
    let ended: Vec<f64> = done["drive_rms_v"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_f64().unwrap())
        .collect();
    assert_eq!(
        ended, at_level,
        "the end shows the last loop at level: {done}"
    );
    // No text words the sender of the stop or the abort as the operator.
    let log = record_log(&done).await;
    support::names_no_operator(&support::texts_of(&log, &done));
    // The new predictions and the proceed name the seat holder that asked.
    support::assert_sent_by(
        &log,
        &[("action", "iterate_prediction"), ("action", "proceed")],
        "Shell (controller)",
    );
    let i = obs
        .wait_for("the report", LONG, |e| e.topic() == "mimo_random.report")
        .await;
    let report = obs.events[i].data()["report"].clone();
    schema.assert_valid(&report, Some("mimoReport"));
    assert_eq!(report["controls"].as_array().unwrap().len(), 4);
    for ctl in report["controls"].as_array().unwrap() {
        let e = ctl["error_db"].as_f64().unwrap();
        assert!(e.abs() < 3.0, "final error {e} dB: {report}");
    }
    let seen = phases(&obs);
    for want in [
        "sysid_noise",
        "awaiting_review",
        "engaged",
        "full_level",
        "ramping_down",
        "stopped",
    ] {
        assert!(seen.iter().any(|p| p == want), "{want} not in {seen:?}");
    }
    assert_every_status_valid(&schema, &obs);
    let e = c.refused("mimo_random.start", json!({})).await;
    assert_eq!(e["reason"], "run_finished");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_abort_on_the_ladder_takes_the_drive_down_at_once() {
    let schema = Schema::load();
    let svc = Service::with_options(real_options(
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -12, "dwell_s": 600}, {"db": -6, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    c.ok("mimo_random.start", json!({})).await;
    let on = wait_mimo(&mut c, "the first rung", |d| {
        d["phase"] == "engaged" && d["loop"].as_u64().unwrap_or(0) >= 1
    })
    .await;
    assert!(on["level_db"].as_f64().unwrap() < -11.0, "{on}");
    let a = c.ok("mimo_random.abort", json!({})).await;
    schema.assert_valid(&a, Some("mimoStatus"));
    let done = wait_mimo(&mut c, "the abort", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "operator_abort", "{done}");
    assert_eq!(done["phase"], "aborted");
    assert!(done["end"]["level_db"].as_f64().unwrap() < -11.0, "{done}");
    let seen = phases(&c);
    assert!(!seen.iter().any(|p| p == "full_level"), "{seen:?}");
    assert!(
        !seen.iter().any(|p| p == "awaiting_review"),
        "no hold: {seen:?}"
    );
    assert_every_status_valid(&schema, &c);
}

/// A run aborted on its first judged loop still shows that loop: what it was aborted for is
/// what a person wants to see.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_aborted_by_its_envelope_keeps_the_loop_it_was_aborted_on() {
    let svc = Service::with_options(real_options(
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut s = setup(
        json!([{"db": -12, "dwell_s": 600}, {"db": 0}]),
        600.0,
        false,
    );
    for ch in s["channels"]["controls"].as_array_mut().unwrap() {
        ch["alarm_db"] = json!([0.01, 0.01]);
        ch["abort_db"] = json!([0.02, 0.02]);
    }
    c.ok("mimo_random.setup", json!({"setup": s})).await;
    c.ok("mimo_random.start", json!({})).await;
    let done = wait_mimo(&mut c, "the abort", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "aborted", "{done}");
    let errors = done["control_error_db"].as_array().unwrap();
    assert_eq!(errors.len(), 4, "{done}");
    assert!(
        errors.iter().any(|e| e.as_f64().unwrap() > 0.0),
        "the loop it was aborted on: {done}"
    );
}

/// The time a run waited at its review is not caught up: the simulator goes on at its
/// speed, or the first level would be over in an instant.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_does_not_catch_up_the_time_it_held() {
    const SPEED: f64 = 2.0;
    let hold = Duration::from_secs(3);
    let addr = serve(Service::with_options(real_options(
        SPEED,
        Duration::from_secs(600),
        Duration::from_secs(5),
    )))
    .await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let setup = setup(json!([{"db": 0}]), 600.0, true);
    c.ok("mimo_random.setup", json!({"setup": setup})).await;
    c.ok("mimo_random.start", json!({})).await;
    wait_mimo(&mut c, "the review", |d| d["phase"] == "awaiting_review").await;
    tokio::time::sleep(hold).await;
    let since = Instant::now();
    c.ok("mimo_random.proceed", json!({})).await;
    c.pump(Duration::from_secs(2)).await;
    let s = c.ok("mimo_random.status", json!({})).await;
    let most = since.elapsed().as_secs_f64() * SPEED;
    let loop_s = s["grid"]["loop_s"].as_f64().unwrap();
    let went = s["loop"].as_f64().unwrap_or(0.0) * loop_s;
    assert!(
        went <= most + loop_s,
        "{went} simulated seconds after the review, of {most:.1} at {SPEED} times real time"
    );
    // It did go on.
    wait_mimo(&mut c, "a loop", |d| d["loop"].as_u64().unwrap_or(0) >= 1).await;
    c.ok("mimo_random.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_lost_controller_during_a_run_ends_in_the_safe_stop() {
    // The service's own heartbeat. The controller here is lost by its socket closing,
    // which the service sees at once; a short heartbeat would only let the service drop
    // it earlier, on a host that stalls for three of them before the loop drives.
    let svc = Service::with_options(real_options(
        8.0,
        Duration::from_millis(1500),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    {
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        c.ok(
            "mimo_random.setup",
            json!({"setup": setup(json!([{"db": -6, "dwell_s": 600}, {"db": 0}]), 600.0, false)}),
        )
        .await;
        c.ok("mimo_random.start", json!({})).await;
        wait_mimo(&mut c, "the loop", |d| d["phase"] == "engaged").await;
        // Gone without a goodbye while the loop drives.
        drop(c);
    }
    // An observer watches (connected now: an idle connection would itself time out).
    let mut obs = Client::connect(addr).await;
    let done = wait_mimo(&mut obs, "the safe stop", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "safe_stop", "{done}");
    assert_eq!(done["phase"], "stopped");
    let seen = phases(&obs);
    assert!(seen.iter().any(|p| p == "ramping_down"), "{seen:?}");
}

/// The default law for the seed, then an error on every iteration.
struct Failing(Box<dyn MimoControlLaw + Send>);

impl MimoControlLaw for Failing {
    fn needs(&self) -> &[MimoInput] {
        self.0.needs()
    }
    fn shapes(&self) -> &[MimoShape] {
        self.0.shapes()
    }
    fn seed(&mut self, i: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.0.seed(i)
    }
    fn iterate(&mut self, _: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        Err(LawError("no drive this loop".into()))
    }
}

struct FailingFactory(Arc<dyn MimoLawFactory>);

impl MimoLawFactory for FailingFactory {
    fn identity(&self) -> LawIdentity {
        self.0.identity()
    }
    fn params(&self) -> &[Param] {
        self.0.params()
    }
    fn build(
        &self,
        s: &MimoSetup,
        b: LawBudgets,
    ) -> Result<Box<dyn MimoControlLaw + Send>, ChoiceError> {
        Ok(Box::new(Failing(self.0.build(s, b)?)))
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_law_fault_ends_the_run_in_a_controlled_stop() {
    let schema = Schema::load();
    let mut o = options(
        no_driver(),
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    );
    let inner = hertzforge_mimo_random::law::builtin_factory(
        &hertzforge_random_laws::default_mimo_choice(),
        4,
    )
    .unwrap();
    let mut a = AdapterOptions::local(&o.data_root, o.scanner.clone());
    a.capture_root = o.capture_root.clone();
    // Paced: status goes to a client ten times a second, and an unpaced run that faults in
    // its first three loops can stop before this client hears that it engaged.
    a.sim_speed = 4.0;
    a.law_factory = Some(Arc::new(FailingFactory(inner)));
    o.mimo_driver = Some(adapter::factory(a));
    let svc = Service::with_options(o);
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(json!([{"db": -6, "dwell_s": 600}, {"db": 0}]), 600.0, false)}),
    )
    .await;
    c.ok("mimo_random.start", json!({})).await;
    let done = wait_mimo(&mut c, "the law fault", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "law_fault", "{done}");
    assert_eq!(done["phase"], "stopped");
    assert_eq!(done["end"]["trip"]["kind"], "law_fault");
    assert_eq!(done["end"]["trip"]["reason"], "error");
    assert_eq!(done["end"]["trip"]["consecutive"], 3);
    let seen = phases(&c);
    assert!(seen.iter().any(|p| p == "engaged"), "{seen:?}");
    assert_every_status_valid(&schema, &c);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_setup_with_a_changed_reference_file_or_a_rank_deficient_transform_is_refused() {
    let schema = Schema::load();
    let svc = Service::with_options(real_options(
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let reasons = |e: &Value| -> Vec<(String, String)> {
        e["detail"]["errors"]
            .as_array()
            .unwrap()
            .iter()
            .map(|i| {
                (
                    i["reason"].as_str().unwrap().to_owned(),
                    i["message"].as_str().unwrap().to_owned(),
                )
            })
            .collect()
    };
    // A reference file whose bytes are not the ones the setup names.
    let dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../testdata/mimo_reference/three_channel");
    let mut s = setup(json!([{"db": 0}]), 10.0, true);
    s["reference"] = json!({"kind": "file", "path": dir.display().to_string(),
                            "sha256": "0".repeat(64)});
    let e = c.refused("mimo_random.setup", json!({"setup": s})).await;
    assert_eq!(e["reason"], "setup_invalid");
    schema.assert_valid(&e["detail"], Some("mimoValidation"));
    let r = reasons(&e);
    assert!(
        r.iter().any(|(k, m)| k == "reference_file_unread"
            && m.contains("SHA-256")
            && m.contains("choose it again")),
        "{r:?}"
    );
    // The right bytes, but a reference for three controls on another grid.
    let bytes = std::fs::read(dir.join("reference.bin")).unwrap();
    let hash = hertzforge_reference::native::content_hash(&bytes);
    s["reference"]["sha256"] = json!(hash.trim_start_matches("sha256:"));
    let e = c.refused("mimo_random.setup", json!({"setup": s})).await;
    let r = reasons(&e);
    assert!(
        r.iter()
            .any(|(k, m)| k == "reference_file_unread" && m.contains("grid")),
        "{r:?}"
    );
    // A virtual control space whose response transformation has rank 1 of 2.
    let mut s = setup(json!([{"db": 0}]), 10.0, true);
    s["space"] = json!({"kind": "virtual", "dofs": ["X", "Y"],
        "response_transform": {"rows": 2, "cols": 4, "values": [1, 1, 0, 0, 2, 2, 0, 0]}});
    let f: Vec<f64> = (80..=88).map(|k| k as f64 * 2.0).collect();
    let per = 3;
    let re: Vec<f64> = [1e-3, 0.0, 1e-3].repeat(f.len());
    s["reference"] = json!({"kind": "inline", "freqs_hz": f, "n": 2,
        "re": re, "im": vec![0.0; f.len() * per]});
    let e = c.refused("mimo_random.setup", json!({"setup": s})).await;
    assert_eq!(e["reason"], "setup_invalid");
    let r = reasons(&e);
    assert!(
        r.iter().any(|(k, _)| k == "transform_rank_deficient"),
        "{r:?}"
    );
    // Nothing was replaced, and nothing runs.
    assert_eq!(
        c.ok("mimo_random.status", json!({})).await["state"],
        "unconfigured"
    );
}

/// `reachable_reference` written as a reference folder on the lines a reference is
/// built on, 0 Hz to the analysis bandwidth `FS / 2.56`: what the service writes for a
/// reference too large to send inline. Answers the SHA-256 of the file, in hex.
fn reference_folder(dir: &std::path::Path) -> String {
    let inline = reachable_reference(0.5);
    let list = |key: &str| -> Vec<f64> {
        inline[key]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_f64().unwrap())
            .collect()
    };
    let (freqs, re, im) = (list("freqs_hz"), list("re"), list("im"));
    let df = FS / NPTS as f64;
    let lines = ((FS / 2.56) / df + 1e-9).floor() as usize + 1;
    assert!(lines < NPTS / 2 + 1, "the file stops below the run's grid");
    let n = 4;
    let per = HermitianStack::packed_len(n);
    let line_of = |f: f64| (f / df).round() as usize;
    let mut data = vec![C64::new(0.0, 0.0); lines * per];
    for (k, f) in freqs.iter().enumerate() {
        for p in 0..per {
            data[line_of(*f) * per + p] = C64::new(re[k * per + p], im[k * per + p]);
        }
    }
    let (r, _) = hertzforge_reference::Reference::from_parts(
        hertzforge_reference::ReferenceParts {
            sdm: HermitianStack::from_packed(lines, n, data).unwrap(),
            df_hz: df,
            band: (line_of(freqs[0]), line_of(freqs[freqs.len() - 1]) + 1),
            labels: (1..=n).map(|k| format!("Control {k}")).collect(),
            unit: "g".into(),
            tolerances: hertzforge_sdm::law::Tolerances::none(lines, n),
            response_transformation: None,
            drive_transformation: None,
            provenance: hertzforge_reference::Provenance::new(
                hertzforge_reference::Method::Breakpoints,
                "the wire test's reachable reference",
            ),
        },
        None,
    )
    .unwrap();
    hertzforge_reference::native::write(&r, dir).unwrap();
    let bytes = std::fs::read(dir.join("reference.bin")).unwrap();
    hertzforge_reference::native::content_hash(&bytes)
        .trim_start_matches("sha256:")
        .to_owned()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_takes_a_reference_file_that_stops_at_the_analysis_bandwidth() {
    let svc = Service::with_options(real_options(
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let dir = std::env::temp_dir().join(format!("sds-mimo-short-reference-{}", std::process::id()));
    let sha256 = reference_folder(&dir);
    let mut s = setup(json!([{"db": 0}]), 600.0, false);
    s["reference"] = json!({"kind": "file", "path": dir.display().to_string(), "sha256": sha256});
    let set = c.ok("mimo_random.setup", json!({"setup": s})).await;
    assert_eq!(set["validation"]["ok"], true, "{set}");
    // The run controls to it: full level is reached with every control's error stated.
    c.ok("mimo_random.start", json!({})).await;
    let full = wait_mimo(&mut c, "full level", |d| d["phase"] == "full_level").await;
    assert_eq!(full["control_error_db"].as_array().unwrap().len(), 4);
    c.ok("mimo_random.stop", json!({})).await;
    let done = wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "operator_stop", "{done}");
    std::fs::remove_dir_all(&dir).ok();
}

/// A stop or an abort that somebody asks for is no fault of the station, in the identification
/// and on the way up.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_requested_end_is_logged_as_one_and_not_as_a_trip() {
    for (phase, verb) in [("sysid", "stop"), ("sysid", "abort"), ("engaged", "abort")] {
        // Paced: an unpaced run can be over before this client hears of its identification.
        let o = real_options(20.0, Duration::from_secs(600), Duration::from_secs(5));
        let addr = serve(Service::with_options(o)).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let s = setup(json!([{"db": -6, "dwell_s": 600}, {"db": 0}]), 600.0, false);
        c.ok("mimo_random.setup", json!({"setup": s})).await;
        c.ok("mimo_random.start", json!({})).await;
        wait_mimo(&mut c, phase, |d| d["phase"] == phase).await;
        c.ok(&format!("mimo_random.{verb}"), json!({})).await;
        let end = wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(end["end"]["outcome"], format!("operator_{verb}"), "{end}");
        assert_requested_end(&record_log(&end).await, verb);
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_identification_set_is_saved_loaded_into_a_later_run_and_refused_on_another_setup() {
    let schema = Schema::load();
    let o = real_options(0.0, Duration::from_secs(600), Duration::from_secs(5));
    let keep = o.data_root.join("identification").join("four_axis");
    let svc = Service::with_options(o);
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let s = setup(json!([{"db": -6, "dwell_s": 0}, {"db": 0}]), 600.0, true);
    c.ok("mimo_random.setup", json!({"setup": s})).await;
    // Nothing measured yet: nothing to save.
    let path = keep.display().to_string();
    let e = c
        .refused("mimo_random.identification.save", json!({"path": path}))
        .await;
    assert_eq!(e["reason"], "wrong_state");
    c.ok("mimo_random.start", json!({})).await;
    wait_mimo(&mut c, "the review hold", |d| {
        d["phase"] == "awaiting_review"
    })
    .await;
    let saved = c
        .ok("mimo_random.identification.save", json!({"path": path}))
        .await;
    schema.assert_valid(&saved, Some("mimoIdentificationResult"));
    assert!(saved["identification"]["frames"].as_u64().unwrap() >= 64);
    c.ok("mimo_random.stop", json!({})).await;
    let end = wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
    // The end names the seat holder that sent the stop.
    let log = record_log(&end).await;
    let last = logged(&log, "outcome", "operator_stop");
    assert_eq!(last["data"]["by"], "Shell (controller)", "{last}");

    // The same setup again: the set loads, and the start goes straight to the gates.
    c.ok("mimo_random.setup", json!({"setup": s})).await;
    let loaded = c
        .ok("mimo_random.identification.load", json!({"path": path}))
        .await;
    schema.assert_valid(&loaded, Some("mimoIdentificationResult"));
    assert_eq!(
        loaded["identification"]["setup_hash"],
        saved["identification"]["setup_hash"]
    );
    let n_before = c.of_topic("mimo_random.status").len();
    let started = c.ok("mimo_random.start", json!({})).await;
    assert_eq!(started["phase"], "awaiting_review", "{started}");
    assert_eq!(started["gates"]["passed"], true);
    let later: Vec<String> = c.of_topic("mimo_random.status")[n_before..]
        .iter()
        .map(|e| e.data()["phase"].as_str().unwrap_or("").to_owned())
        .collect();
    assert!(
        !later.iter().any(|p| p == "sysid" || p == "sysid_noise"),
        "identification ran again: {later:?}"
    );
    c.ok("mimo_random.abort", json!({})).await;
    wait_mimo(&mut c, "the abort", |d| {
        d["state"] == "finished" && d["end"]["outcome"] == "operator_abort"
    })
    .await;

    // Another setup: control 1's sensitivity changed in the table.
    let mut rows = four_by_four();
    rows[0]["sensitivity_mv_per_eu"] = json!(98.5);
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    c.ok("mimo_random.setup", json!({"setup": s})).await;
    let e = c
        .refused("mimo_random.identification.load", json!({"path": path}))
        .await;
    assert_eq!(e["reason"], "identification_mismatch", "{e}");
    assert!(
        e["message"]
            .as_str()
            .unwrap()
            .contains("Run the identification again"),
        "{e}"
    );
    schema.assert_valid(&json!({"type": "response", "id": 1, "error": e}), None);
    // A folder with no set is a bad path, said so.
    let e = c
        .refused(
            "mimo_random.identification.load",
            json!({"path": keep.join("missing").display().to_string()}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params");
}

/// On the simulator, a table that is not one of the sizes it plays is said by the
/// setup's check, naming the sizes, before anything is armed; a table of a size it
/// plays checks clean of it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_a_table_the_simulator_cannot_play_is_said_by_the_setup_check() {
    let svc = Service::with_options(real_options(
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sizes = |v: &Value| -> Vec<String> {
        v["validation"]["errors"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|i| i["reason"] == "plant_unknown")
            .map(|i| i["message"].as_str().unwrap().to_owned())
            .collect()
    };
    let four = c
        .ok(
            "mimo_random.setup",
            json!({"setup": setup(json!([{"db": 0}]), 10.0, true), "dry_run": true}),
        )
        .await;
    assert!(sizes(&four).is_empty(), "{four}");
    // Two controls and two drives: no standard plant has that size.
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control", "Control 1"),
                                              row(2, "control", "Control 2"),
                                              row(5, "drive", "Shaker 1"),
                                              row(6, "drive", "Shaker 2")]}),
    )
    .await;
    let mut s = setup(json!([{"db": 0}]), 10.0, true);
    s["channels"]["controls"] = json!([{"channel": 1, "alarm_db": [3, 3], "abort_db": [6, 6]},
                                       {"channel": 2, "alarm_db": [3, 3], "abort_db": [6, 6]}]);
    s["channels"]["drives"] = json!([{"channel": 5, "ceiling_vrms": 5, "abort_vrms": null},
                                     {"channel": 6, "ceiling_vrms": 5, "abort_vrms": null}]);
    let two = c
        .ok("mimo_random.setup", json!({"setup": s, "dry_run": true}))
        .await;
    assert_eq!(two["validation"]["ok"], false, "{two}");
    let said = sizes(&two);
    assert_eq!(said.len(), 1, "{two}");
    assert!(
        said[0].contains("4 by 4, 12 by 6, 24 by 24 or 72 by 24")
            && said[0].contains("2 inputs and 2 drives"),
        "{}",
        said[0]
    );
    let field = two["validation"]["errors"]
        .as_array()
        .unwrap()
        .iter()
        .find(|i| i["reason"] == "plant_unknown")
        .unwrap()["field"]
        .clone();
    assert_eq!(field, "setup.channels");
}

// ---- a start while the station is built ------------------------------------------
//
// An NI station can take a minute to build and lock (16 s and 84 s on a bench laptop).
// The service waited for the start's answer on a socket thread holding its lock on
// the run's driver, so every status, stop and abort waited behind it, the socket
// threads ran out and connections were dropped as gone; and a start whose answer
// timed out armed later by itself. The station build is held here on the run
// thread, as a slow hardware build would hold it.

/// The service with the controller's MIMO driver, the first `slow` station builds
/// held `hold` on the run thread and a driver call's answer wait `answer`; and the
/// count of builds that have reached the hold.
fn slow_station(
    hold: Duration,
    slow: usize,
    answer: Duration,
    heartbeat: Duration,
) -> (ServiceOptions, Arc<AtomicUsize>) {
    let mut o = options(no_driver(), 0.0, Duration::from_secs(600), heartbeat);
    let mut a = AdapterOptions::local(&o.data_root, o.scanner.clone());
    a.capture_root = o.capture_root.clone();
    a.answer_wait = answer;
    let built = Arc::new(AtomicUsize::new(0));
    let count = built.clone();
    a.station_built = Some(Arc::new(move || {
        if count.fetch_add(1, Ordering::SeqCst) < slow {
            std::thread::sleep(hold);
        }
    }));
    o.mimo_driver = Some(adapter::factory(a));
    (o, built)
}

// On NI hardware the slow part of a start can also come after the station is built:
// the run service makes and reserves the station's tasks when it arms, and on the
// bench laptop that took about 12 s (2026-12-05). A stop or an abort asked then, or a
// start withdrawn then, missed the check after the build: the run armed, wrote its
// folder and ended on its first block. The arm is held here on the run thread, as
// the hardware held it.

/// The service with the controller's MIMO driver, the first run's arm held `hold`
/// on the run thread and a driver call's answer wait `answer`; and the count of arms
/// that have reached the hold.
fn slow_arm(hold: Duration, answer: Duration) -> (ServiceOptions, Arc<AtomicUsize>) {
    let mut o = options(
        no_driver(),
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    );
    let mut a = AdapterOptions::local(&o.data_root, o.scanner.clone());
    a.capture_root = o.capture_root.clone();
    a.answer_wait = answer;
    let armed = Arc::new(AtomicUsize::new(0));
    let count = armed.clone();
    a.station_armed = Some(Arc::new(move || {
        if count.fetch_add(1, Ordering::SeqCst) < 1 {
            std::thread::sleep(hold);
        }
    }));
    o.mimo_driver = Some(adapter::factory(a));
    (o, armed)
}

/// Wait until `n` station builds have reached the hold.
async fn building(built: &AtomicUsize, n: usize) {
    let t0 = Instant::now();
    while built.load(Ordering::SeqCst) < n {
        assert!(t0.elapsed() < LONG, "the station was never built");
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
}

/// Every run folder under `root`.
fn run_folders(root: &std::path::Path) -> Vec<std::path::PathBuf> {
    let mut out = Vec::new();
    let mut dirs = vec![root.to_path_buf()];
    while let Some(d) = dirs.pop() {
        for e in std::fs::read_dir(&d).into_iter().flatten().flatten() {
            let p = e.path();
            if p.is_dir() {
                if p.file_name()
                    .is_some_and(|n| n.to_string_lossy().contains("_mimo_random_"))
                {
                    out.push(p.clone());
                }
                dirs.push(p);
            }
        }
    }
    out
}

/// The phases in which the station is armed or driving.
const ARMED_OR_DRIVING: [&str; 8] = [
    "armed",
    "sysid_noise",
    "sysid",
    "awaiting_review",
    "gate_failed",
    "prediction_exceeded",
    "engaged",
    "full_level",
];

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_an_abort_while_the_station_is_built_ends_the_run_before_anything_drives() {
    let schema = Schema::load();
    let (o, built) = slow_station(
        Duration::from_secs(8),
        1,
        adapter::ANSWER_WAIT,
        Duration::from_secs(5),
    );
    let root = o.capture_root.clone().unwrap();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -6, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    let mut obs = Client::connect(addr).await;
    let start = c.send("mimo_random.start", json!({})).await;
    building(&built, 1).await;
    // Another screen's abort, while the station is still being built.
    let a = tokio::time::timeout(
        Duration::from_secs(3),
        obs.call_raw("mimo_random.abort", json!({})),
    )
    .await
    .expect("the abort is answered while the station is built");
    assert!(a.get("error").is_none(), "{a}");
    schema.assert_valid(&a["result"], Some("mimoStatus"));
    // The start is answered once the station is built: the run ended there.
    let r = c.answer(start, LONG).await.expect("the start is answered");
    assert!(r.get("error").is_none(), "{r}");
    assert_eq!(r["result"]["state"], "finished", "{r}");
    let done = wait_mimo(&mut obs, "the end", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "operator_abort", "{done}");
    assert_eq!(done["phase"], "aborted", "{done}");
    let seen = phases(&obs);
    assert!(
        !seen.iter().any(|p| ARMED_OR_DRIVING.contains(&p.as_str())),
        "{seen:?}"
    );
    // Nothing was driven: no loop, no drive level, and no run folder (whose drive
    // stream would hold what was written).
    let rep = obs.ok("mimo_random.report", json!({})).await["report"].clone();
    assert_eq!(rep["loops"], 0, "{rep}");
    for d in rep["drives"].as_array().unwrap() {
        assert_eq!(d["rms_v"], Value::Null, "{rep}");
    }
    assert!(run_folders(&root).is_empty(), "{:?}", run_folders(&root));
    assert_every_status_valid(&schema, &obs);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_a_start_not_answered_in_time_is_withdrawn_and_never_arms() {
    let schema = Schema::load();
    let (o, built) = slow_station(
        Duration::from_secs(4),
        1,
        Duration::from_secs(1),
        Duration::from_secs(5),
    );
    let root = o.capture_root.clone().unwrap();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -6, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels.clone(), 600.0, false)}),
    )
    .await;
    let r = c.call_raw("mimo_random.start", json!({})).await;
    schema.assert_valid(&r, None);
    assert_eq!(r["error"]["code"], "refused", "{r}");
    assert_eq!(r["error"]["reason"], "start_withdrawn", "{r}");
    // The run thread finishes building the station, then ends the run without
    // arming it.
    let done = wait_mimo(&mut c, "the withdrawn start's end", |d| {
        d["run_id"] == "m-0001" && d["state"] == "finished"
    })
    .await;
    assert_eq!(done["end"]["outcome"], "start_withdrawn", "{done}");
    assert_eq!(done["phase"], "stopped", "{done}");
    assert_eq!(built.load(Ordering::SeqCst), 1);
    // Never armed, whatever happened after.
    c.pump(Duration::from_secs(1)).await;
    let seen = phases(&c);
    assert!(
        !seen.iter().any(|p| ARMED_OR_DRIVING.contains(&p.as_str())),
        "{seen:?}"
    );
    let now = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(now["state"], "finished", "{now}");
    assert!(run_folders(&root).is_empty(), "{:?}", run_folders(&root));
    // The station was released: a new run on it arms and identifies.
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    c.ok("mimo_random.start", json!({})).await;
    wait_mimo(&mut c, "the next run's identification", |d| {
        d["run_id"] == "m-0002" && matches!(d["phase"].as_str(), Some("sysid_noise" | "sysid"))
    })
    .await;
    c.ok("mimo_random.abort", json!({})).await;
    wait_mimo(&mut c, "the next run's end", |d| {
        d["run_id"] == "m-0002" && d["state"] == "finished"
    })
    .await;
    assert_every_status_valid(&schema, &c);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_a_stop_while_the_station_is_armed_ends_the_run_before_anything_runs() {
    let schema = Schema::load();
    let (o, armed) = slow_arm(Duration::from_secs(6), adapter::ANSWER_WAIT);
    let root = o.capture_root.clone().unwrap();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -6, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    let mut obs = Client::connect(addr).await;
    let start = c.send("mimo_random.start", json!({})).await;
    building(&armed, 1).await;
    // Still starting while the station is armed.
    let s = tokio::time::timeout(
        Duration::from_secs(2),
        obs.call_raw("mimo_random.status", json!({})),
    )
    .await
    .expect("the status is answered while the station is armed");
    assert_eq!(s["result"]["phase"], "starting", "{s}");
    let r = tokio::time::timeout(
        Duration::from_secs(3),
        obs.call_raw("mimo_random.stop", json!({})),
    )
    .await
    .expect("the stop is answered while the station is armed");
    assert!(r.get("error").is_none(), "{r}");
    // The start is answered once the arm is done: the run ended there.
    let r = c.answer(start, LONG).await.expect("the start is answered");
    assert!(r.get("error").is_none(), "{r}");
    assert_eq!(r["result"]["state"], "finished", "{r}");
    assert_eq!(r["result"]["end"]["outcome"], "operator_stop", "{r}");
    let done = wait_mimo(&mut obs, "the end", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "operator_stop", "{done}");
    obs.pump(Duration::from_millis(500)).await;
    let seen = phases(&obs);
    assert!(
        !seen.iter().any(|p| ARMED_OR_DRIVING.contains(&p.as_str())),
        "{seen:?}"
    );
    // Nothing ran: no loop, no drive level, and no run folder.
    let rep = obs.ok("mimo_random.report", json!({})).await["report"].clone();
    assert_eq!(rep["loops"], 0, "{rep}");
    for d in rep["drives"].as_array().unwrap() {
        assert_eq!(d["rms_v"], Value::Null, "{rep}");
    }
    assert!(run_folders(&root).is_empty(), "{:?}", run_folders(&root));
    assert_every_status_valid(&schema, &obs);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_a_start_withdrawn_while_the_station_is_armed_never_runs() {
    let schema = Schema::load();
    let (o, armed) = slow_arm(Duration::from_secs(4), Duration::from_secs(1));
    let root = o.capture_root.clone().unwrap();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -6, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels.clone(), 600.0, false)}),
    )
    .await;
    let r = tokio::time::timeout(LONG, c.call_raw("mimo_random.start", json!({})))
        .await
        .expect("the start is answered at its answer wait");
    schema.assert_valid(&r, None);
    assert_eq!(r["error"]["code"], "refused", "{r}");
    assert_eq!(r["error"]["reason"], "start_withdrawn", "{r}");
    assert_eq!(armed.load(Ordering::SeqCst), 1);
    let done = wait_mimo(&mut c, "the withdrawn start's end", |d| {
        d["run_id"] == "m-0001" && d["state"] == "finished"
    })
    .await;
    assert_eq!(done["end"]["outcome"], "start_withdrawn", "{done}");
    c.pump(Duration::from_millis(500)).await;
    let seen = phases(&c);
    assert!(
        !seen.iter().any(|p| ARMED_OR_DRIVING.contains(&p.as_str())),
        "{seen:?}"
    );
    assert!(run_folders(&root).is_empty(), "{:?}", run_folders(&root));
    // The station was released: a new run on it arms and identifies.
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    c.ok("mimo_random.start", json!({})).await;
    wait_mimo(&mut c, "the next run's identification", |d| {
        d["run_id"] == "m-0002" && matches!(d["phase"].as_str(), Some("sysid_noise" | "sysid"))
    })
    .await;
    c.ok("mimo_random.abort", json!({})).await;
    wait_mimo(&mut c, "the next run's end", |d| {
        d["run_id"] == "m-0002" && d["state"] == "finished"
    })
    .await;
    assert_every_status_valid(&schema, &c);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_the_status_answers_at_once_and_says_starting_while_the_station_is_built() {
    let schema = Schema::load();
    let (o, built) = slow_station(
        Duration::from_secs(6),
        1,
        adapter::ANSWER_WAIT,
        Duration::from_secs(5),
    );
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -6, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    let mut obs = Client::connect(addr).await;
    let start = c.send("mimo_random.start", json!({})).await;
    building(&built, 1).await;
    // Well inside one heartbeat (5 s here), with the station still being built.
    let t0 = Instant::now();
    let s = tokio::time::timeout(
        Duration::from_secs(2),
        obs.call_raw("mimo_random.status", json!({})),
    )
    .await
    .expect("the status is answered while the station is built");
    let took = t0.elapsed();
    assert!(took < Duration::from_secs(2), "{took:?}");
    let s = s["result"].clone();
    schema.assert_valid(&s, Some("mimoStatus"));
    assert_eq!(s["phase"], "starting", "{s}");
    assert_eq!(s["state"], "armed", "{s}");
    // Every screen was told.
    obs.wait_for("the starting status", LONG, |e| {
        e.topic() == "mimo_random.status" && e.data()["phase"] == "starting"
    })
    .await;
    let r = c.answer(start, LONG).await.expect("the start is answered");
    assert!(r.get("error").is_none(), "{r}");
    c.ok("mimo_random.abort", json!({})).await;
    wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_every_status_valid(&schema, &obs);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_random_no_connection_is_dropped_while_the_station_is_built() {
    // Two socket threads, and a heartbeat that gives a connection up after 1.5 s
    // with nothing read.
    let (o, built) = slow_station(
        Duration::from_secs(5),
        1,
        adapter::ANSWER_WAIT,
        Duration::from_millis(500),
    );
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -6, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    let mut obs = Client::connect(addr).await;
    let start = c.send("mimo_random.start", json!({})).await;
    building(&built, 1).await;
    let status = obs.send("mimo_random.status", json!({})).await;
    // Both screens keep reading (which answers the service's pings) until the
    // station is built and a while after.
    let (mut started, mut stated) = (None, None);
    let until = Instant::now() + Duration::from_secs(8);
    while Instant::now() < until {
        if let Some(m) = c.read(Duration::from_millis(20)).await {
            if m["type"] == "response" && m["id"] == start {
                started = Some(m);
            }
        }
        if let Some(m) = obs.read(Duration::from_millis(20)).await {
            if m["type"] == "response" && m["id"] == status {
                stated = Some(m);
            }
        }
    }
    let started = started.expect("the controller's connection answers the start");
    assert!(started.get("error").is_none(), "{started}");
    let stated = stated.expect("the observer's connection answers the status");
    assert!(stated.get("error").is_none(), "{stated}");
    // Both connections are still there, and the controller still holds control.
    let s = tokio::time::timeout(
        Duration::from_secs(5),
        c.call_raw("session.state", json!({})),
    )
    .await
    .expect("the controller's connection is still open");
    assert_eq!(s["result"]["role"], "controller", "{s}");
    let s = tokio::time::timeout(
        Duration::from_secs(5),
        obs.call_raw("session.state", json!({})),
    )
    .await
    .expect("the observer's connection is still open");
    assert_eq!(s["result"]["role"], "observer", "{s}");
    c.ok("mimo_random.abort", json!({})).await;
    wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
}

/// The agent seat's notes reach MIMO Random's run log through its run: a hand-off
/// and a take-back during a live run are in the record's log, naming who acted.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_a_hand_off_and_a_take_back_are_noted_in_the_runs_log() {
    use sds_control::agent_client::{AgentClient, FixedCeiling};
    use sds_control::seat::Level;
    const AGENT: &str = "Bench agent";
    let svc = Service::with_options(real_options(
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
    let addr = serve(svc.clone()).await;
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let agents = listener.local_addr().unwrap();
    tokio::spawn(sds_control::server::serve_as_agent(
        listener,
        svc.clone(),
        AgentClient::for_tests(AGENT, Level::Run),
    ));
    let _a = Client::connect(agents).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -12, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    c.ok("mimo_random.start", json!({})).await;
    wait_mimo(&mut c, "the first rung", |d| d["phase"] == "engaged").await;
    let mut handed = false;
    for _ in 0..100 {
        let r = c
            .call_raw(
                "seat.hand_off",
                json!({"to": AGENT, "level": 0, "scope": "until_taken_back"}),
            )
            .await;
        if r.get("error").is_none() {
            handed = true;
            break;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert!(handed, "the agent connected");
    c.ok("seat.take_back", json!({})).await;
    c.ok("mimo_random.abort", json!({})).await;
    let done = wait_mimo(&mut c, "the abort", |d| d["state"] == "finished").await;
    let log = record_log(&done).await;
    let hand = logged(&log, "action", "hand_off");
    assert_eq!(hand["kind"], "note", "{hand}");
    assert_eq!(hand["data"]["to"], format!("{AGENT} (agent)"), "{hand}");
    let back = logged(&log, "action", "take_back");
    assert!(
        back["data"]["by"]
            .as_str()
            .is_some_and(|b| b.starts_with("Shell")),
        "{back}"
    );
}

/// A take-back while an agent's approved start waits for the station: it is
/// answered at once (nothing holds it up), it voids the approval, and the run is
/// stopped before anything drives; the start is refused `approval_void`.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_a_take_back_during_an_agents_start_is_quick_and_nothing_drives() {
    use sds_control::agent_client::{AgentClient, FixedCeiling};
    use sds_control::seat::Level;
    const AGENT: &str = "Bench agent";
    let (o, built) = slow_station(
        Duration::from_secs(6),
        1,
        adapter::ANSWER_WAIT,
        Duration::from_secs(5),
    );
    let svc = Service::with_options(o);
    svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
    let addr = serve(svc.clone()).await;
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let agents = listener.local_addr().unwrap();
    tokio::spawn(sds_control::server::serve_as_agent(
        listener,
        svc.clone(),
        AgentClient::for_tests(AGENT, Level::Run),
    ));
    let mut a = Client::connect(agents).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let levels = json!([{"db": -6, "dwell_s": 600}, {"db": 0}]);
    c.ok(
        "mimo_random.setup",
        json!({"setup": setup(levels, 600.0, false)}),
    )
    .await;
    let mut handed = false;
    for _ in 0..100 {
        let r = c
            .call_raw(
                "seat.hand_off",
                json!({"to": AGENT, "level": 3, "scope": "until_taken_back"}),
            )
            .await;
        if r.get("error").is_none() {
            handed = true;
            break;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert!(handed, "the agent connected");
    let r = a
        .ok(
            "seat.request",
            json!({"kind": "run", "module": "mimo_random"}),
        )
        .await;
    c.ok("seat.setup_ready", json!({})).await;
    c.ok("seat.approve", json!({"id": r["id"]})).await;
    let mut obs = Client::connect(addr).await;
    let start = a.send("mimo_random.start", json!({})).await;
    building(&built, 1).await;
    let t0 = Instant::now();
    let back = tokio::time::timeout(
        Duration::from_secs(2),
        c.call_raw("seat.take_back", json!({})),
    )
    .await
    .expect("the take-back is answered while the station is built");
    assert!(back.get("error").is_none(), "{back}");
    let took = t0.elapsed();
    assert!(took < Duration::from_secs(1), "the take-back took {took:?}");
    let r = a.answer(start, LONG).await.expect("the start is answered");
    assert_eq!(r["error"]["reason"], "approval_void", "{r}");
    let done = wait_mimo(&mut obs, "the end", |d| d["state"] == "finished").await;
    let seen = phases(&obs);
    assert!(
        !seen.iter().any(|p| ARMED_OR_DRIVING.contains(&p.as_str())),
        "drove on a voided approval: {seen:?} {done}"
    );
    let rep = obs.ok("mimo_random.report", json!({})).await["report"].clone();
    assert_eq!(rep["loops"], 0, "{rep}");
    eprintln!("take-back answered in {took:?}");
}

/// The names of a data frame's plot's curves, by plot id.
fn curve_names(e: &support::Event, id: &str) -> Vec<String> {
    e.data()["plots"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|p| p["id"] == id)
        .flat_map(|p| p["views"].as_array().cloned().unwrap_or_default())
        .flat_map(|v| v["series"].as_array().cloned().unwrap_or_default())
        .filter_map(|s| s["name"].as_str().map(str::to_owned))
        .collect()
}

#[tokio::test]
async fn mimo_random_the_noise_floor_and_the_identification_are_drawn_as_they_are_measured() {
    let svc = Service::with_options(real_options(
        8.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    let mut s = setup(json!([{"db": 0}]), 600.0, true);
    s["identification"]["noise_frames"] = json!(96);
    s["identification"]["frames"] = json!(192);
    let set = c.ok("mimo_random.setup", json!({ "setup": s })).await;
    assert_eq!(set["validation"]["ok"], true, "{set}");
    obs.ok(
        "mimo_random.subscribe",
        json!({"rate_hz": 10, "plots": [
            {"id": "p0", "quantity": "psd", "index": 0, "points": 256},
            {"id": "fr", "quantity": "frf", "pair": [1, 2], "points": 256}
        ]}),
    )
    .await;
    c.ok("mimo_random.start", json!({})).await;
    wait_mimo(&mut obs, "the review hold", |d| {
        d["phase"] == "awaiting_review"
    })
    .await;

    // What each data frame drew, by the phase the last status before it named.
    let mut phase = String::new();
    let (mut noise_floor, mut control_in_sysid, mut frf_in_sysid) = (false, false, false);
    for e in &obs.events {
        if e.topic() == "mimo_random.status" {
            phase = e.data()["phase"].as_str().unwrap_or("").to_owned();
        }
        if e.topic() != "mimo_random.data" {
            continue;
        }
        let p0 = curve_names(e, "p0");
        match phase.as_str() {
            "sysid_noise" => {
                noise_floor |= p0.iter().any(|n| n == "Noise floor");
                assert!(
                    !p0.iter().any(|n| n == "Control"),
                    "{p0:?} in the noise floor"
                );
            }
            "sysid" => {
                control_in_sysid |= p0.iter().any(|n| n == "Control");
                frf_in_sysid |= !curve_names(e, "fr").is_empty();
            }
            _ => {}
        }
    }
    assert!(
        noise_floor,
        "no noise floor drawn while it was measured: {:?}",
        phases(&obs)
    );
    assert!(
        control_in_sysid,
        "no control PSD drawn during the identification"
    );
    assert!(frf_in_sysid, "no FRF drawn during the identification");
    c.ok("mimo_random.abort", json!({})).await;
}

/// A stop in the middle of the identification ends the run at once, not once the
/// whole identification is played.
#[tokio::test]
async fn mimo_random_a_stop_during_the_identification_ends_the_run_within_a_segment() {
    let svc = Service::with_options(real_options(
        1.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    ));
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut s = setup(json!([{"db": 0}]), 600.0, true);
    s["identification"]["noise_frames"] = json!(4);
    // At real time the identification would take far longer than the wait allowed
    // below for the abort to end the run.
    s["identification"]["frames"] = json!(4000);
    let set = c.ok("mimo_random.setup", json!({ "setup": s })).await;
    assert_eq!(set["validation"]["ok"], true, "{set}");
    c.ok("mimo_random.start", json!({})).await;
    wait_mimo(&mut c, "the identification", |d| d["phase"] == "sysid").await;
    let asked = std::time::Instant::now();
    c.ok("mimo_random.stop", json!({})).await;
    let done = wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
    let took = asked.elapsed();
    assert_eq!(done["end"]["outcome"], "operator_stop", "{done}");
    assert!(
        took < Duration::from_secs(10),
        "the stop ended the run {took:?} after it was asked"
    );
}
