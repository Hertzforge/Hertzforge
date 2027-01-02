//! Every Random run leaves a run folder (docs/run-folder.md): the record written at
//! arm, the log as it is made, the streams, the results and the end, on the
//! simulator through the protocol.
//!
//! Every run here is SIMULATED (`hertzforge-hal-sim` through the station factory);
//! nothing in this file is evidence about hardware.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{options, serve, sim_config, Client};

const LONG: Duration = Duration::from_secs(120);

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

fn read_json(path: &Path) -> Value {
    let text = std::fs::read_to_string(path).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    serde_json::from_str(&text).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

fn read_lines(path: &Path) -> Vec<Value> {
    std::fs::read_to_string(path)
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

/// Wait until the record says the run is complete.
fn wait_complete(folder: &Path, wait: Duration) {
    let t0 = Instant::now();
    loop {
        let done = folder.join("end.json").is_file()
            && read_json(&folder.join("run.json"))["complete"] == true;
        if done {
            return;
        }
        assert!(
            t0.elapsed() < wait,
            "the record of {} did not complete",
            folder.display()
        );
        std::thread::sleep(Duration::from_millis(20));
    }
}

/// A short auto run: two levels, a second at full level.
fn short_config() -> Value {
    let mut c = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0);
    c["operator"] = json!("A. Operator");
    c["article"] = json!("Bracket, serial 7");
    c["notes"] = json!("first article");
    c["specification"] = json!({"document": "Test procedure 12", "clause": "4.2"});
    c
}

async fn run_to_end(c: &mut Client, config: Value) -> (Value, PathBuf) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    let folder = PathBuf::from(
        end["record"]["folder"]
            .as_str()
            .expect("the state names the folder"),
    );
    (end, folder)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_random_run_leaves_a_complete_self_describing_folder() {
    let schema = Schema::load();
    let mut o = options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    // Unpaced, the simulator outruns any disk: buffers for the whole run, so no
    // frame is dropped.
    o.record.stream_buffer_s = 120.0;
    let svc = Service::with_options(o);
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    let config = short_config();
    let (end, folder) = run_to_end(&mut c, config.clone()).await;
    schema.assert_valid(&end, Some("randomState"));
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(end["record"]["streams"], "on");
    assert_eq!(end["record"]["problem"], Value::Null);
    wait_complete(&folder, LONG);

    let run = read_json(&folder.join("run.json"));
    assert_eq!(run["schema"], "hertzforge-run/1");
    assert_eq!(run["test"], "random");
    assert_eq!(run["source"], "SIM");
    assert_eq!(run["run_id"], end["run_id"]);
    assert_eq!(run["title"], config["title"]);
    assert_eq!(run["operator"], "A. Operator");
    assert_eq!(run["article"], "Bracket, serial 7");
    assert_eq!(run["notes"], "first article");
    assert_eq!(run["specification"]["clause"], "4.2");
    assert_eq!(run["sim"]["model"], "resonator_bank");
    assert!(run["sim"]["seed"].is_u64(), "{run}");
    assert_eq!(run["station"]["class"], "sim");
    assert_eq!(run["complete"], true);
    assert_eq!(run["recording"]["streams"], "on");
    assert!(run["run_uid"].as_str().unwrap().len() > 16);
    assert!(run["start"]["unix"].is_f64());
    let names: Vec<&str> = run["streams"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["name"].as_str().unwrap())
        .collect();
    assert_eq!(names, ["inputs", "drives"]);

    // The table as armed, every row in the protocol's spelling.
    let table = read_json(&folder.join("table.json"));
    let now = c.ok("channels.get", json!({})).await;
    assert_eq!(table["rows"], now["channels"]);
    assert_eq!(table["revision"], now["revision"]);
    assert_eq!(table["sha256"].as_str().unwrap().len(), 64);

    // The setup: the configuration exactly as accepted, and what it resolved to.
    let setup = read_json(&folder.join("setup.json"));
    assert_eq!(setup["config"], config);
    let points = setup["resolved"]["profile"]["breakpoints"]
        .as_array()
        .unwrap();
    assert_eq!(points.len(), 4);
    assert!(
        points.iter().all(|p| p["psd_g2_hz"].is_number()),
        "{points:?}"
    );
    assert_eq!(setup["resolved"]["schedule"]["levels"][1]["dwell_s"], 1);
    assert_eq!(setup["feasibility"]["verdict"], "not_evaluated");

    // The log: every entry the service gave, in order, with the record's own members.
    let log = read_lines(&folder.join("log.jsonl"));
    let wire = c.ok("random.log", json!({"since": 0})).await;
    let wire = wire["entries"].as_array().unwrap();
    assert_eq!(log.len(), wire.len(), "{log:?}");
    for (a, b) in log.iter().zip(wire) {
        assert_eq!(
            (&a["seq"], &a["kind"], &a["text"]),
            (&b["seq"], &b["kind"], &b["text"])
        );
    }
    let levels: Vec<&Value> = log.iter().filter(|e| e["kind"] == "level").collect();
    assert!(!levels.is_empty());
    assert!(
        levels.iter().all(|e| e["data"]["level_db"].is_number()),
        "{levels:?}"
    );
    assert!(log.iter().any(|e| e["frame"].is_u64()));

    // The streams: every enabled input and the drive, the same length.
    let inputs = read_json(&folder.join("streams/inputs/stream.json"));
    let drives = read_json(&folder.join("streams/drives/stream.json"));
    assert_eq!(
        inputs["channels"],
        json!([{"index": 1, "unit": "g", "description": "Control"}])
    );
    assert_eq!(drives["channels"][0]["unit"], "V");
    assert_eq!(inputs["complete"], true);
    let frames = inputs["frames"].as_u64().unwrap();
    assert!(frames > 8192, "{inputs}");
    let size = std::fs::metadata(folder.join("streams/inputs/telemetry.f32"))
        .unwrap()
        .len();
    assert_eq!(size, frames * 4);
    assert_eq!(inputs["gaps"], json!([]));
    assert_eq!(drives["output_latency_frames"]["how"], "declared");

    // Results: the reference, the identification and the spectra.
    for name in [
        "reference",
        "identification_frf",
        "identification_coherence",
        "control_psd",
        "response_psd",
        "drive_psd",
    ] {
        assert!(
            folder.join(format!("results/{name}.json")).is_file(),
            "{name}"
        );
    }
    let kept = read_lines(&folder.join("results/control_psd.jsonl"));
    assert!(kept.len() >= 2, "{kept:?}");
    assert_eq!(kept.last().unwrap()["why"], "end");

    let ended = read_json(&folder.join("end.json"));
    assert_eq!(ended["end"], end["end"]);
    assert_eq!(ended["run_uid"], run["run_uid"]);
    assert_eq!(ended["streams"]["inputs"]["drops"], 0);
}

fn read_f64(path: &Path, offset_bytes: usize, n: usize) -> Vec<f64> {
    let bytes = std::fs::read(path).unwrap();
    (0..n)
        .map(|i| {
            let at = offset_bytes + 8 * i;
            f64::from_le_bytes(bytes[at..at + 8].try_into().unwrap())
        })
        .collect()
}

/// An envelope abort keeps the spectra of the loop it tripped on, `why` `trip`,
/// with the composite the envelope judged: its worst line against the reference is
/// the trip's worst. Red when the record holds only the level and end spectra (the
/// accumulated estimate, which can read nearer the reference than the one judged).
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_envelope_abort_keeps_the_spectrum_it_tripped_on() {
    let o = options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let svc = Service::with_options(o);
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    // A band no loop's scatter stays inside: the first judged loop trips.
    let mut config = sim_config("auto", json!([{"db": 0}]), 5.0);
    config["profile"]["alarm_db"] = json!([0.2, 0.2]);
    config["profile"]["abort_db"] = json!([0.3, 0.3]);
    config["control"]["max_lines_out"] = json!(1);
    config["control"]["soft_start_db"] = json!(0);
    let (end, folder) = run_to_end(&mut c, config).await;
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    assert_eq!(end["end"]["trip"]["kind"], "envelope", "{end}");
    wait_complete(&folder, LONG);

    let kept = read_lines(&folder.join("results/control_psd.jsonl"));
    let whys: Vec<&str> = kept.iter().map(|k| k["why"].as_str().unwrap()).collect();
    assert!(whys.ends_with(&["trip", "end"]), "{whys:?}");
    let trip_at = whys.len() - 2;
    assert_eq!(kept[trip_at]["level_db"], 0.0);

    let reference = read_json(&folder.join("results/reference.json"));
    let n = reference["arrays"][1]["shape"][0].as_u64().unwrap() as usize;
    let refv = read_f64(
        &folder.join("results/reference.bin"),
        reference["arrays"][1]["offset"].as_u64().unwrap() as usize,
        n,
    );
    let control = read_json(&folder.join("results/control_psd.json"));
    let composite = &control["arrays"][1];
    assert_eq!(composite["name"], "composite");
    let record_bytes = std::fs::metadata(folder.join("results/control_psd.bin"))
        .unwrap()
        .len() as usize
        / kept.len();
    let judged = read_f64(
        &folder.join("results/control_psd.bin"),
        trip_at * record_bytes + composite["offset"].as_u64().unwrap() as usize,
        n,
    );
    let worst = judged
        .iter()
        .zip(refv.iter())
        .filter(|(_, r)| **r > 0.0)
        .map(|(m, r)| 10.0 * (m / r).log10())
        .fold(0.0f64, |a, d| if d.abs() > a.abs() { d } else { a });
    let tripped = end["end"]["trip"]["worst_db"].as_f64().unwrap();
    assert!(
        (worst - tripped).abs() < 0.02,
        "the trip record's worst line is {worst:.3} dB, the trip's {tripped} dB"
    );

    // Beside the estimate, the record keeps the loop's own composite: with one
    // control channel, that channel's spectrum from the loop.
    let own = &control["arrays"][2];
    assert_eq!(own["name"], "loop_composite");
    let at = |a: &serde_json::Value| {
        read_f64(
            &folder.join("results/control_psd.bin"),
            trip_at * record_bytes + a["offset"].as_u64().unwrap() as usize,
            n,
        )
    };
    let (own, channel) = (at(own), at(&control["arrays"][0]));
    assert!(
        own.iter()
            .zip(channel.iter())
            .all(|(a, b)| (a - b).abs() <= 1e-9 * b.abs().max(1e-30)),
        "the loop's own composite is not its one channel's spectrum"
    );
}

/// The outcome summary in `end.json` names an envelope abort as a protection,
/// by its trip, with no sender, and judges the composite on the spectra it
/// tripped on (the run trips at 0 dB before it is called full level). Red
/// without the summary.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_envelope_abort_is_named_a_protection_in_the_outcome() {
    let o = options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let mut config = sim_config("auto", json!([{"db": 0}]), 5.0);
    config["profile"]["alarm_db"] = json!([0.2, 0.2]);
    config["profile"]["abort_db"] = json!([0.3, 0.3]);
    config["control"]["max_lines_out"] = json!(1);
    config["control"]["soft_start_db"] = json!(0);
    let (end, folder) = run_to_end(&mut c, config).await;
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    wait_complete(&folder, LONG);
    let o = &read_json(&folder.join("end.json"))["outcome"];
    assert_eq!(o["module"], "random", "{o}");
    assert_eq!(o["reason"], "protection", "{o}");
    assert_eq!(o["protection"], "envelope", "{o}");
    assert_eq!(o["by"], Value::Null, "{o}");
    // The duration is the test time: the station's frames from the start to
    // the end over the loop's rate, the clock the time at full level is on.
    let run = read_json(&folder.join("run.json"));
    let ended = read_json(&folder.join("end.json"));
    let frames =
        ended["station_frames"].as_u64().unwrap() - run["start"]["station_frame"].as_u64().unwrap();
    let test_s = frames as f64 / run["grid"]["fs_hz"].as_f64().unwrap();
    assert!(
        (o["duration_s"].as_f64().unwrap() - test_s).abs() < 1e-3,
        "{test_s} {o}"
    );
    let composite = &o["judged"][0];
    assert_eq!(composite["label"], "control estimate", "{o}");
    assert!(composite["judged"].as_u64().unwrap() > 0, "{o}");
    assert_eq!(o["all_within"], false, "a 0.2 dB alarm band is left: {o}");
    assert_eq!(o["spectra"]["why"], "trip", "{o}");
    let worst = &composite["worst"][0];
    assert!(
        worst["hz"].is_number() && worst["error_db"].is_number(),
        "{o}"
    );
}

