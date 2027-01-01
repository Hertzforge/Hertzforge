//! The agent seat's review fixes over real loopback WebSockets, on the simulator
//! (schema/PROTOCOL.md, "Agent Seat"): a law import through `laws.check`, every
//! module's protected settings, the channel table's protected fields, the station,
//! paths an agent writes to, the reference stores, the warning and hold stop
//! conditions at call time, and a run scope that ends with its run.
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
    let (svc, people, agents, _) = service_in().await;
    (svc, people, agents)
}

/// As [`service`], with the service's data root (made).
async fn service_in() -> (Arc<Service>, SocketAddr, SocketAddr, std::path::PathBuf) {
    let opts = options(
        no_driver(),
        4.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let root = opts.data_root.clone();
    std::fs::create_dir_all(&root).unwrap();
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
    (svc, people, agents, root)
}

fn manual(full_level_s: f64) -> Value {
    sim_config(
        "manual",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        full_level_s,
    )
}

async fn configured(p: &mut Client, config: &Value) -> Value {
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    p.ok("random.configure", json!({ "config": config })).await
}

/// The agent asks for a run of `module`, the person marks the setup ready and approves.
async fn approved(p: &mut Client, a: &mut Client, module: &str) {
    let r = a
        .ok("seat.request", json!({"kind": "run", "module": module}))
        .await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
}

async fn hand_off(p: &mut Client, level: u8, scope: &str, stop_on: Value) {
    p.ok(
        "seat.hand_off",
        json!({"to": AGENT, "level": level, "scope": scope, "stop_on": stop_on}),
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

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn laws_check_with_a_path_is_refused_to_an_agent_in_every_route() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back", json!([])).await;
    let before = a.ok("laws.list", json!({})).await;
    // The gate refuses before any route reads the file.
    let path = "/tmp/hertzforge-agent-seat-law.wasm";
    // One gate for every module's route: the plain form and each role form.
    for params in [
        json!({"path": path}),
        json!({"path": path, "mimo_mixed": "floor"}),
        json!({"path": path, "mixed": "floor"}),
        json!({"path": path, "world": "mimo"}),
    ] {
        let e = a.refused("laws.check", params.clone()).await;
        assert_eq!(e["reason"], "person_only", "{params}: {e}");
        assert_eq!(e["detail"]["param"], "path");
    }
    assert_eq!(
        a.ok("laws.list", json!({})).await,
        before,
        "nothing was imported"
    );
    p.ok("seat.take_back", json!({})).await;
    p.ok("random.abort", json!({})).await;
}

/// One protected field per module, as an agent at level 2 would set it: refused
/// `protected_setting`, naming it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_modules_protected_fields_are_refused_to_an_agent() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 2, "until_taken_back", json!([])).await;
    let cases: &[(&str, &str, Value, &str)] = &[
        (
            "random.configure",
            "config",
            json!({"control": {"max_loops_out": 50}}),
            "control.max_loops_out",
        ),
        (
            "mimo_random.setup",
            "setup",
            json!({"control": {"max_loops_out": 50}}),
            "control.max_loops_out",
        ),
        (
            "mimo_random.setup",
            "setup",
            json!({"control": {"law_misses": 50}}),
            "control.law_misses",
        ),
        (
            "mimo_random.setup",
            "setup",
            json!({"control": {"law_budget": 50}}),
            "control.law_budget",
        ),
        (
            "shock.configure",
            "config",
            json!({"control": {"divergence_pulses": 50}}),
            "control.divergence_pulses",
        ),
        (
            "srs.configure",
            "config",
            json!({"control": {"law_misses": 50}}),
            "control.law_misses",
        ),
        (
            "mimo_shock.configure",
            "config",
            json!({"control": {"divergence_pulses": 50}}),
            "control.divergence_pulses",
        ),
        (
            "mimo_shock.configure",
            "config",
            json!({"control": {"divergence_drive_ratio": 50}}),
            "control.divergence_drive_ratio",
        ),
        (
            "mimo_shock.configure",
            "config",
            json!({"control": {"first_drive_ratio": 50}}),
            "control.first_drive_ratio",
        ),
        (
            "mimo_shock.configure",
            "config",
            json!({"control": {"max_growth_db": 50}}),
            "control.max_growth_db",
        ),
        (
            "mimo_shock.configure",
            "config",
            json!({"control": {"law_misses": 50}}),
            "control.law_misses",
        ),
        (
            "mimo_sine.configure",
            "config",
            json!({"control": {"safe_stop_s": 50}}),
            "control.safe_stop_s",
        ),
        (
            "mimo_twr.configure",
            "config",
            json!({"control": {"divergence_plays": 50}}),
            "control.divergence_plays",
        ),
        (
            "mimo_mixed.configure",
            "config",
            json!({"protections": {"x": 1}}),
            "protections",
        ),
        (
            "sine.configure",
            "config",
            json!({"control": {"law_misses": 50}}),
            "control.law_misses",
        ),
        (
            "mixed.configure",
            "config",
            json!({"control": {"drive_clip_sigma": 50}}),
            "control.drive_clip_sigma",
        ),
        (
            "twr.configure",
            "config",
            json!({"control": {"divergence_plays": 50}}),
            "control.divergence_plays",
        ),
        (
            "twr.configure",
            "config",
            json!({"schedule": {"gate_pct": 90}}),
            "schedule.gate_pct",
        ),
        (
            "twr.configure",
            "config",
            json!({"schedule": {"on_gate_fail": "continue"}}),
            "schedule.on_gate_fail",
        ),
        (
            "explorer.configure",
            "config",
            json!({"slew": {"drive_db_per_s": 0.5}}),
            "slew.drive_db_per_s",
        ),
        (
            "explorer.configure",
            "config",
            json!({"sweep_max_oct_per_min": 50}),
            "sweep_max_oct_per_min",
        ),
        (
            "playback.configure",
            "config",
            json!({"ceiling_v": 50}),
            "ceiling_v",
        ),
        (
            "modal_test.configure",
            "config",
            json!({"shaker": {"range_v": 50}}),
            "shaker.range_v",
        ),
    ];
    // Every case is tried, and every one not refused is named, module by module.
    let mut missed = Vec::new();
    for (method, param, config, field) in cases {
        let mut params = serde_json::Map::new();
        params.insert((*param).into(), config.clone());
        let r = a.call(method, Value::Object(params)).await;
        let e = &r["error"];
        let named = e["reason"] == "protected_setting"
            && e["detail"]["fields"]
                .as_array()
                .is_some_and(|f| f.iter().any(|f| f == field));
        if !named {
            missed.push(format!("{method} {field}: {r}"));
        }
    }
    assert!(
        missed.is_empty(),
        "not refused as protected:\n{}",
        missed.join("\n")
    );
    p.ok("seat.take_back", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_channel_tables_protected_fields_and_the_station_are_a_persons() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back", json!([])).await;
    let table = a.ok("channels.get", json!({})).await;
    let rows = table["channels"].as_array().unwrap().clone();
    let set = |rows: Vec<Value>| json!({"revision": table["revision"], "channels": rows});
    for (key, value) in [
        ("sensitivity_mv_per_eu", json!(12.5)),
        ("enabled", json!(!rows[0]["enabled"].as_bool().unwrap())),
        (
            "role",
            json!(if rows[0]["role"] == "monitor" {
                "control"
            } else {
                "monitor"
            }),
        ),
        (
            "units",
            json!(if rows[0]["units"] == "g" {
                "m/s^2"
            } else {
                "g"
            }),
        ),
        ("range_max", json!(1.5)),
    ] {
        let mut changed = rows.clone();
        changed[0][key] = value;
        let e = a.refused("channels.set", set(changed)).await;
        assert_eq!(e["reason"], "protected_setting", "{key}: {e}");
        assert_eq!(e["detail"]["fields"], json!([format!("channels[0].{key}")]));
    }
    // A row's words are the agent's to change.
    let mut words = rows.clone();
    words[0]["description"] = json!("the top of the fixture");
    a.ok("channels.set", set(words)).await;
    // Moving between the simulator and hardware is a person's choice.
    let e = a.refused("station.select", json!({"kind": "sim"})).await;
    assert_eq!(e["reason"], "person_only");
    // So is the simulator's source, started or stopped.
    for m in ["sim.start", "sim.stop"] {
        let e = a.refused(m, json!({})).await;
        assert_eq!(e["reason"], "person_only", "{m}: {e}");
    }
    p.ok("seat.take_back", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_writes_only_under_the_data_root_and_reference_imports_are_prepare() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 2, "until_taken_back", json!([])).await;
    for path in [
        "/etc/hertzforge-identification",
        "relative/id",
        "/tmp/../etc/id",
    ] {
        let e = a
            .refused("mimo_random.identification.save", json!({"path": path}))
            .await;
        assert_eq!(e["reason"], "path_outside_data_root", "{path}: {e}");
    }
    p.ok("seat.take_back", json!({})).await;
    hand_off(&mut p, 1, "until_taken_back", json!([])).await;
    for method in ["twr.reference.import", "mimo_twr.reference.import"] {
        let e = a.refused(method, json!({"path": "/nowhere.csv"})).await;
        assert_eq!(e["reason"], "level_too_low", "{method}: {e}");
        assert_eq!(e["detail"]["needs"], 2);
    }
    p.ok("seat.take_back", json!({})).await;
}

/// A person's setup whose pre-run checks warn, handed off with `stop_on: warning`:
/// the agent's start meets the stop condition at call time.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_persons_setup_with_warnings_meets_the_warning_stop_condition_at_the_agents_start() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    let answer = configured(&mut p, &manual(0.0)).await;
    let warned = [&answer["warnings"], &answer["validation"]["warnings"]]
        .iter()
        .any(|w| w.as_array().is_some_and(|l| !l.is_empty()));
    assert!(warned, "the setup warns: {answer}");
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back", json!(["warning"])).await;
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "stop_condition", "{e}");
    assert_eq!(e["detail"]["condition"], "warning");
    p.wait_for("seat.attention", LONG, |e| {
        e.topic() == "seat.attention" && e.data()["condition"] == "warning"
    })
    .await;
    let st = p.ok("random.state", json!({})).await;
    assert_ne!(st["state"], "running", "nothing started: {st}");
    p.ok("seat.take_back", json!({})).await;
}

