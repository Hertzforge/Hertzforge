//! Approvals and Gate 2 over real loopback WebSockets, on the simulator
//! (schema/PROTOCOL.md, "Agent Seat", "Approvals"): an agent's request, a person's
//! approval after the setup is ready, the start that uses it, a series, a decline,
//! a question and its answer, what voids an approval, and who may send what.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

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

async fn service() -> (Arc<Service>, SocketAddr, SocketAddr) {
    let opts = options(
        no_driver(),
        4.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    std::fs::create_dir_all(&opts.data_root).unwrap();
    let svc = Service::with_options(opts);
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

/// A short automatic Random test: it runs to its end in a few seconds.
fn short(full_level_s: f64) -> Value {
    sim_config(
        "auto",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        full_level_s,
    )
}

/// A long manual Random test.
fn long() -> Value {
    sim_config(
        "manual",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        600.0,
    )
}

async fn configured(p: &mut Client, config: &Value) {
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    p.ok("random.configure", json!({ "config": config })).await;
}

async fn hand_off(p: &mut Client, level: u8, scope: &str) {
    p.ok(
        "seat.hand_off",
        json!({"to": AGENT, "level": level, "scope": scope, "stop_on": []}),
    )
    .await;
}

/// Wait until `p` sees the agent connected (the hand-off needs it).
async fn connected(p: &mut Client) {
    for _ in 0..100 {
        let r = p
            .call_raw(
                "seat.hand_off",
                json!({"to": AGENT, "level": 0, "scope": "run", "stop_on": []}),
            )
            .await;
        if r.get("error").is_none() {
            p.ok("seat.take_back", json!({})).await;
            return;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    panic!("the agent never connected");
}

/// The data of the first event `topic` `c` has seen, waiting for it.
async fn event(c: &mut Client, topic: &str) -> Value {
    let t = topic.to_owned();
    let i = c
        .wait_for(topic, LONG, move |e| e.topic() == t.as_str())
        .await;
    c.events[i].data().clone()
}

/// Every log entry's text of the run Random keeps now.
async fn log_texts(c: &mut Client) -> Vec<String> {
    let log = c.ok("random.log", json!({"since": 0})).await;
    log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|e| e["text"].as_str().map(str::to_owned))
        .collect()
}

/// A per-run approval end to end: the person configures, the agent asks, the
/// person approves only once the setup is ready, the agent starts, the run ends,
/// the approval is used and a second start is refused.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_per_run_approval_is_used_by_its_one_start() {
    let schema = Schema::load();
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back").await;

    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");

    p.events.clear();
    let r = a
        .ok(
            "seat.request",
            json!({"kind": "run", "module": "random", "note": "the qualification run"}),
        )
        .await;
    schema.assert_valid(&r, Some("seatRequest"));
    assert_eq!(r["state"], "pending");
    assert_eq!(r["agent"], AGENT);
    let id = r["id"].clone();
    let seen = event(&mut p, "seat.request").await;
    schema.assert_valid(&seen, Some("seatRequestEvent"));
    assert_eq!(seen["request"]["id"], id);

    // Gate 2 first.
    let e = p.refused("seat.approve", json!({"id": id})).await;
    assert_eq!(e["reason"], "setup_not_ready", "{e}");
    let ready = p.ok("seat.setup_ready", json!({})).await;
    schema.assert_valid(&ready, Some("seatSetupReady"));
    assert_eq!(ready["by"], "Operator");
    let ok = p
        .ok_off_description("seat.approve", json!({"id": id, "name": "Mallory"}))
        .await;
    schema.assert_valid(&ok, Some("seatApproved"));
    assert_eq!(ok["request"]["state"], "approved");
    assert_eq!(ok["by"], "Operator");
    let s = p.ok("session.state", json!({})).await;
    schema.assert_valid(&s, Some("sessionState"));
    assert_eq!(s["setup_ready"], true);
    assert_eq!(s["requests"][0]["id"], id);

    a.events.clear();
    a.ok("random.start", json!({})).await;
    let used = event(&mut a, "seat.approval_used").await;
    schema.assert_valid(&used, Some("seatApprovalUsed"));
    assert_eq!(used["id"], id);
    assert_eq!(used["left"], 0);
    let texts = log_texts(&mut p).await;
    assert!(
        texts
            .iter()
            .any(|t| t.contains(AGENT) && t.contains(id.as_str().unwrap()) && t.contains("start")),
        "the run's log names the agent's use of {id}: {texts:?}"
    );
    p.wait_state("finished", LONG).await;

    let s = p.ok("session.state", json!({})).await;
    schema.assert_valid(&s, Some("sessionState"));
    assert_eq!(s["requests"], json!([]), "the approval is used: {s}");
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "a second start: {e}");

    // The run's end, for an agent with no access to the station's disk.
    // The record's writer ends the record just after the run: until then the
    // outcome says it is not complete.
    let mut out = Value::Null;
    for _ in 0..200 {
        out = a.ok("run.outcome", json!({"module": "random"})).await;
        schema.assert_valid(&out, Some("runOutcomeResult"));
        if out["complete"] == true {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    assert_eq!(out["complete"], true, "{out}");
    assert_eq!(out["state"], "finished");
    assert!(out["folder"].as_str().is_some_and(|f| !f.is_empty()));
    assert!(out["end"].is_object());
    p.ok("seat.take_back", json!({})).await;
}

/// A series of two runs, each with its own setup: the agent configures each
/// approved setup in turn (protected settings and all, as approved) and starts it;
/// a third start, or a setup nobody approved, is refused.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_runs_its_two_setups_in_order() {
    let schema = Schema::load();
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back").await;

    // Both runs widen the abort band (a protected setting); the second keeps the
    // first's band and changes only its length.
    let mut first = short(1.0);
    first["profile"]["abort_db"] = json!([7, 7]);
    let mut second = short(2.0);
    second["profile"]["abort_db"] = json!([7, 7]);
    let e = a
        .refused("random.configure", json!({"config": second}))
        .await;
    assert_eq!(e["reason"], "protected_setting", "not yet approved: {e}");

    let r = a
        .ok(
            "seat.request",
            json!({"kind": "series", "note": "two levels",
                   "runs": [{"module": "random", "config": first},
                            {"module": "random", "config": second}]}),
        )
        .await;
    schema.assert_valid(&r, Some("seatRequest"));
    assert_eq!(r["runs"].as_array().unwrap().len(), 2);
    // Each run's protected changes are against the run before it.
    assert_eq!(
        r["runs"][0]["checks"]["protected_changes"],
        json!(["profile.abort_db"]),
        "{r}"
    );
    assert!(
        r["runs"][1]["checks"].get("protected_changes").is_none(),
        "the second run keeps the first's band: {r}"
    );
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;

    // Out of order: the second setup is not the next run's.
    let e = a
        .refused("random.configure", json!({"config": second}))
        .await;
    assert_eq!(e["reason"], "protected_setting", "out of order: {e}");

    for (n, config) in [(1, &first), (2, &second)] {
        a.ok("random.configure", json!({ "config": config })).await;
        a.events.clear();
        p.events.clear();
        a.ok("random.start", json!({})).await;
        let used = event(&mut a, "seat.approval_used").await;
        assert_eq!(used["run"], n - 1, "run {n}: {used}");
        assert_eq!(used["left"], 2 - n, "run {n}: {used}");
        p.wait_state("finished", LONG).await;
        // The run's end is seen before the next start.
        for _ in 0..100 {
            let s = p.ok("session.state", json!({})).await;
            if s.get("approval_in_force").is_none_or(Value::is_null) {
                break;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    }
    let s = p.ok("session.state", json!({})).await;
    assert!(
        s.get("requests").is_none_or(|r| r == &json!([])),
        "the series is used: {s}"
    );
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "a third start: {e}");
    p.ok("seat.take_back", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_declined_request_is_gone_and_starts_nothing() {
    let schema = Schema::load();
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &long()).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back").await;
    let r = a
        .ok("seat.request", json!({"kind": "run", "module": "random"}))
        .await;
    p.ok("seat.setup_ready", json!({})).await;
    a.events.clear();
    let d = p
        .ok(
            "seat.decline",
            json!({"id": r["id"], "reason": "the fixture is loose"}),
        )
        .await;
    schema.assert_valid(&d, Some("seatDeclined"));
    let seen = event(&mut a, "seat.declined").await;
    assert_eq!(seen["reason"], "the fixture is loose");
    assert_eq!(seen["by"], "Operator");
    let e = p.refused("seat.approve", json!({"id": r["id"]})).await;
    assert_eq!(e["reason"], "no_such_request", "{e}");
    let s = p.ok("session.state", json!({})).await;
    assert_eq!(s["requests"], json!([]), "{s}");
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    p.ok("seat.take_back", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_person_asks_why_and_the_agent_answers() {
    let schema = Schema::load();
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    let mut o = Client::connect(people).await;
    configured(&mut p, &long()).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back").await;
    let r = a
        .ok("seat.request", json!({"kind": "run", "module": "random"}))
        .await;
    a.events.clear();
    // An observer, not the holder, asks.
    let q = o
        .ok_off_description(
            "seat.why",
            json!({"id": r["id"], "question": "why full level now?", "name": "Reviewer"}),
        )
        .await;
    schema.assert_valid(&q, Some("seatWhy"));
    let seen = event(&mut a, "seat.why").await;
    assert_eq!(seen["question"], "why full level now?");
    // A person is named by the session, never by a name the request carries.
    let observer = seen["by"].as_str().unwrap().to_owned();
    assert!(observer.starts_with("an observer at "), "{seen}");

    let e = p
        .refused("seat.answer", json!({"id": r["id"], "text": "mine"}))
        .await;
    assert_eq!(e["reason"], "agent_only", "{e}");
    let e = a
        .refused("seat.answer", json!({"id": "r99", "text": "nothing"}))
        .await;
    assert_ne!(e["reason"], Value::Null, "an unknown request: {e}");

    p.events.clear();
    let ans = a
        .ok(
            "seat.answer",
            json!({"id": r["id"], "text": "the low level passed"}),
        )
        .await;
    schema.assert_valid(&ans, Some("seatAnswer"));
    let seen = event(&mut p, "seat.answer").await;
    assert_eq!(seen["text"], "the low level passed");
    let s = p.ok("session.state", json!({})).await;
    schema.assert_valid(&s, Some("sessionState"));
    let qs = &s["requests"][0]["questions"][0];
    assert_eq!(qs["by"], observer.as_str());
    assert_eq!(qs["answer"], "the low level passed", "{s}");
    assert_eq!(s["requests"][0]["state"], "pending");
    p.ok("seat.take_back", json!({})).await;
}

/// An approved request, ready for the agent's start.
async fn approved_request(p: &mut Client, a: &mut Client) -> Value {
    let r = a
        .ok("seat.request", json!({"kind": "run", "module": "random"}))
        .await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
    r["id"].clone()
}

/// The first `seat.approval_void` `c` sees, waiting for it.
async fn voided(c: &mut Client) -> Value {
    let i = c
        .wait_for("seat.approval_void", LONG, |e| {
            e.topic() == "seat.approval_void"
        })
        .await;
    let v = c.events[i].data().clone();
    c.events.clear();
    v
}

/// A channel table change voids the approvals and clears Gate 2, and the events
/// say why; so do another setup and a change of a run's inputs without a configure.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_channel_change_voids_the_approvals_and_clears_gate_2() {
    let schema = Schema::load();
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &long()).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back").await;

    // The table: a row's description, the agent's own change, changes the table.
    let id = approved_request(&mut p, &mut a).await;
    a.events.clear();
    let table = a.ok("channels.get", json!({})).await;
    let mut rows = table["channels"].as_array().unwrap().clone();
    rows[0]["description"] = json!("the top of the fixture");
    a.ok(
        "channels.set",
        json!({"revision": table["revision"], "channels": rows}),
    )
    .await;
    let i = a
        .wait_for("Gate 2 cleared", LONG, |e| {
            e.topic() == "seat.setup_ready" && e.data()["ready"] == false
        })
        .await;
    let cleared = a.events[i].data().clone();
    schema.assert_valid(&cleared, Some("seatSetupReady"));
    assert_eq!(cleared["reason"], "the channel table changed");
    let void = voided(&mut a).await;
    schema.assert_valid(&void, Some("seatApprovalVoid"));
    assert_eq!(void["ids"], json!([id]));
    assert_eq!(void["reason"], "the channel table changed");
    let s = p.ok("session.state", json!({})).await;
    assert!(s.get("setup_ready").is_none_or(|r| r == false), "{s}");
    assert!(s.get("requests").is_none_or(|r| r == &json!([])), "{s}");
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");

    // Another setup than the approved one.
    let id = approved_request(&mut p, &mut a).await;
    let mut other = long();
    other["schedule"]["full_level_s"] = json!(300.0);
    a.ok("random.configure", json!({ "config": other })).await;
    let void = voided(&mut a).await;
    assert_eq!(void["ids"], json!([id]));
    assert_eq!(void["reason"], "the setup changed (random.configure)");
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");

    // A run's inputs changed without a configure: a reference imported.
    let id = approved_request(&mut p, &mut a).await;
    let mut text = String::from("time_s,accel_g\n");
    for i in 0..2048 {
        let k = ((i + 16) % 64) as f64;
        let v = 0.25 * (1.0 - (k - 32.0).abs() / 16.0);
        text.push_str(&format!("{},{v}\n", i as f64 / 12_800.0));
    }
    a.ok("twr.reference.import", json!({ "text": text })).await;
    let void = voided(&mut a).await;
    assert_eq!(void["ids"], json!([id]));
    assert_eq!(
        void["reason"],
        "the run's inputs changed (twr.reference.import)"
    );
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    p.ok("seat.take_back", json!({})).await;
}

/// Approvals belong to the hand-off they were asked for under: a take-back voids
/// them, and the next hand-off starts with none.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_take_back_voids_the_hand_offs_approvals() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &long()).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back").await;
    let id = approved_request(&mut p, &mut a).await;
    p.events.clear();
    p.ok("seat.take_back", json!({})).await;
    let void = voided(&mut p).await;
    assert_eq!(void["ids"], json!([id]));
    assert_eq!(void["reason"], "the agent's hand-off ended");
    assert_eq!(void["by"], "Operator (controller)");
    hand_off(&mut p, 3, "until_taken_back").await;
    let s = p.ok("session.state", json!({})).await;
    assert!(s.get("requests").is_none_or(|r| r == &json!([])), "{s}");
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "the old approval is gone: {e}");
    p.ok("seat.take_back", json!({})).await;
}

/// An agent asks; only a person decides.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_cannot_approve_its_own_request() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &long()).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back").await;
    let r = a
        .ok("seat.request", json!({"kind": "run", "module": "random"}))
        .await;
    for (method, params) in [
        ("seat.setup_ready", json!({})),
        ("seat.approve", json!({"id": r["id"]})),
        ("seat.decline", json!({"id": r["id"], "reason": "no"})),
        ("seat.why", json!({"id": r["id"], "question": "why?"})),
    ] {
        let e = a.refused(method, params).await;
        assert_eq!(e["reason"], "person_only", "{method}: {e}");
    }
    let s = p.ok("session.state", json!({})).await;
    assert!(s.get("setup_ready").is_none_or(|r| r == false), "{s}");
    assert_eq!(s["requests"][0]["state"], "pending", "{s}");
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    // A person does not ask on an agent's behalf.
    let e = p
        .refused("seat.request", json!({"kind": "run", "module": "random"}))
        .await;
    assert_eq!(e["reason"], "agent_only", "{e}");
    p.ok("seat.take_back", json!({})).await;
}

/// A request and a start at each level, and with no seat at all.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_request_and_a_start_are_refused_below_level_3() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &long()).await;
    connected(&mut p).await;
    let ask = json!({"kind": "run", "module": "random"});

    let e = a.refused("seat.request", ask.clone()).await;
    assert_eq!(e["reason"], "not_controller", "no seat: {e}");
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_controller", "no seat: {e}");

    for level in 0..3u8 {
        hand_off(&mut p, level, "until_taken_back").await;
        let e = a.refused("seat.request", ask.clone()).await;
        assert_eq!(e["reason"], "level_too_low", "level {level}: {e}");
        let e = a.refused("random.start", json!({})).await;
        assert_eq!(e["reason"], "level_too_low", "level {level}: {e}");
        p.ok("seat.take_back", json!({})).await;
    }

    hand_off(&mut p, 3, "until_taken_back").await;
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "level 3 without approval: {e}");
    a.ok("seat.request", ask).await;
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "requested, not approved: {e}");
    p.ok("seat.take_back", json!({})).await;
}

