//! External instruments over real loopback WebSockets, on the simulator
//! (schema/PROTOCOL.md, "Instruments"): a simulated chamber
//! from the station's instrument list holds a sequence's wait_for until it is
//! stable and times it out when stalled, its stream lands in the run folder on the
//! station's clock, a limit stops a run with the safe stop, and an agent below Run
//! level is refused a command.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::confirm_recipes::AnalysisRecipes;
use sds_control::seat::Level;
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{options, serve, sim_config, Client};
use tokio::net::TcpListener;

const LONG: Duration = Duration::from_secs(60);
const AGENT: &str = "Bench agent";
const LIMIT_BY: &str = "the service (an instrument limit)";

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

/// The chamber as the station lists it: from 20 C, a 0.3 s time constant.
fn chamber(extra: Value) -> Value {
    let mut c = json!({"name": "chamber", "driver": "simulated_chamber", "title": "Chamber",
                       "start_c": 20, "tau_s": 0.3, "period_s": 0.1, "timeout_s": 0.5});
    for (k, v) in extra.as_object().unwrap() {
        c[k] = v.clone();
    }
    c
}

/// A service whose data folder holds `instruments` as its instrument list, started;
/// its person and agent listeners.
async fn service(instruments: Value) -> (Arc<Service>, SocketAddr, SocketAddr) {
    let opts = options(
        no_driver(),
        4.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    std::fs::create_dir_all(&opts.data_root).unwrap();
    let list = json!({"format": "hertzforge-instruments/1", "instruments": instruments});
    Schema::load().assert_valid(&list, Some("instrumentList"));
    std::fs::write(
        opts.data_root.join("instruments.json"),
        serde_json::to_vec_pretty(&list).unwrap(),
    )
    .unwrap();
    let svc = Service::with_options(opts);
    svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
    let n = svc.start_instruments().unwrap();
    assert!(n >= 1, "{n}");
    let people = serve(svc.clone()).await;
    sampled(people).await;
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let agents = listener.local_addr().unwrap();
    tokio::spawn(server::serve_as_agent(
        listener,
        svc.clone(),
        AgentClient::for_tests(AGENT, Level::Run),
    ));
    (svc, people, agents)
}

/// Wait until every listed instrument has given a sample: no run is armed before
/// a limited one has (`instrument_limits_not_live`).
async fn sampled(people: SocketAddr) {
    let mut c = Client::connect(people).await;
    let until = Instant::now() + LONG;
    loop {
        let l = c.ok("instrument.list", json!({})).await;
        if l["instruments"]
            .as_array()
            .unwrap()
            .iter()
            .all(|i| !i["latest"].is_null())
        {
            return;
        }
        assert!(Instant::now() < until, "never sampled: {l}");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

/// Configure a long manual Random run on the simulator; `random.start` then starts it.
async fn random_configured(p: &mut Client) {
    let long = sim_config(
        "manual",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        600.0,
    );
    p.ok("random.configure", json!({ "config": long })).await;
}

/// Ask `random.start` until it is no longer refused for an instrument, then stop
/// the run it started.
async fn starts_again(p: &mut Client) {
    let until = Instant::now() + LONG;
    loop {
        let r = p.call("random.start", json!({})).await;
        if r.get("error").is_none() {
            break;
        }
        let reason = r["error"]["reason"].as_str().unwrap_or("").to_owned();
        assert!(reason.starts_with("instrument_limit"), "{r}");
        assert!(Instant::now() < until, "never allowed again: {r}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    p.ok("random.stop", json!({})).await;
}

fn short(full_level_s: f64) -> Value {
    sim_config(
        "auto",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        full_level_s,
    )
}

fn sequence(name: &str, steps: Value) -> Value {
    let s = json!({"format": "hertzforge-sequence/1", "name": name, "steps": steps});
    Schema::load().assert_valid(&s, Some("sequenceFile"));
    s
}

fn at_25(hold_s: f64, timeout_s: f64) -> Value {
    json!({"step": "wait_for", "instrument": "chamber", "timeout_s": timeout_s, "poll_s": 0.1,
           "condition": {"reading": "temperature_c", "target": 25, "band": 0.2,
                         "hold_s": hold_s}})
}

fn set(c: f64) -> Value {
    json!({"step": "action", "instrument": "chamber", "command": "set_temperature",
           "args": {"c": c}})
}

async fn claimed(p: &mut Client) {
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
}

async fn ended(p: &mut Client) -> Value {
    let until = Instant::now() + LONG;
    loop {
        let s = p.ok("sequence.status", json!({})).await;
        if matches!(s["state"].as_str(), Some("completed" | "stopped")) {
            return s;
        }
        assert!(Instant::now() < until, "the series never ended: {s}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

/// The last closed Random run's folder, once its record is complete.
async fn last_folder(p: &mut Client) -> PathBuf {
    let until = Instant::now() + LONG;
    loop {
        let out = p.ok("run.outcome", json!({"module": "random"})).await;
        if out["complete"] == true {
            return PathBuf::from(out["folder"].as_str().unwrap());
        }
        assert!(Instant::now() < until, "the record never closed: {out}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

fn lines(path: &std::path::Path) -> Vec<Value> {
    std::fs::read_to_string(path)
        .unwrap_or_else(|e| panic!("{}: {e}", path.display()))
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

/// The entry of the series' status whose text holds `words`: its time.
fn entry_at(status: &Value, words: &str) -> f64 {
    status["entries"]
        .as_array()
        .unwrap()
        .iter()
        .find(|e| e["text"].as_str().unwrap_or("").contains(words))
        .unwrap_or_else(|| panic!("no entry \"{words}\": {status}"))["at_unix"]
        .as_f64()
        .unwrap()
}

/// The acceptance case: the chamber is set to 25 C, the wait_for holds the series
/// until it has been within 0.2 C of it for 1 s, and the run that follows has the
/// chamber's stream in its folder on the station's clock.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_chamber_holds_a_wait_for_until_stable_and_its_stream_lands_in_the_run_folder() {
    let (_svc, people, _) = service(json!([chamber(json!({}))])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let listed = p.ok("instrument.list", json!({})).await;
    assert_eq!(listed["instruments"][0]["name"], "chamber", "{listed}");
    assert_eq!(listed["problems"], json!([]), "{listed}");
    let seq = sequence(
        "settle then run",
        json!([set(25.0), at_25(1.0, 20.0), {"step": "run", "module": "random",
                                             "setup": short(1.0)}]),
    );
    let loaded = p.ok("sequence.load", json!({ "sequence": seq })).await;
    assert_eq!(loaded["valid"], true, "{loaded}");
    p.ok("sequence.start", json!({})).await;
    let done = ended(&mut p).await;
    assert_eq!(done["state"], "completed", "{done}");
    let outcomes: Vec<&str> = done["steps"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["outcome"].as_str().unwrap_or(""))
        .collect();
    assert_eq!(outcomes[..2], ["done", "held"], "{done}");
    // From 20 C the chamber is within 0.2 of 25 after ln(5 / 0.2) = 3.2 time
    // constants (1 s), and is then held for 1 s: the wait cannot end sooner.
    let set_at = entry_at(&done, "set_temperature answered");
    let held_at = entry_at(&done, "the condition holds");
    assert!(
        held_at - set_at >= 1.8,
        "held {} s after the set",
        held_at - set_at
    );
    let read = p
        .ok("instrument.read", json!({"instrument": "chamber"}))
        .await;
    let t = read["readings"]["temperature_c"].as_f64().unwrap();
    assert!((t - 25.0).abs() <= 0.2, "{read}");

    let folder = last_folder(&mut p).await;
    let manifest: Value =
        serde_json::from_slice(&std::fs::read(folder.join("run.json")).unwrap()).unwrap();
    let declared = &manifest["instruments"][0];
    assert_eq!(declared["name"], "chamber", "{manifest}");
    assert_eq!(declared["file"], "instruments/chamber.jsonl");
    assert_eq!(declared["readings"][0]["unit"], "degC");
    let stream = lines(&folder.join("instruments/chamber.jsonl"));
    assert!(stream.len() >= 5, "{} samples", stream.len());
    // On the station's clock: inside the span of the run's own log, which is
    // stamped by the same clock (its first entry is made before the first sample
    // can reach the record, its last as the record closes).
    let log = lines(&folder.join("log.jsonl"));
    let first = log[0]["at_unix"].as_f64().unwrap();
    let last = log.last().unwrap()["at_unix"].as_f64().unwrap();
    let mut before = first;
    for s in &stream {
        let at = s["at_unix"].as_f64().unwrap();
        assert!(
            at >= first && at <= last && at >= before,
            "{at} not in {first}..{last}"
        );
        before = at;
        let t = s["readings"]["temperature_c"].as_f64().unwrap();
        assert!((t - 25.0).abs() <= 0.2, "settled through the run: {s}");
    }
    let end: Value =
        serde_json::from_slice(&std::fs::read(folder.join("end.json")).unwrap()).unwrap();
    assert_eq!(
        end["instruments"]["chamber"]["lines"],
        json!(stream.len()),
        "{end}"
    );
}

/// A stalled chamber never reaches its band: the wait_for times out, the series
/// stops, and the run after it is never made.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stalled_chamber_times_the_wait_for_out() {
    let (_svc, people, _) = service(json!([chamber(json!({}))])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let stall = json!({"step": "action", "instrument": "chamber", "command": "stall"});
    let seq = sequence(
        "stalled",
        json!([stall, set(25.0), at_25(0.2, 2.0), {"step": "run", "module": "random",
                                                   "setup": short(1.0)}]),
    );
    p.ok("sequence.load", json!({ "sequence": seq })).await;
    let t = Instant::now();
    p.ok("sequence.start", json!({})).await;
    let done = ended(&mut p).await;
    assert_eq!(done["state"], "stopped", "{done}");
    assert!(t.elapsed() >= Duration::from_secs(2), "{:?}", t.elapsed());
    let step = &done["steps"][2];
    assert_eq!(step["state"], "failed", "{done}");
    assert!(
        done["stop_reason"]
            .as_str()
            .unwrap_or("")
            .contains("did not hold within 2 s"),
        "{done}"
    );
    assert_eq!(done["steps"][3]["state"], "pending", "{done}");
    let read = p
        .ok("instrument.read", json!({"instrument": "chamber"}))
        .await;
    assert_eq!(read["readings"]["temperature_c"], 20.0, "{read}");
}

/// Start a long manual Random run on the simulator and wait until it is `running`
/// in one of `phases`, which it returns; the events seen so far are cleared.
async fn random_in(p: &mut Client, phases: &[&str]) -> String {
    random_configured(p).await;
    p.ok("random.start", json!({})).await;
    let phases: Vec<String> = phases.iter().map(|s| s.to_string()).collect();
    let i = p
        .wait_for("the phase", LONG, |e| {
            e.topic() == "random.state"
                && e.data()["state"] == "running"
                && e.data()["phase"]
                    .as_str()
                    .is_some_and(|ph| phases.iter().any(|x| x == ph))
        })
        .await;
    let phase = p.events[i].data()["phase"].as_str().unwrap().to_owned();
    p.events.clear();
    phase
}

/// The run's end as its state gave it, and the last phase it was shown in before
/// (`since`, the one it was in when the events were cleared, when none since).
async fn random_end(p: &mut Client, since: &str) -> (Value, String) {
    let i = p
        .wait_for("the run's end", LONG, |e| {
            e.topic() == "random.state" && !e.data()["end"].is_null()
        })
        .await;
    let before = p.events[..i]
        .iter()
        .rev()
        .filter(|e| e.topic() == "random.state" && e.data()["state"] == "running")
        .find_map(|e| e.data()["phase"].as_str().map(str::to_owned))
        .unwrap_or_else(|| since.to_owned());
    (p.events[i].data()["end"].clone(), before)
}

/// The folder's log: its limit entry, and its end entry sent by the limit.
fn limit_stop_logged(folder: &std::path::Path) -> Value {
    let log = lines(&folder.join("log.jsonl"));
    let limit = log
        .iter()
        .find(|e| e["data"]["action"] == "instrument_limit")
        .unwrap_or_else(|| panic!("no limit entry: {log:?}"))
        .clone();
    assert_eq!(limit["data"]["by"], LIMIT_BY, "{limit}");
    assert_eq!(limit["data"]["stopping"], true, "{limit}");
    let ending = log
        .iter()
        .rev()
        .find(|e| e["data"]["outcome"].is_string())
        .unwrap_or_else(|| panic!("no end entry: {log:?}"));
    assert_eq!(ending["data"]["outcome"], "safe_stop", "{ending}");
    assert_eq!(ending["data"]["by"], LIMIT_BY, "{ending}");
    assert!(
        log.iter()
            .all(|e| e["data"]["by"] != "a sender the run was not told of"),
        "{log:?}"
    );
    limit
}

/// A reading past a limit stops the live simulator run with the safe stop, sent by
/// the service, and says so in the run's log and an event.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_stops_a_simulator_run_with_the_safe_stop() {
    let limited = chamber(json!({"limits": [{"reading": "temperature_c", "above": 30}]}));
    let (_svc, people, _) = service(json!([limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let phase = random_in(&mut p, &["engaged", "full_level"]).await;
    let a = p
        .ok(
            "instrument.action",
            json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": 40}}),
        )
        .await;
    assert_eq!(a["by"], "Operator (controller)", "{a}");
    let i = p
        .wait_for("the limit", LONG, |e| e.topic() == "instrument.limit")
        .await;
    let trip = p.events[i].data().clone();
    assert_eq!(trip["stopping"], true, "{trip}");
    assert!(trip["value"].as_f64().unwrap() > 30.0, "{trip}");
    assert!(trip["unreadable"].is_null(), "{trip}");
    let (end, _) = random_end(&mut p, &phase).await;
    assert_eq!(end["outcome"], "safe_stop", "{end}");
    assert!(
        end["message"]
            .as_str()
            .unwrap_or("")
            .contains("instrument crossed a limit"),
        "{end}"
    );
    let folder = last_folder(&mut p).await;
    limit_stop_logged(&folder);
    let log = lines(&folder.join("log.jsonl"));
    let action = log
        .iter()
        .find(|e| e["data"]["action"] == "instrument_action")
        .expect("the command is in the log");
    assert_eq!(action["data"]["by"], "Operator (controller)", "{action}");
    assert!(folder.join("instruments/chamber.jsonl").is_file());
}

/// The same stop during system identification: the run ends as the service's
/// limit stop, by its sender, never as a stop by a sender it was not told of.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_during_system_identification_is_the_services_limit_stop() {
    // Quick to cross: from 20 C toward 40 C past 30 C in about 0.03 s.
    let limited = chamber(json!({"tau_s": 0.05, "period_s": 0.05,
                                 "limits": [{"reading": "temperature_c", "above": 30}]}));
    let (_svc, people, _) = service(json!([limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let phase = random_in(&mut p, &["sysid"]).await;
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": 40}}),
    )
    .await;
    let i = p
        .wait_for("the limit", LONG, |e| e.topic() == "instrument.limit")
        .await;
    assert_eq!(p.events[i].data()["stopping"], true);
    let (end, phase) = random_end(&mut p, &phase).await;
    assert!(
        matches!(phase.as_str(), "sysid" | "coherence_gate"),
        "stopped in {phase}, not in identification"
    );
    assert_eq!(end["outcome"], "safe_stop", "{end}");
    let folder = last_folder(&mut p).await;
    limit_stop_logged(&folder);
}

/// A limit nobody can read is not a limit: the limited chamber failing stops the
/// run (fail closed, the default), by the same sender, saying why.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_that_cannot_be_read_stops_the_run() {
    let limited = chamber(json!({"limits": [{"reading": "temperature_c", "above": 30}]}));
    let (_svc, people, _) = service(json!([limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let phase = random_in(&mut p, &["engaged", "full_level"]).await;
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "fail"}),
    )
    .await;
    let i = p
        .wait_for("the limit", LONG, |e| e.topic() == "instrument.limit")
        .await;
    let trip = p.events[i].data().clone();
    assert_eq!(trip["stopping"], true, "{trip}");
    assert!(trip["value"].is_null(), "{trip}");
    assert!(
        trip["unreadable"]
            .as_str()
            .unwrap_or("")
            .contains("of the last 5 samples failed"),
        "{trip}"
    );
    let (end, _) = random_end(&mut p, &phase).await;
    assert_eq!(end["outcome"], "safe_stop", "{end}");
    let folder = last_folder(&mut p).await;
    let limit = limit_stop_logged(&folder);
    assert!(
        limit["text"]
            .as_str()
            .unwrap_or("")
            .contains("cannot be read"),
        "{limit}"
    );
}

/// `on_fault: "warn"`: the unreadable limit is said, in the event and the log, and
/// the run goes on.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn on_fault_warn_says_so_and_the_run_goes_on() {
    let limited = chamber(json!({"on_fault": "warn",
                                 "limits": [{"reading": "temperature_c", "above": 30}]}));
    let (_svc, people, _) = service(json!([limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let listed = p.ok("instrument.list", json!({})).await;
    assert_eq!(listed["instruments"][0]["on_fault"], "warn", "{listed}");
    let phase = random_in(&mut p, &["engaged", "full_level"]).await;
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "fail"}),
    )
    .await;
    let i = p
        .wait_for("the limit", LONG, |e| e.topic() == "instrument.limit")
        .await;
    let trip = p.events[i].data().clone();
    assert_eq!(trip["stopping"], false, "{trip}");
    tokio::time::sleep(Duration::from_secs(2)).await;
    let st = p.ok("random.state", json!({})).await;
    assert_eq!(st["state"], "running", "the run goes on: {st}");
    p.ok("random.stop", json!({})).await;
    let (end, _) = random_end(&mut p, &phase).await;
    assert_eq!(end["outcome"], "operator_stop", "{end}");
    let folder = last_folder(&mut p).await;
    let log = lines(&folder.join("log.jsonl"));
    let warned = log
        .iter()
        .find(|e| e["data"]["action"] == "instrument_limit")
        .unwrap_or_else(|| panic!("no limit entry: {log:?}"));
    assert_eq!(warned["data"]["stopping"], false, "{warned}");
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

/// An agent may list and read the instruments at Observe; a command needs the seat
/// at Run level. A person needs the seat too.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_below_run_level_is_refused_an_action() {
    let (_svc, people, agents) = service(json!([chamber(json!({}))])).await;
    let mut p = Client::connect(people).await;
    let mut other = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    claimed(&mut p).await;
    let cmd = json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": 22}});
    let e = a.refused("instrument.action", cmd.clone()).await;
    assert_eq!(e["reason"], "not_controller", "without the seat: {e}");
    let e = other.refused("instrument.action", cmd.clone()).await;
    assert_eq!(
        e["reason"], "not_controller",
        "a person without the seat: {e}"
    );
    connected(&mut p).await;
    for level in [0, 1, 2] {
        p.ok(
            "seat.hand_off",
            json!({"to": AGENT, "level": level, "scope": "until_taken_back", "stop_on": []}),
        )
        .await;
        a.ok("instrument.list", json!({})).await;
        a.ok("instrument.read", json!({"instrument": "chamber"}))
            .await;
        let e = a.refused("instrument.action", cmd.clone()).await;
        assert_eq!(e["reason"], "level_too_low", "level {level}: {e}");
        p.ok("seat.take_back", json!({})).await;
    }
    let st = p
        .ok("instrument.read", json!({"instrument": "chamber"}))
        .await;
    assert_eq!(
        st["readings"]["setpoint_c"], 20.0,
        "no command went through: {st}"
    );
    p.ok(
        "seat.hand_off",
        json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []}),
    )
    .await;
    let r = a.ok("instrument.action", cmd).await;
    assert_eq!(r["answer"]["setpoint_c"], 22.0, "{r}");
    assert_eq!(r["by"], format!("{AGENT} (agent)"), "{r}");
    let e = a
        .refused(
            "instrument.action",
            json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": "hot"}}),
        )
        .await;
    assert_eq!(e["reason"], "bad_command", "{e}");
    let e = a
        .refused(
            "instrument.action",
            json!({"instrument": "oven", "command": "set_temperature"}),
        )
        .await;
    assert_eq!(e["reason"], "unknown_instrument", "{e}");
    p.ok("seat.take_back", json!({})).await;
}

/// An instrument whose driver this build does not have (VISA) is left out and
/// listed with why; without limits it does not hold runs, with limits it does,
/// by name. A list that cannot be used is not used at all, says why, and arms no run.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_that_is_not_live_or_a_bad_list_refuses_arming() {
    let visa = json!({"name": "gpib_dmm", "driver": "visa", "resource": "GPIB0::5::INSTR"});
    let (_svc, people, _) = service(json!([chamber(json!({})), visa.clone()])).await;
    let mut p = Client::connect(people).await;
    let listed = p.ok("instrument.list", json!({})).await;
    assert_eq!(
        listed["instruments"].as_array().unwrap().len(),
        1,
        "{listed}"
    );
    assert_eq!(listed["problems"][0]["instrument"], "gpib_dmm", "{listed}");
    assert!(
        listed["problems"][0]["message"]
            .as_str()
            .unwrap()
            .contains("not available"),
        "{listed}"
    );
    claimed(&mut p).await;
    random_configured(&mut p).await;
    p.ok("random.start", json!({})).await;
    p.ok("random.stop", json!({})).await;

    // The same instrument with a limit: its limit is not live, so no run is armed.
    let mut limited = visa;
    limited["limits"] = json!([{"reading": "volts", "above": 5}]);
    let (_svc, people, _) = service(json!([chamber(json!({})), limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    random_configured(&mut p).await;
    for method in ["random.start", "random.arm"] {
        let e = p.refused(method, json!({})).await;
        assert_eq!(e["reason"], "instrument_limits_not_live", "{method}: {e}");
        assert!(
            e["message"].as_str().unwrap_or("").contains("gpib_dmm"),
            "{e}"
        );
    }
    let st = p.ok("random.state", json!({})).await;
    assert_ne!(st["state"], "running", "{st}");

    let opts = options(
        no_driver(),
        4.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    std::fs::create_dir_all(&opts.data_root).unwrap();
    let bad = json!({"format": "hertzforge-instruments/1",
                     "instruments": [{"name": "chamber", "driver": "modbus"}]});
    assert!(Schema::load().check(&bad, Some("instrumentList")).is_err());
    std::fs::write(opts.data_root.join("instruments.json"), bad.to_string()).unwrap();
    let svc = Service::with_options(opts);
    let e = svc.start_instruments().unwrap_err();
    assert!(e.contains("is not used"), "{e}");
    let mut q = Client::connect(serve(svc.clone()).await).await;
    let listed = q.ok("instrument.list", json!({})).await;
    assert_eq!(listed["instruments"], json!([]), "{listed}");
    assert!(listed["problems"][0]["instrument"].is_null(), "{listed}");
    // With no instruments, a sequence that names one is refused at validation.
    let seq = sequence(
        "no chamber",
        json!([set(25.0), {"step": "run", "module": "random",
                                                        "setup": short(1.0)}]),
    );
    let v = q.ok("sequence.validate", json!({ "sequence": seq })).await;
    assert_eq!(v["valid"], false, "{v}");
    // And no run is armed: whatever limits the list declares cannot be known.
    claimed(&mut q).await;
    random_configured(&mut q).await;
    let e = q.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "instrument_limits_not_live", "{e}");
    assert!(
        e["message"]
            .as_str()
            .unwrap_or("")
            .contains("instrument list"),
        "{e}"
    );
}

/// A chamber already over its limit before a run: no run is armed or started,
/// by name, until it is back inside.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn no_run_starts_while_the_chamber_is_over_its_limit() {
    let limited = chamber(json!({"tau_s": 0.05, "period_s": 0.05,
                                 "limits": [{"reading": "temperature_c", "above": 30}]}));
    let (_svc, people, _) = service(json!([limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    random_configured(&mut p).await;
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": 40}}),
    )
    .await;
    let i = p
        .wait_for("the limit", LONG, |e| e.topic() == "instrument.limit")
        .await;
    assert_eq!(p.events[i].data()["stopping"], false, "nothing was live");
    // Well after the edge, the trip still stands.
    tokio::time::sleep(Duration::from_millis(500)).await;
    for method in ["random.start", "random.arm"] {
        let e = p.refused(method, json!({})).await;
        assert_eq!(e["reason"], "instrument_limit", "{method}: {e}");
        assert!(
            e["message"].as_str().unwrap_or("").contains("chamber"),
            "{e}"
        );
        assert_eq!(e["detail"]["limits"][0]["instrument"], "chamber", "{e}");
    }
    let st = p.ok("random.state", json!({})).await;
    assert_ne!(st["state"], "running", "{st}");
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": 20}}),
    )
    .await;
    starts_again(&mut p).await;
}

/// A chamber that cannot be read before a run: no run is armed or started, by
/// name, until it is read again.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn no_run_starts_while_the_chamber_cannot_be_read() {
    let limited = chamber(json!({"period_s": 0.05,
                                 "limits": [{"reading": "temperature_c", "above": 30}]}));
    let (_svc, people, _) = service(json!([limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    random_configured(&mut p).await;
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "fail"}),
    )
    .await;
    p.wait_for("the limit", LONG, |e| e.topic() == "instrument.limit")
        .await;
    tokio::time::sleep(Duration::from_millis(500)).await;
    let e = p.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "instrument_limit", "{e}");
    assert!(
        e["message"]
            .as_str()
            .unwrap_or("")
            .contains("cannot be read"),
        "{e}"
    );
    assert!(e["detail"]["limits"][0]["unreadable"].is_string(), "{e}");
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "recover"}),
    )
    .await;
    starts_again(&mut p).await;
}

/// A trip that stands stops a run that becomes live after its edge: with the arm
/// gate set aside, a run started over the limit is stopped by the service's limit.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_standing_trip_stops_a_run_that_becomes_live() {
    let limited = chamber(json!({"tau_s": 0.05, "period_s": 0.05,
                                 "limits": [{"reading": "temperature_c", "above": 30}]}));
    let (svc, people, _) = service(json!([limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    random_configured(&mut p).await;
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": 40}}),
    )
    .await;
    p.wait_for("the limit", LONG, |e| e.topic() == "instrument.limit")
        .await;
    tokio::time::sleep(Duration::from_millis(300)).await;
    svc.set_instrument_gate_for_tests(false);
    p.events.clear();
    p.ok("random.start", json!({})).await;
    let i = p
        .wait_for("the standing limit", LONG, |e| {
            e.topic() == "instrument.limit" && e.data()["stopping"] == true
        })
        .await;
    assert!(p.events[i].data()["value"].as_f64().unwrap() > 30.0);
    let (end, _) = random_end(&mut p, "").await;
    assert_eq!(end["outcome"], "safe_stop", "{end}");
    let folder = last_folder(&mut p).await;
    limit_stop_logged(&folder);
}

/// The station's bounds on a command's argument: listed, refused outside over the
/// wire, and an action step or hook the instrument would refuse is refused when the
/// sequence is validated, by name.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn bounds_and_bad_actions_are_refused_by_name() {
    let bounded = chamber(json!({"bounds": {"set_temperature": {"c": {"min": -40, "max": 70}}}}));
    let (_svc, people, _) = service(json!([bounded])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let listed = p.ok("instrument.list", json!({})).await;
    let cmd = listed["instruments"][0]["commands"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["name"] == "set_temperature")
        .unwrap()
        .clone();
    assert_eq!(
        cmd["bounds"]["c"],
        json!({"min": -40.0, "max": 70.0}),
        "{cmd}"
    );
    let e = p
        .refused(
            "instrument.action",
            json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": 150}}),
        )
        .await;
    assert_eq!(e["reason"], "bad_command", "{e}");
    let st = p
        .ok("instrument.read", json!({"instrument": "chamber"}))
        .await;
    assert_eq!(st["readings"]["setpoint_c"], 20.0, "nothing was sent: {st}");
    p.ok(
        "instrument.action",
        json!({"instrument": "chamber", "command": "set_temperature", "args": {"c": 70}}),
    )
    .await;

    let run = json!({"step": "run", "module": "random", "setup": short(1.0)});
    let good = sequence("good", json!([set(25.0), run.clone()]));
    let v = p.ok("sequence.validate", json!({ "sequence": good })).await;
    assert_eq!(v["valid"], true, "{v}");
    let action = |command: &str, args: Value| json!({"step": "action", "instrument": "chamber", "command": command, "args": args});
    for (bad, why) in [
        (action("set_temperature", json!({"c": 150})), "70"),
        (
            action("set_temperature", json!({"c": "hot"})),
            "set_temperature",
        ),
        (action("set_temperature", json!({})), "set_temperature"),
        (action("explode", json!({})), "explode"),
    ] {
        let seq = sequence("bad", json!([bad, run.clone()]));
        let v = p.ok("sequence.validate", json!({ "sequence": seq })).await;
        assert_eq!(v["valid"], false, "{v}");
        let pr = &v["problems"][0];
        assert_eq!(pr["reason"], "bad_action", "{v}");
        assert_eq!(pr["step"], 0, "{v}");
        assert!(pr["message"].as_str().unwrap().contains(why), "{why}: {v}");
    }
    let hook = json!({"at": "run_end", "do": {"instrument": "chamber",
                      "command": "set_temperature", "args": {"c": -60}}});
    let mut hooked = run.clone();
    hooked["hooks"] = json!([hook.clone()]);
    let seq = sequence("bad hook", json!([hooked]));
    let v = p.ok("sequence.validate", json!({ "sequence": seq })).await;
    assert_eq!(v["problems"][0]["reason"], "bad_action", "{v}");
    assert_eq!(v["problems"][0]["step"], 0, "{v}");
    let mut seq = sequence("bad series hook", json!([run]));
    seq["hooks"] = json!([{"at": "series_start", "do": hook["do"].clone()}]);
    let v = p.ok("sequence.validate", json!({ "sequence": seq })).await;
    assert_eq!(v["problems"][0]["reason"], "bad_action", "{v}");
    assert!(v["problems"][0]["step"].is_null(), "{v}");
}

/// A wait_for is checked whole when the sequence is validated: its condition's
/// form and types, a reading the instrument gives, and its timeout.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_malformed_wait_for_is_refused_at_validation_by_name() {
    let (_svc, people, _) = service(json!([chamber(json!({}))])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let run = json!({"step": "run", "module": "random", "setup": short(1.0)});
    let wait = |condition: Value| {
        json!({"step": "wait_for", "instrument": "chamber", "timeout_s": 5,
               "condition": condition})
    };
    let good = sequence("good", json!([at_25(1.0, 5.0), run.clone()]));
    let v = p.ok("sequence.validate", json!({ "sequence": good })).await;
    assert_eq!(v["valid"], true, "{v}");
    for (condition, what) in [
        (
            json!({"reading": "humidity_pct", "target": 25, "band": 1}),
            "gives no reading",
        ),
        (
            json!({"reading": "temperature_c", "target": 25, "band": "1"}),
            "target",
        ),
        (json!({"reading": "temperature_c", "target": 25}), "target"),
        (
            json!({"reading": "temperature_c", "min": 30, "max": 20}),
            "min",
        ),
        (
            json!({"reading": "temperature_c", "target": 25, "band": 1, "hold_s": -1}),
            "hold_s",
        ),
        (
            json!({"reading": "temperature_c", "target": 25, "band": 1, "hold_s": "1"}),
            "hold_s",
        ),
        (json!({"target": 25, "band": 1}), "reading"),
        (
            json!({"reading": "temperature_c", "target": 25, "band": 1, "at_c": 3}),
            "at_c",
        ),
    ] {
        let seq = sequence("bad", json!([wait(condition.clone()), run.clone()]));
        let v = p.ok("sequence.validate", json!({ "sequence": seq })).await;
        assert_eq!(v["valid"], false, "{condition}: {v}");
        let problem = &v["problems"][0];
        assert_eq!(problem["reason"], "bad_condition", "{condition}: {v}");
        assert_eq!(problem["step"], 0, "{v}");
        assert!(
            problem["message"].as_str().unwrap().contains(what),
            "{condition}: {problem}"
        );
    }
    // A wait with no timeout is refused as a step, before any instrument is asked.
    let mut no_timeout = at_25(1.0, 5.0);
    no_timeout.as_object_mut().unwrap().remove("timeout_s");
    let seq = json!({"format": "hertzforge-sequence/1", "name": "bad",
                     "steps": [no_timeout, run]});
    let v = p.ok("sequence.validate", json!({ "sequence": seq })).await;
    assert_eq!(v["valid"], false, "{v}");
    assert_eq!(v["problems"][0]["reason"], "bad_step", "{v}");
}

/// The confirm provider and the instrument provider are both set after the
/// service's binary sets them (`start_sequence_providers`: the confirm provider,
/// then the instruments' start) and in the other order: a sequence with a confirm
/// step and a wait_for step is refused neither `no_confirm_provider` nor
/// `no_instrument_provider`, and its confirm step reaches the provider (here an
/// analysis service out of reach).
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn both_sequence_providers_stay_set_whichever_is_set_first() {
    let closed = TcpListener::bind("127.0.0.1:0")
        .await
        .unwrap()
        .local_addr()
        .unwrap();
    for binary_order in [true, false] {
        let opts = options(
            no_driver(),
            4.0,
            Duration::from_secs(30),
            Duration::from_secs(5),
        );
        std::fs::create_dir_all(&opts.data_root).unwrap();
        let list = json!({"format": "hertzforge-instruments/1",
                          "instruments": [chamber(json!({}))]});
        std::fs::write(
            opts.data_root.join("instruments.json"),
            serde_json::to_vec_pretty(&list).unwrap(),
        )
        .unwrap();
        let svc = Service::with_options(opts);
        let confirm = Arc::new(AnalysisRecipes::new(&format!("ws://{closed}/")).unwrap());
        if binary_order {
            assert_eq!(svc.start_sequence_providers(confirm), Ok(1));
        } else {
            assert_eq!(svc.start_instruments(), Ok(1));
            svc.set_confirm_provider(confirm);
        }
        let people = serve(svc.clone()).await;
        let mut p = Client::connect(people).await;
        let seq = sequence(
            "both providers",
            json!([{"step": "run", "module": "random", "setup": short(1.0)},
                   {"step": "confirm", "name": "setup.low_level_probe", "version": 1},
                   at_25(0.0, 5.0)]),
        );
        let v = p.ok("sequence.validate", json!({ "sequence": seq })).await;
        let reasons: Vec<&str> = v["problems"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| p["reason"].as_str().unwrap())
            .collect();
        assert_eq!(
            reasons,
            ["confirm_provider_unreachable"],
            "binary order {binary_order}: {v}"
        );
    }
}
