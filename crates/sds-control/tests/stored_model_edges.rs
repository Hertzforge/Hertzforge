//! What goes wrong around a stored model, over the protocol: a folder reached by another
//! name, a ledger damaged or lost, a run cut off in its check burst, and verbs out of
//! their turn. The code is shared by the single-shaker modules, so one module, Random,
//! stands for all of them unless a case says otherwise.

mod support;

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use support::plant_row;
use support::stored_model::{
    self, assert_holds, moved, reading, start, start_and_check, wait, with_after, Bench, Kind,
    Seated, BAND, FS, NPTS,
};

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

async fn end(c: &mut Seated, verb: &str) -> Value {
    c.done(verb, json!({})).await;
    let end = wait(c, "the end", |d| d["state"] == "finished").await;
    c.configure((c.kind.config)()).await;
    c.events.clear();
    end
}

/// A model with a hold that no person has answered. Answers the model's hash and a
/// service on the structure that was measured, configured.
async fn with_an_open_hold(b: &Bench) -> (String, Seated) {
    let original = b.original();
    let hash = b.store(&original).await;
    let moved = b.structure("moved", hertzforge_hal_sim::plants::modal_4x4_moved(), 1.0);
    let mut c = b.service(&moved).await;
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    assert_holds(&mut c, &m).await;
    end(&mut c, "stop").await;
    (hash, b.service(&original).await)
}

#[cfg(unix)]
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_is_met_by_whatever_path_the_folder_is_reached() {
    let b = Bench::new(&RANDOM, "paths");
    let (hash, mut c) = with_an_open_hold(&b).await;
    let folder = b.model().display().to_string();
    let link = b.dir.join("models/another name");
    std::os::unix::fs::symlink(b.model(), &link).unwrap();
    std::fs::create_dir(b.model().join("sub")).unwrap();
    for path in [
        format!("{folder}/"),
        format!("{folder}/."),
        format!("{folder}/sub/.."),
        link.display().to_string(),
    ] {
        let mut load = b.load(&hash, "step");
        load["path"] = json!(path);
        let r = c.done("model.load", load).await;
        let open = &r["model"]["history"]["open_hold"];
        assert_eq!(open["seq"], 1, "{path}: {r}");
        let m = start_and_check(&mut c).await;
        assert_eq!(m["hold"]["because"], json!(["earlier_hold"]), "{path}: {m}");
        assert_holds(&mut c, &m).await;
        end(&mut c, "stop").await;
    }
    assert!(b.actions().iter().all(|a| a == "stopped_for_person"));
    assert_eq!(b.actions().len(), 5);
}

/// Named with a slash behind it, a model's refresh is still beside its folder and not in it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_refresh_is_beside_the_folder_however_its_path_was_written() {
    let b = Bench::new(&RANDOM, "slash");
    let hash = b.store(&b.original()).await;
    let mut c = b.service(&moved(&b, "drifted", 0.9925)).await;
    let mut load = with_after(b.load(&hash, "compare"), true);
    load["path"] = json!(format!("{}/", b.model().display()));
    c.done("model.load", load).await;
    c.done("start", json!({})).await;
    let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    let new = &end["model"]["checks"][1]["renewed"];
    let path = PathBuf::from(new["path"].as_str().expect("a refresh"));
    let (path, model) = (path.canonicalize(), b.model().canonicalize());
    assert_eq!(path.unwrap().parent(), model.unwrap().parent());
    c.configure(config()).await;
    let r = c.done("model.load", b.load(&hash, "step")).await;
    let used = &r["model"]["refresh"]["used"];
    assert_eq!(used["content_hash"], new["content_hash"], "{r}");
}

