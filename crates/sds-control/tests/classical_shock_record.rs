//! Every Classical Shock run leaves a run folder (docs/run-folder.md): the record
//! written at arm, the log as it is made, the streams of shots, each pulse's
//! results as it is judged, and the end, on the simulator through the protocol, on
//! the controller's own classical shock service.
//!
//! Every run here is SIMULATED (`hertzforge-hal-sim` through the station factory);
//! nothing in this file is evidence about hardware.

mod support;

use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_station::{BackendKind, StationBuildError, StationSpec};
use sds_control::record::{tap, Begin, RecordOptions, RunRecord, StreamSpec};
use sds_control::server::{Service, ServiceOptions};
use sds_control::shock::record::ShotRecording;
use sds_control::station::FixedScanner;
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicU64;
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{options, serve, Client};

const LONG: Duration = Duration::from_secs(120);

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

/// The service on the controller's own classical shock service, at `speed` times
/// real time (0 unpaced).
fn real(speed: f64) -> ServiceOptions {
    let mut o = options(
        no_driver(),
        speed,
        Duration::from_secs(60),
        Duration::from_secs(5),
    );
    o.shock_engine = None;
    o.mimo_driver = None;
    o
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

fn row(index: u32, role: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": role,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": 1000,
        "range_max": 10, "polarity": "positive", "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// A 1 g half-sine of 11 ms at 2048 Hz, three levels, a pulse each.
fn config(cooling_s: f64) -> Value {
    json!({
        "title": "Recorded Shock",
        "operator": "Operator",
        "article": "Bracket",
        "notes": "three levels",
        "specification": {"document": "Example procedure", "clause": "4.2"},
        "pulse": {"shape": "half_sine", "amplitude_g": 1, "duration_ms": 11},
        "acquisition": {"fs_hz": 2048,
                        "srs": {"f_lo_hz": 20, "f_hi_hz": 800, "bands_per_octave": 3}},
        "schedule": {"mode": "auto", "levels_db": [-12, -6, 0], "pulses": [1, 1, 1],
                     "advance": "count"},
        "spacing": {"cooling_s": cooling_s, "settling_s": 0, "compute_s": 0},
        "identification": {"duration_s": 0.5, "nfft": 512, "band_hz": [4, 800],
                           "review": false},
        "control": {"band_hz": [4, 800]},
        "limits": {"drive_vpk_ceiling": 2, "drive_vpk_abort": 3}
    })
}

async fn controller(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control"), row(2, "monitor"),
                                             row(3, "drive")]}),
    )
    .await;
}

async fn run_to_end(c: &mut Client, config: Value) -> (Value, PathBuf) {
    controller(c).await;
    c.ok("shock.configure", json!({ "config": config })).await;
    c.ok("shock.start", json!({})).await;
    let i = c
        .wait_for("the run's end", LONG, |e| {
            e.topic() == "shock.state" && e.data()["state"] == "finished"
        })
        .await;
    let end = c.events[i].data().clone();
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    (end, folder)
}

