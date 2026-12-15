//! Station calibration end to end through the wire on the simulated calibration
//! bench: nothing opened or driven before the acknowledgment, a calibration
//! walked to its record with the corrections the bench's errors call for, a
//! verification and a quick check, a stop and an abort that leave the station at
//! zero, and the refusals made before a run starts.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::calibrate::bench::{Bench, Errors};
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::{options, serve, Client};

/// The bench runs far faster than real time.
const SPEED: f64 = 1000.0;
const WALK: Duration = Duration::from_secs(240);

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

struct Rig {
    c: Client,
    bench: Bench,
    root: PathBuf,
}

async fn rig() -> Rig {
    let o = options(
        no_driver(),
        SPEED,
        Duration::from_secs(60),
        Duration::from_secs(5),
    );
    let root = o.data_root.clone();
    let svc: Arc<Service> = Service::with_options(o);
    let bench = Bench::new(Errors::default());
    svc.set_calibration_bench(Some(bench.clone()));
    svc.start_background();
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    Rig { c, bench, root }
}

/// The state, once its `waiting` (or its `state` when over) is one of `kinds`.
async fn until(c: &mut Client, kinds: &[&str]) -> Value {
    let t0 = Instant::now();
    loop {
        let s = c.ok("calibrate.state", json!({})).await;
        let kind = s["waiting"]["kind"].as_str().unwrap_or("");
        let state = s["state"].as_str().unwrap_or("");
        if kinds.contains(&kind) || kinds.contains(&state) {
            return s;
        }
        assert!(t0.elapsed() < WALK, "waited for {kinds:?}: {s}");
        c.pump(Duration::from_millis(20)).await;
    }
}

fn statements(s: &Value) -> Value {
    s["waiting"]["statements"].clone()
}

