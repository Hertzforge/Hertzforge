//! Model Finder settings and moments at the edges of what a client can send: each is
//! refused with a reason, and the service goes on.

mod support;

use serde_json::{json, Value};
use std::time::Duration;
use support::finder::{config, folder, two_modes, Bench, AGENT, LONG};
use support::record_log;

/// A longer frame than the service has memory for ended the process, whatever ran on it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_frame_too_long_for_memory_is_refused() {
    let mut b = Bench::new("edge-frame", 0.0, 0.0).await;
    for n_pts in [1u64 << 21, 1 << 53, 1 << 63] {
        let mut c = config();
        c["estimation"]["n_pts"] = json!(n_pts);
        let e = b
            .person
            .refused("model_finder.configure", json!({"config": c}))
            .await;
        assert_eq!(e["reason"], "config_invalid", "{e}");
        assert!(
            e["message"].as_str().unwrap().contains("64 to 1048576"),
            "{e}"
        );
    }
    let s: Value = b.person.ok("model_finder.status", json!({})).await;
    assert_eq!(s["state"], "none", "{s}");
}

/// The size of a reference is a client's number: a huge one was an internal error.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_reference_of_too_many_channels_is_refused_by_its_shape() {
    let mut b = Bench::new("edge-reference", 0.0, 0.0).await;
    for n in [5u64, 1 << 40, 1 << 53, u64::MAX] {
        let mut c = config();
        c["series"][0]["reference"]["n"] = json!(n);
        let e = b
            .person
            .refused("model_finder.configure", json!({"config": c}))
            .await;
        assert_eq!(e["reason"], "config_invalid", "{e}");
        let said = e["message"].as_str().unwrap();
        assert!(said.contains("An inline reference of"), "{e}");
    }
}

/// A burst too short for its drives was refused in terms no setting has.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_too_short_for_its_drives_says_how_long_it_must_be() {
    let mut b = Bench::new("edge-burst", 0.0, 0.0).await;
    let mut c = config();
    c["levels"]["burst_frames"] = json!(8);
    let e = b
        .person
        .refused("model_finder.configure", json!({"config": c}))
        .await;
    let said = e["message"].as_str().unwrap();
    assert!(
        said.contains("A burst of 8 frames can not tell 4 drives apart; it averages at least 12."),
        "{e}"
    );
}

/// A run with such a number climbed to its end and stored no model.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_number_no_model_can_hold_is_refused_before_the_run() {
    let mut b = Bench::new("edge-number", 0.0, 0.0).await;
    let mut budget = config();
    budget["levels"]["exposure_budget_s"] = json!(1e300);
    let mut mass = config();
    mass["channels"]["article_mass_lb"] = json!(1e300);
    for (c, at) in [
        (budget, "config.levels.exposure_budget_s"),
        (mass, "config.channels.article_mass_lb"),
    ] {
        let e = b
            .person
            .refused("model_finder.configure", json!({"config": c}))
            .await;
        assert_eq!(e["reason"], "config_invalid", "{e}");
        assert!(e["message"].as_str().unwrap().contains(at), "{e}");
    }
    // A seed may be any whole number: it is kept as text.
    let mut seed = config();
    seed["seed"] = json!(u64::MAX);
    b.person
        .ok("model_finder.configure", json!({"config": seed}))
        .await;
}

async fn hand_off(b: &mut Bench) {
    b.person
        .ok(
            "seat.hand_off",
            json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []}),
        )
        .await;
}

