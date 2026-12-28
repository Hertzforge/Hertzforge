//! Confirmation runs as analysis recipes, over real loopback WebSockets on the
//! simulator (schema/PROTOCOL.md, "Sequences"): the control service's provider
//! (`confirm_recipes::AnalysisRecipes`) asks an analysis service, here a fake one
//! on loopback that answers `recipe.get` and `recipe.run` as the real one does, for
//! each confirm step's recipe before the series and for its verdict in it.
//!
//! A failing or undetermined verdict stops the series and is logged in the series'
//! log, the next run's log and the judged run's folder; a pass on loosened limits
//! counts only when the step names them; a recipe that is missing, unpinned, waiting
//! or out of reach is refused before the series starts. A verdict whose seal the
//! analysis service does not know, or that answers another folder or other
//! parameters, fails closed; so do a malformed answer (at once), an answer too slow,
//! the analysis service going out of reach in the series, and the seat lost during a
//! confirmation. A confirm step judges only a run of its own series. The real analysis service
//! and its recipes, end to end, are `tests/test_confirm_sim.py`.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use futures_util::{SinkExt, StreamExt};
use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::confirm_recipes::AnalysisRecipes;
use sds_control::seat::Level;
use sds_control::sequence::Providers;
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{nobody, options, serve, sim_config, Client};
use tokio::net::TcpListener;
use tokio_tungstenite::tungstenite::Message;

const LONG: Duration = Duration::from_secs(60);
const AGENT: &str = "Bench agent";

/// What the fake analysis service was asked: each request whole.
type Calls = Arc<Mutex<Vec<Value>>>;

fn recipe(id: &str) -> Option<Value> {
    let ready = |params: Value| json!({"id": id, "version": 1, "status": "ready", "digest": "d1", "parameters": params});
    match id {
        "setup.good" | "setup.bad" | "setup.unsure" | "setup.forged" | "setup.elsewhere"
        | "setup.other_params" | "setup.malformed" | "setup.slow" => {
            Some(ready(json!({"max_seconds": 120})))
        }
        "setup.loose" => Some(ready(json!({"gauge": 0, "level_tol_db": [-1, 1]}))),
        "setup.waits" => Some(json!({"id": id, "version": 1, "status": "waits",
                                     "waits_on": "a geometry seed", "digest": "d1",
                                     "parameters": {}})),
        _ => None,
    }
}

/// The verdict the fake judges each recipe to: sealed, of version 1, digest d1, on
/// the folder and with the parameters asked, but for the recipes that forge one.
fn verdict(id: &str, params: &Value) -> Value {
    let mut parameters = recipe(id).unwrap()["parameters"].clone();
    for (k, v) in params["parameters"]
        .as_object()
        .cloned()
        .unwrap_or_default()
    {
        parameters[k] = v;
    }
    let mut v = judged(id, params);
    v["parameters"] = parameters;
    match id {
        "setup.forged" => v["seal"] = json!("f0rged"),
        "setup.elsewhere" => v["data"]["run_folder"] = json!("/an/older/run"),
        "setup.other_params" => v["parameters"]["max_seconds"] = json!(1),
        _ => {}
    }
    v
}

fn judged(id: &str, params: &Value) -> Value {
    let (v, limits, departures) = match id {
        "setup.good" => ("pass", "as_recipe", json!([])),
        "setup.bad" => ("fail", "as_recipe", json!([])),
        "setup.unsure" => ("not_judged", "as_recipe", json!([])),
        _ if params["parameters"]["level_tol_db"] == json!([-3, 3]) => (
            "pass",
            "loosened",
            json!([{"name": "level_tol_db", "default": [-1, 1], "given": [-3, 3],
                    "kind": "loosened"}]),
        ),
        _ => ("pass", "as_recipe", json!([])),
    };
    json!({"recipe": {"id": id, "version": 1, "digest": "d1", "title": id},
           "judged_by": "hertzforge.recipes (code)", "verdict": v, "limits": limits,
           "departures": departures,
           "counts": {"passed": 3, "failed": if v == "fail" { 1 } else { 0 }, "not_judged": 0},
           "reasons": if v == "not_judged" { json!(["the run folder holds no TEDS data"]) }
                      else { json!([]) },
           "checks": [{"criterion": "polarity", "channel": 3, "measure": "polarity_as_table",
                       "test": "equals", "limit": 1.0, "measured": 0.0,
                       "result": if v == "fail" { "fail" } else { "pass" }}],
           "data": {"run_folder": params["run"]}, "seal": "5eal"})
}