/// The arm gate: a record that cannot be written refuses the arm, naming the path
/// and the reason, and nothing is armed. Red if the arm went ahead without a record.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_data_folder_that_cannot_be_written_refuses_the_arm() {
    let mut o = options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    // The data folder is a file: no folder can be made in it.
    let blocked = o.data_root.join("not-a-folder");
    std::fs::create_dir_all(&o.data_root).unwrap();
    std::fs::write(&blocked, b"a file").unwrap();
    o.capture_root = Some(blocked.clone());
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok("random.configure", json!({ "config": short_config() }))
        .await;
    let e = c.refused("random.arm", json!({})).await;
    assert_eq!(e["reason"], "record_unwritable", "{e}");
    let message = e["message"].as_str().unwrap();
    assert!(
        message.contains(&blocked.display().to_string()),
        "{message}"
    );
    assert_eq!(e["detail"]["path"], blocked.display().to_string());
    assert!(!e["detail"]["reason"].as_str().unwrap().is_empty());
    let s = c.ok("random.state", json!({})).await;
    assert_eq!(s["state"], "configured", "{s}");
    assert!(s.get("record").is_none(), "{s}");
    // random.start arms first, and is refused the same way.
    let e = c.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "record_unwritable", "{e}");
}

/// `record.streams: false` keeps the record and leaves out the streams, and the
/// manifest says so.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn record_streams_false_writes_the_record_without_streams() {
    let addr = serve(Service::with_options(options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    )))
    .await;
    let mut c = Client::connect(addr).await;
    let mut config = short_config();
    config["record"] = json!({"streams": false});
    let (end, folder) = run_to_end(&mut c, config).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(end["record"]["streams"], "off");
    wait_complete(&folder, LONG);
    let run = read_json(&folder.join("run.json"));
    assert_eq!(run["recording"]["streams"], "off");
    assert_eq!(run["recording"]["why"], "switched off in the setup");
    assert_eq!(run["streams"], json!([]));
    assert!(!folder.join("streams").exists());
    assert!(folder.join("results/control_psd.json").is_file());
    let log = read_lines(&folder.join("log.jsonl"));
    assert!(log.iter().any(|e| e["kind"] == "record"), "{log:?}");
}