/// The standard, item by item, for a Classical Shock run on the simulator: the
/// table, the station, the setup as accepted and resolved, the limits, the law, the
/// timeline with its data, every enabled input and the drive as shots (the
/// identification and every pulse), every pulse's results the last included, the
/// provenance and a unit on every array.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_classical_shock_run_leaves_a_complete_self_describing_folder() {
    let schema = Schema::load();
    // Paced, twenty times over: with no clock at all the identification's steps come
    // faster than any disk and overrun the recorder's 4 s of buffer.
    let addr = serve(Service::with_options(real(20.0))).await;
    let mut c = Client::connect(addr).await;
    let (end, folder) = run_to_end(&mut c, config(0.05)).await;
    schema.assert_valid(&end, Some("shockState"));
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(end["record"]["streams"], "on");
    wait_complete(&folder, LONG);

    // 9. provenance; 2. the station
    let run = read_json(&folder.join("run.json"));
    assert_eq!(run["schema"], "hertzforge-run/1");
    assert_eq!(run["test"], "classical_shock");
    assert_eq!(run["source"], "SIM");
    assert_eq!(run["operator"], "Operator");
    assert_eq!(run["article"], "Bracket");
    assert_eq!(run["specification"]["clause"], "4.2");
    assert!(run["sim"]["seed"].is_u64(), "{run}");
    assert_eq!(run["station"]["class"], "sim");
    assert!(run["build"]["commit"].is_string());
    assert!(run["start"]["utc_offset_s"].is_i64());
    assert_eq!(run["complete"], true);
    let names: Vec<&str> = run["results"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| r["name"].as_str().unwrap())
        .collect();
    for want in [
        "pulse_reference",
        "srs_reference",
        "identification_frf",
        "identification_coherence",
        "pulse_srs",
        "pulses",
    ] {
        assert!(names.contains(&want), "{want} missing from {names:?}");
    }

    // 1. the table, every column
    let table = read_json(&folder.join("table.json"));
    assert_eq!(table["rows"].as_array().unwrap().len(), 3);
    assert_eq!(table["sha256"].as_str().unwrap().len(), 64);

    // 3-6. the setup as accepted and resolved, the limits, the control settings
    let setup = read_json(&folder.join("setup.json"));
    assert_eq!(setup["config"]["title"], "Recorded Shock");
    let r = &setup["resolved"];
    assert_eq!(r["pulse"]["shape"], "half_sine");
    assert_eq!(r["pulse"]["compensation"]["shape"], "rectangular");
    assert_eq!(r["tolerance"]["standard"], "mil_std_810_516");
    assert_eq!(r["tolerance"]["amplitude_frac_of_peak"], 0.15);
    assert_eq!(r["schedule"]["pulses"], json!([1, 1, 1]));
    assert_eq!(r["limits"]["drive_vpk_abort"], 3);
    assert_eq!(r["control"]["law"]["id"], "fd_correct");
    assert_eq!(r["acquisition"]["fs_hz"], 2048);
    assert_eq!(r["control_channel"], 1);
    assert_eq!(r["drive_channel"], 3);
    assert!(setup["derived"]["spacing_s"].is_number(), "{setup}");
    assert_eq!(setup["feasibility"]["verdict"], "not_evaluated");
    let law = read_json(&folder.join("law/law.json"));
    assert_eq!(law["id"], "fd_correct");
    assert_eq!(law["builtin"], true);

    // 7. the timeline: states, every pulse with its level and verdict, the end
    let log = read_lines(&folder.join("log.jsonl"));
    for (k, e) in log.iter().enumerate() {
        assert_eq!(e["seq"], k, "{e}");
    }
    let pulses: Vec<&Value> = log.iter().filter(|e| e["kind"] == "pulse").collect();
    assert_eq!(pulses.len(), 3, "{log:?}");
    for (k, p) in pulses.iter().enumerate() {
        assert_eq!(p["data"]["pulse"], k, "{p}");
        assert!(p["data"]["level_db"].is_number(), "{p}");
        assert_eq!(p["data"]["passed"], true, "{p}");
        assert!(p["frame"].is_u64(), "{p}");
    }
    assert!(log
        .iter()
        .any(|e| e["kind"] == "state" && e["data"]["to"] == "sysid"));
    let last = log.last().unwrap();
    assert_eq!(last["data"]["outcome"], "completed", "{last}");

    // 8. the data: every enabled input and the drive, one shot each for the steps to
    // the identification's level, the identification and every pulse
    for (name, width) in [("inputs", 2usize), ("drives", 1)] {
        let side = read_json(&folder.join(format!("streams/{name}/stream.json")));
        assert_eq!(side["complete"], true, "{side}");
        assert_eq!(side["channels"].as_array().unwrap().len(), width);
        let shots = side["shots"].as_array().unwrap();
        let steps = shots
            .iter()
            .take_while(|s| s["what"] == "identification_level")
            .count();
        assert!(steps > 0, "{side}");
        assert_eq!(shots.len(), steps + 4, "{side}");
        assert_eq!(shots[steps]["what"], "identification");
        // Every shot is its record and then four blocks (64 frames at this
        // rate) of silence: the identification's 1024 frames, and each pulse's
        // record, the pulse with margins of half a period of the 5 Hz band edge.
        assert_eq!(shots[steps]["frames"], 1024 + 256, "{side}");
        let mut at = 0;
        for (k, s) in shots.iter().enumerate() {
            assert_eq!(s["first_frame"], at, "{name} shot {k}: {s}");
            at += s["frames"].as_u64().unwrap();
            if k > steps {
                assert_eq!(s["what"], "pulse");
                assert_eq!(s["pulse"], k - steps - 1);
                assert_eq!(s["frames"], 1024 + 256, "{s}");
                assert!(s["level_db"].is_number());
                assert_eq!(
                    s["station_frame"].as_u64().unwrap(),
                    s["first_station_frame"].as_u64().unwrap() + s["pre_frames"].as_u64().unwrap()
                );
            }
        }
        assert_eq!(side["frames"], at, "{side}");
        let bytes = std::fs::metadata(folder.join(format!("streams/{name}/telemetry.f32")))
            .unwrap()
            .len();
        assert_eq!(bytes, at * width as u64 * 4);
    }
    // ... and the results of every pulse, the last included, as judged
    let lines = read_lines(&folder.join("results/pulses.jsonl"));
    assert_eq!(lines.len(), 3, "{lines:?}");
    assert_eq!(lines[2]["index"], 2);
    assert_eq!(lines[2]["passed"], true);
    assert_eq!(read_lines(&folder.join("results/pulse_srs.jsonl")).len(), 3);
    // 10. a unit on every array
    for name in &names {
        let d = read_json(&folder.join(format!("results/{name}.json")));
        for a in d["arrays"].as_array().unwrap() {
            assert!(a["unit"].is_string(), "{name}: {a}");
        }
    }
    let srs = read_json(&folder.join("results/pulse_srs.json"));
    assert_eq!(srs["kind"], "srs");
    let e = read_json(&folder.join("end.json"));
    assert_eq!(e["end"], end["end"]);
    assert_eq!(e["streams"]["inputs"]["drops"], 0);
}

