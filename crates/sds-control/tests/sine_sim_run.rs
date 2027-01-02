//! Sine on the controller's own `SineService`, on the control service's simulated
//! station, through a WebSocket client: the end-to-end rows sim-1 to sim-8 of the
//! Sine plan. Sweep rates and holds are judged on the service's own station time
//! (`t_s` in `sine.live`), never on when a frame arrived.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::Duration;
use support::schema::Schema;
use support::{assert_sent_by, log_texts, options, record_log, serve, Client};

const LONG: Duration = Duration::from_secs(120);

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

async fn controller(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control", "Control"),
                                             row(2, "drive", "Shaker")]}),
    )
    .await;
}

fn service(speed: f64, timeout: Duration) -> std::sync::Arc<Service> {
    Service::with_options(options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        speed,
        timeout,
        Duration::from_secs(5),
    ))
}

/// A flat 0.2 g profile, 20 to 2000 Hz, with `test`; no review hold.
fn config(test: Value, schedule: Value) -> Value {
    json!({
        "title": "Simulated Sine",
        "profile": {"rows": [{"freq_hz": 20, "quantity": "accel_g", "value": 0.2},
                             {"freq_hz": 2000, "quantity": "accel_g", "value": 0.2}]},
        "test": test,
        "schedule": schedule,
        "identification": {"review": false},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    })
}

/// sim-1's sweep: 50 to 800 Hz at 8 oct/min, one sweep at each of -12 and -6 dB and two at
/// 0 dB. Two at full level give a minute of station time there: at ten times speed and five
/// frames a second of wall time, about 30 frames to judge the error on.
fn sim1() -> Value {
    config(
        json!({"kind": "sweep", "band_hz": [50, 800], "rate": {"law": "log", "oct_per_min": 8},
               "start_hz": 50, "direction": "up", "end": {"sweeps": 4}}),
        json!({"mode": "auto", "levels_db": [-12, -6, 0], "per_level": {"sweeps": 1},
               "full_level": {"sweeps": 2}}),
    )
}

/// The `sine.live` frames seen so far, as their numbers.
fn lives(c: &Client) -> Vec<Value> {
    c.of_topic("sine.live")
        .iter()
        .map(|e| e.data().clone())
        .collect()
}

async fn finished(c: &mut Client) -> Value {
    let i = c
        .wait_for("the run's end", LONG, |e| {
            e.topic() == "sine.state" && e.data()["state"] == "finished"
        })
        .await;
    c.events[i].data().clone()
}

async fn phase(c: &mut Client, p: &str) -> Value {
    let i = c
        .wait_for(p, LONG, |e| {
            e.topic() == "sine.state" && e.data()["phase"] == p
        })
        .await;
    c.events[i].data().clone()
}

