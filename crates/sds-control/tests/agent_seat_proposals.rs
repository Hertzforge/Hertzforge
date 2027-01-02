//! What a person decides on an agent's word, over real loopback WebSockets on the simulator
//! (schema/PROTOCOL.md, "Agent Seat", "Above the test spec" and "Proposed acts"): a run above
//! its test spec confirmed by its approval, the warnings shown with every request, a person's
//! own act proposed and carried out, and a calibration's answers given beside an agent.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::calibrate::bench::{Bench, Errors};
use sds_control::seat::Level;
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use support::schema::Schema;
use support::{options, serve, sim_config, Client};
use tokio::net::TcpListener;

const AGENT: &str = "Bench agent";

/// A service with a person in control of the simulator and an agent connected, the seat handed
/// to it at `level` once [`Rig::hand_off`] is called.
struct Rig {
    root: PathBuf,
    p: Client,
    a: Client,
}

impl Rig {
    async fn new(speed: f64) -> Rig {
        let none = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        )));
        let opts = options(none, speed, Duration::from_secs(30), Duration::from_secs(5));
        std::fs::create_dir_all(&opts.data_root).unwrap();
        let root = opts.data_root.clone();
        let svc = Service::with_options(opts);
        svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
        svc.set_calibration_bench(Some(Bench::new(Errors::default())));
        svc.start_background();
        let people = serve(svc.clone()).await;
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let agents = listener.local_addr().unwrap();
        tokio::spawn(server::serve_as_agent(
            listener,
            svc.clone(),
            AgentClient::for_tests(AGENT, Level::Run),
        ));
        let mut p = Client::connect(people).await;
        let mut a = Client::connect(agents).await;
        p.ok("session.claim", json!({"name": "Operator"})).await;
        p.ok("station.select", json!({"kind": "sim"})).await;
        a.ok("session.state", json!({})).await;
        Rig { root, p, a }
    }

    async fn hand_off(&mut self, level: u8, stop_on: Value) {
        let to = json!({"to": AGENT, "level": level, "scope": "until_taken_back",
                        "stop_on": stop_on});
        self.p.ok("seat.hand_off", to).await;
    }

    async fn log(&mut self) -> Vec<String> {
        let log = self.p.ok("random.log", json!({"since": 0})).await;
        support::log_texts(&log)
    }
}

/// A short Random test whose last level is `top` dB.
fn up_to(top: f64) -> Value {
    sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": top}]), 1.0)
}

fn reasons(list: &Value) -> Vec<&str> {
    list.as_array()
        .into_iter()
        .flatten()
        .filter_map(|w| w["reason"].as_str())
        .collect()
}

/// A person who approves a run above its test spec, the warning in front of them, has confirmed
/// it: the agent starts it, and the log says who confirmed it. The agent never can.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn approving_a_run_above_spec_confirms_it_for_the_agents_start() {
    let mut r = Rig::new(4.0).await;
    r.p.ok("random.configure", json!({"config": up_to(0.0)}))
        .await;
    r.hand_off(3, json!([])).await;
    let config = up_to(1.0);
    let q =
        r.a.ok(
            "seat.request",
            json!({"kind": "run", "module": "random", "config": config}),
        )
        .await;
    Schema::load().assert_valid(&q, Some("seatRequest"));
    let checks = &q["runs"][0]["checks"];
    assert!(
        reasons(&checks["warnings"]).contains(&"level_above_spec"),
        "the person is shown it before they answer: {q}"
    );
    r.p.ok("seat.setup_ready", json!({})).await;
    r.p.ok("seat.approve", json!({"id": q["id"]})).await;
    r.a.ok("random.configure", json!({ "config": config }))
        .await;
    let e =
        r.a.refused("random.arm", json!({"above_spec_confirmed": true}))
            .await;
    assert_eq!(e["reason"], "person_only", "{e}");
    r.a.ok("random.start", json!({})).await;
    let log = r.log().await;
    assert!(
        log.iter()
            .any(|t| t.starts_with("confirmed by Operator: This run goes to")),
        "{log:?}"
    );
    r.p.ok("random.abort", json!({})).await;
}

/// Without an approval that showed it, a run above spec is refused to the agent, and going past
/// the shaker's ratings is never the agent's to accept.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_accepts_neither_a_level_above_spec_nor_the_shakers_ratings() {
    let mut r = Rig::new(4.0).await;
    r.p.ok("random.configure", json!({"config": up_to(1.0)}))
        .await;
    r.hand_off(3, json!([])).await;
    for module in [
        "random",
        "sine",
        "shock",
        "srs",
        "twr",
        "mixed",
        "mimo_sine",
        "mimo_twr",
    ] {
        let e =
            r.a.refused(
                &format!("{module}.arm"),
                json!({"override_ack": "The owner accepts it."}),
            )
            .await;
        assert_eq!(e["reason"], "person_only", "{module}: {e}");
        assert_eq!(e["detail"]["param"], "override_ack", "{module}: {e}");
    }
    let e = r.a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
}

