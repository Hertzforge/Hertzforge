//! Simulate mode (`sds-control --simulate`, `schema/PROTOCOL.md` "Simulate Mode"): a
//! control service that runs simulations only, so it can run beside the service that
//! holds the hardware. Its only station is the simulator, it never scans for or
//! selects NI hardware, the client sets the simulator's speed with the station, and
//! as a process it keeps its channel table and its runs in a folder of its own.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_hal::DiscoveredDevice;
use hertzforge_station::StationBuildError;
use sds_control::server::{Service, ServiceOptions};
use sds_control::station::{FixedScanner, NiScanner};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader};
use std::net::SocketAddr;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};
use support::{msine, options, plant_file, serve, sim_config, Client};

const LONG: Duration = Duration::from_secs(300);

/// A scanner that counts how often it is asked, and finds no driver.
struct Counting(Arc<AtomicUsize>);

impl NiScanner for Counting {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        self.0.fetch_add(1, Ordering::SeqCst);
        Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))
    }
}

/// Test options with the service's own simulator speed `speed`, in Simulate mode or
/// not, and the count of NI scans it makes.
fn opts(simulate: bool, speed: f64) -> (ServiceOptions, Arc<AtomicUsize>) {
    let mut o = options(
        FixedScanner(Ok(Vec::new())),
        speed,
        Duration::from_secs(600),
        Duration::from_secs(5),
    );
    let scans = Arc::new(AtomicUsize::new(0));
    o.scanner = Arc::new(Counting(scans.clone()));
    o.simulate = simulate;
    (o, scans)
}

async fn client(simulate: bool, speed: f64) -> (Client, Arc<AtomicUsize>) {
    let (o, scans) = opts(simulate, speed);
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    (c, scans)
}

