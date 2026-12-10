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
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let agents = listener.local_addr().unwrap();
    tokio::spawn(server::serve_as_agent(
        listener,
        svc.clone(),
        AgentClient::for_tests(AGENT, Level::Run),
    ));
    (svc, people, agents)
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

/// A reading past a limit stops the live simulator run with the safe stop, sent by
/// the service, and says so in the run's log and an event.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_stops_a_simulator_run_with_the_safe_stop() {
    let limited = chamber(json!({"limits": [{"reading": "temperature_c", "above": 30}]}));
    let (_svc, people, _) = service(json!([limited])).await;
    let mut p = Client::connect(people).await;
    claimed(&mut p).await;
    let long = sim_config(
        "manual",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        600.0,
    );
    p.ok("random.configure", json!({ "config": long })).await;
    p.ok("random.start", json!({})).await;
    // Under control: a stop during identification ends as a stop the run was not
    // told the sender of, whoever sends it (the Random run's own behaviour).
    p.wait_for("the loop engaged", LONG, |e| {
        e.topic() == "random.state"
            && e.data()["state"] == "running"
            && matches!(e.data()["phase"].as_str(), Some("engaged" | "full_level"))
    })
    .await;
    p.events.clear();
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
    let i = p
        .wait_for("the run's end", LONG, |e| {
            e.topic() == "random.state" && !e.data()["end"].is_null()
        })
        .await;
    let end = p.events[i].data()["end"].clone();
    assert_eq!(end["outcome"], "safe_stop", "{end}");
    let folder = last_folder(&mut p).await;
    let log = lines(&folder.join("log.jsonl"));
    let limit = log
        .iter()
        .find(|e| e["data"]["action"] == "instrument_limit")
        .unwrap_or_else(|| panic!("no limit entry: {log:?}"));
    assert_eq!(limit["data"]["by"], LIMIT_BY, "{limit}");
    let action = log
        .iter()
        .find(|e| e["data"]["action"] == "instrument_action")
        .expect("the command is in the log");
    assert_eq!(action["data"]["by"], "Operator (controller)", "{action}");
    let ending = log
        .iter()
        .rev()
        .find(|e| e["data"]["outcome"] == "safe_stop")
        .unwrap_or_else(|| panic!("no end entry: {log:?}"));
    assert_eq!(ending["data"]["by"], LIMIT_BY, "{ending}");
    assert!(folder.join("instruments/chamber.jsonl").is_file());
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
/// listed with why; a list that cannot be used is not used at all, and says why.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn visa_is_left_out_and_a_bad_list_is_not_used() {
    let visa = json!({"name": "gpib_dmm", "driver": "visa", "resource": "GPIB0::5::INSTR"});
    let (_svc, people, _) = service(json!([chamber(json!({})), visa])).await;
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
}