/// Below the free-space floor at arm, the run goes on without its streams, and its
/// state, its log and its manifest say why.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn below_the_free_space_floor_the_run_goes_on_without_streams() {
    let mut o = options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    o.record.free_space_floor_bytes = u64::MAX / 4;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let (end, folder) = run_to_end(&mut c, short_config()).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(end["record"]["streams"], "off");
    wait_complete(&folder, LONG);
    let run = read_json(&folder.join("run.json"));
    assert!(
        run["recording"]["why"].as_str().unwrap().contains("free"),
        "{run}"
    );
    let log = read_lines(&folder.join("log.jsonl"));
    let note = log
        .iter()
        .find(|e| e["kind"] == "record")
        .expect("a record entry");
    assert!(
        note["text"].as_str().unwrap().contains("not recorded"),
        "{note}"
    );
}

/// The run's timing does not depend on the disk: a record whose writer waits two
/// seconds before every write leaves the loop's timing and the run's outcome as
/// they are with no wait. The writer falls behind (the run ends before its record
/// does) and nothing reaches the loop. Simulated, paced at real time.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_writer_stalled_on_every_write_leaves_the_loop_and_the_outcome_unchanged() {
    async fn timed(delay: Duration) -> (Value, PathBuf, f64) {
        let mut o = options(
            no_driver(),
            1.0,
            Duration::from_secs(120),
            Duration::from_secs(5),
        );
        o.record.write_delay = delay;
        let addr = serve(Service::with_options(o)).await;
        let mut c = Client::connect(addr).await;
        c.ok("session.claim", json!({"name": "Shell"})).await;
        c.ok("station.select", json!({"kind": "sim"})).await;
        let config = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 2.0);
        c.ok("random.configure", json!({ "config": config })).await;
        c.ok("random.arm", json!({})).await;
        let t0 = Instant::now();
        c.ok("random.start", json!({})).await;
        let end = c.wait_state("finished", Duration::from_secs(300)).await;
        let wall = t0.elapsed().as_secs_f64();
        let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
        (end, folder, wall)
    }
    let (free, _, free_wall) = timed(Duration::ZERO).await;
    let (stalled, folder, stalled_wall) = timed(Duration::from_secs(2)).await;
    println!(
        "no wait: ended at {} s, elapsed {} s, wall {free_wall:.2} s; two seconds a write: ended at {} s, \
         elapsed {} s, wall {stalled_wall:.2} s",
        free["end"]["at_s"], free["elapsed_s"], stalled["end"]["at_s"], stalled["elapsed_s"]
    );
    assert_eq!(free["end"]["outcome"], "completed", "{free}");
    assert_eq!(
        stalled["end"]["outcome"], free["end"]["outcome"],
        "{stalled}"
    );
    assert_eq!(stalled["end"]["level_db"], free["end"]["level_db"]);
    let (a, b) = (
        free["elapsed_s"].as_f64().unwrap(),
        stalled["elapsed_s"].as_f64().unwrap(),
    );
    assert!((a - b).abs() < 0.5, "elapsed {a} s against {b} s");
    assert!(
        (free_wall - stalled_wall).abs() < 1.0,
        "wall {free_wall} s against {stalled_wall} s"
    );
    // The record is still being written: the run did not wait for it.
    assert!(!folder.join("end.json").exists(), "the writer kept up");
}

