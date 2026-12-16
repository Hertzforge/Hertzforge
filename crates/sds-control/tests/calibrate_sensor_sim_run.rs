//! Sensor calibration end to end through the wire on the simulated calibration
//! stack: a comparison with the channel swap and a remount walked to its record,
//! recovering the test gauge's injected sensitivity through an injected channel
//! mismatch; the record and the run folder where the state says; an interrupt
//! that leaves the drive at zero and asks the acknowledgment again; the loop's
//! refusal of a dead reference channel and of a level above the drive clamp,
//! each with the emergency stop and the drive bounded.

mod support;

use hertzforge_calibration::sensor::procedure::{third_octaves, REFERENCE_HZ};
use hertzforge_hal_sim::CalibrationStack;
use hertzforge_station::StationBuildError;
use sds_control::calibrate::sensor::{StackSeen, SIM_RATE_HZ};
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{options, serve, Client};

/// The stack runs far faster than real time.
const SPEED: f64 = 1000.0;
const WALK: Duration = Duration::from_secs(300);
/// The band the comparison here measures, narrowed to keep the test short.
const BAND: (f64, f64) = (80.0, 1000.0);
/// The test gauge's injected sensitivity, mV/g (the stack's default is 100).
const INJECTED_MV_PER_G: f64 = 97.3;

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

struct Rig {
    c: Client,
    svc: Arc<Service>,
    root: PathBuf,
}

async fn rig(stack: CalibrationStack) -> Rig {
    let o = options(
        no_driver(),
        SPEED,
        Duration::from_secs(60),
        Duration::from_secs(5),
    );
    let root = o.data_root.clone();
    let svc: Arc<Service> = Service::with_options(o);
    svc.set_sensor_calibration_stack(Some(stack));
    svc.start_background();
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    Rig { c, svc, root }
}

/// The stack with the test gauge's sensitivity injected, and channel B reading
/// 2 percent high, which the swap takes out.
fn injected_stack() -> CalibrationStack {
    let mut s = CalibrationStack::default();
    s.test.sensitivity_mv_per_g = INJECTED_MV_PER_G;
    s.channels[1].gain = 1.02;
    s
}

/// The reference's entry: a table at every frequency the plan measures, from the
/// simulated reference's exact response.
fn reference(stack: &CalibrationStack) -> Value {
    let mut hz = third_octaves(BAND.0, BAND.1);
    hz.push(REFERENCE_HZ);
    hz.sort_by(f64::total_cmp);
    hz.dedup();
    let points: Vec<Value> = hz
        .iter()
        .map(|&f| {
            let h = stack.reference.response_at(f, SIM_RATE_HZ);
            json!({"hz": f, "mv_per_g": h.norm() * 1000.0, "phase_deg": h.arg().to_degrees()})
        })
        .collect();
    json!({
        "make": "Generic",
        "model": "Generic 10 mV/g IEPE",
        "serial": "R-1",
        "reference_class": "reference_standard",
        "certificate": "C-1",
        "calibrated_on": "2026-06-01",
        "due_on": "2027-06-01",
        "sensitivity": points,
        "uncertainty": {"pct": 0.5, "distribution": {"kind": "normal", "k": 2.0}},
        "spec": "Generic 10 mV/g IEPE"
    })
}

fn configure(stack: &CalibrationStack, mode: &str, drive_limit_v: f64, remounts: u32) -> Value {
    let mut settings = json!({
        "band_hz": [BAND.0, BAND.1],
        "side_motion_pct": stack.side_motion.ratio * 100.0
    });
    if mode == "sensor_check" {
        // A check swaps at its one point only, so the swap's residual is entered.
        settings["swap_residual_pct"] = json!(0.1);
    }
    json!({
        "mode": mode,
        "operator": "Operator",
        "ambient_c": 22.0,
        "shaker": "simulated shaker",
        "sensor": {
            "make": "Generic",
            "model": "Generic 100 mV/g IEPE",
            "serial": "T-1",
            "interface": "iepe",
            "spec": "Generic 100 mV/g IEPE"
        },
        "reference": reference(stack),
        "mounting": {
            "arrangement": "stacked_on_reference",
            "torque_nm": 2.0,
            "adapter": "10-32 stud",
            "relative_motion_statement": "the test sensor is on the reference's top face"
        },
        "station": {"drive_limit_v": drive_limit_v},
        "options": {"channel_swap": true, "remounts": remounts, "blocks": 4},
        "settings": settings
    })
}

