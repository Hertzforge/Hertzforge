//! A Model Finder model on the simulator as it ships, with no structure given to it: every
//! test that starts from the model plays what the model was measured on, so an article nobody
//! touched reads Current; and a model of another structure is refused before anything drives.

mod support;

use serde_json::{json, Value};
use support::stored_kinds::{mixed::MIXED, random::RANDOM, twr::TWR};
use support::stored_model::{
    identity, set_rows, softening, start_and_check, structure_file, wait, Bench, Kind, Seated,
    BAND, FS, LONG, NPTS, PERSON,
};
use support::{finder, options, serve, Client};

use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use std::time::Duration;

/// A service as it ships, on the simulator with no structure of its own, and the table `rows`.
async fn plain(b: &Bench, rows: Value) -> Client {
    serving(b, rows, false).await
}

/// The same, with a structure's file played in Mixed Mode and TWR too where `files_everywhere`.
async fn serving(b: &Bench, rows: Value, files_everywhere: bool) -> Client {
    let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )));
    let mut o = options(scanner, b.speed, LONG, Duration::from_secs(5));
    // The engines a shipped service has.
    (o.mimo_driver, o.twr_engine) = (None, None);
    o.plant_file_in_mixed_and_twr = files_everywhere;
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
    let over = |s: &Value| s["state"] == "finished" || s["state"] == "held";
    let end = finder::until(c, "the end", over).await;
    assert_eq!(end["hold"], Value::Null, "an article nobody touched");
    // The structures the simulator ships do not change with level, and none is said to.
    let read = end["resonances"].as_array().expect("the resonances");
    let of = |r: &Value, k: &str| r[k].as_f64().expect("a number");
    let still = |r: &Value| of(r, "change_percent").abs() < of(r, "told_percent");
    assert!(
        !read.is_empty() && read.iter().all(still),
        "{read:?} {}",
        end["end"]
    );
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

/// What the shell fills in for Model Finder and for each test that starts from its model.
fn shell_defaults() -> Value {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../schema/golden/shell_defaults.json"
    );
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

/// The reference the service builds from the shell's `params`, with a table for each of `n`.
async fn built(c: &mut Client, mut params: Value, n: usize) -> Value {
    let table = params["tables"][0].clone();
    params["tables"] = (1..=n)
        .map(|k| json!({"label": format!("Control {k}"), "rows": table["rows"]}))
        .collect();
    c.ok("mimo_random.reference.build_breakpoints", params)
        .await["reference"]
        .clone()
}

/// Model Finder's setup for one drive as the shell fills it in, at a frame of `n_pts` samples.
async fn filled_in(c: &mut Client, n_pts: u32) -> Value {
    let own = &shell_defaults()["model_finder"]["one_drive"];
    let mut config = one_drive();
    config["levels"] = own["levels"].clone();
    let mut reference = own["reference"].clone();
    for grid in [&mut config["estimation"], &mut reference["grid"]] {
        *grid = own["estimation"].clone();
        grid["n_pts"] = json!(n_pts);
    }
    config["series"][0]["reference"] = built(c, reference, 1).await;
    config
}

/// The test's own band and lines as the shell fills them in.
fn test_filled_in(kind: &Kind) -> Value {
    let mut config = (kind.config)();
    let own = &shell_defaults()[kind.module];
    match kind.module {
        "random" => config["profile"]["breakpoints"] = own["profile"]["breakpoints"].clone(),
        "mixed" => config["parts"][0]["breakpoints"] = own["floor"].clone(),
        _ => {
            for k in ["nfft", "band_hz"] {
                config["identification"][k] = own["identification"][k].clone();
            }
        }
    }
    if kind.module != "twr" {
        config["acquisition"] = own["acquisition"].clone();
    }
    config
}

/// A person who takes every value the shell fills in goes from Model Finder to Step and, where a
/// module has it, Start at Level: the model holds every line of each module's own band.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_shells_defaults_lead_from_model_finder_into_every_single_drive_test() {
    let b = Bench::new(&TWR, "defaults-one");
    let mut c = plain(&b, (TWR.rows)()).await;
    let config = filled_in(&mut c, 8192).await;
    let model = found(&mut c, config).await;
    drop(c);
    for kind in [&RANDOM, &MIXED, &TWR] {
        let client = plain(&b, (TWR.rows)()).await;
        let mut c = Seated { kind, client };
        c.configure(test_filled_in(kind)).await;
        c.done("model.load", load(&model, "step")).await;
        if kind.starts_at_level {
            c.done("model.load", load(&model, "start_at_level")).await;
        }
    }
}

