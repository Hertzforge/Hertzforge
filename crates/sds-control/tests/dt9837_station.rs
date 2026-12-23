//! The DT9837A station through the protocol, over a real loopback WebSocket: the
//! station list, the selection and its acknowledgment, the Recorder on the emulator,
//! and the runs that drive refused on a physical card (schema/PROTOCOL.md,
//! "Stations").
//!
//! The scans are fixed: the emulator as the DT9837A scan lists it, and a fictional
//! card whose id no driver uses. No driver library
//! is loaded here, so a physical card cannot open: a run that drives it is refused
//! either by the arm gate (no abort bound, no shared clock) or because the driver is
//! absent, and in neither case does it become a simulated run. The gate itself, on
//! the backend as the factory builds it, is tested in `hertzforge-station`
//! (`a_physical_dt9837_refuses_every_driven_run_and_allows_capture`).

mod support;

use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
use hertzforge_playback::file::write_folder;
use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScans;
use serde_json::{json, Value};
use std::time::Duration;
use support::schema::Schema;
use support::{options, serve, sim_config, Client};

/// The fictional physical card. Its id is not one a driver reports.
const CARD: &str = "TestDT9";

fn card() -> DiscoveredDevice {
    let mut d = DiscoveredDevice::new(CARD, "DT9837A");
    d.serial = "T-DT9".into();
    d.simulated = false;
    d.inputs = (0..4)
        .map(|k| DiscoveredChannel::new(format!("{CARD}/ai{k}"), format!("AI {k}")))
        .collect();
    d.outputs = vec![DiscoveredChannel::new(format!("{CARD}/ao0"), "AO 0")];
    d
}

/// The emulator as the DT9837A scan lists it with `HERTZFORGE_DT9837_EMULATOR=1`:
/// the id, serial and channels `hertzforge-hal-dt9837`'s emulator reports. Written
/// out because only the station factory may depend on a backend crate (deny.toml,
/// the hardware firewall); the backend opens the device by this id, so a change to
/// the emulator's listing fails the Recorder test at arm, by name.
fn emulator() -> DiscoveredDevice {
    let id = "emulated:DT9837A-0";
    let mut d = DiscoveredDevice::new(id, "DT9837A");
    d.serial = "EMU00001".into();
    d.simulated = true;
    d.ai_max_mv = Some(10_000);
    d.inputs = (0..4)
        .map(|k| DiscoveredChannel::new(format!("{id}/ai{k}"), format!("AI {k}")))
        .collect();
    d.outputs = vec![DiscoveredChannel::new(format!("{id}/ao0"), "AO 0")];
    d
}

/// A service whose DT9837A scan is `devices` and whose NI driver is absent.
async fn client(devices: Vec<DiscoveredDevice>) -> Client {
    let svc = Service::with_options(options(
        FixedScans {
            ni: Err(StationBuildError::NiDriverUnavailable(
                "not installed on this test host".into(),
            )),
            dt9837: Ok(devices),
        },
        1.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    ));
    svc.start_background();
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c
}

