//! A member of a test's configuration that nothing reads is said, never taken in silence:
//! refused by its path with the member it is a slip of, or, in a part of a saved setup a
//! screen sends back as it found it, a warning. What the protocol's own examples hold is
//! taken, and so is a null.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::time::Duration;
use support::{options, serve, Client};

fn service() -> std::sync::Arc<Service> {
    let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )));
    Service::with_options(options(
        scanner,
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    ))
}

/// The configuration of the protocol's example request of `module`.
fn example(module: &str) -> Value {
    let path = format!(
        "{}/../../schema/golden/request_{module}_configure.json",
        env!("CARGO_MANIFEST_DIR")
    );
    let text = std::fs::read_to_string(path).expect("the example");
    let mut config = serde_json::from_str::<Value>(&text).unwrap()["params"]["config"].clone();
    if config["feasibility"].is_null() {
        config["feasibility"] = example("sine")["feasibility"].clone();
    }
    config
}

/// `config` with the member at `path` (a list's number a step of its own) set to 1.
fn with(mut config: Value, path: &[&str], v: Value) -> Value {
    let (last, parents) = path.split_last().unwrap();
    let mut at = &mut config;
    for p in parents {
        at = match p.parse::<usize>() {
            Ok(i) => &mut at[i],
            Err(_) => &mut at[*p],
        };
    }
    at[*last] = v;
    config
}

/// The answer to a dry run of `config`, which may hold what the protocol does not describe.
async fn dry_run(c: &mut Client, module: &str, config: Value) -> Value {
    let params = json!({"config": config, "dry_run": true});
    let id = c
        .send_off_description(&format!("{module}.configure"), params)
        .await;
    let answer = c.answer(id, Duration::from_secs(60)).await;
    answer.unwrap_or_else(|| panic!("no answer to {module}.configure"))
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_misspelled_member_is_refused_by_name_in_every_module() {
    let mut c = Client::connect(serve(service()).await).await;
    // module, where it is put, the path it is refused at, the member meant
    let cases: [(&str, &[&str], &str, &str); 12] = [
        (
            "random",
            &["control", "drive_abort_vrm"],
            "config.control.drive_abort_vrm",
            "drive_abort_vrms",
        ),
        (
            "random",
            &["limits", "0", "rows", "1", "cieling"],
            "config.limits[0].rows[1].cieling",
            "ceiling",
        ),
        (
            "sine",
            &["limits", "kinematic_moniter"],
            "config.limits.kinematic_moniter",
            "kinematic_monitor",
        ),
        (
            "sine",
            &["profile", "abort_dB_"],
            "config.profile.abort_dB_",
            "abort_db",
        ),
        (
            "mixed",
            &["exclusion_Hz"],
            "config.exclusion_Hz",
            "exclusion_hz",
        ),
        (
            "mixed",
            &["control", "drive_abort_vrm"],
            "config.control.drive_abort_vrm",
            "drive_abort_vrms",
        ),
        (
            "shock",
            &["limits", "peak_accel"],
            "config.limits.peak_accel",
            "peak_accel_g",
        ),
        (
            "shock",
            &["standard", "overshot_abort"],
            "config.standard.overshot_abort",
            "overshoot_abort",
        ),
        (
            "srs",
            &["limits", "peak_accel"],
            "config.limits.peak_accel",
            "peak_accel_g",
        ),
        (
            "srs",
            &["envelope", "abort_dbs"],
            "config.envelope.abort_dbs",
            "abort_db",
        ),
        (
            "twr",
            &["schedule", "max_iteration"],
            "config.schedule.max_iteration",
            "max_iterations",
        ),
        ("twr", &["adaptations"], "config.adaptations", "adaptation"),
    ];
    for (module, at, param, meant) in cases {
        let config = with(example(module), at, json!(1));
        let r = dry_run(&mut c, module, config).await;
        let e = &r["error"];
        assert_eq!(e["reason"], "bad_params", "{param}: {e}");
        assert_eq!(e["detail"]["param"], param, "{e}");
        let words = e["message"].as_str().unwrap();
        assert!(
            words.contains(&format!("did you mean \"{meant}\"?")),
            "{words}"
        );
        // Null is the default asked for, as it is of a member that is read.
        let config = with(example(module), at, Value::Null);
        let r = dry_run(&mut c, module, config).await;
        assert!(r["error"].is_null(), "{param} null: {}", r["error"]);
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_member_a_screen_carries_through_is_a_warning() {
    let mut c = Client::connect(serve(service()).await).await;
    let cases: [(&str, &[&str], &str); 6] = [
        (
            "random",
            &["feasibility", "moving_mass_lb", "test_artical"],
            "feasibility.moving_mass_lb.test_artical",
        ),
        (
            "sine",
            &["limits", "notch", "drive_flor"],
            "limits.notch.drive_flor",
        ),
        (
            "mixed",
            &["control", "law_guards", "tones", "max_step_dbs"],
            "control.law_guards.tones.max_step_dbs",
        ),
        (
            "shock",
            &["limits", "monitors", "0", "peak_cieling"],
            "limits.monitors[0].peak_cieling",
        ),
        (
            "srs",
            &["limits", "kinematic", "accel"],
            "limits.kinematic.accel",
        ),
        (
            "twr",
            &["limits", "drive_vrms_limits"],
            "limits.drive_vrms_limits",
        ),
    ];
    for (module, at, field) in cases {
        let strays = |r: &Value| -> Vec<Value> {
            r["result"]["warnings"]
                .as_array()
                .unwrap()
                .iter()
                .filter(|w| w["reason"] == "member_unknown")
                .cloned()
                .collect()
        };
        let plain = dry_run(&mut c, module, example(module)).await;
        assert!(strays(&plain).is_empty(), "{module}: {plain}");
        let config = with(example(module), at, json!(1));
        let r = dry_run(&mut c, module, config).await;
        let found = strays(&r);
        assert_eq!(found.len(), 1, "{module}: {r}");
        assert_eq!(found[0]["field"], field);
        let words = found[0]["message"].as_str().unwrap();
        assert!(words.starts_with("Not in force:"), "{words}");
    }
}
