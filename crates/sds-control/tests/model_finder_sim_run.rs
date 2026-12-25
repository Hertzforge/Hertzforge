//! Model Finder over the protocol on the simulator, on the controller's own engine: a
//! structure whose modes soften with level taken from configure to a stored model, and
//! one that changes abruptly, which holds the run until a person releases it.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_article_model::ArticleModel;
use serde_json::{json, Value};
use support::finder::{config, folder, two_modes, Bench, AGENT, LONG, SHELL};
use support::schema::Schema;
use support::{logged, plant_row, record_log};

/// Every state and log event heard fits the schema.
fn assert_events(b: &Bench, schema: &Schema) {
    let mut n = 0;
    for topic in ["model_finder.status", "model_finder.log"] {
        for e in b.person.of_topic(topic) {
            schema.assert_valid(&e.msg, None);
            if topic == "model_finder.status" {
                schema.assert_valid(e.data(), Some("modelFinderStatus"));
            }
            n += 1;
        }
    }
    assert!(n > 0);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_level_dependent_structure_goes_from_configure_to_a_stored_model() {
    let schema = Schema::load();
    let mut b = Bench::remembering("smooth", 0.24, 0.1).await;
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
    let rows = plan["rows"].as_array().unwrap();
    assert_eq!(rows.len(), 9, "{plan}");
    assert!(rows.iter().all(|r| r["predicted"].is_null()), "{plan}");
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
    // The simulated structure takes some seconds to come back to what it was, so the first
    // closing survey does not match and a later one does.
    let closing = &end["closing"];
    assert_eq!(closing["verdict"], "current", "{closing}");
    assert!(closing["surveys"].as_u64().unwrap() > 1, "{closing}");
    assert!(closing["after_s"].as_f64().unwrap() > 0.0, "{closing}");
    let words = closing["message"].as_str().unwrap();
    assert!(words.contains("needed that time to come back"), "{words}");
    // Every level keeps the prediction it had before it was played.
    for (was, row) in rows.iter().zip(end["plan"]["rows"].as_array().unwrap()) {
        let mut row = row.clone();
        let said = std::mem::take(&mut row["predicted"]);
        assert_eq!(*was, row, "the rest of the plan stays as it was");
        assert_eq!(said.is_null(), row["level_db"].is_null(), "{row}");
        if !said.is_null() {
            assert_eq!(said["asked_db"], row["level_db"]);
            assert_eq!(said["drives"].as_array().unwrap().len(), 4);
            assert!(!said["notches"].as_array().unwrap().is_empty(), "{said}");
        }
    }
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
    let surveys = r["surveys"].as_array().unwrap();
    let parts: Vec<&Value> = surveys.iter().map(|s| &s["part"]).collect();
    assert_eq!(parts, ["opening_survey_2", "closing_survey"]);
    let size = |x: &Value| -> f64 {
        let all = x["magnitude"].as_array().unwrap().iter();
        all.map(|v| v.as_f64().unwrap()).sum()
    };
    let ratio = size(&surveys[0]) / size(&r["levels"][0]);
    assert!((0.8..1.25).contains(&ratio), "the survey repeats: {ratio}");
    assert_eq!(
        r["levels"][1]["singular_values"].as_array().unwrap().len(),
        4
    );
    let peak = |x: &Value| -> f64 {
        let all = x.as_array().unwrap().iter();
        all.map(|v| v.as_f64().unwrap()).fold(0.0, f64::max)
    };
    let all = b.person.ok("model_finder.frf_matrix", json!({})).await;
    schema.assert_valid(&all, Some("modelFinderFrfMatrixResult"));
    assert_eq!(all["levels"].as_array().unwrap().len(), levels);
    assert_eq!(all["drives"].as_array().unwrap().len(), 4);
    let points = all["frequency_hz"].as_array().unwrap().len();
    assert!((2..=256).contains(&points));
    let (gauge, drive) = (
        &all["gauges"][0]["channel"],
        all["drives"][0].as_u64().unwrap(),
    );
    assert_eq!((gauge, drive), (&json!(1), 5));
    for (one, l) in r["levels"]
        .as_array()
        .unwrap()
        .iter()
        .zip(all["levels"].as_array().unwrap())
    {
        let curve = &l["magnitude"][0][0];
        assert_eq!(curve.as_array().unwrap().len(), points);
        assert_eq!(l["level_db"], one["level_db"]);
        let ratio = peak(curve) / peak(&one["magnitude"]);
        assert!((0.999..1.5).contains(&ratio), "no peak is lost: {ratio}");
    }
    let some = b
        .person
        .ok("model_finder.frf_matrix", json!({"levels": [1]}))
        .await;
    assert_eq!(some["levels"][0]["level"], 1);
    assert_eq!(
        some["levels"][0]["magnitude"][3][3],
        all["levels"][1]["magnitude"][3][3]
    );
    let e = b
        .person
        .refused("model_finder.frf_matrix", json!({"levels": [99]}))
        .await;
    assert_eq!(e["reason"], "no_such_level", "{e}");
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
    let release =
        json!({"action": "continue", "reason": "The step is understood", "operator": "A. Person"});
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
            json!({"action": "continue", "reason": " ", "operator": "A. Person"}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    // And who gives it: a seat's name does not do, nor one that does not show.
    for name in [json!(null), json!(" "), json!("\u{200b}")] {
        let mut unsigned = release.clone();
        unsigned["operator"] = name;
        let e = b.person.refused("model_finder.release", unsigned).await;
        assert_eq!(e["reason"], "no_name", "{e}");
    }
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
    assert_eq!(r["data"]["by"], "A. Person");
    assert_eq!(r["data"]["seat"], SHELL);
    assert_eq!(r["data"]["reason"], "The step is understood");
    assert_eq!(state["released"][0]["by"], "A. Person");
    assert_eq!(state["released"][0]["seat"], SHELL);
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
    let go = json!({"action": "continue", "reason": "To see a cut", "operator": "A. Person"});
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

/// A first setup, one gauge and one drive on a simulator that was given no structure of
/// its own, runs to a model; a table the simulator has no structure for is refused by the
/// check, before anyone arms, and not only when it is started.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_small_table_runs_on_the_simulators_own_structure_and_an_odd_one_is_told_in_the_check() {
    let (plant, rows, mut config) = two_modes();
    // The band of that structure is 28 lines, and one frame of them scatters by several dB on
    // the simulator's own, whose resonances are at 200 and 550 Hz: a band that holds both.
    let freqs: Vec<f64> = (16..=250).map(|k| f64::from(k) * 4.0).collect();
    for (test, g2) in config["series"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .zip([0.0005, 0.001])
    {
        test["reference"] = json!({"kind": "inline", "freqs_hz": freqs, "n": 1,
            "re": vec![g2; freqs.len()], "im": vec![0.0; freqs.len()]});
    }
    let mut b = Bench::on("own", &plant, rows, 0.0, LONG).await;
    let sim = json!({"kind": "sim", "simulator": null});
    b.person.ok("station.select", sim).await;
    let dry = json!({"config": config, "dry_run": true});
    let check = b.person.ok("model_finder.configure", dry.clone()).await;
    assert_eq!(check["check"]["ok"], true, "{check}");
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    assert!(end["model"].is_object(), "{}", end["end"]);

    // Nine gauges: with one drive the simulator takes eight.
    let now = b.person.ok("channels.get", json!({})).await;
    let mut rows = now["channels"].as_array().unwrap().clone();
    rows.extend((4..=10).map(|k| plant_row(k, "monitor", k + 10, "X+")));
    b.person
        .ok(
            "channels.set",
            json!({"revision": now["revision"], "channels": rows}),
        )
        .await;
    let check = b.person.ok("model_finder.configure", dry).await["check"].clone();
    assert_eq!(check["ok"], false, "{check}");
    let e = &check["errors"][0];
    assert_eq!(e["reason"], "plant_unknown", "{check}");
    assert_eq!(e["field"], "config.channels", "{check}");
    assert!(
        e["message"]
            .as_str()
            .unwrap()
            .contains("9 gauges and 1 drive"),
        "{e}"
    );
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
            json!({"action": "end_climb", "reason": "High enough", "operator": "A. Person"}),
        )
        .await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "climb_ended", "{}", end["end"]);
    // The name they gave, with the seat it came from beside it on the hold.
    assert_eq!(end["end"]["by"], "A. Person");
    assert_eq!(end["released"][0]["by"], "A. Person", "{}", end["released"]);
    assert_eq!(end["released"][0]["seat"], SHELL, "{}", end["released"]);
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
    assert_eq!(end["end"]["part"], "climb", "{}", end["end"]);
    assert_eq!(end["surveys"].as_array().unwrap().len(), 2);
    assert_eq!(end["closing"], serde_json::Value::Null);
    assert_eq!(end["exposure"], held["exposure"]);
    assert!(end["model"]["content_hash"].is_string(), "{end}");
    record_log(&end).await;
}

/// A stop in the closing survey is told from one before it: the end names the part, for a
/// survey cut short leaves no reading that says it was played.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_in_the_closing_survey_names_the_part_it_fell_in() {
    let mut b = Bench::slow("stop-closing", 0.35).await;
    b.person
        .ok("model_finder.configure", json!({"config": config()}))
        .await;
    b.started().await;
    b.until("the closing survey", |s| {
        s["part"] == "closing_survey" && s["state"] == "running"
    })
    .await;
    b.person.ok("model_finder.stop", json!({})).await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{}", end["end"]);
    assert_eq!(end["end"]["part"], "closing_survey", "{}", end["end"]);
    record_log(&end).await;
    let kept = std::fs::read(folder(&end).join("results/finder_outcome.json")).unwrap();
    let kept: serde_json::Value = serde_json::from_slice(&kept).unwrap();
    assert_eq!(kept["end"]["part"], "closing_survey", "{}", kept["end"]);
}

