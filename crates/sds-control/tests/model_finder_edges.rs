//! Model Finder settings and moments at the edges of what a client can send: each is
//! refused with a reason, and the service goes on.

mod support;

use serde_json::{json, Value};
use support::finder::{config, two_modes, Bench, AGENT, LONG};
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
            json!({"action": "continue", "reason": "Look at the gauge"}),
        )
        .await;
    let v = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(v["end"]["reason"], "limit_gauge", "{}", v["end"]);
    assert_eq!(v["bursts"].as_array().unwrap().len(), played);
}
