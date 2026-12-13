//! A run held when the agent holding the seat leaves, on the simulator: a classical
//! shock run fires nothing while nobody holds control. When the seat goes back to the
//! person who handed it off (the agent closes, or its absence outlasts the timeout),
//! firing resumes as after a claim and the log says who holds control again. When
//! that person is gone too, nobody holds control and the orphan clock ends the run
//! with its controlled stop, as its log said it would.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.
//! The agent connections arrive through `server::serve_as_agent`, the loopback seam
//! the station's agent listener shares.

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
use support::{options, serve, Client};
use tokio::net::TcpListener;

const LONG: Duration = Duration::from_secs(60);
const AGENT: &str = "Bench agent";

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

async fn service(timeout: Duration) -> (Arc<Service>, SocketAddr, SocketAddr) {
    let svc = Service::with_options(options(no_driver(), 0.0, timeout, Duration::from_secs(5)));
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

/// A 20 g, 11 ms half-sine, eleven pulses 0.3 s apart, no review.
fn shock() -> Value {
    json!({
        "title": "Held Shock",
        "pulse": {"shape": "half_sine", "amplitude_g": 20, "duration_ms": 11},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "auto", "levels_db": [-12, -9, -6, -3, 0], "pulses": [2, 2, 2, 2, 3]},
        "spacing": {"cooling_s": 0.3, "settling_s": 0, "compute_s": 0},
        "identification": {"duration_s": 0.5, "nfft": 2048, "review": false},
        "limits": {"drive_vpk_ceiling": 0.5, "drive_vpk_abort": 0.8}
    })
}

/// The person claims, sets the table, starts the shock run and, after two pulses,
/// hands the seat to the agent at level 3.
async fn started_and_handed(p: &mut Client, a: &mut Client) {
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    let rev = p.ok("channels.get", json!({})).await["revision"].clone();
    let rows = json!([row(1, "control", "Control"), row(2, "drive", "Shaker")]);
    p.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    p.ok("shock.configure", json!({"config": shock()})).await;
    p.ok("shock.start", json!({})).await;
    p.wait_for("two pulses", LONG, |e| {
        e.topic() == "shock.state" && e.data()["pulses"]["fired"] == 2
    })
    .await;
    let handed = p
        .ok(
            "seat.hand_off",
            json!({"to": AGENT, "level": 3, "scope": "until_taken_back"}),
        )
        .await;
    assert_eq!(handed["holder_kind"], "agent", "{handed}");
    assert_eq!(a.ok("session.state", json!({})).await["role"], "controller");
}

/// The run's log entries' texts.
async fn log_texts(c: &mut Client) -> Vec<String> {
    c.ok("shock.log", json!({})).await["entries"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| e["text"].as_str().unwrap_or_default().to_owned())
        .collect()
}

/// The person holds the seat again, and the held run fires on to its end.
async fn resumes_under_the_person(p: &mut Client) {
    p.wait_for("the seat back with the person", LONG, |e| {
        e.topic() == "session.changed"
            && e.data()["role"] == "controller"
            && e.data().get("holder_kind").is_none()
    })
    .await;
    let i = p
        .wait_for("the run's end", LONG, |e| {
            e.topic() == "shock.state" && e.data()["state"] == "finished"
        })
        .await;
    let end = p.events[i].data().clone();
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(end["pulses"]["fired"], 11, "{end}");
    let log = log_texts(p).await;
    let held = log
        .iter()
        .position(|t| t == &format!("{AGENT} (agent) left control; firing is held"));
    let back = log
        .iter()
        .position(|t| t == "Operator (controller) holds control; firing resumes");
    assert!(
        matches!((held, back), (Some(h), Some(b)) if h < b),
        "the log says the firing was held, then who holds control again: {log:?}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agents_close_gives_the_held_run_back_to_the_person_and_firing_resumes() {
    let (_svc, people, agents) = service(Duration::from_secs(30)).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    started_and_handed(&mut p, &mut a).await;
    p.events.clear();
    a.ws.close(None).await.unwrap();
    resumes_under_the_person(&mut p).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_absent_agents_timeout_gives_the_held_run_back_to_the_person() {
    let (_svc, people, agents) = service(Duration::from_millis(1500)).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    started_and_handed(&mut p, &mut a).await;
    p.events.clear();
    drop(a); // no goodbye: the seat is kept for the timeout, then goes back
    resumes_under_the_person(&mut p).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn with_the_handing_person_gone_the_held_run_stops_with_its_controlled_stop() {
    let timeout = Duration::from_millis(1500);
    let (_svc, people, agents) = service(timeout).await;
    let mut obs = Client::connect(people).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    started_and_handed(&mut p, &mut a).await;
    p.ws.close(None).await.unwrap();
    drop(p);
    // The person's goodbye leaves the agent holding the seat.
    assert_eq!(
        a.ok("session.state", json!({})).await["holder_kind"],
        "agent"
    );
    obs.events.clear();
    a.ws.close(None).await.unwrap();
    // The service takes the agent's goodbye on that connection's own task, so the
    // change is waited for: a state asked for at once can still name the agent.
    let i = obs
        .wait_for("the seat is empty", LONG, |e| {
            e.topic() == "session.changed" && e.data()["controller"].is_null()
        })
        .await;
    let st = obs.events[i].data().clone();
    assert!(
        st["orphan_s"].is_number(),
        "nobody holds control and the orphan clock runs: {st}"
    );
    let i = obs
        .wait_for("the controlled stop", LONG, |e| {
            e.topic() == "shock.state" && e.data()["state"] == "finished"
        })
        .await;
    let end = obs.events[i].data().clone();
    assert_eq!(end["end"]["outcome"], "safe_stop", "{end}");
    let log = log_texts(&mut obs).await;
    assert!(
        log.iter().any(|t| t.starts_with(&format!(
            "{AGENT} (agent) released the seat and the person who handed it off is gone"
        ))),
        "{log:?}"
    );
}