/// A fake analysis service on loopback: `hello`, then an answer to each request
/// (`recipe.verify` knows only the seal "5eal"); `setup.malformed` answers its run
/// with text that is not JSON, `setup.slow` its run after 4 s. Aborting the task it
/// gives closes its listener, and the address then answers nobody: on a port the
/// system gave for port 0, another test's service could be given it next and answer.
async fn fake_analysis(calls: Calls) -> (SocketAddr, tokio::task::JoinHandle<()>) {
    let listener = TcpListener::bind(nobody()).await.unwrap();
    let addr = listener.local_addr().unwrap();
    let task = tokio::spawn(async move {
        while let Ok((stream, _)) = listener.accept().await {
            let calls = calls.clone();
            tokio::spawn(async move {
                let Ok(mut ws) = tokio_tungstenite::accept_async(stream).await else {
                    return;
                };
                let hello = json!({"type": "hello", "protocol": "sds/1", "service": "analysis",
                                   "version": "0.0.0", "interface": "1.1"});
                let _ = ws.send(Message::Text(hello.to_string())).await;
                while let Some(Ok(Message::Text(text))) = ws.next().await {
                    let m: Value = serde_json::from_str(&text).unwrap();
                    calls.lock().unwrap().push(m.clone());
                    let p = &m["params"];
                    let id = p["id"].as_str().unwrap_or_default();
                    let method = m["method"].as_str();
                    if method == Some("recipe.run") && id == "setup.malformed" {
                        let _ = ws.send(Message::Text("this is not JSON".into())).await;
                        continue;
                    }
                    if method == Some("recipe.run") && id == "setup.slow" {
                        tokio::time::sleep(Duration::from_secs(4)).await;
                    }
                    let answer = match (method, recipe(id)) {
                        (Some("recipe.verify"), _) => {
                            json!({"result": {"genuine": p["verdict"]["seal"] == "5eal"}})
                        }
                        (Some("recipe.get"), Some(r)) => json!({"result": {"recipe": r}}),
                        (Some("recipe.run"), Some(_)) => json!({"result": verdict(id, p)}),
                        _ => json!({"error": {"code": "not_found",
                                              "message": format!("no recipe {id:?}")}}),
                    };
                    let mut reply = json!({"type": "response", "id": m["id"]});
                    reply
                        .as_object_mut()
                        .unwrap()
                        .extend(answer.as_object().unwrap().clone());
                    let _ = ws.send(Message::Text(reply.to_string())).await;
                }
            });
        }
    });
    (addr, task)
}

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

/// The control service, its two listeners, the analysis service it asks and what
/// that was asked.
async fn service() -> (Arc<Service>, SocketAddr, SocketAddr, Calls, PathBuf) {
    let (svc, people, agents, calls, data, _fake) = service_with(|r| r).await;
    (svc, people, agents, calls, data)
}

