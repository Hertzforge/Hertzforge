//! Who and what a Sine or Random run's log credits: an end no person sent (the
//! schedule completing, a protection) has `by` null, and the review hold's proceed
//! names the seat holder that sent it, as the session names it.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use support::{assert_sent_by, options, serve, sim_config, Client};

const LONG: Duration = Duration::from_secs(300);

/// What the session calls a seat holder that claimed as `name`.
const AGENT: &str = "Bench agent";
const AGENT_SEAT: &str = "Bench agent (controller)";

fn service() -> std::sync::Arc<Service> {
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    o.record.stream_buffer_s = 120.0;
    Service::with_options(o)
}

fn read_json(path: &Path) -> Value {
    let text = std::fs::read_to_string(path).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    serde_json::from_str(&text).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

/// The run folder's log once the record is complete.
fn record_log(end: &Value) -> Vec<Value> {
    let folder = PathBuf::from(end["record"]["folder"].as_str().expect("the record folder"));
    let t0 = Instant::now();
    while !(folder.join("end.json").is_file()
        && read_json(&folder.join("run.json"))["complete"] == true)
    {
        assert!(
            t0.elapsed() < LONG,
            "the record of {} did not complete",
            folder.display()
        );
        std::thread::sleep(Duration::from_millis(20));
    }
    std::fs::read_to_string(folder.join("log.jsonl"))
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

/// The log entry that ends the run: the one whose data carries the outcome.
fn end_entry(log: &[Value], outcome: &str) -> Value {
    log.iter()
        .rev()
        .find(|e| e["data"]["outcome"] == outcome && e["data"].get("by").is_some())
        .unwrap_or_else(|| panic!("no {outcome} end in the log: {log:?}"))
        .clone()
}

/// No entry credits a person or a stop command with an end nobody sent. The seat
/// holder is named only by what it sent: an arm's acknowledgement.
fn credits_nobody(log: &[Value]) {
    for e in log {
        let t = e["text"].as_str().unwrap_or_default();
        assert!(
            !t.contains("operator stop") && !t.contains("the operator"),
            "an entry credits a stop nobody sent: {t}"
        );
        if e["kind"] != "override" {
            assert!(
                !t.contains("Shell"),
                "an entry credits a stop nobody sent: {t}"
            );
        }
    }
}

fn sine_row(index: u32, role: &str, description: &str) -> Value {
    let drive = role == "drive";
    json!({
        "index": index, "enabled": true, "description": description, "role": role,
        "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": if drive { "V" } else { "g" },
        "sensitivity_mv_per_eu": if drive { 1000 } else { 100 },
        "range_max": if drive { 10 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

async fn sine_seat(c: &mut Client, name: &str) {
    c.ok("session.claim", json!({ "name": name })).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [sine_row(1, "control", "Control"),
                                             sine_row(2, "drive", "Shaker")]}),
    )
    .await;
}

/// A short sweep, two levels, no review hold unless `review`.
fn sine_config(review: bool) -> Value {
    json!({
        "title": "Attributed Sine",
        "profile": {"rows": [{"freq_hz": 250, "quantity": "accel_g", "value": 0.2},
                             {"freq_hz": 450, "quantity": "accel_g", "value": 0.2}]},
        "test": {"kind": "sweep", "band_hz": [300, 400],
                 "rate": {"law": "log", "oct_per_min": 6}, "start_hz": 300,
                 "direction": "up", "end": {"sweeps": 2}},
        "acquisition": {"fs_hz": 4096, "tick_ms": 20},
        "schedule": {"mode": "auto", "levels_db": [-6, 0], "per_level": {"sweeps": 1},
                     "full_level": {"sweeps": 1}},
        "identification": {"review": review},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    })
}

async fn sine_state(c: &mut Client, state: &str) -> Value {
    let i = c
        .wait_for(&format!("sine.state {state}"), LONG, |e| {
            e.topic() == "sine.state" && e.data()["state"] == state
        })
        .await;
    c.events[i].data().clone()
}

/// A Sine run that completes its schedule ends with `by` null, and nothing in its
/// log says an operator stopped it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sine_schedule_completion_is_credited_to_nobody() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    sine_seat(&mut c, "Shell").await;
    c.ok("sine.configure", json!({"config": sine_config(false)}))
        .await;
    c.ok("sine.start", json!({})).await;
    let end = sine_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    let log = record_log(&end);
    let last = end_entry(&log, "completed");
    assert_eq!(last["data"]["by"], Value::Null, "{last}");
    credits_nobody(&log);
}

/// A Sine protection abort (the shaker's displacement limit, the kinematic abort)
/// ends with `by` null and the protection named in the end.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sine_protection_abort_is_credited_to_nobody() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    sine_seat(&mut c, "Shell").await;
    let mut cfg = sine_config(false);
    // The simulated Sine sim-4 case: 0.2 g at 20 Hz is about 0.0098 in of travel
    // peak to peak, past the shaker's 0.008 in.
    cfg["profile"] = json!({"rows": [{"freq_hz": 20, "quantity": "accel_g", "value": 0.2},
                                     {"freq_hz": 2000, "quantity": "accel_g", "value": 0.2}]});
    cfg.as_object_mut().unwrap().remove("acquisition");
    cfg["test"] = json!({"kind": "dwell", "freq_hz": 20, "end": {"seconds": 60}});
    cfg["schedule"] = json!({"mode": "auto", "levels_db": [-12, -6, 0],
                             "per_level": {"seconds": 5}, "full_level": {"seconds": 5}});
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
    c.ok("sine.configure", json!({ "config": cfg })).await;
    let e = c.refused("sine.arm", json!({})).await;
    assert_eq!(e["reason"], "feasibility_exceeded");
    c.ok(
        "sine.arm",
        json!({"override_ack": "a displacement abort is the test"}),
    )
    .await;
    c.ok("sine.start", json!({})).await;
    let end = sine_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "aborted", "{}", end["end"]);
    assert_eq!(end["end"]["trip"]["kind"], "kinematic", "{}", end["end"]);
    let log = record_log(&end);
    let last = end_entry(&log, "aborted");
    assert_eq!(last["data"]["by"], Value::Null, "{last}");
    credits_nobody(&log);
    // The acknowledgement names the seat holder whose words it carries.
    let ack = log
        .iter()
        .find(|e| e["kind"] == "override")
        .unwrap_or_else(|| panic!("no acknowledgement in the log: {log:?}"));
    assert_eq!(
        ack["text"], "acknowledgement from Shell (controller): a displacement abort is the test",
        "{ack}"
    );
    // The arm's acknowledgement is logged before the run folder opens; its data
    // reaches the folder with it.
    assert_eq!(ack["data"]["what"], "feasibility_exceeded", "{ack}");
    assert_eq!(ack["data"]["by"], "Shell (controller)", "{ack}");
}

