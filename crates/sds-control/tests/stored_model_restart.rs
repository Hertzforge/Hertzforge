//! The service killed outright at each stage of a run that uses a stored model: the next
//! service finds no run under way, the model and its ledger can be used, and a hold that no
//! person answered is met again. The built `sds-control` binary runs with a scratch data
//! root, on the simulator.

mod support;

use serde_json::{json, Value};
use std::io::{BufRead, BufReader};
use std::process::{Child, Command, Stdio};
use support::stored_model::{
    self, reading, set_rows, signed, start, start_and_check, wait, Bench, Kind, Seated, BAND, FS,
    NPTS,
};
use support::Client;

fn config() -> Value {
    json!({
        "title": "Bracket Random", "article": "Bracket",
        "profile": {"breakpoints": [{"freq_hz": BAND.0, "psd_g2_hz": 1e-3},
                                    {"freq_hz": BAND.1, "psd_g2_hz": 1e-3}],
                    "alarm_db": [3, 3], "abort_db": [9, 9]},
        "acquisition": {"fs_hz": FS, "n_pts": NPTS, "n_avg": 16},
        "schedule": {"mode": "auto", "full_level_s": 8,
                     "levels": [{"db": -6, "dwell_s": 8}, {"db": 0}]},
        "control": {"review_after_sysid": false, "level_ramp_s": 1, "shutdown_ramp_s": 1,
                    "max_lines_out": 60, "pretest": {"averages": 10, "level_db": -20}},
        "limits": [], "feasibility": null
    })
}

static RANDOM: Kind = Kind {
    module: "random",
    config,
    wider: config,
    rows: stored_model::rows,
    reference: None,
    at_a_level: "engaged",
    first_level_db: -6.0,
    under_way: &["sysid", "engaged", "full_level", "awaiting_review"],
    state: "randomState",
    starts_at_level: true,
};

/// The service as its own process. Dropping it kills it, as a loss of power would.
struct Process(Child);

impl Drop for Process {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

async fn process(b: &Bench, structure: &(String, String)) -> (Process, Seated) {
    let mut child = Command::new(env!("CARGO_BIN_EXE_sds-control"))
        .args(["--port", "0", "--simulate"])
        .env("HERTZFORGE_DATA_ROOT", &b.dir)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the built service starts");
    let lines = BufReader::new(child.stderr.take().unwrap()).lines();
    let p = Process(child);
    let mut lines = lines.map_while(Result::ok);
    let line = lines.find(|l| l.contains("listening on ws://")).unwrap();
    std::thread::spawn(move || lines.for_each(drop));
    let at = line.split("ws://").nth(1).unwrap();
    let addr = at[..at.find('/').unwrap()].parse().unwrap();
    let mut c = b.seated(Client::connect(addr).await);
    c.ok("session.claim", json!({"name": "Shell"})).await;
    let plant = json!({"path": structure.0, "sha256": structure.1});
    let select = json!({"kind": "sim", "simulator": {"plant": plant, "speed": 20}});
    c.ok("station.select", select).await;
    set_rows(&mut c, (b.kind.rows)()).await;
    let s = c.done("state", json!({})).await;
    assert_eq!(s["state"], "unconfigured", "no run is under way: {s}");
    c.configure((b.kind.config)()).await;
    (p, c)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_service_killed_at_any_stage_loses_no_hold() {
    let b = Bench::new(&RANDOM, "killed");
    let original = b.original();
    let moved = b.structure("moved", hertzforge_hal_sim::plants::modal_4x4_moved(), 1.0);
    let hash = b.store(&original).await;
    // Before there is a verdict there is nothing to answer, and the next run is checked.
    for stage in ["loaded", "waiting for the check", "in the burst"] {
        let (p, mut c) = process(&b, &moved).await;
        c.done("model.load", b.load(&hash, "step")).await;
        if stage != "loaded" {
            start(&mut c).await;
        }
        if stage == "in the burst" {
            c.done("model.check", json!({})).await;
            c.pump(std::time::Duration::from_millis(300)).await;
        }
        drop(p);
        assert!(b.ledger().is_empty(), "{stage}");
    }
    let (p, mut c) = process(&b, &moved).await;
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    drop(p);
    assert_eq!(b.actions(), ["stopped_for_person"]);

    // The article is as it was measured, and still nobody has said why the check held. Killed
    // in that second hold as well, the next run still holds.
    for _ in 0..2 {
        let (p, mut c) = process(&b, &original).await;
        c.done("model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        assert_eq!(m["waiting"], "acknowledge", "{m}");
        let because = m["hold"]["because"].as_array().unwrap();
        assert!(because.contains(&json!("earlier_hold")), "{m}");
        drop(p);
    }
    let (p, mut c) = process(&b, &original).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start_and_check(&mut c).await;
    c.done("model.acknowledge", signed("The structure is off"))
        .await;
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    drop(p);
    // The word that was given is kept, whatever became of the run it was given in.
    assert_eq!(b.actions().last().unwrap(), "accepted_by_person");
    let (_p, mut c) = process(&b, &original).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    c.done("model.check", json!({})).await;
    let m = reading(&mut c).await;
    assert_eq!(m["waiting"], Value::Null, "{m}");
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
}

/// Two services on one data root, both with the changed article: each one's hold is kept, and
/// each one's is met by the other, which had loaded its model before there was any.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn two_services_on_one_data_root_keep_and_meet_each_others_holds() {
    let b = Bench::new(&RANDOM, "two");
    let original = b.original();
    let moved = b.structure("moved", hertzforge_hal_sim::plants::modal_4x4_moved(), 1.0);
    let hash = b.store(&original).await;
    let (_p, mut same) = process(&b, &original).await;
    same.done("model.load", b.load(&hash, "step")).await;
    let (_q, mut one) = process(&b, &moved).await;
    let (_r, mut two) = process(&b, &moved).await;
    for c in [&mut one, &mut two] {
        c.done("model.load", b.load(&hash, "step")).await;
        start(c).await;
    }
    one.done("model.check", json!({})).await;
    two.done("model.check", json!({})).await;
    for c in [&mut one, &mut two] {
        let m = reading(c).await;
        assert_eq!(m["waiting"], "acknowledge", "{m}");
    }
    // A simulating service keeps its own under the data root.
    let kept = b.registered_in(&b.dir.join(sds_control::SIMULATE_DATA_DIR));
    assert_eq!(kept.len(), 2, "{kept:?}");
    assert_eq!(b.actions(), ["stopped_for_person", "stopped_for_person"]);
    let m = start_and_check(&mut same).await;
    assert_eq!(m["checks"][0]["verdict"], "current", "{m}");
    assert_eq!(m["hold"]["because"], json!(["earlier_hold"]), "{m}");
}