/// What a setup's own check says is shown with every request: for a setup the request carries,
/// for the one configured now, and on the channel table the request carries.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_request_shows_what_its_setups_check_says() {
    let mut r = Rig::new(4.0).await;
    r.p.ok("random.configure", json!({"config": up_to(1.0)}))
        .await;
    r.hand_off(3, json!([])).await;
    let ask = |body: Value| {
        let mut q = json!({"kind": "run", "module": "random"});
        q.as_object_mut()
            .unwrap()
            .extend(body.as_object().unwrap().clone());
        q
    };
    let q = r.a.ok("seat.request", ask(json!({}))).await;
    let c = &q["runs"][0]["checks"];
    assert!(reasons(&c["warnings"]).contains(&"level_above_spec"), "{q}");
    // At the spec: nothing of the kind, and nothing that would refuse it.
    let q =
        r.a.ok("seat.request", ask(json!({"config": up_to(0.0)})))
            .await;
    let c = &q["runs"][0]["checks"];
    assert!(
        !reasons(&c["warnings"]).contains(&"level_above_spec"),
        "{q}"
    );
    assert!(c.get("errors").is_none(), "{q}");
    // On the table it carries, which has no control gauge: judged on that one, not on today's.
    let now = r.a.ok("channels.get", json!({})).await;
    let mut rows = now["channels"].clone();
    rows[0]["role"] = json!("monitor");
    let table = json!({"revision": now["revision"], "channels": rows});
    let q =
        r.a.ok(
            "seat.request",
            ask(json!({"config": up_to(0.0), "table": table})),
        )
        .await;
    let c = &q["runs"][0]["checks"];
    assert!(c["errors"].as_array().is_some_and(|e| !e.is_empty()), "{q}");
    // Asking changed neither the table nor the setup.
    let after = r.a.ok("channels.get", json!({})).await;
    assert_eq!(after["revision"], now["revision"]);
    // A setup that cannot be read at all says so, and is still the person's to answer.
    let q =
        r.a.ok("seat.request", ask(json!({"config": {"title": "Empty"}})))
            .await;
    let c = &q["runs"][0]["checks"];
    assert!(c["errors"].as_array().is_some_and(|e| !e.is_empty()), "{q}");
}

/// A person's own act, proposed: refused to the agent, carried out as the person's once they
/// approve it, with the seat left where it is. It needs no Gate 2 and runs under a met stop
/// condition's level 2.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_proposed_act_is_carried_out_as_the_persons_own() {
    let schema = Schema::load();
    let mut r = Rig::new(4.0).await;
    r.hand_off(2, json!([])).await;
    let params = json!({"kind": "sim"});
    let e = r.a.refused("station.select", params.clone()).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    assert!(
        e["message"].as_str().unwrap().contains("seat.request"),
        "{e}"
    );
    let propose = |method: &str, params: Value| json!({"kind": "act", "method": method, "params": params, "note": "for the next test"});
    let q =
        r.a.ok("seat.request", propose("station.select", params.clone()))
            .await;
    schema.assert_valid(&q, Some("seatRequest"));
    assert_eq!(q["act"]["method"], "station.select", "{q}");
    assert_eq!(q["act"]["params"], params, "{q}");
    assert_eq!(q["act"]["result"], Value::Null, "{q}");
    let e = r.a.refused("seat.approve", json!({"id": q["id"]})).await;
    assert_eq!(e["reason"], "person_only", "{e}");

    let done = r.p.ok("seat.approve", json!({"id": q["id"]})).await;
    schema.assert_valid(&done, Some("seatApproved"));
    assert_eq!(done["by"], "Operator", "{done}");
    assert_eq!(
        done["request"]["act"]["result"]["selected"]["kind"], "sim",
        "{done}"
    );
    let s = r.a.ok("session.state", json!({})).await;
    assert_eq!(s["role"], "controller", "the agent keeps the seat: {s}");
    assert!(
        s["requests"].as_array().is_none_or(Vec::is_empty),
        "it is answered once: {s}"
    );
    // The person carried out that one act: nothing else is theirs while the agent holds the seat.
    let e = r.p.refused("station.select", params).await;
    assert_eq!(e["reason"], "not_controller", "{e}");

    // What a person does with their own hand is not proposed, nor is a name put in their mouth.
    for (method, params) in [
        ("series.sign", json!({})),
        ("series.start", json!({})),
        ("calibrate.confirm", json!({})),
        ("seat.hand_off", json!({})),
        ("random.arm", json!({"override_ack": "within margin"})),
        ("random.start", json!({})),
        ("mimo_shock.proceed", json!({})),
    ] {
        let e = r.a.refused("seat.request", propose(method, params)).await;
        assert_eq!(e["reason"], "not_proposable", "{method}: {e}");
    }
    let named = json!({"reason": "It drifted", "operator": "Operator"});
    let e =
        r.a.refused("seat.request", propose("random.model.acknowledge", named))
            .await;
    assert_eq!(e["detail"]["param"], "params.operator", "{e}");
}

