//! A Model Finder model on the simulator as it ships, with no structure given to it: every
//! test that starts from the model plays what the model was measured on, so an article nobody
//! touched reads Current; and a model of another structure is refused before anything drives.

mod support;

use serde_json::{json, Value};
use support::stored_kinds::{mixed::MIXED, random::RANDOM, twr::TWR};
use support::stored_model::{
    identity, set_rows, start_and_check, wait, Bench, Kind, Seated, BAND, FS, LONG, NPTS, PERSON,
};
use support::{finder, options, serve, Client};

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use std::time::Duration;

/// A service as it ships, on the simulator with no structure of its own, and the table `rows`.
async fn plain(b: &Bench, rows: Value) -> Client {
    let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )));
    let mut o = options(scanner, b.speed, LONG, Duration::from_secs(5));
    // The engines a shipped service has.
    (o.mimo_driver, o.twr_engine) = (None, None);
    o.data_root = b.dir.clone();
    o.capture_root = Some(b.dir.join("runs"));
    let mut c = Client::connect(serve(Service::with_options(o)).await).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    select(&mut c, None).await;
    set_rows(&mut c, rows).await;
    c
}

/// The simulator, with the structure of a file or with none.
async fn select(c: &mut Client, file: Option<&(String, String)>) {
    let sim = match file {
        Some((path, sha256)) => json!({"plant": {"path": path, "sha256": sha256}}),
        None => json!({"plant": null}),
    };
    c.ok("station.select", json!({"kind": "sim", "simulator": sim}))
        .await;
}

/// Run Model Finder to its end. Answers the model's folder and hash.
async fn found(c: &mut Client, mut config: Value) -> (String, String) {
    // Unpaced, the station runs far ahead of the disk.
    config["record"] = json!({"streams": false});
    c.ok("model_finder.configure", json!({ "config": config }))
        .await;
    c.ok("model_finder.arm", json!({})).await;
    c.ok("model_finder.start", json!({})).await;
    let end = finder::until(c, "the end", |s| s["state"] == "finished").await;
    // The structures the simulator ships do not change with level, and none is said to.
    let read = end["resonances"].as_array().expect("the resonances");
    let of = |r: &Value, k: &str| r[k].as_f64().expect("a number");
    let still = |r: &Value| of(r, "change_percent").abs() < of(r, "told_percent");
    assert!(!read.is_empty() && read.iter().all(still), "{read:?}");
    let of = |k: &str| end["model"][k].as_str().map(str::to_owned);
    let model = of("folder").zip(of("content_hash"));
    model.unwrap_or_else(|| panic!("no model was stored: {} {}", end["end"], end["model"]))
}

/// One control, one limit gauge and one drive, on the band and the grid of the other tests.
fn one_drive() -> Value {
    let df = FS / NPTS as f64;
    let freqs: Vec<f64> = (0..NPTS / 2)
        .map(|k| k as f64 * df)
        .filter(|f| (BAND.0..=BAND.1).contains(f))
        .collect();
    let flat = json!({"kind": "inline", "freqs_hz": freqs, "n": 1,
                      "re": vec![1e-3; freqs.len()], "im": vec![0.0; freqs.len()]});
    json!({
        "title": "Bracket Model", "operator": "A. Operator", "article": "Bracket",
        "channels": {"controls": [{"channel": 1}],
                     "drives": [{"channel": 3, "ceiling_vrms": 5}],
                     "limits": [{"channel": 2, "ceiling": 10}]},
        "estimation": {"fs_hz": FS, "n_pts": NPTS},
        "series": [{"name": "Qualification", "reference": flat}],
        "levels": {"ladder_db": [-12, -6, 0]},
        "identity": article(),
    })
}

/// The article as the Model Finder setup names it, which says nothing of a fixture.
fn article() -> Value {
    json!({"design": identity("SN 1")["design"], "unit": {"serial": "SN 1"}})
}

fn load(model: &(String, String), mode: &str) -> Value {
    json!({"path": model.0, "content_hash": model.1, "mode": mode, "identity": article(),
           "untouched": {"reason": "Nothing was moved since the survey"}, "operator": PERSON})
}

/// The refusal of a model of another structure, which names both.
fn assert_other_structure(e: &Value, model: &str, here: &str) {
    assert_eq!(e["reason"], "model_other_structure", "{e}");
    assert_eq!(e["detail"]["measured_on"], model, "{e}");
    assert_eq!(e["detail"]["runs_on"], here, "{e}");
}

/// The simulator as it ships, one drive: Random, Mixed Mode and TWR each start from the model
/// Model Finder has just stored, and each check finds the article as it was.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_finder_model_reads_current_in_every_single_drive_test() {
    let b = Bench::new(&TWR, "plain");
    let mut c = plain(&b, (TWR.rows)()).await;
    let model = found(&mut c, one_drive()).await;
    drop(c);
    let kinds: [(&'static Kind, &str); 3] = [
        (&RANDOM, "start_at_level"),
        (&MIXED, "step"),
        (&TWR, "step"),
    ];
    for (kind, mode) in kinds {
        let client = plain(&b, (TWR.rows)()).await;
        let mut c = Seated { kind, client };
        c.configure((kind.config)()).await;
        c.done("model.load", load(&model, mode)).await;
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        eprintln!("{} {}", kind.module, check["reading"]["worst_third_octave"]);
        assert_eq!(check["verdict"], "current", "{}: {check}", kind.module);
        assert_eq!(m["hold"], Value::Null, "{}: {m}", kind.module);
        // The run goes on by itself, with the model in place of its identification.
        wait(&mut c, "a level", |d| d["phase"] == kind.at_a_level).await;
        c.done("stop", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
    }
    assert_eq!(b.registered(), Vec::<Value>::new());
}

/// A model of one of the simulator's structures is refused on another, in every mode, when it
/// is loaded and when the simulator changes after that. Nothing is driven, the model's ledger
/// has no entry and no hold is raised.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_of_another_simulated_structure_is_refused_before_anything_drives() {
    let b = Bench::new(&RANDOM, "plain-other");
    let mut c = plain(&b, (TWR.rows)()).await;
    let model = found(&mut c, one_drive()).await;
    drop(c);
    let file = b.original();
    for (kind, mode) in [(&RANDOM, "step"), (&MIXED, "step"), (&TWR, "step")] {
        let client = plain(&b, (TWR.rows)()).await;
        let mut c = Seated { kind, client };
        c.configure((kind.config)()).await;
        select(&mut c, Some(&file)).await;
        for mode in [mode, "compare"] {
            let e = c.not_done("model.load", load(&model, mode)).await;
            assert_other_structure(&e, "resonator_bank", "structure_file");
        }
    }
    // Loaded where it is right, and the simulator changed after it.
    let client = plain(&b, (TWR.rows)()).await;
    let mut c = Seated {
        kind: &RANDOM,
        client,
    };
    c.configure((RANDOM.config)()).await;
    c.done("model.load", load(&model, "step")).await;
    select(&mut c, Some(&file)).await;
    let e = c.not_done("start", json!({})).await;
    assert_other_structure(&e, "resonator_bank", "structure_file");
    assert!(!std::path::Path::new(&format!("{}.ledger.json", model.0)).exists());
    assert_eq!(b.registered(), Vec::<Value>::new());
    // And as it was, it runs.
    select(&mut c, None).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "current", "{m}");
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
}