/// The log's phase changes, as `from>to`.
fn phase_changes(log: &[Value]) -> Vec<String> {
    log.iter()
        .filter(|e| e["kind"] == "state")
        .map(|e| {
            format!(
                "{}>{}",
                e["data"]["from"].as_str().unwrap_or("?"),
                e["data"]["to"].as_str().unwrap_or("?")
            )
        })
        .collect()
}

/// Why each spectrum record was kept, in order.
fn kept_whys(folder: &Path) -> Vec<String> {
    read_lines(&folder.join("results/control_psd.jsonl"))
        .iter()
        .map(|l| l["why"].as_str().unwrap_or("?").to_owned())
        .collect()
}

/// A stop from full level, however short its ramp, goes straight from full level
/// to ramping down: the state says so, the log has no step back to engaged, and
/// the record keeps the last loop at full level. `stop` says who ends it: the
/// schedule (auto) or the operator (manual, stopped once at full level).
async fn stop_from_full_level(ramp_s: f64, stop: bool) -> (Value, Vec<String>, Vec<String>) {
    let mut o = options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    o.record.stream_buffer_s = 120.0;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let levels = json!([{"db": -6, "dwell_s": 1}, {"db": 0}]);
    let mut config = if stop {
        sim_config("manual", levels, 60.0)
    } else {
        sim_config("auto", levels, 2.0)
    };
    config["control"]["shutdown_ramp_s"] = json!(ramp_s);
    config["control"]["level_ramp_s"] = json!(0);
    config["control"]["soft_start_db"] = json!(0);
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    if stop {
        c.wait_phase("engaged", LONG).await;
        c.ok("random.level", json!({"to_db": 0})).await;
        c.wait_phase("full_level", LONG).await;
        // a few loops at full level
        let loops = |c: &Client| {
            c.of_topic("random.live")
                .iter()
                .filter(|e| e.data()["phase"] == "full_level")
                .count()
        };
        let t0 = Instant::now();
        while loops(&c) < 3 && t0.elapsed() < LONG {
            c.pump(Duration::from_millis(20)).await;
        }
        c.ok("random.stop", json!({})).await;
    }
    let end = c.wait_state("finished", LONG).await;
    let states: Vec<String> = c
        .of_topic("random.state")
        .iter()
        .map(|e| format!("{}/{}", e.data()["state"], e.data()["phase"]).replace('"', ""))
        .collect();
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    wait_complete(&folder, LONG);
    let log = read_lines(&folder.join("log.jsonl"));
    println!("states: {states:?}\nphases: {:?}", phase_changes(&log));
    assert!(
        states.iter().any(|s| s == "stopping/ramping_down"),
        "random.state never said stopping: {states:?}"
    );
    (end, phase_changes(&log), kept_whys(&folder))
}