/// Walks a started run to its end: every connection confirmed, every review
/// answered with `accept`. The acknowledgment is the caller's, once.
async fn walk(c: &mut Client, accept: bool) -> Value {
    loop {
        let s = until(
            c,
            &[
                "connection",
                "review",
                "acknowledgment",
                "limits",
                "finished",
                "failed",
                "stopped",
                "aborted",
            ],
        )
        .await;
        match (s["state"].as_str(), s["waiting"]["kind"].as_str()) {
            (Some("finished" | "failed" | "stopped" | "aborted"), _) => return s,
            (_, Some("connection")) => {
                c.ok("calibrate.confirm", json!({})).await;
            }
            (_, Some("review")) => {
                c.ok("calibrate.review", json!({"accept": accept})).await;
            }
            (_, Some("finished")) => {
                c.pump(Duration::from_millis(20)).await;
            }
            _ => {
                let log = c.ok("calibrate.log", json!({})).await;
                panic!("the run asked for something the walk does not give: {s}\n{log}")
            }
        }
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_calibration_drives_nothing_before_the_acknowledgment_and_writes_its_record() {
    let Rig { mut c, bench, root } = rig().await;
    let plan = c.ok("calibrate.plan", json!({"mode": "calibrate"})).await;
    assert!(
        plan["plan"]["steps"].as_array().unwrap().len() > 10,
        "{plan}"
    );
    assert_eq!(plan["station"]["kind"], "sim");

    // Refused before it is configured, and without an operator.
    let e = c.refused("calibrate.start", json!({})).await;
    assert_eq!(e["reason"], "not_configured", "{e}");
    let e = c
        .refused("calibrate.configure", json!({"mode": "calibrate"}))
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");

    bench.allow_drive(false);
    c.ok(
        "calibrate.configure",
        json!({"mode": "calibrate", "operator": "A. Operator", "ambient_c": 23.0}),
    )
    .await;
    c.ok("calibrate.start", json!({})).await;
    let s = until(&mut c, &["acknowledgment"]).await;
    // Waiting on the acknowledgment: the station has not even been opened.
    c.pump(Duration::from_millis(200)).await;
    let seen = bench.seen();
    assert_eq!(seen.opens, 0, "{seen:?}");
    assert_eq!(seen.forbidden_samples, 0, "{seen:?}");
    // A wrong statement is refused, and still nothing is opened.
    let e = c
        .refused(
            "calibrate.acknowledge",
            json!({"statements": ["Calibration is about to start."]}),
        )
        .await;
    assert_eq!(e["reason"], "not_acknowledged", "{e}");
    assert_eq!(bench.seen().opens, 0);

    bench.allow_drive(true);
    c.ok(
        "calibrate.acknowledge",
        json!({"statements": statements(&s)}),
    )
    .await;
    let end = walk(&mut c, true).await;
    assert_eq!(end["state"], "finished", "{end}");
    let record = &end["record"];
    let path = PathBuf::from(record["path"].as_str().unwrap());
    if record["passed"] != true {
        let r: Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        for p in r["points"].as_array().unwrap() {
            let m = if p["as_left"].is_object() {
                &p["as_left"]
            } else {
                &p["as_found"]
            };
            if m["verdict"] != "pass" {
                eprintln!(
                    "FAIL {} {} {} {}",
                    p["channel"]["channel"], p["quantity"], p["nominal"], m
                );
            }
        }
    }
    assert_eq!(record["passed"], true, "{end}");
    // A simulated station's record is kept apart from the hardware's.
    assert!(
        path.starts_with(root.join("calibration").join("simulated")),
        "{path:?}"
    );
    let text = std::fs::read_to_string(&path).unwrap();
    let r: Value = serde_json::from_str(&text).unwrap();
    assert_eq!(r["kind"], "calibration");
    assert_eq!(r["operator"], "A. Operator");
    assert!(r["acknowledgment"]["statements"].as_array().unwrap().len() == 2);
    // The corrections undo the bench's errors: output 0 puts out 1.003 per volt,
    // so its gain correction is about 1.003, and so on.
    let errors = Errors::default();
    let corr = r["corrections"].as_array().unwrap();
    assert_eq!(
        corr.len(),
        errors.outputs.len() + errors.inputs.len(),
        "{r}"
    );
    for k in corr {
        let ch = k["channel"]["channel"].as_str().unwrap();
        let i: usize = ch[2..].parse().unwrap();
        let e = if ch.starts_with("ao") {
            errors.outputs[i]
        } else {
            errors.inputs[i]
        };
        let g = k["correction"]["gain"].as_f64().unwrap();
        let o = k["correction"]["offset_v"].as_f64().unwrap();
        assert!((g - e.gain).abs() < 2e-4, "{ch}: gain {g} for {}", e.gain);
        assert!(
            (o - e.offset_v).abs() < 2e-4,
            "{ch}: offset {o} for {}",
            e.offset_v
        );
    }
    // Every point has an as-left that passes.
    for p in r["points"].as_array().unwrap() {
        assert!(p["as_left"].is_object(), "{p}");
    }
    // The run ended with the station closed by its ramp, never its emergency stop.
    let seen = bench.seen();
    assert_eq!(seen.emergency_stops, 0, "{seen:?}");
    assert!(seen.max_drive_v <= 10.0, "{seen:?}");
    let list = c.ok("calibrate.records", json!({})).await;
    assert_eq!(list["simulated"].as_array().unwrap().len(), 1, "{list}");
    assert!(list["records"].as_array().unwrap().is_empty(), "{list}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn declined_corrections_leave_a_record_that_does_not_pass() {
    let Rig { mut c, .. } = rig().await;
    c.ok(
        "calibrate.configure",
        json!({"mode": "calibrate", "operator": "A. Operator"}),
    )
    .await;
    c.ok("calibrate.start", json!({})).await;
    let s = until(&mut c, &["acknowledgment"]).await;
    c.ok(
        "calibrate.acknowledge",
        json!({"statements": statements(&s)}),
    )
    .await;
    let end = walk(&mut c, false).await;
    assert_eq!(end["state"], "finished", "{end}");
    // The bench's errors are a few times the specification: as found fails, and
    // with nothing corrected, nothing changes.
    assert_eq!(end["record"]["passed"], false, "{end}");
    let r: Value = serde_json::from_str(
        &std::fs::read_to_string(end["record"]["path"].as_str().unwrap()).unwrap(),
    )
    .unwrap();
    assert!(r["corrections"].as_array().unwrap().is_empty(), "{r}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_quick_check_needs_no_acknowledgment_drives_at_most_one_volt_and_writes_no_record() {
    let Rig { mut c, bench, root } = rig().await;
    c.ok("calibrate.configure", json!({"mode": "quick_check"}))
        .await;
    c.ok("calibrate.start", json!({})).await;
    let end = walk(&mut c, true).await;
    assert_eq!(end["state"], "finished", "{end}");
    assert!(end["record"].is_null(), "{end}");
    let seen = bench.seen();
    // One volt at the node, through an output whose gain is a little over one.
    assert!(seen.max_drive_v <= 1.0 + 1e-6, "{seen:?}");
    assert!(!root.join("calibration").join("simulated").exists());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_ramps_to_zero_and_an_abort_takes_the_emergency_stop() {
    for abort in [false, true] {
        let Rig { mut c, bench, .. } = rig().await;
        c.ok(
            "calibrate.configure",
            json!({"mode": "verify", "operator": "B"}),
        )
        .await;
        c.ok("calibrate.start", json!({})).await;
        let s = until(&mut c, &["acknowledgment"]).await;
        c.ok(
            "calibrate.acknowledge",
            json!({"statements": statements(&s)}),
        )
        .await;
        until(&mut c, &["connection"]).await;
        c.ok("calibrate.confirm", json!({})).await;
        until(&mut c, &["measuring"]).await;
        // Other modules are refused while a calibration runs.
        let e = c.refused("playback.start", json!({})).await;
        assert!(
            e["reason"] == "run_active" || e["reason"] == "not_configured",
            "{e}"
        );
        let s = c
            .ok(
                if abort {
                    "calibrate.abort"
                } else {
                    "calibrate.stop"
                },
                json!({}),
            )
            .await;
        assert!(s["state"].is_string());
        let end = until(&mut c, &["stopped", "aborted"]).await;
        assert_eq!(
            end["state"],
            if abort { "aborted" } else { "stopped" },
            "{end}"
        );
        assert!(end["record"].is_null(), "{end}");
        let seen = bench.seen();
        assert!(seen.opens >= 1);
        if abort {
            assert!(seen.emergency_stops >= 1, "{seen:?}");
        } else {
            assert_eq!(seen.emergency_stops, 0, "{seen:?}");
        }
        // Over, it is cleared, and a new one may be configured.
        c.ok("calibrate.clear", json!({})).await;
        let s = c.ok("calibrate.state", json!({})).await;
        assert_eq!(s["state"], "none");
    }
}
