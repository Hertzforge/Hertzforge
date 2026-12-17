//! Sequences and agent notes over real loopback WebSockets, on the simulator
//! (schema/PROTOCOL.md, "Sequences", "Agent Notes"): a sequence of a person step
//! and two runs under one series approval, an edit that voids it, a warning and a
//! review hold that stop the series, steps that need a provider, a run scope's
//! closing note in its folder, and an agent's own notes.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

#[path = "support/mimo_runs.rs"]
mod mimo_runs;
mod support;

use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::record::CloseGate;
use sds_control::seat::Level;
use sds_control::sequence::{
    Answer, ConfirmProvider, ConfirmStep, InstrumentProvider, Providers, Verdict,
};
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Map, Value};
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
    service_closing(CloseGate::default()).await
}

/// The service, every record's close held at `gate` while it is shut: a record that
/// closes after the service has seen its run end, as on a slow disk, for certain.
async fn service_closing(gate: CloseGate) -> (Arc<Service>, SocketAddr, SocketAddr) {
    let mut opts = options(
        no_driver(),
        4.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    opts.record.close_gate = gate;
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
    fn confirm<'a>(
        &'a self,
        step: &'a ConfirmStep,
        _: Option<&'a str>,
        _: &'a Map<String, Value>,
    ) -> Answer<'a, Verdict> {
        Box::pin(async move {
            self.said(format!("confirm {}", step.name));
            Ok(Verdict {
                passed: true,
                summary: "passed".into(),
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
    // No hand-off: the agent has no part in the person's run.
    let e = a.refused("run.note", json!({"action": "observe"})).await;
    assert_eq!(e["reason"], "not_participant", "{e}");
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let big = "x".repeat(9000);
    let e = a
        .refused("run.note", json!({"action": "observe", "text": big}))
        .await;
    assert_eq!(e["reason"], "note_too_large", "{e}");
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

    p.ok("seat.take_back", json!({})).await;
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

    // A run takes at most 200 notes, live and in its folder together.
    for k in 2..200 {
        a.ok(
            "run.note",
            json!({"action": "count", "module": "random", "fields": {"k": k}}),
        )
        .await;
    }
    let e = a
        .refused("run.note", json!({"action": "count", "module": "random"}))
        .await;
    assert_eq!(e["reason"], "note_limit", "{e}");
    assert_eq!(
        folder_log(&folder)
            .iter()
            .filter(|e| e["kind"] == "agent_note")
            .count(),
        200
    );

    // The person's next run, with no hand-off: the agent took no part in it.
    p.ok("random.configure", json!({ "config": manual(600.0) }))
        .await;
    p.ok("random.start", json!({})).await;
    p.wait_state("running", LONG).await;
    tokio::time::sleep(Duration::from_millis(300)).await;
    p.ok("random.abort", json!({})).await;
    let until = Instant::now() + LONG;
    while last_folder(&mut a).await == folder {
        assert!(Instant::now() < until, "the next run's record never closed");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let e = a
        .refused("run.note", json!({"action": "late", "module": "random"}))
        .await;
    assert_eq!(e["reason"], "not_participant", "{e}");
}

/// A series approval bound to a sequence is the runner's alone: the agent's own
/// start under it is refused by name, and the series still runs under it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sequence_bound_approval_starts_no_run_but_the_series() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let seq = sequence("bound", json!([run_step(&short(1.0))]));
    approved_sequence(&mut p, &mut a, &seq).await;
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "sequence_bound", "{e}");
    let rs = p.ok("random.state", json!({})).await;
    assert_ne!(rs["state"], "running", "{rs}");
    a.ok("sequence.start", json!({})).await;
    let done = status_until(&mut a, ended).await;
    assert_eq!(
        done["state"], "completed",
        "the approval was not used up: {done}"
    );
    p.ok("seat.take_back", json!({})).await;
}

/// An instrument whose condition never comes true (its answer never comes), and
/// whose actions are recorded.
#[derive(Default)]
struct Stuck(Mutex<Vec<String>>);

impl Stuck {
    fn calls(&self) -> Vec<String> {
        self.0.lock().unwrap().clone()
    }
}

impl InstrumentProvider for Stuck {
    fn knows(&self, name: &str) -> bool {
        name == "chamber"
    }
    fn action<'a>(&'a self, i: &'a str, command: &'a str, _: &'a Value) -> Answer<'a, Value> {
        Box::pin(async move {
            self.0.lock().unwrap().push(format!("{i} {command}"));
            Ok(json!("ok"))
        })
    }
    fn condition<'a>(&'a self, i: &'a str, _: &'a Value) -> Answer<'a, bool> {
        Box::pin(async move {
            self.0.lock().unwrap().push(format!("{i} condition"));
            std::future::pending::<()>().await;
            Ok(true)
        })
    }
}

/// A series waiting on the chamber, with an action after the wait.
async fn stuck_series(svc: &Arc<Service>, p: &mut Client, a: &mut Client) -> (Arc<Stuck>, Value) {
    let stuck = Arc::new(Stuck::default());
    svc.set_sequence_providers(Providers {
        confirm: None,
        instruments: Some(stuck.clone()),
    });
    let seq = sequence(
        "seat lost",
        json!([
            {"step": "wait_for", "instrument": "chamber", "condition": {"at_c": 40},
             "timeout_s": 30},
            {"step": "action", "instrument": "chamber", "command": "set", "args": {"c": 20}},
            run_step(&short(1.0))
        ]),
    );
    approved_sequence(p, a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let until = Instant::now() + LONG;
    while stuck.calls().is_empty() {
        assert!(Instant::now() < until, "the wait never began");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    (stuck, seq)
}

/// After the seat is lost: the series stopped at once (long before the wait's
/// 30 s), no action was sent, its log file has the reason, and a sequence loads.
async fn stopped_for_the_seat(p: &mut Client, stuck: &Stuck, seq: &Value, lost: Instant) {
    let done = status_until(p, ended).await;
    assert!(
        lost.elapsed() < Duration::from_secs(5),
        "{:?}",
        lost.elapsed()
    );
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap_or_default().to_owned();
    assert!(why.contains("seat was lost"), "{done}");
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(
        stuck.calls(),
        ["chamber condition"],
        "no action after the loss"
    );
    let log = std::fs::read_to_string(done["log"].as_str().expect("a log file")).unwrap();
    let lines: Vec<Value> = log
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert!(
        lines.iter().any(|l| l["text"]
            .as_str()
            .is_some_and(|t| t.contains("seat was lost"))),
        "{log}"
    );
    assert!(lines.iter().all(|l| l["kind"] == "sequence"), "{log}");
    let loaded = p.ok("sequence.load", json!({ "sequence": seq })).await;
    assert_eq!(
        loaded["valid"], true,
        "a stopped series frees the load: {loaded}"
    );
}

/// A take-back mid-series cancels the pending wait and stops the series before
/// its next action.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_take_back_stops_the_series_before_its_next_action() {
    let (svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let (stuck, seq) = stuck_series(&svc, &mut p, &mut a).await;
    let lost = Instant::now();
    p.ok("seat.take_back", json!({})).await;
    stopped_for_the_seat(&mut p, &stuck, &seq, lost).await;
}

/// The agent's connection closing mid-series stops it the same way.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_agent_disconnecting_stops_the_series() {
    let (svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let (stuck, seq) = stuck_series(&svc, &mut p, &mut a).await;
    let lost = Instant::now();
    drop(a);
    stopped_for_the_seat(&mut p, &stuck, &seq, lost).await;
}

/// A warning at a Random review hold (the checks of the identification, not of
/// the setup) stops the series and leaves the run at its hold.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_warning_at_a_random_review_hold_stops_the_series() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let mut held = short(1.0);
    held["control"]["review_after_sysid"] = json!(true);
    // Under the full-level drive the identification predicts (6.3 V rms on the
    // simulator): a warning only at the hold.
    held["control"]["drive_ceiling_vrms"] = json!(5);
    let seq = sequence(
        "warned at the hold",
        json!([run_step(&held), run_step(&short(1.0))]),
    );
    approved_sequence(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let done = status_until(&mut a, ended).await;
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap_or_default();
    assert!(why.contains("warning at the review hold"), "{done}");
    assert!(why.contains("drive_headroom"), "{done}");
    let rs = p.ok("random.state", json!({})).await;
    assert_eq!(rs["state"], "review", "the run is left at its hold: {rs}");
    p.ok("seat.take_back", json!({})).await;
    p.ok("random.abort", json!({})).await;
}

/// A MIMO Random review hold whose prediction is over the drive ceilings stops
/// the series: its hold is read in its own shape.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_warning_at_a_mimo_random_review_hold_stops_the_series() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    mimo_runs::controller(&mut p).await;
    connected(&mut p).await;
    hand_off(&mut p, "until_taken_back", json!([])).await;
    let mut held = mimo_runs::setup(1.0);
    held["identification"]["review"] = json!(true);
    for d in held["channels"]["drives"].as_array_mut().unwrap() {
        d["ceiling_vrms"] = json!(0.001);
    }
    let seq = sequence(
        "mimo held",
        json!([{"step": "run", "module": "mimo_random", "setup": held}]),
    );
    approved_sequence(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let done = status_until(&mut a, ended).await;
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap_or_default();
    assert!(why.contains("warning at the review hold"), "{done}");
    let st = p.ok("mimo_random.status", json!({})).await;
    assert_eq!(st["state"], "review", "the run is left at its hold: {st}");
    p.ok("seat.take_back", json!({})).await;
    p.ok("mimo_random.abort", json!({})).await;
}

/// A series scope's "the seat returns" note reaches the last run's folder.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_scopes_seat_returns_note_is_in_the_last_run_folder() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "series", json!([])).await;
    let seq = sequence(
        "series scope",
        json!([run_step(&short(1.0)), run_step(&short(1.5))]),
    );
    approved_sequence(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let done = status_until(&mut p, ended).await;
    assert_eq!(done["state"], "completed", "{done}");
    let folder = last_folder(&mut p).await;
    let logs = sequence_folders(&folder, "series scope");
    assert_eq!(logs.len(), 2, "{done}");
    let note = |log: &[Value]| {
        log.iter()
            .find(|e| e["data"]["action"] == "series_scope_ended")
            .cloned()
    };
    assert!(note(&logs[0]).is_none(), "not in the first run's folder");
    let n = note(&logs[1]).unwrap_or_else(|| panic!("the last folder has it: {:?}", logs[1]));
    assert_eq!(n["kind"], "note", "{n}");
    assert!(
        n["text"]
            .as_str()
            .unwrap()
            .contains("the seat returns to Operator"),
        "{n}"
    );
    let steps = logs[1].iter().filter(|e| e["kind"] == "sequence").count();
    assert!(steps > 0, "the runner's entries are of kind sequence");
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

/// The note is kept for a record that closes after the service has seen the run
/// end, as on a slow disk: the orphan clock's tick then comes first, and the note
/// must still be there when the record closes. One run, so that no earlier record
/// of the series is still closing. The record's close is held shut until the seat
/// is back: a slow write only made that order likely, and on a busy machine the
/// record could still close first.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_scopes_seat_returns_note_waits_for_a_record_that_closes_late() {
    let gate = CloseGate::default();
    gate.shut();
    let (_svc, people, agents) = service_closing(gate.clone()).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "series", json!([])).await;
    let seq = sequence("late record", json!([run_step(&short(1.0))]));
    approved_sequence(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let done = status_until(&mut p, ended).await;
    assert_eq!(done["state"], "completed", "{done}");
    // The seat is back before the record has closed: the tick came first.
    let until = Instant::now() + LONG;
    loop {
        let s = p.ok("session.state", json!({})).await;
        if s["role"] == "controller" {
            break;
        }
        assert!(Instant::now() < until, "the seat never returned: {s}");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let out = p.ok("run.outcome", json!({"module": "random"})).await;
    assert_eq!(out["complete"], false, "the record is still closing: {out}");
    gate.open();
    let folder = last_folder(&mut p).await;
    let log = folder_log(&folder);
    let notes: Vec<&Value> = log
        .iter()
        .filter(|e| e["data"]["action"] == "series_scope_ended")
        .collect();
    assert_eq!(
        notes.len(),
        1,
        "the folder's log has the note once: {log:?}"
    );
    assert_eq!(notes[0]["kind"], "note", "{}", notes[0]);
}

/// A series starts its next run only once the last run's record has closed. The
/// closing notes are kept by test kind, and the next step sets its own before its
/// start: a record still closing then would take them, so the seat's note and the
/// next step's end would land in the first run's folder and the first step's end
/// in none. The first record's close is held shut past the run's end, as on a busy
/// machine, so the order is certain.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_starts_its_next_run_once_the_last_record_has_closed() {
    let gate = CloseGate::default();
    gate.shut();
    let (_svc, people, agents) = service_closing(gate.clone()).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &short(1.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, "series", json!([])).await;
    let seq = sequence(
        "held close",
        json!([run_step(&short(1.0)), run_step(&short(1.5))]),
    );
    approved_sequence(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let until = Instant::now() + LONG;
    let first = loop {
        let st = p.ok("random.state", json!({})).await;
        if st["end"].is_object() {
            break st["record"]["folder"].as_str().unwrap().to_owned();
        }
        assert!(Instant::now() < until, "the first run never ended: {st}");
        tokio::time::sleep(Duration::from_millis(20)).await;
    };
    tokio::time::sleep(Duration::from_millis(1500)).await;
    let st = p.ok("random.state", json!({})).await;
    assert_eq!(
        st["record"]["folder"].as_str(),
        Some(first.as_str()),
        "no second run while the first record is closing: {st}"
    );
    gate.open();
    let done = status_until(&mut p, ended).await;
    assert_eq!(done["state"], "completed", "{done}");
    let folder = last_folder(&mut p).await;
    let logs = sequence_folders(&folder, "held close");
    assert_eq!(logs.len(), 2, "{done}");
    let seat_notes = |log: &[Value]| {
        log.iter()
            .filter(|e| e["data"]["action"] == "series_scope_ended")
            .count()
    };
    assert_eq!(seat_notes(&logs[0]), 0, "the first folder: {:?}", logs[0]);
    assert_eq!(seat_notes(&logs[1]), 1, "the last folder: {:?}", logs[1]);
    for (step, log) in logs.iter().enumerate() {
        let ends: Vec<&Value> = log
            .iter()
            .filter(|e| e["data"]["action"] == "sequence_step_end")
            .collect();
        assert_eq!(ends.len(), 1, "step {step}'s folder: {log:?}");
        assert_eq!(ends[0]["data"]["step"], step, "{}", ends[0]);
    }
}
