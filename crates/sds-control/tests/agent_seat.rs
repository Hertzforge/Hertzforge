//! The agent seat over real loopback WebSockets, on the simulator (schema/PROTOCOL.md,
//! "Agent Seat"): a person hands the seat to an agent client at a level, the agent
//! is held to its level, every forbidden command is refused at every level and
//! logged, and a person takes the seat back with the run still going.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.
//! The agent connections arrive through `server::serve_as_agent`, the loopback seam
//! the station's agent listener shares; no certificate is involved.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::seat::Level;
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;
use support::schema::Schema;
use support::{options, serve, sim_config, Client};
use tokio::net::TcpListener;

const LONG: Duration = Duration::from_secs(60);
const AGENT: &str = "Bench agent";

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

/// A service with the site ceiling at Run, a person's listener and an agent
/// client's, and the orphan timeout `timeout`.
async fn service(timeout: Duration) -> (Arc<Service>, SocketAddr, SocketAddr) {
    let svc = Service::with_options(options(no_driver(), 4.0, timeout, Duration::from_secs(5)));
    svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
    let people = serve(svc.clone()).await;
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let agents = listener.local_addr().unwrap();
    tokio::spawn(server::serve_as_agent(
        listener,
        svc.clone(),
        AgentClient::for_tests(AGENT, Level::Run),
    ));
    (svc, people, agents)
}

/// A long manual Random test the person configures.
fn manual() -> Value {
    sim_config(
        "manual",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        600.0,
    )
}

/// The person claims, selects the simulator and configures `config`.
async fn configured(p: &mut Client, config: &Value) {
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    p.ok("random.configure", json!({ "config": config })).await;
}

/// The agent asks for a run of `module`, the person marks the setup ready and approves.
async fn approved(p: &mut Client, a: &mut Client, module: &str) {
    let r = a
        .ok("seat.request", json!({"kind": "run", "module": module}))
        .await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
}

async fn hand_off(p: &mut Client, level: u8, scope: &str, stop_on: Value) -> Value {
    p.ok(
        "seat.hand_off",
        json!({"to": AGENT, "level": level, "scope": scope, "stop_on": stop_on}),
    )
    .await
}

