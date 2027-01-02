//! MIMO Mixed Mode end to end on the simulator's linear 4 by 4 sine structure,
//! through the wire: configure, arm, identify, review, proceed with a floor, two
//! tones and a band, the level by hand to full and back, hold and resume, a part
//! switched off, and a stop, ending in a complete run folder; a run in the
//! automatic schedule to completion at full level; a run switched to manual
//! mode and taken to full level by hand to completion; and the review's two
//! holds, a failed gate and a prediction over a ceiling, each released only by
//! an override in the operator's words.
//!
//! The runs are SIMULATED; nothing here is evidence about hardware.

mod support;

use sds_control::server::Service;
use serde_json::{json, Value};
use std::path::Path;
use std::time::Duration;
use support::mmix::{self, controller, opts};
use support::{assert_sent_by, record_log, serve, Client};

async fn client() -> Client {
    let mut o = opts(Duration::from_secs(600));
    o.record.stream_buffer_s = 600.0;
    let addr = serve(Service::with_options(o)).await;
    Client::connect(addr).await
}

fn part<'a>(s: &'a Value, id: &str) -> &'a Value {
    s["parts"]
        .as_array()
        .and_then(|p| p.iter().find(|p| p["id"] == id))
        .unwrap_or_else(|| panic!("no part {id} in {}", s["parts"]))
}

