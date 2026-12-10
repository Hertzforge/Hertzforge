//! The agent seat end to end over the agent listener's real TLS, on the simulator
//! (docs/agent-seat.md; schema/PROTOCOL.md, "Agent Listener", "Agent Seat",
//! "Approvals"): an installed agent client connects through the listener the station's
//! seat setting opens, a person hands it the seat, the agent configures and asks for a
//! run, the person marks the setup ready and approves, the agent starts and the run
//! completes; the person takes the seat back. A client that is not installed is
//! refused. Turning the seat off, or removing the client, drops the agent and the seat
//! goes back to the person who handed it off. `session.state` and `session.changed`
//! carry the seat's setting (`agent_seat`).
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod agent_support;
mod support;

use agent_support::{identity, AgentCalls, Identity};
use hertzforge_station::StationBuildError;
use sds_control::agent_seat;
use sds_control::seat_setting::{self as seat, InstalledClient, SeatLive, SeatPaths, Setting};
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{options, serve, sim_config, Client};

const POLL: Duration = Duration::from_millis(100);
const WAIT: Duration = Duration::from_secs(5);
const LONG: Duration = Duration::from_secs(120);
const AGENT: &str = "bench box";

/// A station with its seat folder, its certificate, the service and the person's
/// listener, and the watch on the setting.
struct Station {
    dir: PathBuf,
    paths: SeatPaths,
    fingerprint: String,
    password_hash: String,
    service: Arc<Service>,
    person: SocketAddr,
}

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