/// Whatever became of a ledger with an open hold in it, the next run waits for a person,
/// whose word starts a new ledger and keeps the old file.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_ledger_gone_emptied_damaged_or_swapped_holds_the_run_for_a_person() {
    let b = Bench::new(&RANDOM, "ledger");
    let (hash, mut c) = with_an_open_hold(&b).await;
    let path = b.dir.join("models/bracket.ledger.json");
    let good = std::fs::read_to_string(&path).unwrap();
    let mark = b.model().join("checked.json");
    let marked = std::fs::read(&mark).expect("a mark in the folder");
    let of = |change: &dyn Fn(&mut Value)| {
        let mut v: Value = serde_json::from_str(&good).unwrap();
        change(&mut v);
        Some(v.to_string())
    };
    let damage: [(&str, Option<String>); 8] = [
        ("gone", None),
        ("no bytes", Some(String::new())),
        ("cut short", Some(good[..good.len() / 2].into())),
        ("no entries", of(&|v| v["entries"] = json!([]))),
        (
            "an entry twice",
            of(&|v| {
                let e = v["entries"][0].clone();
                v["entries"].as_array_mut().unwrap().push(e);
            }),
        ),
        (
            "another model's",
            of(&|v| v["model"] = json!(format!("sha256:{}", "1".repeat(64)))),
        ),
        (
            "a later version",
            of(&|v| v["format"] = json!("hertzforge-model-ledger/2")),
        ),
        (
            "a number out of range",
            of(&|v| v["entries"][0]["gates"]["upper"] = json!(-1)),
        ),
    ];
    for (what, text) in damage {
        match text {
            Some(text) => std::fs::write(&path, text).unwrap(),
            None => std::fs::remove_file(&path).unwrap(),
        }
        std::fs::write(&mark, &marked).unwrap();
        let r = c.done("model.load", b.load(&hash, "step")).await;
        assert!(r["model"]["history"]["problem"].is_string(), "{what}: {r}");
        let m = start_and_check(&mut c).await;
        // The service's register still has the hold that the ledger lost.
        let because = json!(["ledger_unusable", "earlier_hold"]);
        assert_eq!(m["hold"]["because"], because, "{what}: {m}");
        assert_holds(&mut c, &m).await;
        b.assert_states(&c);
        end(&mut c, "stop").await;
    }

    // It was the last of them, and a person goes on.
    let r = c.done("model.load", b.load(&hash, "step")).await;
    assert!(r["model"]["history"]["problem"].is_string(), "{r}");
    start_and_check(&mut c).await;
    let reason = "The structure is the one that was measured";
    c.done("model.acknowledge", stored_model::signed(reason))
        .await;
    wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    end(&mut c, "abort").await;
    assert_eq!(b.actions(), ["accepted_by_person"]);
    let note = b.ledger()[0]["action"]["note"].as_str().unwrap().to_owned();
    assert!(note.starts_with(reason), "{note}");
    assert!(note.contains("earlier history could not be read"), "{note}");
    let kept = b.dir.join("models/bracket.ledger.unusable-1.json");
    assert!(note.contains("unusable-1.json"), "{note}");
    assert!(kept.is_file());
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["hold"], Value::Null, "{m}");
}

/// Two services on one model: the hold that one raises while the other waits for its
/// check holds the other as well.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_raised_after_the_load_is_met_by_the_check() {
    let b = Bench::new(&RANDOM, "two");
    let original = b.original();
    let hash = b.store(&original).await;
    let mut c = b.service(&original).await;
    c.done("model.load", b.load(&hash, "start_at_level")).await;
    start(&mut c).await;

    let moved = b.structure("moved", hertzforge_hal_sim::plants::modal_4x4_moved(), 1.0);
    let mut other = b.service(&moved).await;
    other.done("model.load", b.load(&hash, "step")).await;
    start_and_check(&mut other).await;
    end(&mut other, "stop").await;

    c.done("model.check", json!({})).await;
    let m = reading(&mut c).await;
    assert_eq!(m["hold"]["because"], json!(["earlier_hold"]), "{m}");
    assert_holds(&mut c, &m).await;
}

fn copy_folder(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for e in std::fs::read_dir(from).unwrap().flatten() {
        std::fs::copy(e.path(), to.join(e.file_name())).unwrap();
    }
}

/// Another model in the folder while a run is under way: what the run says of its own model is
/// not written beside the other, whose ledger and hold stay as they were.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_folder_given_another_model_keeps_that_models_ledger() {
    let b = Bench::new(&RANDOM, "replaced");
    let hash = b.store(&b.original()).await;
    let other = Bench::new(&RANDOM, "replacement");
    with_an_open_hold(&other).await;
    let theirs = std::fs::read(other.dir.join("models/bracket.ledger.json")).unwrap();
    let ledger = b.dir.join("models/bracket.ledger.json");

    let mut c = b.service(&b.original()).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    std::fs::remove_dir_all(b.model()).unwrap();
    copy_folder(&other.model(), &b.model());
    std::fs::write(&ledger, &theirs).unwrap();
    c.done("model.check", json!({})).await;
    let m = reading(&mut c).await;
    assert_eq!(m["hold"]["because"], json!(["ledger_unusable"]), "{m}");
    c.done(
        "model.acknowledge",
        stored_model::signed("The structure is the one that was measured"),
    )
    .await;
    wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    let log = c.done("log", json!({})).await.to_string();
    end(&mut c, "abort").await;
    assert!(log.contains("holds another model now"), "{log}");
    assert_eq!(std::fs::read(&ledger).unwrap(), theirs);
}

/// A person's word is recorded with a name: a blank one is refused, as none is.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn control_is_not_taken_under_a_blank_name() {
    let b = Bench::new(&RANDOM, "blank");
    let mut c = b.service(&b.original()).await;
    for name in ["", "  ", "\t\n"] {
        let r = c.call("session.claim", json!({"name": name})).await;
        assert_eq!(r["error"]["reason"], "bad_params", "{r}");
    }
}