/// A run scope ends when its run ends, even before the clock's next tick: the
/// agent's next start right after its own abort finds the seat gone.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_scope_ends_at_its_runs_end_and_the_log_says_so() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "run", json!([])).await;
    approved(&mut p, &mut a, "random").await;
    a.ok("random.start", json!({})).await;
    a.ok("random.abort", json!({})).await;
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(
        e["reason"], "not_controller",
        "the scope ended with the run: {e}"
    );
    let s = p.ok("session.state", json!({})).await;
    assert_eq!(s["role"], "controller");
    assert!(s.get("holder_kind").is_none(), "{s}");
    let log = p.ok("random.log", json!({"since": 0})).await;
    let noted = log["entries"].as_array().unwrap().iter().any(|e| {
        e["text"]
            .as_str()
            .is_some_and(|t| t.contains("run scope ended; the seat returns to Operator"))
    });
    assert!(noted, "the run's log says the scope ended: {log}");
}

/// The stop condition `hold`, at call time: the agent's run verb at a review hold
/// is refused however soon after the hold it comes.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_review_hold_meets_the_hold_stop_condition_at_call_time() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    let mut held = manual(600.0);
    held["control"]["review_after_sysid"] = json!(true);
    configured(&mut p, &held).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back", json!(["hold"])).await;
    approved(&mut p, &mut a, "random").await;
    a.ok("random.start", json!({})).await;
    loop {
        let st = a.ok("random.state", json!({})).await;
        if st["state"] == "review" {
            break;
        }
        assert_ne!(st["state"], "finished", "the run passed its hold: {st}");
    }
    let e = a.refused("random.proceed", json!({})).await;
    assert_eq!(e["reason"], "stop_condition", "{e}");
    assert_eq!(e["detail"]["condition"], "hold");
    p.ok("seat.take_back", json!({})).await;
    p.ok("random.abort", json!({})).await;
}