/// The same, the provider as `provider` makes it, and the fake's task.
async fn service_with(
    provider: impl FnOnce(AnalysisRecipes) -> AnalysisRecipes,
) -> (
    Arc<Service>,
    SocketAddr,
    SocketAddr,
    Calls,
    PathBuf,
    tokio::task::JoinHandle<()>,
) {
    let opts = options(
        no_driver(),
        4.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    std::fs::create_dir_all(&opts.data_root).unwrap();
    let data = opts.data_root.clone();
    let svc = Service::with_options(opts);
    svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
    let calls = Calls::default();
    let (analysis, fake) = fake_analysis(calls.clone()).await;
    svc.set_confirm_provider(Arc::new(provider(
        AnalysisRecipes::new(&format!("ws://{analysis}/")).unwrap(),
    )));
    let people = serve(svc.clone()).await;
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let agents = listener.local_addr().unwrap();
    tokio::spawn(server::serve_as_agent(
        listener,
        svc.clone(),
        AgentClient::for_tests(AGENT, Level::Run),
    ));
    (svc, people, agents, calls, data, fake)
}

fn short() -> Value {
    sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0)
}

async fn ready_agent(p: &mut Client) {
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    p.ok("random.configure", json!({ "config": short() })).await;
    for _ in 0..100 {
        let r = p
            .call_raw(
                "seat.hand_off",
                json!({"to": AGENT, "level": 0, "scope": "run", "stop_on": []}),
            )
            .await;
        if r.get("error").is_none() {
            p.ok("seat.take_back", json!({})).await;
            p.ok(
                "seat.hand_off",
                json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []}),
            )
            .await;
            return;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    panic!("the agent never connected");
}

fn sequence(name: &str, steps: Value) -> Value {
    let s = json!({"format": "hertzforge-sequence/1", "name": name, "steps": steps});
    Schema::load().assert_valid(&s, Some("sequenceFile"));
    s
}

fn run_step() -> Value {
    json!({"step": "run", "module": "random", "setup": short()})
}

fn confirm(id: &str) -> Value {
    json!({"step": "confirm", "name": id, "version": 1})
}

async fn approved(p: &mut Client, a: &mut Client, seq: &Value) -> Value {
    let loaded = a.ok("sequence.load", json!({ "sequence": seq })).await;
    assert_eq!(loaded["valid"], true, "{loaded}");
    let r = a
        .ok("seat.request", json!({"kind": "series", "sequence": true}))
        .await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
    loaded
}

