//! The pre-run checks on the wire and in the record: a run that holds for review
//! shows `feasibility.checks` in its state, and the same checks are one
//! `feasibility` entry in its run folder's log.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{options, serve, sim_config, Client};

const LONG: Duration = Duration::from_secs(300);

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

/// The log's pre-run checks entry: kind `feasibility` with the checks as data.
fn checks_entry(log: &[Value]) -> Value {
    let found: Vec<&Value> = log
        .iter()
        .filter(|e| e["kind"] == "feasibility" && e["data"]["checks"].is_array())
        .collect();
    assert_eq!(found.len(), 1, "one pre-run checks entry: {log:?}");
    found[0].clone()
}

fn codes(checks: &Value) -> Vec<String> {
    checks
        .as_array()
        .unwrap_or_else(|| panic!("checks is an array: {checks}"))
        .iter()
        .map(|c| c["code"].as_str().unwrap().to_owned())
        .collect()
}

/// A Random run held for review shows its checks: the lines its trust gate never
/// corrects (here a gain floor of 0.9 of the peak, which leaves most of the band
/// under it) and the drive headroom. The state carries them, the schema admits
/// them, and the record's log holds the same list.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_random_review_hold_shows_the_checks_and_the_record_keeps_them() {
    let schema = Schema::load();
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let mut config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    config["control"]["review_after_sysid"] = json!(true);
    config["control"]["trust_h_floor_frac"] = json!(0.9);
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    let review = c.wait_state("review", LONG).await;
    schema.assert_valid(&review, Some("randomState"));
    let checks = review["feasibility"]["checks"].clone();
    assert_eq!(
        codes(&checks),
        ["uncorrected_lines", "drive_headroom"],
        "{review}"
    );
    let lines = &checks[0];
    assert_eq!(lines["severity"], "warning", "{lines}");
    assert!(lines["values"]["lines"].as_u64().unwrap() > 0, "{lines}");
    assert_eq!(lines["values"]["gain_floor_frac"], 0.9, "{lines}");
    c.ok("random.proceed", json!({})).await;
    c.ok("random.stop", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    schema.assert_valid(&end, Some("randomState"));
    assert_eq!(end["feasibility"]["checks"], checks, "{end}");
    let log = record_log(&end);
    let entry = checks_entry(&log);
    assert_eq!(entry["data"]["checks"], checks, "{entry}");
    assert!(
        entry["text"]
            .as_str()
            .unwrap()
            .starts_with("pre-run checks: 1 warning."),
        "{entry}"
    );
}

