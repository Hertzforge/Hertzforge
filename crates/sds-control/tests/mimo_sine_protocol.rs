//! MIMO Sine through the protocol: every refusal of a configuration by name,
//! the simulator's structure by name and size (a run never arms on the default
//! one-drive simulator), control and run exclusivity, the controlled stop when
//! nobody holds control and at shutdown, and the drive verbs refused while the
//! service shuts down.

mod support;

use sds_control::server::Service;
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::Duration;
use support::msine::{self, config, controller, dwell, stepped, sweep};
use support::{serve, Client};

fn base() -> Value {
    config("sine-linear-4x4", 4, 0, 4, dwell(80.0, 2.0), "matrix")
}

/// The item of a refused configuration with reason `want` (else the first),
/// and its reason.
async fn refused_item(c: &mut Client, cfg: Value, want: &str) -> (String, Value) {
    let e = c
        .refused("mimo_sine.configure", json!({"config": cfg}))
        .await;
    if e["reason"] == "config_invalid" {
        let items = e["detail"]["errors"].as_array().unwrap();
        let item = items
            .iter()
            .find(|i| i["reason"] == want)
            .unwrap_or(&items[0])
            .clone();
        (item["reason"].as_str().unwrap().to_owned(), item)
    } else {
        (e["reason"].as_str().unwrap().to_owned(), e)
    }
}