/// A dead limit gauge refuses the climb, and taking it out of the limits is a person's act
/// that the next run's record keeps.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_dead_limit_gauge_refuses_the_climb_until_a_person_takes_it_out() {
    let (mut plant, rows, config) = two_modes();
    for mode in plant["modes"].as_array_mut().unwrap() {
        mode["output_shape"][1] = json!(0.0);
    }
    let mut b = Bench::on("edge-dead-limit", &plant, rows, 0.0, LONG).await;
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    let v = b.until("the refusal", |s| s["state"] == "finished").await;
    assert_eq!(v["end"]["outcome"], "failed", "{}", v["end"]);
    assert_eq!(v["end"]["reason"], "limit_gauge", "{}", v["end"]);
    let said = v["end"]["message"].as_str().unwrap();
    for words in [
        "Limit gauge 2",
        "run the surveys again",
        "a person takes it out",
    ] {
        assert!(said.contains(words), "{said}");
    }
    assert_eq!(
        v["bursts"],
        json!([]),
        "nothing above the survey was played"
    );

    let mut without = config.clone();
    without["channels"]["limits"] = json!([]);
    hand_off(&mut b).await;
    let e = b
        .agent
        .refused("model_finder.configure", json!({"config": without}))
        .await;
    assert_eq!(e["reason"], "protected_setting", "{e}");
    b.person.ok("seat.take_back", json!({})).await;
    b.person
        .ok("model_finder.configure", json!({"config": without}))
        .await;
    // Configured once more before the run: it is still said.
    b.person
        .ok("model_finder.configure", json!({"config": without}))
        .await;
    b.started().await;
    let v = b
        .until("the end", |s| {
            s["state"] == "finished" && s["run_id"] == "model-finder-0003"
        })
        .await;
    assert_eq!(v["end"]["outcome"], "completed", "{}", v["end"]);
    let log = record_log(&v).await;
    let out = log.iter().find(|e| e["data"]["action"] == "limit_removed");
    let out = out.expect("the record says the limit was taken out");
    assert_eq!(out["data"]["channel"], 2, "{out}");
    assert!(out["text"].as_str().unwrap().contains("Shell"), "{out}");
}

/// The limit gauge sees one resonance, which softens out of the band as the drive rises.
/// The control does not see it, so nothing but the check on the gauge tells of it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_gauge_that_falls_silent_in_the_climb_holds_it_for_a_person() {
    let (mut plant, rows, mut config) = two_modes();
    plant["modes"] = json!([
        {"f_hz": 68.0, "q": 100.0, "drive_shape": [1.0], "output_shape": [0.0, 0.5]},
        {"f_hz": 150.0, "q": 10.0, "drive_shape": [1.0], "output_shape": [0.6, 0.0]}]);
    plant["softening"] = json!({"modes": [0], "reference_rms": [1.0e-5], "fraction": 0.4});
    config["levels"]["ladder_db"] = json!([-18, 0]);
    config["channels"]["limits"][0]["ceiling"] = json!(50.0);
    let mut b = Bench::on("edge-falls", &plant, rows, 0.0, LONG).await;
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    let v = b
        .until("the hold", |s| {
            s["state"] == "held" || s["state"] == "finished"
        })
        .await;
    assert_eq!(
        v["hold"]["what"], "limit_gauge",
        "{} {} {}",
        v["hold"], v["end"], v["bursts"]
    );
    let played = v["bursts"].as_array().unwrap().len();
    assert_eq!(v["plan"]["limit_gauge_drop_db"], 10.0);
    b.person
        .ok(
            "model_finder.release",
            json!({"action": "continue", "reason": "Look at the gauge", "operator": "A. Person"}),
        )
        .await;
    let v = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(v["end"]["reason"], "limit_gauge", "{}", v["end"]);
    assert_eq!(v["bursts"].as_array().unwrap().len(), played);
}