fn json_at(p: &Path) -> Value {
    serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_mixed_runs_by_hand_through_the_wire_to_a_complete_folder() {
    let mut c = client().await;
    controller(&mut c).await;
    // Manual mode completes after its time at full level too: long enough here
    // that the stop ends the run.
    let cfg = mmix::full_level_s(mmix::manual(mmix::floor_tones_band(), -6.0), 600.0);
    let dry = c
        .ok(
            "mimo_mixed.configure",
            json!({"config": cfg, "dry_run": true}),
        )
        .await;
    assert_eq!(dry["errors"], json!([]), "{dry}");
    let r = c.ok("mimo_mixed.configure", json!({"config": cfg})).await;
    assert_eq!(r["state"]["state"], "configured", "{r}");

    let s = c.ok("mimo_mixed.arm", json!({})).await;
    assert_eq!(s["state"], "armed", "{s}");
    c.ok("mimo_mixed.start", json!({})).await;
    let s = mmix::phase(&mut c, "awaiting_review").await;
    let id = &s["identification"];
    assert_eq!(id["passed"], true, "{id}");
    assert_eq!(id["band_coherence"].as_array().unwrap().len(), 4, "{id}");

    // Nothing but proceed moves the run on from the review.
    mmix::refused_as(&mut c, "mimo_mixed.hold", json!({}), "wrong_state").await;
    c.ok("mimo_mixed.proceed", json!({})).await;
    let s = mmix::phase(&mut c, "engaged").await;
    assert_eq!(s["mode"], "manual", "{s}");
    for p in ["t1", "t2", "b1"] {
        assert_eq!(part(&s, p)["enabled"], true, "{}", s["parts"]);
    }

    // The level by hand: to full, down 3 dB, back to full.
    let r = c.ok("mimo_mixed.level", json!({"to_db": 0.0})).await;
    assert_eq!(r["level_db"], 0.0, "{r}");
    mmix::until(&mut c, "full level", |s| s["level_db"] == 0.0).await;
    let r = c.ok("mimo_mixed.level", json!({"delta_db": -3.0})).await;
    assert_eq!(r["level_db"], -3.0, "{r}");
    mmix::until(&mut c, "-3 dB", |s| s["level_db"] == -3.0).await;
    c.ok("mimo_mixed.level", json!({"to_db": 0.0})).await;
    let s = mmix::until(&mut c, "full level again", |s| s["level_db"] == 0.0).await;
    assert!(
        s["floor"]["loops"].as_u64().unwrap_or(0) > 0,
        "{}",
        s["floor"]
    );

    // Hold and resume.
    c.ok("mimo_mixed.hold", json!({})).await;
    mmix::until(&mut c, "held", |s| s["held"] == true).await;
    c.ok("mimo_mixed.resume", json!({})).await;
    mmix::until(&mut c, "resumed", |s| s["held"] == false).await;

    // A tone off; the floor cannot be switched off.
    let r = c
        .ok("mimo_mixed.part", json!({"id": "t2", "on": false}))
        .await;
    assert_eq!(r, json!({"id": "t2", "on": false}));
    let s = mmix::until(&mut c, "t2 off", |s| part(s, "t2")["on"] == false).await;
    assert_eq!(part(&s, "t2")["enabled"], false, "{}", s["parts"]);
    assert_eq!(part(&s, "t1")["on"], true, "{}", s["parts"]);
    let e = mmix::refused_as(
        &mut c,
        "mimo_mixed.part",
        json!({"id": "nope", "on": false}),
        "part_refused",
    )
    .await;
    assert_eq!(e["detail"]["why"], "unknown_part", "{e}");

    c.ok("mimo_mixed.stop", json!({})).await;
    let end = mmix::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{}", end["end"]);
    // Once the run has ended nothing plays: no part is on, the band included.
    for p in ["floor", "t1", "t2", "b1"] {
        assert_eq!(part(&end, p)["on"], false, "{p}: {}", end["parts"]);
    }
    let folder = mmix::folder(&end);
    let run = mmix::complete(&folder).await;
    assert_eq!(run["test"], "mimo_mixed", "{run}");

    // The record: setup at arm, the table, the laws and their calls, the results.
    let setup = json_at(&folder.join("setup.json"));
    assert_eq!(setup["config"]["schedule"]["mode"], "manual");
    assert_eq!(
        setup["resolved"]["law"]["floor"]["law"]["id"],
        "pinv_closed"
    );
    assert_eq!(setup["resolved"]["law"]["tones"]["law"]["id"], "matrix");
    assert!(folder.join("table.json").is_file());
    let law = json_at(&folder.join("law/law.json"));
    assert_eq!(
        law["calls"]["format"], "hertzforge.mimo_mixed.law_ticks.v1",
        "{law}"
    );
    for r in [
        "reference",
        "identification_frf",
        "identification_coherence",
        "control_spectra",
        "drive_spectra",
        "tone_levels",
        "band_levels",
        "drive_levels",
        "control_trace",
    ] {
        assert!(
            folder.join(format!("results/{r}.json")).is_file(),
            "no result {r} in {}",
            folder.display()
        );
    }
    let ended = json_at(&folder.join("end.json"));
    assert_eq!(ended["end"]["outcome"], "operator_stop", "{ended}");
    assert_eq!(ended["streams"]["inputs"]["drops"], 0, "{ended}");
    let log = std::fs::read_to_string(folder.join("log.jsonl")).unwrap();
    for word in ["level", "hold", "resume", "t2"] {
        assert!(log.contains(word), "the log never says {word}:\n{log}");
    }
    // Every command logged names the seat holder that sent it.
    assert_sent_by(
        &record_log(&end).await,
        &[
            ("event", "arm"),
            ("action", "level"),
            ("action", "hold"),
            ("action", "resume"),
            ("action", "part"),
        ],
        "A. Operator at Shell (controller)",
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_mixed_runs_its_schedule_to_completion_at_full_level() {
    let mut c = client().await;
    controller(&mut c).await;
    let cfg = mmix::full_level_s(mmix::floor_tones_band(), 2.0);
    c.ok("mimo_mixed.configure", json!({"config": cfg})).await;
    c.ok("mimo_mixed.start", json!({})).await;
    mmix::phase(&mut c, "awaiting_review").await;
    c.ok("mimo_mixed.proceed", json!({})).await;
    let s = mmix::phase(&mut c, "full_level").await;
    assert_eq!(s["mode"], "auto", "{s}");
    // In the automatic schedule the level is the schedule's.
    mmix::refused_as(
        &mut c,
        "mimo_mixed.level",
        json!({"to_db": -3.0}),
        "manual_mode_required",
    )
    .await;
    let end = mmix::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    // The parts keep what they read at full level, not the ramp's last frames.
    for id in ["t1", "t2"] {
        let p = part(&end, id);
        assert_eq!(p["on"], false, "{p}");
        for x in p["controls"].as_array().unwrap() {
            let (target, got) = (
                x["target"].as_f64().unwrap(),
                x["measured"].as_f64().unwrap(),
            );
            assert!(got > 0.5 * target && got < 2.0 * target, "{id}: {x}");
        }
    }
    let run = mmix::complete(&mmix::folder(&end)).await;
    assert_eq!(run["complete"], true);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_mixed_switched_to_manual_reaches_full_level_by_hand_and_completes() {
    let mut c = client().await;
    controller(&mut c).await;
    let cfg = mmix::full_level_s(mmix::floor_tones_band(), 2.0);
    c.ok("mimo_mixed.configure", json!({"config": cfg})).await;
    let e = mmix::refused_as(
        &mut c,
        "mimo_mixed.mode",
        json!({"mode": "fast"}),
        "bad_params",
    )
    .await;
    assert!(e.to_string().contains("mode"), "{e}");
    c.ok("mimo_mixed.start", json!({})).await;
    mmix::phase(&mut c, "awaiting_review").await;
    c.ok("mimo_mixed.proceed", json!({})).await;
    mmix::phase(&mut c, "engaged").await;
    let r = c.ok("mimo_mixed.mode", json!({"mode": "manual"})).await;
    assert_eq!(r, json!({"mode": "manual"}));
    let s = mmix::until(&mut c, "manual", |s| s["mode"] == "manual").await;
    // In manual mode the level stays where it is.
    let at = s["level_db"].as_f64().unwrap();
    assert!(at < 0.0, "{s}");
    c.pump(Duration::from_secs(3)).await;
    let s = c.ok("mimo_mixed.state", json!({})).await;
    assert_eq!(s["level_db"].as_f64().unwrap(), at, "{s}");
    let e = mmix::refused_as(
        &mut c,
        "mimo_mixed.level",
        json!({"to_db": -1.5}),
        "not_a_rung",
    )
    .await;
    assert_eq!(e["detail"]["levels_db"], json!([-6.0, -3.0, 0.0]), "{e}");
    c.ok("mimo_mixed.level", json!({"to_db": 0.0})).await;
    mmix::phase(&mut c, "full_level").await;
    let end = mmix::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    let folder = mmix::folder(&end);
    mmix::complete(&folder).await;
    let log = std::fs::read_to_string(folder.join("log.jsonl")).unwrap();
    assert!(
        log.lines()
            .any(|l| l.contains("\"mode\"") && l.contains("\"manual\"")),
        "the log never records the switch to manual:\n{log}"
    );
    assert_sent_by(
        &record_log(&end).await,
        &[("action", "mode"), ("action", "level")],
        "A. Operator at Shell (controller)",
    );
}

/// Run `cfg` to the review and see it held at `phase`; the state.
/// The limit channel takes the floor's place on the lines it holds, near 0 there, while the tones
/// and the rest of the floor stay the controls'.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_mixed_the_control_error_follows_an_active_limit_on_the_floor() {
    let schema = support::schema::Schema::load();
    // paced, so frames are sent at full level however busy the machine is
    let addr = serve(Service::with_options(mmix::paced(
        10.0,
        Duration::from_secs(600),
    )))
    .await;
    let mut c = Client::connect(addr).await;
    support::msine::controller(&mut c, 4, 2, 4).await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"sine_structure": "sine-base-article-6x4"}}),
    )
    .await;
    let mut cfg = mmix::full_level_s(mmix::floor_tones_band(), 10.0);
    for (k, d) in cfg["drives"].as_array_mut().unwrap().iter_mut().enumerate() {
        d["channel_index"] = json!(7 + k);
    }
    // 400 to 600 Hz, on 4 Hz lines
    let ceiling: Vec<f64> = (0..2049)
        .map(|l| if (100..=150).contains(&l) { 1e-4 } else { 1e3 })
        .collect();
    cfg["limits"] = json!([{"channel_index": 5, "ceiling_psd": ceiling, "abort_margin_db": 20}]);
    cfg["protections"]["envelope_abort_percent"] = json!(100);
    c.ok(
        "mimo_mixed.subscribe",
        json!({"rate_hz": 2, "plots": [{"id": "err", "quantity": "control_error"},
                                        {"id": "two", "quantity": "control_error", "channels": [2], "parts": ["t1"]}]}),
    )
    .await;
    c.ok("mimo_mixed.configure", json!({"config": cfg})).await;
    c.ok("mimo_mixed.start", json!({})).await;
    let review = mmix::phase(&mut c, "awaiting_review").await;
    let said = &review["prediction"]["limits"][0];
    assert_eq!(
        (&said["channel"], &said["mark"]),
        (&json!(5), &json!("limiting"))
    );
    let words = said["words"].as_str().unwrap().to_owned();
    assert!(words.starts_with("Limit will be active from 4"), "{words}");
    schema.assert_valid(&review, Some("mimoMixedState"));
    c.ok("mimo_mixed.proceed", json!({})).await;
    let end = mmix::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    let data = c.of_topic("mimo_mixed.data");
    let e = data
        .iter()
        .rfind(|e| {
            e.data()["phase"] == "full_level"
                && e.data()["plots"][0]["views"][0]["regions"]
                    .as_array()
                    .is_some_and(|r| r.iter().any(|r| r["label"] == "Ch 5 Limit Active"))
        })
        .expect("a frame at full level with the limit active");
    schema.assert_valid(e.data(), Some("mimoMixedData"));
    let view = &e.data()["plots"][0]["views"][0];
    let names = |view: &Value| -> Vec<String> {
        let s = view["series"].as_array().unwrap().iter();
        s.map(|s| s["name"].as_str().unwrap().to_owned()).collect()
    };
    let all = names(view);
    for c in 1..=4 {
        assert!(all.contains(&format!("Control {c}")), "{all:?}");
    }
    assert!(all.contains(&"Alarm high".to_owned()), "one set: {all:?}");
    let two = names(&e.data()["plots"][1]["views"][0]);
    assert!(two.contains(&"Control 2".to_owned()) && !two.contains(&"Control 1".to_owned()));
    assert_eq!(two.iter().filter(|n| n.ends_with(", Control 2")).count(), 1);
    let curve = |name: &str, of: &str| -> Vec<f64> {
        let s = view["series"].as_array().unwrap().iter();
        let s = s
            .clone()
            .find(|s| s["name"].as_str().unwrap().starts_with(name));
        let s = s.unwrap_or_else(|| panic!("no {name}: {all:?}"));
        let dec = e.decoded.as_ref().unwrap();
        dec.array(&s[of]).unwrap().to_f64()
    };
    let (f, held) = (
        curve("Active limit: Channel 5", "x"),
        curve("Active limit: Channel 5", "y"),
    );
    let on: Vec<usize> = (0..f.len()).filter(|k| !held[*k].is_nan()).collect();
    println!(
        "{on:?} {:?}",
        on.iter().map(|k| held[*k]).collect::<Vec<_>>()
    );
    assert!(on.len() > 20, "{} lines", on.len());
    assert!(on.iter().all(|k| (400.0..=600.0).contains(&f[*k])));
    let mean = on.iter().map(|k| held[*k]).sum::<f64>() / on.len() as f64;
    assert!(mean.abs() < 1.0, "{mean} dB");
    for c in 1..=4 {
        let y = curve(&format!("Control {c}"), "y");
        assert!(on.iter().all(|k| y[*k].is_nan()), "control {c}");
        assert!(y.iter().filter(|y| y.is_finite()).count() > 200);
    }
}