/// The refusal's reason, the `seat.refused` event the person received for it, and
/// (with a live run) the run-log note: each must name the method and the reason.
async fn refused_and_logged(
    a: &mut Client,
    p: &mut Client,
    method: &str,
    params: Value,
    reason: &str,
    live: bool,
) -> Value {
    let text = format!("{AGENT} (agent) was refused {method} ({reason})");
    let notes = |log: &Value| {
        log["entries"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|en| en["text"] == text.as_str())
            .count()
    };
    let before = if live {
        notes(&p.ok("random.log", json!({"since": 0})).await)
    } else {
        0
    };
    // Only this refusal's event counts, not an earlier level's.
    p.events.clear();
    let e = a.refused(method, params).await;
    assert_eq!(e["reason"], reason, "{method}: {e}");
    p.wait_for(&format!("seat.refused {method} {reason}"), LONG, |ev| {
        ev.topic() == "seat.refused"
            && ev.data()["method"] == method
            && ev.data()["reason"] == reason
            && ev.data()["by"] == format!("{AGENT} (agent)")
    })
    .await;
    if live {
        let log = p.ok("random.log", json!({"since": 0})).await;
        assert_eq!(
            notes(&log),
            before + 1,
            "{method} {reason} is not in the run log: {log}"
        );
    }
    e
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn at_every_level_each_forbidden_command_is_refused_with_its_reason_and_logged() {
    let (_svc, people, agents) = service(Duration::from_secs(30)).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    let config = manual();
    configured(&mut p, &config).await;
    p.ok("random.start", json!({})).await;
    p.wait_phase("engaged", LONG).await;

    let table = p.ok("channels.get", json!({})).await;
    let mut rows = table["channels"].as_array().unwrap().clone();
    rows[0]["abort"]["accel_g"] = json!(50);
    let set_aborts = json!({"revision": table["revision"], "channels": rows});

    let with = |path: &[&str], v: Value| {
        let mut c = config.clone();
        let mut at = &mut c;
        for k in &path[..path.len() - 1] {
            at = &mut at[*k];
        }
        at[path[path.len() - 1]] = v;
        json!({ "config": c })
    };

    for level in 0..=3u8 {
        hand_off(&mut p, level, "until_taken_back", json!([])).await;
        let s = a.ok("session.state", json!({})).await;
        assert_eq!(s["role"], "controller", "level {level}: {s}");
        assert_eq!(s["holder_kind"], "agent");
        assert_eq!(s["level"], level);

        // Abort limits: the profile's abort band, a channel's abort limit.
        let e = refused_and_logged(
            &mut a,
            &mut p,
            "random.configure",
            with(&["profile", "abort_db"], json!([9, 9])),
            "protected_setting",
            true,
        )
        .await;
        assert_eq!(e["detail"]["fields"], json!(["profile.abort_db"]));
        let e = refused_and_logged(
            &mut a,
            &mut p,
            "channels.set",
            set_aborts.clone(),
            "protected_setting",
            true,
        )
        .await;
        assert_eq!(e["detail"]["fields"], json!(["channels[0].abort"]));
        // A drive ceiling.
        let e = refused_and_logged(
            &mut a,
            &mut p,
            "random.configure",
            with(&["control", "drive_ceiling_vrms"], json!(40)),
            "protected_setting",
            true,
        )
        .await;
        assert_eq!(e["detail"]["fields"], json!(["control.drive_ceiling_vrms"]));
        // Clipping.
        refused_and_logged(
            &mut a,
            &mut p,
            "random.configure",
            with(&["control", "max_sigma"], Value::Null),
            "protected_setting",
            true,
        )
        .await;
        // The protections that stop a run: the envelope abort and the review hold.
        refused_and_logged(
            &mut a,
            &mut p,
            "random.configure",
            with(&["control", "max_lines_out"], json!(400)),
            "protected_setting",
            true,
        )
        .await;
        refused_and_logged(
            &mut a,
            &mut p,
            "random.configure",
            with(&["control", "review_after_sysid"], json!(true)),
            "protected_setting",
            true,
        )
        .await;
        // Overriding or widening at a review hold.
        refused_and_logged(
            &mut a,
            &mut p,
            "mimo_random.override",
            json!({"ack": "go on", "reason": "gate_failed"}),
            "person_only",
            true,
        )
        .await;
        refused_and_logged(
            &mut a,
            &mut p,
            "mimo_random.exclude",
            json!({"ack": "go on", "controls": [0]}),
            "person_only",
            true,
        )
        .await;
        // A station calibration's acknowledgment that the drive outputs are
        // disconnected from the amplifier, and its acceptance of corrections.
        refused_and_logged(
            &mut a,
            &mut p,
            "calibrate.acknowledge",
            json!({"statements": [
                "Calibration is about to start.",
                "The drive outputs are disconnected from the amplifier."
            ]}),
            "person_only",
            true,
        )
        .await;
        refused_and_logged(
            &mut a,
            &mut p,
            "calibrate.review",
            json!({"accept": true}),
            "person_only",
            true,
        )
        .await;
        // A sensor calibration's acknowledgment, and its acceptance of the
        // sensitivity found.
        refused_and_logged(
            &mut a,
            &mut p,
            "calibrate.sensor.acknowledge",
            json!({"statements": ["the statements as the state shows them"]}),
            "person_only",
            true,
        )
        .await;
        refused_and_logged(
            &mut a,
            &mut p,
            "calibrate.sensor.review",
            json!({"accept": true}),
            "person_only",
            true,
        )
        .await;
        // Nor may it put the sensitivity on the channel table's rows.
        refused_and_logged(
            &mut a,
            &mut p,
            "calibrate.sensor.review",
            json!({"accept": true, "apply_to_table": true}),
            "person_only",
            true,
        )
        .await;
        refused_and_logged(
            &mut a,
            &mut p,
            "mimo_sine.proceed",
            json!({"acknowledge": "the warnings are fine"}),
            "hold_change",
            true,
        )
        .await;
        refused_and_logged(
            &mut a,
            &mut p,
            "mimo_random.iterate_prediction",
            json!({"law": {"id": "other"}}),
            "hold_change",
            true,
        )
        .await;
        // Taking the seat from a person: the person takes it back, and the agent's
        // claim is refused.
        let back = p.ok("seat.take_back", json!({})).await;
        assert_eq!(back["role"], "controller");
        refused_and_logged(
            &mut a,
            &mut p,
            "session.claim",
            json!({}),
            "agent_cannot_claim",
            true,
        )
        .await;
        // A person's verbs.
        refused_and_logged(
            &mut a,
            &mut p,
            "seat.hand_off",
            json!({"to": AGENT, "level": 3, "scope": "run"}),
            "person_only",
            true,
        )
        .await;
    }
    let s = p.ok("random.state", json!({})).await;
    assert_eq!(
        s["state"], "running",
        "every refusal left the run alone: {s}"
    );
    p.ok("random.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn each_level_opens_its_classes_and_an_agent_may_always_stop() {
    let (_svc, people, agents) = service(Duration::from_secs(30)).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    let config = manual();
    configured(&mut p, &config).await;
    let same = json!({ "config": config });
    let mut dry = same.clone();
    dry["dry_run"] = json!(true);

    // Without the seat an agent only reads.
    a.ok("random.state", json!({})).await;
    assert_eq!(
        a.refused("random.configure", dry.clone()).await["reason"],
        "not_controller"
    );

    hand_off(&mut p, 0, "until_taken_back", json!([])).await;
    assert_eq!(
        a.refused("random.configure", dry.clone()).await["reason"],
        "level_too_low"
    );
    p.ok("seat.take_back", json!({})).await;

    hand_off(&mut p, 1, "until_taken_back", json!([])).await;
    a.ok("random.configure", dry.clone()).await;
    let e = a.refused("random.configure", same.clone()).await;
    assert_eq!(e["reason"], "level_too_low");
    assert_eq!(e["detail"]["needs"], 2);
    p.ok("seat.take_back", json!({})).await;

    hand_off(&mut p, 2, "until_taken_back", json!([])).await;
    a.ok("random.configure", same.clone()).await;
    assert_eq!(
        a.refused("random.start", json!({})).await["reason"],
        "level_too_low"
    );
    p.ok("seat.take_back", json!({})).await;

    hand_off(&mut p, 3, "until_taken_back", json!([])).await;
    approved(&mut p, &mut a, "random").await;
    a.ok("random.start", json!({})).await;
    a.wait_phase("engaged", LONG).await;
    p.ok("seat.take_back", json!({})).await;

    // Level 0 still stops and aborts.
    hand_off(&mut p, 0, "until_taken_back", json!([])).await;
    assert_eq!(
        a.refused("random.level", json!({"delta_db": 1})).await["reason"],
        "level_too_low"
    );
    let r = a.ok("random.abort", json!({})).await;
    assert_eq!(r["phase"], "aborted");
    let log = p.ok("random.log", json!({"since": 0})).await;
    let by = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .any(|e| e["text"] == format!("abort requested by {AGENT} (agent)").as_str());
    assert!(by, "the abort names the agent: {log}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_take_back_needs_no_consent_and_the_run_goes_on_under_the_person() {
    let schema = Schema::load();
    let (_svc, people, agents) = service(Duration::from_secs(30)).await;
    let mut p = Client::connect(people).await;
    let mut other = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual()).await;

    // The site ceiling and the hand-off's terms are checked.
    let e = p
        .refused(
            "seat.hand_off",
            json!({"to": "Nobody", "level": 1, "scope": "run"}),
        )
        .await;
    assert_eq!(e["reason"], "agent_not_connected");
    let e = p
        .refused(
            "seat.hand_off",
            json!({"to": AGENT, "level": 4, "scope": "run"}),
        )
        .await;
    assert!(e["message"].as_str().unwrap().contains("level"), "{e}");
    let e = other
        .refused(
            "seat.hand_off",
            json!({"to": AGENT, "level": 3, "scope": "run"}),
        )
        .await;
    assert_eq!(e["reason"], "not_controller", "only the holder hands off");

    let s = hand_off(&mut p, 3, "until_taken_back", json!(["hold"])).await;
    schema.assert_valid(&s, Some("sessionState"));
    assert_eq!(s["role"], "observer");
    assert_eq!(s["handed_by"], "Operator");
    assert_eq!(s["scope"], "until_taken_back");
    let changed = p
        .wait_for("session.changed with the agent", LONG, |e| {
            e.topic() == "session.changed" && e.data()["holder_kind"] == "agent"
        })
        .await;
    schema.assert_valid(p.events[changed].data(), Some("sessionChanged"));

    approved(&mut p, &mut a, "random").await;

    a.ok("random.start", json!({})).await;
    a.wait_phase("engaged", LONG).await;
    // Another person, not the one who handed off, takes it back.
    let back = other
        .ok("seat.take_back", json!({"name": "Second operator"}))
        .await;
    assert_eq!(back["role"], "controller");
    let s = other.ok("session.state", json!({})).await;
    schema.assert_valid(&s, Some("sessionState"));
    assert!(
        s.get("holder_kind").is_none(),
        "a person's seat is as before: {s}"
    );
    assert_eq!(s["controller"]["name"], "Second operator");
    let st = other.ok("random.state", json!({})).await;
    assert_eq!(
        st["state"], "running",
        "the run goes on under the person: {st}"
    );
    assert_eq!(
        a.refused("random.level", json!({"delta_db": 1})).await["reason"],
        "not_controller"
    );
    let r = other.ok("random.level", json!({"delta_db": 1})).await;
    assert!(r["level_db"].is_number());
    let log = other.ok("random.log", json!({"since": 0})).await;
    assert!(
        log["entries"].as_array().unwrap().iter().any(|e| e["text"]
            .as_str()
            .is_some_and(|t| t.contains(&format!("took the seat back from {AGENT} (agent)")))),
        "the take-back is in the run log: {log}"
    );
    // A person's claim while the agent holds is a take-back too.
    other
        .ok(
            "seat.hand_off",
            json!({"to": AGENT, "level": 3, "scope": "series"}),
        )
        .await;
    let c = p.ok("session.claim", json!({"name": "Operator"})).await;
    assert_eq!(c["role"], "controller");
    assert_eq!(
        p.ok("session.state", json!({})).await["controller"]["name"],
        "Operator"
    );
    p.ok("random.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_never_claims_resumes_its_own_lease_and_an_orphaned_seat_goes_back() {
    let (_svc, people, agents) = service(Duration::from_secs(2)).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    assert_eq!(
        a.refused("session.claim", json!({})).await["reason"],
        "agent_cannot_claim"
    );
    configured(&mut p, &manual()).await;
    assert_eq!(
        a.refused("session.claim", json!({})).await["reason"],
        "agent_cannot_claim"
    );
    hand_off(&mut p, 3, "until_taken_back", json!([])).await;
    let lease = a.ok("session.claim", json!({})).await["lease"].clone();
    approved(&mut p, &mut a, "random").await;
    a.ok("random.start", json!({})).await;
    a.wait_phase("engaged", LONG).await;

    // Dropped without a goodbye, the agent resumes its own seat with its lease once
    // the service has seen the old connection go. Until then that connection holds
    // the seat and a resume is refused (as it was in CI when the claim beat the drop).
    let mut back = Client::connect(agents).await;
    let e = back
        .refused("session.claim", json!({"lease": lease.clone()}))
        .await;
    assert_eq!(e["reason"], "agent_cannot_claim", "{e}");
    assert_eq!(e["detail"]["holder"], AGENT, "{e}");
    p.events.clear();
    drop(a);
    p.wait_for("the agent's connection gone", LONG, |e| {
        e.topic() == "session.changed" && e.data()["controller"]["present"] == false
    })
    .await;
    let mut a = back;
    let r = a.ok("session.claim", json!({"lease": lease})).await;
    assert_eq!(r["resumed"], true);
    assert_eq!(
        a.ok("session.state", json!({})).await["holder_kind"],
        "agent"
    );

    // Dropped again and not back in time: the seat returns to the person, and the
    // run goes on.
    p.events.clear();
    drop(a);
    p.wait_for("the seat back with the person", LONG, |e| {
        e.topic() == "session.changed"
            && e.data()["role"] == "controller"
            && e.data().get("holder_kind").is_none()
    })
    .await;
    let st = p.ok("random.state", json!({})).await;
    assert_eq!(
        st["state"], "running",
        "no safe stop: the person holds the seat: {st}"
    );
    p.ok("random.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_scope_ends_with_its_run_and_a_hold_suspends_the_agents_run_verbs() {
    let (_svc, people, agents) = service(Duration::from_secs(30)).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;

    // A run scope: the seat comes back when the run ends.
    let short = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0);
    configured(&mut p, &short).await;
    hand_off(&mut p, 3, "run", json!([])).await;
    p.events.clear();
    approved(&mut p, &mut a, "random").await;
    a.ok("random.start", json!({})).await;
    p.wait_state("finished", LONG).await;
    p.wait_for("the seat back after the run", LONG, |e| {
        e.topic() == "session.changed"
            && e.data()["role"] == "controller"
            && e.data().get("holder_kind").is_none()
    })
    .await;

    // A review hold with the stop condition `hold`.
    let mut held = manual();
    held["control"]["review_after_sysid"] = json!(true);
    p.ok("random.configure", json!({ "config": held })).await;
    hand_off(&mut p, 3, "until_taken_back", json!(["hold"])).await;
    approved(&mut p, &mut a, "random").await;
    a.ok("random.start", json!({})).await;
    a.wait_state("review", LONG).await;
    let i = p
        .wait_for("seat.attention", LONG, |e| e.topic() == "seat.attention")
        .await;
    assert_eq!(p.events[i].data()["condition"], "hold");
    let s = a.ok("session.state", json!({})).await;
    assert_eq!(s["suspended"], "hold");
    let e = a.refused("random.proceed", json!({})).await;
    assert_eq!(e["reason"], "stop_condition");
    let st = p.ok("random.state", json!({})).await;
    assert_eq!(st["state"], "review", "the run stays at its hold: {st}");
    // Stopping stays open.
    let r = a.ok("random.abort", json!({})).await;
    assert_eq!(r["phase"], "aborted");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_level_shown_is_the_one_the_agent_is_held_to_after_the_site_lowers_its_ceiling() {
    let schema = Schema::load();
    let (svc, people, agents) = service(Duration::from_secs(30)).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual()).await;
    let handed = hand_off(&mut p, 3, "until_taken_back", json!([])).await;
    assert_eq!(
        (&handed["level"], &handed["handed_level"]),
        (&json!(3), &json!(3)),
        "{handed}"
    );

    svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Plan)));
    for c in [&mut p, &mut a] {
        let s = c.ok("session.state", json!({})).await;
        schema.assert_valid(&s, Some("sessionState"));
        assert_eq!(
            (&s["level"], &s["handed_level"]),
            (&json!(1), &json!(3)),
            "{s}"
        );
    }
    // The agent's call is held to the level shown.
    let e = a.call_raw("random.start", json!({})).await;
    assert_eq!(e["error"]["reason"], "level_too_low", "{e}");

    // A session.changed (the agent drops) shows the same.
    p.events.clear();
    drop(a);
    let i = p
        .wait_for("the agent's seat kept", LONG, |e| {
            e.topic() == "session.changed" && e.data()["controller"]["present"] == false
        })
        .await;
    let d = p.events[i].data().clone();
    schema.assert_valid(&d, Some("sessionChanged"));
    assert_eq!(
        (&d["level"], &d["handed_level"]),
        (&json!(1), &json!(3)),
        "{d}"
    );
}