/// The state, once its `waiting` kind (or its `state`) is one of `kinds`.
async fn until(c: &mut Client, kinds: &[&str]) -> Value {
    let t0 = Instant::now();
    loop {
        let s = c.ok("calibrate.sensor.state", json!({})).await;
        let kind = s["waiting"]["kind"].as_str().unwrap_or("");
        let state = s["state"].as_str().unwrap_or("");
        if state != "measuring" && (kinds.contains(&kind) || kinds.contains(&state)) {
            return s;
        }
        assert!(t0.elapsed() < WALK, "waited for {kinds:?}: {s}");
        c.pump(Duration::from_millis(20)).await;
    }
}

async fn acknowledge(c: &mut Client) -> Value {
    let s = until(c, &["acknowledgment"]).await;
    c.ok(
        "calibrate.sensor.acknowledge",
        json!({"statements": s["waiting"]["statements"]}),
    )
    .await
}

/// Walks the run to its end as a person at the bench: the acknowledgment given
/// once, every connection, swap and remount confirmed, the measurements run, the
/// sensitivity accepted.
async fn walk(c: &mut Client) -> (Value, Vec<String>) {
    let mut seen = Vec::new();
    acknowledge(c).await;
    loop {
        let s = until(
            c,
            &[
                "connection",
                "swap",
                "remount",
                "nothing",
                "review",
                "acknowledgment",
                "finished",
                "failed",
                "aborted",
            ],
        )
        .await;
        let kind = s["waiting"]["kind"].as_str().unwrap_or("").to_owned();
        match (s["state"].as_str().unwrap_or(""), kind.as_str()) {
            ("finished" | "failed" | "aborted", _) => return (s, seen),
            (_, "connection" | "swap" | "remount") => {
                seen.push(kind.clone());
                c.ok("calibrate.sensor.confirm", json!({})).await;
            }
            (_, "nothing") => {
                c.ok("calibrate.sensor.run", json!({"all": true})).await;
            }
            (_, "review") => {
                seen.push(kind.clone());
                c.ok("calibrate.sensor.review", json!({"accept": true}))
                    .await;
            }
            _ => {
                let r = c.ok("calibrate.sensor.results", json!({})).await;
                panic!("the run asked for something the walk does not give: {s}\n{r}")
            }
        }
    }
}

