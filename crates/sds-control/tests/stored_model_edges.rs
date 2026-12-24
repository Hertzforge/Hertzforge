//! What goes wrong around a stored model, over the protocol: a folder reached by another
//! name, a ledger damaged or lost, a run cut off in its check burst, and verbs out of
//! their turn. The code is shared by the single-shaker modules, so one module, Random,
//! stands for all of them unless a case says otherwise.

mod support;

use serde_json::{json, Value};
use std::path::PathBuf;
use support::stored_model::{
    self, assert_holds, moved, start_and_check, wait, with_after, Bench, Kind, Seated, BAND, FS,
    NPTS,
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
    assert_eq!(path.parent(), b.model().canonicalize().unwrap().parent());
    c.configure(config()).await;
    let r = c.done("model.load", b.load(&hash, "step")).await;
    let used = &r["model"]["refresh"]["used"];
    assert_eq!(used["content_hash"], new["content_hash"], "{r}");
}