/// While a run climbs its state and `model_finder.live` say what plays, what comes next
/// and how long it has taken.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_climb_is_shown_as_it_happens() {
    let schema = Schema::load();
    let mut b = Bench::configured("live", 0.24, 15.0).await;
    let first = b.person.ok("model_finder.status", json!({})).await;
    assert_eq!(first["clock"]["started_unix"], Value::Null);
    assert_eq!(first["identity"]["design"]["part_number"], "B-1");
    // Every row of the plan but its three surveys.
    let rows = first["plan"]["rows"].as_array().unwrap().len();
    assert_eq!(first["upcoming"].as_array().unwrap().len(), rows - 3);
    let live = b.person.ok("model_finder.live", json!({"gauge": 1})).await;
    assert_eq!(live["what"], "nothing", "{live}");

    b.started().await;
    let (mut surveyed, mut played, mut halves) = (false, false, false);
    loop {
        let s = b.person.ok("model_finder.status", json!({})).await;
        if s["state"] == "finished" {
            break;
        }
        let id = b
            .person
            .send_off_description("model_finder.live", json!({"gauge": 1}))
            .await;
        let answer = b.person.answer(id, support::finder::LONG).await.unwrap();
        schema.assert_valid(&answer["result"], Some("modelFinderLiveResult"));
        let live = &answer["result"];
        let lines = live["frequency_hz"].as_array().unwrap().len();
        let full = |k: &str| live[k].as_array().is_some_and(|v| v.len() == lines);
        match live["what"].as_str().unwrap() {
            "survey" => {
                assert!(full("measured") && full("limit") && live["asked"].is_null());
                surveyed = true;
            }
            "burst" => {
                assert!(full("asked") && full("predicted"), "{live}");
                played |= full("measured") && live["frames"].as_u64().unwrap() > 0;
                halves |= live["kind"] == "half_step";
            }
            _ => {}
        }
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    }
    assert!(surveyed && played && halves, "{surveyed} {played} {halves}");

    let states: Vec<Value> = b
        .person
        .of_topic("model_finder.status")
        .iter()
        .map(|e| e.data().clone())
        .collect();
    let mut elapsed = 0.0;
    let mut said = None;
    let (mut shown, mut half) = (0, false);
    for s in states
        .iter()
        .filter(|s| !s["clock"]["started_unix"].is_null())
    {
        let now = s["clock"]["elapsed_s"].as_f64().unwrap();
        assert!(now >= elapsed, "the clock runs on");
        elapsed = now;
        let playing = &s["playing"];
        assert!(s["next"].is_null() || playing.is_null());
        if !s["next"].is_null() {
            assert_eq!(s["next"]["asked_db"], s["upcoming"][0]["asked_db"]);
            assert!(s["next"]["drives"][0]["rms_v"].as_f64().unwrap() > 0.0);
            assert_eq!(s["next"]["refused"], json!([]));
            said = Some(s["next"].clone());
        }
        if !playing.is_null() {
            let stage = playing["stage"].as_u64().unwrap() as usize;
            let under = playing["stages_db"][stage].as_f64().unwrap();
            let level = playing["asked_db"].as_f64().unwrap() + under;
            assert!((playing["level_db"].as_f64().unwrap() - level).abs() < 1e-2);
            half |= playing["kind"] == "half_step";
            if let Some(n) = said.take() {
                if n["asked_db"] == playing["asked_db"] {
                    assert_eq!(n, playing["predicted"], "played as it was shown");
                    shown += 1;
                }
            }
        }
    }
    assert!(shown > 0 && half, "{shown} {half}");
    let end = states.last().unwrap();
    assert!(end["playing"].is_null() && end["next"].is_null());
    assert_eq!(end["upcoming"], json!([]));
    assert_eq!(end["clock"]["left_s"], 0);
    assert_eq!(end["clock"]["driven_s"], end["progress"]["driven_s"]);
    assert_events(&b, &schema);
    record_log(end).await;
}

