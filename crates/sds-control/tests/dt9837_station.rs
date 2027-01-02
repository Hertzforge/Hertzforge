//! The DT9837A station through the protocol, over a real loopback WebSocket: the
//! station list, the selection, the Recorder on the emulator,
//! and the runs that drive refused on a physical card (schema/PROTOCOL.md,
//! "Stations").
//!
//! The scans are fixed: the emulator as the DT9837A scan lists it, and a fictional
//! card whose id no driver uses. No driver library
//! is loaded here, so a physical card cannot open: a run that drives it is refused
//! either by the arm gate (no abort bound, no shared clock) or because the driver is
//! absent, and in neither case does it become a simulated run. The gate itself, on
//! the backend as the factory builds it, is tested in `hertzforge-station`
//! (`a_dt9837_not_yet_open_refuses_every_driven_run_and_allows_capture`).

mod support;

use hertzforge_hal::{DeviceCapabilities, DiscoveredChannel, DiscoveredDevice};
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

/// Select the physical card, and bind a control input and the drive.
async fn on_the_card(c: &mut Client) {
    c.ok(
        "station.select",
        json!({"kind": "dt9837", "devices": [CARD]}),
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
async fn the_dt9837_station_is_listed_and_a_card_is_selected() {
    let schema = Schema::load();
    let emu = emulator();
    let mut c = client(vec![card(), emu.clone()]).await;

    let list = c.ok("station.list", json!({"rescan": true})).await;
    schema.assert_valid(&list, Some("stationList"));
    let dt = &list["stations"][2];
    assert_eq!(dt["kind"], "dt9837");
    assert_eq!(dt["experimental"], false);
    assert_eq!(dt["available"], true);
    let devices = dt["devices"].as_array().unwrap();
    assert_eq!(devices.len(), 2);
    assert_eq!(devices[0]["experimental"], false);
    assert_eq!(devices[1]["experimental"], false);

    // Two devices and none named; a device the scan does not have.
    let e = c.refused("station.select", json!({"kind": "dt9837"})).await;
    assert!(
        e["reason"] == "device_not_chosen" || e["reason"] == "bad_params",
        "{e}"
    );
    let e = c
        .refused(
            "station.select",
            json!({"kind": "dt9837", "devices": ["NoSuchDT"]}),
        )
        .await;
    assert_eq!(e["reason"], "devices_absent", "{e}");

    assert_eq!(
        c.ok("station.list", json!({})).await["selected"]["kind"],
        "sim",
        "a refused selection changes nothing"
    );
    // A card is used as it is, with nothing to acknowledge.
    let sel = c
        .ok(
            "station.select",
            json!({"kind": "dt9837", "devices": [CARD]}),
        )
        .await;
    schema.assert_valid(&sel, Some("stationSelectResult"));
    assert_eq!(sel["selected"]["class"], "dt9837_real");
    assert_eq!(sel["selected"]["source"], "HARDWARE");
    assert_eq!(sel["selected"]["experimental"], false);

    // The emulator is never HARDWARE.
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
/// figures it gives before the run are the ones the station then states: its lookahead and
/// reserve, and nothing for a delay the DT9837A does not state.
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
    assert_eq!(set["derived"]["grid"]["lookahead_frames"], 7_424, "{set}");
    assert_eq!(set["derived"]["pipeline_frames"], 7_744, "{set}");
    c.ok("explorer.start", json!({})).await;
    let deadline = std::time::Instant::now() + Duration::from_secs(10);
    loop {
        let state = c.ok("explorer.state", json!({})).await;
        if state["state"] == "running" && state["grid"]["actual"] == true {
            assert_eq!(state["grid"]["lookahead_frames"], 7_424, "{state}");
            assert_eq!(state["pipeline_frames"], 7_744, "{state}");
            break;
        }
        assert!(std::time::Instant::now() < deadline, "never ran: {state}");
        c.pump(Duration::from_millis(100)).await;
    }
    c.ok("explorer.stop", json!({})).await;
}

/// The service tells every screen that the station waits for its sensors, from the check of
/// the cables through the settle, with the time so far, and once more when it is over.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_wait_for_the_sensors_is_told_while_the_station_arms() {
    let emu = emulator();
    let mut c = client(vec![emu.clone()]).await;
    c.ok(
        "station.select",
        json!({"kind": "dt9837", "devices": [emu.id]}),
    )
    .await;
    let mut gauge = row(1, "control", &emu.id, "ai0");
    gauge["interface"] = json!("iepe");
    bind(&mut c, json!([gauge, row(2, "drive", &emu.id, "ao0")])).await;
    let config = json!({"acquisition": {"fs_hz": 12800}, "band_hz": [20, 2000], "start_hz": 250,
                        "max_drive_vpk": 0.5});
    c.ok("explorer.configure", json!({"config": config})).await;
    c.ok("explorer.start", json!({})).await;
    let over = c
        .wait_for("the end of the wait", Duration::from_secs(90), |e| {
            e.topic() == "station.arming" && e.data()["active"] == false
        })
        .await;
    let said: Vec<Value> = c
        .events
        .iter()
        .filter(|e| e.topic() == "station.arming")
        .map(|e| e.data().clone())
        .collect();
    let steps: Vec<&str> = said.iter().filter_map(|d| d["step"].as_str()).collect();
    assert_eq!(steps.first(), Some(&"checking"), "{said:?}");
    assert!(steps.contains(&"settling"), "{said:?}");
    let waited = c.events[over].data()["elapsed_s"].as_f64();
    assert!(waited > Some(0.5), "{said:?}");
    c.ok("explorer.abort", json!({})).await;
}

/// The card's clock does not divide to every rate, so it runs a little off the one asked
/// (16384 Hz asked, 16383.495 Hz on a card). The run's folder says the rate it ran at
/// everywhere a time or a frequency is read from it, with the rate asked beside it, and the
/// tone as played has the commanded frequency at that rate.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_explorers_folder_states_the_rate_the_card_ran_at_throughout() {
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
    let asked = 16384.0;
    let config = json!({"acquisition": {"fs_hz": asked}, "band_hz": [20, 2000], "start_hz": 200,
                        "max_drive_vpk": 0.5, "slew": {"freq_oct_per_s": 4, "drive_db_per_s": 200}});
    c.ok("explorer.configure", json!({"config": config})).await;
    c.ok("explorer.start", json!({})).await;
    let deadline = std::time::Instant::now() + Duration::from_secs(40);
    let mut sent = false;
    let state = loop {
        let state = c.ok("explorer.state", json!({})).await;
        if state["state"] == "running" && !sent {
            c.ok("explorer.steer", json!({"vpk": 0.2})).await;
            sent = true;
        } else if sent && state["phase"] == "steady" && state["drive_vpk"] == 0.2 {
            break state;
        }
        assert!(std::time::Instant::now() < deadline, "not steady: {state}");
        c.pump(Duration::from_millis(50)).await;
    };
    let ran = state["grid"]["fs_hz"].as_f64().unwrap();
    assert_eq!(state["grid"]["actual"], true, "{state}");
    assert_eq!(state["grid"]["requested_fs_hz"], asked, "{state}");
    assert!(
        ran != asked && (ran / asked - 1.0).abs() < 1e-3,
        "the card ran at {ran} Hz"
    );
    let folder = std::path::PathBuf::from(state["record"]["folder"].as_str().unwrap());
    c.pump(Duration::from_secs(4)).await;
    c.ok("explorer.stop", json!({})).await;
    let read = |f: &str| -> Value {
        std::fs::read(folder.join(f))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or(Value::Null)
    };
    while read("run.json")["complete"] != true || read("end.json").is_null() {
        assert!(std::time::Instant::now() < deadline, "no end in {folder:?}");
        c.pump(Duration::from_millis(50)).await;
    }

    let run = read("run.json");
    assert_eq!(run["grid"]["fs_hz"], ran, "{run}");
    assert_eq!(run["grid"]["requested_fs_hz"], asked, "{run}");
    for stream in ["inputs", "drives"] {
        let s = read(&format!("streams/{stream}/stream.json"));
        assert_eq!(s["fs_hz"], ran, "{stream}: {s}");
    }
    let spectra = read("results/spectra.json");
    let step = spectra["abscissa"]["step"].as_f64().unwrap_or_default();
    let lines = spectra["arrays"][0]["shape"][1]
        .as_f64()
        .unwrap_or_default()
        - 1.0;
    assert!(
        (step * 2.0 * lines - ran).abs() < 1e-6,
        "the spectrum's lines are {step} Hz apart: {spectra}"
    );

    // The tone's phase against 200 Hz at the stated rate, over the steady stretch.
    let drive: Vec<f64> = std::fs::read(folder.join("streams/drives/telemetry.f32"))
        .unwrap()
        .chunks(4)
        .map(|b| f64::from(f32::from_le_bytes(b.try_into().unwrap())))
        .collect();
    let full: Vec<usize> = (0..drive.len() / 1024)
        .filter(|b| {
            drive[b * 1024..(b + 1) * 1024]
                .iter()
                .fold(0.0, |m: f64, x| m.max(x.abs()))
                > 0.1999
        })
        .collect();
    let (first, last) = (full[1] * 1024, full[full.len() - 3] * 1024);
    assert!(last - first > 2 * asked as usize, "{first} to {last}");
    let phase = |from: usize, fs: f64| {
        let (mut re, mut im) = (0.0, 0.0);
        for (n, x) in drive.iter().enumerate().skip(from).take(1024) {
            let a = std::f64::consts::TAU * 200.0 * n as f64 / fs;
            re += x * a.cos();
            im += x * a.sin();
        }
        im.atan2(re)
    };
    let slip = |fs: f64| {
        let d = phase(last, fs) - phase(first, fs);
        d.sin().atan2(d.cos()).abs().to_degrees()
    };
    // The emulated clock is 2.5 parts in a million off, 0.18 degrees a second at 200 Hz.
    let (at_ran, at_asked) = (slip(ran), slip(asked));
    assert!(at_ran < 0.1, "{at_ran} degrees at the stated rate");
    assert!(at_asked > 0.25, "{at_asked} degrees at the asked rate");
    let _ = std::fs::remove_dir_all(folder);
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

/// A SCPI meter on TCP. It reads each of `levels` in turn, five readings to a level, as the
/// procedure takes them.
fn meter_reading(levels: Vec<f64>) -> std::net::SocketAddr {
    use std::io::{BufRead, BufReader, Write};
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = l.local_addr().unwrap();
    std::thread::spawn(move || {
        let mut read = 0;
        for link in l.incoming() {
            let mut out = link.unwrap();
            let lines = BufReader::new(out.try_clone().unwrap()).lines();
            for line in lines.map_while(Result::ok) {
                let answer = match line.trim() {
                    "*IDN?" => "Test,Test meter,1,0".to_owned(),
                    "READ?" => {
                        read += 1;
                        format!("{:e}", levels[((read - 1) / 5).min(levels.len() - 1)])
                    }
                    q if q.ends_with('?') => "0,\"No error\"".to_owned(),
                    _ => continue,
                };
                if writeln!(out, "{answer}").is_err() {
                    break;
                }
            }
        }
    });
    addr
}

/// The levels a verification of a DT9837A drives: the output's, DC then 1 kHz, then the
/// inputs' on each of their two ranges.
const LEVELS: [f64; 19] = [
    -9.0,
    -5.0,
    -1.0,
    0.0,
    1.0,
    5.0,
    9.0,
    2.121_320_343_559_642_4,
    4.242_640_687_119_285,
    -8.0,
    -4.0,
    0.0,
    4.0,
    8.0,
    -0.8,
    -0.4,
    0.0,
    0.4,
    0.8,
];

/// A service on `device`, with a meter that reads `gain` times each level, and its
/// specification.
async fn calibration_rig(device: DiscoveredDevice, gain: f64) -> (Client, std::path::PathBuf) {
    let o = options(
        FixedScans {
            ni: Err(StationBuildError::NiDriverUnavailable(
                "not installed on this test host".into(),
            )),
            dt9837: Ok(vec![device.clone()]),
        },
        1.0,
        Duration::from_secs(120),
        Duration::from_secs(5),
    );
    let root = o.data_root.clone();
    let specs = root.join("calibration").join("specs");
    std::fs::create_dir_all(&specs).unwrap();
    let band = |f: &str, r: f64| {
        json!({"function": f, "range_v": r, "pct_reading": 0.003, "pct_range": 0.0006,
               "f_lo_hz": if f == "ac_voltage" { json!(10) } else { Value::Null },
               "f_hi_hz": if f == "ac_voltage" { json!(20000) } else { Value::Null }})
    };
    let meter = json!({"format": "hertzforge-spec/1", "model": "Test meter", "role": "reference",
        "source": "made up for this test", "interval_days": 365, "conditions": "",
        "lines": [band("dc_voltage", 0.1), band("dc_voltage", 1.0), band("dc_voltage", 10.0),
                  band("ac_voltage", 1.0), band("ac_voltage", 10.0)]});
    std::fs::write(specs.join("meter.json"), meter.to_string()).unwrap();
    let tcp = meter_reading(LEVELS.iter().map(|v| gain * v).collect()).to_string();
    let list = json!({"format": "hertzforge-instruments/1", "instruments": [
        {"name": "meter", "driver": "scpi_meter", "transport": {"tcp": tcp},
         "functions": {
             "dc_voltage": {"setup": ["VOLT:DC:RANG {range}"], "read": "READ?"},
             "ac_voltage": {"setup": ["VOLT:AC:RANG {range}"], "read": "READ?"}},
         "reference": {"spec": "Test meter", "calibrated_on": "2026-01-01",
                       "due_on": "2099-01-01", "certificate": "none"}}]});
    std::fs::write(root.join("instruments.json"), list.to_string()).unwrap();
    let svc = Service::with_options(o);
    svc.start_instruments().unwrap();
    svc.start_background();
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok(
        "station.select",
        json!({"kind": "dt9837", "devices": [device.id]}),
    )
    .await;
    (c, root)
}

/// Walks a verification to its end.
async fn verify(c: &mut Client) -> Value {
    let plan = c
        .ok(
            "calibrate.plan",
            json!({"mode": "verify", "meter": "meter"}),
        )
        .await;
    assert_eq!(plan["station"]["kind"], "dt9837", "{plan}");
    let levels: Vec<f64> = plan["plan"]["steps"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|s| s["nominal"].as_f64())
        .collect();
    assert_eq!(levels, LEVELS, "{plan}");
    c.ok(
        "calibrate.configure",
        json!({"mode": "verify", "operator": "A. Operator", "meter": "meter"}),
    )
    .await;
    c.ok("calibrate.start", json!({})).await;
    let t0 = std::time::Instant::now();
    loop {
        let s = c.ok("calibrate.state", json!({})).await;
        match (s["state"].as_str(), s["waiting"]["kind"].as_str()) {
            (Some("finished" | "failed" | "stopped" | "aborted"), _) => return s,
            (_, Some("acknowledgment")) => {
                let st = s["waiting"]["statements"].clone();
                c.ok("calibrate.acknowledge", json!({"statements": st}))
                    .await;
            }
            (_, Some("connection")) => {
                c.ok("calibrate.confirm", json!({})).await;
            }
            _ => {}
        }
        assert!(t0.elapsed() < Duration::from_secs(150), "{s}");
        c.pump(Duration::from_millis(50)).await;
    }
}

/// The points of the record a verification wrote, and whether it passed.
fn record(end: &Value) -> (std::path::PathBuf, Value) {
    let path = std::path::PathBuf::from(end["record"]["path"].as_str().unwrap());
    let r = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
    (path, r)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_emulated_card_is_verified_and_its_record_kept_apart() {
    let (mut c, root) = calibration_rig(emulator(), 1.0).await;
    let end = verify(&mut c).await;
    let log = c.ok("calibrate.log", json!({})).await;
    assert_eq!(end["state"], "finished", "{end}\n{log}");
    let (path, r) = record(&end);
    assert!(
        path.starts_with(root.join("calibration").join("simulated")),
        "{path:?}"
    );
    assert_eq!(r["station"]["backend"], "dt9837", "{r}");
    // Seven DC levels and two AC on the output, then five DC on each of four inputs' two
    // ranges.
    assert_eq!(r["points"].as_array().unwrap().len(), 9 + 40, "{r}");
    assert_eq!(r["station"]["rate_hz"], 46875.0, "{r}");
    assert_eq!(end["record"]["passed"], true, "{r}");
}

/// A meter reading 0.1 % high finds the output out of its 0.03 % and each input out of its
/// 0.02 %: the card's two sets of limits are each used on its own side.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_emulated_card_a_tenth_of_a_percent_off_does_not_verify() {
    let (mut c, _) = calibration_rig(emulator(), 1.001).await;
    let end = verify(&mut c).await;
    assert_eq!(end["state"], "finished", "{end}");
    let (_, r) = record(&end);
    assert_eq!(end["record"]["passed"], false, "{r}");
    let limit = |channel: &str, nominal: f64| -> f64 {
        let p = r["points"]
            .as_array()
            .unwrap()
            .iter()
            .find(|p| p["channel"]["channel"] == channel && p["nominal"] == nominal)
            .unwrap();
        assert_eq!(p["as_found"]["verdict"], "fail", "{p}");
        p["tolerance"]["upper"].as_f64().unwrap()
    };
    assert!((limit("ao0", 9.0) - (0.0003 * 9.0 + 0.0015)).abs() < 1e-9);
    for ch in ["ai0", "ai1", "ai2", "ai3"] {
        assert!((limit(ch, 8.0) - (0.0002 * 8.0 + 0.0015)).abs() < 1e-9);
    }
}

/// The choices name the listed meter and the card's output, with nothing opened, and a
/// calibration takes the sample rate it is asked for.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_calibration_offers_its_meters_and_outputs_and_takes_a_rate() {
    let device = emulator();
    let output = device.outputs[0].id.clone();
    let (mut c, _) = calibration_rig(device, 1.0).await;
    let choices = c.ok("calibrate.choices", json!({})).await;
    assert_eq!(
        choices["meters"],
        json!([{"name": "meter", "title": null, "connected": null}])
    );
    assert_eq!(choices["outputs"], json!([output]), "{choices}");
    assert_eq!(choices["bench_meter"], false);
    let ask = |rate: f64| json!({"mode": "verify", "meter": "meter", "rate_hz": rate});
    let plan = c.ok("calibrate.plan", ask(12_800.0)).await;
    assert_eq!(plan["station"]["rate_hz"], 12_800.0, "{plan}");
    c.refused("calibrate.plan", ask(1_000.0)).await;
}