/// Read until the responses to every request in `ids` have come, in `ids`' order.
async fn answers(c: &mut Client, ids: &[i64]) -> Vec<Value> {
    let mut got: Vec<Option<Value>> = vec![None; ids.len()];
    let deadline = std::time::Instant::now() + LONG;
    while got.iter().any(Option::is_none) {
        let left = deadline.saturating_duration_since(std::time::Instant::now());
        assert!(!left.is_zero(), "no answer to {ids:?}");
        if let Some(m) = c.read(left).await {
            if m["type"] == "response" {
                if let Some(at) = ids.iter().position(|i| m["id"] == *i) {
                    got[at] = Some(m);
                }
            }
        }
    }
    got.into_iter().map(Option::unwrap).collect()
}

/// A configure and a start sent back to back, without waiting: the start is
/// checked against the setup the module will run, so it never runs a setup the
/// person did not approve on another setup's approval.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_start_racing_a_configure_never_runs_an_unapproved_setup() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &long()).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back").await;
    let approved = long();
    let mut other = long();
    other["schedule"]["full_level_s"] = json!(300.0);
    let mut started = 0;
    for n in 0..40 {
        let r = a
            .ok(
                "seat.request",
                json!({"kind": "run", "module": "random", "config": approved}),
            )
            .await;
        p.ok("seat.setup_ready", json!({})).await;
        p.ok("seat.approve", json!({"id": r["id"]})).await;
        a.ok("random.configure", json!({ "config": approved }))
            .await;
        let c = a.send("random.configure", json!({ "config": other })).await;
        let s = a.send("random.start", json!({})).await;
        let got = answers(&mut a, &[c, s]).await;
        let (configure, start) = (&got[0], &got[1]);
        if start.get("error").is_none() {
            started += 1;
            assert!(
                configure.get("error").is_some(),
                "iteration {n}: the start ran on the setup configured after the approval \
                 ({configure}, {start})"
            );
            a.ok("random.abort", json!({})).await;
            a.wait_phase("idle", LONG).await;
        } else {
            assert_eq!(start["error"]["reason"], "not_approved", "{start}");
        }
        // The seat (and its level) comes back as it was for the next round.
        let st = p.ok("session.state", json!({})).await;
        assert_eq!(st["holder_kind"], "agent", "iteration {n}: {st}");
    }
    eprintln!("{started} of 40 starts won the race and ran the approved setup");
}
