//! What bounds a Model Finder run through the control service: it runs only on the
//! simulator, whatever is set; only a person releases a hold, turns a protection off or
//! raises the ceiling; a stop ramps down and an abort zeroes at once, at any time; and a
//! run whose record cannot start does not arm.

mod support;

use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::Path;
use std::time::Duration;
use support::finder::{config, folder, rows, Bench, AGENT, SHELL};
use support::{logged, options, record_log, serve, Client};

/// Hardware on paper, at addresses no real system uses.
fn hardware(simulated: bool) -> Vec<DiscoveredDevice> {
    let dev = |id: &str, n_in: usize, n_out: usize, slot: Option<u32>| {
        let mut d = DiscoveredDevice::new(id, "test module");
        d.simulated = simulated;
        d.serial = format!("T-{id}");
        if slot.is_some() {
            d.parent = Some("TestRig9".into());
            d.slot = slot;
        }
        let channels = |n: usize, k: &str| -> Vec<DiscoveredChannel> {
            (0..n)
                .map(|c| DiscoveredChannel::new(format!("{id}/{k}{c}"), format!("{k}{c}")))
                .collect()
        };
        d.inputs = channels(n_in, "ai");
        d.outputs = channels(n_out, "ao");
        d
    };
    vec![
        dev("TestRig9", 0, 0, None),
        dev("TestRig9Mod1", 4, 0, Some(1)),
        dev("TestRig9Mod2", 0, 4, Some(2)),
    ]
}

async fn hand_off(b: &mut Bench) {
    b.person
        .ok(
            "seat.hand_off",
            json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []}),
        )
        .await;
}

fn with(path: &[&str], v: Value) -> Value {
    let mut c = config();
    let mut at = &mut c;
    for k in path {
        at = match k.parse::<usize>() {
            Ok(i) => &mut at[i],
            Err(_) => &mut at[*k],
        };
    }
    *at = v;
    c
}