/// A physical card that cannot be opened is never driven, nor replaced by the emulator: each
/// try is refused, and the run goes back to asking for the connection.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_calibration_does_not_drive_a_physical_card() {
    let mut d = emulator();
    d.id = CARD.into();
    d.simulated = false;
    for ch in d.inputs.iter_mut().chain(&mut d.outputs) {
        ch.id = ch.id.replace("emulated:DT9837A-0", CARD);
    }
    let (mut c, _) = calibration_rig(d, 1.0).await;
    c.ok(
        "calibrate.configure",
        json!({"mode": "verify", "operator": "A. Operator", "meter": "meter"}),
    )
    .await;
    c.ok("calibrate.start", json!({})).await;
    let mut confirmed = 0;
    let t0 = std::time::Instant::now();
    while confirmed < 3 {
        let s = c.ok("calibrate.state", json!({})).await;
        match s["waiting"]["kind"].as_str() {
            Some("acknowledgment") => {
                let st = s["waiting"]["statements"].clone();
                c.ok("calibrate.acknowledge", json!({"statements": st}))
                    .await;
            }
            Some("connection") => {
                c.ok("calibrate.confirm", json!({})).await;
                confirmed += 1;
            }
            _ => {}
        }
        assert!(t0.elapsed() < Duration::from_secs(20), "{s}");
        c.pump(Duration::from_millis(50)).await;
    }
    let s = c.ok("calibrate.state", json!({})).await;
    assert!(
        s["points"].as_array().is_none_or(|p| p.is_empty()) && s["record"].is_null(),
        "{s}"
    );
    let log = c.ok("calibrate.log", json!({})).await.to_string();
    assert!(!log.contains("the station opened"), "{log}");
    c.ok("calibrate.stop", json!({})).await;
}