/// A run whose article is not back within the time allowed is surveyed again by a
/// person: the reading moves, the one it ended with is kept, and it is asked for once.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_person_surveys_a_finished_run_again() {
    let schema = Schema::load();
    let mut b = Bench::slow("again", 0.35).await;
    b.person
        .ok("model_finder.configure", json!({"config": config()}))
        .await;
    let e = b
        .person
        .refused(
            "model_finder.survey_again",
            json!({"operator": "A. Person"}),
        )
        .await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    b.started().await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    let was = &end["closing"];
    assert_eq!(was["verdict"], "coming_back", "{was}");
    assert_eq!(was["size"], "drifted");
    assert_eq!(was["may_survey_again"], true);

    let e = b
        .person
        .refused("model_finder.survey_again", json!({}))
        .await;
    assert_eq!(e["reason"], "no_name", "{e}");
    let begun = b
        .person
        .ok(
            "model_finder.survey_again",
            json!({"operator": "A. Person"}),
        )
        .await;
    assert_eq!(begun["state"], "running", "{begun}");
    assert_eq!(begun["part"], "survey_again");
    let again = b
        .until("the survey's end", |s| {
            s["state"] == "finished" && s["closing"]["again"][0].is_object()
        })
        .await;
    let now = &again["closing"];
    assert_eq!(now["verdict"], "came_back", "{now}");
    assert_eq!(now["original"]["verdict"], "coming_back");
    assert_eq!(now["original"]["message"], was["message"]);
    assert_eq!(now["again"][0]["by"], "A. Person");
    assert_eq!(now["again"][0]["seat"], SHELL);
    assert_eq!(again["end"], end["end"]);
    assert_eq!(again["surveys"][3]["part"], "survey_again");
    let e = b
        .person
        .refused(
            "model_finder.survey_again",
            json!({"operator": "A. Person"}),
        )
        .await;
    assert_eq!(e["reason"], "nothing_to_survey", "{e}");
    assert_events(&b, &schema);
    record_log(&again).await;
}

