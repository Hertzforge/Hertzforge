//! Mixed Mode through the protocol, on a real loopback WebSocket: configure and its
//! dry run, the configuration and its views, reset and clear, the controller
//! rules, every configuration refusal by name, the verbs refused before a run is
//! running, arming on the simulator and a stop from armed, the
//! hardware law gate of each role, the method list and the shutdown.

mod support;

use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
use hertzforge_random_laws::{CheckStatus, LawCatalog, LawWorld};
use hertzforge_station::StationBuildError;
use sds_control::mixed::config::{self, CheckContext};
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use sds_control::{laws, table};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::Duration;
use support::schema::Schema;
use support::{options, serve, Client};

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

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

fn golden_config() -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden/request_mixed_configure.json");
    let v: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    v["params"]["config"].clone()
}

/// The golden configuration at the simulator's rate.
fn config() -> Value {
    let mut c = golden_config();
    c["acquisition"]["fs_hz"] = json!(16384);
    c["acquisition"]["n_pts"] = json!(32768);
    c
}

async fn controller(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [
            row(1, "control", "Control"), row(2, "drive", "Shaker"), row(3, "monitor", "Fixture")
        ]}),
    )
    .await;
}

fn service() -> std::sync::Arc<Service> {
    Service::with_options(options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    ))
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_configure_its_dry_run_the_configuration_reset_and_clear() {
    let schema = Schema::load();
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    assert_eq!(
        c.ok("mixed.state", json!({})).await["state"],
        "unconfigured"
    );
    let r = obs
        .call(
            "mixed.configure",
            json!({"config": config(), "dry_run": true}),
        )
        .await;
    let dry = &r["result"];
    assert!(dry["errors"].as_array().unwrap().is_empty(), "{dry}");
    assert_eq!(dry["derived"]["grid"]["fs_hz"], 16384);
    assert!(
        obs.decoded_response(&r["id"]).is_some(),
        "views travel binary"
    );
    schema.assert_valid(&r, None);
    assert_eq!(
        obs.refused("mixed.configure", json!({"config": config()}))
            .await["reason"],
        "not_controller"
    );
    let r = c.ok("mixed.configure", json!({"config": config()})).await;
    schema.assert_valid(&r, Some("mixedConfigureResult"));
    assert_eq!(r["state"]["state"], "configured");
    assert_eq!(r["state"]["run_id"], "mixed-0001");
    assert_eq!(r["state"]["parts"].as_array().unwrap().len(), 6);
    assert_eq!(r["derived"]["law"]["tones"]["live"], json!(["blend_w"]));
    assert_eq!(r["state"]["law"]["tones"]["live"], json!({"blend_w": 0.5}));
    let r = obs.call("mixed.config", json!({})).await;
    assert_eq!(r["result"]["run_id"], "mixed-0001");
    let views = obs.decoded_response(&r["id"]).unwrap().expanded();
    let titles: Vec<&str> = views["result"]["views"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v["title"].as_str().unwrap())
        .collect();
    assert_eq!(titles, ["Reference", "Tones"]);
    // Content errors are items; the run is not replaced.
    let mut bad = config();
    bad["limits"]["drive_vpk_abort"] = json!(1);
    let e = c.refused("mixed.configure", json!({"config": bad})).await;
    assert_eq!(e["reason"], "config_invalid");
    assert_eq!(e["detail"]["errors"][0]["reason"], "abort_below_ceiling");
    schema.assert_valid(&e["detail"], Some("report"));
    // A wrong shape names the field at the request's own path.
    let mut shape = config();
    shape["parts"][1]["profile"] = shape["parts"][2]["profile"].clone();
    let e = c.refused("mixed.configure", json!({"config": shape})).await;
    assert_eq!(e["reason"], "bad_params");
    assert_eq!(e["detail"]["param"], "config.parts[1].amplitude_g");
    let mut shape = config();
    shape["parts"][0]["breakpoints"][1]["freq_hz"] = json!("eighty");
    let e = c.refused("mixed.configure", json!({"config": shape})).await;
    assert_eq!(
        e["detail"]["param"],
        "config.parts[0].breakpoints[1].freq_hz"
    );
    let s = c.ok("mixed.reset", json!({})).await;
    assert_eq!(s["run_id"], "mixed-0002");
    let s = c.ok("mixed.clear", json!({})).await;
    assert_eq!(s["state"], "unconfigured");
    schema.assert_valid(&s, Some("mixedState"));
    assert_eq!(
        c.refused("mixed.start", json!({})).await["reason"],
        "not_configured"
    );
}

