//! The protocol description against the golden requests: each one's params match
//! the definitions `schema/interface.json` names for its method, and replayed over
//! the wire on the simulator, every successful answer matches its result's
//! definitions (the test client checks each response it reads; `support::traffic`).
//!
//! The run is SIMULATED; nothing here is evidence about hardware.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Duration;
use support::{options, serve, traffic, Client};

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

/// The golden requests, by file name: `(method, params)`.
fn golden_requests() -> BTreeMap<String, (String, Value)> {
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
    let mut out = BTreeMap::new();
    for e in std::fs::read_dir(dir).unwrap() {
        let p = e.unwrap().path();
        let name = p.file_name().unwrap().to_string_lossy().into_owned();
        if !(name.starts_with("request_") && name.ends_with(".json")) {
            continue;
        }
        let v: Value = serde_json::from_str(&std::fs::read_to_string(&p).unwrap()).unwrap();
        let method = v["method"].as_str().unwrap().to_owned();
        out.insert(name, (method, v["params"].clone()));
    }
    out
}

#[test]
fn every_golden_request_matches_its_params_definitions() {
    let requests = golden_requests();
    assert!(
        requests.len() > 80,
        "only {} golden requests",
        requests.len()
    );
    let mut checked = 0;
    for (name, (method, params)) in &requests {
        match traffic::check_params(method, params) {
            Ok(true) => checked += 1,
            Ok(false) => {}
            Err(e) => panic!("{name}: the golden request is not described: {e}"),
        }
    }
    // The rest are the drive and project services' requests.
    eprintln!("golden requests checked against their params definitions: {checked}");
    assert!(checked >= 75, "only {checked} golden requests checked");
}

/// The order a family's verbs are replayed in: set up, subscribe, arm, run, the
/// rest, then stop.
fn rank(method: &str) -> u8 {
    let verb = method.rsplit('.').next().unwrap();
    match verb {
        "configure" | "setup" | "select" | "import" | "load" | "apply" | "set" => 0,
        "subscribe" => 1,
        "arm" => 2,
        "start" | "record" | "fire" => 3,
        "stop" | "abort" => 5,
        _ => 4,
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_golden_requests_replayed_on_the_simulator_are_described() {
    let mut families: BTreeMap<String, Vec<(String, Value)>> = BTreeMap::new();
    for (method, params) in golden_requests().into_values() {
        let family = method.split('.').next().unwrap().to_owned();
        families.entry(family).or_default().push((method, params));
    }
    let mut answered: BTreeMap<String, usize> = BTreeMap::new();
    let mut refused: BTreeMap<String, String> = BTreeMap::new();
    for (family, mut calls) in families {
        calls.sort_by_key(|(m, _)| rank(m));
        // A service of its own for each family, so one family's state does not
        // refuse the next one's verbs.
        let svc = Service::with_options(options(
            no_driver(),
            8.0,
            Duration::from_secs(30),
            Duration::from_secs(5),
        ));
        let addr = serve(svc).await;
        let mut c = Client::connect(addr).await;
        c.ok("session.claim", json!({"name": "Shell"})).await;
        c.ok("station.select", json!({"kind": "sim"})).await;
        for (method, params) in calls {
            // A dry run first where the verb has one: its answer is checked against
            // the dry-run result's definition.
            let has_dry_run = traffic::row(&method).is_some_and(|r| !r["dry_run_class"].is_null());
            let mut dry = params.clone();
            if let (true, Some(o)) = (has_dry_run, dry.as_object_mut()) {
                o.insert("dry_run".into(), Value::Bool(true));
                let r = c.call(&method, dry).await;
                if r.get("result").is_some() {
                    *answered.entry(format!("{method} (dry run)")).or_default() += 1;
                }
            }
            let r = c.call(&method, params).await;
            if r.get("result").is_some() {
                *answered.entry(method).or_default() += 1;
            } else {
                let mut why = r["error"].to_string();
                why.truncate(300);
                refused.insert(method, why);
            }
            c.pump(Duration::from_millis(50)).await;
        }
        drop(c);
        eprintln!("replayed the {family} golden requests");
    }
    eprintln!(
        "golden requests answered and checked: {} methods: {:?}",
        answered.len(),
        answered.keys().collect::<Vec<_>>()
    );
    eprintln!("golden requests refused in this order: {refused:?}");
    // Without the channel table each family's golden run sets up first, most runs
    // stop at configure; their dry runs, subscriptions and reads are still answered.
    assert!(
        answered.len() >= 35,
        "only {} methods answered",
        answered.len()
    );
}