/// The arm gate: a record that cannot be written refuses the arm, naming the path
/// and the reason, and nothing is armed. Red if the arm went ahead without a record.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_data_folder_that_cannot_be_written_refuses_the_shock_arm() {
    let mut o = real(0.0);
    let blocked = o.data_root.join("not-a-folder");
    std::fs::create_dir_all(&o.data_root).unwrap();
    std::fs::write(&blocked, b"a file").unwrap();
    o.capture_root = Some(blocked.clone());
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("shock.configure", json!({ "config": config(0.05) }))
        .await;
    let e = c.refused("shock.arm", json!({})).await;
    assert_eq!(e["reason"], "record_unwritable", "{e}");
    assert!(
        e["message"]
            .as_str()
            .unwrap()
            .contains(&blocked.display().to_string()),
        "{e}"
    );
    assert_eq!(e["detail"]["path"], blocked.display().to_string());
    let s = c.ok("shock.state", json!({})).await;
    assert_eq!(s["state"], "configured", "{s}");
    assert!(s.get("record").is_none(), "{s}");
    let e = c.refused("shock.start", json!({})).await;
    assert_eq!(e["reason"], "record_unwritable", "{e}");
}

/// `record.streams: false` keeps the record and its results and leaves out the
/// streams, and the manifest and the log say so.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn shock_record_streams_false_writes_the_record_without_streams() {
    let addr = serve(Service::with_options(real(0.0))).await;
    let mut c = Client::connect(addr).await;
    let mut cfg = config(0.05);
    cfg["record"] = json!({"streams": false});
    let (end, folder) = run_to_end(&mut c, cfg).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(end["record"]["streams"], "off");
    wait_complete(&folder, LONG);
    let run = read_json(&folder.join("run.json"));
    assert_eq!(run["recording"]["why"], "switched off in the setup");
    assert_eq!(run["streams"], json!([]));
    assert!(!folder.join("streams").exists());
    assert_eq!(read_lines(&folder.join("results/pulses.jsonl")).len(), 3);
    let log = read_lines(&folder.join("log.jsonl"));
    assert!(log.iter().any(|e| e["kind"] == "record"), "{log:?}");
}

/// The firing does not depend on the disk: a record whose writer waits two seconds
/// before every write leaves the pulses' starts, the levels fired and the outcome
/// as they are with no wait. The writer falls behind (the run ends long before its
/// record does) and nothing reaches the firing thread. Simulated, paced at real
/// time.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_writer_stalled_on_every_write_leaves_the_firing_and_the_outcome_unchanged() {
    async fn timed(delay: Duration) -> (Value, Vec<Value>, PathBuf, f64) {
        let mut o = real(1.0);
        o.record.write_delay = delay;
        let addr = serve(Service::with_options(o)).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        c.ok("shock.configure", json!({ "config": config(0.5) }))
            .await;
        c.ok("shock.arm", json!({})).await;
        let t0 = Instant::now();
        c.ok("shock.start", json!({})).await;
        let i = c
            .wait_for("the run's end", Duration::from_secs(300), |e| {
                e.topic() == "shock.state" && e.data()["state"] == "finished"
            })
            .await;
        let wall = t0.elapsed().as_secs_f64();
        let end = c.events[i].data().clone();
        let rows = c.ok("shock.pulses", json!({})).await["pulses"]
            .as_array()
            .unwrap()
            .clone();
        let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
        (end, rows, folder, wall)
    }
    let (free, free_rows, _, free_wall) = timed(Duration::ZERO).await;
    let (stalled, stalled_rows, folder, stalled_wall) = timed(Duration::from_secs(2)).await;
    let starts = |rows: &[Value]| -> Vec<f64> {
        rows.iter()
            .map(|r| r["at_s"].as_f64().unwrap())
            .collect::<Vec<_>>()
    };
    println!(
        "no wait: pulses at {:?} s, elapsed {} s, wall {free_wall:.2} s; two seconds a write: \
         pulses at {:?} s, elapsed {} s, wall {stalled_wall:.2} s",
        starts(&free_rows),
        free["elapsed_s"],
        starts(&stalled_rows),
        stalled["elapsed_s"]
    );
    assert_eq!(free["end"]["outcome"], "completed", "{free}");
    assert_eq!(
        stalled["end"]["outcome"], free["end"]["outcome"],
        "{stalled}"
    );
    assert_eq!(free_rows.len(), stalled_rows.len());
    for (a, b) in free_rows.iter().zip(&stalled_rows) {
        assert_eq!(a["commanded_db"], b["commanded_db"], "{a} against {b}");
        let (x, y) = (a["at_s"].as_f64().unwrap(), b["at_s"].as_f64().unwrap());
        assert!((x - y).abs() < 0.25, "a pulse at {x} s against {y} s");
    }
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