/// An act its method refuses is not lost, and a file is used only as the person was shown it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_refused_act_waits_and_a_changed_file_is_not_used() {
    let mut r = Rig::new(4.0).await;
    r.hand_off(3, json!([])).await;
    let file = r.root.join("law.wasm");
    std::fs::write(&file, b"not a law").unwrap();
    let path = file.canonicalize().unwrap().display().to_string();
    let law = json!({"kind": "act", "method": "laws.import", "params": {"path": path}});
    let q = r.a.ok("seat.request", law).await;
    let sha = q["act"]["files"][0]["sha256"].as_str().unwrap().to_owned();
    assert_eq!(
        (sha.len(), &q["act"]["files"][0]["path"]),
        (64, &json!(path))
    );
    // The importer's own refusal reaches the person, and the request waits.
    let e = r.p.refused("seat.approve", json!({"id": q["id"]})).await;
    assert_ne!(e["reason"], "not_controller", "{e}");
    assert_ne!(e["reason"], "person_only", "{e}");
    let s = r.p.ok("session.state", json!({})).await;
    assert_eq!(s["requests"][0]["id"], q["id"], "{s}");
    assert_eq!(s["requests"][0]["state"], "pending", "{s}");

    std::fs::write(&file, b"another law").unwrap();
    let e = r.p.refused("seat.approve", json!({"id": q["id"]})).await;
    assert_eq!(e["reason"], "file_changed", "{e}");
    // A file outside the data folder is refused as it is in any call of an agent's.
    let out = json!({"kind": "act", "method": "laws.import", "params": {"path": "/etc/hosts"}});
    let e = r.a.refused("seat.request", out).await;
    assert_eq!(e["reason"], "path_outside_data_root", "{e}");
    // A take-back ends what was proposed.
    r.p.ok("seat.take_back", json!({})).await;
    let e = r.p.refused("seat.approve", json!({"id": q["id"]})).await;
    assert_eq!(e["reason"], "no_such_request", "{e}");
}

/// While an agent walks a calibration, a person beside it gives the words that are theirs, from
/// their own screen and without the seat; the agent can give none of them.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_person_confirms_the_connections_of_an_agents_calibration() {
    let mut r = Rig::new(1000.0).await;
    let setup = json!({"mode": "calibrate", "operator": "A. Operator", "ambient_c": 23.0});
    r.p.ok("calibrate.configure", setup).await;
    r.p.ok("calibrate.start", json!({})).await;
    r.hand_off(3, json!([])).await;
    let mut asked = Vec::new();
    for _ in 0..2000 {
        let s = r.p.ok("calibrate.state", json!({})).await;
        let kind = s["waiting"]["kind"].as_str().unwrap_or("").to_owned();
        match kind.as_str() {
            "acknowledgment" => {
                let words = json!({"statements": s["waiting"]["statements"]});
                let e = r.a.refused("calibrate.acknowledge", words.clone()).await;
                assert_eq!(e["reason"], "person_only", "{e}");
                r.p.ok("calibrate.acknowledge", words).await;
            }
            "connection" => {
                let e = r.a.refused("calibrate.confirm", json!({})).await;
                assert_eq!(e["reason"], "person_only", "{e}");
                r.p.ok("calibrate.confirm", json!({})).await;
            }
            _ => {
                r.p.pump(Duration::from_millis(20)).await;
                continue;
            }
        }
        asked.push(kind);
        if asked.iter().any(|k| k == "connection") {
            break;
        }
    }
    assert!(asked.iter().any(|k| k == "connection"), "{asked:?}");
    r.p.ok("calibrate.abort", json!({})).await;
    let s = r.a.ok("session.state", json!({})).await;
    assert_eq!(s["role"], "controller", "{s}");
}