/// A client reads what the selected station can do, and a table and a drive ceiling past
/// it are said as they are set, before anything arms.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_station_says_what_it_can_do_and_setups_are_checked_against_it() {
    let schema = Schema::load();
    let mut d = card();
    d.capabilities = DeviceCapabilities {
        input_ranges_v: vec![1.0, 10.0],
        output_ranges_v: vec![10.0],
        iepe: Some(false),
        min_rate_hz: Some(195.3125),
        max_rate_hz: Some(52_734.0),
    };
    let mut c = client(vec![d]).await;
    let list = c.ok("station.list", json!({"rescan": true})).await;
    schema.assert_valid(&list, Some("stationList"));
    // The simulator has no limits to state.
    assert_eq!(list["selected"]["kind"], "sim");
    assert_eq!(
        list["selected"]["capabilities"]["max_output_v"],
        Value::Null
    );
    assert_eq!(
        list["stations"][2]["devices"][0]["capabilities"],
        json!({"input_ranges_v": [1.0, 10.0], "output_ranges_v": [10.0], "iepe": false,
               "sample_rate_hz": {"min": 195.3125, "max": 52_734.0}})
    );

    on_the_card(&mut c).await;
    let list = c.ok("station.list", json!({})).await;
    schema.assert_valid(&list, Some("stationList"));
    assert_eq!(
        list["selected"]["capabilities"],
        json!({"max_input_v": 10.0, "max_output_v": 10.0, "iepe": false,
               "sample_rate_hz": {"min": 195.3125, "max": 52_734.0}})
    );

    // A sensor on a card that supplies no current, and a drive past its output.
    let mut sensor = row(1, "control", CARD, "ai0");
    sensor["interface"] = json!("iepe");
    let mut drive = row(2, "drive", CARD, "ao0");
    drive["range_max"] = json!(20);
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let dry = c
        .ok(
            "channels.set",
            json!({"revision": rev, "channels": [sensor, drive], "dry_run": true}),
        )
        .await;
    schema.assert_valid(&dry["report"], Some("report"));
    let reasons: Vec<&str> = dry["report"]["errors"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| e["reason"].as_str().unwrap())
        .collect();
    assert_eq!(reasons, ["iepe_not_available", "range_over_output"]);

    // Random's ceiling is RMS, and its peaks are about three times that.
    let mut config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    for (vrms, warned) in [(3.0, false), (10.0, true)] {
        config["control"]["drive_ceiling_vrms"] = json!(vrms);
        let dry = c
            .ok(
                "random.configure",
                json!({"config": config, "dry_run": true}),
            )
            .await;
        let over: Vec<&Value> = dry["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|w| w["reason"] == "ceiling_over_output")
            .collect();
        assert_eq!(over.len(), usize::from(warned), "{vrms} V RMS: {dry}");
        if warned {
            assert_eq!(over[0]["field"], "control.drive_ceiling_vrms");
        }
    }
}