fn row(index: u32, role: &str, device: &str, channel: &str) -> Value {
    let drive = role == "drive";
    json!({
        "index": index, "enabled": true, "description": format!("{role} {index}"),
        "role": role, "physical": {"device": device, "channel": channel},
        "interface": "single_ended", "iepe_bias_v": null,
        "units": if drive { "V" } else { "g" },
        "sensitivity_mv_per_eu": if drive { 1000 } else { 100 },
        "range_max": if drive { 10 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

async fn bind(c: &mut Client, rows: Value) {
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

/// Select the physical card, acknowledged, and bind a control input and the drive.
async fn on_the_card(c: &mut Client) {
    c.ok(
        "station.select",
        json!({"kind": "dt9837", "devices": [CARD], "acknowledge_experimental": true}),
    )
    .await;
    bind(
        c,
        json!([row(1, "control", CARD, "ai0"), row(2, "drive", CARD, "ao0")]),
    )
    .await;
}

/// A refusal of a run that drives a physical card: the gate's, or the absent
/// driver's when the card cannot be opened to reach the gate.
fn refused_on_the_card(e: &Value) {
    assert!(
        e["reason"] == "arm_refused" || e["reason"] == "dt9837_driver_unavailable",
        "{e}"
    );
}

/// A drive folder in a scratch directory: the directory, the folder and its SHA-256.
fn drive_folder(name: &str) -> (std::path::PathBuf, std::path::PathBuf, String) {
    let dir =
        std::env::temp_dir().join(format!("sds-dt9837-playback-{}-{name}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let fs = 4096.0;
    // Half a second of an 80 Hz burst whose acceleration, velocity and
    // displacement are zero at both ends.
    let n = (fs * 0.5) as usize;
    let t_len = n as f64 / fs;
    let w = 2.0 * std::f64::consts::PI * (80.0 * t_len).round() / t_len;
    let p = std::f64::consts::PI / t_len;
    let a: Vec<f64> = (0..n)
        .map(|k| {
            let t = k as f64 / fs;
            let (sn, cs) = (w * t).sin_cos();
            2.0 * p * p * (2.0 * p * t).cos() * sn + 2.0 * p * (2.0 * p * t).sin() * w * cs
                - (p * t).sin().powi(2) * w * w * sn
        })
        .collect();
    let peak = a.iter().fold(0.0f64, |m, x| m.max(x.abs()));
    let s: Vec<f64> = a.iter().map(|x| x * 0.2 / peak).collect();
    let folder = dir.join("drive");
    let mut extra = serde_json::Map::new();
    extra.insert(
        "source".into(),
        json!({"path": "made in the test", "format": "test"}),
    );
    extra.insert("tool".into(), json!("dt9837_station"));
    let sha = write_folder(&folder, fs, &["drive 0"], &s, extra).unwrap();

    (dir, folder, sha)
}

fn playback_config(folder: &std::path::Path, sha: &str) -> Value {
    json!({
        "title": "Playback on a DT9837A",
        "drive": {"folder": folder.display().to_string(), "sha256": sha},
        "map": [2], "level_db": 0.0, "ceiling_v": 1.0,
        "pre_roll_s": 0.25, "post_roll_s": 0.5,
        "operator": "A. Operator", "article": "Bracket, SN 0042",
        "specification": {"document": "Test procedure", "clause": "4.2"},
    })
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_dt9837_station_is_listed_and_a_card_needs_the_acknowledgment() {
    let schema = Schema::load();
    let emu = emulator();
    let mut c = client(vec![card(), emu.clone()]).await;

    let list = c.ok("station.list", json!({"rescan": true})).await;
    schema.assert_valid(&list, Some("stationList"));
    let dt = &list["stations"][2];
    assert_eq!(dt["kind"], "dt9837");
    assert_eq!(dt["experimental"], true);
    assert_eq!(dt["available"], true);
    let devices = dt["devices"].as_array().unwrap();
    assert_eq!(devices.len(), 2);
    assert_eq!(devices[0]["experimental"], true, "a card is experimental");
    assert_eq!(devices[1]["experimental"], false, "the emulator is not");

    // Two devices and none named; a device the scan does not have.
    let e = c.refused("station.select", json!({"kind": "dt9837"})).await;
    assert!(
        e["reason"] == "device_not_chosen" || e["reason"] == "bad_params",
        "{e}"
    );
    let e = c
        .refused(
            "station.select",
            json!({"kind": "dt9837", "devices": ["NoSuchDT"], "acknowledge_experimental": true}),
        )
        .await;
    assert_eq!(e["reason"], "devices_absent", "{e}");

    // A card is refused until its experimental status is acknowledged.
    let e = c
        .refused(
            "station.select",
            json!({"kind": "dt9837", "devices": [CARD]}),
        )
        .await;
    assert_eq!(e["reason"], "experimental_not_acknowledged", "{e}");
    assert_eq!(
        c.ok("station.list", json!({})).await["selected"]["kind"],
        "sim",
        "a refused selection changes nothing"
    );
    let sel = c
        .ok(
            "station.select",
            json!({"kind": "dt9837", "devices": [CARD], "acknowledge_experimental": true}),
        )
        .await;
    schema.assert_valid(&sel, Some("stationSelectResult"));
    assert_eq!(sel["selected"]["class"], "dt9837_real");
    assert_eq!(sel["selected"]["source"], "HARDWARE");
    assert_eq!(sel["selected"]["experimental"], true);
    assert_eq!(sel["selected"]["acknowledged_experimental"], true);

    // The emulator needs no acknowledgment and is never HARDWARE.
    let sel = c
        .ok(
            "station.select",
            json!({"kind": "dt9837", "devices": [emu.id]}),
        )
        .await;
    schema.assert_valid(&sel, Some("stationSelectResult"));
    assert_eq!(sel["selected"]["class"], "dt9837_emulated");
    assert_eq!(sel["selected"]["source"], "SIM");
    assert_eq!(sel["selected"]["experimental"], false);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_recorder_arms_on_the_dt9837_emulator() {
    let emu = emulator();
    let mut c = client(vec![emu.clone()]).await;
    let sel = c
        .ok(
            "station.select",
            json!({"kind": "dt9837", "devices": [emu.id]}),
        )
        .await;
    assert_eq!(sel["selected"]["class"], "dt9837_emulated");
    bind(
        &mut c,
        json!([
            row(1, "control", &emu.id, "ai0"),
            row(2, "monitor", &emu.id, "ai1")
        ]),
    )
    .await;
    let cfg = json!({"acquisition": {"fs_hz": 12800}, "trigger": {"mode": "manual", "pre_s": 0.5},
                     "capture": {"run_name": "dt9837"}});
    let set = c.ok("recorder.configure", json!({"config": cfg})).await;
    // The card's delay is not known: no figure, before the station opens or after.
    let no_delay = |o: &Value| {
        // `get`, since indexing answers null for a member that is not there.
        assert_eq!(
            o["grid"].get("group_delay_frames"),
            Some(&Value::Null),
            "{o}"
        );
    };
    no_delay(&set["derived"]);
    c.ok("recorder.start", json!({})).await;
    let armed = c.ok("recorder.arm", json!({})).await;
    assert!(armed["pre_frames"].as_u64().unwrap() > 0, "{armed}");
    // The trigger arms once the pre-trigger has filled.
    let deadline = std::time::Instant::now() + Duration::from_secs(10);
    loop {
        let state = c.ok("recorder.state", json!({})).await;
        assert_eq!(state["source"], "SIM");
        assert_eq!(state["station"]["class"], "dt9837_emulated");
        no_delay(&state);
        if state["phase"] == "armed" {
            break;
        }
        assert!(std::time::Instant::now() < deadline, "never armed: {state}");
        c.pump(Duration::from_millis(100)).await;
    }
    c.ok("recorder.disarm", json!({})).await;
    let state = c.ok("recorder.state", json!({})).await;
    let folder = std::path::PathBuf::from(state["record"]["folder"].as_str().unwrap());
    c.ok("recorder.stop", json!({})).await;
    let run = std::fs::read_to_string(folder.join("run.json")).unwrap();
    no_delay(&serde_json::from_str(&run).unwrap());
}

/// The Explorer waits out the drive queued ahead and the delay the station states. The
/// figures it gives before the run are the ones the station then states: two lookaheads,
/// and nothing for a delay the DT9837A does not state.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_explorer_adds_no_group_delay_on_the_dt9837_emulator() {
    let emu = emulator();
    let mut c = client(vec![emu.clone()]).await;
    c.ok(
        "station.select",
        json!({"kind": "dt9837", "devices": [emu.id]}),
    )
    .await;
    bind(
        &mut c,
        json!([
            row(1, "control", &emu.id, "ai0"),
            row(2, "drive", &emu.id, "ao0")
        ]),
    )
    .await;
    let config = json!({"acquisition": {"fs_hz": 12800}, "band_hz": [20, 2000], "start_hz": 250,
                        "max_drive_vpk": 0.5});
    let set = c.ok("explorer.configure", json!({"config": config})).await;
    assert_eq!(set["derived"]["grid"]["lookahead_frames"], 512, "{set}");
    assert_eq!(set["derived"]["pipeline_frames"], 1024, "{set}");
    c.ok("explorer.start", json!({})).await;
    let deadline = std::time::Instant::now() + Duration::from_secs(10);
    loop {
        let state = c.ok("explorer.state", json!({})).await;
        if state["state"] == "running" && state["grid"]["actual"] == true {
            assert_eq!(state["grid"]["lookahead_frames"], 512, "{state}");
            assert_eq!(state["pipeline_frames"], 1024, "{state}");
            break;
        }
        assert!(std::time::Instant::now() < deadline, "never ran: {state}");
        c.pump(Duration::from_millis(100)).await;
    }
    c.ok("explorer.stop", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn random_on_a_physical_dt9837_is_refused_and_never_simulated() {
    let mut c = client(vec![card()]).await;
    on_the_card(&mut c).await;
    let config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    let configured = c.ok("random.configure", json!({ "config": config })).await;
    assert_eq!(configured["state"]["source"], "HARDWARE");
    assert_eq!(configured["state"]["station"]["class"], "dt9837_real");
    let e = c.refused("random.arm", json!({})).await;
    refused_on_the_card(&e);
    let s = c.ok("random.state", json!({})).await;
    assert_eq!(s["state"], "configured");
    assert_eq!(s["station"]["class"], "dt9837_real");
    assert!(c.of_topic("random.live").is_empty());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sine_on_a_physical_dt9837_is_refused_and_never_simulated() {
    let mut c = client(vec![card()]).await;
    on_the_card(&mut c).await;
    let config = json!({
        "profile": {"rows": [{"freq_hz": 50, "quantity": "accel_g", "value": 0.2},
                             {"freq_hz": 1000, "quantity": "accel_g", "value": 0.2}]},
        "test": {"kind": "dwell", "freq_hz": 100, "end": {"seconds": 5}},
        "schedule": {"levels_db": [0], "full_level": {"seconds": 5}},
        "limits": {"drive_vpk_ceiling": 0.5, "drive_vpk_abort": 0.8}
    });
    let configured = c.ok("sine.configure", json!({ "config": config })).await;
    assert_eq!(configured["state"]["station"]["class"], "dt9837_real");
    // A run on a physical card is a measurement, whatever module runs it.
    assert_eq!(configured["state"]["source"], "HARDWARE", "{configured}");
    let e = c.refused("sine.arm", json!({})).await;
    refused_on_the_card(&e);
    let s = c.ok("sine.state", json!({})).await;
    assert_ne!(s["state"], "running", "{s}");
    assert!(c.of_topic("sine.live").is_empty());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn playback_on_a_physical_dt9837_is_refused_and_never_simulated() {
    let (dir, folder, sha) = drive_folder("card");
    let mut c = client(vec![card()]).await;
    on_the_card(&mut c).await;
    let config = playback_config(&folder, &sha);
    let configured = c
        .ok("playback.configure", json!({ "config": config }))
        .await;
    assert_eq!(configured["state"]["class"], "dt9837_real", "{configured}");
    assert_eq!(configured["state"]["source"], "HARDWARE", "{configured}");
    let e = c.refused("playback.start", json!({})).await;
    refused_on_the_card(&e);
    let s = c.ok("playback.state", json!({})).await;
    assert_eq!(s["end"]["outcome"], "arm_refused", "{s}");
    // The service sends a run's last `playback.live` once it has ended, so a
    // refused start may be followed by one frame; none shows a run that played.
    for e in c.of_topic("playback.live") {
        assert_eq!(e.data()["state"], "finished", "{}", e.data());
    }
    let _ = std::fs::remove_dir_all(&dir);
}

/// Every view states the emulator's runs as SIM: it is held to the hardware rules,
/// but nothing it records is a measurement.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn runs_on_the_dt9837_emulator_are_stated_as_sim() {
    let emu = emulator();
    let (dir, folder, sha) = drive_folder("emulator");
    let mut c = client(vec![emu.clone()]).await;
    c.ok(
        "station.select",
        json!({"kind": "dt9837", "devices": [emu.id]}),
    )
    .await;
    bind(
        &mut c,
        json!([
            row(1, "control", &emu.id, "ai0"),
            row(2, "drive", &emu.id, "ao0")
        ]),
    )
    .await;
    let configured = c
        .ok(
            "playback.configure",
            json!({"config": playback_config(&folder, &sha)}),
        )
        .await;
    assert_eq!(configured["state"]["class"], "dt9837_emulated");
    assert_eq!(configured["state"]["source"], "SIM", "{configured}");
    let config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    let configured = c.ok("random.configure", json!({ "config": config })).await;
    assert_eq!(configured["state"]["station"]["class"], "dt9837_emulated");
    assert_eq!(configured["state"]["source"], "SIM", "{configured}");
    let _ = std::fs::remove_dir_all(&dir);
}

/// Station calibration plans from the NI station's shape; on a DT9837A it is
/// refused by name rather than planned as if the card were NI.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn station_calibration_on_a_dt9837_is_refused_by_name() {
    let emu = emulator();
    let mut c = client(vec![emu.clone()]).await;
    c.ok(
        "station.select",
        json!({"kind": "dt9837", "devices": [emu.id]}),
    )
    .await;
    let e = c
        .refused("calibrate.plan", json!({"mode": "calibrate"}))
        .await;
    assert_eq!(e["reason"], "plan_refused", "{e}");
    assert!(
        e["message"].as_str().unwrap_or("").contains("DT9837A"),
        "{e}"
    );
}

/// Accelerometer calibration plans from the NI station's shape; on a DT9837A it
/// is refused by name rather than planned as if the card were NI.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn accelerometer_calibration_on_a_dt9837_is_refused_by_name() {
    let emu = emulator();
    let mut c = client(vec![emu.clone()]).await;
    c.ok(
        "station.select",
        json!({"kind": "dt9837", "devices": [emu.id]}),
    )
    .await;
    let points: Vec<Value> = [80.0, 100.0, 159.2, 1000.0]
        .iter()
        .map(|&f| json!({"hz": f, "mv_per_g": 10.0, "phase_deg": 0.0}))
        .collect();
    let config = json!({
        "mode": "sensor_check",
        "operator": "Operator",
        "ambient_c": 22.0,
        "shaker": "a shaker",
        "sensor": {
            "make": "Generic", "model": "Generic 100 mV/g IEPE", "serial": "T-1",
            "interface": "iepe", "spec": "Generic 100 mV/g IEPE"
        },
        "reference": {
            "make": "Generic", "model": "Generic 10 mV/g IEPE", "serial": "R-1",
            "reference_class": "reference_standard", "certificate": "C-1",
            "calibrated_on": "2026-06-01", "due_on": "2027-06-01",
            "sensitivity": points,
            "uncertainty": {"pct": 0.5, "distribution": {"kind": "normal", "k": 2.0}},
            "spec": "Generic 10 mV/g IEPE"
        },
        "mounting": {
            "arrangement": "stacked_on_reference", "torque_nm": 2.0, "adapter": "10-32 stud",
            "relative_motion_statement": "the test sensor is on the reference's top face"
        },
        "station": {"drive_limit_v": 1.0},
        "options": {"channel_swap": true, "remounts": 0, "blocks": 4},
        "settings": {"band_hz": [80.0, 1000.0], "side_motion_pct": 1.0, "swap_residual_pct": 0.1}
    });
    let e = c.refused("calibrate.sensor.configure", config).await;
    assert_eq!(e["reason"], "plan_refused", "{e}");
    assert!(
        e["message"].as_str().unwrap_or("").contains("DT9837A"),
        "{e}"
    );
}