fn catalog() -> (LawCatalog, PathBuf) {
    let dir = std::env::temp_dir().join(format!(
        "sds-control-mixed-protocol-{}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos(),
        // the clock alone repeats: macOS reads it to the microsecond, and two
        // tests running at once could share a folder and delete it under each other
        {
            use std::sync::atomic::{AtomicUsize, Ordering};
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            NEXT.fetch_add(1, Ordering::Relaxed)
        }
    ));
    (LawCatalog::open(&dir).unwrap(), dir)
}

fn table() -> hertzforge_channel_table::ChannelTable {
    let mut t = table::Table::new().table;
    let mut c1 = table::new_row(1);
    c1.role = hertzforge_channel_table::ChannelRole::Control;
    let mut c2 = table::new_row(2);
    c2.role = hertzforge_channel_table::ChannelRole::Drive;
    c2.units = hertzforge_channel_table::Units::VoltageV;
    let mut c3 = table::new_row(3);
    c3.role = hertzforge_channel_table::ChannelRole::Monitor;
    t.channels = vec![c1, c2, c3];
    t
}

/// The first error of `c`, as `(reason, field)`.
fn first_error(c: &Value) -> (String, String) {
    let w = config::parse(c).unwrap_or_else(|e| panic!("{e:?}"));
    let (cat, dir) = catalog();
    let floor = |i: &str| laws::mixed_lookup(Some(&cat), i, LawWorld::Single);
    let tones = |i: &str| laws::mixed_lookup(Some(&cat), i, LawWorld::Sine);
    let t = table();
    let ctx = CheckContext {
        table: &t,
        floor_law: &floor,
        tone_law: &tones,
    };
    let (r, d) = w.check(&ctx);
    let _ = std::fs::remove_dir_all(&dir);
    assert!(d.is_none(), "refused configurations derive nothing");
    let i = r.errors.first().expect("an error").to_json();
    (
        i["reason"].as_str().unwrap().to_owned(),
        i["field"].as_str().unwrap_or("").to_owned(),
    )
}

fn with(edit: impl FnOnce(&mut Value)) -> Value {
    let mut c = golden_config();
    edit(&mut c);
    c
}