async fn held_at_review(c: &mut Client, cfg: &Value, phase: &str) -> Value {
    c.ok("mimo_mixed.configure", json!({"config": cfg})).await;
    c.ok("mimo_mixed.start", json!({})).await;
    let s = mmix::phase(c, phase).await;
    assert_eq!(s["state"], "review", "{s}");
    mmix::refused_as(c, "mimo_mixed.proceed", json!({}), phase).await;
    s
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_mixed_a_failed_gate_holds_until_the_operator_overrides_it() {
    let mut c = client().await;
    controller(&mut c).await;
    let mut cfg = mmix::floor_tones_band();
    cfg["gates"]["coherence_threshold"] = json!(0.999_999_999);
    let s = held_at_review(&mut c, &cfg, "gate_failed").await;
    assert_eq!(
        s["identification"]["passed"], false,
        "{}",
        s["identification"]
    );
    // An override is the operator's words; it cannot be empty.
    let e = mmix::refused_as(
        &mut c,
        "mimo_mixed.override",
        json!({"ack": " "}),
        "bad_params",
    )
    .await;
    assert!(e.to_string().contains("ack"), "{e}");
    mmix::refused_as(
        &mut c,
        "mimo_mixed.override",
        json!({"ack": "seen", "reason": "prediction_exceeded"}),
        "override_not_needed",
    )
    .await;
    let s = c
        .ok(
            "mimo_mixed.override",
            json!({"ack": "Coherence low at the band edges; accepted.", "reason": "gate_failed"}),
        )
        .await;
    assert_eq!(s["override"]["reason"], "gate_failed", "{s}");
    support::schema::Schema::load().assert_valid(&s, Some("mimoMixedState"));
    mmix::phase(&mut c, "engaged").await;
    // Past the review there is nothing to override.
    mmix::refused_as(
        &mut c,
        "mimo_mixed.override",
        json!({"ack": "again"}),
        "wrong_state",
    )
    .await;
    c.ok("mimo_mixed.stop", json!({})).await;
    let end = mmix::state(&mut c, "finished").await;
    let folder = mmix::folder(&end);
    mmix::complete(&folder).await;
    let ended = json_at(&folder.join("end.json"));
    assert_eq!(ended["overrides"][0]["reason"], "gate_failed", "{ended}");
    assert_eq!(
        ended["overrides"][0]["text"], "Coherence low at the band edges; accepted.",
        "{ended}"
    );
    let log = std::fs::read_to_string(folder.join("log.jsonl")).unwrap();
    assert!(
        log.lines()
            .any(|l| l.contains("\"override\"") && l.contains("gate_failed")),
        "the log never records the override:\n{log}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_mixed_a_prediction_over_a_ceiling_holds_until_the_operator_overrides_it() {
    let mut c = client().await;
    controller(&mut c).await;
    // The prediction at a passed review gives each drive's total.
    let cfg = mmix::floor_tones_band();
    c.ok("mimo_mixed.configure", json!({"config": cfg})).await;
    c.ok("mimo_mixed.start", json!({})).await;
    let s = mmix::phase(&mut c, "awaiting_review").await;
    let schema = support::schema::Schema::load();
    schema.assert_valid(&s, Some("mimoMixedState"));
    let p = &s["prediction"];
    assert_eq!(p["within"], true, "{p}");
    let drives = p["drives"].as_array().unwrap();
    assert_eq!(drives.len(), 4, "{p}");
    for d in drives {
        let random = d["random_rms_v"].as_f64().unwrap();
        let total = d["total_rms_v"].as_f64().unwrap();
        // The random part alone, under the total with the tones.
        assert!(random > 0.0 && random < total, "{d}");
        assert!(d["random_peak_factor"].as_f64().unwrap() > 1.0, "{d}");
    }
    let total0 = drives[0]["total_rms_v"].as_f64().unwrap();
    let tones0 = drives[0]["tone_peak_sum_v"].as_f64().unwrap();
    // A review that passed has nothing to override.
    mmix::refused_as(
        &mut c,
        "mimo_mixed.override",
        json!({"ack": "seen"}),
        "override_not_needed",
    )
    .await;
    c.ok("mimo_mixed.abort", json!({})).await;
    mmix::state(&mut c, "finished").await;
    // The waits below look back through the events: start them afresh.
    c.events.clear();

    // A ceiling under the first drive's predicted total holds the review.
    let mut cfg = mmix::floor_tones_band();
    cfg["drives"][0]["ceiling_vrms"] = json!(0.7 * total0);
    let s = held_at_review(&mut c, &cfg, "prediction_exceeded").await;
    schema.assert_valid(&s, Some("mimoMixedState"));
    let p = &s["prediction"];
    assert_eq!(p["within"], false, "{p}");
    assert_eq!(p["drives"][0]["within"], false, "{p}");
    mmix::refused_as(
        &mut c,
        "mimo_mixed.override",
        json!({"ack": "seen", "reason": "gate_failed"}),
        "override_not_needed",
    )
    .await;
    let s = c
        .ok(
            "mimo_mixed.override",
            json!({"ack": "The ceiling is conservative.", "reason": "prediction_exceeded"}),
        )
        .await;
    assert_eq!(s["override"]["reason"], "prediction_exceeded", "{s}");
    let s = mmix::until(&mut c, "past the review", |s| s["state"] != "review").await;
    assert_ne!(s["phase"], "prediction_exceeded", "{s}");
    // Past the review the drive's own protections still stand: the run may end
    // on its own over the ceiling before the abort reaches it.
    if s["state"] != "finished" {
        let _ = c.call("mimo_mixed.abort", json!({})).await;
    }
    let end = mmix::state(&mut c, "finished").await;
    let folder = mmix::folder(&end);
    mmix::complete(&folder).await;
    let ended = json_at(&folder.join("end.json"));
    assert_eq!(
        ended["overrides"][0]["reason"], "prediction_exceeded",
        "{ended}"
    );
    c.events.clear();

    // A peak ceiling under the first drive's tones alone cannot fit: the review
    // waits, and both proceed and override are refused by that name (found on
    // the NI loopback: the override said the prediction was within).
    let mut cfg = mmix::floor_tones_band();
    cfg["drives"][0]["peak_v"] = json!(0.5 * tones0);
    cfg["drives"][0]["abort_vpk"] = json!(0.6 * tones0);
    c.ok("mimo_mixed.configure", json!({"config": cfg})).await;
    c.ok("mimo_mixed.start", json!({})).await;
    let s = mmix::phase(&mut c, "awaiting_review").await;
    assert_eq!(s["prediction"]["within"], false, "{}", s["prediction"]);
    assert_eq!(
        s["prediction"]["forecast"]["refused"], "budget_cannot_fit",
        "{}",
        s["prediction"]
    );
    mmix::refused_as(&mut c, "mimo_mixed.proceed", json!({}), "budget_cannot_fit").await;
    mmix::refused_as(
        &mut c,
        "mimo_mixed.override",
        json!({"ack": "seen"}),
        "budget_cannot_fit",
    )
    .await;
    c.ok("mimo_mixed.abort", json!({})).await;
    mmix::state(&mut c, "finished").await;
}

/// The aborts off at a level leave the run to go on past a band it cannot hold there, and on at
/// the next level they end it. Mutation: judge the aborts at every level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_mixed_aborts_off_at_the_first_level_leave_the_abort_to_the_next() {
    for (off, past_first) in [(json!([]), false), (json!([-6]), true)] {
        let mut c = client().await;
        controller(&mut c).await;
        let mut cfg = mmix::full_level_s(mmix::floor_tones_band(), 10.0);
        cfg["schedule"] = json!({"mode": "auto", "start_db": -6, "table_db": [-6, 0],
                                 "dwell_s": [10], "aborts_off_db": off});
        for p in cfg["parts"].as_array_mut().unwrap() {
            if p["body"]["kind"] == "floor" {
                p["body"]["alarm_db"] = json!([0.01, 0.01]);
                p["body"]["abort_db"] = json!([0.02, 0.02]);
            }
        }
        c.ok("mimo_mixed.configure", json!({ "config": cfg })).await;
        c.ok("mimo_mixed.start", json!({})).await;
        mmix::phase(&mut c, "awaiting_review").await;
        c.ok("mimo_mixed.proceed", json!({})).await;
        let end = mmix::state(&mut c, "finished").await;
        let at = support::ended_by_a_band(&end);
        assert_eq!(at > -5.9, past_first, "ended at {at} dB: {}", end["end"]);
    }
}