async fn ended(c: &mut Client) -> Value {
    let until = Instant::now() + LONG;
    loop {
        let s = c.ok("sequence.status", json!({})).await;
        if matches!(s["state"].as_str(), Some("completed" | "stopped")) {
            return s;
        }
        assert!(Instant::now() < until, "the series never ended: {s}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

fn lines(path: &Path) -> Vec<Value> {
    std::fs::read_to_string(path)
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

/// Every run folder under the data folder, oldest first.
fn run_folders(data: &Path) -> Vec<PathBuf> {
    let mut out: Vec<PathBuf> = std::fs::read_dir(data)
        .unwrap()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.join("run.json").is_file())
        .collect();
    out.sort();
    out
}

fn ran(calls: &Calls, method: &str) -> Vec<Value> {
    calls
        .lock()
        .unwrap()
        .iter()
        .filter(|m| m["method"] == method)
        .map(|m| m["params"].clone())
        .collect()
}

/// The acceptance case: a run, a confirm that passes, a confirm that fails, and a
/// run the failure keeps from starting. Each verdict, sealed and whole, is in the
/// series' log and in the judged run's folder; the failure is the stop reason.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_failing_confirmation_stops_the_series_and_is_logged() {
    let (_svc, people, agents, calls, data) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let seq = sequence(
        "confirm then stop",
        json!([
            run_step(),
            confirm("setup.good"),
            confirm("setup.bad"),
            run_step()
        ]),
    );
    approved(&mut p, &mut a, &seq).await;
    let gets = ran(&calls, "recipe.get");
    assert_eq!(
        gets.len(),
        2,
        "each confirm step's recipe was asked at load"
    );
    a.ok("sequence.start", json!({})).await;
    let done = ended(&mut a).await;
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap();
    assert!(
        why.contains("setup.bad failed") && why.contains("polarity on channel 3"),
        "{why}"
    );
    let states: Vec<&str> = done["steps"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["state"].as_str().unwrap())
        .collect();
    assert_eq!(states, ["done", "done", "failed", "pending"], "{done}");

    let folders = run_folders(&data);
    assert_eq!(folders.len(), 1, "the run after the failure never started");
    let runs = ran(&calls, "recipe.run");
    assert_eq!(runs.len(), 2);
    for r in &runs {
        assert_eq!(r["run"], folders[0].display().to_string(), "{r}");
        assert_eq!(r["version"], 1);
    }
    // The series' own log: both verdicts whole, sealed.
    let log = lines(Path::new(done["log"].as_str().unwrap()));
    let verdicts: Vec<&Value> = log
        .iter()
        .filter(|e| e["data"]["confirmation"].is_string())
        .collect();
    assert_eq!(verdicts.len(), 2, "{log:?}");
    assert_eq!(verdicts[0]["data"]["passed"], true);
    assert_eq!(verdicts[1]["data"]["passed"], false);
    assert_eq!(verdicts[1]["data"]["verdict"]["seal"], "5eal");
    assert_eq!(verdicts[1]["data"]["verdict"]["verdict"], "fail");
    // The judged run's folder log: the same, after its end.
    let folder_log = lines(&folders[0].join("log.jsonl"));
    let in_folder: Vec<&Value> = folder_log
        .iter()
        .filter(|e| e["data"]["action"] == "confirmation")
        .collect();
    assert_eq!(in_folder.len(), 2, "{folder_log:?}");
    assert_eq!(in_folder[1]["kind"], "sequence");
    assert_eq!(in_folder[1]["data"]["verdict"]["verdict"], "fail");
    assert!(in_folder[1]["text"].as_str().unwrap().contains("failed"));
    p.ok("seat.take_back", json!({})).await;
}

/// An undetermined verdict (not judged) stops the series as a failure does.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_undetermined_confirmation_stops_the_series() {
    let (_svc, people, agents, _calls, _data) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let seq = sequence(
        "undetermined",
        json!([run_step(), confirm("setup.unsure"), run_step()]),
    );
    approved(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let done = ended(&mut a).await;
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap();
    assert!(
        why.contains("undetermined") && why.contains("no TEDS data"),
        "{why}"
    );
    p.ok("seat.take_back", json!({})).await;
}

/// A pass on limits loosened from the recipe's is a failure unless the step names
/// them in `loosen`; naming them is another sequence, with another digest.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_pass_on_loosened_limits_counts_only_when_the_step_names_them() {
    let (_svc, people, agents, _calls, _data) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let mut loose = json!({"step": "confirm", "name": "setup.loose", "version": 1,
                           "parameters": {"gauge": 3, "level_tol_db": [-3, 3]}});
    let unnamed = sequence("loosened", json!([run_step(), loose.clone()]));
    let first = approved(&mut p, &mut a, &unnamed).await;
    a.ok("sequence.start", json!({})).await;
    let done = ended(&mut a).await;
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap();
    assert!(
        why.contains("loosened") && why.contains("level_tol_db"),
        "{why}"
    );

    loose["loosen"] = json!(["level_tol_db"]);
    let named = sequence("loosened", json!([run_step(), loose]));
    let second = approved(&mut p, &mut a, &named).await;
    assert_ne!(first["digest"], second["digest"], "loosen is in the digest");
    a.ok("sequence.start", json!({})).await;
    let done = ended(&mut a).await;
    assert_eq!(done["state"], "completed", "{done}");
    assert!(done["entries"]
        .to_string()
        .contains("on limits the step loosens: level_tol_db"));
    p.ok("seat.take_back", json!({})).await;
}

fn reasons(v: &Value) -> Vec<(u64, String)> {
    v["problems"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| {
            (
                p["step"].as_u64().unwrap_or(99),
                p["reason"].as_str().unwrap().to_owned(),
            )
        })
        .collect()
}

/// Before a series: a recipe the analysis service lacks, one that waits (the MIMO
/// geometry check), an unpinned one, a folder outside the data folder, and an
/// analysis service out of reach are each refused by name.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_confirm_step_that_cannot_run_is_refused_before_the_series() {
    let (svc, people, agents, _calls, _data) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let seq = sequence(
        "cannot run",
        json!([
            run_step(),
            {"step": "confirm", "name": "setup.missing", "version": 1},
            {"step": "confirm", "name": "setup.waits", "version": 1},
            {"step": "confirm", "name": "setup.good"},
            {"step": "confirm", "name": "setup.good", "version": 1, "run": "/etc"},
            {"step": "confirm", "name": "setup.good", "version": 1, "digest": "d2"},
            {"step": "confirm", "name": "setup.loose", "version": 1,
             "parameters": {"gain": 2}},
            {"step": "confirm", "name": "setup.good", "version": 1, "criteria": {"x": 1}}
        ]),
    );
    let v = a.ok("sequence.validate", json!({ "sequence": seq })).await;
    assert_eq!(v["valid"], false);
    let got = reasons(&v);
    for want in [
        (1, "unknown_confirmation"),
        (2, "confirmation_unavailable"),
        (3, "confirm_unpinned"),
        (4, "confirm_folder_outside"),
        (5, "confirm_digest_mismatch"),
        (6, "confirm_parameter_unknown"),
        (7, "confirm_criteria_unused"),
    ] {
        assert!(
            got.contains(&(want.0, want.1.to_owned())),
            "{want:?} in {got:?}"
        );
    }
    assert!(v.to_string().contains("waits on a geometry seed"), "{v}");
    let loaded = a.ok("sequence.load", json!({ "sequence": seq })).await;
    assert_eq!(loaded["valid"], false);
    let e = a
        .refused("seat.request", json!({"kind": "series", "sequence": true}))
        .await;
    assert_eq!(e["reason"], "sequence_invalid", "{e}");

    // The analysis service out of reach: an address nothing listens on.
    let closed = nobody();
    svc.set_sequence_providers(Providers {
        confirm: Some(Arc::new(
            AnalysisRecipes::new(&format!("ws://{closed}/")).unwrap(),
        )),
        instruments: None,
    });
    let ok = sequence("unreachable", json!([run_step(), confirm("setup.good")]));
    let v = a.ok("sequence.validate", json!({ "sequence": ok })).await;
    assert_eq!(
        reasons(&v),
        [(1, "confirm_provider_unreachable".to_owned())],
        "{v}"
    );
    p.ok("seat.take_back", json!({})).await;
}

