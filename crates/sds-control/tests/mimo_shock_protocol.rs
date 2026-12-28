//! The `mimo_shock.*` methods' refusals, by name, in every state, and the
//! setup fields the configuration checks: what a client is told and when.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::time::Duration;
use support::{assert_sent_by, options, record_log, serve, Client};

const LONG: Duration = Duration::from_secs(300);

async fn ms_state(c: &mut Client, state: &str) -> Value {
    let i = c
        .wait_for(&format!("mimo_shock.state {state}"), LONG, |e| {
            e.topic() == "mimo_shock.state" && e.data()["state"] == state
        })
        .await;
    c.events[i].data().clone()
}

fn svc() -> std::sync::Arc<Service> {
    Service::with_options(options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    ))
}

fn row(index: u32, role: &str) -> Value {
    json!({
        "index": index, "enabled": true, "description": role,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": if role == "drive" { "V" } else { "g" }, "sensitivity_mv_per_eu": 1000,
        "range_max": if role == "drive" { 10 } else { 1000 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

async fn table(c: &mut Client, roles: &[&str]) {
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let rows: Vec<Value> = roles
        .iter()
        .enumerate()
        .map(|(i, r)| row(i as u32 + 1, r))
        .collect();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

async fn controller(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    table(
        c,
        &[
            "control", "control", "control", "control", "drive", "drive", "drive", "drive",
        ],
    )
    .await;
}

fn config(mode: &str) -> Value {
    json!({
        "title": "Refusals",
        "channels": {
            "controls": [{"channel": 1}, {"channel": 2}, {"channel": 3}, {"channel": 4}],
            "drives": (5..=8).map(|i| json!({"channel": i, "ceiling_vpk": 6, "abort_vpk": 9}))
                .collect::<Vec<_>>(),
        },
        "target": {"kind": "waveform", "pulses": (0..4).map(|_| json!({
            "shape": "half_sine", "amplitude_g": 20, "duration_ms": 11})).collect::<Vec<_>>()},
        // The band is the default for the pulses (a 5 Hz edge is refused for an
        // 11 ms pulse: see the band test below).
        "acquisition": {"fs_hz": 12800, "record_len": 8192},
        "schedule": {"mode": mode, "levels_db": [-12, -6, 0]},
        "spacing": {"cooling_s": 0.5, "settling_s": 0, "compute_s": 0},
        "identification": {"drive_vrms": 1, "frames": 40, "review": true},
    })
}

async fn reason(c: &mut Client, method: &str, params: Value) -> String {
    c.refused(method, params).await["reason"]
        .as_str()
        .unwrap_or_default()
        .to_owned()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_before_a_configuration_every_step_is_refused_by_name() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    for m in [
        "mimo_shock.arm",
        "mimo_shock.start",
        "mimo_shock.proceed",
        "mimo_shock.fire",
        "mimo_shock.reset",
    ] {
        assert_eq!(reason(&mut c, m, json!({})).await, "not_configured", "{m}");
    }
    assert_eq!(
        c.ok("mimo_shock.state", json!({})).await["state"],
        "unconfigured"
    );
    // Stop and abort answer the state and refuse nothing.
    assert_eq!(
        c.ok("mimo_shock.stop", json!({})).await["state"],
        "unconfigured"
    );
    assert_eq!(
        reason(&mut c, "mimo_shock.pulse", json!({"index": 0})).await,
        "not_configured"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_a_configuration_is_refused_by_shape_and_by_content() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("auto");
    cfg.as_object_mut().unwrap().remove("channels");
    let e = c
        .refused("mimo_shock.configure", json!({"config": cfg}))
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    // A member the controller does not read is refused at its path, in a dry run
    // as in a configure (found by the agent sweep: they were taken and ignored).
    for (path, at) in [
        (&["bogus"][..], "config.bogus"),
        (
            &["channels", "drives", "0", "peak_V"],
            "config.channels.drives[0].peak_V",
        ),
        (
            &["target", "pulses", "1", "amplitude"],
            "config.target.pulses[1].amplitude",
        ),
        (&["schedule", "rungs"], "config.schedule.rungs"),
        (&["acquisition", "n_pts"], "config.acquisition.n_pts"),
        (&["control", "tracking"], "config.control.tracking"),
        (&["channels", "monitors"], "config.channels.monitors"),
    ] {
        let mut cfg = config("auto");
        if cfg.pointer("/control").is_none() && path[0] == "control" {
            cfg["control"] = json!({});
        }
        let mut o = &mut cfg;
        for k in &path[..path.len() - 1] {
            o = match k.parse::<usize>() {
                Ok(i) => &mut o[i],
                Err(_) => &mut o[*k],
            };
        }
        o[path[path.len() - 1]] = json!(1);
        for dry in [true, false] {
            let e = c
                .refused(
                    "mimo_shock.configure",
                    json!({"config": cfg, "dry_run": dry}),
                )
                .await;
            assert_eq!(e["reason"], "bad_params", "{at}: {e}");
            assert_eq!(e["detail"]["param"], at, "{e}");
        }
    }
    let mut cfg = config("auto");
    cfg["target"]["pulses"].as_array_mut().unwrap().pop();
    cfg["verdict"] = json!("global");
    cfg["channels"]["drives"][0]["abort_vpk"] = json!(5);
    cfg["control"] = json!({"law": {"id": "shape"}});
    let e = c
        .refused("mimo_shock.configure", json!({"config": cfg}))
        .await;
    assert_eq!(e["reason"], "config_invalid");
    let reasons: Vec<&str> = e["detail"]["errors"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["reason"].as_str().unwrap())
        .collect();
    for want in [
        "out_of_range",
        "targets_length_mismatch",
        "verdict_needs_srs",
        "law_wrong_target",
    ] {
        assert!(reasons.contains(&want), "{want} not in {reasons:?}");
    }
    // A drive row the run does not name is refused (every enabled drive row is
    // an output).
    table(
        &mut c,
        &[
            "control", "control", "control", "control", "drive", "drive", "drive", "drive", "drive",
        ],
    )
    .await;
    let e = c
        .refused("mimo_shock.configure", json!({"config": config("auto")}))
        .await;
    assert!(e["detail"]["errors"]
        .as_array()
        .unwrap()
        .iter()
        .any(|i| i["reason"] == "drive_unknown_channel" && i["channel"] == 9));
    // Unknown law and parameter.
    table(
        &mut c,
        &[
            "control", "control", "control", "control", "drive", "drive", "drive", "drive",
        ],
    )
    .await;
    let mut cfg = config("auto");
    cfg["control"] = json!({"law": {"id": "inverse", "params": {"gain": 7, "nope": 1}}});
    let e = c
        .refused("mimo_shock.configure", json!({"config": cfg}))
        .await;
    let reasons: Vec<&str> = e["detail"]["errors"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["reason"].as_str().unwrap())
        .collect();
    assert!(reasons.contains(&"law_param_invalid") && reasons.contains(&"law_param_unknown"));
    let mut cfg = config("auto");
    cfg["control"] = json!({"law": {"id": "no_such_law"}});
    let e = c
        .refused("mimo_shock.configure", json!({"config": cfg}))
        .await;
    assert_eq!(e["detail"]["errors"][0]["reason"], "law_unknown");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_an_observer_may_read_and_stop_but_not_drive() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut o = Client::connect(addr).await;
    // A dry run needs no control and returns the target views.
    let r = o
        .ok(
            "mimo_shock.configure",
            json!({"config": config("auto"), "dry_run": true}),
        )
        .await;
    assert!(r["errors"].as_array().unwrap().is_empty(), "{r}");
    assert_eq!(r["views"].as_array().unwrap().len(), 4);
    assert_eq!(
        reason(
            &mut o,
            "mimo_shock.configure",
            json!({"config": config("auto")})
        )
        .await,
        "not_controller"
    );
    c.ok("mimo_shock.configure", json!({"config": config("auto")}))
        .await;
    for m in [
        "mimo_shock.arm",
        "mimo_shock.start",
        "mimo_shock.reset",
        "mimo_shock.clear",
    ] {
        assert_eq!(reason(&mut o, m, json!({})).await, "not_controller", "{m}");
    }
    assert_eq!(
        o.ok("mimo_shock.state", json!({})).await["state"],
        "configured"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_refusals_follow_the_run_through_its_states() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("mimo_shock.configure", json!({"config": config("manual")}))
        .await;
    assert_eq!(
        reason(&mut c, "mimo_shock.proceed", json!({})).await,
        "wrong_state"
    );
    assert_eq!(c.ok("mimo_shock.arm", json!({})).await["state"], "armed");
    assert_eq!(
        reason(&mut c, "mimo_shock.arm", json!({})).await,
        "run_active"
    );
    // Another family is refused while this run is live.
    let e = c
        .refused(
            "shock.configure",
            json!({"config": {"pulse": {"shape": "half_sine", "amplitude_g": 1, "duration_ms": 11},
                              "schedule": {"mode": "auto", "levels_db": [0], "pulses": [1]},
                              "limits": {"drive_vpk_ceiling": 1, "drive_vpk_abort": 2}}}),
        )
        .await;
    assert_eq!(e["reason"], "run_active", "{e}");
    assert_eq!(
        reason(
            &mut c,
            "mimo_shock.configure",
            json!({"config": config("manual")})
        )
        .await,
        "run_active"
    );
    c.ok("mimo_shock.start", json!({})).await;
    let s = ms_state(&mut c, "review").await;
    assert!(s["identification"]["passed"] == true, "{s}");
    assert_eq!(
        reason(&mut c, "mimo_shock.fire", json!({})).await,
        "wrong_state"
    );
    assert_eq!(
        reason(&mut c, "mimo_shock.proceed", json!({"acknowledge": ""})).await,
        "bad_params"
    );
    c.ok("mimo_shock.proceed", json!({})).await;
    c.ok("mimo_shock.fire", json!({})).await;
    c.wait_for("the pulse", LONG, |e| e.topic() == "mimo_shock.pulse")
        .await;
    assert_eq!(
        reason(&mut c, "mimo_shock.fire", json!({})).await,
        "not_yet"
    );
    tokio::time::sleep(Duration::from_millis(600)).await;
    c.ok("mimo_shock.fire", json!({})).await;
    c.ok("mimo_shock.stop", json!({})).await;
    let s = ms_state(&mut c, "finished").await;
    assert_eq!(s["end"]["outcome"], "operator_stop");
    // Every command logged names the seat holder that sent it.
    assert_sent_by(
        &record_log(&s).await,
        &[("kind", "station"), ("action", "start"), ("action", "fire")],
        "Shell (controller)",
    );
    // No text words the sender of the stop or the abort as the operator.
    support::names_no_operator(&support::texts_of(&record_log(&s).await, &s));
    assert_eq!(
        reason(&mut c, "mimo_shock.arm", json!({})).await,
        "run_finished"
    );
    assert_eq!(
        c.ok("mimo_shock.reset", json!({})).await["state"],
        "configured"
    );
    assert_eq!(
        c.ok("mimo_shock.clear", json!({})).await["state"],
        "unconfigured"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_auto_refuses_the_manual_fire_and_shutdown_refuses_the_drive() {
    let service = svc();
    let addr = serve(service.clone()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("mimo_shock.configure", json!({"config": config("auto")}))
        .await;
    c.ok("mimo_shock.arm", json!({})).await;
    c.ok("mimo_shock.start", json!({})).await;
    ms_state(&mut c, "review").await;
    c.ok("mimo_shock.proceed", json!({})).await;
    assert_eq!(
        reason(&mut c, "mimo_shock.fire", json!({})).await,
        "wrong_mode"
    );
    let said = service.shutdown().await;
    assert!(said.is_some_and(|s| s.contains("ms-0001")));
    for m in [
        "mimo_shock.arm",
        "mimo_shock.start",
        "mimo_shock.proceed",
        "mimo_shock.fire",
    ] {
        assert_eq!(reason(&mut c, m, json!({})).await, "shutting_down", "{m}");
    }
    let s = c.ok("mimo_shock.state", json!({})).await;
    assert_eq!(s["end"]["outcome"], "safe_stop", "{s}");
    assert_eq!(s["end"]["reason"], "shutdown");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_the_simulator_refuses_a_table_not_the_plants_size() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"shock_plant": "shock-jointed-6x3"}}),
    )
    .await;
    c.ok("mimo_shock.configure", json!({"config": config("auto")}))
        .await;
    let e = c.refused("mimo_shock.arm", json!({})).await;
    assert_eq!(e["reason"], "arm_refused", "{e}");
    assert_eq!(e["detail"]["plant"], "shock-jointed-6x3");
    // A plant the simulator does not have is refused at the station.
    let e = c
        .refused(
            "station.select",
            json!({"kind": "sim", "simulator": {"shock_plant": "no-such-plant"}}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    assert_eq!(e["detail"]["param"], "simulator.shock_plant", "{e}");
}

/// The plant is the station's: a configuration's own `simulator` member is not
/// read, and the run plays (and its status names) the station's plant.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_plays_the_stations_plant_not_the_configurations() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"shock_plant": "shock-jointed-4x4-moderate"}}),
    )
    .await;
    let mut cfg = config("auto");
    cfg["simulator"] = json!({"plant": "shock-jointed-4x4-severe"});
    let r = c
        .call_raw("mimo_shock.configure", json!({"config": cfg}))
        .await;
    assert!(r.get("error").is_none(), "{r}");
    let st = c.ok("mimo_shock.state", json!({})).await;
    assert_eq!(st["station"]["plant"], "shock-jointed-4x4-moderate", "{st}");
}

/// Changing the station's plant after a run is configured refuses its arm: the
/// run's checks, view and record name the plant it was configured on.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_refuses_an_arm_after_the_stations_plant_changed() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("mimo_shock.configure", json!({"config": config("auto")}))
        .await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"shock_plant": "shock-jointed-4x4-moderate"}}),
    )
    .await;
    let e = c.refused("mimo_shock.arm", json!({})).await;
    assert_eq!(e["reason"], "arm_refused", "{e}");
    assert_eq!(e["detail"]["configured"], Value::Null, "{e}");
    assert_eq!(e["detail"]["station"], "shock-jointed-4x4-moderate", "{e}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_the_law_list_names_the_builtins_first_with_their_targets() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    let r = c.ok("laws.list", json!({"world": "shock_mimo"})).await;
    let laws = r["laws"].as_array().unwrap();
    let ids: Vec<&str> = laws.iter().map(|l| l["id"].as_str().unwrap()).collect();
    assert_eq!(
        &ids[..5],
        ["inverse", "shape", "paired", "followed", "followed-hold"]
    );
    assert!(laws.iter().all(|l| l["world"] == "shock_mimo"));
    assert_eq!(laws[1]["targets"], json!(["srs"]));
    for l in &laws[3..5] {
        assert_eq!(l["targets"], json!(["srs"]), "{}", l["id"]);
        assert_eq!(l["builtin"], true, "{}", l["id"]);
        assert_eq!(l["default_for"], json!([]), "{}", l["id"]);
    }
    // followed-hold opens with its three protections on.
    for key in ["probe_check", "power_bound", "hold"] {
        assert!(
            laws[4]["params"]
                .as_array()
                .unwrap()
                .iter()
                .any(|p| p["key"] == key && p["default"] == true),
            "{key}"
        );
    }
    assert_eq!(laws[0]["targets"], json!(["waveform", "srs"]));
    assert!(laws[0]["params"]
        .as_array()
        .unwrap()
        .iter()
        .any(|p| p["key"] == "gain"));
    // Every world lists them too.
    let all = c.ok("laws.list", json!({})).await;
    assert!(all["laws"]
        .as_array()
        .unwrap()
        .iter()
        .any(|l| l["world"] == "shock_mimo" && l["id"] == "paired"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_scaled_aborts_are_a_setting_and_their_absence_is_stated() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let s = c
        .ok("mimo_shock.configure", json!({"config": config("auto")}))
        .await["state"]
        .clone();
    assert_eq!(s["scaled_aborts"], true);
    assert!(s["notice"].is_null());
    let mut cfg = config("auto");
    cfg["control"] = json!({"scaled_aborts": false});
    let s = c.ok("mimo_shock.configure", json!({"config": cfg})).await["state"].clone();
    assert_eq!(s["scaled_aborts"], false);
    assert!(s["notice"]
        .as_str()
        .unwrap()
        .contains("Level-scaled aborts are off"));
    let mut cfg = config("auto");
    cfg["control"] = json!({"scaled_aborts": "no"});
    assert_eq!(
        reason(&mut c, "mimo_shock.configure", json!({"config": cfg})).await,
        "bad_params"
    );
    // Not while a run is live.
    c.ok("mimo_shock.arm", json!({})).await;
    assert_eq!(
        reason(
            &mut c,
            "mimo_shock.configure",
            json!({"config": config("auto")})
        )
        .await,
        "run_active"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_a_band_that_eats_the_velocity_tolerance_is_refused_and_the_default_keeps_it() {
    // The NI bench, 2026-11-11: an 11 ms 516 half-sine inside a 5 Hz to 2.5 kHz
    // band is -9 % of the ideal pulse's dV before anything is played, against
    // the 10 % tolerance, and the ladder stopped at its first level. The run is
    // refused by name before it arms; the default band for a classical target
    // starts low enough to keep the target's own margin.
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let errors = |v: &Value| -> Vec<Value> { v["errors"].as_array().cloned().unwrap_or_default() };
    let mut cfg = config("auto");
    cfg["acquisition"]["band_hz"] = json!([5, 2500]);
    let dry = c
        .ok(
            "mimo_shock.configure",
            json!({"config": cfg, "dry_run": true}),
        )
        .await;
    let cut: Vec<Value> = errors(&dry)
        .into_iter()
        .filter(|i| i["reason"] == "band_cuts_velocity_change")
        .collect();
    assert_eq!(cut.len(), 4, "{dry}");
    assert!(
        cut[0]["message"].as_str().unwrap().contains("5 Hz"),
        "{}",
        cut[0]
    );
    let cfg = config("auto");
    let dry = c
        .ok(
            "mimo_shock.configure",
            json!({"config": cfg, "dry_run": true}),
        )
        .await;
    assert!(errors(&dry).is_empty(), "{dry}");
}

/// A classical control whose target, cut to the band, fails its own judge is
/// told at configure (`target_fails_in_band`, a warning at its pulse), not only
/// after the identification shot when the review holds it `unreachable_target`.
/// Found on the NI loopback with a 6 ms terminal-peak saw-tooth at 12800 Hz.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_a_target_the_band_cannot_pass_is_warned_at_configure() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let fails = |r: &Value| -> Vec<String> {
        r["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|w| w["reason"] == "target_fails_in_band")
            .map(|w| w["field"].as_str().unwrap_or_default().to_owned())
            .collect()
    };
    let mut cfg = config("auto");
    cfg["acquisition"] = json!({"fs_hz": 12800});
    let r = c
        .ok(
            "mimo_shock.configure",
            json!({"config": cfg, "dry_run": true}),
        )
        .await;
    assert!(fails(&r).is_empty(), "{r}");
    cfg["target"]["pulses"][0] = json!({"shape": "terminal_peak_sawtooth", "amplitude_g": 20,
                                        "duration_ms": 6});
    let r = c
        .ok(
            "mimo_shock.configure",
            json!({"config": cfg, "dry_run": true}),
        )
        .await;
    assert_eq!(fails(&r), ["target.pulses[0]"], "{r}");
}

/// Four spectra a twelfth of an octave apart from `lo` to 403.2 Hz: +12 dB an octave to
/// 85 Hz, then flat, as a specification derived from field shocks has them.
fn close_bands(lo: f64, fs_hz: f64, record_len: Value) -> Value {
    let mut cfg = config("auto");
    let controls: Vec<Value> = [139.0, 124.2, 162.1, 144.0]
        .iter()
        .map(|a| {
            json!({"target": {"kind": "breakpoints",
                              "points": [[lo, a * (lo / 85.0).powi(2)], [85, a], [500, a]]}})
        })
        .collect();
    cfg["target"] = json!({"kind": "srs", "tolerance_db": [-1.5, 3],
        "bands": {"f_lo_hz": lo, "f_hi_hz": 403.17473596636137, "bands_per_octave": 12, "q": 10},
        "controls": controls});
    cfg["acquisition"] = json!({"fs_hz": fs_hz, "record_len": record_len, "band_hz": [2, 1000]});
    cfg["control"] = json!({"law": {"id": "shape"}});
    cfg
}

/// A specification at a twelfth of an octave from 20 Hz fits the longest record only with
/// wavelets shorter than the default: they are taken, and the check says so. Where none
/// fits, the refusal names changes that each clear it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_close_bands_take_the_wavelets_the_record_holds() {
    let addr = serve(svc()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut check = async |cfg: Value| {
        c.ok(
            "mimo_shock.configure",
            json!({"config": cfg, "dry_run": true}),
        )
        .await
    };
    let message = |a: &Value, list: &str| -> String {
        a[list]
            .as_array()
            .unwrap()
            .iter()
            .map(|i| i["message"].as_str().unwrap())
            .collect::<Vec<_>>()
            .join("\n")
    };
    for len in [Value::Null, json!(16384)] {
        let a = check(close_bands(20.0, 5120.0, len)).await;
        assert_eq!(a["errors"], json!([]), "{a}");
        assert_eq!(a["derived"]["grid"]["record_len"], 16384, "{a}");
        let said = message(&a, "warnings");
        assert!(
            said.contains("wavelets of 5 half-cycles, not the 13 usual"),
            "{said}"
        );
    }
    let a = check(close_bands(20.0, 12800.0, Value::Null)).await;
    let said = message(&a, "errors");
    assert!(
        said.contains("the longest record, of 16384 samples"),
        "{said}"
    );
    let number = |after: &str| -> f64 {
        let at = said.find(after).expect(after) + after.len();
        said[at..].split(' ').next().unwrap().parse().unwrap()
    };
    let (rate, lowest) = (number("sample rate to "), number("lowest band to "));
    let a = check(close_bands(20.0, rate, Value::Null)).await;
    assert_eq!(a["errors"], json!([]), "{a}");
    let a = check(close_bands(lowest, 12800.0, Value::Null)).await;
    assert_eq!(a["errors"], json!([]), "{a}");
    let a = check(close_bands(20.0, 5120.0, json!(4096))).await;
    let said = message(&a, "errors");
    assert!(said.contains("ake a record of 16384 samples"), "{said}");
}