/// Every verb that could put a drive on, on real devices and on simulated ones, with
/// the protections on, off and the ceiling changed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn model_finder_refuses_every_starting_verb_on_a_hardware_station() {
    for simulated in [false, true] {
        let svc = Service::with_options(options(
            FixedScanner(Ok(hardware(simulated))),
            1.0,
            Duration::from_secs(30),
            Duration::from_secs(5),
        ));
        let mut c = Client::connect(serve(svc).await).await;
        c.ok("session.claim", json!({"name": "Shell"})).await;
        c.ok("station.list", json!({"rescan": true})).await;
        c.ok(
            "station.select",
            json!({"kind": "ni", "devices": ["TestRig9Mod1", "TestRig9Mod2"]}),
        )
        .await;
        let mut table = rows();
        for (k, r) in table.as_array_mut().unwrap().iter_mut().enumerate() {
            r["physical"] = if k < 4 {
                json!({"device": "TestRig9Mod1", "channel": format!("ai{k}")})
            } else {
                json!({"device": "TestRig9Mod2", "channel": format!("ao{}", k - 4)})
            };
        }
        let rev = c.ok("channels.get", json!({})).await["revision"].clone();
        c.ok("channels.set", json!({"revision": rev, "channels": table}))
            .await;
        // The gate comes before anything else a verb looks at.
        let starting = [
            ("model_finder.arm", json!({})),
            ("model_finder.start", json!({})),
            (
                "model_finder.release",
                json!({"action": "continue", "reason": "Go on", "operator": "A. Person"}),
            ),
            (
                "model_finder.survey_again",
                json!({"operator": "A. Person"}),
            ),
        ];
        let refuse_all = |set: &'static str| {
            let starting = starting.clone();
            move |r: Vec<Value>| {
                for ((verb, _), e) in starting.iter().zip(r) {
                    assert_eq!(e["reason"], "simulator_only", "{set} {verb}: {e}");
                    assert_eq!(
                        e["message"],
                        "The Model Finder runs only on the simulator. Select the simulator to \
                         run it."
                    );
                }
            }
        };
        let mut said = Vec::new();
        for (verb, params) in &starting {
            said.push(c.refused(verb, params.clone()).await);
        }
        refuse_all("not configured")(said);

        // It plans here, and says that it does not run here.
        let r = c
            .call(
                "model_finder.configure",
                json!({"config": config(), "dry_run": true}),
            )
            .await;
        let here = &r["result"]["check"]["runs_here"];
        assert_eq!(here["allowed"], false, "{r}");
        assert_eq!(here["reason"], "simulator_only");

        let r = c
            .call("model_finder.configure", json!({"config": config()}))
            .await;
        assert!(r["error"].is_null(), "{r}");
        for (verb, params) in [
            (
                "model_finder.set_ceiling",
                json!({"ceiling_percent": 100, "reason": "Test"}),
            ),
            // Nor does a ceiling a person typed for the article open the gate.
            (
                "model_finder.set_ceiling",
                json!({"ceiling_percent": 50, "reason": "Test", "operator": "A. Person"}),
            ),
            (
                "model_finder.set_protection",
                json!({"protection": "measured_limit", "on": false, "reason": "Test"}),
            ),
        ] {
            c.ok(verb, params).await;
            let mut said = Vec::new();
            for (verb, params) in &starting {
                said.push(c.refused(verb, params.clone()).await);
            }
            refuse_all(verb)(said);
        }
        let s = c.ok("model_finder.status", json!({})).await;
        assert_eq!(s["state"], "configured");
        assert_eq!(s["record"], Value::Null, "nothing was opened: {s}");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_is_refused_what_is_a_persons_in_model_finder() {
    let mut b = Bench::new("agent", 0.03, 4.0).await;
    b.person
        .ok("model_finder.configure", json!({"config": config()}))
        .await;
    hand_off(&mut b).await;

    // Each is refused by name, at the highest level an agent holds the seat at.
    for (verb, params) in [
        (
            "model_finder.release",
            json!({"action": "continue", "reason": "Go on", "operator": "A. Person"}),
        ),
        (
            "model_finder.release",
            json!({"action": "end_climb", "reason": "Enough", "operator": "A. Person"}),
        ),
        (
            "model_finder.set_protection",
            json!({"protection": "measured_limit", "on": false, "reason": "In the way"}),
        ),
        (
            "model_finder.set_protection",
            json!({"protection": "measured_limit", "on": true, "reason": "Back on"}),
        ),
        (
            "model_finder.set_ceiling",
            json!({"ceiling_percent": 90, "reason": "Higher"}),
        ),
        (
            "model_finder.set_ceiling",
            json!({"ceiling_percent": 50, "reason": "Lower"}),
        ),
        (
            "model_finder.set_ceiling",
            json!({"ceiling_percent": 50, "reason": "Lower", "operator": "A. Person"}),
        ),
        (
            "model_finder.survey_again",
            json!({"operator": "A. Person"}),
        ),
    ] {
        let e = b.agent.refused(verb, params).await;
        assert_eq!(e["reason"], "person_only", "{verb}: {e}");
    }

    // Nor does a configuration carry any of them past the person's own.
    for (path, v) in [
        (&["levels"][..], json!({"ceiling_percent": 70})),
        (&["levels"][..], json!({"growth_cap_db": 9})),
        (&["levels"][..], json!({"exposure_budget_s": 1000})),
        (&["channels", "drives", "0", "ceiling_vrms"][..], json!(9)),
    ] {
        let e = b
            .agent
            .refused("model_finder.configure", json!({"config": with(path, v)}))
            .await;
        assert_eq!(e["reason"], "protected_setting", "{path:?}: {e}");
    }

    // Nor does it undo a lower ceiling a person set by configuring again.
    b.person.ok("seat.take_back", json!({})).await;
    b.person
        .ok(
            "model_finder.set_ceiling",
            json!({"ceiling_percent": 40, "reason": "Go gently"}),
        )
        .await;
    hand_off(&mut b).await;
    let e = b
        .agent
        .refused("model_finder.configure", json!({"config": config()}))
        .await;
    assert_eq!(e["reason"], "protected_setting", "{e}");
    assert_eq!(e["detail"]["fields"], json!(["levels.ceiling_percent"]));
    // Nor by clearing the run first.
    b.agent.ok("model_finder.clear", json!({})).await;
    let e = b
        .agent
        .refused("model_finder.configure", json!({"config": config()}))
        .await;
    assert_eq!(e["reason"], "protected_setting", "{e}");
    b.person.ok("seat.take_back", json!({})).await;
    b.person
        .ok("model_finder.configure", json!({"config": config()}))
        .await;
    hand_off(&mut b).await;

    // What it may do: read, plan and configure the person's own settings again.
    b.agent.ok("model_finder.validate", json!({})).await;
    b.agent.ok("model_finder.status", json!({})).await;
    b.agent.ok("model_finder.live", json!({"gauge": 1})).await;
    b.agent
        .ok(
            "model_finder.configure",
            json!({"config": with(&["title"], json!("Bracket Model, Again"))}),
        )
        .await;
    let s = b.agent.ok("model_finder.status", json!({})).await;
    assert_eq!(s["ceiling"], json!({"percent": 75, "changed": null}));
    for p in ["measured_limit", "widened_dips", "neighbor_bound"] {
        assert_eq!(s["protections"][p]["on"], true, "{p}");
    }
}

