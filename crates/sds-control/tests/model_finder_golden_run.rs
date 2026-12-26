//! The golden Model Finder run folder, `schema/golden/runs/model_finder/smooth/`: one
//! drive, one control and one limit gauge on a simulated structure of two modes that
//! soften a little with level, at 4096 Hz with 4 Hz lines, three levels in the climb.
//!
//! The simulator's noise and the bursts are fixed functions of the frame and the seed, so
//! the run repeats. What follows the wall clock is normalized: the times, the run's
//! unique identity, the build, the folders' paths, and the model's hash, which covers
//! some of them and is taken again. Each stream is kept to its first [`CUT_FRAMES`]
//! frames (`cut_from_frames` gives the frames it held).
//!
//! `scripts/make_golden_runs.sh` rewrites the folder (this test with
//! `HERTZFORGE_WRITE_GOLDEN_RUNS=1`); otherwise the test only compares.

mod support;

use hertzforge_article_model::{content_hash, ArticleModel};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use support::finder::{folder, two_modes, Bench, LONG};
use support::golden_runs::{compare_with, files, read_json, same_json_with, set, write_golden};
use support::record_log;

/// The most a golden folder may hold, bytes.
const MOST_BYTES: usize = 64 * 1024;
const CUT_FRAMES: usize = 8;
const START_UNIX: f64 = 1_794_240_000.25;
const UTC_OFFSET_S: i64 = -25_200;
const UID: &str = "golden-smooth";

/// The members of this run that are a difference of two measurements, by a part of their
/// path. The frequencies, dampings and settings beside them are not.
const DIFFERENCES: &[&str] = &[
    // the middle change of the response over the band, between a survey and its repeat
    "_reading.whole_band_median",
    // the change of the response in the third octave where it is largest
    "_reading.worst_third_octave.value",
    // a resonance's change of frequency, in percent of it
    "].shift_percent",
    // the same change, in the resonance's own bandwidths
    "].shift_bandwidths",
    // a resonance's change of peak height
    "].peak_change_db",
    // the repeated survey's one reading, which is held to the limit
    ".repeat.reading",
    // the closing survey's one reading
    ".closing.reading",
    // a resonance's change of frequency from the survey to a level of the climb
    ".change_percent",
    // what is left of a level's fitted delay after its whole samples
    ".delay.fitted_s",
    // the delay a reader takes out of the level: its own fit, or an earlier level's
    ".delay.applied_s",
];

fn golden_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/runs/model_finder/smooth")
}

/// The two tests on 27 lines, 64 to 168 Hz, written as whole numbers. The model and the run
/// keep some 550 bytes for each line, and both modes are well inside these; `setup.json` keeps
/// a reference as it was given, and `64.0` for `64` a hundred times over tells a reader nothing.
fn small(config: &mut Value) {
    const LINES: usize = 27;
    for test in config["series"].as_array_mut().unwrap() {
        let r = &mut test["reference"];
        r["freqs_hz"] = (16..16 + LINES).map(|k| json!(k * 4)).collect();
        r["re"].as_array_mut().unwrap().truncate(LINES);
        r["im"] = json!(vec![0; LINES]);
    }
}

async fn run() -> (Bench, PathBuf) {
    let (plant, rows, mut config) = two_modes();
    small(&mut config);
    let mut b = Bench::on("golden", &plant, rows, 0.0, LONG).await;
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    record_log(&end).await;
    let f = folder(&end);
    // A disk nearly full turns the streams off, and the run goes on and says why.
    let recording = &read_json(&f.join("run.json"))["recording"];
    assert_eq!(recording["streams"], "on", "{recording}");
    (b, f)
}

/// Every member under one of the wall clock's names fixed, and every text put through
/// `text`.
fn fix(v: &mut Value, text: &dyn Fn(&str) -> String) {
    match v {
        Value::Object(o) => {
            for (k, x) in o.iter_mut() {
                match k.as_str() {
                    _ if x.is_null() => {}
                    "at_unix" | "unix" | "started_unix" | "stored_unix" | "since_unix"
                    | "measured_unix" => *x = json!(START_UNIX),
                    "utc_offset_s" => *x = json!(UTC_OFFSET_S),
                    "elapsed_s" => *x = json!(60.0),
                    "run_uid" => *x = json!(UID),
                    _ => fix(x, text),
                }
            }
        }
        Value::Array(a) => a.iter_mut().for_each(|x| fix(x, text)),
        Value::String(s) => *s = text(s),
        _ => {}
    }
}

/// JSON on one line: this folder's state and model are large.
fn compact(v: &Value) -> Vec<u8> {
    let mut out = serde_json::to_vec(v).unwrap();
    out.push(b'\n');
    out
}