fn row(index: u32, role: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": role,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": if units == "V" { 1000 } else { 100 },
        "range_max": if units == "V" { 10 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// Claim, select the simulator, one control and one drive.
async fn controller(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control"), row(2, "drive")]}),
    )
    .await;
}

/// The next `<module>.state` event in `state`.
async fn module_state(c: &mut Client, module: &str, state: &str) -> Value {
    let topic = format!("{module}.state");
    let i = c
        .wait_for(&format!("{topic} {state}"), LONG, |e| {
            e.topic() == topic && e.data()["state"] == state
        })
        .await;
    c.events[i].data().clone()
}

/// Stop a run held for review; its end carries the same checks, and its record's
/// log holds them once.
async fn stop_and_read_the_record(c: &mut Client, module: &str, checks: &Value) -> Value {
    c.ok(&format!("{module}.stop"), json!({})).await;
    let end = module_state(c, module, "finished").await;
    assert_eq!(&end["feasibility"]["checks"], checks, "{end}");
    let entry = checks_entry(&record_log(&end));
    assert_eq!(&entry["data"]["checks"], checks, "{entry}");
    end
}

/// A Sine sweep across a profile break where the target doubles: the check names
/// the break and the identification's predicted arrival, beside the drive
/// headroom.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sine_review_hold_names_the_profile_break_its_sweep_crosses() {
    let schema = Schema::load();
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let config = json!({
        "title": "Sine Across a Break",
        "profile": {"rows": [{"freq_hz": 250, "quantity": "accel_g", "value": 0.2},
                             {"freq_hz": 349.9, "quantity": "accel_g", "value": 0.2},
                             {"freq_hz": 350, "quantity": "accel_g", "value": 0.4},
                             {"freq_hz": 450, "quantity": "accel_g", "value": 0.4}]},
        "test": {"kind": "sweep", "band_hz": [300, 400],
                 "rate": {"law": "log", "oct_per_min": 6}, "start_hz": 300,
                 "direction": "up", "end": {"sweeps": 2}},
        "acquisition": {"fs_hz": 4096, "tick_ms": 20},
        "schedule": {"mode": "auto", "levels_db": [-6, 0], "per_level": {"sweeps": 1},
                     "full_level": {"sweeps": 1}},
        "identification": {"review": true},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    });
    c.ok("sine.configure", json!({ "config": config })).await;
    c.ok("sine.start", json!({})).await;
    let review = module_state(&mut c, "sine", "review").await;
    schema.assert_valid(&review, Some("sineState"));
    let checks = review["feasibility"]["checks"].clone();
    assert_eq!(
        codes(&checks),
        ["target_jump", "drive_headroom"],
        "{review}"
    );
    // At 6 octaves a minute the realized tick, 82 frames at 4096 Hz (20.02 ms, not
    // the 20 ms asked for), moves 0.49 Hz at 350 Hz. Read from 300 Hz on that
    // tick, the first sweep puts a tick at 349.96 Hz, inside the 0.1 Hz break, so
    // it crosses the break in two moves; the second crosses it down in one. On a
    // 20 ms tick the first sweep would cross in one.
    let jumps = checks[0]["values"]["jumps"].as_array().unwrap();
    assert_eq!(jumps.len(), 3, "{jumps:?}");
    let change = |j: &Value| j["target_change_db"].as_f64().unwrap();
    assert_eq!(jumps[0]["to_hz"], 349.96, "{jumps:?}");
    let up: f64 = jumps.iter().map(change).filter(|&x| x > 0.0).sum();
    let down: f64 = jumps.iter().map(change).filter(|&x| x < 0.0).sum();
    assert!((up - 6.0).abs() < 0.15, "{jumps:?}");
    assert!((down + 6.0).abs() < 0.15, "{jumps:?}");
    for j in jumps {
        let (a, b) = (j["from_hz"].as_f64().unwrap(), j["to_hz"].as_f64().unwrap());
        assert!(a.min(b) < 350.0 && a.max(b) >= 349.9, "{j}");
        assert!(j["arrival_db"].is_number(), "{j}");
    }
    stop_and_read_the_record(&mut c, "sine", &checks).await;
}

/// A band that starts under what the burst can drive at the rate: the review says so, as
/// the setup's own warning did, and never "no warnings".
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sine_review_hold_says_where_the_identification_starts_as_the_setup_did() {
    let schema = Schema::load();
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let config = json!({
        "title": "Sine Under the Identification",
        "profile": {"rows": [{"freq_hz": 10, "quantity": "accel_g", "value": 0.2},
                             {"freq_hz": 2000, "quantity": "accel_g", "value": 0.2}]},
        "test": {"kind": "sweep", "band_hz": [10, 2000],
                 "rate": {"law": "log", "oct_per_min": 6}, "start_hz": 10,
                 "direction": "up", "end": {"sweeps": 1}},
        "acquisition": {"fs_hz": 16384, "tick_ms": 20},
        "schedule": {"mode": "auto", "levels_db": [0], "per_level": {"sweeps": 1},
                     "full_level": {"sweeps": 1}},
        "identification": {"review": true},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    });
    let r = c.ok("sine.configure", json!({ "config": config })).await;
    let said = r["warnings"]
        .as_array()
        .and_then(|w| w.iter().find(|i| i["reason"] == "under_identification"))
        .unwrap_or_else(|| panic!("the setup warns: {r}"))["message"]
        .as_str()
        .unwrap()
        .to_owned();
    c.ok("sine.start", json!({})).await;
    let review = module_state(&mut c, "sine", "review").await;
    schema.assert_valid(&review, Some("sineState"));
    let checks = review["feasibility"]["checks"].clone();
    let headroom = checks
        .as_array()
        .and_then(|a| a.iter().find(|x| x["code"] == "drive_headroom"))
        .unwrap();
    assert_eq!(headroom["severity"], "warning", "{checks}");
    assert!(headroom["message"].as_str().unwrap().starts_with(&said));
    assert_eq!(headroom["values"]["identified_from_hz"], 16.384, "{checks}");
    stop_and_read_the_record(&mut c, "sine", &checks).await;
}