#[test]
fn every_configuration_refusal_is_named_and_located() {
    let tone = |id: &str, hz: f64| {
        json!({"id": id, "kind": "tone", "schedule": {"kind": "fixed", "freq_hz": hz},
               "amplitude_g": 0.1})
    };
    let band = |id: &str, hz: f64| {
        json!({"id": id, "kind": "narrowband", "schedule": {"kind": "fixed", "freq_hz": hz},
               "level_g2_hz": 0.01, "width_hz": 4})
    };
    let cases: Vec<(&str, &str, Value)> = vec![
        (
            "no_floor",
            "parts",
            with(|c| {
                c["parts"].as_array_mut().unwrap().remove(0);
            }),
        ),
        (
            "too_many_floors",
            "parts",
            with(|c| {
                let mut f = c["parts"][0].clone();
                f["id"] = json!("floor2");
                c["parts"].as_array_mut().unwrap().push(f);
            }),
        ),
        (
            "unknown_part_kind",
            "parts[1].kind",
            with(|c| c["parts"][1]["kind"] = json!("pulse_train")),
        ),
        (
            "duplicate_part_id",
            "parts[2].id",
            with(|c| c["parts"][2]["id"] = json!("t1")),
        ),
        (
            "part_out_of_band",
            "parts[1]",
            with(|c| c["parts"][1]["schedule"]["freq_hz"] = json!(2500)),
        ),
        (
            "part_out_of_band",
            "parts[3]",
            with(|c| c["parts"][3]["schedule"]["ratio"] = json!(4)),
        ),
        (
            "parts_too_close",
            "parts[1]",
            with(|c| c["parts"][1]["schedule"]["freq_hz"] = json!(300.5)),
        ),
        (
            "too_many_tones",
            "parts",
            with(|c| {
                for k in 0..12 {
                    c["parts"]
                        .as_array_mut()
                        .unwrap()
                        .push(tone(&format!("x{k}"), 1500.0 + 20.0 * k as f64));
                }
            }),
        ),
        (
            "too_many_bands",
            "parts",
            with(|c| {
                for k in 0..11 {
                    c["parts"]
                        .as_array_mut()
                        .unwrap()
                        .push(band(&format!("y{k}"), 1000.0 + 10.0 * k as f64));
                }
            }),
        ),
        (
            "follow_unknown_part",
            "parts[3].schedule.of",
            with(|c| c["parts"][3]["schedule"]["of"] = json!("nobody")),
        ),
        (
            "follow_unknown_part",
            "parts[3].schedule.of",
            with(|c| c["parts"][3]["schedule"]["of"] = json!("floor")),
        ),
        (
            "follow_self",
            "parts[3].schedule.of",
            with(|c| c["parts"][3]["schedule"]["of"] = json!("t3")),
        ),
        (
            "follow_loop",
            "parts[2].schedule.of",
            with(|c| {
                c["parts"][2]["schedule"] = json!({"kind": "follow", "of": "t3", "ratio": 0.5});
            }),
        ),
        (
            "schedule_unsupported",
            "parts[1].schedule.kind",
            with(|c| c["parts"][1]["schedule"] = json!({"kind": "segments"})),
        ),
        (
            "profile_not_covering",
            "parts[2].profile",
            with(|c| c["parts"][2]["schedule"]["band_hz"] = json!([300, 700])),
        ),
        (
            "tick_out_of_range",
            "acquisition.tick_ms",
            with(|c| c["acquisition"]["tick_ms"] = json!(1)),
        ),
        (
            "abort_below_ceiling",
            "limits.drive_vpk_abort",
            with(|c| c["limits"]["drive_vpk_abort"] = json!(3)),
        ),
        (
            "law_unknown",
            "control.law.floor",
            with(|c| c["control"]["law"]["floor"]["id"] = json!("no_such_law")),
        ),
        (
            "law_wrong_world",
            "control.law.floor",
            with(|c| c["control"]["law"]["floor"]["id"] = json!("servo_blend")),
        ),
        (
            "law_wrong_world",
            "control.law.tones",
            with(|c| c["control"]["law"]["tones"]["id"] = json!("hinv")),
        ),
        (
            "law_param_unknown",
            "control.law.tones.params.nope",
            with(|c| c["control"]["law"]["tones"]["params"]["nope"] = json!(1)),
        ),
        (
            "law_param_invalid",
            "control.law.tones.params.blend_w",
            with(|c| c["control"]["law"]["tones"]["params"]["blend_w"] = json!(5)),
        ),
        (
            "out_of_range",
            "control.tracking",
            with(|c| c["control"]["tracking"] = json!({"kind": "proportional"})),
        ),
        (
            "out_of_range",
            "exclusion_hz",
            with(|c| {
                c["acquisition"]["n_pts"] = json!(8192);
                c["exclusion_hz"] = json!(1.5);
            }),
        ),
        (
            "out_of_range",
            "parts[0].enabled",
            with(|c| c["parts"][0]["enabled"] = json!(false)),
        ),
        (
            "out_of_range",
            "parts[1].id",
            with(|c| c["parts"][1]["id"] = json!("has space")),
        ),
        (
            "out_of_range",
            "exclusion_hz",
            with(|c| c["exclusion_hz"] = json!(60)),
        ),
        (
            "out_of_range",
            "control.part_ramp_s",
            with(|c| c["control"]["part_ramp_s"] = json!(0)),
        ),
        (
            "out_of_range",
            "parts[5].width_share",
            with(|c| c["parts"][5]["width_share"] = json!(1.5)),
        ),
        (
            "frequency_not_ascending",
            "parts[0].breakpoints[2]",
            with(|c| c["parts"][0]["breakpoints"][2]["freq_hz"] = json!(50)),
        ),
        (
            "limit_unknown_channel",
            "",
            with(|c| c["limits"]["channels"][0]["channel"] = json!(9)),
        ),
    ];
    for (reason, field, c) in cases {
        let (r, f) = first_error(&c);
        assert_eq!(
            (r.as_str(), f.as_str()),
            (reason, field),
            "{reason} at {field}"
        );
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_run_verbs_are_refused_by_name_before_a_run_is_running() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("mixed.configure", json!({"config": config()})).await;
    for (m, p) in [
        ("mixed.proceed", json!({})),
        ("mixed.level", json!({"delta_db": -1})),
        ("mixed.hold", json!({})),
        ("mixed.resume", json!({})),
        ("mixed.part", json!({"id": "b2", "on": false})),
        ("mixed.adjust", json!({"key": "blend_w", "value": 0.6})),
    ] {
        let e = c.refused(m, p.clone()).await;
        assert_eq!(e["reason"], "wrong_state", "{m}");
        assert_eq!(obs.refused(m, p).await["reason"], "not_controller", "{m}");
    }
    // The mode may be set in any configured state.
    assert_eq!(
        c.ok("mixed.mode", json!({"mode": "manual"})).await["mode"],
        "manual"
    );
    let e = c
        .refused("mixed.part", json!({"id": "nobody", "on": true}))
        .await;
    assert_eq!(
        (e["reason"].as_str(), e["detail"]["why"].as_str()),
        (Some("part_refused"), Some("unknown_part"))
    );
    let e = c
        .refused("mixed.part", json!({"id": "floor", "on": false}))
        .await;
    assert_eq!(e["detail"]["why"], "floor");
    let e = c
        .refused("mixed.level", json!({"delta_db": -1, "to_db": 0}))
        .await;
    assert_eq!(e["reason"], "bad_params");
    // Any screen may stop or abort; a configured run is not live, so nothing moves.
    assert_eq!(obs.ok("mixed.stop", json!({})).await["state"], "configured");
    assert_eq!(
        obs.ok("mixed.abort", json!({})).await["state"],
        "configured"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn arming_on_the_simulator_opens_the_station_and_a_stop_from_armed_ends_at_once() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("mixed.configure", json!({"config": config()})).await;
    let s = c.ok("mixed.arm", json!({})).await;
    assert_eq!(s["state"], "armed", "{s}");
    assert_eq!(s["grid"]["actual"], true, "{s}");
    assert_eq!(
        c.refused("mixed.arm", json!({})).await["reason"],
        "run_active"
    );
    let s = c.ok("mixed.stop", json!({})).await;
    assert_eq!(s["state"], "finished", "{s}");
    assert_eq!(s["end"]["outcome"], "operator_stop", "{s}");
    assert_eq!(
        c.refused("mixed.arm", json!({})).await["reason"],
        "run_finished"
    );
}

/// Start plays the run Arm armed, and stays refused while that run plays.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_start_after_an_arm_starts_the_armed_run_once() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("mixed.configure", json!({"config": config()})).await;
    let armed = c.ok("mixed.arm", json!({})).await;
    assert_eq!(armed["state"], "armed", "{armed}");
    let s = c.ok("mixed.start", json!({})).await;
    assert_eq!(s["state"], "running", "{s}");
    assert_eq!(s["run_id"], armed["run_id"], "{s}");
    let e = c.refused("mixed.start", json!({})).await;
    assert_eq!(e["reason"], "run_active", "{e}");
    assert_eq!(e["detail"]["run_id"], armed["run_id"], "{e}");
    c.ok("mixed.abort", json!({})).await;
}

/// A live run of another module refuses Start, and none can go live beside an armed
/// Mixed Mode run.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_start_is_refused_while_another_modules_run_is_live() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden/request_random_configure.json");
    let mut random: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    // its response limits name rows this table has not
    random["params"]["config"]["limits"] = json!([]);
    let r = c.ok("random.configure", random["params"].clone()).await;
    c.ok("mixed.configure", json!({"config": config()})).await;
    c.ok("random.arm", json!({})).await;
    let e = c.refused("mixed.start", json!({})).await;
    assert_eq!(e["reason"], "run_active", "{e}");
    assert_eq!(e["detail"]["run_id"], r["state"]["run_id"], "{e}");
    c.ok("random.stop", json!({})).await;
    c.ok("random.reset", json!({})).await;
    let armed = c.ok("mixed.arm", json!({})).await;
    let e = c.refused("random.arm", json!({})).await;
    assert_eq!(e["reason"], "run_active", "{e}");
    assert_eq!(e["detail"]["run_id"], armed["run_id"], "{e}");
    c.ok("mixed.stop", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_armed_run_starts() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("mixed.configure", json!({"config": config()})).await;
    let armed = c.ok("mixed.arm", json!({})).await;
    let s = c.ok("mixed.start", json!({})).await;
    assert_eq!(s["run_id"], armed["run_id"], "{s}");
    assert_eq!(s["state"], "running", "{s}");
    assert_eq!(
        c.refused("mixed.start", json!({})).await["reason"],
        "run_active"
    );
    c.ok("mixed.abort", json!({})).await;
}

#[test]
fn a_role_law_drives_hardware_only_with_its_own_check_and_its_mixed_check() {
    let builtin = laws::builtin_sine_entry();
    assert_eq!(
        laws::mixed_clearance(None, &builtin, LawWorld::Sine),
        Ok(())
    );
    let mut imported = builtin.clone();
    imported.builtin = false;
    imported.check = CheckStatus::Unchecked;
    imported.identity.sha256 = "ab".repeat(32);
    // With no record to read, an imported law is not cleared in either role.
    assert!(laws::mixed_clearance(None, &imported, LawWorld::Sine).is_err());
    let mut floor = imported.clone();
    floor.world = LawWorld::Single;
    assert!(laws::mixed_clearance(None, &floor, LawWorld::Single).is_err());
    // A law of the other role's world is never cleared in this one.
    assert!(laws::mixed_clearance(None, &floor, LawWorld::Sine).is_err());
    // The role facts say so in `hardware`, and why.
    let facts = laws::mixed_role_facts(
        &floor,
        LawWorld::Single,
        laws::mixed_clearance(None, &floor, LawWorld::Single),
    );
    assert!(!facts.hardware);
    assert!(facts.not_cleared.is_some());
    assert_eq!(facts.world, Ok(()));
    assert!(laws::mixed_role_facts(&floor, LawWorld::Sine, Ok(()))
        .world
        .is_err());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_mixed_method_is_served_and_listed() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    let r = c.call("mixed.nope", json!({})).await;
    assert_eq!(r["error"]["code"], "unknown_method");
    let words = r["error"]["message"].as_str().unwrap().to_owned();
    for m in [
        "configure",
        "config",
        "arm",
        "start",
        "proceed",
        "level",
        "mode",
        "hold",
        "resume",
        "part",
        "adjust",
        "stop",
        "abort",
        "reset",
        "clear",
        "state",
        "log",
        "subscribe",
    ] {
        let method = format!("mixed.{m}");
        assert!(words.contains(&method), "{method} is not listed");
        let r = c.call(&method, json!({})).await;
        assert_ne!(
            r["error"]["code"], "unknown_method",
            "{method} is not served"
        );
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_shutdown_refuses_the_drive_verbs_and_leaves_hold_stop_and_abort() {
    let svc = service();
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("mixed.configure", json!({"config": config()})).await;
    let said = svc.shutdown().await;
    assert!(said.is_none(), "nothing was live: {said:?}");
    for (m, p) in [
        ("mixed.arm", json!({})),
        ("mixed.start", json!({})),
        ("mixed.proceed", json!({})),
        ("mixed.level", json!({"delta_db": 1})),
        ("mixed.mode", json!({"mode": "manual"})),
        ("mixed.resume", json!({})),
        ("mixed.part", json!({"id": "b2", "on": true})),
        ("mixed.adjust", json!({"key": "blend_w", "value": 0.2})),
    ] {
        assert_eq!(c.refused(m, p).await["reason"], "shutting_down", "{m}");
    }
    assert_ne!(
        c.refused("mixed.hold", json!({})).await["reason"],
        "shutting_down"
    );
    c.ok("mixed.stop", json!({})).await;
    c.ok("mixed.abort", json!({})).await;
    c.ok("mixed.config", json!({})).await;
    c.ok("mixed.log", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_subscription_is_answered_with_its_defaults_filled() {
    let addr = serve(service()).await;
    let mut c = Client::connect(addr).await;
    let r = c
        .ok(
            "mixed.subscribe",
            json!({"plots": [{"id": "a", "quantity": "amplitude"}, {"id": "t", "quantity": "time"}]}),
        )
        .await;
    assert_eq!(r["plots"][0]["parts"], "all");
    assert_eq!(r["plots"][1]["points"], 1024);
    let e = c
        .refused(
            "mixed.subscribe",
            json!({"plots": [{"id": "a", "quantity": "control", "parts": "all"}]}),
        )
        .await;
    assert_eq!(e["detail"]["param"], "plots[0].parts");
    assert_eq!(
        c.ok("mixed.subscribe", json!({"default": true})).await["default"],
        true
    );
}

#[test]
fn the_mixed_display_is_cut_to_the_floor_bands_lines_as_randoms() {
    use hertzforge_mixed::{LineGrid, MixedDisplay, MixedDisplayChannel, MixedFrf};
    use sds_control::mixed::view::{band_lines, on_band};
    // A whole grid from 0 Hz, 0.5 Hz lines to 50 Hz: 101 lines.
    let grid = LineGrid {
        f0_hz: 0.0,
        df_hz: 0.5,
        lines: 101,
    };
    // Random's rule: every line whose center rounds into the band, never 0 Hz.
    assert_eq!(band_lines(&grid, Some((20.0, 30.0))), 40..61);
    assert_eq!(band_lines(&grid, Some((20.1, 29.9))), 40..61);
    assert_eq!(band_lines(&grid, Some((0.0, 10.0))), 1..21);
    assert_eq!(band_lines(&grid, Some((0.0, 900.0))), 1..101);
    assert_eq!(band_lines(&grid, None), 0..101);
    let line = |k: usize| k as f32;
    let all: Vec<f32> = (0..101).map(line).collect();
    let d = MixedDisplay {
        grid,
        control: all.clone(),
        residual: all.clone(),
        channels: vec![MixedDisplayChannel {
            channel_index: 1,
            control: all.clone(),
            residual: all.clone(),
        }],
        reference: all.clone(),
        alarm_lo: all.clone(),
        alarm_hi: all.clone(),
        abort_lo: all.clone(),
        abort_hi: all.clone(),
        drive: all.clone(),
        excluded: (0..101).map(|k| k == 50).collect(),
        tones: Vec::new(),
        bands: Vec::new(),
        identification: Some(MixedFrf {
            h_mag2: all.clone(),
            coherence: all.clone(),
            lag_frames: 0,
            band_coherence: 1.0,
            trusted: vec![true; 101],
            trusted_frac: 1.0,
        }),
        ..MixedDisplay::default()
    };
    let b = on_band(d, Some((20.0, 30.0)));
    assert_eq!(b.grid.f0_hz, 20.0);
    assert_eq!(b.grid.lines, 21);
    let want: Vec<f32> = (40..61).map(line).collect();
    for v in [
        &b.control,
        &b.residual,
        &b.reference,
        &b.alarm_lo,
        &b.alarm_hi,
        &b.abort_lo,
        &b.abort_hi,
        &b.drive,
        &b.channels[0].control,
        &b.channels[0].residual,
    ] {
        assert_eq!(v, &want);
    }
    let id = b.identification.as_ref().unwrap();
    assert_eq!(id.h_mag2, want);
    assert_eq!(id.trusted.len(), 21);
    assert_eq!(
        b.excluded.iter().position(|x| *x),
        Some(10),
        "25 Hz kept in place"
    );
    // The edges are the cut lines' own.
    let e = b.grid.edges_hz();
    assert_eq!((e[0], e[21]), (19.75, 30.25));
}

#[test]
fn the_envelope_alarms_worst_line_is_read_from_the_clean_lines() {
    use hertzforge_mixed::{LineGrid, MixedDisplay};
    use sds_control::mixed::view::envelope_worst_db;
    let d = MixedDisplay {
        grid: LineGrid {
            f0_hz: 20.0,
            df_hz: 1.0,
            lines: 4,
        },
        // Line 1 is 10 dB over but left out; line 2 is the worst clean line,
        // 4 dB under its reference.
        residual: vec![0.01, 0.1, 0.01 * 10f32.powf(-0.4), 0.012],
        reference: vec![0.01; 4],
        excluded: vec![false, true, false, false],
        ..MixedDisplay::default()
    };
    let w = envelope_worst_db(&d).unwrap();
    assert!((w + 4.0).abs() < 1e-4, "{w}");
    assert_eq!(envelope_worst_db(&MixedDisplay::default()), None);
}

/// The whole report of `c`: its errors and its warnings, as wire items.
fn report(c: &Value) -> (Vec<Value>, Vec<Value>) {
    let w = config::parse(c).unwrap_or_else(|e| panic!("{e:?}"));
    let (cat, dir) = catalog();
    let floor = |i: &str| laws::mixed_lookup(Some(&cat), i, LawWorld::Single);
    let tones = |i: &str| laws::mixed_lookup(Some(&cat), i, LawWorld::Sine);
    let t = table();
    let ctx = CheckContext {
        table: &t,
        floor_law: &floor,
        tone_law: &tones,
    };
    let (r, _) = w.check(&ctx);
    let _ = std::fs::remove_dir_all(&dir);
    (
        r.errors.iter().map(|i| i.to_json()).collect(),
        r.warnings.iter().map(|i| i.to_json()).collect(),
    )
}

/// A field out of range is said once: the trust gate's coherence floor is
/// Random's field and Random's checks say it, and an exclusion width out of range
/// is not said again as too narrow for the lines.
#[test]
fn a_field_out_of_range_is_said_once() {
    let cases: [(Value, &str); 2] = [
        (
            with(|c| c["control"]["trust_coherence"] = json!(1.5)),
            "control.trust_coherence",
        ),
        (with(|c| c["exclusion_hz"] = json!(0)), "exclusion_hz"),
    ];
    for (c, field) in cases {
        let (errors, _) = report(&c);
        let at: Vec<&Value> = errors.iter().filter(|i| i["field"] == field).collect();
        assert_eq!(at.len(), 1, "{field} said {} times: {at:?}", at.len());
    }
}

/// With the automatic ladder, a part whose window opens at or after the
/// schedule's end never plays, and the setup says so; one that opens inside it
/// is not warned of.
#[test]
fn a_part_whose_window_opens_after_the_schedule_ends_is_warned_of() {
    // The golden ladder: 30 s at -12 dB, 30 s at -6 dB, 300 s at full level.
    let never = with(|c| c["parts"][1]["window"]["on_s"] = json!(360));
    let (errors, warnings) = report(&never);
    assert!(errors.is_empty(), "{errors:?}");
    let w: Vec<&Value> = warnings
        .iter()
        .filter(|i| i["reason"] == "part_never_plays")
        .collect();
    assert_eq!(w.len(), 1, "{warnings:?}");
    assert_eq!(w[0]["field"], "parts[1].window.on_s");
    assert!(
        w[0]["message"].as_str().unwrap().contains("Blade pass"),
        "{w:?}"
    );
    let inside = with(|c| c["parts"][1]["window"]["on_s"] = json!(359));
    let (_, warnings) = report(&inside);
    assert!(
        warnings.iter().all(|i| i["reason"] != "part_never_plays"),
        "{warnings:?}"
    );
}

/// A sweep too fast for the tracking width is refused with a remedy Mixed Mode
/// can take: it tracks every tone at one fixed width, so the refusal never
/// offers a proportional corner, which its setup refuses.
#[test]
fn a_tracking_lag_refusal_offers_only_what_mixed_mode_accepts() {
    let fast = with(|c| c["parts"][2]["schedule"]["rate"]["oct_per_min"] = json!(20));
    let (errors, _) = report(&fast);
    let lag: Vec<&Value> = errors
        .iter()
        .filter(|i| i["reason"] == "tracking_lag")
        .collect();
    assert!(!lag.is_empty(), "{errors:?}");
    for i in lag {
        let m = i["message"].as_str().unwrap();
        assert!(!m.contains("proportional"), "{m}");
        assert!(m.contains("or widen the tracking width to"), "{m}");
    }
}

/// A linear sweep so fast that one transport lag ago it would have been below
/// 0 Hz is refused, not passed.
#[test]
fn a_linear_sweep_too_fast_to_track_is_refused() {
    let fast = with(|c| {
        c["parts"][2]["schedule"]["rate"] = json!({"law": "linear", "hz_per_s": 1.0e6});
    });
    let (errors, _) = report(&fast);
    assert!(
        errors
            .iter()
            .any(|i| i["reason"] == "tracking_lag" && i["field"] == "parts[2].schedule"),
        "{errors:?}"
    );
}

/// Tones and narrowbands that all end by themselves end the run with the last of them:
/// where that is before the ladder is climbed, or before the time at full level is up,
/// the setup says how long at full level there will be.
#[test]
fn parts_that_all_end_before_full_level_are_warned_of() {
    // 30 s at -12 dB, 30 s at -6 dB, 300 s at full level.
    let ends_at = |s: f64| {
        with(|c| {
            for p in c["parts"].as_array_mut().unwrap() {
                if p["kind"] != "floor" {
                    p["window"] = json!({"on_s": 0, "off_s": s});
                }
            }
        })
    };
    let said = |s: f64| -> Vec<String> {
        let (errors, warnings) = report(&ends_at(s));
        assert!(errors.is_empty(), "{errors:?}");
        warnings
            .iter()
            .filter(|i| i["reason"] == "part_never_plays")
            .map(|i| i["message"].as_str().unwrap().to_owned())
            .collect()
    };
    let never = said(60.0);
    assert_eq!(never.len(), 1, "{never:?}");
    assert!(never[0].contains("never reach full level"), "{never:?}");
    let short = said(100.0);
    assert!(short[0].contains("40 s of its 300 s"), "{short:?}");
    assert!(said(360.0).is_empty());
}

/// The grid is judged at the rate the selected station runs at, as the arm judges it: a
/// module that has no 8192 Hz runs at 8533.33 Hz, where 8192 points are lines of 1.04 Hz,
/// too wide for an exclusion of 2 Hz.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn configure_judges_the_line_grid_at_the_stations_own_rate() {
    let mut module = DiscoveredDevice::new("cDAQ1Mod1", "NI 9234");
    module.serial = "SN-1".into();
    (module.parent, module.slot) = (Some("cDAQ1".into()), Some(1));
    module.inputs = (0..4)
        .map(|k| DiscoveredChannel::new(format!("cDAQ1Mod1/ai{k}"), format!("ai{k}")))
        .collect();
    let mut drives = DiscoveredDevice::new("cDAQ1Mod2", "NI 9263");
    drives.serial = "SN-2".into();
    (drives.parent, drives.slot) = (Some("cDAQ1".into()), Some(2));
    drives.outputs = (0..4)
        .map(|k| DiscoveredChannel::new(format!("cDAQ1Mod2/ao{k}"), format!("ao{k}")))
        .collect();
    let addr = serve(Service::with_options(options(
        FixedScanner(Ok(vec![
            DiscoveredDevice::new("cDAQ1", "cDAQ-9178"),
            module,
            drives,
        ])),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    )))
    .await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut config = golden_config();
    config["acquisition"]["fs_hz"] = json!(8192);
    config["acquisition"]["n_pts"] = json!(8192);
    config["exclusion_hz"] = json!(2);
    let grid = |r: &Value| -> Vec<Value> {
        let errors = r["errors"].as_array().unwrap().iter();
        errors
            .filter(|i| i["field"] == "exclusion_hz")
            .cloned()
            .collect()
    };
    let asked = json!({"config": config, "dry_run": true});
    let sim = c.ok("mixed.configure", asked.clone()).await;
    assert!(grid(&sim).is_empty(), "{sim}");
    c.ok("station.list", json!({"rescan": true})).await;
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["cDAQ1Mod1", "cDAQ1Mod2"]}),
    )
    .await;
    let ni = c.ok("mixed.configure", asked).await;
    let found = grid(&ni);
    assert_eq!(found.len(), 1, "{}", ni["errors"]);
    assert_eq!(found[0]["reason"], "out_of_range");
    let words = found[0]["message"].as_str().unwrap();
    assert!(words.contains("8533.33 Hz when 8192 Hz"), "{words}");
    assert!(words.contains("1.0417 Hz apart"), "{words}");
}

/// Mixed Mode's identification noise is flat in the floor's band. Asked to follow the
/// reference, as Random's can, it says it does not rather than play flat noise unsaid.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_shaped_identification_is_refused_by_name() {
    let mut c = Client::connect(serve(service()).await).await;
    controller(&mut c).await;
    let mut asked = config();
    c.ok("mixed.configure", json!({"config": asked, "dry_run": true}))
        .await;
    asked["control"]["pretest"]["shaped"] = json!(true);
    let e = c.refused("mixed.configure", json!({"config": asked})).await;
    assert_eq!(e["reason"], "config_invalid", "{e}");
    let item = &e["detail"]["errors"][0];
    assert_eq!(item["field"], "control.pretest.shaped", "{e}");
    assert!(item["message"].as_str().unwrap().contains("flat"), "{e}");
}