/// A series of a run and one confirm step, approved and started; its end.
async fn one_confirm(p: &mut Client, a: &mut Client, name: &str, step: Value) -> Value {
    let seq = sequence(name, json!([run_step(), step]));
    approved(p, a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    ended(a).await
}

fn stopped_for(done: &Value, words: &[&str]) {
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap();
    for w in words {
        assert!(why.contains(w), "{w:?} in {why}");
    }
}

/// A verdict the analysis service did not judge (its seal unknown), or one of
/// another folder or other parameters than asked, fails closed; the seal is asked
/// of the analysis service (`recipe.verify`), the verdict whole.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_verdict_not_genuine_or_not_of_the_request_fails_closed() {
    let (_svc, people, agents, calls, _data) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let done = one_confirm(&mut p, &mut a, "forged", confirm("setup.forged")).await;
    stopped_for(&done, &["setup.forged", "does not know the verdict's seal"]);
    let asked = ran(&calls, "recipe.verify");
    assert_eq!(asked.len(), 1);
    assert_eq!(asked[0]["verdict"]["seal"], "f0rged");
    let done = one_confirm(&mut p, &mut a, "elsewhere", confirm("setup.elsewhere")).await;
    stopped_for(&done, &["does not answer what was asked", "/an/older/run"]);
    let done = one_confirm(
        &mut p,
        &mut a,
        "other params",
        confirm("setup.other_params"),
    )
    .await;
    stopped_for(
        &done,
        &["does not answer what was asked", "max_seconds is 1"],
    );
    // the run was asked at the digest the recipe had, so the verdict's is checked
    assert!(ran(&calls, "recipe.run")
        .iter()
        .all(|r| r["digest"] == "d1"));
    p.ok("seat.take_back", json!({})).await;
}