/// A gauge that comes off before the closing survey. The survey was taken again for all the
/// time allowed, and what it read of the gauge was said of the article.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_gauge_that_fell_out_is_set_aside_by_the_closing_survey_and_named() {
    let title = "A Gauge Comes Off";
    let off = sds_control::model_finder::fault_injection::quiet_input(title, 1, 0.1);
    let mut b = Bench::new("edge-aside", 0.35, 0.0).await;
    let mut config = config();
    config["title"] = json!(title);
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    b.until("the hold", |s| s["state"] == "held").await;
    off.store(true, std::sync::atomic::Ordering::SeqCst);
    b.person
        .ok(
            "model_finder.release",
            json!({"action": "end_climb", "reason": "High enough", "operator": "A. Person"}),
        )
        .await;
    let v = b.until("the end", |s| s["state"] == "finished").await;
    let schema = support::schema::Schema::load();
    schema.assert_valid(&v, Some("modelFinderStatus"));
    let c = &v["closing"];
    // The article softened, and is waited for at the other gauges.
    assert!(c["surveys"].as_u64().unwrap() <= 5, "{c}");
    assert_eq!(c["verdict"], "not_judged_setup", "{c}");
    let aside = c["set_aside"].as_array().unwrap();
    assert_eq!(aside.len(), 1, "{c}");
    assert_eq!(aside[0]["channel"], 2, "{c}");
    assert!((aside[0]["under_db"].as_f64().unwrap() - 20.0).abs() < 2.0);
    let said = c["message"].as_str().unwrap();
    for part in [
        "matches the opening one on the other gauges",
        "Gauge 2 is not counted: it read ",
        "the other gauges did not fall with it",
    ] {
        assert!(said.contains(part), "{said}");
    }
    assert!(!said.contains("article"), "{said}");

    // Put back on, a survey taken again counts it.
    assert_eq!(c["may_survey_again"], true);
    off.store(false, std::sync::atomic::Ordering::SeqCst);
    b.person
        .ok(
            "model_finder.survey_again",
            json!({"operator": "A. Person"}),
        )
        .await;
    let v = b
        .until("the survey's end", |s| {
            s["state"] == "finished" && s["closing"]["again"][0].is_object()
        })
        .await;
    let c = &v["closing"];
    assert_eq!(c["verdict"], "came_back", "{c}");
    assert_eq!(c["set_aside"], json!([]), "{c}");
    assert_eq!(c["original"]["set_aside"][0]["channel"], 2, "{c}");
    schema.assert_valid(&v, Some("modelFinderStatus"));
}

/// Gauge 2 reads `gain` times what it did from the end of the climb on, as an article does
/// that the climb changed.
async fn louder_after_the_climb(title: &str, folder: &str, gain: f32) -> Bench {
    let on = sds_control::model_finder::fault_injection::quiet_input(title, 1, gain);
    let mut b = Bench::new(folder, 0.35, 0.0).await;
    let mut config = config();
    config["title"] = json!(title);
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    b.until("the hold", |s| s["state"] == "held").await;
    on.store(true, std::sync::atomic::Ordering::SeqCst);
    let end = json!({"action": "end_climb", "reason": "High enough", "operator": "A. Person"});
    b.person.ok("model_finder.release", end).await;
    b
}

/// A closing survey played on at its level however far over a limit it read.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_closing_survey_over_a_limit_is_cut_and_holds_the_run() {
    let mut b = louder_after_the_climb("A Survey Is Cut", "edge-survey-cut", 60.0).await;
    let v = b
        .until("the survey's hold", |s| {
            s["state"] == "held" && s["hold"]["what"] == "survey_over_limit"
        })
        .await;
    let schema = support::schema::Schema::load();
    schema.assert_valid(&v, Some("modelFinderStatus"));
    assert_eq!(v["hold"]["part"], "closing_survey", "{}", v["hold"]);
    let why = v["hold"]["reasons"][0].as_str().unwrap();
    assert!(why.contains("over its limit"), "{why}");
    assert!(v["closing"].is_null());
    // The climb is over, so there is none to end: the survey again, or a stop.
    assert_eq!(v["hold"]["actions"], json!(["continue"]));
    b.person.ok("model_finder.stop", json!({})).await;
    let v = b.until("the end", |s| s["state"] == "finished").await;
    schema.assert_valid(&v, Some("modelFinderStatus"));
    assert!(v["model"].is_object(), "what was measured is kept");
}

/// One whose own level would pass a limit is taken under it, and says so.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_closing_survey_near_a_limit_is_held_lower_and_says_so() {
    let mut b = louder_after_the_climb("A Survey Is Held", "edge-survey-held", 8.0).await;
    let v = b
        .until("the end, or a hold in the survey", |s| {
            s["state"] == "finished" || s["hold"]["what"] == "survey_over_limit"
        })
        .await;
    assert_eq!(v["state"], "finished", "{}", v["hold"]);
    support::schema::Schema::load().assert_valid(&v, Some("modelFinderStatus"));
    let c = &v["closing"];
    assert!(c["stage_db"].as_f64().unwrap() < 0.0, "{c}");
    assert!(c["message"]
        .as_str()
        .unwrap()
        .contains("dB under the opening"));
    let last = v["surveys"].as_array().unwrap().last().unwrap();
    assert_eq!(last["stage_db"], c["stage_db"]);
}