/// `params` with `value` at the dotted member path `at`.
fn params_at(at: &str, value: &str) -> Value {
    let mut v = json!({});
    let mut cur = &mut v;
    let parts: Vec<&str> = at.split('.').collect();
    for k in &parts[..parts.len() - 1] {
        cur[*k] = json!({});
        cur = &mut cur[*k];
    }
    cur[parts[parts.len() - 1]] = json!(value);
    v
}

/// Every file or folder member an agent can send, in each form that leaves the data
/// root, is refused `path_outside_data_root`; one inside it passes the gate.
async fn every_path_form(form: &str) {
    let (_svc, people, agents, root) = service_in().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back", json!([])).await;
    // Each form its own folder: the forms run in parallel.
    let outside =
        std::env::temp_dir().join(format!("sds-seat-outside-{}-{form}", std::process::id()));
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(outside.join("key.txt"), "secret").unwrap();
    let path = match form {
        "absolute" => outside.join("key.txt"),
        "dotdot" => root
            .join("..")
            .join(outside.file_name().unwrap())
            .join("key.txt"),
        #[cfg(unix)]
        "dangling" => {
            // A link inside the root to a file not yet written outside it.
            let link = root.join("x.json");
            let _ = std::fs::remove_file(&link);
            std::os::unix::fs::symlink(outside.join("new.json"), &link).unwrap();
            link
        }
        #[cfg(unix)]
        "spaced" => {
            // A link out of the root, named with a space after it, which some requests
            // leave off before they read the file.
            let link = root.join("x.txt");
            let _ = std::fs::remove_file(&link);
            std::os::unix::fs::symlink(outside.join("key.txt"), &link).unwrap();
            root.join("x.txt ")
        }
        #[cfg(unix)]
        _ => {
            let link = root.join("out");
            let _ = std::fs::remove_file(&link);
            std::os::unix::fs::symlink(&outside, &link).unwrap();
            link.join("key.txt")
        }
        #[cfg(not(unix))]
        _ => unreachable!("the symlink forms are tested on Unix"),
    };
    let path = path.to_str().unwrap().to_owned();
    let mut missed = Vec::new();
    for (method, member) in sds_control::seat_protected::PATH_FORMS {
        let want = if method.starts_with("laws.") {
            "person_only"
        } else {
            "path_outside_data_root"
        };
        let r = a.call(method, params_at(member, &path)).await;
        if r["error"]["reason"] != want {
            missed.push(format!("{method} {member}: {r}"));
        }
        // Inside the root the gate lets it through (the method may still refuse it).
        if want == "path_outside_data_root" {
            let inside = root.join("sets").join("x.json");
            let r = a
                .call(method, params_at(member, inside.to_str().unwrap()))
                .await;
            if r["error"]["reason"] == "path_outside_data_root" {
                missed.push(format!("{method} {member} inside the root: {r}"));
            }
        }
    }
    assert!(missed.is_empty(), "{form}:\n{}", missed.join("\n"));
    assert!(
        !outside.join("new.json").exists(),
        "a save through the link wrote outside the data root"
    );
    // Nothing the agent read came back: the outside file's words are in no answer.
    assert!(
        !a.events
            .iter()
            .any(|e| e.data().to_string().contains("secret")),
        "an event carried the outside file"
    );
    let _ = std::fs::remove_dir_all(&outside);
    p.ok("seat.take_back", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_absolute_path_outside_the_data_root_is_refused_in_every_form() {
    every_path_form("absolute").await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_path_climbing_out_of_the_data_root_is_refused_in_every_form() {
    every_path_form("dotdot").await;
}

#[cfg(unix)]
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_symlink_out_of_the_data_root_is_refused_in_every_form() {
    every_path_form("symlink").await;
}

#[cfg(unix)]
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_dangling_symlink_out_of_the_data_root_is_refused_in_every_form() {
    every_path_form("dangling").await;
}

#[cfg(unix)]
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_symlink_out_of_the_data_root_with_a_space_after_it_is_refused_in_every_form() {
    every_path_form("spaced").await;
}

/// What a person did or set at this station lies in the data root too, and none of it is
/// an agent's to name, to write (`mimo_random.identification.save`, which makes the
/// folders it is given) or to read. The rest of the root is, and a person is not checked.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_names_nothing_a_person_keeps_at_the_station() {
    let (_svc, people, agents, root) = service_in().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 2, "until_taken_back", json!([])).await;
    #[allow(unused_mut)]
    let mut kept = vec![
        "station/saves/x",
        "STATION/Saves/x",
        "simulate/station/saves/x",
        "laws",
        "channel_table.json",
        // The register of a stored model's holds, which a model is not stored over either.
        "model_holds/x",
        // A request may leave the space off, and some disks do the dot.
        "channel_table.json ",
        "calibration_policy.json.",
        "Laws ./x",
        "work/Bracket.0a1b2c3d.recovery.hforge ",
        "work/Bracket.0a1b2c3d.recovery.hforge",
    ];
    #[cfg(unix)]
    {
        // Links inside the root that lead there, one by a `..` in its target.
        std::fs::create_dir_all(root.join("sets")).unwrap();
        std::os::unix::fs::symlink(root.join("station"), root.join("link")).unwrap();
        std::os::unix::fs::symlink("../station", root.join("sets/up")).unwrap();
        kept.extend(["link/saves/x", "sets/up/saves/x"]);
    }
    let mut missed = Vec::new();
    for (method, member) in sds_control::seat_protected::PATH_FORMS {
        if method.starts_with("laws.") {
            continue; // a person's alone, whatever the path
        }
        for name in &kept {
            let path = root.join(name).to_str().unwrap().to_owned();
            let r = a.call(method, params_at(member, &path)).await;
            let e = &r["error"];
            if e["reason"] != "station_folder"
                || e["detail"] != json!({"method": method, "param": member, "path": path})
            {
                missed.push(format!("{method} {name}: {r}"));
            }
        }
        let open = root.join("sets").join("station");
        let r = a
            .call(method, params_at(member, open.to_str().unwrap()))
            .await;
        if ["station_folder", "path_outside_data_root"]
            .iter()
            .any(|reason| r["error"]["reason"] == *reason)
        {
            missed.push(format!("{method} elsewhere in the root: {r}"));
        }
    }
    assert!(missed.is_empty(), "{}", missed.join("\n"));
    let saved = root.join("station").join("saves").join("x");
    let e = a
        .refused("mimo_random.identification.save", json!({"path": saved}))
        .await;
    let said = e["message"].as_str().unwrap();
    assert!(
        said.contains("is in the folder where this station records what a person saved"),
        "{said}"
    );
    // A `..` in the path itself is refused before it is followed.
    let climbing = root.join("sets").join("..").join("station");
    for method in [
        "mimo_random.identification.save",
        "mimo_random.identification.load",
    ] {
        let e = a.refused(method, json!({"path": climbing})).await;
        assert_eq!(e["reason"], "path_outside_data_root", "{method}: {e}");
    }
    assert!(!root.join("station").exists(), "a refused save made it");
    p.ok("seat.take_back", json!({})).await;
    for method in [
        "mimo_random.identification.save",
        "mimo_random.identification.load",
    ] {
        let r = p.call_raw(method, json!({"path": saved})).await;
        assert_ne!(r["error"]["reason"], "station_folder", "{method}: {r}");
    }
}

/// Nor through a sequence: a run step's `setup_file`, read when the sequence is, and a
/// confirm step's folders, which its recipe reads. The rest of the root
/// is open, and a person's own sequence may name either.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agents_sequence_names_nothing_a_person_keeps_at_the_station() {
    let (_svc, people, agents, root) = service_in().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 2, "until_taken_back", json!([])).await;
    let mut setup = manual(600.0);
    setup["title"] = json!("a person's words");
    let kept = [
        "station/x.json",
        "simulate/station/x.json",
        "work/x.recovery.hforge",
    ];
    for name in kept.iter().chain(&["sets/x.json"]) {
        let file = root.join(name);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(file, setup.to_string()).unwrap();
    }
    let sequence = |steps: Value| json!({"sequence": {"format": "hertzforge-sequence/1", "name": "Two", "steps": steps}});
    let run =
        |file: &str| sequence(json!([{"step": "run", "module": "random", "setup_file": file}]));
    let judged = |folder: &str| {
        sequence(json!([
            {"step": "run", "module": "random", "setup": setup},
            {"step": "confirm", "name": "check", "inputs": {"before": folder}}
        ]))
    };
    let whole = root.join("station/x.json").to_str().unwrap().to_owned();
    let mut missed = Vec::new();
    for name in kept.iter().copied().chain([whole.as_str()]) {
        for (form, params) in [("setup_file", run(name)), ("inputs", judged(name))] {
            let r = a.call("sequence.load", params.clone()).await;
            let said = r["error"]["message"].as_str().unwrap_or("");
            if r["error"]["reason"] != "bad_sequence" || !said.contains("a person keeps") {
                missed.push(format!("load {form} {name}: {r}"));
            }
            let r = a.call("sequence.validate", params).await;
            if !r["result"]["problems"]
                .to_string()
                .contains("a person keeps")
            {
                missed.push(format!("validate {form} {name}: {r}"));
            }
        }
    }
    assert!(missed.is_empty(), "{}", missed.join("\n"));
    let loaded = a.ok("sequence.load", run("sets/x.json")).await;
    assert_eq!(loaded["valid"], true, "{loaded}");
    p.ok("seat.take_back", json!({})).await;
    for name in kept {
        let loaded = p.ok("sequence.load", run(name)).await;
        assert_eq!(loaded["valid"], true, "{name}: {loaded}");
        let loaded = p.ok("sequence.load", judged(name)).await;
        assert!(
            !loaded["problems"].to_string().contains("a person keeps"),
            "{name}: {loaded}"
        );
    }
}