/// The simulator's caps under a station that plays every drive frame offered and
/// reads back as many frames as are asked for, so the test says exactly which
/// calls a shot sees.
struct Plain {
    caps: Caps,
}

impl Backend for Plain {
    fn caps(&self) -> Caps {
        self.caps.clone()
    }
    fn open(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn close(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn configure(
        &mut self,
        _table: &ChannelTable,
        _acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        Err(HalError::Unsupported("configure"))
    }
    fn arm(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn start(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn stop(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        out.fill(1.0);
        Ok(InputRead::Frames(out.len()))
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        Ok(drive.len())
    }
    fn poll_status(&mut self) -> BackendStatus {
        BackendStatus::default()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        Ok(())
    }
}

/// A Classical Shock pulse whose drive was committed and then withheld before its
/// start (the run held or stopped in the wait before it) keeps the two streams'
/// shots in step: the inputs get an empty shot that says nothing was played, and
/// the drive keeps what was committed. Red if the inputs skipped the withheld shot
/// (every later shot would sit one place early in the inputs against the drive).
/// The station wrapper alone, on the simulator's caps; nothing here is about
/// hardware.
#[test]
fn a_classical_shock_withheld_pulse_keeps_the_inputs_and_the_drive_in_step() {
    let caps =
        hertzforge_station::try_build_station_backend(BackendKind::Sim, &StationSpec::default())
            .unwrap()
            .backend
            .caps();
    let root = std::env::temp_dir().join(format!(
        "shock-shots-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let stream = |kind: &str, link| {
        let mut d = Map::new();
        d.insert("kind".into(), json!(kind));
        d.insert("fs_hz".into(), json!(1000));
        d.insert("channels".into(), json!([{"index": 1, "unit": "g"}]));
        d.insert("shots".into(), json!([]));
        StreamSpec {
            name: kind.into(),
            description: d,
            link,
        }
    };
    let (inputs, inputs_link) = tap::pair(1, 8, 64);
    let (drives, drives_link) = tap::pair(1, 8, 64);
    let mut manifest = Map::new();
    manifest.insert("test".into(), json!("classical_shock"));
    manifest.insert("source".into(), json!("SIM"));
    let record = RunRecord::open(
        Begin {
            root: root.clone(),
            name: "run".into(),
            manifest,
            table: json!({"rows": []}),
            setup: json!({"config": {}}),
            law: None,
            log: Vec::new(),
            streams: vec![stream("inputs", inputs_link), stream("drives", drives_link)],
        },
        &RecordOptions::default(),
        Box::new(|_, _| {}),
    )
    .unwrap();
    let status = record.status();
    let mut b = ShotRecording::wrap(
        Box::new(Plain { caps }),
        inputs,
        drives,
        Arc::new(AtomicU64::new(0)),
    );
    let mut frame = [0.0f32; 4];
    // the identification and a pulse played, a pulse withheld, then one played
    for played in [true, true, false, true] {
        b.write_drive(&[0.5; 4]).unwrap();
        if played {
            b.start().unwrap();
            b.read_input(&mut frame).unwrap();
        }
        b.stop().unwrap();
    }
    drop(b);
    record.finish(Map::new());
    let t0 = Instant::now();
    while !status.finished() {
        assert!(t0.elapsed() < LONG, "the writer did not finish");
        std::thread::sleep(Duration::from_millis(5));
    }
    let side = |name: &str| read_json(&status.folder.join(format!("streams/{name}/stream.json")));
    let (i, d) = (side("inputs"), side("drives"));
    let frames = |v: &Value| -> Vec<u64> {
        v["shots"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s["frames"].as_u64().unwrap())
            .collect()
    };
    assert_eq!(frames(&i), vec![4, 4, 0, 4], "{i}");
    assert_eq!(frames(&d), vec![4, 4, 4, 4], "{d}");
    assert_eq!(i["shots"][2]["played"], false, "{i}");
    for k in [0, 1, 3] {
        assert!(i["shots"][k].get("played").is_none(), "{i}");
    }
    let _ = std::fs::remove_dir_all(&root);
}