/// The samples of a stream of the record, a frame of `width` after another.
fn stream(folder: &std::path::Path, name: &str, width: usize) -> Vec<Vec<f32>> {
    let bytes = std::fs::read(folder.join(format!("streams/{name}/telemetry.f32"))).unwrap();
    let all: Vec<f32> = bytes
        .as_chunks::<4>()
        .0
        .iter()
        .map(|b| f32::from_le_bytes(*b))
        .collect();
    assert_eq!(all.len() % width, 0, "{name}");
    (0..width)
        .map(|c| all.iter().skip(c).step_by(width).copied().collect())
        .collect()
}

/// The delay at which `heard` follows `driven` most closely, in frames.
fn delay(driven: &[f32], heard: &[f32], most: usize) -> usize {
    let at = |lag: usize| -> f64 {
        let pairs = driven.iter().zip(&heard[lag..]);
        pairs.map(|(d, h)| f64::from(*d) * f64::from(*h)).sum()
    };
    (0..most)
        .max_by(|a, b| at(*a).abs().total_cmp(&at(*b).abs()))
        .unwrap()
}

/// `streams/drives` is frame for frame with `streams/inputs` (`docs/run-folder.md`): the
/// drives stop between the parts of a run, and what is played after a stop is still found
/// at its own frame of the inputs.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_drives_line_up_with_the_inputs_after_every_stop() {
    let (plant, rows, config) = two_modes();
    let mut b = Bench::on("line-up", &plant, rows, 0.0, LONG).await;
    b.person
        .ok("model_finder.configure", json!({"config": config}))
        .await;
    b.started().await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    record_log(&end).await;
    let dir = folder(&end);
    let inputs = stream(&dir, "inputs", 2);
    let drive = stream(&dir, "drives", 1).remove(0);

    // The delay from the drive to the response in the opening survey and in the closing one,
    // which play the same shape at the same level, with every stop of the run between them.
    let window = 8192;
    let from = drive.iter().position(|v| *v != 0.0).unwrap();
    let to = drive.iter().rposition(|v| *v != 0.0).unwrap() - 2 * window;
    let at = |i: usize| delay(&drive[i..i + window], &inputs[0][i..], 2048);
    let (opening, closing) = (at(from), at(to));
    assert!(opening.abs_diff(closing) <= 1, "{opening} then {closing}");

    assert_eq!(drive.len(), inputs[0].len());
    for s in ["inputs", "drives"] {
        let said = std::fs::read(dir.join(format!("streams/{s}/stream.json"))).unwrap();
        let said: Value = serde_json::from_slice(&said).unwrap();
        assert_eq!(said["frames"], drive.len(), "{s}: {said}");
    }
}