/// The sweep rate over consecutive frames of one leg, oct/min, from `t_s`.
fn leg_rates(frames: &[Value]) -> Vec<f64> {
    frames
        .windows(2)
        .filter(|w| {
            w[0]["direction"] == w[1]["direction"]
                && w[0]["held"] == false
                && w[1]["held"] == false
                && w[0]["t_s"].as_f64() < w[1]["t_s"].as_f64()
        })
        .filter_map(|w| {
            let (t0, t1) = (w[0]["t_s"].as_f64()?, w[1]["t_s"].as_f64()?);
            let (f0, f1) = (
                w[0]["frequency_hz"].as_f64()?,
                w[1]["frequency_hz"].as_f64()?,
            );
            (t1 - t0 > 0.5).then(|| (f1 / f0).log2() / (t1 - t0) * 60.0)
        })
        .collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_1_a_sweep_completes_within_its_band_at_its_rate_and_ramps_down() {
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("sine.configure", json!({"config": sim1()})).await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    let ramp = end["end"]["ramp_s"].as_f64().unwrap();
    assert!(
        ramp > 0.0 && ramp < 2.0,
        "the completion ramps down: {ramp}"
    );
    let frames = lives(&c);
    // At full level after the settle, the error is within 1 dB on 99% of frames and
    // never past 1.5 dB.
    let full: Vec<f64> = frames
        .iter()
        .filter(|f| f["phase"] == "full_level")
        .skip(5)
        .filter_map(|f| f["error_db"].as_f64())
        .collect();
    assert!(full.len() > 20, "{} full-level frames", full.len());
    let within = full.iter().filter(|e| e.abs() <= 1.0).count() as f64 / full.len() as f64;
    assert!(within >= 0.99, "{within}");
    assert!(full.iter().all(|e| e.abs() <= 1.5));
    // The sweep rate on the station's clock.
    let rates = leg_rates(&frames);
    assert!(!rates.is_empty());
    for r in rates {
        assert!((r.abs() - 8.0).abs() <= 0.08, "{r} oct/min");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_2_hold_resume_reverse_jog_goto_level_adjust_and_stop() {
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let cfg = config(
        json!({"kind": "sweep", "band_hz": [100, 800], "rate": {"law": "log", "oct_per_min": 2},
               "end": {"sweeps": 20}}),
        json!({"mode": "manual", "levels_db": [-12, -6, 0], "start_db": -6}),
    );
    c.ok("sine.configure", json!({"config": cfg})).await;
    c.ok("sine.start", json!({})).await;
    phase(&mut c, "engaged").await;
    c.pump(Duration::from_secs(1)).await;
    // Hold keeps the frequency within 0.01 Hz while station time goes on.
    c.ok("sine.hold", json!({})).await;
    let n0 = lives(&c).len();
    c.pump(Duration::from_secs(2)).await;
    let held: Vec<Value> = lives(&c)[n0..]
        .iter()
        .filter(|f| f["held"] == true)
        .cloned()
        .collect();
    assert!(held.len() >= 3);
    let f0 = held[0]["frequency_hz"].as_f64().unwrap();
    assert!(held
        .iter()
        .all(|f| (f["frequency_hz"].as_f64().unwrap() - f0).abs() <= 0.01));
    assert!(held.last().unwrap()["t_s"].as_f64() > held[0]["t_s"].as_f64());
    // Go to while held lands within 0.5 Hz.
    let r = c.ok("sine.goto", json!({"hz": 300})).await;
    assert!((r["frequency_hz"].as_f64().unwrap() - 300.0).abs() <= 0.5);
    c.ok("sine.resume", json!({})).await;
    // Reverse turns the sweep within one batch.
    let before = c.ok("sine.state", json!({})).await["direction"].clone();
    c.ok("sine.reverse", json!({})).await;
    let after = c.ok("sine.state", json!({})).await["direction"].clone();
    assert_ne!(before, after);
    let r = c.ok("sine.jog", json!({"delta_hz": 10})).await;
    assert!(r["frequency_hz"].as_f64().is_some());
    // A manual level step and a live blend change.
    let r = c.ok("sine.level", json!({"delta_db": -1})).await;
    assert_eq!(r["level_db"], -7);
    let r = c
        .ok("sine.adjust", json!({"key": "blend_w", "value": 0.2}))
        .await;
    assert_eq!(r, json!({"key": "blend_w", "value": 0.2}));
    assert_eq!(
        c.ok("sine.state", json!({})).await["law"]["live"]["blend_w"],
        0.2
    );
    c.ok("sine.mode", json!({"mode": "manual"})).await;
    let log = c.ok("sine.log", json!({})).await;
    assert!(log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .any(|e| e["kind"] == "law"));
    // The level step and the blend change name the seat holder that sent them.
    let texts: Vec<&str> = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| e["text"].as_str().unwrap())
        .collect();
    assert!(
        texts.contains(&"level -7 dB, from Shell (controller)"),
        "{texts:?}"
    );
    assert!(
        texts
            .iter()
            .any(|t| t.ends_with("set to 0.2, from Shell (controller)")),
        "{texts:?}"
    );
    // Stop: the drive falls monotonically at no more than 132 dB/s of station time.
    c.pump(Duration::from_millis(500)).await;
    let n0 = lives(&c).len();
    c.ok("sine.stop", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "operator_stop");
    assert_eq!(end["end"]["level_db"], -7);
    // The run's end is logged once.
    let log = c.ok("sine.log", json!({})).await;
    let ended: Vec<&Value> = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["text"].as_str().unwrap().starts_with("run ended"))
        .collect();
    assert_eq!(ended.len(), 1, "{ended:?}");
    let ramp: Vec<(f64, f64)> = lives(&c)[n0..]
        .iter()
        .filter(|f| f["phase"] == "ramping_down")
        .filter_map(|f| Some((f["t_s"].as_f64()?, f["drive_vpk"].as_f64()?)))
        .collect();
    for w in ramp.windows(2) {
        assert!(w[1].1 <= w[0].1 * (1.0 + 1e-9), "monotonic: {w:?}");
        if w[1].1 > 0.0 && w[1].0 > w[0].0 {
            let slope = 20.0 * (w[0].1 / w[1].1).log10() / (w[1].0 - w[0].0);
            assert!(slope <= 132.0, "{slope} dB/s");
        }
    }
    // Every command logged names the seat holder that sent it.
    let log = record_log(&end).await;
    assert_sent_by(
        &log,
        &[
            ("action", "arm"),
            ("action", "start"),
            ("action", "hold"),
            ("action", "resume"),
            ("action", "A go to"),
            ("action", "Reversing the sweep"),
            ("action", "A jog"),
            ("action", "mode"),
            ("action", "level"),
        ],
        "Shell (controller)",
    );
    // The manual level step is logged once, and not as the schedule's.
    let steps: Vec<&Value> = log
        .iter()
        .filter(|e| e["kind"] == "level" && e["data"]["level_db"] == -7.0)
        .collect();
    assert_eq!(steps.len(), 1, "{steps:?}");
    // The command's entry says the level it moved from.
    assert_eq!(steps[0]["data"]["from_db"], -6.0, "{steps:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_3_an_observer_aborts_within_one_batch() {
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("sine.configure", json!({"config": sim1()})).await;
    c.ok("sine.start", json!({})).await;
    phase(&mut c, "engaged").await;
    let at = c.ok("sine.state", json!({})).await;
    obs.ok("sine.abort", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "operator_abort");
    // No text words the sender of the stop or the abort as the operator.
    support::names_no_operator(&support::texts_of(&record_log(&end).await, &end));
    assert_eq!(end["end"]["ramp_s"], Value::Null);
    let t_end = end["end"]["at_s"].as_f64().unwrap();
    let t_at = at["elapsed_s"].as_f64().unwrap_or(0.0);
    assert!(t_end >= t_at);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_4_the_shakers_displacement_limit_trips_the_kinematic_abort() {
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config(
        json!({"kind": "dwell", "freq_hz": 20, "end": {"seconds": 60}}),
        json!({"mode": "auto", "levels_db": [-12, -6, 0], "per_level": {"seconds": 5},
               "full_level": {"seconds": 5}}),
    );
    cfg["feasibility"] = json!({
        "shaker": {"name": "Bench shaker", "manufacturer": "", "model": "", "notes": "",
                   "force_random": null, "force_sine": {"value": 2000, "basis": "Peak"},
                   "force_shock": {"value": 4000, "basis": "Peak"},
                   "max_velocity_ips": {"value": 70, "basis": "Peak"},
                   "max_displacement_in_pp": {"value": 0.008, "basis": "Peak"},
                   "max_accel_bare_g": {"value": 100, "basis": "Peak"},
                   "armature_mass_lb": 45, "overturning_moment_limit_lbf_in": null,
                   "custom": []},
        "moving_mass_lb": {"armature": 45, "slip_table": 0, "drive_adapter": 3,
                           "fixturing": 10, "test_article": 12}});
    c.ok("sine.configure", json!({"config": cfg})).await;
    let e = c.refused("sine.arm", json!({})).await;
    assert_eq!(e["reason"], "feasibility_exceeded");
    c.ok(
        "sine.arm",
        json!({"override_ack": "a displacement abort is the test"}),
    )
    .await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "aborted", "{}", end["end"]);
    let trip = &end["end"]["trip"];
    assert_eq!(trip["kind"], "kinematic");
    assert_eq!(trip["axis"], "displacement");
    assert_eq!(trip["at_level_db"], 0);
    let v = trip["value"].as_f64().unwrap();
    assert!((v - 0.00978).abs() / 0.00978 < 0.03, "{v}");
    // The override names the seat holder whose words it carries.
    let texts = log_texts(&c.ok("sine.log", json!({})).await);
    let want = "acknowledgement from Shell (controller): a displacement abort is the test";
    assert!(texts.contains(&want.to_owned()), "{texts:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_5_a_lost_controller_and_a_shutdown_each_safe_stop_with_the_ramp() {
    let svc = service(4.0, Duration::from_millis(1500));
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("sine.configure", json!({"config": sim1()})).await;
    c.ok("sine.start", json!({})).await;
    phase(&mut c, "engaged").await;
    drop(c);
    let end = finished(&mut obs).await;
    assert_eq!(end["end"]["outcome"], "safe_stop", "{}", end["end"]);
    assert!(end["end"]["ramp_s"].as_f64().unwrap() > 0.0);
    // The shutdown takes the same controlled stop.
    let svc = service(4.0, Duration::from_secs(30));
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("sine.configure", json!({"config": sim1()})).await;
    c.ok("sine.start", json!({})).await;
    phase(&mut c, "engaged").await;
    let said = svc.shutdown().await.unwrap();
    assert!(said.contains("safe_stop"), "{said}");
    let s = c.ok("sine.state", json!({})).await;
    assert_eq!(s["end"]["outcome"], "safe_stop");
    assert!(s["end"]["message"].as_str().unwrap().contains("shut down"));
    assert!(s["end"]["ramp_s"].as_f64().unwrap() > 0.0);
}

/// The law file `<name>.wasm` built by scripts/build_laws.sh.
fn law_file(name: &str) -> PathBuf {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().unwrap();
    exe.ancestors()
        .skip(1)
        .map(|d| d.join("wasm32-wasip2").join("release").join(&file))
        .find(|p| p.is_file())
        .unwrap_or_else(|| panic!("{file} is not built; run scripts/build_laws.sh"))
}

async fn import(c: &mut Client, name: &str) -> String {
    let r = c
        .ok(
            "laws.import",
            json!({"path": law_file(name).display().to_string()}),
        )
        .await;
    r["law"]["id"].as_str().unwrap().to_owned()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_6_a_law_that_runs_late_three_times_ends_law_fault_with_the_drive_held_then_ramped() {
    let addr = serve(service(0.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let id = import(&mut c, "law_fixture_sine_misbehave").await;
    let mut cfg = sim1();
    cfg["control"] = json!({"law": {"id": id, "params": {"mode": "sleep_after"}}});
    c.ok("sine.configure", json!({"config": cfg})).await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "law_fault", "{}", end["end"]);
    let trip = &end["end"]["trip"];
    assert_eq!(trip["kind"], "law_fault");
    assert_eq!(trip["reason"], "over_budget");
    assert_eq!(trip["consecutive"], 3);
    assert!(end["end"]["ramp_s"].as_f64().unwrap() > 0.0);
    let log = c.ok("sine.log", json!({})).await;
    let misses = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["kind"] == "law")
        .count();
    assert!(misses >= 3, "every unusable call is logged");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_7_the_template_law_passes_sim_1_and_the_built_in_matches_its_law_file() {
    let addr = serve(service(0.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let template = import(&mut c, "law_fixture_sine_template").await;
    let mut cfg = sim1();
    cfg["acquisition"] = json!({"tick_ms": 10});
    cfg["control"] = json!({"law": {"id": template}});
    c.ok("sine.configure", json!({"config": cfg})).await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    // The built-in and its law file: the same outcome at the same station time.
    let file = import(&mut c, "hertzforge_law_sine_servo").await;
    let mut ends = Vec::new();
    for id in ["servo_blend".to_owned(), file] {
        let mut cfg = sim1();
        cfg["control"] = json!({"law": {"id": id}});
        c.ok("sine.configure", json!({"config": cfg})).await;
        c.ok("sine.start", json!({})).await;
        let i = c
            .wait_for("the run's end", LONG, |e| {
                e.topic() == "sine.state"
                    && e.data()["state"] == "finished"
                    && e.data()["law"]["id"] == json!(id)
            })
            .await;
        ends.push(c.events[i].data()["end"].clone());
    }
    assert_eq!(ends[0]["outcome"], ends[1]["outcome"], "{ends:?}");
    assert_eq!(ends[0]["at_s"], ends[1]["at_s"], "{ends:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_8_a_live_sine_run_excludes_the_others_and_the_shutdown_refuses_its_verbs() {
    let svc = service(4.0, Duration::from_secs(30));
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("sine.configure", json!({"config": sim1()})).await;
    c.ok("sine.start", json!({})).await;
    phase(&mut c, "engaged").await;
    for (m, p) in [
        ("random.configure", json!({"config": {}})),
        ("srs.configure", json!({"config": {}})),
        ("shock.configure", json!({"config": {}})),
        ("sim.start", json!({"profile": "ramp_plateau"})),
    ] {
        let e = c.refused(m, p).await;
        assert!(
            e["reason"] == "run_active" || e["reason"] == "bad_params",
            "{m}: {e}"
        );
    }
    assert_eq!(
        c.refused("sine.configure", json!({"config": sim1()})).await["reason"],
        "run_active"
    );
    let shut = tokio::spawn({
        let svc = svc.clone();
        async move { svc.shutdown().await }
    });
    tokio::time::sleep(Duration::from_millis(50)).await;
    for (m, p) in [
        ("sine.level", json!({"delta_db": 1})),
        ("sine.adjust", json!({"key": "blend_w", "value": 0.2})),
        ("sine.goto", json!({"hz": 300})),
    ] {
        assert_eq!(c.refused(m, p).await["reason"], "shutting_down", "{m}");
    }
    let said = shut.await.unwrap();
    assert!(said.is_some_and(|s| s.contains("safe_stop")));
}

/// Sine's overload indicator is the control row's tracked amplitude at 95 % of the
/// abort band's top, held for the run; its log entry says so. The bench (2026-12-02)
/// logged "channel 1 overloaded its input range" for a 1.3 g peak on a 450 g row.
/// Here a 0.4 dB abort band puts the converged control point inside 95 % of its top.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_overload_log_names_the_abort_band_not_the_input_range() {
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config(
        json!({"kind": "sweep", "band_hz": [100, 200], "rate": {"law": "log", "oct_per_min": 8},
               "start_hz": 100, "direction": "up", "end": {"sweeps": 2}}),
        json!({"mode": "auto", "levels_db": [0], "per_level": {"sweeps": 1},
               "full_level": {"sweeps": 2}}),
    );
    cfg["profile"]["alarm_db"] = json!([0.2, 0.2]);
    cfg["profile"]["abort_db"] = json!([0.4, 0.4]);
    c.ok("sine.configure", json!({"config": cfg})).await;
    c.ok("sine.start", json!({})).await;
    let _ = finished(&mut c).await;
    let log = c.ok("sine.log", json!({})).await;
    let entries = log["entries"]
        .as_array()
        .cloned()
        .or_else(|| log.as_array().cloned())
        .unwrap_or_default();
    let overloads: Vec<String> = entries
        .iter()
        .filter(|e| e["kind"] == "overload")
        .filter_map(|e| e["text"].as_str().map(str::to_string))
        .collect();
    assert!(!overloads.is_empty(), "the indicator latched: {entries:?}");
    for t in &overloads {
        assert!(
            !t.contains("input range") && t.contains("abort band"),
            "the overload entry names what it measures: {t}"
        );
    }
}

/// A stop before the loop engaged (from the identification review) says so plainly.
/// It read "Stopped by Shell (controller) at before driving." on a bench run.
#[tokio::test(flavor = "multi_thread")]
async fn a_stop_from_review_reads_before_the_loop_engaged() {
    let svc = service(4.0, Duration::from_secs(30));
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config(
        json!({"kind": "dwell", "freq_hz": 100, "end": {"seconds": 5}}),
        json!({"mode": "auto", "levels_db": [0], "full_level": {"seconds": 5}}),
    );
    cfg["identification"]["review"] = json!(true);
    c.ok("sine.configure", json!({"config": cfg})).await;
    c.ok("sine.start", json!({})).await;
    phase(&mut c, "awaiting_review").await;
    c.ok("sine.stop", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{}", end["end"]);
    let m = end["end"]["message"].as_str().unwrap();
    assert!(m.ends_with("before the loop engaged."), "{m}");
    assert!(!m.contains("at before"), "{m}");
    assert!(m.starts_with("Stopped by Shell"), "{m}");
}

/// An operator's level change is logged once, naming its sender (bench S3c,
/// 2026-12-04: "level 12 dB (schedule)" then "level 12 dB (operator)").
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_operator_level_change_is_logged_once_as_the_operators() {
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let cfg = config(
        json!({"kind": "dwell", "freq_hz": 200, "end": {"seconds": 30}}),
        json!({"mode": "manual", "levels_db": [-12, -6, 0], "start_db": -6,
               "per_level": {"seconds": 30}, "full_level": {"seconds": 30}}),
    );
    c.ok("sine.configure", json!({"config": cfg})).await;
    c.ok("sine.start", json!({})).await;
    phase(&mut c, "engaged").await;
    c.pump(Duration::from_millis(300)).await;
    let r = c.ok("sine.level", json!({"delta_db": -6})).await;
    assert_eq!(r["level_db"], -12);
    c.pump(Duration::from_millis(300)).await;
    let log = c.ok("sine.log", json!({})).await;
    let levels: Vec<Value> = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| {
            e["kind"] == "level" && e["text"].as_str().unwrap_or("").starts_with("level -12 dB")
        })
        .cloned()
        .collect();
    assert_eq!(
        levels.len(),
        1,
        "one entry for one change: {levels:?} in {}",
        log["entries"]
    );
    // A run starting below full level never shows full level before it gets there
    // (the status read before the first tick said 0 dB, the last level).
    let full: Vec<&Value> = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["text"].as_str().unwrap_or("").contains("to full level"))
        .collect();
    assert!(full.is_empty(), "the run was never at full level: {full:?}");
    assert_eq!(
        levels[0]["text"], "level -12 dB, from Shell (controller)",
        "{levels:?}"
    );
    c.ok("sine.stop", json!({})).await;
    let _ = finished(&mut c).await;
}

/// A lost controller is logged when it is lost, not only at the safe stop the
/// orphan clock takes later (bench S6, sine-0007, 2026-12-04: the log went from
/// the run's notes straight to "nobody held control for 30 s").
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_lost_controller_is_logged_when_it_is_lost() {
    let svc = service(4.0, Duration::from_millis(1500));
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("sine.configure", json!({"config": sim1()})).await;
    c.ok("sine.start", json!({})).await;
    phase(&mut c, "engaged").await;
    drop(c);
    let end = finished(&mut obs).await;
    assert_eq!(end["end"]["outcome"], "safe_stop", "{}", end["end"]);
    let log = obs.ok("sine.log", json!({})).await;
    let entries = log["entries"].as_array().unwrap().clone();
    let lost = entries
        .iter()
        .position(|e| {
            e["text"]
                .as_str()
                .unwrap_or("")
                .starts_with("controller lost:")
        })
        .unwrap_or_else(|| panic!("no controller-lost entry: {entries:?}"));
    let stop = entries
        .iter()
        .position(|e| {
            e["text"]
                .as_str()
                .unwrap_or("")
                .starts_with("nobody held control")
        })
        .expect("the safe stop's entry");
    assert!(lost < stop, "lost before the stop: {entries:?}");
}

/// A run whose drive is held at its ceiling says so (bench S3a, 2026-12-04: a 6 g
/// target 2.3 times over what the ceiling allowed ended "outside its abort band (low
/// side)" with nothing naming the ceiling). The log notes when the hold starts, and
/// the low-side abort's message and facts name the ceiling.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_drive_held_at_its_ceiling_is_named_in_the_log_and_the_abort() {
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config(
        json!({"kind": "dwell", "freq_hz": 200, "end": {"seconds": 30}}),
        json!({"mode": "auto", "levels_db": [0], "full_level": {"seconds": 30}}),
    );
    // Far under what 0.2 g needs on the simulator, and what a -20 dB identification does; -40 dB
    // is within it.
    cfg["limits"] = json!({"drive_vpk_ceiling": 0.01, "drive_vpk_abort": 0.02});
    cfg["identification"]["level_db"] = json!(-40);
    c.ok("sine.configure", json!({"config": cfg})).await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "aborted", "{}", end["end"]);
    assert_eq!(end["end"]["trip"]["side"], "low", "{}", end["end"]);
    assert_eq!(
        end["end"]["trip"]["drive_ceiling_vpk"].as_f64(),
        Some(0.01),
        "{}",
        end["end"]
    );
    let m = end["end"]["message"].as_str().unwrap();
    assert!(m.contains("held at its 0.01 V ceiling"), "{m}");
    let log = c.ok("sine.log", json!({})).await;
    assert!(
        log["entries"].as_array().unwrap().iter().any(|e| e["text"]
            .as_str()
            .unwrap_or("")
            .starts_with("the drive reached its 0.01 V ceiling")),
        "{}",
        log["entries"]
    );
}

/// A dwell's spectrogram reads the tone where and as large as the loop holds it, and a time plot
/// covers the seconds asked for.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_dwell_reads_its_level_in_the_spectrogram_and_over_a_chosen_window() {
    let addr = serve(service(8.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok(
        "sine.subscribe",
        json!({"rate_hz": 5, "plots": [
            {"id": "g", "quantity": "spectrogram", "channels": "control", "window_s": 20},
            {"id": "t", "quantity": "time", "channels": "control", "window_s": 0.5}]}),
    )
    .await;
    let cfg = config(
        json!({"kind": "dwell", "freq_hz": 160, "end": {"seconds": 12}}),
        json!({"levels_db": [0], "full_level": {"seconds": 12}}),
    );
    c.ok("sine.configure", json!({ "config": cfg })).await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    let data = c.of_topic("sine.data");
    let e = data
        .iter()
        .rev()
        .find(|e| e.data()["phase"] == "full_level")
        .expect("a frame at full level");
    let g = support::Gram::of(e, "g");
    let (level, lo, hi) = g.peak(g.times.len() - 1);
    assert!((lo..=hi).contains(&160.0), "the tone is at {lo} to {hi} Hz");
    assert!(level > 0.16 && level < 0.21, "{level} g of the 0.2 g held");
    let (t, _) = support::first_series(e, "t");
    let long = t.last().unwrap() - t[0];
    assert!((0.48..=0.5).contains(&long), "{long} s of time");
}

/// The identification's own samples fill the time history and the spectrogram while it plays,
/// beside its gain and coherence, and stay there while the run waits for review.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_identification_shows_its_samples_while_it_plays() {
    let addr = serve(service(8.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok(
        "sine.subscribe",
        json!({"rate_hz": 10, "plots": [
            {"id": "i", "quantity": "identification"},
            {"id": "t", "quantity": "time", "channels": "control", "window_s": 2},
            {"id": "n", "quantity": "time", "channels": "control"},
            {"id": "g", "quantity": "spectrogram", "channels": "control", "window_s": 10}]}),
    )
    .await;
    let mut cfg = sim1();
    cfg["identification"]["review"] = json!(true);
    c.ok("sine.configure", json!({ "config": cfg })).await;
    c.ok("sine.start", json!({})).await;
    c.wait_for("a frame in review", LONG, |e| {
        e.topic() == "sine.data" && e.data()["phase"] == "awaiting_review"
    })
    .await;
    c.ok("sine.stop", json!({})).await;
    finished(&mut c).await;
    let data = c.of_topic("sine.data");
    let during = data
        .iter()
        .rev()
        .find(|e| e.data()["phase"] == "sysid")
        .expect("a frame while it identified");
    let after = data
        .iter()
        .rev()
        .find(|e| e.data()["phase"] == "awaiting_review")
        .expect("a frame in review");
    for e in [during, after] {
        for id in ["t", "n"] {
            let (t, y) = support::first_series(e, id);
            assert!(t.len() > 10, "{id}: {} points", t.len());
            assert!(y.iter().any(|v| *v != 0.0), "{id} is flat");
        }
        assert!(support::Gram::of(e, "g").times.len() > 1);
    }
    let (_, gain) = support::first_series(after, "i");
    assert!(!gain.is_empty());
}

/// What the identification predicts is there to read at the review hold: every input once, the
/// control marked, the drive beside its limit, and whether each limit will be active. The run's
/// log keeps it whole.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_review_hold_says_what_the_identification_predicts() {
    let addr = serve(service(8.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control", "Control"),
                                             row(2, "drive", "Shaker"),
                                             row(3, "monitor", "Tip")]}),
    )
    .await;
    let mut cfg = sim1();
    cfg["identification"]["review"] = json!(true);
    cfg["limits"]["channels"] = json!([{"channel": 3, "profile": {"rows": [
        {"freq_hz": 20, "quantity": "accel_g", "value": 50},
        {"freq_hz": 2000, "quantity": "accel_g", "value": 50}]}}]);
    c.ok("sine.configure", json!({ "config": cfg })).await;
    c.ok("sine.start", json!({})).await;
    let held = phase(&mut c, "awaiting_review").await;
    let review = &held["review"];
    let rows = review["rows"].as_array().expect("the review's rows");
    assert_eq!(rows.len(), 2, "{review}");
    assert_eq!(rows[0]["channel"], 1);
    assert_eq!(rows[0]["mark"], "ok", "{review}");
    // The control answers at the level it is asked for.
    let peak = rows[0]["peak"].as_f64().unwrap();
    assert!((peak - 0.2).abs() < 0.01, "{peak}");
    assert!(rows[0]["snr_db"].as_f64().unwrap() > 10.0, "{review}");
    let said = rows[1]["flags"].to_string();
    assert!(
        said.contains("Limit will") || said.contains("Its limit cannot protect"),
        "{said}"
    );
    let drive = &review["drive"];
    assert!(drive["peak_v"].as_f64().unwrap() > 0.0, "{drive}");
    assert_eq!(drive["ceiling_v"], 5.0);
    c.ok("sine.stop", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(&end["review"], review, "it stays to the run's end");
}

/// A level over 0 dB and a spec scaled up are allowed, named with what they come to, and asked for
/// once a run: neither arm nor start goes on before, and the drive's own protections are unchanged.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_filter_too_narrow_for_the_sweep_sets_itself_and_says_to_what() {
    let schema = Schema::load();
    let addr = serve(service(20.0, Duration::from_secs(5))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config(
        json!({"kind": "sweep", "band_hz": [100, 400], "start_hz": 100, "direction": "up",
               "rate": {"law": "log", "oct_per_min": 60}}),
        json!({"mode": "auto", "levels_db": [0], "holds": [{"sweeps": 1}]}),
    );
    cfg["control"]["tracking"] = json!({"kind": "fixed", "hz": 0.05});
    let r = c.ok("sine.configure", json!({"config": cfg.clone()})).await;
    schema.assert_valid(&r, Some("sineConfigureResult"));
    assert!(
        r["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .all(|w| w["reason"] != "tracking_lag"),
        "{r}"
    );
    let t = &r["derived"]["tracking"];
    assert_eq!(t["verdict"], "set", "{r}");
    let set = t["set_to"]["hz"].as_f64().unwrap();
    assert!(set > 0.05, "{t}");
    assert!(
        t["message"]
            .as_str()
            .unwrap()
            .contains(&format!("sets itself to {set} Hz to follow this sweep")),
        "{t}"
    );
    assert_eq!(
        c.ok("sine.config", json!({})).await["config"],
        cfg,
        "the setup keeps its own"
    );

    c.ok("sine.arm", json!({})).await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    schema.assert_valid(&end, Some("sineState"));
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let used = end["tracking_set"]["hz"].as_f64().unwrap();
    assert!(used > 0.05, "set on the lag the station measured: {end}");
    let said = c
        .ok("sine.log", json!({}))
        .await
        .to_string()
        .contains(&format!("the tracking filter set itself to {used} Hz"));
    assert!(said, "the log says what it was set to");

    // One wide enough already is left alone.
    cfg["control"]["tracking"] = json!({"kind": "fixed", "hz": 40});
    let r = c.ok("sine.configure", json!({"config": cfg})).await;
    assert_eq!(r["derived"]["tracking"]["verdict"], "ok", "{r}");
    assert!(r["derived"]["tracking"].get("set_to").is_none(), "{r}");
    assert!(r["state"].get("tracking_set").is_none(), "{r}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_above_the_test_spec_is_confirmed_once_and_runs_the_scaled_profile() {
    let schema = Schema::load();
    let addr = serve(service(20.0, Duration::from_secs(5))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let at = |top: f64, scale: Value| {
        let mut v = config(
            json!({"kind": "dwell", "freq_hz": 200}),
            json!({"mode": "auto", "levels_db": [-6, top], "holds": [{"seconds": 2}, {"seconds": 4}]}),
        );
        v["profile"]["scale"] = scale;
        v
    };
    let reasons = |r: &Value| -> Vec<String> {
        r["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|w| w["reason"].as_str())
            .filter(|w| w.ends_with("_above_spec"))
            .map(str::to_owned)
            .collect()
    };

    let r = c
        .ok("sine.configure", json!({"config": at(0.0, Value::Null)}))
        .await;
    assert!(
        r["derived"].get("above_spec").is_none() && reasons(&r).is_empty(),
        "{r}"
    );
    assert!(r["state"].get("spec_scale_db").is_none(), "{r}");

    // A minus sign left out.
    let r = c
        .ok("sine.configure", json!({"config": at(3.0, Value::Null)}))
        .await;
    schema.assert_valid(&r, Some("sineConfigureResult"));
    assert_eq!(reasons(&r), ["level_above_spec"], "{r}");
    let above = r["derived"]["above_spec"].clone();
    assert_eq!(
        (&above["db"], &above["spec_peak_g"]),
        (&json!(3), &json!(0.2))
    );
    assert_eq!(above["peak_g"], 0.283);
    assert_eq!(above["question"], "Did you mean -3 dB?");

    // A spec scaled up: the run's profile is twice what was sent, and the sent one is kept.
    let sent = at(0.0, json!({"by": "peak_g", "value": 2}));
    let r = c
        .ok("sine.configure", json!({"config": sent.clone()}))
        .await;
    schema.assert_valid(&r, Some("sineConfigureResult"));
    assert_eq!(reasons(&r), ["scale_above_spec"], "{r}");
    let d = &r["derived"];
    assert_eq!(d["profile"]["peak_accel_g"], 0.4, "{r}");
    assert_eq!(d["scale"]["rows"][0]["spec_value"], 0.2, "{r}");
    assert_eq!(d["scale"]["rows"][0]["value"], 0.4, "{r}");
    assert_eq!(
        d["above_spec"]["message"],
        "This run goes to 0.4 g peak, 6.02 dB above the test spec of 0.2 g peak."
    );
    assert!(d["above_spec"].get("question").is_none(), "{r}");
    assert_eq!(r["state"]["spec_scale_db"], 6.021, "{r}");
    assert_eq!(c.ok("sine.config", json!({})).await["config"], sent);

    for method in ["sine.arm", "sine.start"] {
        let e = c.refused(method, json!({})).await;
        assert_eq!(e["reason"], "above_spec_unconfirmed", "{method}: {e}");
        assert_eq!(e["detail"]["above_spec"], d["above_spec"]);
    }
    let e = c
        .refused("sine.arm", json!({"above_spec_confirmed": "yes"}))
        .await;
    assert_eq!(e["detail"]["param"], "above_spec_confirmed", "{e}");
    let s = c
        .ok("sine.arm", json!({"above_spec_confirmed": true}))
        .await;
    assert_eq!(s["state"], "armed", "{s}");
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let top = lives(&c)
        .iter()
        .filter_map(|f| f["target"].as_f64())
        .fold(0.0, f64::max);
    assert!((top - 0.4).abs() < 1e-3, "held to {top} g");
    let log = c.ok("sine.log", json!({})).await;
    let said = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| {
            e["text"]
                .as_str()
                .is_some_and(|t| t.starts_with("confirmed by "))
        })
        .count();
    assert_eq!(said, 1, "{log}");

    // A new run of the same setup asks again.
    c.ok("sine.reset", json!({})).await;
    let e = c.refused("sine.start", json!({})).await;
    assert_eq!(e["reason"], "above_spec_unconfirmed", "{e}");
}

/// A limit channel that holds the drive down: the control plot shows the control under its
/// profile, and the control error plot shows the limit channel at its limit in its place.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_control_error_follows_an_active_limit() {
    an_active_limit_at(0.0).await;
}

/// The same 6 dB down: the bound is at full level and moves with the level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_active_limit_moves_with_the_level() {
    an_active_limit_at(-6.0).await;
}

async fn an_active_limit_at(level_db: f64) {
    let at_level = 10f64.powf(level_db / 20.0);
    let schema = support::schema::Schema::load();
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let t = c.ok("channels.get", json!({})).await;
    let mut rows = t["channels"].as_array().unwrap().clone();
    rows.push(row(3, "monitor", "Fixture"));
    c.ok(
        "channels.set",
        json!({"revision": t["revision"], "channels": rows}),
    )
    .await;
    c.ok(
        "sine.subscribe",
        json!({"rate_hz": 5, "plots": [{"id": "ctl", "quantity": "control"},
                                       {"id": "err", "quantity": "control_error"}]}),
    )
    .await;
    let mut cfg = config(
        json!({"kind": "sweep", "band_hz": [100, 800], "rate": {"law": "log", "oct_per_min": 8},
               "start_hz": 100, "direction": "up", "end": {"sweeps": 1}}),
        json!({"levels_db": [level_db], "full_level": {"sweeps": 1}}),
    );
    cfg["limits"]["channels"] = json!([{"channel": 3, "profile": {
        "rows": [{"freq_hz": 20, "quantity": "accel_g", "value": 2},
                 {"freq_hz": 250, "quantity": "accel_g", "value": 2},
                 {"freq_hz": 300, "quantity": "accel_g", "value": 0.1},
                 {"freq_hz": 500, "quantity": "accel_g", "value": 0.1},
                 {"freq_hz": 1600, "quantity": "accel_g", "value": 2},
                 {"freq_hz": 2000, "quantity": "accel_g", "value": 2}]}}]);
    c.ok("sine.configure", json!({ "config": cfg })).await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    let data = c.of_topic("sine.data");
    let e = data.last().unwrap();
    schema.assert_valid(e.data(), Some("sineData"));
    let dec = e.decoded.as_ref().unwrap();
    let view = |i: usize| &e.data()["plots"][i]["views"][0];
    let curve = |i: usize, name: &str| -> (Vec<f64>, Vec<f64>) {
        let all = view(i)["series"].as_array().unwrap();
        let s = all
            .iter()
            .find(|s| s["name"].as_str().unwrap().starts_with(name))
            .unwrap_or_else(|| panic!("no {name} in {all:?}"));
        let of = |k: &str| dec.array(&s[k]).unwrap().to_f64();
        (of("x"), of("y"))
    };
    let (f, held) = curve(1, "Active limit: Channel 3, Fixture");
    let (_, control) = curve(1, "Control");
    let (f_psd, amplitude) = curve(0, "Control");
    // clear of the limit's ends, where the sweep comes onto it and leaves it
    let inside = |f: f64| (310.0..=490.0).contains(&f);
    let on: Vec<f64> = (0..f.len())
        .filter(|k| inside(f[*k]))
        .map(|k| held[k])
        .collect();
    assert!(on.len() > 30, "{} points", on.len());
    assert!(
        on.iter().all(|e| e.abs() < 1.0),
        "the limit channel at its limit: {on:?}"
    );
    for k in 0..f.len() {
        assert!(
            held[k].is_nan() || control[k].is_nan(),
            "one curve a point, {} Hz",
            f[k]
        );
        // the first points are the engage, before the control has settled
        if (110.0..240.0).contains(&f[k]) {
            assert!(control[k].abs() < 1.5, "{} Hz: {} dB", f[k], control[k]);
        }
        // the last frame may come before the sweep's end: a point not reached has no error
        if f[k] > 700.0 {
            assert!(held[k].is_nan(), "{} Hz is clear of the limit", f[k]);
            assert!(
                control[k].is_nan() || control[k].abs() < 1.5,
                "{} Hz: {} dB",
                f[k],
                control[k]
            );
        }
    }
    for (f, a) in f_psd.iter().zip(&amplitude).filter(|(f, _)| inside(**f)) {
        assert!(
            *a < 0.15 * at_level,
            "the control plot shows it under: {a} g at {f} Hz"
        );
    }
    let labels: Vec<&str> = view(1)["regions"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|r| r["label"].as_str())
        .collect();
    assert_eq!(labels, ["Ch 3 Limit Active"]);
}

/// The aborts off at a level leave the run to go on past a band it cannot hold there, and on at
/// the next level they end it. Mutation: judge the aborts at every level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn aborts_off_at_the_first_level_leave_the_abort_to_the_next() {
    for (off, past_first) in [(json!([]), false), (json!([-12]), true)] {
        let addr = serve(service(0.0, Duration::from_secs(30))).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let mut cfg = sim1();
        cfg["profile"]["alarm_db"] = json!([0.005, 0.005]);
        cfg["profile"]["abort_db"] = json!([0.01, 0.01]);
        cfg["schedule"]["aborts_off_db"] = off;
        c.ok("sine.configure", json!({ "config": cfg })).await;
        c.ok("sine.start", json!({})).await;
        let end = finished(&mut c).await;
        let at = support::ended_by_a_band(&end);
        assert_eq!(at > -11.9, past_first, "ended at {at} dB: {}", end["end"]);
    }
}

/// Two limit channels: the frames name the one that holds the drive. An input the station reads
/// at the top of its range is marked on its row, in the alarms and in the log, and the run goes on.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_frames_name_the_limit_channel_that_holds_and_an_input_at_the_top_of_its_range() {
    let schema = Schema::load();
    let addr = serve(service(10.0, Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let t = c.ok("channels.get", json!({})).await;
    let mut rows = t["channels"].as_array().unwrap().clone();
    rows.push(row(3, "monitor", "Fixture"));
    rows.push(row(4, "monitor", "Article"));
    rows[2]["range_max"] = json!(0.05);
    c.ok(
        "channels.set",
        json!({"revision": t["revision"], "channels": rows}),
    )
    .await;
    let mut cfg = config(
        json!({"kind": "dwell", "freq_hz": 400, "end": {"seconds": 20}}),
        json!({"levels_db": [0], "full_level": {"seconds": 20}}),
    );
    let bound = |g: f64| {
        json!({"rows": [{"freq_hz": 20, "quantity": "accel_g", "value": g},
                        {"freq_hz": 2000, "quantity": "accel_g", "value": g}]})
    };
    cfg["limits"]["channels"] = json!([{"channel": 3, "profile": bound(0.15)},
                                       {"channel": 4, "profile": bound(0.1)}]);
    c.ok("sine.configure", json!({ "config": cfg })).await;
    c.ok("sine.start", json!({})).await;
    let end = finished(&mut c).await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    let states = c.of_topic("sine.state");
    assert!(
        states.iter().any(|e| e.data()["notch_channel"] == 4),
        "the state names it"
    );
    for e in &states {
        schema.assert_valid(e.data(), Some("sineState"));
    }
    let seen = lives(&c);
    for f in &seen {
        schema.assert_valid(f, Some("sineLive"));
    }
    let held: Vec<&Value> = seen
        .iter()
        .filter(|f| f["notch"] == true)
        .map(|f| &f["notch_channel"])
        .collect();
    assert!(
        held.len() > seen.len() / 2,
        "{} of {}",
        held.len(),
        seen.len()
    );
    assert!(held.iter().all(|ch| **ch == 4), "{held:?}");
    let last = seen.last().unwrap();
    let marked: Vec<&Value> = last["channels"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| &c["range_overload"])
        .collect();
    assert_eq!(marked, [&Value::Null, &json!(true), &Value::Null]);
    assert!(last["alarms"]
        .as_array()
        .unwrap()
        .contains(&json!({"kind": "range_overload", "channel": 3})));
    let log = c.ok("sine.log", json!({})).await;
    let said: Vec<String> = log_texts(&log)
        .into_iter()
        .filter(|t| t.contains("top of its range"))
        .collect();
    assert_eq!(
        said,
        ["channel 3 reached the top of its range (98 % of it at the station)"]
    );
}
