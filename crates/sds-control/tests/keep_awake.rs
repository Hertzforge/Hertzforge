//! A calibration is live to the hold on the computer's idle sleep, as a run is. Alone in
//! its file: macOS lists a hold by process, and another test's run in this one would be
//! counted too. The holds of a test run are checked in `shutdown.rs`, on the built
//! service.
#![cfg(target_os = "macos")]

mod support;

use hertzforge_station::StationBuildError;
use sds_control::calibrate::bench::{Bench, Errors};
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::json;
use std::process::Command;
use std::time::{Duration, Instant};
use support::{options, serve, Client};

fn holds() -> usize {
    let out = Command::new("/usr/bin/pmset")
        .args(["-g", "assertions"])
        .output()
        .expect("macOS lists its sleep assertions");
    String::from_utf8_lossy(&out.stdout)
        .matches(&format!("on behalf of Process ID {}\n", std::process::id()))
        .count()
}

async fn wait_holds(want: usize, when: &str) {
    let deadline = Instant::now() + Duration::from_secs(5);
    while holds() != want {
        assert!(
            Instant::now() < deadline,
            "{when}: {} idle sleep holds, not {want}",
            holds()
        );
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_calibration_holds_idle_sleep_off_until_it_is_over() {
    let svc = Service::with_options(options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        1000.0,
        Duration::from_secs(60),
        Duration::from_secs(5),
    ));
    svc.set_calibration_bench(Some(Bench::new(Errors::default())));
    svc.start_background();
    let mut c = Client::connect(serve(svc).await).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok(
        "calibrate.configure",
        json!({"mode": "calibrate", "operator": "A. Operator", "ambient_c": 23.0}),
    )
    .await;
    wait_holds(0, "configured").await;
    // It waits for the operator's acknowledgment, live, until it is stopped.
    c.ok("calibrate.start", json!({})).await;
    wait_holds(1, "started").await;
    c.ok("calibrate.stop", json!({})).await;
    wait_holds(0, "stopped").await;
}