/// A model from which no burst can be made: the refusal says so and names nothing internal,
/// and the run is as it was.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_no_burst_can_be_made_from_says_why() {
    let b = Bench::new(&RANDOM, "absurd");
    b.store(&b.original()).await;
    let path = b.model().join("model.json");
    let mut header: Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    let mut block = std::fs::read(b.model().join("model.bin")).unwrap();
    let last = block.len() - 8;
    block[last..].copy_from_slice(&1e300f64.to_le_bytes());
    std::fs::write(b.model().join("model.bin"), &block).unwrap();
    header["binary"]["sha256"] = json!(hertzforge_article_model::sha256(&block));
    let hash = hertzforge_article_model::content_hash(&header.to_string()).unwrap();
    header["content_hash"] = json!(hash);
    std::fs::write(&path, header.to_string()).unwrap();
    let mut c = b.service(&b.original()).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    let e = c.not_done("model.check", json!({})).await;
    assert_eq!(
        e["message"],
        "The check burst was not played: the model predicts no response to its own drive, so no \
         check burst can be made from it."
    );
    let s = c.done("state", json!({})).await;
    assert_eq!(s["phase"], "model_check", "{s}");
    assert_eq!(s["model"]["bursts"]["played"], 0, "{s}");
}

/// A folder that is not named by its full path would be looked for, or made, in the
/// folder the service was started in, and the answer would not say where that is.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_models_folder_is_named_by_its_full_path() {
    let b = Bench::new(&RANDOM, "relative");
    let hash = b.store(&b.original()).await;
    let mut c = b.service(&b.original()).await;
    for path in ["a-model-by-half-a-name", "~/Models/Bracket", "../Bracket"] {
        let mut load = b.load(&hash, "step");
        load["path"] = json!(path);
        for (verb, params) in [
            ("model.load", load.clone()),
            ("model.preview", stored_model::preview_of(&load)),
            (
                "model.store",
                json!({"path": path, "identity": load["identity"]}),
            ),
        ] {
            let e = c.not_done(verb, params).await;
            let words = e["message"].as_str().unwrap();
            assert_eq!(e["reason"], "bad_params", "{verb}: {e}");
            assert!(words.contains("by its full path"), "{verb}: {e}");
        }
    }
}

/// Gauges on the largest setup tried.
const MANY: usize = 72;

/// The bench's structure read by [`MANY`] gauges, the last one `last` times as sensitive.
fn with_many_gauges(b: &Bench, name: &str, last: f64) -> (String, String) {
    let (path, _) = b.original();
    let mut p: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let gain = |k: usize| (1.0 + 0.01 * k as f64) * if k + 1 == MANY { last } else { 1.0 };
    let widen = |rows: &Value| -> Value {
        // One value for each of the bench's four outputs, or one row by drives for each.
        let rows = rows.as_array().unwrap();
        let rows: Vec<&[Value]> = rows.chunks(rows.len() / 4).collect();
        let row = |k: usize| {
            let scaled = move |x: &Value| json!(x.as_f64().unwrap() * gain(k));
            rows[k % 4].iter().map(scaled)
        };
        (0..MANY).flat_map(row).collect()
    };
    for mode in p["modes"].as_array_mut().unwrap() {
        mode["output_shape"] = widen(&mode["output_shape"]);
    }
    for part in ["feedthrough", "residual"] {
        if p[part].is_array() {
            p[part] = widen(&p[part]);
        }
    }
    let output = |k| json!({"dof": format!("{k}X+"), "quantity": "acceleration", "unit": "g"});
    p["outputs"] = (1..=MANY).map(output).collect();
    p["drives"] = (0..p["drives"].as_array().unwrap().len())
        .map(|k| json!({"dof": format!("{}Z+", 101 + k), "unit": "V"}))
        .collect();
    let text = p.to_string();
    let path = b.dir.join(format!("{name}.json"));
    std::fs::write(&path, &text).unwrap();
    let digest = Sha256::digest(text.as_bytes());
    let hex = digest.iter().map(|b| format!("{b:02x}")).collect();
    (path.display().to_string(), hex)
}

fn many_rows() -> Value {
    let mut rows = Vec::new();
    for k in 1..=MANY as u32 {
        let mut r = plant_row(k, if k <= 2 { "control" } else { "monitor" }, k, "X+");
        r["channel_type"] = json!("acceleration");
        rows.push(r);
    }
    rows.push(plant_row(MANY as u32 + 1, "drive", 101, "Z+"));
    Value::from(rows)
}

static MANY_GAUGES: Kind = Kind {
    rows: many_rows,
    ..RANDOM
};

/// A setup of many gauges is stored and checked on all of them: unchanged, the run goes on,
/// and the last of them turned round is named and holds.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_gauge_of_a_large_setup_is_checked() {
    let b = Bench::new(&MANY_GAUGES, "many");
    let own = with_many_gauges(&b, "many", 1.0);
    let hash = b.store(&own).await;
    let mut c = b.service(&own).await;
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "current", "{m}");
    assert_eq!(m["waiting"], Value::Null, "{m}");
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;

    let mut c = b.service(&with_many_gauges(&b, "turned", -1.0)).await;
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    let found = m["checks"][0]["sorting"].as_array().unwrap();
    let one = found.iter().find(|f| f["pattern"] == "one_gauge");
    assert_eq!(one.unwrap()["gauges"][0]["channel"], json!(MANY), "{m}");
    assert_holds(&mut c, &m).await;
}