fn assert_stopped_through_ramp_down(phases: &[String], whys: &[String], end: &Value) {
    assert!(
        !phases.iter().any(|p| p == "full_level>engaged"),
        "the stop stepped back to engaged: {phases:?}"
    );
    assert!(
        phases.iter().any(|p| p == "full_level>ramping_down"),
        "the stop did not go from full level to ramping down: {phases:?}"
    );
    assert_eq!(
        phases.last().map(String::as_str),
        Some("ramping_down>stopped"),
        "{phases:?}"
    );
    assert!(
        whys.iter().any(|w| w == "full_level"),
        "no full-level record: {whys:?} ({end})"
    );
}

/// The end of the schedule with no shutdown ramp. Red before: full level, then
/// engaged, then stopped; no full-level record.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_schedule_end_with_no_ramp_still_passes_through_ramping_down() {
    let (end, phases, whys) = stop_from_full_level(0.0, false).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_stopped_through_ramp_down(&phases, &whys, &end);
}

/// The end of the schedule with a ramp shorter than one control loop (the loop
/// here is half a second). Red before: as with no ramp.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_schedule_end_with_a_ramp_inside_one_loop_passes_through_ramping_down() {
    let (end, phases, whys) = stop_from_full_level(0.1, false).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_stopped_through_ramp_down(&phases, &whys, &end);
}

/// The operator's stop at full level, with no ramp and with one inside a loop.
/// Red before: no ramping down with no ramp, and full level to engaged first.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_operator_stop_at_full_level_passes_through_ramping_down() {
    for ramp_s in [0.0, 0.1, 2.0] {
        let (end, phases, whys) = stop_from_full_level(ramp_s, true).await;
        assert_eq!(end["end"]["outcome"], "operator_stop", "{ramp_s} s: {end}");
        assert_stopped_through_ramp_down(&phases, &whys, &end);
    }
}

/// The outcome summary in `end.json` names the operator's stop and who sent it,
/// counts the time at full level and points at the spectra kept as the run left
/// full level. Red without the summary.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_operator_stop_names_its_sender_in_the_outcome() {
    let (end, _, whys) = stop_from_full_level(0.1, true).await;
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    let o = &read_json(&folder.join("end.json"))["outcome"];
    assert_eq!(o["module"], "random", "{o}");
    assert_eq!(o["reason"], "stop", "{o}");
    assert_eq!(o["outcome"], "operator_stop", "{o}");
    assert_eq!(o["by"], "Shell (controller)", "{o}");
    assert!(o["full_level_s"].as_f64().is_some_and(|s| s > 0.0), "{o}");
    let r = o["spectra"]["record"].as_u64().unwrap() as usize;
    assert_eq!(whys[r], "full_level", "{whys:?} {o}");
    assert!(o["judged"][0]["judged"].as_u64().unwrap() > 0, "{o}");
}