/// A Mixed Mode run with two fixed tones over the floor: their harmonics, sum,
/// difference and third-order products land on the floor's lines; at the assumed
/// distortion level the harmonics, sum and difference are past the floor's alarm
/// band and the third-order products are not.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_mixed_review_hold_names_the_tone_products_on_the_floor() {
    let schema = Schema::load();
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let tone = |id: &str, hz: f64| {
        json!({"id": id, "kind": "tone", "schedule": {"kind": "fixed", "freq_hz": hz},
               "amplitude_g": 0.5})
    };
    let config = json!({
        "title": "Mixed With Products",
        "parts": [
            {"id": "floor", "kind": "floor",
             "breakpoints": [{"freq_hz": 20, "psd_g2_hz": 0.0005},
                             {"freq_hz": 1000, "slope_db_oct": 0}]},
            tone("a", 100.0), tone("b", 160.0)
        ],
        "acquisition": {"fs_hz": 4096, "n_pts": 8192, "n_avg": 2, "tick_ms": 10},
        "schedule": {"mode": "manual", "levels": [{"db": -6, "dwell_s": 0}, {"db": 0}],
                     "full_level_s": 0},
        "control": {"pretest": {"averages": 2}, "floor_settle_s": 10, "part_ramp_s": 1,
                    "level_ramp_s": 1, "shutdown_ramp_s": 1},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    });
    let r = c.ok("mixed.configure", json!({ "config": config })).await;
    assert_eq!(r["state"]["state"], "configured", "{r}");
    c.ok("mixed.start", json!({})).await;
    let review = module_state(&mut c, "mixed", "review").await;
    schema.assert_valid(&review, Some("mixedState"));
    let checks = review["feasibility"]["checks"].clone();
    // The summed drive's headroom follows the products (its own test is in
    // mixed_sim_run.rs).
    assert_eq!(
        codes(&checks),
        ["tone_products", "drive_headroom"],
        "{review}"
    );
    assert_eq!(checks[0]["severity"], "warning", "{checks}");
    let products = checks[0]["values"]["products"].as_array().unwrap();
    let found: Vec<(f64, &str, bool)> = products
        .iter()
        .map(|p| {
            (
                p["hz"].as_f64().unwrap(),
                p["kind"].as_str().unwrap(),
                p["past_alarm"].as_bool().unwrap(),
            )
        })
        .collect();
    assert_eq!(
        found,
        [
            (40.0, "third_order", false),
            (60.0, "difference", true),
            (200.0, "harmonic", true),
            (220.0, "third_order", false),
            (260.0, "sum", true),
            (320.0, "harmonic", true)
        ],
        "{checks}"
    );
    stop_and_read_the_record(&mut c, "mixed", &checks).await;
}

/// The controller's own classical shock service: a half-sine whose energy the
/// simulator's identification covers. The check reports the coverage.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_classical_shock_review_hold_reports_the_pulse_coverage() {
    let schema = Schema::load();
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    o.shock_engine = None;
    o.mimo_driver = None;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let config = json!({
        "title": "Shock Coverage",
        "pulse": {"shape": "half_sine", "amplitude_g": 1, "duration_ms": 11},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "manual", "levels_db": [-12, 0], "pulses": [1, 1],
                     "advance": "on_pass", "max_pulses_per_level": 5},
        "spacing": {"cooling_s": 0.05, "settling_s": 0, "compute_s": 0},
        "identification": {"duration_s": 2, "nfft": 2048, "review": true},
        "limits": {"drive_vpk_ceiling": 2, "drive_vpk_abort": 3}
    });
    c.ok("shock.configure", json!({ "config": config })).await;
    c.ok("shock.start", json!({})).await;
    let review = module_state(&mut c, "shock", "review").await;
    schema.assert_valid(&review, Some("shockState"));
    let checks = review["feasibility"]["checks"].clone();
    assert_eq!(
        codes(&checks),
        ["pulse_coverage", "drive_headroom"],
        "{review}"
    );
    // The simulator's plant is smooth and the identification coherent across the
    // pulse's band: its energy is all on trusted lines.
    let coverage = checks[0]["values"]["coverage"].as_f64().unwrap();
    assert!(coverage > 0.95, "{checks}");
    assert_eq!(checks[0]["severity"], "info", "{checks}");
    stop_and_read_the_record(&mut c, "shock", &checks).await;
}