/// The proceed from Sine's review hold names the seat holder that sent it: here an
/// agent client, never "the operator".
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sine_proceed_names_the_agent_that_sent_it() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    sine_seat(&mut c, AGENT).await;
    c.ok("sine.configure", json!({"config": sine_config(true)}))
        .await;
    c.ok("sine.start", json!({})).await;
    sine_state(&mut c, "review").await;
    c.ok("sine.proceed", json!({})).await;
    let end = sine_state(&mut c, "finished").await;
    let log = record_log(&end);
    let proceed = log
        .iter()
        .find(|e| e["data"]["action"] == "proceed")
        .unwrap_or_else(|| panic!("no proceed in the log: {log:?}"));
    assert_eq!(
        proceed["text"],
        format!("{AGENT_SEAT} reviewed the identification and proceeded"),
        "{proceed}"
    );
    assert_eq!(proceed["data"]["by"], AGENT_SEAT, "{proceed}");
}

/// Claim as `name`, select the simulator, and configure Random with `config`.
async fn random_seat(c: &mut Client, name: &str, config: Value) {
    c.ok("session.claim", json!({ "name": name })).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok("random.configure", json!({ "config": config })).await;
}

/// A Random run that completes its schedule ends with `by` null.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_random_completion_is_credited_to_nobody() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    let config = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0);
    random_seat(&mut c, "Shell", config).await;
    c.ok("random.start", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let log = record_log(&end);
    let last = end_entry(&log, "completed");
    assert_eq!(last["data"]["by"], Value::Null, "{last}");
    credits_nobody(&log);
}

/// A Random protection abort (a kinematic limit during identification) ends with
/// `by` null.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_random_protection_abort_is_credited_to_nobody() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let t = c.ok("channels.get", json!({})).await;
    let mut rows = t["channels"].as_array().unwrap().clone();
    rows[0]["abort"]["accel_g"] = json!(0.5);
    c.ok(
        "channels.set",
        json!({"revision": t["revision"], "channels": rows}),
    )
    .await;
    let config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    let log = record_log(&end);
    let last = end_entry(&log, "aborted");
    assert_eq!(last["data"]["by"], Value::Null, "{last}");
    credits_nobody(&log);
}

/// The proceed from Random's review hold names the seat holder that sent it, and a
/// stop it sends is credited to it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_random_proceed_and_stop_name_the_agent_that_sent_them() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    let mut config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    config["control"]["review_after_sysid"] = json!(true);
    random_seat(&mut c, AGENT, config).await;
    c.ok("random.start", json!({})).await;
    c.wait_state("review", LONG).await;
    c.ok("random.proceed", json!({})).await;
    c.ok("random.mode", json!({"mode": "auto"})).await;
    c.ok("random.stop", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
    let log = record_log(&end);
    let proceed = log
        .iter()
        .find(|e| e["data"]["action"] == "proceed")
        .unwrap_or_else(|| panic!("no proceed in the log: {log:?}"));
    assert_eq!(
        proceed["text"],
        format!("{AGENT_SEAT} reviewed system identification and proceeded"),
        "{proceed}"
    );
    assert_eq!(proceed["data"]["by"], AGENT_SEAT, "{proceed}");
    let last = end_entry(&log, "operator_stop");
    assert_eq!(last["data"]["by"], AGENT_SEAT, "{last}");
    // The start (its arm) and the mode change name it too.
    assert_sent_by(
        &log,
        &[("action", "arm"), ("action", "start"), ("action", "mode")],
        AGENT_SEAT,
    );
}