/// An abort at full level takes no ramp, so no spectra are kept as the run
/// leaves full level: the outcome judges the last loop at full level and points
/// at its record, the end record. Red when `spectra` was null there.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_abort_at_full_level_points_the_outcome_at_the_end_record() {
    let o = options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let mut config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    config["control"]["level_ramp_s"] = json!(0);
    config["control"]["soft_start_db"] = json!(0);
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    c.wait_phase("engaged", LONG).await;
    c.ok("random.level", json!({"to_db": 0})).await;
    c.wait_phase("full_level", LONG).await;
    let loops = |c: &Client| {
        c.of_topic("random.live")
            .iter()
            .filter(|e| e.data()["phase"] == "full_level")
            .count()
    };
    let t0 = Instant::now();
    while loops(&c) < 3 && t0.elapsed() < LONG {
        c.pump(Duration::from_millis(20)).await;
    }
    c.ok("random.abort", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    assert_eq!(end["end"]["outcome"], "operator_abort", "{end}");
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    wait_complete(&folder, LONG);
    let whys = kept_whys(&folder);
    assert!(!whys.iter().any(|w| w == "full_level"), "{whys:?}");
    let o = &read_json(&folder.join("end.json"))["outcome"];
    assert_eq!(o["reason"], "abort", "{o}");
    assert!(
        o["judged_on"]
            .as_str()
            .unwrap_or("")
            .starts_with("the last loop at full level"),
        "{o}"
    );
    assert_eq!(o["spectra"]["why"], "end", "{o}");
    let r = o["spectra"]["record"].as_u64().unwrap() as usize;
    assert_eq!(r + 1, whys.len(), "{whys:?} {o}");
    assert_eq!(whys[r], "end", "{whys:?} {o}");
    assert!(o["judged"][0]["judged"].as_u64().unwrap() > 0, "{o}");
    // The time at full level and the duration are on one clock.
    let (d, f) = (
        o["duration_s"].as_f64().unwrap(),
        o["full_level_s"].as_f64().unwrap(),
    );
    assert!(f > 0.0 && f <= d, "{o}");
    assert!(o["detail"].get("full_level_s_measured").is_none(), "{o}");
}

/// A stop sent in the middle of a long control loop at full level takes the drive
/// down at the next output block, and `random.state` says `stopping` /
/// `ramping_down` from the request on; the run still ends `operator_stop` at the
/// end of the loop the ramp arrives in, with the full-level record kept. The loop
/// here is five seconds and the stop comes 1.5 s into it. Red before the fix (the
/// first Random run on the NI bench with a 15 s loop): the drive held full level
/// and the state said `running` / `full_level` until the loop in progress ended.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_in_the_middle_of_a_long_loop_starts_down_at_the_next_block() {
    let mut o = options(
        no_driver(),
        1.0,
        Duration::from_secs(60),
        Duration::from_secs(5),
    );
    o.record.stream_buffer_s = 120.0;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let levels = json!([{"db": -6, "dwell_s": 1}, {"db": 0}]);
    let mut config = sim_config("manual", levels, 600.0);
    let (fs, n_pts, n_avg) = (8192.0, 2048.0, 20.0);
    let loop_s = n_pts * n_avg / fs; // five seconds
    config["acquisition"]["n_pts"] = json!(n_pts);
    config["acquisition"]["n_avg"] = json!(n_avg);
    config["control"]["shutdown_ramp_s"] = json!(1.0);
    config["control"]["level_ramp_s"] = json!(0);
    config["control"]["soft_start_db"] = json!(0);
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    c.wait_phase("engaged", LONG).await;
    c.ok("random.level", json!({"to_db": 0})).await;
    c.wait_phase("full_level", LONG).await;
    // One whole loop at full level, then 1.5 s into the next.
    let loop_ends = |c: &Client| {
        c.of_topic("random.live")
            .iter()
            .filter(|e| e.data()["phase"] == "full_level")
            .map(|e| e.data()["loop"].as_u64().unwrap_or(0))
            .max()
            .unwrap_or(0)
    };
    let first = loop_ends(&c);
    c.wait_for("a loop at full level", LONG, |e| {
        e.topic() == "random.live" && e.data()["loop"].as_u64().is_some_and(|n| n > first)
    })
    .await;
    // The connection that reads the state while the stop is pending, opened
    // here so it is not dropped for silence before the stop.
    let mut watcher = Client::connect(addr).await;
    c.pump(Duration::from_millis(1500)).await;

    let unix = |t: std::time::SystemTime| {
        t.duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs_f64()
    };
    let t0 = Instant::now();
    let t0_unix = unix(std::time::SystemTime::now());
    // The stop on one connection; another reads the state while it is pending.
    let stop = async {
        let answer = c.ok("random.stop", json!({})).await;
        (answer, t0.elapsed().as_secs_f64())
    };
    let watch = async {
        let mut seen: Vec<(f64, String)> = Vec::new();
        while t0.elapsed() < LONG {
            tokio::time::sleep(Duration::from_millis(100)).await;
            let s = watcher.ok("random.state", json!({})).await;
            let said = format!("{}/{}", s["state"], s["phase"]).replace('"', "");
            seen.push((t0.elapsed().as_secs_f64(), said.clone()));
            if said.starts_with("finished") {
                break;
            }
        }
        seen
    };
    let ((answer, answered_s), seen) = tokio::join!(stop, watch);
    println!("answered at +{answered_s:.2} s: {answer}");
    println!("random.state after the stop: {seen:?}");
    let end = c.wait_state("finished", LONG).await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");

    // The state: stopping from the first read after the request (0.1 s).
    let first_stopping = seen
        .iter()
        .find(|(_, s)| s == "stopping/ramping_down")
        .map(|(t, _)| *t);
    assert!(
        seen.first()
            .is_some_and(|(_, s)| s == "stopping/ramping_down"),
        "random.state after the stop: {seen:?}"
    );

    // The drive: the frame the request came at, from the log's station frames.
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    wait_complete(&folder, LONG);
    let log = read_lines(&folder.join("log.jsonl"));
    let anchor = log
        .iter()
        .rfind(|e| e["frame"].is_u64() && e["at_unix"].as_f64().is_some_and(|a| a <= t0_unix))
        .expect("a log entry with a frame before the stop");
    let req_frame = anchor["frame"].as_u64().unwrap() as f64
        + (t0_unix - anchor["at_unix"].as_f64().unwrap()) * fs;
    let drives = read_json(&folder.join("streams/drives/stream.json"));
    let width = drives["channels"].as_array().unwrap().len();
    let bytes = std::fs::read(folder.join("streams/drives/telemetry.f32")).unwrap();
    let samples: Vec<f32> = bytes
        .as_chunks::<4>()
        .0
        .iter()
        .map(|b| f32::from_le_bytes(*b))
        .collect();
    // Block rms of the first drive, 1/16 s blocks.
    let block = 512usize;
    let rms: Vec<f64> = samples
        .chunks_exact(width * block)
        .map(|b| {
            let s: f64 = b.iter().step_by(width).map(|&x| f64::from(x).powi(2)).sum();
            (s / block as f64).sqrt()
        })
        .collect();
    let req_block = (req_frame / block as f64) as usize;
    assert!(
        req_block > 40 && req_block < rms.len(),
        "{req_block} of {}",
        rms.len()
    );
    let mut before: Vec<f64> = rms[req_block - 40..req_block - 2].to_vec();
    before.sort_by(f64::total_cmp);
    let full = before[before.len() / 2];
    let drop_block = (req_block..rms.len())
        .find(|&k| rms[k] < full * 10f64.powf(-6.0 / 20.0))
        .expect("the drive never fell 6 dB");
    let drop_s = (drop_block as f64 + 1.0) * block as f64 / fs - req_frame / fs;
    println!(
        "full level {full:.4} V rms; the drive was 6 dB down {drop_s:.2} s after the stop, \
         the state said stopping at +{first_stopping:?} s, the answer came at +{answered_s:.2} s \
         (loop {loop_s:.1} s)"
    );
    // A 1 s ramp of 40 dB is 6 dB down in 0.15 s; allow the output queue and a block.
    assert!(
        drop_s < 0.6,
        "the drive was still at full level {drop_s:.2} s after the stop"
    );

    // The log: the request where it was asked for, not at the end of the loop.
    let asked: Vec<&Value> = log
        .iter()
        .filter(|e| e["data"]["action"] == "stop")
        .collect();
    assert_eq!(asked.len(), 1, "the request is logged once: {asked:?}");
    assert_eq!(asked[0]["text"], "stop requested by Shell (controller)");
    let late_s = asked[0]["at_unix"].as_f64().unwrap() - t0_unix;
    let late_frames_s = (asked[0]["frame"].as_u64().unwrap() as f64 - req_frame) / fs;
    println!("the request is in the log at +{late_s:.3} s, frame +{late_frames_s:.3} s");
    assert!(
        late_s < 0.6 && late_frames_s < 0.6,
        "the request was logged {late_s:.2} s after it was made, {late_frames_s:.2} s of frames"
    );

    // The rest as before: through ramping down, the full-level record kept.
    let phases = phase_changes(&log);
    assert_stopped_through_ramp_down(&phases, &kept_whys(&folder), &end);
}