/// A pulse the station cannot play, 20 g for 11 ms on the simulator: the review says the volts it
/// needs and that the run will stop, and the run that goes on is still aborted before a pulse, at
/// the same volts.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_classical_shock_over_the_drive_abort_is_said_before_it_is_fired() {
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    o.shock_engine = None;
    o.mimo_driver = None;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let config = json!({
        "title": "Shock Over the Abort",
        "pulse": {"shape": "half_sine", "amplitude_g": 20, "duration_ms": 11},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "auto", "levels_db": [-12, 0], "pulses": [1, 1],
                     "advance": "on_pass", "max_pulses_per_level": 5},
        "spacing": {"cooling_s": 0.05, "settling_s": 0, "compute_s": 0},
        "identification": {"duration_s": 2, "nfft": 4096, "review": true},
        "limits": {"drive_vpk_ceiling": 9, "drive_vpk_abort": 10}
    });
    c.ok("shock.configure", json!({ "config": config })).await;
    c.ok("shock.start", json!({})).await;
    let review = module_state(&mut c, "shock", "review").await;
    let check = review["feasibility"]["checks"]
        .as_array()
        .unwrap()
        .iter()
        .find(|k| k["code"] == "drive_headroom")
        .unwrap_or_else(|| panic!("no drive_headroom at the review: {review}"))
        .clone();
    assert_eq!(check["severity"], "warning", "{check}");
    let words = check["message"].as_str().unwrap();
    assert!(words.contains("over the drive abort of 10 V"), "{words}");
    assert!(words.contains("before its first pulse"), "{words}");
    let predicted = check["values"]["predicted"].as_f64().unwrap();
    assert!(predicted > 30.0, "{check}");
    c.ok("shock.proceed", json!({})).await;
    let end = module_state(&mut c, "shock", "finished").await;
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    let said = end["end"]["message"].as_str().unwrap();
    let volts: f64 = said
        .split_whitespace()
        .find_map(|w| w.parse().ok())
        .unwrap_or_else(|| panic!("no volts in: {said}"));
    assert!((volts / predicted - 1.0).abs() < 0.01, "{said} / {check}");
}

/// An identification band that starts above most of the pulse's energy: the run
/// holds before any pulse, and its end gives the check's words, which name the
/// lines and what to change, not only the share (bench, 2026-12-13: the end read
/// "the pulse has content outside the correctable band" with no way forward).
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_classical_shock_held_at_identification_says_what_to_change() {
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    o.shock_engine = None;
    o.mimo_driver = None;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let config = json!({
        "title": "Shock Held",
        "pulse": {"shape": "half_sine", "amplitude_g": 1, "duration_ms": 11},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "manual", "levels_db": [-12, 0], "pulses": [1, 1],
                     "advance": "on_pass", "max_pulses_per_level": 5},
        "spacing": {"cooling_s": 0.05, "settling_s": 0, "compute_s": 0},
        "identification": {"duration_s": 2, "nfft": 1024, "band_hz": [300, 5000],
                           "review": true},
        "limits": {"drive_vpk_ceiling": 2, "drive_vpk_abort": 3}
    });
    c.ok("shock.configure", json!({ "config": config })).await;
    c.ok("shock.start", json!({})).await;
    let end = module_state(&mut c, "shock", "finished").await;
    assert_eq!(end["end"]["outcome"], "held", "{end}");
    let words = end["end"]["message"].as_str().unwrap();
    assert!(words.contains("The most uncovered energy is at"), "{words}");
    assert!(words.contains("Raise the identification drive"), "{words}");
    assert!(
        words.contains("choose a longer block (now 1024 points"),
        "{words}"
    );
}