/// An excess that began inside a frame length played on to the end of it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_excess_inside_a_frame_is_cut_within_the_frame() {
    let title = "Far Over In A Burst";
    // In the second burst, at three places in a frame length, a third of it apart.
    for wait in [97_500, 97_841, 98_182] {
        let driven = sds_control::model_finder::fault_injection::input_after(title, 1, 300.0, wait);
        let (plant, rows, mut config) = two_modes();
        config["title"] = json!(title);
        // Paced: unpaced, the station may run ahead of the disk.
        let mut b = Bench::on("edge-in-frame", &plant, rows, 20.0, LONG).await;
        let set = json!({"config": config});
        let v = b.person.ok("model_finder.configure", set).await;
        // As the service sets it, with nothing asked for.
        let set = &v["state"]["protections"]["measured_limit"]["settings"];
        assert_eq!((&set["quick_db"], &set["frame_db"]), (&json!(3), &json!(5)));
        b.started().await;
        let v = b
            .until("the cut", |s| {
                s["state"] == "held" || s["state"] == "finished"
            })
            .await;
        let last = v["bursts"].as_array().unwrap().last().unwrap();
        let ends = (&v["state"], &v["hold"], &v["end"]);
        assert_eq!(last["n"], 2, "{ends:?}");
        assert_eq!(last["outcome"]["what"], "cut", "{ends:?}");
        let samples = driven.load(std::sync::atomic::Ordering::SeqCst);
        let frame = config["estimation"]["n_pts"].as_u64().unwrap() as usize;
        assert!(
            (1..frame).contains(&samples),
            "driven for {samples} samples"
        );
    }
}

/// A run whose folder went away under it ran on to its end and said it was completed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_whose_folder_is_deleted_ends_and_says_so() {
    let (plant, rows, config) = two_modes();
    let mut b = Bench::on("edge-deleted", &plant, rows, 20.0, LONG).await;
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    let v = b
        .until("the climb", |s| {
            s["part"] == "climb" && s["bursts"] != json!([])
        })
        .await;
    let before = v["exposure"]["driven_s"].as_f64().unwrap();
    // Gone at once; deleted in place, the writer puts files back under the deletion.
    gone(&folder(&v), &b.dir.join("deleted"));
    let v = b.until("the end", |s| s["state"] == "finished").await;
    // What the writer was at when the folder went is told of: a look for the folder, a result,
    // or `run.json`, which Windows refuses to put back into a folder that is being deleted.
    let told = v["end"]["message"].as_str().unwrap_or_default();
    let why = ["could not be written", "could not be rewritten"]
        .into_iter()
        .find(|w| told.contains(w))
        .unwrap_or("is gone");
    lost(&v, why);
    assert!(v["exposure"]["driven_s"].as_f64().unwrap() >= before);
    assert!(v["exposure"]["ceiling_s"].as_f64().unwrap() > 0.0);
    assert!(
        v["bursts"].as_array().unwrap().len() < 3,
        "the climb went on"
    );
}

/// With no result to write there is no failed write: the writer looks for the folder.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_folder_deleted_while_the_run_is_armed_ends_it_before_it_drives() {
    let (plant, rows, config) = two_modes();
    let mut b = Bench::on("edge-deleted-armed", &plant, rows, 0.0, LONG).await;
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.person.ok("model_finder.arm", json!({})).await;
    let v = b.until("armed", |s| s["state"] == "armed").await;
    gone(&folder(&v), &b.dir.join("deleted"));
    let v = tokio::time::timeout(
        Duration::from_secs(60),
        b.until("the end", |s| s["state"] == "finished"),
    )
    .await
    .expect("the run ends by itself");
    assert_eq!(v["end"]["reason"], "record_incomplete", "{}", v["end"]);
    assert_eq!(v["exposure"]["driven_s"], 0.0, "{}", v["exposure"]);
}