/// An abort during a controlled stop's ramp-down ends the run `operator_abort`,
/// and the record says so as it does for a stop: an "abort requested by" entry
/// naming who sent it, and a state change to `aborted`, not `stopped`. Red
/// before: no request entry, and "ramping down to stopped".
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_abort_during_the_ramp_down_is_logged_and_ends_aborted() {
    let addr = serve(Service::with_options(options(
        no_driver(),
        1.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    )))
    .await;
    let mut c = Client::connect(addr).await;
    let mut config = sim_config("manual", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    config["control"]["shutdown_ramp_s"] = json!(20.0);
    config["control"]["soft_start_db"] = json!(0);
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    c.wait_phase("engaged", LONG).await;
    c.pump(Duration::from_millis(600)).await;
    let s = c.ok("random.stop", json!({})).await;
    assert_eq!(s["phase"], "ramping_down", "{s}");
    c.pump(Duration::from_millis(400)).await;
    let r = c.ok("random.abort", json!({})).await;
    assert_eq!(r["end"]["outcome"], "operator_abort", "{r}");
    assert_eq!(r["phase"], "aborted", "{r}");
    let folder = PathBuf::from(r["record"]["folder"].as_str().unwrap());
    wait_complete(&folder, LONG);
    let log = read_lines(&folder.join("log.jsonl"));
    let asked: Vec<&Value> = log
        .iter()
        .filter(|e| e["data"]["action"] == "abort")
        .collect();
    assert_eq!(asked.len(), 1, "{log:?}");
    assert!(
        asked[0]["text"]
            .as_str()
            .unwrap()
            .starts_with("abort requested by Shell"),
        "{}",
        asked[0]
    );
    let phases = phase_changes(&log);
    assert_eq!(
        phases.last().map(String::as_str),
        Some("ramping_down>aborted"),
        "{phases:?}"
    );
}

/// `random.reset` and `random.clear` while armed release the station and close
/// the armed run's folder as an end, not as a run that died: `end.json` with the
/// outcome `reset` or `cleared` and a message naming who, `run.json` complete, and
/// a log entry naming who. Red before: `complete` false, no `end.json`, no entry.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_reset_or_clear_while_armed_closes_the_armed_folder() {
    for (verb, outcome) in [("random.reset", "reset"), ("random.clear", "cleared")] {
        let addr = serve(Service::with_options(options(
            no_driver(),
            0.0,
            Duration::from_secs(30),
            Duration::from_secs(5),
        )))
        .await;
        let mut c = Client::connect(addr).await;
        c.ok("session.claim", json!({"name": "Shell"})).await;
        c.ok("station.select", json!({"kind": "sim"})).await;
        c.ok("random.configure", json!({ "config": short_config() }))
            .await;
        let armed = c.ok("random.arm", json!({})).await;
        assert_eq!(armed["state"], "armed", "{armed}");
        let folder = PathBuf::from(armed["record"]["folder"].as_str().unwrap());
        let after = c.ok(verb, json!({})).await;
        let want = if verb == "random.reset" {
            "configured"
        } else {
            "unconfigured"
        };
        assert_eq!(after["state"], want, "{after}");

        wait_complete(&folder, LONG);
        let ended = read_json(&folder.join("end.json"));
        assert_eq!(ended["end"]["outcome"], outcome, "{ended}");
        let message = ended["end"]["message"].as_str().unwrap();
        assert!(message.contains("Shell"), "{message}");
        assert_eq!(ended["end"]["level_db"], Value::Null, "{ended}");
        let log = read_lines(&folder.join("log.jsonl"));
        let asked = log
            .iter()
            .find(|e| e["data"]["action"] == outcome)
            .unwrap_or_else(|| panic!("no {outcome} entry: {log:?}"));
        assert!(asked["text"].as_str().unwrap().contains("Shell"), "{asked}");

        // The station is free: the next run arms.
        if verb == "random.clear" {
            c.ok("random.configure", json!({ "config": short_config() }))
                .await;
        }
        let again = c.ok("random.arm", json!({})).await;
        assert_eq!(again["state"], "armed", "{again}");
        c.ok("random.stop", json!({})).await;
    }
}