/// An answer that is not the protocol's ends the step at once, not at the timeout.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_malformed_answer_fails_the_step_at_once() {
    let (_svc, people, agents, _calls, _data) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let seq = sequence("malformed", json!([run_step(), confirm("setup.malformed")]));
    approved(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    // the run's own time, then the step: far inside the 300 s a recipe is given
    let started = Instant::now();
    let done = ended(&mut a).await;
    assert!(started.elapsed() < Duration::from_secs(30));
    stopped_for(&done, &["could not be judged", "text that is not JSON"]);
    p.ok("seat.take_back", json!({})).await;
}

/// A recipe that does not answer within the run timeout stops the series.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_confirmation_with_no_answer_in_time_stops_the_series() {
    let (_svc, people, agents, _calls, _data, _fake) =
        service_with(|r| r.with_timeouts(Duration::from_secs(10), Duration::from_secs(1))).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let done = one_confirm(&mut p, &mut a, "slow", confirm("setup.slow")).await;
    stopped_for(&done, &["recipe.run had no answer within 1 s"]);
    p.ok("seat.take_back", json!({})).await;
}

/// The analysis service going out of reach after the series started (it answered
/// the checks at the start) stops the series at its confirm step.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_analysis_service_out_of_reach_in_the_series_stops_it() {
    let (_svc, people, agents, calls, _data, fake) = service_with(|r| r).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let seq = sequence("vanishes", json!([run_step(), confirm("setup.good")]));
    approved(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    fake.abort();
    let _ = fake.await;
    let done = ended(&mut a).await;
    stopped_for(&done, &["could not be judged", "cannot be reached"]);
    assert!(ran(&calls, "recipe.run").is_empty());
    p.ok("seat.take_back", json!({})).await;
}

/// The seat taken back while a confirmation is under way stops the series at once:
/// the provider's call is cancelled and nothing passes.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_seat_lost_during_a_confirmation_stops_the_series() {
    let (_svc, people, agents, _calls, _data) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let seq = sequence("seat lost", json!([run_step(), confirm("setup.slow")]));
    approved(&mut p, &mut a, &seq).await;
    a.ok("sequence.start", json!({})).await;
    let until = Instant::now() + LONG;
    loop {
        let s = a.ok("sequence.status", json!({})).await;
        if s["steps"][1]["state"] == "running" {
            break;
        }
        assert!(
            Instant::now() < until,
            "the confirm step never started: {s}"
        );
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let taken = Instant::now();
    p.ok("seat.take_back", json!({})).await;
    let done = ended(&mut a).await;
    assert!(taken.elapsed() < Duration::from_secs(4), "not cancelled");
    stopped_for(&done, &["the seat was lost"]);
    let log = lines(Path::new(done["log"].as_str().unwrap()));
    assert!(!log.iter().any(|e| e["data"]["passed"] == true), "{log:?}");
}

/// A confirm step judges a run of its own series: a path to an older run, made by
/// another series, is refused in the series.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_confirm_step_judges_only_a_run_of_its_own_series() {
    let (_svc, people, agents, calls, data) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    ready_agent(&mut p).await;
    let done = one_confirm(&mut p, &mut a, "first", confirm("setup.good")).await;
    assert_eq!(done["state"], "completed", "{done}");
    let old = run_folders(&data);
    assert_eq!(old.len(), 1);
    let step = json!({"step": "confirm", "name": "setup.good", "version": 1,
                      "run": old[0].display().to_string()});
    let done = one_confirm(&mut p, &mut a, "an old run", step).await;
    stopped_for(&done, &["is not a run this series made"]);
    assert_eq!(
        ran(&calls, "recipe.run").len(),
        1,
        "the old run was not judged again"
    );
    p.ok("seat.take_back", json!({})).await;
}
