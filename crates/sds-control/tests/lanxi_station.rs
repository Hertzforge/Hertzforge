//! The LAN-XI station through the protocol, over a real loopback WebSocket: its
//! addresses, the selection and its acknowledgment, the Recorder and what its folder
//! says of the module, and every run that drives refused (schema/PROTOCOL.md,
//! "Stations").
//!
//! The modules are the LAN-XI emulator on this machine, over real sockets. One that
//! gives a real module's type number is held to a physical module's rules, which is how
//! those are tested. **No module has been tried**, and nothing here says how one behaves.

mod support;

use hertzforge_hal::DiscoveredDevice;
use hertzforge_station::lanxi_emulator::{Emulator, EmulatorParams, Fault, Wire};
use hertzforge_station::{LanxiAnswer, StationBuildError};
use sds_control::server::Service;
use sds_control::station::NiScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::{Duration, Instant};
use support::modal;
use support::schema::Schema;
use support::{options, serve, sim_config, Client};

/// No NI and no DT9837A, and the LAN-XI addresses really asked.
struct LanxiOnly;

impl NiScanner for LanxiOnly {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))
    }
    fn scan_lanxi(&self, addresses: &[String]) -> Vec<LanxiAnswer> {
        hertzforge_station::scan_lanxi(addresses)
    }
}

/// A module of type `kind` with a 1 V, 100 Hz tone on every input, and its address.
fn module(kind: &str) -> (Emulator, String) {
    let e = Emulator::start(EmulatorParams {
        type_number: kind.into(),
        firmware: "2.10.0.344".into(),
        outputs: 2,
        signal: std::sync::Arc::new(|_, sample, rate| {
            (std::f64::consts::TAU * 100.0 * sample as f64 / rate).sin()
        }),
        ..EmulatorParams::default()
    })
    .unwrap();
    let address = e.addr().to_string();
    (e, address)
}

/// An address on this machine that nothing listens on.
fn nobody() -> String {
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    l.local_addr().unwrap().to_string()
}