/// A result that can not be written is seen at the next step.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_whose_folder_can_not_be_written_ends_and_says_so() {
    let (plant, rows, config) = two_modes();
    let mut b = Bench::on("edge-unwritable", &plant, rows, 20.0, LONG).await;
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    let v = b
        .until("the surveys", |s| s["part"] == "opening_survey_2")
        .await;
    // A file where the results go.
    let results = folder(&v).join("results");
    std::fs::remove_dir_all(&results).ok();
    std::fs::write(&results, "x").unwrap();
    let v = b.until("the end", |s| s["state"] == "finished").await;
    lost(&v, "could not be written");
}

/// Take the run's folder away under the run that writes to it, by way of `away`. Windows moves no
/// folder that has an open file in it, so there it is deleted in place until nothing puts a
/// file back.
fn gone(run: &std::path::Path, away: &std::path::Path) {
    if std::fs::rename(run, away).is_ok() {
        std::fs::remove_dir_all(away).ok();
        return;
    }
    let until = std::time::Instant::now() + Duration::from_secs(10);
    while std::fs::remove_dir_all(run).is_err() && run.exists() {
        assert!(std::time::Instant::now() < until, "the folder stays");
        std::thread::sleep(Duration::from_millis(5));
    }
}

/// `v` ended because its record failed, and what is left of the record says so.
fn lost(v: &Value, why: &str) {
    assert_eq!(v["end"]["outcome"], "failed", "{}", v["end"]);
    assert_eq!(v["end"]["reason"], "record_incomplete", "{}", v["end"]);
    let said = v["end"]["message"].as_str().unwrap();
    assert!(
        said.contains("record is incomplete") && said.contains(why),
        "{said}"
    );
    assert!(v["record"]["problem"].is_string(), "{}", v["record"]);
    assert!(v["model"].is_null() && v["model_problem"].is_string());
    let end = folder(v).join("end.json");
    let until = std::time::Instant::now() + Duration::from_secs(30);
    while !end.is_file() {
        assert!(std::time::Instant::now() < until, "no end.json");
        std::thread::sleep(Duration::from_millis(5));
    }
    // `run.json` is written after it.
    std::thread::sleep(Duration::from_millis(300));
    let read = |name: &str| -> Value {
        serde_json::from_slice(&std::fs::read(folder(v).join(name)).unwrap()).unwrap()
    };
    assert!(read("end.json")["record_problem"]
        .as_str()
        .unwrap()
        .contains(why));
    assert_eq!(read("run.json")["complete"], false);
}

/// A model whose channels have no place starts no test, and was measured without a word of it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_whose_model_no_test_can_start_from_says_so_before_it_drives() {
    let noted = |r: &Value| -> Vec<String> {
        let warnings = r["check"]["warnings"].as_array().unwrap().iter();
        warnings
            .filter(|w| w["field"] == "config.channels")
            .map(|w| w["message"].as_str().unwrap().to_owned())
            .collect()
    };
    let (plant, mut rows, config) = two_modes();
    let ask = json!({"config": config, "dry_run": true});
    let mut b = Bench::on("edge-placed", &plant, rows.clone(), 0.0, LONG).await;
    let r = b.person.ok("model_finder.configure", ask.clone()).await;
    assert_eq!(noted(&r), Vec::<String>::new(), "{r}");

    rows[2].as_object_mut().unwrap().remove("node");
    rows[2].as_object_mut().unwrap().remove("direction");
    let rev = b.person.ok("channels.get", json!({})).await["revision"].clone();
    b.person
        .ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    let r = b.person.ok("model_finder.configure", ask).await;
    let said = noted(&r);
    assert_eq!(said.len(), 1, "{r}");
    for words in [
        "No test can start from the model",
        "channel 3 (",
        "a node and a direction",
    ] {
        assert!(said[0].contains(words), "{said:?}");
    }
}