/// While a virtual limit is in force, the controls it reads are a person's: an agent may
/// not reorder or re-point them in the setup, nor rename them in the table, which would
/// change what the limit limits with its own text unchanged.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_controls_a_virtual_limit_reads_are_a_persons() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    let table = p.ok("channels.get", json!({})).await;
    let row = |k: u32| {
        let drive = k > 5;
        json!({
            "index": k, "enabled": true, "description": format!("Point {k}"),
            "role": if drive { "drive" } else if k == 5 { "monitor" } else { "control" },
            "physical": null, "interface": "single_ended", "iepe_bias_v": null,
            "units": if drive { "V" } else { "g" }, "sensitivity_mv_per_eu": 100,
            "range_max": 10, "polarity": "positive", "control_group": null,
            "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
        })
    };
    p.ok(
        "channels.set",
        json!({"revision": table["revision"], "channels": (1..=9).map(row).collect::<Vec<_>>()}),
    )
    .await;
    // Four flat, independent controls.
    let freqs: Vec<f64> = (80..240).map(|k| 2.0 * f64::from(k)).collect();
    let one = [1e-4, 0.0, 0.0, 0.0, 1e-4, 0.0, 0.0, 1e-4, 0.0, 1e-4];
    let re: Vec<f64> = freqs.iter().flat_map(|_| one).collect();
    let setup = |controls: [u32; 4], limits: Value| {
        json!({
            "title": "Lean",
            "channels": {
                "controls": controls.map(|c| json!({"channel": c})),
                "drives": (6..=9).map(|d| json!({"channel": d, "ceiling_vrms": 2})).collect::<Vec<_>>(),
                "virtual_limits": limits,
            },
            "reference": {"kind": "inline", "freqs_hz": freqs, "n": 4, "re": re,
                          "im": vec![0.0; re.len()]},
            "estimation": {"fs_hz": 4096, "n_pts": 2048, "frames_per_loop": 64},
            "schedule": {"mode": "auto", "levels": [{"db": 0}], "full_level_s": 60},
            "backend": {"kind": "sim"},
        })
    };
    let lean = json!([{"label": "Lean", "weights": [1, -1, 0, 0], "ceiling": 1}]);
    p.ok(
        "mimo_random.setup",
        json!({"setup": setup([1, 2, 3, 4], lean.clone())}),
    )
    .await;
    connected(&mut p).await;
    hand_off(&mut p, 2, "until_taken_back", json!([])).await;
    let e = a
        .refused(
            "mimo_random.setup",
            json!({"setup": setup([3, 4, 1, 2], lean.clone())}),
        )
        .await;
    assert_eq!(e["reason"], "protected_setting", "{e}");
    assert_eq!(
        e["detail"]["fields"],
        json!([
            "channels.controls[0].channel",
            "channels.controls[1].channel",
            "channels.controls[2].channel",
            "channels.controls[3].channel"
        ])
    );
    // The names, by which a reference's limited motions find their channels.
    let table = a.ok("channels.get", json!({})).await;
    let rows = table["channels"].as_array().unwrap().clone();
    let set = |at: usize, key: &str, v: Value| {
        let mut rows = rows.clone();
        rows[at][key] = v;
        json!({"revision": table["revision"], "channels": rows})
    };
    for (key, v, field) in [
        ("description", json!("Point 2"), "description"),
        ("node", json!(12), "analysis.node"),
        ("direction", json!("X+"), "analysis.direction"),
    ] {
        let e = a.refused("channels.set", set(0, key, v)).await;
        assert_eq!(e["reason"], "protected_setting", "{key}: {e}");
        assert_eq!(
            e["detail"]["fields"],
            json!([format!("channels[0].{field}")])
        );
    }
    // A row no limit reads keeps its words the agent's to change.
    a.ok("channels.set", set(4, "description", json!("the top")))
        .await;
    p.ok("seat.take_back", json!({})).await;
    // With the limit taken out by a person, the order is the agent's again.
    p.ok(
        "mimo_random.setup",
        json!({"setup": setup([1, 2, 3, 4], json!([]))}),
    )
    .await;
    hand_off(&mut p, 2, "until_taken_back", json!([])).await;
    a.ok(
        "mimo_random.setup",
        json!({"setup": setup([3, 4, 1, 2], json!([]))}),
    )
    .await;
    p.ok("seat.take_back", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_cannot_confirm_a_run_above_the_test_spec() {
    let (_svc, people, agents) = service().await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    configured(&mut p, &manual(600.0)).await;
    connected(&mut p).await;
    hand_off(&mut p, 3, "until_taken_back", json!([])).await;
    for arm in ["random.arm", "sine.arm", "shock.arm", "srs.arm"] {
        let e = a.refused(arm, json!({"above_spec_confirmed": true})).await;
        assert_eq!(e["reason"], "person_only", "{arm}: {e}");
        assert_eq!(e["detail"]["param"], "above_spec_confirmed");
    }
}
