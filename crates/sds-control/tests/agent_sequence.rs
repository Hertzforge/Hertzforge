//! Sequences and agent notes over real loopback WebSockets, on the simulator
//! (schema/PROTOCOL.md, "Sequences", "Agent Notes"): a sequence of a person step
//! and two runs under one series approval, an edit that voids it, a warning and a
//! review hold that stop the series, steps that need a provider, a run scope's
//! closing note in its folder, and an agent's own notes.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::seat::Level;
use sds_control::sequence::{Answer, ConfirmProvider, InstrumentProvider, Providers, Verdict};
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{options, serve, sim_config, Client};
use tokio::net::TcpListener;

const LONG: Duration = Duration::from_secs(60);
const AGENT: &str = "Bench agent";
/// The agent as run logs and replies name it.
const AGENT_AS: &str = "Bench agent (agent)";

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

/// A manual Random test: long, or with no time at full level its checks warn.
fn manual(full_level_s: f64) -> Value {
    sim_config(
        "manual",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        full_level_s,
    )
}

async fn configured(p: &mut Client, config: &Value) {
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    p.ok("random.configure", json!({ "config": config })).await;
}

async fn hand_off(p: &mut Client, scope: &str, stop_on: Value) {
    p.ok(
        "seat.hand_off",
        json!({"to": AGENT, "level": 3, "scope": scope, "stop_on": stop_on}),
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

fn run_step(setup: &Value) -> Value {
    json!({"step": "run", "module": "random", "setup": setup})
}

fn sequence(name: &str, steps: Value) -> Value {
    let s = json!({"format": "hertzforge-sequence/1", "name": name, "steps": steps});
    Schema::load().assert_valid(&s, Some("sequenceFile"));
    s
}

/// The agent loads `seq`, asks for its series, and the person approves it.
async fn approved_sequence(p: &mut Client, a: &mut Client, seq: &Value) -> (Value, Value) {
    let loaded = a.ok("sequence.load", json!({ "sequence": seq })).await;
    assert_eq!(loaded["valid"], true, "{loaded}");
    let r = a
        .ok("seat.request", json!({"kind": "series", "sequence": true}))
        .await;
    assert_eq!(r["sequence"]["digest"], loaded["digest"], "{r}");
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
    (loaded, r)
}

/// Poll `sequence.status` until `done` holds of it.
async fn status_until(c: &mut Client, done: impl Fn(&Value) -> bool) -> Value {
    let until = Instant::now() + LONG;
    loop {
        let s = c.ok("sequence.status", json!({})).await;
        if done(&s) {
            return s;
        }
        assert!(Instant::now() < until, "the series never got there: {s}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

fn ended(s: &Value) -> bool {
    matches!(s["state"].as_str(), Some("completed" | "stopped"))
}

/// The last closed run's folder, once its record is complete.
async fn last_folder(a: &mut Client) -> PathBuf {
    let until = Instant::now() + LONG;
    loop {
        let out = a.ok("run.outcome", json!({"module": "random"})).await;
        if out["complete"] == true {
            return PathBuf::from(out["folder"].as_str().unwrap());
        }
        assert!(Instant::now() < until, "the record never closed: {out}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

fn folder_log(folder: &Path) -> Vec<Value> {
    std::fs::read_to_string(folder.join("log.jsonl"))
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

/// Every run folder beside `folder` (and itself) whose log has an entry of the
/// sequence `name`, oldest first.
fn sequence_folders(folder: &Path, name: &str) -> Vec<Vec<Value>> {
    let mut found: Vec<(f64, Vec<Value>)> = Vec::new();
    let mut stack = vec![folder.parent().unwrap().to_path_buf()];
    while let Some(d) = stack.pop() {
        for e in std::fs::read_dir(&d).unwrap().flatten() {
            let path = e.path();
            if path.is_dir() {
                stack.push(path);
            } else if path.file_name().is_some_and(|f| f == "log.jsonl") {
                let log = folder_log(path.parent().unwrap());
                if log.iter().any(|e| e["data"]["sequence"] == name) {
                    let first = log[0]["at_unix"].as_f64().unwrap_or(0.0);
                    found.push((first, log));
                }
            }
        }
    }
    found.sort_by(|a, b| a.0.total_cmp(&b.0));
    found.into_iter().map(|f| f.1).collect()
}

/// The acceptance case: a person step and two runs complete under one series
/// approval; the person step waits for a person's Setup-is-ready, and every step
/// and outcome is in a run's log, naming its sender.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_person_step_and_two_runs_complete_under_one_series_approval() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let seq = sequence(
        "two lengths",
        json!([{"step": "person", "say": "Check the fixture bolts"},
               run_step(&short(1.0)), run_step(&short(2.0))]),
    );
    let (loaded, r) = approved_sequence(&mut p, &mut a, &seq).await;
    assert_eq!(r["runs"].as_array().unwrap().len(), 2, "{r}");
    assert_eq!(loaded["steps"].as_array().unwrap().len(), 3);

    p.events.clear();
    let started = a.ok("sequence.start", json!({})).await;
    assert_eq!(started["started_by"], AGENT_AS, "{started}");
    let waiting = status_until(&mut a, |s| s["state"] == "waiting_for_person").await;
    assert_eq!(waiting["step"], 0, "{waiting}");
    let cleared = p
        .wait_for("seat.setup_ready", LONG, |e| {
            e.topic() == "seat.setup_ready" && e.data()["ready"] == false
        })
        .await;
    let why = p.events[cleared].data()["reason"]
        .as_str()
        .unwrap()
        .to_owned();
    assert!(why.contains("Check the fixture bolts"), "{why}");
    // Nothing starts while it waits.
    tokio::time::sleep(Duration::from_millis(500)).await;
    let st = a.ok("sequence.status", json!({})).await;
    assert_eq!(st["state"], "waiting_for_person", "{st}");
    let rs = p.ok("random.state", json!({})).await;
    assert_ne!(rs["state"], "running", "{rs}");
    // Only a person says the setup is ready.
    let e = a.refused("seat.setup_ready", json!({})).await;
    assert!(e["reason"].is_string(), "{e}");
    p.ok("seat.setup_ready", json!({})).await;

    let done = status_until(&mut a, ended).await;
    assert_eq!(done["state"], "completed", "{done}");
    let states: Vec<&str> = done["steps"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["state"].as_str().unwrap())
        .collect();
    assert_eq!(states, ["done", "done", "done"], "{done}");
    let s = p.ok("session.state", json!({})).await;
    assert!(
        s.get("requests").is_none_or(|r| r == &json!([])),
        "the one series approval is used: {s}"
    );
    let e = a.refused("sequence.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "a second series: {e}");

    let folder = last_folder(&mut a).await;
    let logs = sequence_folders(&folder, "two lengths");
    assert_eq!(logs.len(), 2, "both runs' folders have the series' entries");
    let said = |log: &[Value], words: &str| -> Option<Value> {
        log.iter()
            .find(|e| {
                e["data"]["action"] == "sequence" && e["text"].as_str().unwrap().contains(words)
            })
            .cloned()
    };
    let ready = said(&logs[0], "said the setup is ready").expect("the person's ready is logged");
    assert_eq!(ready["data"]["by"], "Operator", "{ready}");
    let began = said(&logs[0], "random started").expect("the first start is logged");
    assert_eq!(began["data"]["by"], AGENT_AS, "{began}");
    assert!(said(&logs[1], "step 2 of 3 ended: the run completed").is_some());
    for log in &logs {
        let last = log.last().unwrap();
        assert_eq!(last["data"]["action"], "sequence_step_end", "{last}");
        assert_eq!(last["data"]["by"], AGENT_AS, "{last}");
    }
    p.ok("seat.take_back", json!({})).await;
}

/// Any edit of the sequence voids the approval bound to its digest.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_edit_of_the_sequence_voids_its_approval() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let seq = sequence("one run", json!([run_step(&short(1.0))]));
    let (loaded, r) = approved_sequence(&mut p, &mut a, &seq).await;

    let mut edited = seq.clone();
    edited["steps"][0]["setup"]["schedule"]["full_level_s"] = json!(1.5);
    p.events.clear();
    let again = a.ok("sequence.load", json!({ "sequence": edited })).await;
    assert_ne!(again["digest"], loaded["digest"]);
    assert_eq!(again["voided"], json!([r["id"]]), "{again}");
    let i = p
        .wait_for("seat.approval_void", LONG, |e| {
            e.topic() == "seat.approval_void"
        })
        .await;
    assert!(p.events[i]
        .data()
        .to_string()
        .contains(r["id"].as_str().unwrap()));
    let e = a.refused("sequence.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    // Loading the approved one back does not bring its approval back.
    a.ok("sequence.load", json!({ "sequence": seq })).await;
    let e = a.refused("sequence.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    let rs = p.ok("random.state", json!({})).await;
    assert_ne!(rs["state"], "running");
    p.ok("seat.take_back", json!({})).await;
}

/// A run whose pre-run checks warn stops the series before it starts.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_warning_stops_the_series() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let seq = sequence(
        "then a warning",
        json!([
            run_step(&short(1.0)),
            run_step(&manual(0.0)),
            run_step(&short(1.0))
        ]),
    );
    approved_sequence(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let done = status_until(&mut a, ended).await;
    assert_eq!(done["state"], "stopped", "{done}");
    assert_eq!(done["steps"][0]["state"], "done", "{done}");
    assert_eq!(done["steps"][1]["state"], "failed", "{done}");
    assert_eq!(done["steps"][2]["state"], "pending", "{done}");
    let why = done["stop_reason"].as_str().unwrap_or_default();
    assert!(why.contains("warn"), "{done}");
    let rs = p.ok("random.state", json!({})).await;
    assert_ne!(rs["state"], "running", "{rs}");
    p.ok("seat.take_back", json!({})).await;
}

/// The hand-off's `hold` stop condition: the series stops at the review hold and
/// leaves the run there for a person.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_review_hold_under_the_hold_stop_condition_stops_the_series() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!(["hold"])).await;
    let mut held = short(1.0);
    held["control"]["review_after_sysid"] = json!(true);
    let seq = sequence("held", json!([run_step(&held), run_step(&short(1.0))]));
    approved_sequence(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let done = status_until(&mut a, ended).await;
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap_or_default();
    assert!(why.contains("hold"), "{done}");
    let rs = p.ok("random.state", json!({})).await;
    assert_eq!(rs["state"], "review", "the run is left at its hold: {rs}");
    p.ok("seat.take_back", json!({})).await;
    p.ok("random.abort", json!({})).await;
}

/// A fake bench: an instrument and a confirmation run, each call recorded.
#[derive(Default)]
struct Bench(Mutex<Vec<String>>);

impl Bench {
    fn said(&self, what: String) {
        self.0.lock().unwrap().push(what);
    }
}

impl ConfirmProvider for Bench {
    fn knows(&self, name: &str) -> bool {
        name == "sweep check"
    }
    fn confirm<'a>(&'a self, name: &'a str, _: &'a Value) -> Answer<'a, Verdict> {
        Box::pin(async move {
            self.said(format!("confirm {name}"));
            Ok(Verdict {
                passed: true,
                evidence: json!({"peak_hz": 210}),
            })
        })
    }
}

impl InstrumentProvider for Bench {
    fn knows(&self, name: &str) -> bool {
        name == "chamber"
    }
    fn action<'a>(&'a self, i: &'a str, command: &'a str, _: &'a Value) -> Answer<'a, Value> {
        Box::pin(async move {
            self.said(format!("{i} {command}"));
            Ok(json!("ok"))
        })
    }
    fn condition<'a>(&'a self, i: &'a str, _: &'a Value) -> Answer<'a, bool> {
        Box::pin(async move {
            self.said(format!("{i} condition"));
            Ok(true)
        })
    }
}

fn bench_sequence() -> Value {
    let mut run = run_step(&short(1.0));
    run["hooks"] = json!([
        {"at": "test_start", "do": {"note": "the run began"}},
        {"at": "schedule", "after_s": 0.5, "do": {"instrument": "chamber", "command": "mark"}},
        {"at": "run_end", "do": {"instrument": "chamber", "command": "log"}}
    ]);
    let mut s = sequence(
        "with a bench",
        json!([
            {"step": "action", "instrument": "chamber", "command": "set", "args": {"c": 40}},
            {"step": "wait_for", "instrument": "chamber", "condition": {"at_c": 40},
             "timeout_s": 5},
            run,
            {"step": "confirm", "name": "sweep check", "criteria": {"shift_pct": 5}}
        ]),
    );
    s["hooks"] =
        json!([{"at": "series_start", "do": {"instrument": "chamber", "command": "open"}}]);
    Schema::load().assert_valid(&s, Some("sequenceFile"));
    s
}

/// Confirm and instrument steps are refused at validation with no provider, by
/// name; a provider carries them out, and the hooks fire at their points.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn steps_that_need_a_provider_are_refused_without_one_and_run_with_one() {
    let (svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let seq = bench_sequence();

    let v = a.ok("sequence.validate", json!({ "sequence": seq })).await;
    assert_eq!(v["valid"], false, "{v}");
    let reasons: Vec<&str> = v["problems"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| p["reason"].as_str().unwrap())
        .collect();
    assert!(reasons.contains(&"no_confirm_provider"), "{v}");
    assert!(reasons.contains(&"no_instrument_provider"), "{v}");
    a.ok("sequence.load", json!({ "sequence": seq })).await;
    let e = a
        .refused("seat.request", json!({"kind": "series", "sequence": true}))
        .await;
    assert_eq!(e["reason"], "sequence_invalid", "{e}");

    let bench = Arc::new(Bench::default());
    svc.set_sequence_providers(Providers {
        confirm: Some(bench.clone()),
        instruments: Some(bench.clone()),
    });
    let v = a.ok("sequence.validate", json!({})).await;
    assert_eq!(v["valid"], true, "{v}");
    approved_sequence(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let done = status_until(&mut a, ended).await;
    assert_eq!(done["state"], "completed", "{done}");
    let calls = bench.0.lock().unwrap().clone();
    assert_eq!(
        calls,
        [
            "chamber open",
            "chamber set",
            "chamber condition",
            "chamber mark",
            "chamber log",
            "confirm sweep check"
        ],
        "{done}"
    );
    let texts = done["entries"].to_string();
    assert!(texts.contains("hook test_start: the run began"), "{done}");
    p.ok("seat.take_back", json!({})).await;
}

/// A run scope's "the seat returns" note reaches the run folder's own log before
/// the record closes.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_scopes_seat_returns_note_is_in_the_run_folder() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "run", json!([])).await;
    let r = a
        .ok("seat.request", json!({"kind": "run", "module": "random"}))
        .await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
    a.ok("random.start", json!({})).await;
    p.wait_state("finished", LONG).await;
    let folder = last_folder(&mut p).await;
    let log = folder_log(&folder);
    let note = log
        .iter()
        .find(|e| {
            e["text"]
                .as_str()
                .is_some_and(|t| t.contains("run scope ended; the seat returns to Operator"))
        })
        .unwrap_or_else(|| panic!("the folder's log has the seat's note: {log:?}"));
    assert_eq!(note["kind"], "note", "{note}");
    let until = Instant::now() + LONG;
    loop {
        let s = p.ok("session.state", json!({})).await;
        if s["role"] == "controller" {
            break;
        }
        assert!(Instant::now() < until, "the seat never returned: {s}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

/// An agent's own note goes to the live run's log, and to a closed run's folder,
/// as `agent_note`; a person has no such method.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agents_note_reaches_the_live_run_and_the_closed_folder() {
    let schema = Schema::load();
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;

    let e = p.refused("run.note", json!({"action": "observe"})).await;
    assert_eq!(e["reason"], "agent_only", "{e}");
    let e = a.refused("run.note", json!({"action": "observe"})).await;
    assert_eq!(e["reason"], "no_live_run", "{e}");

    p.ok("random.start", json!({})).await;
    p.wait_state("running", LONG).await;
    // No hand-off: a note needs no seat.
    let n = a
        .ok(
            "run.note",
            json!({"action": "observe", "text": "the third resonance moved",
                   "fields": {"confidence": 0.7}}),
        )
        .await;
    schema.assert_valid(&n, Some("runNoteResult"));
    assert_eq!(n["to"], "live", "{n}");
    assert_eq!(n["actor"], AGENT_AS, "{n}");
    let log = p.ok("random.log", json!({"since": 0})).await;
    let live = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .find(|e| e["kind"] == "agent_note")
        .cloned()
        .unwrap_or_else(|| panic!("the live log has the note: {log}"));
    assert_eq!(
        live["text"],
        format!("{AGENT_AS}: the third resonance moved"),
        "{live}"
    );

    p.ok("random.abort", json!({})).await;
    let folder = last_folder(&mut a).await;
    let n = a
        .ok(
            "run.note",
            json!({"action": "summary", "module": "random", "text": "aborted by the person"}),
        )
        .await;
    assert_eq!(n["to"], "folder", "{n}");
    let log = folder_log(&folder);
    let last = log.last().unwrap();
    assert_eq!(last["kind"], "agent_note", "{last}");
    assert_eq!(last["data"]["action"], "summary", "{last}");
    assert_eq!(last["seq"], n["seq"], "{last}");
    let before = &log[log.len() - 2];
    assert!(
        last["seq"].as_u64() > before["seq"].as_u64(),
        "{before} then {last}"
    );
    let notes: Vec<&Value> = log.iter().filter(|e| e["kind"] == "agent_note").collect();
    assert_eq!(notes.len(), 2, "the live note is in the folder too");
    let kept = &notes[0]["data"];
    assert_eq!(kept["action"], "observe", "{kept}");
    assert_eq!(kept["confidence"], 0.7, "{kept}");
    assert!(kept["time"].is_number(), "the station's clock: {kept}");
    assert_eq!(kept["actor"], AGENT_AS, "{kept}");
}