impl Station {
    /// The station, or `None` (the test skipped, and why said) where its seat folder
    /// cannot be given a station folder's rules (Windows, not elevated).
    async fn new(tag: &str) -> Option<Station> {
        let dir = std::env::temp_dir().join(format!(
            "sds-agent-seat-tls-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        if let Err(why) = seat::secure_test_folder(&dir) {
            eprintln!("skipped: {why}");
            let _ = std::fs::remove_dir_all(&dir);
            return None;
        }
        let paths = SeatPaths::for_tests(&dir);
        let made = rcgen::generate_simple_self_signed(vec!["hertzforge-station".into()]).unwrap();
        std::fs::write(paths.cert(), made.cert.pem()).unwrap();
        std::fs::write(paths.key(), made.key_pair.serialize_pem()).unwrap();
        let mut o = options(
            FixedScanner(Err(StationBuildError::NiDriverUnavailable(
                "not installed on this test host".into(),
            ))),
            4.0,
            Duration::from_secs(30),
            Duration::from_secs(5),
        );
        std::fs::create_dir_all(&o.data_root).unwrap();
        let live = SeatLive::new();
        o.record.seat = Some(live.clone());
        let service = Service::with_options(o);
        let person = serve(service.clone()).await;
        agent_seat::spawn(paths.clone(), live, service.clone(), POLL);
        Some(Station {
            dir,
            paths,
            fingerprint: seat::fingerprint(made.cert.der()),
            password_hash: seat::hash_password("a long admin password").unwrap(),
            service,
            person,
        })
    }

    /// Write the setting and wait for the service, and its listener, to follow it.
    async fn set(&self, s: Setting) {
        seat::write_password(&self.paths, &self.password_hash).unwrap();
        seat::write(&self.paths, &s).unwrap();
        let want = seat::SeatSummary::of(Ok(Some(s)));
        let t0 = Instant::now();
        while self.service.seat_summary() != want {
            assert!(t0.elapsed() < WAIT, "the service did not read the setting");
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        tokio::time::sleep(POLL * 3).await;
    }

    fn setting(&self, enabled: bool, port: u16, clients: &[(&str, &Identity, u8)]) -> Setting {
        Setting {
            enabled,
            site_ceiling: 3,
            listen: SocketAddr::from(([127, 0, 0, 1], port)),
            clients: clients
                .iter()
                .map(|(name, id, ceiling)| InstalledClient {
                    name: (*name).into(),
                    sha256: id.fingerprint.clone(),
                    ceiling: *ceiling,
                })
                .collect(),
            password_set: true,
            walk_away: false,
            notify: Vec::new(),
        }
    }

    /// Connect as the agent box `me` through the agent listener.
    async fn agent(&self, port: u16, me: &Identity) -> Result<AgentCalls, String> {
        let (ws, hello) = agent_support::connect(&self.fingerprint, port, Some(me)).await?;
        assert_eq!(hello["protocol"], "sds/1", "{hello}");
        Ok(AgentCalls::new(ws))
    }
}

impl Drop for Station {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

/// The agent's call of `method`: its result, failing on an error.
async fn ok(a: &mut AgentCalls, method: &str, params: Value) -> Value {
    let r = a
        .call(method, params, WAIT)
        .await
        .unwrap_or_else(|| panic!("{method}: no answer"));
    assert!(r.get("error").is_none(), "{method}: {r}");
    r["result"].clone()
}

/// The agent's call of `method`, which must be refused: the error.
async fn refused(a: &mut AgentCalls, method: &str, params: Value) -> Value {
    let r = a
        .call(method, params, WAIT)
        .await
        .unwrap_or_else(|| panic!("{method}: no answer"));
    assert!(r.get("result").is_none(), "{method} should be refused: {r}");
    r["error"].clone()
}

/// Hand the seat to the agent box once its connection is seen (it connects on a
/// listener of its own, so the person's hand-off can come first).
async fn hand_off(p: &mut Client, level: u8) -> Value {
    let t0 = Instant::now();
    loop {
        let r = p
            .call_raw(
                "seat.hand_off",
                json!({"to": AGENT, "level": level, "scope": "until_taken_back", "stop_on": []}),
            )
            .await;
        if r.get("error").is_none() {
            return r["result"].clone();
        }
        assert!(
            r["error"]["reason"] == "agent_not_connected" && t0.elapsed() < WAIT,
            "{r}"
        );
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

/// A short automatic Random test: it runs to its end in a few seconds.
fn short(full_level_s: f64) -> Value {
    sim_config(
        "auto",
        json!([{"db": -6, "dwell_s": 1}, {"db": 0}]),
        full_level_s,
    )
}

/// Wait until `c`'s `session.state` has the seat held by `name` (a person).
async fn held_by(c: &mut Client, name: &str) -> Value {
    let t0 = Instant::now();
    loop {
        let s = c.ok("session.state", json!({})).await;
        if s["controller"]["name"] == name && s.get("holder_kind").is_none() {
            return s;
        }
        assert!(
            t0.elapsed() < WAIT,
            "the seat did not return to {name}: {s}"
        );
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_over_tls_runs_an_approved_test_and_the_person_takes_the_seat_back() {
    let schema = Schema::load();
    let Some(st) = Station::new("run").await else {
        return;
    };
    let bench = identity(AGENT);
    let stranger = identity("not installed");
    let port = free_port();

    // No setting file: the session is as before the seat, member for member.
    let mut p = Client::connect(st.person).await;
    let s = p.ok("session.state", json!({})).await;
    schema.assert_valid(&s, Some("sessionState"));
    let keys: Vec<&str> = s.as_object().unwrap().keys().map(String::as_str).collect();
    assert_eq!(
        keys,
        ["role", "controller", "orphan_s", "heartbeat_s", "timeout_s"],
        "{s}"
    );
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("session.release", json!({})).await;
    let changed: Vec<&Value> = p
        .events
        .iter()
        .filter(|e| e.topic() == "session.changed")
        .map(|e| e.data())
        .collect();
    assert!(!changed.is_empty());
    for d in &changed {
        assert!(d.get("agent_seat").is_none(), "{d}");
    }

    // A setting that is off: the session says so, and nothing listens for agents.
    st.set(st.setting(false, port, &[(AGENT, &bench, 3)])).await;
    let s = p.ok("session.state", json!({})).await;
    schema.assert_valid(&s, Some("sessionState"));
    assert_eq!(
        s["agent_seat"],
        json!({"enabled": false, "ceiling": 0}),
        "{s}"
    );

    st.set(st.setting(true, port, &[(AGENT, &bench, 3)])).await;
    let s = p.ok("session.state", json!({})).await;
    schema.assert_valid(&s, Some("sessionState"));
    assert_eq!(
        s["agent_seat"],
        json!({"enabled": true, "ceiling": 3}),
        "{s}"
    );
    assert!(
        p.events.iter().any(|e| e.topic() == "session.changed"
            && e.data()["agent_seat"] == json!({"enabled": true, "ceiling": 3})),
        "every screen hears the seat turned on"
    );

    // A client that is not installed is refused at the handshake.
    assert!(st.agent(port, &stranger).await.is_err());

    let mut a = st
        .agent(port, &bench)
        .await
        .expect("the installed client connects");
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    p.ok("random.configure", json!({"config": short(1.0)}))
        .await;
    let handed = hand_off(&mut p, 3).await;
    assert_eq!(handed["holder_kind"], "agent", "{handed}");
    assert_eq!(handed["level"], 3, "{handed}");

    // The agent configures (the same protected settings as the person's), and its
    // start is refused until a person approves.
    ok(&mut a, "random.configure", json!({"config": short(2.0)})).await;
    let e = refused(&mut a, "random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    let r = ok(
        &mut a,
        "seat.request",
        json!({"kind": "run", "module": "random", "note": "the short run"}),
    )
    .await;
    schema.assert_valid(&r, Some("seatRequest"));
    assert_eq!(r["agent"], AGENT);
    p.ok("seat.setup_ready", json!({})).await;
    let approved = p.ok("seat.approve", json!({"id": r["id"]})).await;
    assert_eq!(approved["request"]["state"], "approved", "{approved}");

    ok(&mut a, "random.start", json!({})).await;
    let end = p.wait_state("finished", LONG).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let mut out = Value::Null;
    for _ in 0..200 {
        out = ok(&mut a, "run.outcome", json!({"module": "random"})).await;
        if out["complete"] == true {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    assert_eq!(out["complete"], true, "{out}");
    assert_eq!(out["state"], "finished", "{out}");

    // The person takes the seat back; the agent no longer holds it.
    let back = p.ok("seat.take_back", json!({})).await;
    assert_eq!(back["role"], "controller", "{back}");
    held_by(&mut p, "Operator").await;
    let e = refused(&mut a, "random.configure", json!({"config": short(1.0)})).await;
    assert_eq!(e["reason"], "not_controller", "{e}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn turning_the_seat_off_or_removing_the_client_gives_the_seat_back_to_the_person() {
    let schema = Schema::load();
    let Some(st) = Station::new("off").await else {
        return;
    };
    let bench = identity(AGENT);
    let other = identity("other box");
    let port = free_port();
    let mut p = Client::connect(st.person).await;
    p.ok("session.claim", json!({"name": "Operator"})).await;

    // Removing the client: its connection is dropped and the seat goes back.
    st.set(st.setting(true, port, &[(AGENT, &bench, 3), ("other box", &other, 1)]))
        .await;
    let mut a = st.agent(port, &bench).await.expect("connects");
    hand_off(&mut p, 2).await;
    assert!(ok(&mut a, "session.state", json!({})).await["role"] == "controller");
    st.set(st.setting(true, port, &[("other box", &other, 1)]))
        .await;
    assert!(
        a.call("session.state", json!({}), WAIT).await.is_none(),
        "the removed client's connection is dropped"
    );
    held_by(&mut p, "Operator").await;

    // Turning the seat off: the same, and every screen hears the seat is off.
    st.set(st.setting(true, port, &[(AGENT, &bench, 3)])).await;
    let mut a = st.agent(port, &bench).await.expect("connects again");
    hand_off(&mut p, 2).await;
    assert!(ok(&mut a, "session.state", json!({})).await["role"] == "controller");
    p.events.clear();
    st.set(st.setting(false, port, &[(AGENT, &bench, 3)])).await;
    assert!(
        a.call("session.state", json!({}), WAIT).await.is_none(),
        "the agent's connection is dropped when the seat is off"
    );
    let s = held_by(&mut p, "Operator").await;
    schema.assert_valid(&s, Some("sessionState"));
    assert_eq!(
        s["agent_seat"],
        json!({"enabled": false, "ceiling": 0}),
        "{s}"
    );
    let changed: Vec<&Value> = p
        .events
        .iter()
        .filter(|e| e.topic() == "session.changed")
        .map(|e| e.data())
        .collect();
    assert!(
        changed
            .iter()
            .any(|d| d["agent_seat"] == json!({"enabled": false, "ceiling": 0})),
        "{changed:?}"
    );
    for d in &changed {
        schema.assert_valid(d, Some("sessionChanged"));
    }
}

fn row(index: u32, role: &str, description: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": description,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": if units == "V" { 1000 } else { 100 },
        "range_max": if units == "V" { 10 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// The person starts a classical shock run (eleven pulses 0.4 s apart) and, after
/// its first pulse, hands the seat to the agent box.
async fn shock_handed(p: &mut Client, a: &mut AgentCalls) -> Value {
    let cfg = json!({
        "title": "Seat Shock",
        "pulse": {"shape": "half_sine", "amplitude_g": 20, "duration_ms": 11},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "auto", "levels_db": [-12, -9, -6, -3, 0], "pulses": [2, 2, 2, 2, 3]},
        "spacing": {"cooling_s": 0.4, "settling_s": 0, "compute_s": 0},
        "identification": {"duration_s": 0.5, "nfft": 2048, "review": false},
        "limits": {"drive_vpk_ceiling": 0.5, "drive_vpk_abort": 0.8}
    });
    let run = p.ok("shock.configure", json!({"config": cfg})).await["state"]["run_id"].clone();
    p.ok("shock.start", json!({})).await;
    p.wait_for("the first pulse", LONG, |e| {
        e.topic() == "shock.state" && e.data()["run_id"] == run && e.data()["pulses"]["fired"] == 1
    })
    .await;
    hand_off(p, 3).await;
    assert!(ok(a, "session.state", json!({})).await["role"] == "controller");
    run
}

/// The run `run` was held when the agent was dropped, the seat is the person's
/// again, and the run fires on to its end.
async fn resumed_and_completed(p: &mut Client, run: &Value) {
    held_by(p, "Operator").await;
    let i = p
        .wait_for("the run's end", LONG, |e| {
            e.topic() == "shock.state"
                && e.data()["run_id"] == *run
                && e.data()["state"] == "finished"
        })
        .await;
    let end = p.events[i].data().clone();
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(end["pulses"]["fired"], 11, "{end}");
    let log = p.ok("shock.log", json!({})).await;
    let texts: Vec<&str> = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|e| e["text"].as_str())
        .collect();
    let held = texts
        .iter()
        .position(|t| *t == format!("{AGENT} (agent) left control; firing is held"));
    let back = texts
        .iter()
        .position(|t| *t == "Operator (controller) holds control; firing resumes");
    assert!(
        matches!((held, back), (Some(h), Some(b)) if h < b),
        "held, then resumed under the person: {texts:?}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_live_run_held_when_the_setting_drops_the_agent_resumes_under_the_person() {
    let Some(st) = Station::new("held").await else {
        return;
    };
    let bench = identity(AGENT);
    let port = free_port();
    let mut p = Client::connect(st.person).await;
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    let rev = p.ok("channels.get", json!({})).await["revision"].clone();
    let rows = json!([row(1, "control", "Control"), row(2, "drive", "Shaker")]);
    p.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;

    // The client removed mid-run.
    st.set(st.setting(true, port, &[(AGENT, &bench, 3)])).await;
    let mut a = st.agent(port, &bench).await.expect("connects");
    let run = shock_handed(&mut p, &mut a).await;
    st.set(st.setting(true, port, &[])).await;
    resumed_and_completed(&mut p, &run).await;

    // The seat turned off mid-run.
    st.set(st.setting(true, port, &[(AGENT, &bench, 3)])).await;
    let mut a = st.agent(port, &bench).await.expect("connects again");
    let run = shock_handed(&mut p, &mut a).await;
    st.set(st.setting(false, port, &[(AGENT, &bench, 3)])).await;
    resumed_and_completed(&mut p, &run).await;
}

/// The gate's cheap refusals come before the seat-folder check: an agent not holding
/// the seat, or naming a method the table does not class, is refused for that, and
/// the file system is looked at only for the holder, who is refused `seat_folder`
/// whatever the classified method. A read sent without the seat is still refused.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_gates_cheap_refusals_come_before_the_seat_folder_check() {
    let Some(st) = Station::new("order").await else {
        return;
    };
    let bench = identity(AGENT);
    let port = free_port();
    st.set(st.setting(true, port, &[(AGENT, &bench, 3)])).await;
    let mut p = Client::connect(st.person).await;
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    let mut a = st.agent(port, &bench).await.expect("connects");
    let inside = st.dir.join("seat.json").display().to_string();
    let configure = json!({"config": {"title": inside}});

    let e = refused(&mut a, "random.configure", configure.clone()).await;
    assert_eq!(e["reason"], "not_controller", "{e}");
    let e = refused(&mut a, "no.such_method", json!({"path": inside})).await;
    assert_eq!(e["reason"], "unclassified", "{e}");
    // A read the agent may send without the seat names a path outside the data
    // root: refused, by the data-root rule or the folder's guard.
    let e = refused(&mut a, "session.state", json!({"path": inside})).await;
    assert!(
        e["reason"] == "path_outside_data_root" || e["reason"] == "seat_folder",
        "{e}"
    );

    hand_off(&mut p, 1).await;
    for (method, params) in [
        ("random.configure", configure),
        ("random.start", json!({"path": inside})),
        ("session.state", json!({"path": inside})),
    ] {
        let e = refused(&mut a, method, params).await;
        assert_eq!(e["reason"], "seat_folder", "{method}: {e}");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn removing_the_setting_file_leaves_the_session_as_before_the_seat() {
    let Some(st) = Station::new("removed").await else {
        return;
    };
    let bench = identity(AGENT);
    let port = free_port();
    st.set(st.setting(true, port, &[(AGENT, &bench, 3)])).await;
    let mut p = Client::connect(st.person).await;
    let s = p.ok("session.state", json!({})).await;
    assert_eq!(
        s["agent_seat"],
        json!({"enabled": true, "ceiling": 3}),
        "{s}"
    );
    p.events.clear();
    std::fs::remove_file(st.paths.file()).unwrap();
    let i = p
        .wait_for("the session told", WAIT, |e| e.topic() == "session.changed")
        .await;
    assert!(
        p.events[i].data().get("agent_seat").is_none(),
        "{:?}",
        p.events[i].data()
    );
    let s = p.ok("session.state", json!({})).await;
    assert!(s.get("agent_seat").is_none(), "{s}");
}