/// `run`'s files with the wall clock out of them.
fn normalized(run: &Path) -> BTreeMap<String, Vec<u8>> {
    let place = run.display().to_string();
    let name = run.file_name().unwrap().to_string_lossy().into_owned();
    // A path in the run's folder, with the separators of any platform.
    let paths = move |s: &str| {
        let fixed = s.replace(&place, UID).replace(&name, UID);
        if fixed == s {
            fixed
        } else {
            fixed.replace('\\', "/")
        }
    };

    // The model first: its hash covers its times.
    let header = run.join("model/model.json");
    let mut model = read_json(&header);
    let old = model["content_hash"].as_str().unwrap().to_owned();
    fix(&mut model, &paths);
    for (k, v) in [
        ("version", json!("0.0.0")),
        ("commit", json!("0".repeat(40))),
        ("dirty", json!(false)),
    ] {
        set(&mut model, &["provenance", "software", k], v);
    }
    let new = content_hash(&model.to_string()).unwrap();
    model["content_hash"] = json!(new);
    let text = move |s: &str| paths(s).replace(&old, &new);

    let mut out = BTreeMap::new();
    for rel in files(run) {
        let name = rel.to_string_lossy().replace('\\', "/");
        let bytes = std::fs::read(run.join(&rel)).unwrap();
        let fixed = if name == "model/model.json" {
            compact(&model)
        } else if name.ends_with(".json") {
            let mut v: Value = serde_json::from_slice(&bytes).unwrap();
            fix(&mut v, &text);
            if name == "run.json" {
                v["build"] = json!({"version": "0.0.0", "commit": "0".repeat(40), "dirty": false});
            }
            if name.ends_with("/stream.json") {
                v["cut_from_frames"] = v["frames"].clone();
                v["frames"] = json!(CUT_FRAMES);
            }
            compact(&v)
        } else if name.ends_with(".jsonl") {
            let mut lines = Vec::new();
            for line in String::from_utf8(bytes).unwrap().lines() {
                let mut v: Value = serde_json::from_str(line).unwrap();
                fix(&mut v, &text);
                lines.extend(serde_json::to_vec(&v).unwrap());
                lines.push(b'\n');
            }
            lines
        } else if name.ends_with("/telemetry.f32") {
            let side = read_json(&run.join(&rel).with_file_name("stream.json"));
            let width = side["channels"].as_array().unwrap().len();
            bytes[..CUT_FRAMES * width * 4].to_vec()
        } else {
            bytes
        };
        out.insert(name, fixed);
    }
    out
}

/// `files` with every hash the same: a platform's own last bits change a hash and
/// nothing else.
fn without_hashes(files: &BTreeMap<String, Vec<u8>>) -> BTreeMap<String, Vec<u8>> {
    let mask = |s: &str| match s.find("sha256:") {
        Some(k) => format!("{}sha256:-", &s[..k]),
        None => s.to_owned(),
    };
    files
        .iter()
        .map(|(name, bytes)| {
            let mut fixed = bytes.clone();
            if name.ends_with(".json") {
                let mut v = serde_json::from_slice(bytes).unwrap();
                fix(&mut v, &mask);
                fixed = compact(&v);
            } else if name.ends_with(".jsonl") {
                fixed.clear();
                for line in std::str::from_utf8(bytes).unwrap().lines() {
                    let mut v = serde_json::from_str(line).unwrap();
                    fix(&mut v, &mask);
                    fixed.extend(serde_json::to_vec(&v).unwrap());
                    fixed.push(b'\n');
                }
            }
            (name.clone(), fixed)
        })
        .collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn model_finder_todays_code_writes_the_golden_run_folder() {
    let (b, f) = run().await;
    let got = normalized(&f);
    drop(b);
    let total: usize = got.values().map(Vec::len).sum();
    assert!(
        total <= MOST_BYTES,
        "the golden folder holds {total} bytes, over {MOST_BYTES}: {:?}",
        got.iter().map(|(n, x)| (n, x.len())).collect::<Vec<_>>()
    );
    if std::env::var_os("HERTZFORGE_WRITE_GOLDEN_RUNS").is_some() {
        write_golden(&golden_dir(), &got);
        println!("wrote {} ({total} bytes)", golden_dir().display());
        return;
    }
    let want: BTreeMap<String, Vec<u8>> = files(&golden_dir())
        .into_iter()
        .map(|rel| {
            let bytes = std::fs::read(golden_dir().join(&rel)).unwrap();
            (rel.to_string_lossy().replace('\\', "/"), bytes)
        })
        .collect();
    compare_with(&without_hashes(&got), &without_hashes(&want), DIFFERENCES);
}

/// The golden folder's model is whole: its own reader opens it, and the run names it.
#[test]
fn model_finder_the_golden_model_opens() {
    let m = ArticleModel::read(&golden_dir().join("model")).unwrap();
    let end = read_json(&golden_dir().join("end.json"));
    assert_eq!(end["model"]["content_hash"], m.header().content_hash);
}

/// A reading of change may differ by 6 parts in a million, a level may not, and a reading
/// may not differ by 2 parts in ten thousand.
#[test]
fn model_finder_a_reading_of_change_is_compared_as_a_difference_and_a_level_is_not() {
    let same = |path: &str, member: &str, by: f64| {
        let (got, want) = (json!({member: 3.4 * (1.0 + by)}), json!({member: 3.4}));
        std::panic::catch_unwind(|| same_json_with(&got, &want, path, DIFFERENCES)).is_ok()
    };
    assert!(same("end.json.state.repeat", "reading", 6e-6));
    assert!(!same("model/model.json.levels[2]", "rms", 6e-6));
    assert!(!same("end.json.state.repeat", "reading", 2e-4));
}
