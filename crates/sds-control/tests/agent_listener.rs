//! The agent listener over real TLS on loopback (docs/agent-seat.md): a client whose
//! certificate is installed connects and gets the same `hello` as a person; a
//! certificate that is not installed, no certificate and a plain WebSocket are
//! refused; turning the seat off or removing the client drops the connection at
//! once; while the setting is off the agent port is not listening; a new address
//! rebinds; every run's log names the setting at its start.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod agent_support;
mod support;

use agent_support::{identity, AgentWs, Identity};
use futures_util::StreamExt;
use hertzforge_station::StationBuildError;
use sds_control::agent_seat;
use sds_control::seat_setting::{self as seat, InstalledClient, SeatLive, SeatPaths, Setting};
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::{options, serve, sim_config, Client};
use tokio::net::TcpStream;
use tokio_tungstenite::tungstenite::Message;

const POLL: Duration = Duration::from_millis(100);
const WAIT: Duration = Duration::from_secs(5);
const LONG: Duration = Duration::from_secs(300);

/// A station: its seat folder (with its certificate), the service, its person
/// listener and the watch on the setting.
struct Station {
    dir: PathBuf,
    paths: SeatPaths,
    station: Identity,
    password_hash: String,
    service: Arc<Service>,
    person: SocketAddr,
}