/// The controller's own SRS service: the check reads every band centre against the
/// identification.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_srs_review_hold_reports_the_band_coverage() {
    let schema = Schema::load();
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    o.srs_engine = None;
    o.mimo_driver = None;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let config = json!({
        "title": "SRS Coverage",
        "target": {"kind": "flat", "accel_g": 2},
        "bands": {"f_lo_hz": 100, "f_hi_hz": 2000, "bands_per_octave": 3, "q": 10},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "manual", "levels_db": [-12, 0], "pulses": [1, 1],
                     "advance": "on_pass", "max_pulses_per_level": 5},
        "spacing": {"cooling_s": 0.05, "settling_s": 0, "compute_s": 0},
        "identification": {"nfft": 4096, "review": true},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    });
    c.ok("srs.configure", json!({ "config": config })).await;
    c.ok("srs.start", json!({})).await;
    let review = module_state(&mut c, "srs", "review").await;
    schema.assert_valid(&review, Some("srsState"));
    let checks = review["feasibility"]["checks"].clone();
    assert_eq!(
        codes(&checks),
        ["band_coverage", "drive_headroom"],
        "{review}"
    );
    // Third-octave centres from 100 Hz end at 2015.9 Hz, past the band's 2000 Hz
    // edge but on lines the identification measured: every band is covered.
    assert_eq!(checks[0]["values"]["bands"], 14, "{checks}");
    assert_eq!(checks[0]["severity"], "info", "{checks}");
    stop_and_read_the_record(&mut c, "srs", &checks).await;
}

/// Time waveform replication's review hold gives the reference's error floor beside the gate, and
/// the drive the program is predicted to ask for beside the ceiling, and says what the module's
/// own high-pass takes out of a waveform with content under it, as the setup said it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_twr_review_hold_gives_the_error_floor_and_the_predicted_drive() {
    let schema = Schema::load();
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    o.twr_engine = None;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let fs = 12_800.0;
    let mut text = String::new();
    for i in 0..12_800 {
        let t = i as f64 / fs;
        let v = 0.4 * (-t / 0.3).exp() * (2.0 * std::f64::consts::PI * 150.0 * t).sin()
            + 0.1 * (2.0 * std::f64::consts::PI * 2.0 * t).sin();
        text.push_str(&format!("{v}\n"));
    }
    let sha = c
        .ok(
            "twr.reference.import",
            json!({"text": text, "fs_hz": fs, "name": "field"}),
        )
        .await["reference"]["sha256"]
        .clone();
    let config = json!({
        "title": "TWR Review",
        "reference": {"sha256": sha},
        "identification": {"drive_vrms": 0.1, "duration_s": 2, "review": true},
        "schedule": {"mode": "manual", "levels_db": [-12, 0], "gate_pct": 40},
        "run": {"schedule": "loop", "count": 1},
        "limits": {"drive_vpk_ceiling": 5}
    });
    let setup = c.ok("twr.configure", json!({ "config": config })).await;
    c.ok("twr.start", json!({})).await;
    let review = module_state(&mut c, "twr", "review").await;
    schema.assert_valid(&review, Some("twrState"));
    let checks = review["feasibility"]["checks"].clone();
    assert_eq!(
        codes(&checks),
        ["error_floor", "drive_headroom", "reference_highpass"],
        "{review}"
    );
    assert_eq!(checks[0]["severity"], "info", "{checks}");
    let said = &checks[2];
    let at_setup = &setup["derived"]["highpass"];
    assert_eq!(said["severity"], "warning", "{checks}");
    assert_eq!(said["message"], at_setup["message"], "{checks}");
    assert_eq!(said["values"]["corner_hz"], 5, "{checks}");
    assert_eq!(said["values"]["rms"], at_setup["rms"], "{checks}");
    // 0.1 at 2 Hz beside the burst: a first-order filter at 5 Hz passes 0.37 of it
    let rms: Vec<f64> = serde_json::from_value(said["values"]["rms"].clone()).unwrap();
    let burst2 = 0.08 * 0.15 * (1.0 - (-2.0f64 / 0.3).exp());
    let expected = |low: f64| (burst2 + low * low / 2.0).sqrt();
    assert!((rms[0] / expected(0.1) - 1.0).abs() < 0.02, "{rms:?}");
    assert!((rms[1] / expected(0.0371) - 1.0).abs() < 0.03, "{rms:?}");
    stop_and_read_the_record(&mut c, "twr", &checks).await;
}