/// What docs/model-finder-screens.md says of a resonance narrower than 3 Hz: Mixed Mode refuses the
/// model of the filled-in frame, unless it is given the model's own lines, and takes the one of
/// 16,384 samples. The plan has the times the guide gives.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_narrow_resonance_needs_the_longer_frame_for_mixed_mode() {
    let b = Bench::new(&TWR, "narrow");
    // Its resonances under 110 Hz are 0.6 to 2.7 Hz wide at half power. None changes with level.
    let mut m = softening(StandardPlant::Modal4x4.build(), 1.0);
    m.softening.as_mut().unwrap().fraction = 0.0;
    let file = structure_file(&b.dir, "narrow", &m);
    // The frame, an opening survey, a burst, the whole plan and its longest, seconds.
    let guide = [
        (8192, [1.0, 22.0, 43.0, 336.0, 600.0]),
        (16384, [2.0, 44.0, 86.0, 672.0, 892.0]),
    ];
    for (n_pts, times) in guide {
        let mut c = serving(&b, (TWR.rows)(), true).await;
        select(&mut c, Some(&file)).await;
        let config = filled_in(&mut c, n_pts).await;
        let r = c
            .ok("model_finder.configure", json!({ "config": config }))
            .await;
        let plan = &r["check"]["plan"];
        let (rows, of) = (&plan["rows"], |v: &Value| v.as_f64().unwrap());
        let said = [
            of(&plan["grid"]["frame_s"]),
            of(&rows[0]["time_s"]),
            of(&rows[2]["time_s"]),
            of(&plan["time_s"]),
            of(&plan["longest_s"]),
        ];
        assert_eq!(said, times, "{plan}");
        let model = found(&mut c, config).await;
        for kind in [&RANDOM, &MIXED, &TWR] {
            let client = serving(&b, (TWR.rows)(), true).await;
            let mut c = Seated { kind, client };
            select(&mut c, Some(&file)).await;
            let mut config = test_filled_in(kind);
            c.configure(config.clone()).await;
            if kind.module == "mixed" && n_pts == 8192 {
                let e = c.not_done("model.load", load(&model, "step")).await;
                assert_eq!(e["reason"], "model_resolution", "{e}");
                config["acquisition"]["n_pts"] = json!(n_pts);
                c.configure(config).await;
            }
            c.done("model.load", load(&model, "step")).await;
        }
    }
}

/// What docs/model-finder-screens.md says of a very sharp structure: one high reading at the
/// survey's level ends the run by a name of its own, which suspects no gauge.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_very_sharp_structure_ends_the_opening_survey_by_its_line_and_not_by_a_gauge() {
    let b = Bench::new(&TWR, "sharp");
    let mut m = softening(StandardPlant::Modal4x4.build(), 1.0);
    m.softening.as_mut().unwrap().fraction = 0.0;
    // 2 Hz wide at half power, up to 1621 Hz.
    m.modes.iter_mut().for_each(|k| k.q = k.f_hz / 2.0);
    let file = structure_file(&b.dir, "sharp", &m);
    let mut c = serving(&b, (TWR.rows)(), true).await;
    select(&mut c, Some(&file)).await;
    let mut config = filled_in(&mut c, 16384).await;
    config["record"] = json!({"streams": false});
    c.ok("model_finder.configure", json!({ "config": config }))
        .await;
    c.ok("model_finder.arm", json!({})).await;
    c.ok("model_finder.start", json!({})).await;
    let over = |s: &Value| s["state"] == "finished" || s["state"] == "held";
    let state = finder::until(&mut c, "the end", over).await;
    let end = &state["end"];
    assert_eq!(
        (&end["outcome"], &end["reason"], &end["part"]),
        (
            &json!("failed"),
            &json!("survey_line_over"),
            &json!("opening_survey_1")
        ),
        "{end}"
    );
    let said = end["message"].as_str().unwrap();
    for words in [
        "over its full-level limit at 1621.0 Hz",
        "it looks for -22.5 dB",
        "a sharp resonance there is the likely cause",
        "Another frame length or another seed plays another",
    ] {
        assert!(said.contains(words), "{words}: {said}");
    }
    assert!(!said.contains("sensitivity"), "{said}");
    assert_eq!(state["model"], Value::Null, "no model is stored");
}

/// The same on a station of several drives, for MIMO Random.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_shells_defaults_lead_from_model_finder_into_mimo_random() {
    let d = shell_defaults();
    let b = Bench::new(&TWR, "defaults-several");
    let channels = |of: std::ops::RangeInclusive<u32>, more: Value| -> Vec<Value> {
        let one = |k| {
            let mut v = more.clone();
            v["channel"] = json!(k);
            v
        };
        of.map(one).collect()
    };
    let mut rows = channels(1..=4, json!(null));
    for (k, r) in rows.iter_mut().enumerate() {
        *r = support::plant_row(k as u32 + 1, "control", k as u32 + 1, "X+");
        r["channel_type"] = json!("acceleration");
    }
    rows.extend((5..=8).map(|k| support::plant_row(k, "drive", k, "Z+")));
    let mut c = plain(&b, Value::from(rows)).await;
    let mut config = one_drive();
    let own = &d["model_finder"]["several_drives"];
    config["estimation"] = own["estimation"].clone();
    config["levels"] = own["levels"].clone();
    config["channels"] = json!({"controls": channels(1..=4, json!({})),
                                "drives": channels(5..=8, json!({"ceiling_vrms": 5}))});
    config["series"][0]["reference"] = built(&mut c, own["reference"].clone(), 4).await;
    let model = found(&mut c, config).await;
    let own = &d["mimo_random"];
    let reference = built(&mut c, own["reference"].clone(), 4).await;
    let bands = json!({"alarm_db": [3, 3], "abort_db": [6, 6]});
    c.ok(
        "mimo_random.setup",
        json!({"setup": {
            "title": "Bracket Random", "article": "Bracket",
            "channels": {"controls": channels(1..=4, bands),
                         "drives": channels(5..=8, json!({"ceiling_vrms": 5}))},
            "space": {"kind": "physical"}, "reference": reference,
            "law": {"id": "pinv_closed", "params": {}},
            "estimation": own["estimation"],
            "schedule": {"mode": "auto", "full_level_s": 12,
                         "levels": [{"db": -6, "dwell_s": 8}, {"db": 0}]},
            "backend": {"kind": "sim"},
        }}),
    )
    .await;
    for mode in ["step", "start_at_level"] {
        c.ok("mimo_random.model.load", load(&model, mode)).await;
    }
}