/// A ladder mode handed over before arm is the mode the run arms with, and the
/// setup says so in both places: `config` (the configuration the run armed with)
/// and `resolved`. Red before: `config` said auto, `resolved` manual.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_mode_change_before_arm_is_in_the_setups_config() {
    let addr = serve(Service::with_options(options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    )))
    .await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let config = short_config();
    assert_eq!(config["schedule"]["mode"], "auto");
    c.ok("random.configure", json!({ "config": config.clone() }))
        .await;
    c.ok("random.mode", json!({"mode": "manual"})).await;
    let armed = c.ok("random.arm", json!({})).await;
    assert_eq!(armed["mode"], "manual", "{armed}");
    let folder = PathBuf::from(armed["record"]["folder"].as_str().unwrap());
    let setup = read_json(&folder.join("setup.json"));
    assert_eq!(setup["resolved"]["schedule"]["mode"], "manual", "{setup}");
    assert_eq!(setup["config"]["schedule"]["mode"], "manual", "{setup}");
    // Everything else in it is the configuration as accepted.
    let mut want = config;
    want["schedule"]["mode"] = json!("manual");
    assert_eq!(setup["config"], want);
    c.ok("random.stop", json!({})).await;
}

/// The log has an entry where an alarm begins and one where it ends, in turn, so what a run
/// was in at full level can be read out of it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_alarms_beginning_and_its_end_are_in_the_log() {
    let o = options(
        no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    // A band the first loops' scatter leaves and the settled average does not.
    let mut config = sim_config("auto", json!([{"db": -6, "dwell_s": 2}, {"db": 0}]), 20.0);
    config["profile"]["alarm_db"] = json!([0.5, 0.5]);
    config["profile"]["abort_db"] = json!([12, 12]);
    let (end, folder) = run_to_end(&mut c, config).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    wait_complete(&folder, LONG);
    let events: Vec<Value> = read_lines(&folder.join("log.jsonl"))
        .into_iter()
        .filter(|e| e["kind"] == "alarm")
        .collect();
    for (i, e) in events.iter().enumerate() {
        let wanted = if i % 2 == 0 { "alarm" } else { "alarm_cleared" };
        assert_eq!(e["data"]["event"], wanted, "{events:#?}");
        assert_eq!(e["data"]["kind"], "envelope", "{e}");
        assert!(e["frame"].as_u64().is_some(), "{e}");
    }
    assert!(events.len() >= 2, "{events:#?}");
}