/// A client holding the controls of a service of its own, and the service's run folders.
async fn client() -> (Client, PathBuf) {
    let opts = options(
        LanxiOnly,
        1.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let root = opts.capture_root.clone().unwrap();
    let svc = Service::with_options(opts);
    svc.start_background();
    let mut c = Client::connect(serve(svc).await).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    (c, root)
}

fn row(index: u32, role: &str, device: &str, channel: &str) -> Value {
    let drive = role == "drive";
    json!({
        "index": index, "enabled": true, "description": format!("{role} {index}"),
        "role": role, "physical": {"device": device, "channel": channel},
        "interface": "single_ended", "iepe_bias_v": null, "units": if drive { "V" } else { "g" },
        "sensitivity_mv_per_eu": 1000, "range_max": 5, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

async fn bind(c: &mut Client, rows: Value) -> Value {
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await
}

async fn select(c: &mut Client, address: &str) -> Value {
    c.ok(
        "station.select",
        json!({"kind": "lanxi", "devices": [address], "acknowledge_experimental": true}),
    )
    .await["selected"]
        .clone()
}

/// Wait until the Recorder's state has `key` at `want`.
async fn recorder_until(c: &mut Client, key: &str, want: Value) -> Value {
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        let s = c.ok("recorder.state", json!({})).await;
        if s[key] == want {
            return s;
        }
        assert!(Instant::now() < deadline, "{key} never {want}: {s}");
        c.pump(Duration::from_millis(50)).await;
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_lanxi_list_says_what_answered_and_why_the_rest_did_not() {
    let schema = Schema::load();
    let ((_a, real), (_b, emulated), gone) = (module("3050"), module("EMULATED"), nobody());
    let (mut c, _) = client().await;

    let list = c.ok("station.list", json!({})).await;
    schema.assert_valid(&list, Some("stationList"));
    let lx = &list["stations"][3];
    assert_eq!(lx["kind"], "lanxi");
    assert_eq!(lx["available"], false);
    assert_eq!(lx["unavailable"]["reason"], "no_lanxi_addresses");

    let asked = json!([real, gone, emulated]);
    let list = c
        .ok(
            "station.addresses",
            json!({"kind": "lanxi", "addresses": asked}),
        )
        .await;
    schema.assert_valid(&list, Some("stationList"));
    let lx = &list["stations"][3];
    assert_eq!(lx["addresses"], asked);
    assert_eq!(lx["available"], true);
    let devices = lx["devices"].as_array().unwrap();
    assert_eq!(devices.len(), 2, "{lx}");
    assert_eq!(devices[0]["id"], real);
    assert_eq!(devices[0]["experimental"], true);
    assert_eq!(devices[0]["firmware"], "2.10.0.344");
    assert_eq!(devices[0]["in_use"], Value::Null);
    assert_eq!(devices[0]["outputs"], json!([]), "no output is offered");
    assert_eq!(devices[1]["experimental"], false, "the emulator is not");
    let unanswered = lx["unanswered"].as_array().unwrap();
    assert_eq!(unanswered.len(), 1);
    assert_eq!(unanswered[0]["address"], gone);
    assert!(
        unanswered[0]["message"].as_str().unwrap().contains(&gone),
        "{lx}"
    );
    assert_eq!(list["selected"]["kind"], "sim", "asking selects nothing");

    // Only the address with nothing at it.
    let list = c
        .ok(
            "station.addresses",
            json!({"kind": "lanxi", "addresses": [gone]}),
        )
        .await;
    schema.assert_valid(&list, Some("stationList"));
    let lx = &list["stations"][3];
    assert_eq!(lx["unavailable"]["reason"], "lanxi_no_answer");
    assert_eq!(
        lx["devices"],
        json!([]),
        "an address taken off is not listed"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_lanxi_address_is_one_modules_and_never_a_name() {
    let (mut c, _) = client().await;
    let many: Vec<String> = (1..=17).map(|n| format!("192.0.2.{n}")).collect();
    for addresses in [
        json!(["module.local"]),
        json!(["localhost"]),
        json!(["255.255.255.255"]),
        json!(["192.0.2.1", "192.0.2.1:80"]),
        json!([7]),
        json!("192.0.2.1"),
        json!(many),
    ] {
        let e = c
            .refused(
                "station.addresses",
                json!({"kind": "lanxi", "addresses": addresses}),
            )
            .await;
        assert_eq!(e["reason"], "bad_params", "{addresses}: {e}");
    }
    let e = c
        .refused("station.addresses", json!({"kind": "ni", "addresses": []}))
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    for devices in [
        json!([]),
        json!(["module.local"]),
        json!(["192.0.2.1", "192.0.2.1:80"]),
    ] {
        let e = c
            .refused(
                "station.select",
                json!({"kind": "lanxi", "devices": devices}),
            )
            .await;
        assert_eq!(e["reason"], "bad_params", "{devices}: {e}");
    }
    let list = c.ok("station.list", json!({})).await;
    assert_eq!(list["stations"][3]["addresses"], json!([]));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_physical_lanxi_module_needs_the_acknowledgment() {
    let schema = Schema::load();
    let ((_a, real), (_b, emulated)) = (module("3050"), module("EMULATED"));
    let (mut c, _) = client().await;
    let e = c
        .refused(
            "station.select",
            json!({"kind": "lanxi", "devices": [real]}),
        )
        .await;
    assert_eq!(e["reason"], "experimental_not_acknowledged", "{e}");
    let e = c
        .refused(
            "station.select",
            json!({"kind": "lanxi", "devices": [nobody()], "acknowledge_experimental": true}),
        )
        .await;
    assert_eq!(e["reason"], "lanxi_no_answer", "{e}");
    let list = c.ok("station.list", json!({})).await;
    assert_eq!(
        list["selected"]["kind"], "sim",
        "a refusal changes no selection"
    );

    let sel = select(&mut c, &real).await;
    schema.assert_valid(&sel, Some("stationSelected"));
    assert_eq!(sel["class"], "lanxi_real");
    assert_eq!(sel["source"], "HARDWARE");
    assert_eq!(sel["acknowledged_experimental"], true);
    assert_eq!((&sel["inputs"], &sel["outputs"]), (&json!(4), &json!(0)));
    // The selected module's address cannot be taken off the list.
    let e = c
        .refused(
            "station.addresses",
            json!({"kind": "lanxi", "addresses": []}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");

    let sel = c
        .ok(
            "station.select",
            json!({"kind": "lanxi", "devices": [emulated]}),
        )
        .await;
    schema.assert_valid(&sel, Some("stationSelectResult"));
    assert_eq!(sel["selected"]["class"], "lanxi_emulated");
    assert_eq!(sel["selected"]["source"], "SIM");
    assert_eq!(sel["selected"]["experimental"], false);
}

/// Selecting an address holds it, and the list stays within its size.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_full_lanxi_list_takes_no_other_address() {
    let (_e, at) = module("EMULATED");
    let (mut c, _) = client().await;
    // Held open together, so no two are one port, then let go so nothing answers.
    let open: Vec<_> = (0..16)
        .map(|_| std::net::TcpListener::bind("127.0.0.1:0").unwrap())
        .collect();
    let full: Vec<String> = open
        .iter()
        .map(|l| l.local_addr().unwrap().to_string())
        .collect();
    drop(open);
    c.ok(
        "station.addresses",
        json!({"kind": "lanxi", "addresses": full}),
    )
    .await;
    let e = c
        .refused("station.select", json!({"kind": "lanxi", "devices": [at]}))
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    c.ok(
        "station.addresses",
        json!({"kind": "lanxi", "addresses": full[1..]}),
    )
    .await;
    select(&mut c, &at).await;
    let list = c.ok("station.list", json!({})).await;
    let held = list["stations"][3]["addresses"].as_array().unwrap();
    assert_eq!(held.len(), 16);
    assert_eq!(held[15], at);
}

/// A recording on a module: the folder names it and its firmware, the class is the one
/// the module gave, and what the module says of an input is in the log at its frame.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_recording_on_a_lanxi_module_says_what_it_ran_on() {
    let (e, at) = module("3050");
    let (mut c, root) = client().await;
    select(&mut c, &at).await;
    let report = bind(
        &mut c,
        json!([row(1, "control", &at, "ai1"), row(2, "monitor", &at, "ai3")]),
    )
    .await;
    assert_eq!(report["report"]["errors"], json!([]), "{report}");
    let cfg = json!({"acquisition": {"fs_hz": 16384},
                     "trigger": {"mode": "start", "record_s": 1},
                     "capture": {"run_name": "lanxi"}});
    c.ok("recorder.configure", json!({"config": cfg})).await;
    c.ok("recorder.start", json!({})).await;
    let s = recorder_until(&mut c, "recordings", json!(1)).await;
    assert_eq!(s["station"]["class"], "lanxi_real");
    assert_eq!(s["source"], "HARDWARE");
    assert_eq!(s["clock"], "unknown", "no shared clock is claimed");
    assert!(
        s["grid"]["group_delay_frames"].is_null(),
        "no delay is claimed: {s}"
    );

    // The module has a client now: the list keeps its last answer and asks nothing, and
    // another service is told who has it.
    let before = e.commands().len();
    let list = c.ok("station.list", json!({"rescan": true})).await;
    assert_eq!(list["stations"][3]["devices"][0]["id"], at);
    assert_eq!(e.commands().len(), before, "asked during a run");
    let refused = c
        .refused(
            "station.addresses",
            json!({"kind": "lanxi", "addresses": [at]}),
        )
        .await;
    assert_eq!(refused["reason"], "run_active", "{refused}");
    let (mut other, _) = client().await;
    let busy = other
        .refused(
            "station.select",
            json!({"kind": "lanxi", "devices": [at], "acknowledge_experimental": true}),
        )
        .await;
    assert_eq!(busy["reason"], "hardware_busy", "{busy}");

    // The module calls input 3 invalid, as it does for a cable fault.
    e.inject(Fault::Quality(3, 8));
    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        let s = c.ok("recorder.state", json!({})).await;
        if s["health"]["driver_warnings"].as_u64().unwrap() > 0 {
            break;
        }
        assert!(Instant::now() < deadline, "the flag never came: {s}");
        c.pump(Duration::from_millis(50)).await;
    }
    c.ok("recorder.stop", json!({})).await;
    recorder_until(&mut c, "state", json!("finished")).await;

    let folder = root.join("lanxi");
    let read = |p: &str| -> Value {
        serde_json::from_slice(&std::fs::read(folder.join(p)).unwrap()).unwrap()
    };
    let run = read("run.json");
    assert_eq!(run["source"], "HARDWARE");
    assert!(run["grid"]["group_delay_frames"].is_null(), "{run}");
    let stream = read("streams/rec_0001/stream.json");
    assert!(stream["group_delay_frames"].is_null(), "{stream}");
    let station = &run["station"];
    assert_eq!(station["class"], "lanxi_real");
    assert_eq!(station["backend"], "hertzforge-hal-lanxi");
    assert_eq!(station["clock"], "unknown");
    assert_eq!(station["experimental"], true);
    assert_eq!(station["acknowledged_experimental"], true);
    let device = &station["devices"][0];
    assert_eq!(device["id"], at);
    assert_eq!(device["firmware"], "2.10.0.344");
    assert!(
        device["model"].as_str().unwrap().starts_with("3050"),
        "{device}"
    );
    assert!(!device["serial"].as_str().unwrap().is_empty());
    assert!(run["build"]["commit"].is_string(), "{run}");

    let log = std::fs::read_to_string(folder.join("log.jsonl")).unwrap();
    let said = log
        .lines()
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
        .find(|e| {
            e["text"]
                .as_str()
                .unwrap()
                .contains("/ai3: the module calls it invalid")
        })
        .unwrap_or_else(|| panic!("not in the log:\n{log}"));
    assert!(said["frame"].as_u64().unwrap() > 0, "{said}");

    // What was recorded is the module's tone, in the row's units: 1 V at 1000 mV/g.
    let bytes = std::fs::read(folder.join("streams/rec_0001/telemetry.f32")).unwrap();
    let x: Vec<f32> = bytes
        .as_chunks::<4>()
        .0
        .iter()
        .map(|b| f32::from_le_bytes(*b))
        .collect();
    assert_eq!(x.len(), 16_384 * 2);
    let rms = (x.iter().map(|v| f64::from(*v).powi(2)).sum::<f64>() / x.len() as f64).sqrt();
    assert!((rms - 0.5f64.sqrt()).abs() < 1e-3, "{rms} g RMS");
    assert_eq!(e.state(), "Idle", "the module is let go");
}

/// Two emulated modules on one wire, each input a tone of its own amplitude.
fn pair() -> [(Emulator, String); 2] {
    let wire = Wire::default();
    [0, 1].map(|m| {
        let e = Emulator::start(EmulatorParams {
            wire: wire.clone(),
            lock_after: Duration::from_millis(300),
            signal: std::sync::Arc::new(move |input, sample, rate| {
                let volts = 0.1 * f64::from(4 * m + input);
                volts * (std::f64::consts::TAU * 100.0 * sample as f64 / rate).sin()
            }),
            ..EmulatorParams::default()
        })
        .unwrap();
        let at = e.addr().to_string();
        (e, at)
    })
}

/// How several modules keep time is asked and answered as the schema has it, and refused
/// by name where it is wrong or would do nothing.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn how_lanxi_modules_keep_time_is_checked() {
    let schema = Schema::load();
    let [(_a, one), (_b, two)] = pair();
    let (_c, real) = module("3050");
    let (mut c, _) = client().await;
    let ask = |devices: Value, ptp: Value| json!({"kind": "lanxi", "devices": devices, "ptp": ptp});
    for ptp in [
        json!({"domain": 128}),
        json!({"domain": -1}),
        json!({"domain": 1.5}),
        json!({"switch": "other"}),
        json!({"master": two}),
        json!(7),
    ] {
        let e = c
            .refused("station.select", ask(json!([one, two]), ptp.clone()))
            .await;
        assert_eq!(e["reason"], "bad_params", "{ptp}: {e}");
    }
    let e = c
        .refused("station.select", ask(json!([one]), json!({"domain": 7})))
        .await;
    assert_eq!(
        e["reason"], "bad_params",
        "one module keeps its own time: {e}"
    );
    let e = c
        .refused("station.select", ask(json!([one, real]), Value::Null))
        .await;
    assert_eq!(e["reason"], "mixed_simulated_and_real", "{e}");

    let got = c
        .ok("station.select", ask(json!([two, one]), Value::Null))
        .await;
    schema.assert_valid(&got, Some("stationSelectResult"));
    let sel = &got["selected"];
    assert_eq!(sel["devices"], json!([two, one]));
    assert_eq!(sel["inputs"], 8);
    let said = json!({"master": two, "domain": 45, "switch": "ptp"});
    assert_eq!(sel["ptp"], said);
    // Neither module's address can be taken off the list.
    for keep in [&one, &two] {
        let e = c
            .refused(
                "station.addresses",
                json!({"kind": "lanxi", "addresses": [keep]}),
            )
            .await;
        assert_eq!(e["reason"], "bad_params", "{e}");
    }
    let got = c.ok("station.select", ask(json!([one]), Value::Null)).await;
    schema.assert_valid(&got, Some("stationSelectResult"));
    assert!(got["selected"].get("ptp").is_none(), "{got}");
}

/// A recording across two modules: every column is its row's input on its own module, all
/// at one sample, and the folder says how they kept time and claims no shared clock.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_recording_on_two_lanxi_modules_says_how_they_kept_time() {
    let [(a, one), (b, two)] = pair();
    let (mut c, root) = client().await;
    c.ok(
        "station.select",
        json!({"kind": "lanxi", "devices": [two, one], "ptp": {"domain": 7, "switch": "nonptp"}}),
    )
    .await;
    // One row on the first module and two on the second, in an order of their own.
    let rows = json!([
        row(1, "control", &one, "ai2"),
        row(2, "monitor", &two, "ai4"),
        row(3, "monitor", &one, "ai1")
    ]);
    let report = bind(&mut c, rows).await;
    assert_eq!(report["report"]["errors"], json!([]), "{report}");
    let cfg = json!({"acquisition": {"fs_hz": 16384},
                     "trigger": {"mode": "start", "record_s": 1},
                     "capture": {"run_name": "lanxi-set"}});
    c.ok("recorder.configure", json!({"config": cfg})).await;
    c.ok("recorder.start", json!({})).await;
    let s = recorder_until(&mut c, "recordings", json!(1)).await;
    assert_eq!(s["source"], "SIM");
    assert_eq!(s["clock"], "unknown", "no shared clock is claimed");
    c.ok("recorder.stop", json!({})).await;
    recorder_until(&mut c, "state", json!("finished")).await;

    let folder = root.join("lanxi-set");
    let run: Value =
        serde_json::from_slice(&std::fs::read(folder.join("run.json")).unwrap()).unwrap();
    let station = &run["station"];
    assert_eq!(station["clock"], "unknown");
    assert_eq!(
        station["sync"],
        json!({"mode": "ptp", "master": two, "domain": 7, "switch": "nonptp"})
    );
    let ids: Vec<&Value> = station["devices"]
        .as_array()
        .unwrap()
        .iter()
        .map(|d| &d["id"])
        .collect();
    assert_eq!(ids, [&json!(two), &json!(one)]);

    let bytes = std::fs::read(folder.join("streams/rec_0001/telemetry.f32")).unwrap();
    let x: Vec<f32> = bytes
        .as_chunks::<4>()
        .0
        .iter()
        .map(|b| f32::from_le_bytes(*b))
        .collect();
    assert_eq!(x.len(), 16_384 * 3);
    // The tones differ only in size, so at one sample every column over its size agrees.
    for frame in x.chunks(3) {
        let tone = frame[0] / 0.2;
        assert!((frame[1] / 0.8 - tone).abs() < 1e-3, "{frame:?}");
        assert!((frame[2] / 0.1 - tone).abs() < 1e-3, "{frame:?}");
    }
    assert_eq!((a.state(), b.state()), ("Idle".into(), "Idle".into()));
}

/// The Recorder opens at 12,800 Hz, which a module may not have: the refusal gives the
/// rates it does, and the module is let go.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_rate_a_lanxi_module_does_not_list_is_refused_with_the_ones_it_does() {
    let (e, at) = module("3050");
    let (mut c, _) = client().await;
    select(&mut c, &at).await;
    bind(&mut c, json!([row(1, "control", &at, "ai1")])).await;
    let cfg = json!({"acquisition": {"fs_hz": 12800}, "trigger": {"mode": "start", "record_s": 1}});
    c.ok("recorder.configure", json!({"config": cfg})).await;
    let said = c.refused("recorder.start", json!({})).await;
    let words = said["message"].as_str().unwrap();
    assert!(words.contains("12800 Hz"), "{said}");
    assert!(words.contains("16384"), "{said}");
    assert_eq!(e.state(), "Idle");
}

/// The 1024 Hz structure under the hammer: a 100 Hz mode that decays within a block.
const HAMMER_FS: f64 = 1024.0;
const MODE_W: f64 = std::f64::consts::TAU * 100.0 / HAMMER_FS;
const MODE_R: f64 = 0.985;

/// A blow of five samples, in volts, once every two seconds from one second on.
fn blow(n: i64) -> f64 {
    let k = (n - 1024).rem_euclid(2048);
    if n >= 1024 && k < 5 {
        0.5 * (std::f64::consts::PI * (k as f64 + 0.5) / 5.0).sin()
    } else {
        0.0
    }
}

/// A Modal Test by hammer on a module: the FRF is the structure's, in gain and in phase,
/// and the run drives nothing.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hammer_test_on_a_lanxi_module_measures_the_structure() {
    let e = Emulator::start(EmulatorParams {
        type_number: "3050".into(),
        firmware: "2.10.0.344".into(),
        // At 1024 Hz the usual 256 would leave the loop a quarter of a second with none.
        message_samples: 32,
        signal: std::sync::Arc::new(|input, sample, _| {
            let n = sample as i64;
            if input == 1 {
                return blow(n);
            }
            // The mode's impulse response summed over the last blow's samples.
            let since = (n - 1024).rem_euclid(2048);
            (0..5)
                .filter(|j| since >= *j)
                .map(|j| {
                    let k = (since - j) as f64;
                    blow(n - since + j) * 0.2 * MODE_R.powf(k) * (MODE_W * k).sin()
                })
                .sum()
        }),
        ..EmulatorParams::default()
    })
    .unwrap();
    let at = e.addr().to_string();
    let (mut c, _) = client().await;
    select(&mut c, &at).await;
    let mut rows = vec![
        modal::row(1, "lbf", 100.0, 1, "reference"),
        modal::row(2, "g", 50.0, 4, "response"),
    ];
    for (k, r) in rows.iter_mut().enumerate() {
        r["physical"] = json!({"device": at, "channel": format!("ai{}", k + 1)});
    }
    bind(&mut c, json!(rows)).await;
    let mut cfg = modal::impact_config();
    cfg["roving"]["points"]["count"] = json!(1);
    c.ok("modal_test.configure", json!({"config": cfg})).await;
    let s = c.ok("modal_test.start", json!({})).await;
    assert_eq!(s["source"], "HARDWARE", "{s}");
    c.ok("modal_test.arm", json!({})).await;
    modal::until(&mut c, Duration::from_secs(40), "one point", |s| {
        s["counts"]["totals"]["points_measured"] == 1
    })
    .await;
    c.ok("modal_test.end", json!({})).await;
    let fin = modal::until(&mut c, Duration::from_secs(20), "the end", |s| {
        s["state"] == "finished"
    })
    .await;
    let folder = PathBuf::from(fin["record"]["folder"].as_str().unwrap());
    modal::record_done(&mut c, &folder).await;
    assert_eq!(
        modal::read(&folder.join("run.json"))["station"]["class"],
        "lanxi_real"
    );
    let (_, frf, start, step) = modal::frf_records(&folder);
    // z^-1 on the unit circle, and the closed form of the impulse response above.
    for f in [60.0, 95.0, 100.0, 105.0, 200.0] {
        let line = ((f - start) / step).round() as usize;
        let w = std::f64::consts::TAU * (start + line as f64 * step) / HAMMER_FS;
        let z = |k: f64| (((w * k).cos()), -((w * k).sin()));
        let top = (
            0.2 * MODE_R * MODE_W.sin() * z(1.0).0,
            0.2 * MODE_R * MODE_W.sin() * z(1.0).1,
        );
        let (a, b) = (-2.0 * MODE_R * MODE_W.cos(), MODE_R * MODE_R);
        let bottom = (
            1.0 + a * z(1.0).0 + b * z(2.0).0,
            a * z(1.0).1 + b * z(2.0).1,
        );
        let d = bottom.0.powi(2) + bottom.1.powi(2);
        let want = (
            (top.0 * bottom.0 + top.1 * bottom.1) / d,
            (top.1 * bottom.0 - top.0 * bottom.1) / d,
        );
        let got = frf[0][0][0][line];
        let off = (got.0 - want.0).hypot(got.1 - want.1) / want.0.hypot(want.1);
        assert!(off < 0.01, "{f} Hz: {got:?} g/lbf, not {want:?}");
    }
    assert!(e.commands().iter().all(|c| !c.contains("generator")));
}

/// A drive row finds no output to bind, and a run that drives is refused by name. Neither
/// becomes a simulated run, and nothing on the module is changed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_that_drives_is_refused_on_a_lanxi_module() {
    for kind in ["3050", "EMULATED"] {
        let (e, at) = module(kind);
        let (mut c, _) = client().await;
        // A run set up on the simulator, whose table has a drive.
        let config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
        c.ok("random.configure", json!({ "config": config })).await;
        let sel = select(&mut c, &at).await;
        let refused = c.refused("random.arm", json!({})).await;
        assert_eq!(refused["reason"], "table_invalid", "{refused}");
        let s = c.ok("random.state", json!({})).await;
        assert_ne!(s["state"], "running", "{s}");
        assert!(c.of_topic("random.live").is_empty());

        // Nor can a drive be bound to the module, though it has outputs.
        let rev = c.ok("channels.get", json!({})).await["revision"].clone();
        let rows = json!([row(1, "control", &at, "ai1"), row(2, "drive", &at, "ao1")]);
        let refused = c
            .refused("channels.set", json!({"revision": rev, "channels": rows}))
            .await;
        assert_eq!(refused["reason"], "table_invalid", "{refused}");
        let error = &refused["detail"]["errors"][0];
        assert_eq!(error["reason"], "physical_channel_unknown", "{refused}");
        assert_eq!(error["channel"], 2, "{refused}");

        let list = c.ok("station.list", json!({})).await;
        assert_eq!(list["selected"]["class"], sel["class"], "still the module");
        assert!(
            e.commands().iter().all(|c| c.starts_with("GET ")),
            "nothing on it changed: {:?}",
            e.commands()
        );
    }
}

/// Both calibrations drive an output. On a LAN-XI module each is refused by name.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn station_calibration_on_a_lanxi_module_is_refused_by_name() {
    let (_e, at) = module("EMULATED");
    let (mut c, _) = client().await;
    select(&mut c, &at).await;
    let e = c
        .refused("calibrate.plan", json!({"mode": "calibrate"}))
        .await;
    assert_eq!(e["reason"], "plan_refused", "{e}");
    assert!(e["message"].as_str().unwrap().contains("LAN-XI"), "{e}");
}
