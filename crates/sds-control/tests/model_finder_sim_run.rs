//! Model Finder over the protocol on the simulator, on the controller's own engine: a
//! structure whose modes soften with level taken from configure to a stored model, and
//! one that changes abruptly, which holds the run until a person releases it.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_article_model::ArticleModel;
use serde_json::{json, Value};
use support::finder::{config, folder, Bench, AGENT, SHELL};
use support::schema::Schema;
use support::{logged, record_log};

/// Every state and log event heard fits the schema.
fn assert_events(b: &Bench, schema: &Schema) {
    let mut n = 0;
    for topic in ["model_finder.status", "model_finder.log"] {
        for e in b.person.of_topic(topic) {
            schema.assert_valid(&e.msg, None);
            n += 1;
        }
    }
    assert!(n > 0);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_level_dependent_structure_goes_from_configure_to_a_stored_model() {
    let schema = Schema::load();
    let mut b = Bench::new("smooth", 0.24, 0.0).await;
    let dry = b
        .person
        .ok(
            "model_finder.configure",
            json!({"config": config(), "dry_run": true}),
        )
        .await;
    assert_eq!(dry["check"]["ok"], true, "{dry}");
    let r = b
        .person
        .ok("model_finder.configure", json!({"config": config()}))
        .await;
    assert_eq!(dry["check"], r["check"]);
    let plan = &r["check"]["plan"];
    assert_eq!(plan["rows"].as_array().unwrap().len(), 9, "{plan}");
    assert_eq!(plan["series"][1]["shaped_to"], true, "{plan}");
    assert!(
        (plan["series"][0]["below_highest_db"].as_f64().unwrap() - 6.02).abs() < 0.01,
        "{plan}"
    );
    assert_eq!(r["check"]["runs_here"]["allowed"], true);
    for p in ["measured_limit", "widened_dips", "neighbor_bound"] {
        assert_eq!(r["state"]["protections"][p]["on"], true, "{p}");
    }
    let e = b
        .person
        .refused("model_finder.frf", json!({"gauge": 1, "drive": 5}))
        .await;
    assert_eq!(e["reason"], "nothing_measured", "{e}");

    b.started().await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    assert_eq!(end["progress"]["next_db"], Value::Null);
    assert_eq!(end["surveys"].as_array().unwrap().len(), 3);
    // The simulated structure does not come back at once to what it was at low level.
    assert_eq!(end["closing"]["verdict"], "changed", "{}", end["closing"]);
    let bursts = end["bursts"].as_array().unwrap();
    let steps = |k: &str, v: &str| bursts.iter().filter(|x| x[k]["what"] == v).count();
    assert!(steps("verdict", "as_predicted") >= 3, "{bursts:?}");
    assert_eq!(steps("verdict", "abrupt"), 0, "{bursts:?}");
    // The step that changed smoothly has a half step after it.
    let k = bursts
        .iter()
        .position(|x| x["verdict"]["what"] == "level_dependent")
        .unwrap_or_else(|| panic!("no level dependence: {bursts:?}"));
    let step = &bursts[k]["verdict"];
    assert_eq!(step["label"], "Level Dependent and Smooth");
    assert_eq!(step["half_step"], true, "{step}");
    // The engine's own words, one for each reason.
    let why = step["reasons"].as_array().unwrap();
    let moved = |x: &Value| x.as_str().unwrap().contains("moved");
    assert!(why.iter().any(moved), "{step}");
    assert_eq!(bursts[k + 1]["kind"], "half_step", "{}", bursts[k + 1]);
    let measured = bursts
        .iter()
        .filter(|x| !x["reached_db"].is_null() && !x["verdict"].is_null());
    let levels = measured.clone().count() + 1;
    for x in measured {
        for c in x["controls"].as_array().unwrap() {
            let (said, found) = (
                c["predicted_rms"].as_f64().unwrap(),
                c["measured_rms"].as_f64().unwrap(),
            );
            assert!((20.0 * (found / said).log10()).abs() < 1.5, "{c}");
        }
    }
    // The first mode went down as the level rose, by no more than the structure can.
    let mode = &end["resonances"][0];
    let change = mode["change_percent"].as_f64().unwrap();
    assert!((-24.0..-0.5).contains(&change), "{mode}");
    let spent = end["exposure"]["ceiling_s"].as_f64().unwrap();
    let planned = plan["ceiling_s"].as_f64().unwrap();
    assert!((0.5..2.0).contains(&(spent / planned)), "{spent} {planned}");

    // The model, read back by its own reader.
    let m = &end["model"];
    assert_eq!(m["made_by"], "model_finder", "{end}");
    assert_eq!(m["levels"], levels);
    assert_eq!(m["design"]["part_number"], "B-1");
    assert_eq!(m["unit"]["serial"], "SN 1");
    let stored = ArticleModel::read(m["folder"].as_str().unwrap().as_ref()).unwrap();
    let header = serde_json::to_value(stored.header()).unwrap();
    assert_eq!(header["content_hash"], m["content_hash"]);
    assert!(header.to_string().contains("model_finder"));
    assert!(folder(&end).join("model").is_dir());

    // The spectra: the levels rise, and a burst was predicted near what it read.
    let r = b
        .person
        .ok("model_finder.frf", json!({"gauge": 1, "drive": 5}))
        .await;
    assert_eq!(r["levels"].as_array().unwrap().len(), levels);
    assert_eq!(r["levels"][0]["level_db"], Value::Null);
    assert_eq!(
        r["levels"][1]["singular_values"].as_array().unwrap().len(),
        4
    );
    let r = b
        .person
        .ok("model_finder.burst", json!({"burst": 1, "gauge": 1}))
        .await;
    assert!(r["frequency_hz"].as_array().unwrap().len() <= 1024);
    assert_eq!(
        r["frequency_hz"].as_array().unwrap().len(),
        r["measured"].as_array().unwrap().len()
    );
    for (params, reason) in [
        (json!({"burst": 99, "gauge": 1}), "no_such_burst"),
        (json!({"burst": 1, "gauge": 5}), "no_such_channel"),
    ] {
        let e = b.person.refused("model_finder.burst", params).await;
        assert_eq!(e["reason"], reason, "{e}");
    }

    // The record.
    let log = record_log(&end).await;
    assert_eq!(logged(&log, "action", "arm")["data"]["by"], SHELL);
    assert_eq!(logged(&log, "action", "start")["data"]["by"], SHELL);
    let parts: Vec<&str> = log
        .iter()
        .filter(|e| e["kind"] == "part")
        .map(|e| e["data"]["part"].as_str().unwrap())
        .collect();
    assert_eq!(
        parts,
        [
            "noise",
            "opening_survey_1",
            "opening_survey_2",
            "climb",
            "closing_survey"
        ]
    );
    let dir = folder(&end);
    let read = |n: &str| -> Value {
        serde_json::from_slice(&std::fs::read(dir.join(n)).unwrap()).unwrap()
    };
    let run = read("run.json");
    assert_eq!(run["test"], "model_finder");
    assert_eq!(run["source"], "SIM");
    assert_eq!(run["complete"], true);
    let ended = read("end.json");
    assert_eq!(ended["outcome"]["reason"], "completed", "{ended}");
    assert_eq!(ended["model"], *m);
    let lines = std::fs::read_to_string(dir.join("results/finder_bursts.jsonl")).unwrap();
    assert_eq!(lines.lines().count(), bursts.len());
    for s in ["inputs", "drives"] {
        assert_eq!(ended["streams"][s]["gaps"], 0, "{s}");
    }
    assert_events(&b, &schema);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_abrupt_change_holds_the_run_until_a_person_releases_it() {
    let schema = Schema::load();
    let mut b = Bench::configured("abrupt", 0.35, 0.0).await;
    b.started().await;
    let held = b.until("the hold", |s| s["state"] == "held").await;
    let hold = &held["hold"];
    assert_eq!(hold["what"], "abrupt", "{hold}");
    assert_eq!(hold["part"], "climb");
    assert_eq!(hold["actions"], json!(["continue", "end_climb"]));
    assert!(!hold["reasons"].as_array().unwrap().is_empty());
    let last = held["bursts"].as_array().unwrap().last().unwrap().clone();
    assert_eq!(last["verdict"]["what"], "abrupt", "{last}");
    assert_eq!(last["verdict"]["label"], "Abrupt");

    // Nothing moves while it is held: not by itself, and not by an agent, whatever
    // level it holds the seat at.
    b.person
        .ok(
            "seat.hand_off",
            json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []}),
        )
        .await;
    let release = json!({"action": "continue", "reason": "The step is understood"});
    let e = b
        .agent
        .refused("model_finder.release", release.clone())
        .await;
    assert_eq!(e["reason"], "person_only", "{e}");
    b.person.ok("seat.take_back", json!({})).await;
    b.person.pump(std::time::Duration::from_secs(2)).await;
    let still = b.person.ok("model_finder.status", json!({})).await;
    assert_eq!(still["state"], "held", "{still}");
    assert_eq!(still["bursts"].as_array().unwrap().len(), last["n"]);
    assert_eq!(still["exposure"], held["exposure"]);

    // A release says why.
    let e = b
        .person
        .refused(
            "model_finder.release",
            json!({"action": "continue", "reason": " "}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    assert_events(&b, &schema);
    b.person.events.clear();
    b.person.ok("model_finder.release", release).await;
    let state = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(state["end"]["outcome"], "completed", "{}", state["end"]);
    assert_eq!(state["hold"], serde_json::Value::Null);
    assert_eq!(state["surveys"].as_array().unwrap().len(), 3);
    assert!(state["model"]["content_hash"].is_string(), "{state}");
    let log = record_log(&state).await;
    let r = log
        .iter()
        .find(|e| e["data"]["release"] == "continue")
        .unwrap();
    assert_eq!(r["data"]["by"], SHELL);
    assert_eq!(r["data"]["reason"], "The step is understood");
    assert_events(&b, &schema);
}

/// Without the widened dips the measured limit has more to do: it cuts a burst, and a
/// lower one is tried after it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_over_its_limit_is_cut_and_a_lower_one_is_tried() {
    let mut b = Bench::configured("cut", 0.28, 0.0).await;
    b.person
        .ok(
            "model_finder.set_protection",
            json!({"protection": "widened_dips", "on": false, "reason": "To see a cut"}),
        )
        .await;
    b.started().await;
    let held = b.until("the hold", |s| s["state"] == "held").await;
    assert_eq!(held["hold"]["what"], "abrupt", "{}", held["hold"]);
    b.person.events.clear();
    let go = json!({"action": "continue", "reason": "To see a cut"});
    b.person.ok("model_finder.release", go).await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    let bursts = end["bursts"].as_array().unwrap();
    let k = bursts
        .iter()
        .position(|x| x["outcome"]["what"] == "cut")
        .unwrap_or_else(|| panic!("no cut: {bursts:?}"));
    let cut = &bursts[k]["outcome"];
    assert!(cut["worst"]["over_db"].as_f64().unwrap() > 0.0, "{cut}");
    assert_eq!(bursts[k + 1]["kind"], "retry", "{}", bursts[k + 1]);
    record_log(&end).await;
}

/// A person may also end the climb at a hold: the closing survey runs and the model has
/// the levels reached.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_person_ends_the_climb_at_a_hold() {
    let mut b = Bench::configured("end-climb", 0.6, 0.0).await;
    b.started().await;
    let held = b.until("the hold", |s| s["state"] == "held").await;
    assert_eq!(held["hold"]["what"], "abrupt", "{}", held["hold"]);
    b.person
        .ok(
            "model_finder.release",
            json!({"action": "end_climb", "reason": "High enough"}),
        )
        .await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "climb_ended", "{}", end["end"]);
    assert_eq!(end["end"]["by"], SHELL);
    assert_eq!(end["bursts"], held["bursts"]);
    assert_eq!(end["surveys"].as_array().unwrap().len(), 3);
    assert!(end["model"]["content_hash"].is_string(), "{end}");
    record_log(&end).await;
}

/// A stop at a hold ends the run with what it has measured: no closing survey is played.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_at_a_hold_stores_the_levels_measured() {
    let mut b = Bench::configured("stop-held", 0.6, 0.0).await;
    b.started().await;
    let held = b.until("the hold", |s| s["state"] == "held").await;
    b.person.ok("model_finder.stop", json!({})).await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{}", end["end"]);
    assert_eq!(end["surveys"].as_array().unwrap().len(), 2);
    assert_eq!(end["closing"], serde_json::Value::Null);
    assert_eq!(end["exposure"], held["exposure"]);
    assert!(end["model"]["content_hash"].is_string(), "{end}");
    record_log(&end).await;
}