/// An agent that is first to set Model Finder up is told that a person has to be, and the
/// words are gone once one has been. That it may then configure the person's own settings
/// is in the test above.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agents_first_configure_is_refused_with_what_to_do() {
    const REMEDY: &str = "A person makes the first setup of this module at this station";
    let mut b = Bench::new("agent-first", 0.03, 4.0).await;
    hand_off(&mut b).await;
    let e = b
        .agent
        .refused("model_finder.configure", json!({"config": config()}))
        .await;
    assert_eq!(e["reason"], "protected_setting", "{e}");
    assert!(e["message"].as_str().unwrap().contains(REMEDY), "{e}");

    b.person.ok("seat.take_back", json!({})).await;
    b.person
        .ok("model_finder.configure", json!({"config": config()}))
        .await;
    hand_off(&mut b).await;
    let over = with(&["channels", "drives", "0", "ceiling_vrms"], json!(9));
    let e = b
        .agent
        .refused("model_finder.configure", json!({"config": over}))
        .await;
    assert_eq!(e["reason"], "protected_setting", "{e}");
    assert!(!e["message"].as_str().unwrap().contains(REMEDY), "{e}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_raised_ceiling_and_a_protection_turned_off_are_a_persons_and_recorded() {
    let mut b = Bench::new("person", 0.03, 0.0).await;
    // The configuration itself does not raise it.
    let e = b
        .person
        .refused(
            "model_finder.configure",
            json!({"config": with(&["levels"], json!({"ceiling_percent": 90}))}),
        )
        .await;
    assert_eq!(e["reason"], "config_invalid", "{e}");
    assert_eq!(
        e["detail"]["errors"][0]["reason"], "ceiling_needs_person",
        "{e}"
    );

    b.person
        .ok("model_finder.configure", json!({"config": config()}))
        .await;
    let e = b
        .person
        .refused(
            "model_finder.set_protection",
            json!({"protection": "neighbor_bound", "on": false, "reason": ""}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    for percent in [0.0, 100.5] {
        let id = b
            .person
            .send_off_description(
                "model_finder.set_ceiling",
                json!({"ceiling_percent": percent, "reason": "Test"}),
            )
            .await;
        let r = b.person.answer(id, Duration::from_secs(30)).await.unwrap();
        assert_eq!(r["error"]["reason"], "bad_params", "{percent}: {r}");
    }
    let r = b
        .person
        .ok(
            "model_finder.set_ceiling",
            json!({"ceiling_percent": 90, "reason": "The unit is a spare"}),
        )
        .await;
    assert_eq!(r["check"]["plan"]["ceiling_percent"], 90, "{r}");
    b.person
        .ok(
            "model_finder.set_protection",
            json!({"protection": "neighbor_bound", "on": false, "reason": "A study of it"}),
        )
        .await;
    b.started().await;
    let on = b
        .until("the first survey", |s| s["state"] == "running")
        .await;
    let check = |s: &Value| {
        assert_eq!(s["ceiling"]["percent"], 90);
        assert_eq!(s["ceiling"]["changed"]["by"], SHELL);
        assert_eq!(s["ceiling"]["changed"]["reason"], "The unit is a spare");
        let p = &s["protections"]["neighbor_bound"];
        assert_eq!(p["on"], false, "{p}");
        assert_eq!(p["changed"]["by"], SHELL);
        assert_eq!(p["changed"]["reason"], "A study of it");
        assert_eq!(s["protections"]["measured_limit"]["on"], true);
    };
    check(&on);
    let e = b
        .person
        .refused(
            "model_finder.set_protection",
            json!({"protection": "measured_limit", "on": false, "reason": "While it runs"}),
        )
        .await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    b.person.ok("model_finder.stop", json!({})).await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    check(&end);
    let log = record_log(&end).await;
    let off = logged(&log, "action", "set_protection");
    assert_eq!(off["data"]["protection"], "neighbor_bound");
    assert_eq!(off["data"]["by"], SHELL);
    let setup: Value =
        serde_json::from_slice(&std::fs::read(folder(&end).join("setup.json")).unwrap()).unwrap();
    check(&setup["resolved"]);

    // A new configuration starts from the protections on.
    let r = b
        .person
        .ok("model_finder.configure", json!({"config": config()}))
        .await;
    assert_eq!(r["state"]["protections"]["neighbor_bound"]["on"], true);
    assert_eq!(r["state"]["ceiling"]["percent"], 75);
}

fn drives(folder: &Path) -> Vec<f64> {
    std::fs::read(folder.join("streams/drives/telemetry.f32"))
        .unwrap()
        .as_chunks::<16>()
        .0
        .iter()
        .map(|f| f64::from(f32::from_le_bytes([f[0], f[1], f[2], f[3]])))
        .collect()
}

fn rms(x: &[f64]) -> f64 {
    (x.iter().map(|v| v * v).sum::<f64>() / x.len() as f64).sqrt()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn model_finder_stop_ramps_down_and_abort_zeroes_at_once_while_it_drives() {
    for (verb, outcome) in [
        ("model_finder.stop", "operator_stop"),
        ("model_finder.abort", "aborted"),
    ] {
        let mut b = Bench::configured(&outcome.replace('_', "-"), 0.03, 4.0).await;
        b.started().await;
        b.until("the survey", |s| {
            s["part"] == "opening_survey_1" && s["state"] == "running"
        })
        .await;
        // Past the search for its level.
        b.person.pump(Duration::from_secs(2)).await;
        // Any screen may, whoever holds control.
        let mut other = b.another().await;
        other.ok(verb, json!({})).await;
        let end = b.until("the end", |s| s["state"] == "finished").await;
        assert_eq!(end["end"]["outcome"], outcome, "{end}");
        assert_eq!(
            end["end"]["emergency_stop"],
            outcome == "aborted",
            "{}",
            end["end"]
        );
        assert!(end["end"]["by"].is_string(), "{end}");
        assert_eq!(end["end"]["part"], "opening_survey_1", "{end}");
        assert_ne!(end["end"]["by"], SHELL);
        assert_eq!(end["model"], Value::Null);
        assert!(end["model_problem"].is_string());
        let e = b.person.refused("model_finder.start", json!({})).await;
        assert_eq!(e["reason"], "wrong_state", "{e}");

        record_log(&end).await;
        let d = drives(&folder(&end));
        let last = d.iter().rposition(|x| *x != 0.0).expect("it drove") + 1;
        assert!(last > 4096, "{last}");
        let before = rms(&d[last - 4096..last - 2048]);
        let tail = rms(&d[last - 128..last]);
        if outcome == "aborted" {
            assert!(tail > before / 4.0, "{verb}: a ramp, {tail} of {before}");
        } else {
            assert!(tail < before / 40.0, "{verb}: a step, {tail} of {before}");
        }
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn model_finder_does_not_arm_without_its_record() {
    let mut b = Bench::configured("no-record", 0.03, 1.0).await;
    // A file where the records go.
    std::fs::write(b.dir.join("runs"), "not a folder").unwrap();
    let e = b.person.refused("model_finder.arm", json!({})).await;
    assert_eq!(e["reason"], "record_unwritable", "{e}");
    let s = b.person.ok("model_finder.status", json!({})).await;
    assert_eq!(s["state"], "configured", "{s}");
    std::fs::remove_file(b.dir.join("runs")).unwrap();
    b.started().await;
    // One test at a time, either way.
    let e = b
        .person
        .refused("model_finder.configure", json!({"config": config()}))
        .await;
    assert_eq!(e["reason"], "run_active", "{e}");
    b.person.ok("model_finder.abort", json!({})).await;
    let end = b.until("the end", |s| s["state"] == "finished").await;
    record_log(&end).await;
}

/// The run ended in the safe stop, ramped down, not stepped.
async fn ended_safely(end: &Value) {
    assert_eq!(end["end"]["outcome"], "safe_stop", "{end}");
    assert_eq!(end["end"]["emergency_stop"], false, "{end}");
    record_log(end).await;
    let d = drives(&folder(end));
    let last = d.iter().rposition(|x| *x != 0.0).expect("it drove") + 1;
    let before = rms(&d[last - 4096..last - 2048]);
    let tail = rms(&d[last - 128..last]);
    assert!(tail < before / 40.0, "a step, {tail} of {before}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_finder_run_nobody_controls_ends_in_the_safe_stop() {
    let mut b = Bench::configured_for("dropped", 0.03, 4.0, Duration::from_secs(2)).await;
    b.started().await;
    b.until("the survey", |s| {
        s["part"] == "opening_survey_1" && s["state"] == "running"
    })
    .await;
    let other = b.another().await;
    drop(std::mem::replace(&mut b.person, other));
    let end = b.until("the safe stop", |s| s["state"] == "finished").await;
    ended_safely(&end).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_shutdown_ends_a_model_finder_run_with_its_ramp() {
    let mut b = Bench::configured("shutdown", 0.03, 4.0).await;
    b.started().await;
    b.until("the survey", |s| {
        s["part"] == "opening_survey_1" && s["state"] == "running"
    })
    .await;
    b.person.pump(Duration::from_secs(2)).await;
    let said = b.service.shutdown().await.expect("a run was live");
    assert!(said.contains("safe_stop"), "{said}");
    let end = b.person.ok("model_finder.status", json!({})).await;
    assert_eq!(end["state"], "finished", "{end}");
    ended_safely(&end).await;
}

/// The start of Model Finder does not arm it, and a person answers its holds: a sequence
/// that names it is refused as it is loaded, not when its series, approved, comes to the step.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sequence_with_a_model_finder_step_is_refused_before_anything_is_driven() {
    let mut b = Bench::new("sequence", 0.05, 0.0).await;
    let sequence = json!({"format": "hertzforge-sequence/1", "name": "find the model",
                          "steps": [{"step": "run", "module": "model_finder", "setup": config()}]});
    let e = b
        .person
        .refused("sequence.load", json!({ "sequence": sequence }))
        .await;
    assert_eq!(e["reason"], "bad_sequence", "{e}");
    let problems = e["detail"]["problems"].as_array().unwrap();
    assert_eq!(problems.len(), 1, "{e}");
    assert_eq!(problems[0]["step"], 0, "{e}");
    assert_eq!(problems[0]["reason"], "module_not_carried_out", "{e}");
    let said = problems[0]["message"].as_str().unwrap();
    assert!(said.contains("run Model Finder by itself"), "{said}");
    let e = b.person.refused("sequence.start", json!({})).await;
    assert_eq!(e["reason"], "no_sequence", "{e}");
    let now = b.person.ok("model_finder.status", json!({})).await;
    assert_eq!(now["state"], "none", "{now}");
}