/// Waits until the run folder's `run.json` says it is complete.
fn complete(folder: &Path) -> Value {
    let t0 = Instant::now();
    loop {
        if let Ok(t) = std::fs::read_to_string(folder.join("run.json")) {
            let v: Value = serde_json::from_str(&t).unwrap();
            if v["complete"] == true {
                return v;
            }
        }
        assert!(
            t0.elapsed() < Duration::from_secs(20),
            "the run folder never completed"
        );
        std::thread::sleep(Duration::from_millis(20));
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_comparison_with_the_swap_and_a_remount_recovers_the_injected_sensitivity() {
    let stack = injected_stack();
    let Rig { mut c, svc, root } = rig(stack.clone()).await;
    let schema = Schema::load();

    // Configured: nothing opened, and nothing measured before the acknowledgment.
    let s = c
        .ok(
            "calibrate.sensor.configure",
            configure(&stack, "comparison", 5.0, 1),
        )
        .await;
    schema.assert_valid(&s, Some("calibrateSensorState"));
    assert_eq!(s["state"], "configured", "{s}");
    assert_eq!(s["waiting"]["kind"], "acknowledgment", "{s}");
    assert_eq!(s["drive_limit_v"], 5.0, "{s}");
    let r = c.refused("calibrate.sensor.run", json!({})).await;
    assert_eq!(r["reason"], "run_refused", "{r}");
    assert_eq!(svc.sensor_calibration_seen().await.unwrap().opens, 0);

    let (end, seen) = walk(&mut c).await;
    schema.assert_valid(&end, Some("calibrateSensorState"));
    assert_eq!(end["state"], "finished", "{end}");
    assert!(seen.contains(&"swap".to_owned()), "{seen:?}");
    assert!(seen.contains(&"remount".to_owned()), "{seen:?}");
    assert!(seen.contains(&"review".to_owned()), "{seen:?}");

    // The simulated stack's channels were exchanged on the swap's confirmation,
    // and the drive was left at zero, under the clamp throughout.
    let st = svc.sensor_calibration_seen().await.unwrap();
    assert_eq!(st.swaps, 1, "{st:?}");
    assert_eq!(st.last_drive_v, 0.0, "{st:?}");
    assert!(st.max_drive_v > 0.0 && st.max_drive_v <= 5.0, "{st:?}");
    assert_eq!(st.emergency_stops, 0, "{st:?}");

    // The sensitivity found is the injected one, through a 2 percent mismatch.
    let truth = stack.test.response_at(REFERENCE_HZ, SIM_RATE_HZ).norm() * 1000.0;
    let found = end["record"]["sensitivity_mv_per_g"].as_f64().unwrap();
    assert!(
        (found / truth - 1.0).abs() < 0.002,
        "found {found} mV/g, truth {truth} mV/g"
    );
    assert_eq!(end["record"]["accepted"], true, "{end}");

    // The record, written once where the state says, in the simulator's folder.
    let path = PathBuf::from(end["record"]["path"].as_str().unwrap());
    assert_eq!(
        path.parent().unwrap(),
        root.join("calibration").join("sensors").join("simulated")
    );
    let text = std::fs::read_to_string(&path).unwrap();
    let back = hertzforge_calibration::sensor::SensorRecord::from_json(&text).unwrap();
    assert_eq!(back.record_id, end["record"]["record_id"].as_str().unwrap());
    assert!(back.channel_swap.is_some());

    // The run folder: the manifest, the timeline with the procedure's events, every
    // point with its per-block tones, the swap points, and the end.
    let folder = PathBuf::from(end["run_folder"].as_str().unwrap());
    let name = folder.file_name().unwrap().to_string_lossy().into_owned();
    assert!(
        name.ends_with("_calibrate_sensor_calibrate-sensor-0001"),
        "{name}"
    );
    let run = complete(&folder);
    assert_eq!(run["test"], "calibrate_sensor", "{run}");
    assert_eq!(run["source"], "SIM", "{run}");
    assert_eq!(run["sim"]["model"], "calibration-stack", "{run}");
    assert_eq!(
        run["sensor_record"]["record_id"], end["record"]["record_id"],
        "{run}"
    );
    let log = std::fs::read_to_string(folder.join("log.jsonl")).unwrap();
    let kinds: Vec<String> = log
        .lines()
        .map(|l| {
            serde_json::from_str::<Value>(l).unwrap()["kind"]
                .as_str()
                .unwrap()
                .to_owned()
        })
        .collect();
    assert!(kinds.iter().any(|k| k == "sensor_event"), "{kinds:?}");
    assert!(kinds.iter().any(|k| k == "step"), "{kinds:?}");
    let last: Value = serde_json::from_str(log.lines().last().unwrap()).unwrap();
    assert_eq!(last["kind"], "end", "{last}");
    assert_eq!(last["data"]["outcome"], "completed", "{last}");
    let results = c.ok("calibrate.sensor.results", json!({})).await;
    schema.assert_valid(&results, Some("calibrateSensorResultsResult"));
    let points = results["run_data"]["points"].as_array().unwrap().len();
    assert!(points > 10, "{points}");
    let lines = std::fs::read_to_string(folder.join("results").join("points.jsonl")).unwrap();
    assert_eq!(lines.lines().count(), points);
    let bin = std::fs::metadata(folder.join("results").join("points.bin")).unwrap();
    // Four blocks of two complex tones, in double-precision pairs, per point.
    assert_eq!(bin.len(), (points * 4 * 2 * 16) as u64);
    let swaps: Value = serde_json::from_str(
        &std::fs::read_to_string(folder.join("results").join("swap_points.json")).unwrap(),
    )
    .unwrap();
    assert!(
        !swaps["swap_points"].as_array().unwrap().is_empty(),
        "{swaps}"
    );
    let end_json: Value =
        serde_json::from_str(&std::fs::read_to_string(folder.join("end.json")).unwrap()).unwrap();
    assert_eq!(end_json["end"]["outcome"], "completed", "{end_json}");

    // Written once: the record is never replaced, and the run is over.
    let r = c.refused("calibrate.sensor.run", json!({})).await;
    assert_eq!(r["reason"], "run_refused", "{r}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_interrupt_leaves_the_drive_at_zero_and_asks_the_acknowledgment_again() {
    let stack = injected_stack();
    let Rig { mut c, svc, .. } = rig(stack.clone()).await;
    c.ok(
        "calibrate.sensor.configure",
        configure(&stack, "comparison", 5.0, 0),
    )
    .await;
    acknowledge(&mut c).await;
    until(&mut c, &["connection"]).await;
    c.ok("calibrate.sensor.confirm", json!({})).await;
    until(&mut c, &["nothing"]).await;
    c.ok("calibrate.sensor.run", json!({"all": true})).await;
    // Interrupted once the drive is up.
    let t0 = Instant::now();
    while svc.sensor_calibration_seen().await.unwrap().last_drive_v == 0.0 {
        assert!(t0.elapsed() < WALK, "nothing was driven");
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
    c.ok("calibrate.sensor.interrupt", json!({})).await;
    let s = until(&mut c, &["acknowledgment"]).await;
    assert_eq!(s["state"], "running", "{s}");
    assert_eq!(s["acknowledged"], false, "{s}");
    let st = svc.sensor_calibration_seen().await.unwrap();
    assert_eq!(st.last_drive_v, 0.0, "{st:?}");
    assert_eq!(st.emergency_stops, 0, "{st:?}");
    // Nothing is measured until a person acknowledges again.
    let r = c.refused("calibrate.sensor.run", json!({})).await;
    assert_eq!(r["reason"], "run_refused", "{r}");

    // An abort ends the run with no record.
    let s = c.ok("calibrate.sensor.abort", json!({})).await;
    assert_eq!(s["state"], "aborted", "{s}");
    assert!(s["record"].is_null(), "{s}");
}

/// After a refusal: the emergency stop was taken (the simulator's own ramp of
/// its output to zero), the station closed, and nothing more is written.
async fn stopped(svc: &Service) -> StackSeen {
    let st = svc.sensor_calibration_seen().await.unwrap();
    assert!(st.emergency_stops >= 1, "{st:?}");
    assert_eq!(st.closes, st.opens, "{st:?}");
    tokio::time::sleep(Duration::from_millis(200)).await;
    let later = svc.sensor_calibration_seen().await.unwrap();
    assert_eq!(later.nonzero_samples, st.nonzero_samples, "{later:?}");
    st
}

/// Runs the first measurement of a sensor check and returns the state after.
async fn first_measurement(c: &mut Client, stack: &CalibrationStack, limit_v: f64) -> Value {
    c.ok(
        "calibrate.sensor.configure",
        configure(stack, "sensor_check", limit_v, 0),
    )
    .await;
    acknowledge(c).await;
    until(c, &["connection"]).await;
    c.ok("calibrate.sensor.confirm", json!({})).await;
    until(c, &["nothing"]).await;
    c.ok("calibrate.sensor.run", json!({})).await;
    until(
        c,
        &["acknowledgment", "review", "finished", "failed", "aborted"],
    )
    .await
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_dead_reference_channel_is_refused_with_the_emergency_stop_and_the_drive_bounded() {
    let mut stack = injected_stack();
    stack.channels[0].gain = 0.0;
    let Rig { mut c, svc, .. } = rig(stack.clone()).await;
    let s = first_measurement(&mut c, &stack, 5.0).await;
    assert_eq!(s["state"], "running", "{s}");
    assert_eq!(s["waiting"]["kind"], "acknowledgment", "{s}");
    let r = c.ok("calibrate.sensor.results", json!({})).await;
    let log = r["log"].to_string();
    assert!(log.contains("read no tone"), "{log}");
    let st = stopped(&svc).await;
    // The drive was never raised past the first, small one into the dead channel.
    assert!(st.max_drive_v <= 0.1 + 1e-6, "{st:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_level_above_the_drive_clamp_is_refused_and_the_drive_stays_under_it() {
    let stack = injected_stack();
    let Rig { mut c, svc, .. } = rig(stack.clone()).await;
    // 1 g on the 10 mV/g reference needs about 1 V of drive on the stack.
    let s = first_measurement(&mut c, &stack, 0.2).await;
    assert_eq!(s["drive_limit_v"], 0.2, "{s}");
    assert_eq!(s["waiting"]["kind"], "acknowledgment", "{s}");
    let r = c.ok("calibrate.sensor.results", json!({})).await;
    let log = r["log"].to_string();
    assert!(log.contains("needs more drive than the clamp"), "{log}");
    let st = stopped(&svc).await;
    assert!(st.max_drive_v <= 0.2 + 1e-6, "{st:?}");
    assert!(
        st.max_drive_v > 0.1,
        "the loop did not reach the clamp: {st:?}"
    );

    // A drive limit above the absolute output limit is clamped to it.
    c.ok("calibrate.sensor.abort", json!({})).await;
    let s = c
        .ok(
            "calibrate.sensor.configure",
            configure(&stack, "sensor_check", 50.0, 0),
        )
        .await;
    assert_eq!(s["drive_limit_v"], 10.0, "{s}");
}