fn sim(simulator: Value) -> Value {
    json!({"kind": "sim", "simulator": simulator})
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_simulator_is_the_only_station_and_ni_is_never_scanned_for() {
    let (mut c, scans) = client(true, 0.0).await;
    for params in [json!({}), json!({"rescan": true})] {
        let list = c.ok("station.list", params).await;
        let stations = list["stations"].as_array().unwrap();
        assert_eq!(stations.len(), 1, "{list}");
        assert_eq!(stations[0]["kind"], "sim");
        assert_eq!(list["selected"]["kind"], "sim");
        assert_eq!(list["selected"]["source"], "SIM");
    }
    let e = c
        .refused(
            "station.select",
            json!({"kind": "ni", "devices": ["cDAQ1Mod1"]}),
        )
        .await;
    assert_eq!(e["code"], "refused", "{e}");
    assert_eq!(e["reason"], "simulate_only", "{e}");
    assert!(
        e["message"].as_str().unwrap().contains("--simulate"),
        "the refusal says why: {e}"
    );
    let e = c
        .refused(
            "station.select",
            json!({"kind": "dt9837", "devices": ["DT9837A-1"], "acknowledge_experimental": true}),
        )
        .await;
    assert_eq!(e["reason"], "simulate_only", "{e}");
    for (method, params) in [
        (
            "station.select",
            json!({"kind": "lanxi", "devices": ["192.0.2.1"]}),
        ),
        (
            "station.addresses",
            json!({"kind": "lanxi", "addresses": ["192.0.2.1"]}),
        ),
    ] {
        let e = c.refused(method, params).await;
        assert_eq!(e["reason"], "simulate_only", "{method}: {e}");
    }
    assert_eq!(
        c.ok("station.list", json!({})).await["selected"]["kind"],
        "sim"
    );
    assert_eq!(scans.load(Ordering::SeqCst), 0, "no scan in Simulate mode");

    // The same requests of a service that holds hardware list NI and scan for it.
    let (mut c, scans) = client(false, 0.0).await;
    let list = c.ok("station.list", json!({})).await;
    let stations = list["stations"].as_array().unwrap();
    assert_eq!(stations.len(), 4, "{list}");
    assert_eq!(stations[1]["kind"], "ni");
    assert_eq!(stations[2]["kind"], "dt9837");
    assert_eq!(stations[3]["kind"], "lanxi");
    let e = c
        .refused(
            "station.select",
            json!({"kind": "ni", "devices": ["cDAQ1Mod1"]}),
        )
        .await;
    assert_eq!(e["reason"], "ni_driver_unavailable", "{e}");
    assert_eq!(scans.load(Ordering::SeqCst), 2);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_station_list_is_the_golden_frames() {
    let (mut c, _) = client(true, 0.0).await;
    let list = c.ok("station.list", json!({})).await;
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden/response_station_list_simulate.json");
    let golden: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    assert_eq!(list, golden["result"]);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_client_sets_the_simulators_speed_with_the_station() {
    let (mut c, _) = client(true, 0.0).await;
    // It starts at real time whatever the service's own speed is, and says so.
    let list = c.ok("station.list", json!({})).await;
    assert_eq!(list["selected"]["simulator"]["speed"], 1.0, "{list}");
    for (speed, want) in [(json!(0), 0.0), (json!(2.5), 2.5), (json!(1000), 1000.0)] {
        let r = c.ok("station.select", sim(json!({"speed": speed}))).await;
        assert_eq!(r["selected"]["simulator"]["speed"], want, "{r}");
        let list = c.ok("station.list", json!({})).await;
        assert_eq!(list["selected"]["simulator"]["speed"], want, "{list}");
    }
    // A selection that names no speed is at real time again; a named model keeps its
    // place beside the speed.
    for params in [
        json!({"kind": "sim"}),
        sim(json!({"speed": null})),
        sim(json!({})),
    ] {
        c.ok("station.select", sim(json!({"speed": 0}))).await;
        let r = c.ok("station.select", params).await;
        assert_eq!(r["selected"]["simulator"]["speed"], 1.0, "{r}");
    }
    let r = c
        .ok(
            "station.select",
            sim(json!({"speed": 4, "twr_structure": "twr-linear-4x4"})),
        )
        .await;
    assert_eq!(r["selected"]["simulator"]["speed"], 4.0, "{r}");
    assert_eq!(
        r["selected"]["simulator"]["twr_structure"],
        "twr-linear-4x4"
    );
    // So does a plant from a file.
    let dir = std::env::temp_dir().join(format!("sds-simulate-plant-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let (path, sha256) = plant_file(&dir);
    let r = c
        .ok(
            "station.select",
            sim(json!({"speed": 0.5, "plant": {"path": path, "sha256": sha256}})),
        )
        .await;
    assert_eq!(r["selected"]["simulator"]["speed"], 0.5, "{r}");
    assert_eq!(
        r["selected"]["simulator"]["plant"]["sha256"],
        sha256.as_str()
    );
    std::fs::remove_dir_all(&dir).ok();
    c.ok("station.select", sim(json!({"speed": 4}))).await;
    for bad in [json!(-0.5), json!(1000.5), json!("fast"), json!(true)] {
        let r = c
            .call_raw("station.select", sim(json!({"speed": bad})))
            .await;
        let e = &r["error"];
        assert_eq!(e["reason"], "bad_params", "{bad}: {r}");
        assert_eq!(e["detail"]["param"], "simulator.speed", "{bad}: {r}");
        // A refused selection changes nothing.
        let list = c.ok("station.list", json!({})).await;
        assert_eq!(list["selected"]["simulator"]["speed"], 4.0, "{bad}: {list}");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_service_not_in_simulate_mode_takes_no_speed_and_states_none() {
    let (mut c, _) = client(false, 0.0).await;
    let list = c.ok("station.list", json!({})).await;
    assert!(
        list["selected"]["simulator"].get("speed").is_none(),
        "{list}"
    );
    let r = c.call_raw("station.select", sim(json!({"speed": 0}))).await;
    let e = &r["error"];
    assert_eq!(e["reason"], "bad_params", "{r}");
    assert_eq!(e["detail"]["param"], "simulator.speed", "{r}");
    assert!(
        e["message"].as_str().unwrap().contains("--simulate"),
        "the refusal says where a speed is set: {r}"
    );
    let r = c.ok("station.select", json!({"kind": "sim"})).await;
    assert!(r["selected"]["simulator"].get("speed").is_none(), "{r}");
}

/// Configure and start a Random run of `full_level_s` at full level on the
/// simulator's own plant; the wall time from its start to its end, and its end.
async fn timed_run(c: &mut Client, full_level_s: f64) -> (Duration, Value) {
    c.ok(
        "random.configure",
        json!({"config": sim_config("auto", json!([{"db": 0}]), full_level_s)}),
    )
    .await;
    let t0 = Instant::now();
    c.ok("random.start", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    (t0.elapsed(), end)
}

/// The time at full level of the run that must outlast any unpaced run and that no
/// paced run can finish early, s.
const UNPACED_FULL_S: f64 = 120.0;
const PACED_FULL_S: f64 = 4.0;

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn at_speed_zero_a_run_does_not_wait_for_the_clock() {
    // The service's own speed is real time; only the station's can let the run go.
    let (mut c, _) = client(true, 1.0).await;
    c.ok("station.select", sim(json!({"speed": 0}))).await;
    let (took, end) = timed_run(&mut c, UNPACED_FULL_S).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert!(
        took.as_secs_f64() < UNPACED_FULL_S,
        "{UNPACED_FULL_S} s at full level took {took:?}: the run waited for the clock"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn with_no_speed_named_a_run_keeps_real_time() {
    // The service's own speed is unpaced; Simulate mode starts at real time all the same.
    let (mut c, _) = client(true, 0.0).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok(
        "random.configure",
        json!({"config": sim_config("auto", json!([{"db": 0}]), PACED_FULL_S)}),
    )
    .await;
    let t0 = Instant::now();
    c.ok("random.start", json!({})).await;
    // The speed is the station's, and the station is not changed under a live run.
    let e = c.refused("station.select", sim(json!({"speed": 0}))).await;
    assert_eq!(e["reason"], "run_active", "{e}");
    let end = c.wait_state("finished", LONG).await;
    let took = t0.elapsed();
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert!(
        took.as_secs_f64() >= PACED_FULL_S,
        "{PACED_FULL_S} s at full level took {took:?}: the run did not keep real time"
    );
    let list = c.ok("station.list", json!({})).await;
    assert_eq!(list["selected"]["simulator"]["speed"], 1.0, "{list}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_speed_is_the_stations_when_the_run_starts() {
    let (mut c, _) = client(true, 0.0).await;
    // Unpaced first, then back to real time: the second selection is the one that runs.
    c.ok("station.select", sim(json!({"speed": 0}))).await;
    c.ok("station.select", sim(json!({"speed": 2}))).await;
    let (took, end) = timed_run(&mut c, PACED_FULL_S).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert!(
        took.as_secs_f64() >= PACED_FULL_S / 2.0,
        "{PACED_FULL_S} s at full level at twice real time took {took:?}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_sine_takes_the_stations_speed_too() {
    let (o, _) = opts(true, 1.0);
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    msine::controller(&mut c, 4, 0, 4).await;
    c.ok("station.select", sim(json!({"speed": 0}))).await;
    let dwell_s = 60.0;
    let t0 = Instant::now();
    let end = msine::run_to_end(
        &mut c,
        msine::config(
            "sine-linear-4x4",
            4,
            0,
            4,
            msine::dwell(80.0, dwell_s),
            "matrix",
        ),
    )
    .await;
    let took = t0.elapsed();
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    assert_eq!(end["source"], "SIM");
    assert!(
        took.as_secs_f64() < dwell_s,
        "a {dwell_s} s dwell took {took:?}: the run waited for the clock"
    );
}

/// The starts of the test types that keep their own pace on the simulator.
const OWN_PACE: [(&str, &str); 6] = [
    ("mimo_shock.arm", "MIMO Shock"),
    ("mimo_shock.start", "MIMO Shock"),
    ("mimo_twr.arm", "MIMO TWR"),
    ("mimo_twr.start", "MIMO TWR"),
    ("recorder.start", "Recorder"),
    ("explorer.start", "Explorer"),
];

/// Random and MIMO Sine are timed above. The other test types that pace a simulated run
/// hand their run the same reading, `Service::sim_speed`, and a timed run of each would
/// add minutes for nothing a reading of the source does not show: every handler that
/// gives a run a speed gives it the station's, and the speed the process started with
/// is read once, where the service is made.
#[test]
fn every_test_type_that_paces_a_run_reads_the_stations_speed() {
    let src = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    let paced = [
        "server.rs",
        "server_calibrate.rs",
        "server_calibrate_sensor.rs",
        "server_mimo.rs",
        "server_mimo_mixed.rs",
        "server_mimo_sine.rs",
        "server_mixed.rs",
        "server_modal_test.rs",
        "server_model_finder.rs",
        "server_playback.rs",
        "server_shock.rs",
        "server_sine.rs",
        "server_srs.rs",
        "server_twr.rs",
    ];
    let mut started_with = Vec::new();
    for entry in std::fs::read_dir(&src).expect("the crate's sources") {
        let name = entry
            .expect("an entry")
            .file_name()
            .to_string_lossy()
            .into_owned();
        if !(name.starts_with("server") && name.ends_with(".rs")) {
            continue;
        }
        let text = std::fs::read_to_string(src.join(&name)).expect("a source file");
        // Calibration opens its station in a closure, which takes the speed as a value.
        let gives = if name == "server_calibrate.rs" || name == "server_calibrate_sensor.rs" {
            text.matches("let speed = self.sim_speed();").count()
        } else {
            text.matches("sim_speed: self.sim_speed()").count()
        };
        if paced.contains(&name.as_str()) {
            assert_eq!(gives, 1, "{name} gives its run the station's speed once");
        } else {
            assert!(
                !text.contains("sim_speed"),
                "{name} reads a speed and is not among the test types checked here"
            );
        }
        for (k, line) in text.lines().enumerate() {
            if line.contains("opts.sim_speed") {
                started_with.push(format!("{name}:{}: {}", k + 1, line.trim()));
            }
        }
    }
    assert_eq!(
        started_with.len(),
        1,
        "the speed the process started with is read once, where the service is made: {started_with:#?}"
    );
    assert!(
        started_with[0].starts_with("server.rs:"),
        "{started_with:#?}"
    );
    assert!(
        started_with[0].contains("unwrap_or(opts.sim_speed)"),
        "{started_with:#?}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_test_type_that_keeps_its_own_pace_is_refused_at_another_speed() {
    let (mut c, _) = client(true, 0.0).await;
    for speed in [0.0, 2.0] {
        c.ok("station.select", sim(json!({"speed": speed}))).await;
        for (verb, what) in OWN_PACE {
            let e = c.refused(verb, json!({})).await;
            assert_eq!(e["code"], "refused", "{verb} at {speed}: {e}");
            assert_eq!(e["reason"], "simulator_speed", "{verb} at {speed}: {e}");
            let words = e["message"].as_str().unwrap();
            assert!(
                words.starts_with(&format!("{what} keeps its own pace"))
                    && words.contains(&format!("the station's speed, {speed}"))
                    && words.contains("speed 1"),
                "{verb}: the refusal names the test type, the speed and the way out: {words}"
            );
        }
    }
    // At real time the speed is no reason to refuse: each is refused only for having
    // no setup yet.
    c.ok("station.select", sim(json!({"speed": 1}))).await;
    for (verb, _) in OWN_PACE {
        let e = c.refused(verb, json!({})).await;
        assert_eq!(e["reason"], "not_configured", "{verb} at 1: {e}");
    }
    // A service not in Simulate mode has no station speed to refuse for, whatever its
    // own speed is.
    let (mut c, _) = client(false, 0.0).await;
    for (verb, _) in OWN_PACE {
        let e = c.refused(verb, json!({})).await;
        assert_eq!(e["reason"], "not_configured", "{verb}: {e}");
    }
}

// ---- the process ------------------------------------------------------------------

/// The built service started with `args` on a free loopback port, with a scratch
/// data root that lists one simulated instrument, and the lines of its standard error.
struct Process {
    child: Child,
    lines: mpsc::Receiver<String>,
    seen: Vec<String>,
    addr: SocketAddr,
    root: std::path::PathBuf,
}

impl Process {
    fn start(args: &[&str]) -> Process {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let root = std::env::temp_dir().join(format!(
            "sds-control-simulate-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::create_dir_all(&root).unwrap();
        let list = json!({"format": "hertzforge-instruments/1", "instruments": [
            {"name": "chamber", "driver": "simulated_chamber", "title": "Chamber",
             "start_c": 20, "tau_s": 0.3, "period_s": 0.1, "timeout_s": 0.5}]});
        std::fs::write(root.join("instruments.json"), list.to_string()).unwrap();
        let mut child = Command::new(env!("CARGO_BIN_EXE_sds-control"))
            .args(args)
            .args(["--port", "0", "--watch-stdin"])
            .env("HERTZFORGE_DATA_ROOT", &root)
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("the built service starts");
        let stderr = child.stderr.take().unwrap();
        let (tx, lines) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(stderr).lines().map_while(Result::ok) {
                if tx.send(line).is_err() {
                    break;
                }
            }
        });
        let mut p = Process {
            child,
            lines,
            seen: Vec::new(),
            addr: "127.0.0.1:0".parse().unwrap(),
            root,
        };
        let line = p.wait_line("listening on ws://", Duration::from_secs(30));
        let at = line.split("ws://").nth(1).unwrap();
        p.addr = at[..at.find('/').unwrap()].parse().unwrap();
        p
    }

    /// The first line of standard error (seen or still to come) holding `text`.
    fn wait_line(&mut self, text: &str, wait: Duration) -> String {
        let deadline = Instant::now() + wait;
        loop {
            if let Some(l) = self.seen.iter().find(|l| l.contains(text)) {
                return l.clone();
            }
            let left = deadline.saturating_duration_since(Instant::now());
            match self.lines.recv_timeout(left) {
                Ok(l) => self.seen.push(l),
                Err(_) => panic!(
                    "no \"{text}\" within {wait:?}; the service said {:?}",
                    self.seen
                ),
            }
        }
    }

    /// Close the service's input and wait for it to exit; whether it exited well.
    /// Every line it wrote is then in `seen`.
    fn stop(&mut self) -> bool {
        drop(self.child.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(60);
        while Instant::now() < deadline {
            if let Ok(Some(status)) = self.child.try_wait() {
                while let Ok(l) = self.lines.recv_timeout(Duration::from_secs(5)) {
                    self.seen.push(l);
                }
                return status.success();
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        false
    }
}

impl Drop for Process {
    fn drop(&mut self) {
        // A test that failed before its stop leaves no process behind.
        drop(self.child.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(2);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = self.child.try_wait() {
                let _ = std::fs::remove_dir_all(&self.root);
                return;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

/// Claim control, replace the table's description of its first row, and run a short
/// Random test; the folder of the run's record.
async fn table_and_run(c: &mut Client, speed: Option<f64>) -> std::path::PathBuf {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    match speed {
        Some(s) => c.ok("station.select", sim(json!({"speed": s}))).await,
        None => c.ok("station.select", json!({"kind": "sim"})).await,
    };
    let table = c.ok("channels.get", json!({})).await;
    let mut rows = table["channels"].clone();
    rows[0]["description"] = json!("Kept by this service");
    c.ok(
        "channels.set",
        json!({"revision": table["revision"], "channels": rows}),
    )
    .await;
    c.ok(
        "random.configure",
        json!({"config": sim_config("auto", json!([{"db": 0}]), 1.0)}),
    )
    .await;
    c.ok("random.start", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let folder = msine::folder(&end);
    let run = msine::complete(&folder).await;
    assert_eq!(run["source"], "SIM", "{run}");
    folder
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_process_in_simulate_mode_keeps_its_table_and_runs_in_a_folder_of_its_own() {
    let mut p = Process::start(&["--simulate"]);
    let line = p.wait_line("listening on ws://", Duration::from_secs(1));
    assert!(line.ends_with(", simulations only"), "{line}");
    let own = p.root.join("simulate");
    let mut c = Client::connect(p.addr).await;
    assert_eq!(
        c.ok("station.list", json!({})).await["stations"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    let folder = table_and_run(&mut c, Some(0.0)).await;
    assert!(
        folder.starts_with(&own),
        "{} is not in {}",
        folder.display(),
        own.display()
    );
    assert!(own.join("channel_table.json").is_file());
    assert!(
        !p.root.join("channel_table.json").exists(),
        "nothing of the Simulate service's is in the data folder itself"
    );
    let outside: Vec<_> = std::fs::read_dir(&p.root)
        .unwrap()
        .map(|e| e.unwrap().file_name())
        .filter(|n| n != "simulate" && n != "instruments.json")
        .collect();
    assert!(outside.is_empty(), "{outside:?}");
    assert!(p.stop(), "the service said {:?}", p.seen);
    // The station's instruments are listed in the data folder itself, which this
    // service does not read: a simulation starts none of them.
    assert!(
        !p.seen.iter().any(|l| l.contains("instrument")),
        "{:?}",
        p.seen
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_process_not_in_simulate_mode_keeps_them_in_the_data_folder() {
    let mut p = Process::start(&[]);
    let line = p.wait_line("listening on ws://", Duration::from_secs(1));
    assert!(!line.contains("simulations only"), "{line}");
    let mut c = Client::connect(p.addr).await;
    assert_eq!(
        c.ok("station.list", json!({})).await["stations"]
            .as_array()
            .unwrap()
            .len(),
        4
    );
    let folder = table_and_run(&mut c, None).await;
    assert_eq!(
        folder.parent(),
        Some(p.root.as_path()),
        "{}",
        folder.display()
    );
    assert!(p.root.join("channel_table.json").is_file());
    assert!(!p.root.join("simulate").exists());
    p.wait_line(
        "sds-control: 1 instrument(s) started",
        Duration::from_secs(1),
    );
    assert!(p.stop(), "the service said {:?}", p.seen);
}