fn with(mut cfg: Value, path: &[&str], v: Value) -> Value {
    let mut at = &mut cfg;
    for k in &path[..path.len() - 1] {
        at = if let Ok(i) = k.parse::<usize>() {
            &mut at[i]
        } else {
            &mut at[*k]
        };
    }
    let last = path[path.len() - 1];
    if let Ok(i) = last.parse::<usize>() {
        at[i] = v;
    } else {
        at[last] = v;
    }
    cfg
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_every_refusal_of_a_configuration_is_named() {
    let addr = serve(Service::with_options(msine::opts(Duration::from_secs(600)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, 4, 0, 4).await;
    let b = base();
    let cases: Vec<(&str, Value, Option<&str>)> = vec![
        (
            "controls_out_of_range",
            with(b.clone(), &["channels", "controls"], json!([])),
            Some("channels.controls"),
        ),
        (
            "drive_unknown_channel",
            with(
                b.clone(),
                &["channels", "drives", "1", "channel"],
                json!(99),
            ),
            None,
        ),
        (
            "control_unknown_channel",
            with(
                b.clone(),
                &["channels", "controls", "0", "channel"],
                json!(9),
            ),
            Some("channels.controls[0].channel"),
        ),
        (
            "abort_below_ceiling",
            with(
                b.clone(),
                &["channels", "drives", "2", "abort_vpk"],
                json!(1),
            ),
            Some("channels.drives[2].abort_vpk"),
        ),
        (
            "phase_missing",
            with(
                b.clone(),
                &["channels", "controls", "1", "phase"],
                json!([]),
            ),
            Some("channels.controls[1].phase"),
        ),
        (
            "phase_invalid",
            with(
                b.clone(),
                &["channels", "controls", "1", "phase"],
                json!([{"freq_hz": 10, "phase_deg": 270}]),
            ),
            Some("channels.controls[1].phase[0]"),
        ),
        (
            "profile_not_covering",
            with(
                b.clone(),
                &["channels", "controls", "0", "profile"],
                json!({"rows": [{"freq_hz": 100, "quantity": "accel_g", "value": 1},
                                {"freq_hz": 200, "quantity": "accel_g", "value": 1}],
                       "alarm_db": [1.5, 1.5], "abort_db": [6, 6]}),
            ),
            Some("channels.controls[0].profile"),
        ),
        (
            "band_above_grid",
            with(b.clone(), &["test"], dwell(7500.0, 1.0)),
            Some("test.freq_hz"),
        ),
        (
            "steps_empty",
            with(b.clone(), &["test"], stepped(&[], 1.0)),
            Some("test.frequencies_hz"),
        ),
        (
            "levels_not_ascending",
            with(
                b.clone(),
                &["schedule"],
                json!({"levels_db": [0, -6], "start_db": 0}),
            ),
            Some("schedule.levels_db"),
        ),
        (
            "start_not_a_level",
            with(
                b.clone(),
                &["schedule"],
                json!({"levels_db": [-6, 0], "start_db": -3}),
            ),
            Some("schedule.start_db"),
        ),
        (
            "tick_out_of_range",
            with(b.clone(), &["acquisition"], json!({"tick_ms": 1})),
            Some("acquisition.tick_ms"),
        ),
        (
            "law_unknown",
            with(b.clone(), &["control", "law", "id"], json!("nope")),
            Some("control.law.id"),
        ),
        (
            "law_param_unknown",
            with(
                b.clone(),
                &["control", "law", "params"],
                json!({"speed": 2}),
            ),
            Some("control.law.params.speed"),
        ),
        (
            "law_param_invalid",
            with(
                b.clone(),
                &["control", "law", "params"],
                json!({"carry": 3}),
            ),
            Some("control.law.params.carry"),
        ),
        (
            "law_test_type_not_accepted",
            with(b.clone(), &["control", "law", "id"], json!("paired"))
                .pipe(|c| with(c, &["test"], sweep(30.0, 60.0, 1.0))),
            Some("control.law.id"),
        ),
        (
            "out_of_range",
            with(b.clone(), &["identification"], json!({"resolution_hz": 10})),
            Some("identification.resolution_hz"),
        ),
        (
            "out_of_range",
            with(b.clone(), &["requests"], json!({"max_hold_s": 5})),
            Some("requests.max_hold_s"),
        ),
        (
            "out_of_range",
            with(b.clone(), &["control", "max_step_db"], json!(9)),
            Some("control.max_step_db"),
        ),
        (
            "bad_params",
            with(b.clone(), &["cola"], json!({"enabled": true})),
            None,
        ),
        (
            "bad_params",
            with(b.clone(), &["capture"], json!({"enabled": true})),
            None,
        ),
    ];
    for (reason, cfg, field) in cases {
        let (got, item) = refused_item(&mut c, cfg, reason).await;
        assert_eq!(got, reason, "{item}");
        if let Some(f) = field {
            assert_eq!(item["field"], f, "{reason}: {item}");
        }
    }
    // A profile row's item is located by its field: the control, its profile, the row.
    let bad = with(
        b.clone(),
        &["channels", "controls", "2", "profile", "rows", "1", "value"],
        json!(-1),
    );
    let (got, item) = refused_item(&mut c, bad, "value_not_positive").await;
    assert_eq!(got, "value_not_positive");
    assert_eq!(item["field"], "channels.controls[2].profile.rows[1]");
    // A sweep that ends before an auto schedule has held full level: one sweep, and
    // the ladder needs a sweep at each of two lower levels first.
    let short = with(b.clone(), &["test"], sweep(30.0, 60.0, 1.0)).pipe(|c| {
        with(
            c,
            &["schedule"],
            json!({"levels_db": [-12, -6, 0], "per_level": {"sweeps": 1}}),
        )
    });
    let (got, item) = refused_item(&mut c, short, "end_before_full_level").await;
    assert_eq!(got, "end_before_full_level", "{item}");
    assert_eq!(item["field"], "test.end", "{item}");
    // The same ladder in a test long enough is taken.
    let mut long = with(b.clone(), &["test"], sweep(30.0, 60.0, 1.0)).pipe(|c| {
        with(
            c,
            &["schedule"],
            json!({"levels_db": [-12, -6, 0], "per_level": {"sweeps": 1}}),
        )
    });
    long["test"]["end"] = json!({"sweeps": 3});
    let r = c
        .ok(
            "mimo_sine.configure",
            json!({"config": long, "dry_run": true}),
        )
        .await;
    assert!(
        !r["errors"]
            .as_array()
            .unwrap()
            .iter()
            .any(|i| i["reason"] == "end_before_full_level"),
        "{r}"
    );
    // A member the configuration does not take is refused at its path, at any depth,
    // not taken for its default.
    for (path, at) in [
        (&["bogus"][..], "config.bogus"),
        (
            &["channels", "drives", "1", "peak_V"][..],
            "config.channels.drives[1].peak_V",
        ),
        (
            &["channels", "controls", "0", "profile", "rows", "0", "abort"][..],
            "config.channels.controls[0].profile.rows[0].abort",
        ),
        (&["test", "seconds"][..], "config.test.seconds"),
        (
            &["identification", "resolution"][..],
            "config.identification.resolution",
        ),
        (
            &["control", "tracking_hz"][..],
            "config.control.tracking_hz",
        ),
        (&["control", "law", "param"][..], "config.control.law.param"),
    ] {
        let e = c
            .refused(
                "mimo_sine.configure",
                json!({"config": with(b.clone(), path, json!(1)), "dry_run": true}),
            )
            .await;
        assert_eq!(e["reason"], "bad_params", "{at}: {e}");
        assert_eq!(e["detail"]["param"], at, "{e}");
    }
    // Nothing was replaced: no run is configured.
    let s = c.ok("mimo_sine.state", json!({})).await;
    assert_eq!(s["state"], "unconfigured");
}

trait Pipe: Sized {
    fn pipe<T>(self, f: impl FnOnce(Self) -> T) -> T {
        f(self)
    }
}
impl Pipe for Value {}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_run_never_arms_on_the_default_one_drive_simulator() {
    let addr = serve(Service::with_options(msine::opts(Duration::from_secs(600)))).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    // The service's own starting table: one control, one drive. No sine
    // structure has that size, so the configuration is refused by name.
    let mut cfg = msine::config("sine-linear-4x4", 1, 0, 1, dwell(80.0, 1.0), "matrix");
    cfg["simulator"] = json!({"structure": null});
    cfg["channels"]["drives"][0]["channel"] = json!(2);
    let table = c.ok("channels.get", json!({})).await;
    let rows: Vec<Value> = table["channels"].as_array().unwrap().to_vec();
    let enabled: Vec<&Value> = rows.iter().filter(|r| r["enabled"] == true).collect();
    assert!(enabled.len() <= 3, "{enabled:?}");
    let e = c
        .refused("mimo_sine.configure", json!({"config": cfg}))
        .await;
    let reasons: Vec<&str> = e["detail"]["errors"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|i| i["reason"].as_str())
        .collect();
    assert!(reasons.contains(&"structure_wrong_size"), "{reasons:?}");
}

/// The service takes up to 24 controls and 12 drives and refuses one more of
/// either by name and with the limit in its message. The simulator has no
/// sine structure of these sizes, so every dry run here also names the
/// structure; the count refusals are what is judged.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_run_takes_24_controls_and_12_drives_and_no_more() {
    let addr = serve(Service::with_options(msine::opts(Duration::from_secs(600)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, 25, 0, 13).await;
    let dry = |nc: u32, nd: u32| {
        let mut cfg = msine::config("sine-linear-4x4", nc, 0, nd, dwell(80.0, 1.0), "matrix");
        // The drives are the table's last rows, after its 25 controls.
        cfg["channels"]["drives"] = json!((0..nd)
            .map(|j| json!({"channel": 26 + j, "ceiling_vpk": 2, "abort_vpk": 4}))
            .collect::<Vec<_>>());
        json!({"config": cfg, "dry_run": true})
    };
    let items = |r: &Value| -> Vec<(String, String)> {
        r["errors"]
            .as_array()
            .unwrap()
            .iter()
            .map(|i| {
                (
                    i["reason"].as_str().unwrap().to_owned(),
                    i["message"].as_str().unwrap_or("").to_owned(),
                )
            })
            .collect()
    };
    let at = items(&c.ok("mimo_sine.configure", dry(24, 12)).await);
    assert!(
        !at.iter().any(|(r, _)| r.ends_with("_out_of_range")),
        "{at:?}"
    );
    let over = items(&c.ok("mimo_sine.configure", dry(25, 13)).await);
    assert!(
        over.contains(&(
            "controls_out_of_range".into(),
            "The run names 25 controls; it takes 1 to 24.".into()
        )),
        "{over:?}"
    );
    assert!(
        over.contains(&(
            "drives_out_of_range".into(),
            "The run names 13 drives; it takes 1 to 12.".into()
        )),
        "{over:?}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_control_is_needed_and_one_run_at_a_time() {
    let addr = serve(Service::with_options(msine::paced(
        5.0,
        Duration::from_secs(600),
    )))
    .await;
    let mut c = Client::connect(addr).await;
    let mut other = Client::connect(addr).await;
    controller(&mut c, 4, 0, 4).await;
    let e = other
        .refused("mimo_sine.configure", json!({"config": base()}))
        .await;
    assert_eq!(e["reason"], "not_controller", "{e}");
    // A dry run needs no control.
    let dry = other
        .ok(
            "mimo_sine.configure",
            json!({"config": base(), "dry_run": true}),
        )
        .await;
    assert_eq!(dry["errors"], json!([]));
    assert!(other.decoded_response(&json!(other.last_id)).is_some());
    c.ok(
        "mimo_sine.configure",
        json!({"config": with(base(), &["test"], dwell(80.0, 60.0))}),
    )
    .await;
    c.ok("mimo_sine.start", json!({})).await;
    // Another module, or MIMO Sine again, is refused while it is live.
    let e = c
        .refused("mimo_sine.configure", json!({"config": base()}))
        .await;
    assert_eq!(e["reason"], "run_active");
    let e = c.refused("mimo_sine.clear", json!({})).await;
    assert_eq!(e["reason"], "run_active");
    // Any connection may stop it.
    other.ok("mimo_sine.abort", json!({})).await;
    let end = msine::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_abort");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_run_nobody_holds_control_of_ends_in_the_safe_stop() {
    let addr = serve(Service::with_options(msine::paced(
        5.0,
        Duration::from_secs(2),
    )))
    .await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, 4, 0, 4).await;
    c.ok(
        "mimo_sine.configure",
        json!({"config": with(base(), &["test"], dwell(80.0, 600.0))}),
    )
    .await;
    c.ok("mimo_sine.start", json!({})).await;
    msine::phase(&mut c, "engaged").await;
    c.ok("session.release", json!({})).await;
    let end = msine::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "safe_stop", "{}", end["end"]);
    assert_eq!(end["end"]["ramp_s"], 1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_the_shutdown_ends_a_driving_run_with_its_ramp() {
    let svc: Arc<Service> = Service::with_options(msine::paced(5.0, Duration::from_secs(600)));
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, 4, 0, 4).await;
    c.ok(
        "mimo_sine.configure",
        json!({"config": with(base(), &["test"], dwell(80.0, 600.0))}),
    )
    .await;
    c.ok("mimo_sine.start", json!({})).await;
    msine::phase(&mut c, "engaged").await;
    let said = svc.shutdown().await.expect("a run was live");
    assert!(said.contains("safe_stop"), "{said}");
    let s = c.ok("mimo_sine.state", json!({})).await;
    assert_eq!(s["end"]["outcome"], "safe_stop");
    for (m, p) in [
        ("mimo_sine.arm", json!({})),
        ("mimo_sine.start", json!({})),
        ("mimo_sine.proceed", json!({})),
        ("mimo_sine.level", json!({"delta_db": 1})),
        ("mimo_sine.mode", json!({"mode": "manual"})),
        ("mimo_sine.resume", json!({})),
        ("mimo_sine.jog", json!({"delta_hz": 1})),
        ("mimo_sine.goto", json!({"hz": 200})),
    ] {
        assert_eq!(c.refused(m, p).await["reason"], "shutting_down", "{m}");
    }
    c.ok("mimo_sine.stop", json!({})).await;
    c.ok("mimo_sine.abort", json!({})).await;
    c.ok("mimo_sine.log", json!({})).await;
}

/// The notch's release hysteresis is a setup value: out of its range it is
/// refused by name, inside it it is taken and recorded with the release rate's
/// default of 10 dB/s.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_the_notchs_release_hysteresis_is_taken_refused_and_recorded() {
    let addr = serve(Service::with_options(msine::opts(Duration::from_secs(600)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, 4, 0, 4).await;
    for bad in [json!(-0.5), json!(6.5)] {
        let cfg = with(
            base(),
            &["limits"],
            json!({"notch": {"release_hysteresis_db": bad}}),
        );
        let (got, item) = refused_item(&mut c, cfg, "out_of_range").await;
        assert_eq!(got, "out_of_range", "{item}");
        assert_eq!(
            item["field"], "limits.notch.release_hysteresis_db",
            "{item}"
        );
    }
    let cfg = with(
        base(),
        &["limits"],
        json!({"notch": {"release_hysteresis_db": 2.5}}),
    );
    c.ok("mimo_sine.configure", json!({"config": cfg})).await;
    let armed = c.ok("mimo_sine.arm", json!({})).await;
    let folder = msine::folder(&armed);
    let setup: Value =
        serde_json::from_str(&std::fs::read_to_string(folder.join("setup.json")).unwrap()).unwrap();
    let notch = &setup["resolved"]["aborts"]["notch"];
    assert_eq!(notch["release_hysteresis_db"], 2.5, "{notch}");
    assert_eq!(notch["release_ramp_db_per_s"], 10.0, "{notch}");
}

/// The weakly coupled and the loopback 4 by 4 are taken by name, and the
/// refusal of an unknown structure names them with the rest.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_the_weak_and_loopback_structures_are_taken_by_name() {
    let addr = serve(Service::with_options(msine::opts(Duration::from_secs(600)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, 4, 0, 4).await;
    for name in ["sine-weak-4x4", "sine-loopback-4x4"] {
        let cfg = with(base(), &["simulator", "structure"], json!(name));
        let r = c.ok("mimo_sine.configure", json!({"config": cfg})).await;
        assert_eq!(r["state"]["station"]["structure"], name, "{r}");
    }
    // An unknown structure is refused at the station, naming the ones it has.
    let e = c
        .refused(
            "station.select",
            json!({"kind": "sim", "simulator": {"sine_structure": "sine-none"}}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    assert_eq!(e["detail"]["param"], "simulator.sine_structure", "{e}");
    let msg = e["message"].as_str().unwrap();
    assert!(
        msg.contains("sine-weak-4x4") && msg.contains("sine-loopback-4x4"),
        "{msg}"
    );
}

/// The structure is the station's: one of another size than the table is
/// refused at configure on the station's field, and a configuration's own
/// `simulator` member is not read.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_plays_the_stations_structure_not_the_configurations() {
    let addr = serve(Service::with_options(msine::opts(Duration::from_secs(600)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, 4, 0, 4).await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"sine_structure": "sine-tall-6x3"}}),
    )
    .await;
    let mut cfg = base();
    cfg.as_object_mut().unwrap().remove("simulator");
    let e = c
        .call_raw("mimo_sine.configure", json!({"config": cfg.clone()}))
        .await;
    let items = e["error"]["detail"]["errors"].as_array().expect("a report");
    let item = items
        .iter()
        .find(|i| i["reason"] == "structure_wrong_size")
        .expect("structure_wrong_size");
    assert_eq!(item["field"], "station.simulator.sine_structure", "{item}");
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"sine_structure": "sine-weak-4x4"}}),
    )
    .await;
    cfg["simulator"] = json!({"structure": "sine-loopback-4x4"});
    let r = c
        .call_raw("mimo_sine.configure", json!({"config": cfg}))
        .await;
    assert_eq!(
        r["result"]["state"]["station"]["structure"], "sine-weak-4x4",
        "{r}"
    );
}

/// Changing the station's structure after a run is configured refuses its arm.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_refuses_an_arm_after_the_stations_structure_changed() {
    let addr = serve(Service::with_options(msine::opts(Duration::from_secs(600)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, 4, 0, 4).await;
    let mut cfg = base();
    cfg.as_object_mut().unwrap().remove("simulator");
    c.call_raw("mimo_sine.configure", json!({"config": cfg}))
        .await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"sine_structure": "sine-weak-4x4"}}),
    )
    .await;
    let e = c.refused("mimo_sine.arm", json!({})).await;
    assert_eq!(e["reason"], "arm_refused", "{e}");
    assert_eq!(e["detail"]["station"], "sine-weak-4x4", "{e}");
}