impl Station {
    /// The station, or `None` (the test skipped, and why said) where its seat folder
    /// cannot be given a station folder's rules (Windows, not elevated).
    async fn new(tag: &str) -> Option<Station> {
        let dir = std::env::temp_dir().join(format!(
            "sds-agent-seat-{tag}-{}-{}",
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
        let station = Identity {
            fingerprint: seat::fingerprint(made.cert.der()),
            cert: made.cert.der().clone(),
            key: Vec::new(),
        };
        let mut o = options(
            FixedScanner(Err(StationBuildError::NiDriverUnavailable(
                "not installed on this test host".into(),
            ))),
            0.0,
            Duration::from_secs(30),
            Duration::from_secs(5),
        );
        o.record.stream_buffer_s = 120.0;
        let live = SeatLive::new();
        o.record.seat = Some(live.clone());
        let service = Service::with_options(o);
        let person = serve(service.clone()).await;
        agent_seat::spawn(paths.clone(), live, service.clone(), POLL);
        Some(Station {
            dir,
            paths,
            station,
            password_hash: seat::hash_password("a long admin password").unwrap(),
            service,
            person,
        })
    }

    /// Write the setting (and the admin password file, or none) and wait for the
    /// service to have read it.
    async fn set(&self, s: Setting) {
        if s.password_set {
            seat::write_password(&self.paths, &self.password_hash).unwrap();
        } else {
            let _ = std::fs::remove_file(self.paths.password());
        }
        seat::write(&self.paths, &s).unwrap();
        let want = seat::SeatSummary::of(Ok(Some(s)));
        let t0 = Instant::now();
        while self.service.seat_summary() != want {
            assert!(t0.elapsed() < WAIT, "the service did not read the setting");
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        // The listener follows on the same pass; give it that pass.
        tokio::time::sleep(POLL * 3).await;
    }

    fn on(&self, port: u16, clients: &[(&str, &Identity, u8)]) -> Setting {
        Setting {
            enabled: true,
            site_ceiling: 2,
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
}

impl Drop for Station {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

/// Connect as an agent box: TLS 1.3, the station pinned, `me` as the client
/// certificate (or none). The WebSocket and the first frame, or why not.
async fn agent(
    station: &Station,
    port: u16,
    me: Option<&Identity>,
) -> Result<(AgentWs, Value), String> {
    agent_support::connect(&station.station.fingerprint, port, me).await
}

/// Whether anything listens on the port.
async fn listening(port: u16) -> bool {
    TcpStream::connect(("127.0.0.1", port)).await.is_ok()
}

/// Wait for the WebSocket to end (a close, an error or the end of the stream);
/// how long it took.
async fn ended(ws: &mut AgentWs, within: Duration) -> Option<Duration> {
    let t0 = Instant::now();
    loop {
        match tokio::time::timeout(within.saturating_sub(t0.elapsed()), ws.next()).await {
            Err(_) => return None,
            Ok(None) | Ok(Some(Err(_))) | Ok(Some(Ok(Message::Close(_)))) => {
                return Some(t0.elapsed())
            }
            Ok(Some(Ok(_))) => {}
        }
    }
}

/// The person's hello, for comparison.
async fn person_hello(addr: SocketAddr) -> Value {
    let (mut ws, _) = tokio_tungstenite::connect_async(format!("ws://{addr}/"))
        .await
        .unwrap();
    match ws.next().await.unwrap().unwrap() {
        Message::Text(t) => serde_json::from_str(&t).unwrap(),
        other => panic!("{other:?}"),
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_installed_client_connects_and_gets_the_same_hello_as_a_person() {
    let Some(st) = Station::new("hello").await else {
        return;
    };
    let bench = identity("bench box");
    let port = support::free_port();
    st.set(st.on(port, &[("bench box", &bench, 1)])).await;
    let (mut ws, hello) = agent(&st, port, Some(&bench)).await.expect("connects");
    assert_eq!(hello, person_hello(st.person).await);
    assert_eq!(hello["protocol"], "sds/1");
    // The same protocol: a method answers.
    use futures_util::SinkExt;
    ws.send(Message::Text(
        json!({"type": "request", "id": 1, "method": "session.state", "params": {}}).to_string(),
    ))
    .await
    .unwrap();
    let t0 = Instant::now();
    loop {
        assert!(t0.elapsed() < WAIT, "no answer");
        if let Some(Ok(Message::Text(t))) = ws.next().await {
            let v: Value = serde_json::from_str(&t).unwrap();
            if v["id"] == 1 {
                assert_eq!(v["result"]["role"], "observer", "{v}");
                break;
            }
        }
    }
    assert_eq!(st.service.site_level().number(), 2);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_certificate_not_installed_no_certificate_and_plain_websocket_are_refused() {
    let Some(st) = Station::new("refused").await else {
        return;
    };
    let bench = identity("bench box");
    let stranger = identity("bench box");
    let port = support::free_port();
    st.set(st.on(port, &[("bench box", &bench, 1)])).await;
    assert!(listening(port).await, "the agent listener is open");
    let e = agent(&st, port, Some(&stranger)).await.err();
    assert!(
        e.is_some(),
        "a certificate that is not installed is refused"
    );
    let e = agent(&st, port, None).await.err();
    assert!(e.is_some(), "no certificate is refused");
    let plain = tokio::time::timeout(
        WAIT,
        tokio_tungstenite::connect_async(format!("ws://127.0.0.1:{port}/")),
    )
    .await;
    assert!(
        !matches!(plain, Ok(Ok(_))),
        "a plain WebSocket to the agent port is refused"
    );
    // The installed one still connects after them.
    agent(&st, port, Some(&bench)).await.expect("connects");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn turning_the_seat_off_drops_the_connection_and_closes_the_port() {
    let Some(st) = Station::new("disable").await else {
        return;
    };
    let bench = identity("bench box");
    let port = support::free_port();
    let on = st.on(port, &[("bench box", &bench, 1)]);
    st.set(on.clone()).await;
    let (mut ws, _) = agent(&st, port, Some(&bench)).await.expect("connects");
    let mut person = Client::connect(st.person).await;
    seat::write(
        &st.paths,
        &Setting {
            enabled: false,
            ..on
        },
    )
    .unwrap();
    let took = ended(&mut ws, WAIT)
        .await
        .expect("the connection is dropped");
    assert!(took < Duration::from_secs(2), "dropped in {took:?}");
    tokio::time::sleep(POLL * 3).await;
    assert!(!listening(port).await, "the port is closed");
    assert_eq!(st.service.site_level().number(), 0);
    // A connected screen is told.
    let i = person
        .wait_for("seat.setting", WAIT, |e| e.topic() == "seat.setting")
        .await;
    let e = &person.events[i];
    assert_eq!(e.data()["enabled"], false, "{:?}", e.data());
    assert_eq!(e.data()["text"], "agent seat: off");
    assert_eq!(e.data()["by"], Value::Null);
    assert!(e.data().get("admin_password").is_none());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn removing_a_client_drops_only_its_connection() {
    let Some(st) = Station::new("remove").await else {
        return;
    };
    let a = identity("a");
    let b = identity("b");
    let port = support::free_port();
    st.set(st.on(port, &[("a", &a, 1), ("b", &b, 3)])).await;
    let (mut wa, _) = agent(&st, port, Some(&a)).await.expect("a connects");
    let (mut wb, _) = agent(&st, port, Some(&b)).await.expect("b connects");
    seat::write(&st.paths, &st.on(port, &[("b", &b, 3)])).unwrap();
    ended(&mut wa, WAIT).await.expect("a is dropped");
    assert!(
        ended(&mut wb, Duration::from_millis(600)).await.is_none(),
        "b stays"
    );
    assert!(
        agent(&st, port, Some(&a)).await.is_err(),
        "a is refused now"
    );
    // Its ceiling changed: it reconnects to carry the new one.
    seat::write(&st.paths, &st.on(port, &[("b", &b, 0)])).unwrap();
    ended(&mut wb, WAIT)
        .await
        .expect("b is dropped on a new ceiling");
    agent(&st, port, Some(&b)).await.expect("b connects again");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn while_the_setting_is_off_the_agent_port_is_not_listening() {
    let Some(st) = Station::new("off").await else {
        return;
    };
    let bench = identity("bench box");
    let port = support::free_port();
    // No file.
    tokio::time::sleep(POLL * 5).await;
    assert!(!listening(port).await, "no file: not listening");
    // A file that is off.
    st.set(Setting {
        enabled: false,
        ..st.on(port, &[("bench box", &bench, 1)])
    })
    .await;
    assert!(!listening(port).await, "off: not listening");
    // A file that is on but has no admin password is not honoured.
    st.set(Setting {
        password_set: false,
        ..st.on(port, &[("bench box", &bench, 1)])
    })
    .await;
    assert!(!listening(port).await, "no password hash: not listening");
    assert!(st.service.seat_summary().problem.is_some());
    // A file others may write is not honoured.
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        seat::write(&st.paths, &st.on(port, &[("bench box", &bench, 1)])).unwrap();
        std::fs::set_permissions(st.paths.file(), std::fs::Permissions::from_mode(0o666)).unwrap();
        tokio::time::sleep(POLL * 5).await;
        assert!(!listening(port).await, "writable by others: not listening");
        assert!(!st.service.seat_summary().enabled);
    }
    // On: listening.
    st.set(st.on(port, &[("bench box", &bench, 1)])).await;
    assert!(listening(port).await, "on: listening");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_new_listen_address_rebinds() {
    let Some(st) = Station::new("rebind").await else {
        return;
    };
    let bench = identity("bench box");
    let (p1, p2) = (support::free_port(), support::free_port());
    st.set(st.on(p1, &[("bench box", &bench, 1)])).await;
    assert!(listening(p1).await, "listening on {p1}");
    st.set(st.on(p2, &[("bench box", &bench, 1)])).await;
    assert!(
        !listening(p1).await,
        "the old address {p1} is closed (the new one is {p2})"
    );
    agent(&st, p2, Some(&bench))
        .await
        .expect("connects on the new address");
}

#[test]
fn the_person_listener_still_refuses_an_address_that_is_not_loopback() {
    for host in ["0.0.0.0", "10.0.0.5", "::", "example.com"] {
        assert!(server::check_loopback(host).is_err(), "{host}");
    }
    for host in ["127.0.0.1", "::1", "localhost"] {
        assert!(server::check_loopback(host).is_ok(), "{host}");
    }
}

/// The run folder's log once the record is complete.
fn record_log(end: &Value) -> Vec<Value> {
    let folder = PathBuf::from(end["record"]["folder"].as_str().expect("the record folder"));
    let t0 = Instant::now();
    while !folder.join("end.json").is_file() {
        assert!(t0.elapsed() < LONG, "the record did not complete");
        std::thread::sleep(Duration::from_millis(20));
    }
    std::thread::sleep(Duration::from_millis(300));
    std::fs::read_to_string(folder.join("log.jsonl"))
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_run_log_names_the_seat_setting_at_the_start() {
    let Some(st) = Station::new("runlog").await else {
        return;
    };
    let bench = identity("bench box");
    let port = support::free_port();
    st.set(st.on(port, &[("bench box", &bench, 1)])).await;
    let mut c = Client::connect(st.person).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let config = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0);
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    let log = record_log(&end);
    let entries: Vec<&Value> = log.iter().filter(|e| e["kind"] == "seat").collect();
    assert_eq!(entries.len(), 1, "{log:?}");
    let e = entries[0];
    assert_eq!(
        e["text"], "agent seat: on, site ceiling 2, 1 installed client",
        "{e}"
    );
    assert_eq!(
        e["data"],
        json!({"action": "seat_setting", "enabled": true, "site_ceiling": 2, "clients": 1,
               "problem": null, "by": null})
    );
    let text = serde_json::to_string(&log).unwrap();
    assert!(
        !text.contains(&bench.fingerprint),
        "no fingerprint in the log"
    );
    assert!(!text.contains("argon2"), "no password hash in the log");
    // The wire's log has it too.
    let wire = c.ok("random.log", json!({"since": 0})).await;
    assert!(
        wire["entries"]
            .as_array()
            .unwrap()
            .iter()
            .any(|e| e["kind"] == "seat"),
        "{wire}"
    );
}

/// A change of the setting during a run is in that run's log too, when the service
/// reads it, and not in a run that has ended.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_change_during_a_run_is_in_its_log() {
    let Some(st) = Station::new("midrun").await else {
        return;
    };
    let bench = identity("bench box");
    let port = support::free_port();
    st.set(st.on(port, &[("bench box", &bench, 1)])).await;
    let mut c = Client::connect(st.person).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let config = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 60.0);
    c.ok("random.configure", json!({ "config": config })).await;
    c.ok("random.start", json!({})).await;
    c.wait_phase("full_level", LONG).await;
    // The administrator raises the site's ceiling and removes the client.
    st.set(Setting {
        site_ceiling: 3,
        ..st.on(port, &[])
    })
    .await;
    c.ok("random.stop", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    // A change after the end reaches no record.
    st.set(Setting {
        enabled: false,
        ..st.on(port, &[])
    })
    .await;
    let log = record_log(&end);
    let entries: Vec<&Value> = log.iter().filter(|e| e["kind"] == "seat").collect();
    assert_eq!(entries.len(), 2, "{entries:?}");
    assert_eq!(
        entries[0]["text"],
        "agent seat: on, site ceiling 2, 1 installed client"
    );
    assert_eq!(
        entries[1]["text"],
        "agent seat changed: on, site ceiling 3, 0 installed clients"
    );
    assert_eq!(
        entries[1]["data"],
        json!({"action": "seat_setting", "enabled": true, "site_ceiling": 3, "clients": 0,
               "problem": null, "by": null})
    );
    assert!(
        entries[0]["seq"].as_u64() < entries[1]["seq"].as_u64(),
        "{entries:?}"
    );
    // The ended run's own log (on the wire) took nothing after its end either.
    let wire = c.ok("random.log", json!({"since": 0})).await;
    let seats: Vec<&Value> = wire["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["kind"] == "seat")
        .collect();
    assert_eq!(seats.len(), 2, "{wire}");
}

/// Sockets from one address that never begin their handshake hold at most
/// `agent_seat::MAX_HANDSHAKES_PER_PEER` places: one more is closed at once (so is
/// an installed client from that address), and once they go the client connects.
/// The total cap, `agent_seat::MAX_HANDSHAKES` over all addresses, is the same
/// gate's; it needs more source addresses than this machine's loopback gives, so
/// it is tested in the gate's unit test.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn idle_sockets_from_one_address_cannot_hold_more_than_its_cap() {
    use tokio::io::AsyncReadExt;
    let Some(st) = Station::new("cap").await else {
        return;
    };
    let bench = identity("bench box");
    let port = support::free_port();
    st.set(st.on(port, &[("bench box", &bench, 1)])).await;
    let mut idle = Vec::new();
    for _ in 0..agent_seat::MAX_HANDSHAKES_PER_PEER {
        idle.push(TcpStream::connect(("127.0.0.1", port)).await.unwrap());
    }
    tokio::time::sleep(Duration::from_millis(300)).await;
    let mut one_more = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
    let mut buf = [0u8; 16];
    let read = tokio::time::timeout(Duration::from_secs(2), one_more.read(&mut buf)).await;
    assert!(
        matches!(read, Ok(Ok(0)) | Ok(Err(_))),
        "one more socket is closed at once: {read:?}"
    );
    assert!(
        agent(&st, port, Some(&bench)).await.is_err(),
        "nor is an installed client served while the cap is full"
    );
    drop(idle);
    tokio::time::sleep(Duration::from_millis(300)).await;
    let (_ws, hello) = agent(&st, port, Some(&bench))
        .await
        .expect("served once the idle sockets are gone");
    assert_eq!(hello["type"], "hello", "{hello}");
}

/// The setting is read on a thread of its own: with every thread of the blocking
/// pool taken (as hanging path checks could take them), a change of the file is
/// still read and the seat follows it.
#[test]
fn the_setting_is_read_while_the_blocking_pool_is_full() {
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .max_blocking_threads(1)
        .enable_all()
        .build()
        .unwrap();
    rt.block_on(async {
        let (hold, held) = std::sync::mpsc::channel::<()>();
        let (taken, mut took) = tokio::sync::oneshot::channel::<()>();
        let blocker = tokio::task::spawn_blocking(move || {
            let _ = taken.send(());
            let _ = held.recv();
        });
        (&mut took).await.unwrap();
        let Some(st) = Station::new("full-pool").await else {
            return;
        };
        let bench = identity("bench box");
        st.set(st.on(support::free_port(), &[("bench box", &bench, 1)]))
            .await;
        assert!(st.service.seat_summary().enabled, "the seat came on");
        drop(hold);
        blocker.await.unwrap();
    });
}
