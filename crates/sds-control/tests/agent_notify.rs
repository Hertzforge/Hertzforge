//! Notifications and the walk-away hand-off (docs/agent-seat.md, "Notifications"),
//! and the person's `seat.clients` read, over real loopback WebSockets on the
//! simulator, with a local webhook server and a local fake SMTP server.
//!
//! - A walk-away hand-off is refused with a named reason until the site allows it
//!   and a channel's last test (the admin command's `test-notify`) succeeded, and
//!   accepted after.
//! - A run's end reaches the webhook; its secret address is in no run file, setting
//!   file or audit line.
//! - Email goes over SMTP to a fake server, signed in, plain on loopback and over
//!   TLS from the first byte; a refusal by the server is a failure.
//! - Putting a message on the queue never waits, whatever the channel does.
//! - `seat.clients` answers a person with no fingerprint, and is refused to an agent.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::notify::{self, Channel, Kind, Message, Notifier, Roots, Security, Sending};
use sds_control::seat::Level;
use sds_control::seat_admin::{self, Console};
use sds_control::seat_setting::{self as seat, InstalledClient, SeatLive, SeatPaths, SeatSummary};
use sds_control::sequence::{Answer, InstrumentProvider, Providers};
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use support::{options, serve, sim_config, Client};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;
use tokio::sync::mpsc;

const AGENT: &str = "Bench agent";
const PASSWORD: &str = "a long admin password";
const LONG: Duration = Duration::from_secs(60);
/// The secret part of the webhook's address: it must never be written anywhere.
const TOKEN: &str = "T0KEN-never-in-a-log-8c1f";

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

/// The person at the terminal: the passwords (and secrets) they type, in turn.
struct Typed(VecDeque<String>);

impl Console for Typed {
    fn password(&mut self, _prompt: &str) -> Result<String, String> {
        self.0.pop_front().ok_or_else(|| "nothing typed".to_owned())
    }
    fn account(&self) -> String {
        "test admin".into()
    }
}

fn admin(paths: &SeatPaths, args: &[&str], typed: &[&str]) -> Result<String, String> {
    let args: Vec<String> = args.iter().map(|a| (*a).to_owned()).collect();
    let mut t = Typed(typed.iter().map(|p| (*p).to_owned()).collect());
    seat_admin::run(paths, &args, &mut t)
}

/// A seat folder of the test's own; `None` (skipped, and why said) where it cannot
/// be given a station folder's rules.
fn seat_folder(tag: &str) -> Option<PathBuf> {
    let dir = std::env::temp_dir().join(format!(
        "sds-notify-{tag}-{}-{}",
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
    Some(dir)
}

/// One request the webhook server took: its head and its body.
#[derive(Debug)]
struct Posted {
    head: String,
    body: Value,
}

/// A local webhook server answering `status` to every POST, and what it took.
async fn webhook(status: u16) -> (SocketAddr, mpsc::UnboundedReceiver<Posted>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let (tx, rx) = mpsc::unbounded_channel();
    tokio::spawn(async move {
        loop {
            let Ok((mut s, _)) = listener.accept().await else {
                return;
            };
            let tx = tx.clone();
            tokio::spawn(async move {
                let mut got = Vec::new();
                let mut buf = [0u8; 4096];
                let head_end = loop {
                    if let Some(i) = got.windows(4).position(|w| w == b"\r\n\r\n") {
                        break i + 4;
                    }
                    let n = s.read(&mut buf).await.unwrap_or(0);
                    if n == 0 {
                        return;
                    }
                    got.extend_from_slice(&buf[..n]);
                };
                let head = String::from_utf8_lossy(&got[..head_end]).to_string();
                let len: usize = head
                    .lines()
                    .find_map(|l| {
                        l.to_ascii_lowercase()
                            .strip_prefix("content-length:")
                            .map(|v| v.trim().parse().unwrap_or(0))
                    })
                    .unwrap_or(0);
                while got.len() < head_end + len {
                    let n = s.read(&mut buf).await.unwrap_or(0);
                    if n == 0 {
                        break;
                    }
                    got.extend_from_slice(&buf[..n]);
                }
                let body = serde_json::from_slice(&got[head_end..]).unwrap_or(Value::Null);
                let _ = tx.send(Posted { head, body });
                let answer = format!(
                    "HTTP/1.1 {status} X\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                );
                let _ = s.write_all(answer.as_bytes()).await;
                let _ = s.shutdown().await;
            });
        }
    });
    (addr, rx)
}

/// A service watching `live`, with the site ceiling at Run, a person's listener and
/// an agent client's, and notifications from `notifier`.
async fn service(live: &SeatLive, notifier: Notifier) -> (Arc<Service>, SocketAddr) {
    service_with(Some(live), notifier, server::PERSON_GRACE).await
}

/// A service as [`service`], watching `live` if given, with a person's absence
/// tolerated for `grace`.
async fn service_with(
    live: Option<&SeatLive>,
    notifier: Notifier,
    grace: Duration,
) -> (Arc<Service>, SocketAddr) {
    let mut o = options(no_driver(), 4.0, LONG, Duration::from_secs(5));
    std::fs::create_dir_all(&o.data_root).unwrap();
    o.record.seat = live.cloned();
    o.record.notify = notifier;
    o.person_grace = grace;
    let svc = Service::with_options(o);
    svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
    let people = serve(svc.clone()).await;
    (svc, people)
}

/// An agent client named `name` connecting from this computer.
async fn local_agent(svc: &Arc<Service>, name: &str) -> SocketAddr {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let agents = listener.local_addr().unwrap();
    tokio::spawn(server::serve_as_agent(
        listener,
        svc.clone(),
        AgentClient::for_tests(name, Level::Run),
    ));
    agents
}

/// The agent client [`AGENT`], its connections named as from another computer (a
/// documentation address), as an agent box's are.
async fn agent_listener(svc: &Arc<Service>) -> SocketAddr {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let agents = listener.local_addr().unwrap();
    tokio::spawn(server::serve_as_agent_from(
        listener,
        svc.clone(),
        AgentClient::for_tests(AGENT, Level::Run),
        "192.0.2.10:50000".parse().unwrap(),
    ));
    agents
}

/// Sending quick enough for a test: short waits between attempts.
fn quick() -> Sending {
    Sending {
        timeout: Duration::from_secs(5),
        retry_after: vec![Duration::from_millis(100); 2],
        ..Sending::default()
    }
}

/// The admin command, run while the service reads the setting as its watch does
/// (`test-notify` waits for the service's answer).
async fn admin_live(
    paths: &SeatPaths,
    live: &SeatLive,
    args: &[&str],
    typed: &[&str],
) -> Result<String, String> {
    let owned = |v: &[&str]| v.iter().map(|s| (*s).to_owned()).collect::<Vec<String>>();
    let (p, a, t) = (paths.clone(), owned(args), owned(typed));
    let job = tokio::task::spawn_blocking(move || {
        let a: Vec<&str> = a.iter().map(String::as_str).collect();
        let t: Vec<&str> = t.iter().map(String::as_str).collect();
        admin(&p, &a, &t)
    });
    tokio::pin!(job);
    loop {
        tokio::select! {
            r = &mut job => {
                reread(paths, live);
                return r.unwrap();
            }
            () = tokio::time::sleep(Duration::from_millis(100)) => reread(paths, live),
        }
    }
}

fn walk_away() -> Value {
    json!({"to": AGENT, "level": 3, "scope": "series", "walk_away": true})
}

/// The secrets file as `add-notify` leaves it (mode 0600, this account's), written
/// here because only the admin command's own writer may write it in the service.
fn put_secrets(paths: &SeatPaths, secrets: Value) {
    let f = paths.notify_secrets();
    std::fs::write(&f, serde_json::to_vec_pretty(&secrets).unwrap()).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&f, std::fs::Permissions::from_mode(0o600)).unwrap();
    }
}

/// Wait until `live` holds what the admin command wrote.
fn reread(paths: &SeatPaths, live: &SeatLive) {
    live.set(SeatSummary::of(seat::read(paths)));
}

fn every_file_under(dir: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let mut todo = vec![dir.to_path_buf()];
    while let Some(d) = todo.pop() {
        for e in std::fs::read_dir(&d).into_iter().flatten().flatten() {
            let p = e.path();
            if p.is_dir() {
                todo.push(p);
            } else {
                out.push(p);
            }
        }
    }
    out
}

fn holds_token(p: &Path) -> bool {
    std::fs::read(p)
        .map(|b| String::from_utf8_lossy(&b).contains(TOKEN))
        .unwrap_or(false)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn walk_away_is_refused_without_a_tested_channel_and_accepted_with_one() {
    let Some(dir) = seat_folder("walk") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);
    admin(&paths, &["set-password"], &[PASSWORD, PASSWORD]).unwrap();
    admin(&paths, &["enable"], &[PASSWORD]).unwrap();
    admin(&paths, &["set-ceiling", "3"], &[PASSWORD]).unwrap();
    let live = SeatLive::new();
    reread(&paths, &live);
    assert!(live.get().enabled, "{:?}", live.get());

    let (hook, mut posted) = webhook(200).await;
    let (svc, people) = service(
        &live,
        Notifier::start_with(paths.clone(), live.clone(), quick()),
    )
    .await;
    let agents = agent_listener(&svc).await;
    let mut p = Client::connect(people).await;
    let a = Client::connect(agents).await;
    let _local = Client::connect(local_agent(&svc, "Local agent").await).await;
    p.ok("session.claim", json!({"name": "Operator"})).await;

    // The site does not allow walk-away yet.
    let e = p.refused("seat.hand_off", walk_away()).await;
    assert_eq!(e["reason"], "walk_away_not_allowed", "{e}");
    admin(&paths, &["walk-away", "on"], &[PASSWORD]).unwrap();
    reread(&paths, &live);

    // Allowed, but no channel.
    let e = p.refused("seat.hand_off", walk_away()).await;
    assert_eq!(e["reason"], "walk_away_no_channel", "{e}");

    // Windows refuses every channel for now (the secrets file's access list cannot
    // name the service account), so walk-away stays refused there.
    if cfg!(windows) {
        let e = admin(
            &paths,
            &["add-notify", "lab", "webhook"],
            &[PASSWORD, &format!("http://{hook}/x")],
        )
        .unwrap_err();
        assert!(e.contains("cannot be configured on Windows"), "{e}");
        reread(&paths, &live);
        let e = p.refused("seat.hand_off", walk_away()).await;
        assert_eq!(e["reason"], "walk_away_no_channel", "{e}");
        return;
    }

    // A channel that does not take alarms and requests for a person is no channel
    // for walk-away.
    let (runs_hook, _runs) = webhook(200).await;
    admin(
        &paths,
        &["add-notify", "runs", "webhook", "--events", "run_end"],
        &[PASSWORD, &format!("http://{runs_hook}/r")],
    )
    .unwrap();
    reread(&paths, &live);
    let e = p.refused("seat.hand_off", walk_away()).await;
    assert_eq!(e["reason"], "walk_away_no_channel", "{e}");
    assert!(e["message"].as_str().unwrap().contains("alarms"), "{e}");
    admin_live(&paths, &live, &["test-notify", "runs"], &[PASSWORD])
        .await
        .unwrap();
    let e = p.refused("seat.hand_off", walk_away()).await;
    assert_eq!(
        e["reason"], "walk_away_no_channel",
        "tested, still not alarms: {e}"
    );

    // A header value with a control character is refused.
    let url = format!("http://{hook}/hook/{TOKEN}");
    for bad in ["a\tb", "a\u{7f}b", "a\rb"] {
        let e = admin(
            &paths,
            &["add-notify", "tabbed", "webhook", "--header", "X-Hook-Key"],
            &[PASSWORD, &url, bad],
        )
        .unwrap_err();
        assert!(e.contains("control character"), "{e}");
    }

    // A channel, not yet tested.
    let out = admin(
        &paths,
        &["add-notify", "lab", "webhook", "--header", "X-Hook-Key"],
        &[PASSWORD, &url, "header-secret-value"],
    )
    .unwrap();
    assert!(!out.contains(TOKEN), "{out}");
    reread(&paths, &live);
    let e = p.refused("seat.hand_off", walk_away()).await;
    assert_eq!(e["reason"], "walk_away_untested", "{e}");

    // A test the webhook does not take is recorded as failed: still refused.
    let (bad_hook, _bad) = webhook(500).await;
    admin(
        &paths,
        &["add-notify", "broken", "webhook"],
        &[PASSWORD, &format!("http://{bad_hook}/x")],
    )
    .unwrap();
    reread(&paths, &live);
    let e = admin_live(&paths, &live, &["test-notify", "broken"], &[PASSWORD])
        .await
        .unwrap_err();
    assert!(e.contains("HTTP 500"), "{e}");
    let e = p.refused("seat.hand_off", walk_away()).await;
    assert_eq!(e["reason"], "walk_away_untested", "{e}");

    // The service's test answered: walk-away is accepted, though not for an agent
    // on this computer.
    let out = admin_live(&paths, &live, &["test-notify", "lab"], &[PASSWORD])
        .await
        .unwrap();
    assert!(out.contains("delivered (HTTP 200)"), "{out}");
    let test = tokio::time::timeout(LONG, posted.recv())
        .await
        .unwrap()
        .unwrap();
    assert_eq!(test.body["event"], "test", "{:?}", test);
    assert!(
        test.head.contains("X-Hook-Key: header-secret-value"),
        "{}",
        test.head
    );
    assert!(
        test.head
            .starts_with(&format!("POST /hook/{TOKEN} HTTP/1.1")),
        "{}",
        test.head
    );
    assert!(live.get().walk_away_refusal().is_none());
    let mut local = walk_away();
    local["to"] = json!("Local agent");
    let e = p.refused("seat.hand_off", local).await;
    assert_eq!(e["reason"], "walk_away_same_computer", "{e}");
    // A walk-away is a series.
    let e = p
        .refused(
            "seat.hand_off",
            json!({"to": AGENT, "level": 3, "scope": "run", "walk_away": true}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    let state = p.ok("seat.hand_off", walk_away()).await;
    assert_eq!(state["walk_away"], true, "{state}");
    assert_eq!(state["scope"], "series", "{state}");

    // A take-back is a hand-back the channel is told of.
    p.ok("seat.take_back", json!({})).await;
    let back = loop {
        let m = tokio::time::timeout(LONG, posted.recv())
            .await
            .unwrap()
            .unwrap();
        if m.body["event"] == "hand_back" {
            break m;
        }
    };
    assert!(
        back.body["text"]
            .as_str()
            .unwrap()
            .contains("took the seat back"),
        "{:?}",
        back
    );
    drop(a);

    // The secrets are in their own file, readable by its owner alone; the
    // setting, the audit file and the status show none.
    for f in [paths.file(), paths.audit()] {
        assert!(
            !holds_token(&f),
            "{} holds the webhook's secret",
            f.display()
        );
        let text = std::fs::read_to_string(&f).unwrap();
        assert!(!text.contains("header-secret-value"), "{}", f.display());
    }
    assert!(holds_token(&paths.notify_secrets()));
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let m = std::fs::metadata(paths.notify_secrets()).unwrap();
        assert_eq!(m.mode() & 0o077, 0, "mode {:o}", m.mode());
    }
    let status = admin(&paths, &["status"], &[]).unwrap();
    assert!(status.contains("Walk-away: allowed"), "{status}");
    assert!(status.contains("lab  webhook to 127.0.0.1"), "{status}");
    assert!(!status.contains(TOKEN), "{status}");

    // Removing the channel removes its secret too.
    admin(&paths, &["remove-notify", "lab"], &[PASSWORD]).unwrap();
    assert!(!holds_token(&paths.notify_secrets()));
    let _ = std::fs::remove_dir_all(&dir);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_end_reaches_the_webhook_and_its_secret_reaches_no_run_file() {
    let Some(dir) = seat_folder("runend") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);
    let (hook, mut posted) = webhook(200).await;
    put_secrets(
        &paths,
        json!({"lab": {"url": format!("http://{hook}/hook/{TOKEN}")}}),
    );
    let live = SeatLive::new();
    live.set(SeatSummary {
        enabled: true,
        site_ceiling: 3,
        listen: Some("127.0.0.1:8794".parse().unwrap()),
        clients: vec![],
        walk_away: false,
        notify: vec![Channel {
            name: "lab".into(),
            kind: Kind::Webhook {
                host: "127.0.0.1".into(),
                header: None,
            },
            events: vec!["run_end".into(), "alarm".into()],
            last_test: None,
        }],
        problem: None,
        present: true,
    });
    let (_svc, people) = service(&live, Notifier::start(paths.clone(), live.clone())).await;
    let mut p = Client::connect(people).await;
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    let config = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0);
    p.ok("random.configure", json!({ "config": config })).await;
    p.ok("random.start", json!({})).await;
    let end = p.wait_state("finished", LONG).await;
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());

    let m = tokio::time::timeout(LONG, posted.recv())
        .await
        .unwrap()
        .unwrap();
    assert_eq!(m.body["source"], "hertzforge", "{:?}", m);
    assert_eq!(m.body["event"], "run_end", "{:?}", m);
    assert_eq!(m.body["data"]["test"], "random", "{:?}", m);
    assert_eq!(m.body["data"]["outcome"], "completed", "{:?}", m);
    assert_eq!(
        m.body["data"]["folder"],
        folder.display().to_string(),
        "{:?}",
        m
    );
    assert!(
        m.head.contains("Content-Type: application/json"),
        "{}",
        m.head
    );

    // Wait for the record to finish, then look in every file of the run.
    let t0 = Instant::now();
    while !folder.join("end.json").is_file() && t0.elapsed() < LONG {
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let files = every_file_under(&folder);
    assert!(files.len() > 3, "{files:?}");
    for f in files {
        assert!(
            !holds_token(&f),
            "{} holds the webhook's secret",
            f.display()
        );
    }
    let _ = std::fs::remove_dir_all(&dir);
}

/// A webhook channel to `host`, taking every event.
fn hook_channel(name: &str) -> Channel {
    Channel {
        name: name.into(),
        kind: Kind::Webhook {
            host: "127.0.0.1".into(),
            header: None,
        },
        events: notify::EVENTS.iter().map(|e| (*e).to_owned()).collect(),
        last_test: None,
    }
}

/// Putting messages on the queue never waits; a channel that never answers holds up
/// no other; alarms go first, and a full queue drops run ends, never an alarm, and
/// says so.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_dead_channel_holds_up_no_other_and_alarms_are_never_dropped_for_run_ends() {
    let Some(dir) = seat_folder("queue") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let hang = listener.local_addr().unwrap();
    tokio::spawn(async move {
        let mut held = Vec::new();
        while let Ok((s, _)) = listener.accept().await {
            held.push(s);
        }
    });
    let (fast, mut posted) = webhook(200).await;
    put_secrets(
        &paths,
        json!({"slow": {"url": format!("http://{hang}/")},
               "fast": {"url": format!("http://{fast}/")}}),
    );
    let live = SeatLive::new();
    live.set(SeatSummary {
        enabled: true,
        notify: vec![hook_channel("slow"), hook_channel("fast")],
        present: true,
        ..SeatSummary::default()
    });
    let n = Notifier::start_with(
        paths,
        live,
        Sending {
            queue: 4,
            timeout: Duration::from_secs(20),
            ..quick()
        },
    );
    let t0 = Instant::now();
    // The alarms first, then a flood of run ends behind them.
    for i in 0..3 {
        n.notify(notify::Event::Alarm, format!("alarm {i}"), "x", json!({}));
    }
    for i in 0..100 {
        n.notify(notify::Event::RunEnd, format!("end {i}"), "x", json!({}));
    }
    let took = t0.elapsed();
    assert!(took < Duration::from_millis(500), "the burst took {took:?}");
    // The fast channel has every alarm long before the slow one's first attempt
    // times out (20 s).
    let mut alarms = 0;
    while alarms < 3 {
        let m = tokio::time::timeout(Duration::from_secs(5), posted.recv())
            .await
            .expect("the fast channel waited on the slow one")
            .unwrap();
        if m.body["event"] == "alarm" {
            alarms += 1;
        }
    }
    assert!(t0.elapsed() < Duration::from_secs(5), "{:?}", t0.elapsed());
    let reports = n.take_reports();
    assert!(!reports.is_empty(), "nothing was dropped");
    assert!(
        reports.iter().all(|r| r["event"] == "run_end"),
        "{reports:?}"
    );
    assert!(n.dropped() >= 90, "{} dropped", n.dropped());
    let _ = std::fs::remove_dir_all(&dir);
}

/// What the queue drops reaches every connection as an event.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_dropped_notification_is_an_event() {
    let Some(dir) = seat_folder("dropped") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let hang = listener.local_addr().unwrap();
    tokio::spawn(async move {
        let mut held = Vec::new();
        while let Ok((s, _)) = listener.accept().await {
            held.push(s);
        }
    });
    put_secrets(&paths, json!({"slow": {"url": format!("http://{hang}/")}}));
    let live = SeatLive::new();
    live.set(SeatSummary {
        enabled: true,
        notify: vec![hook_channel("slow")],
        present: true,
        ..SeatSummary::default()
    });
    let n = Notifier::start_with(
        paths,
        live.clone(),
        Sending {
            queue: 1,
            timeout: Duration::from_secs(30),
            ..quick()
        },
    );
    let (_svc, people) = service_with(Some(&live), n.clone(), server::PERSON_GRACE).await;
    let mut p = Client::connect(people).await;
    p.ok("session.claim", json!({"name": "Operator"})).await;
    for i in 0..10 {
        n.notify(notify::Event::RunEnd, format!("end {i}"), "x", json!({}));
    }
    let i = p
        .wait_for("a dropped notification", LONG, |e| {
            e.topic() == "seat.notify_dropped"
        })
        .await;
    let e = p.events[i].data().clone();
    assert_eq!(e["event"], "run_end", "{e}");
    assert!(e["why"].as_str().unwrap().contains("queue is full"), "{e}");
    let _ = std::fs::remove_dir_all(&dir);
}

/// An alarm queued behind run ends is sent before them.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn an_alarm_goes_before_the_run_ends_waiting() {
    let Some(dir) = seat_folder("order") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);
    let (hook, mut posted) = webhook(200).await;
    put_secrets(&paths, json!({"lab": {"url": format!("http://{hook}/")}}));
    let live = SeatLive::new();
    live.set(SeatSummary {
        enabled: true,
        notify: vec![hook_channel("lab")],
        present: true,
        ..SeatSummary::default()
    });
    let n = Notifier::start_with(paths, live, quick());
    for i in 0..20 {
        n.notify(notify::Event::RunEnd, format!("end {i}"), "x", json!({}));
    }
    n.notify(notify::Event::Alarm, "the alarm", "x", json!({}));
    let mut order = Vec::new();
    while order.len() < 21 {
        let m = tokio::time::timeout(LONG, posted.recv())
            .await
            .unwrap()
            .unwrap();
        order.push(m.body["event"].as_str().unwrap_or_default().to_owned());
    }
    let at = order.iter().position(|e| e == "alarm").unwrap();
    assert!(at < 4, "the alarm went {}th: {order:?}", at + 1);
    let _ = std::fs::remove_dir_all(&dir);
}

/// A channel whose last alarms all failed lapses; what waits when the seat turns
/// off is discarded and said.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_channel_whose_alarms_fail_lapses_and_seat_off_discards_are_said() {
    let Some(dir) = seat_folder("lapse") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);
    let (bad, _posted) = webhook(500).await;
    put_secrets(&paths, json!({"lab": {"url": format!("http://{bad}/")}}));
    let live = SeatLive::new();
    let on = SeatSummary {
        enabled: true,
        notify: vec![hook_channel("lab")],
        present: true,
        ..SeatSummary::default()
    };
    live.set(on.clone());
    let n = Notifier::start_with(paths, live.clone(), quick());
    for i in 0..notify::LAPSE_AFTER {
        assert!(!n.lapsed("lab"), "lapsed after {i}");
        n.notify(notify::Event::Alarm, format!("alarm {i}"), "x", json!({}));
    }
    let t0 = Instant::now();
    while !n.lapsed("lab") {
        assert!(t0.elapsed() < LONG, "never lapsed");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    live.set(SeatSummary {
        enabled: false,
        ..on
    });
    tokio::time::sleep(Duration::from_millis(600)).await;
    n.take_reports();
    n.notify(notify::Event::Alarm, "while off", "x", json!({}));
    let t0 = Instant::now();
    loop {
        let r = n.take_reports();
        if let Some(r) = r.iter().find(|r| r["title"] == "while off") {
            assert!(r["why"].as_str().unwrap().contains("seat is off"), "{r}");
            break;
        }
        assert!(t0.elapsed() < LONG, "the discard was never said");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    let _ = std::fs::remove_dir_all(&dir);
}

// ---- walk-away and a person present ----------------------------------------------

/// A chamber whose condition holds until the test opens it; its calls recorded.
#[derive(Default)]
struct Gate {
    calls: Mutex<Vec<String>>,
    open: AtomicBool,
}

impl Gate {
    fn calls(&self) -> Vec<String> {
        self.calls.lock().unwrap().clone()
    }
}

impl InstrumentProvider for Gate {
    fn knows(&self, name: &str) -> bool {
        name == "chamber"
    }
    fn action<'a>(&'a self, i: &'a str, command: &'a str, _: &'a Value) -> Answer<'a, Value> {
        Box::pin(async move {
            self.calls.lock().unwrap().push(format!("{i} {command}"));
            Ok(json!("ok"))
        })
    }
    fn condition<'a>(&'a self, i: &'a str, _: &'a Value) -> Answer<'a, bool> {
        Box::pin(async move {
            self.calls.lock().unwrap().push(format!("{i} condition"));
            while !self.open.load(Ordering::SeqCst) {
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
            Ok(true)
        })
    }
}

/// The person hands the agent a series (`hand_off`), the agent runs a sequence
/// that waits on the gate before an action and a run; returns once it waits.
async fn gated_series(
    svc: &Arc<Service>,
    p: &mut Client,
    a: &mut Client,
    hand_off: Value,
) -> Arc<Gate> {
    let gate = Arc::new(Gate::default());
    svc.set_sequence_providers(Providers {
        confirm: None,
        instruments: Some(gate.clone()),
    });
    let short = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0);
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    p.ok("random.configure", json!({ "config": short })).await;
    p.ok("seat.hand_off", hand_off).await;
    let seq = json!({"format": "hertzforge-sequence/1", "name": "away", "steps": [
        {"step": "wait_for", "instrument": "chamber", "condition": {"at_c": 40},
         "timeout_s": 50},
        {"step": "action", "instrument": "chamber", "command": "set", "args": {"c": 20}},
        {"step": "run", "module": "random", "setup": short}
    ]});
    let loaded = a.ok("sequence.load", json!({ "sequence": seq })).await;
    assert_eq!(loaded["valid"], true, "{loaded}");
    let r = a
        .ok("seat.request", json!({"kind": "series", "sequence": true}))
        .await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
    a.ok("sequence.start", json!({})).await;
    let t0 = Instant::now();
    while gate.calls().is_empty() {
        assert!(t0.elapsed() < LONG, "the wait never began");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    gate
}

/// Poll `sequence.status` until the series ended.
async fn series_end(c: &mut Client) -> Value {
    let t0 = Instant::now();
    loop {
        let s = c.ok("sequence.status", json!({})).await;
        if matches!(s["state"].as_str(), Some("completed" | "stopped")) {
            return s;
        }
        assert!(t0.elapsed() < LONG, "the series never ended: {s}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

/// A series handed off without walk-away stops at its next step once no person has
/// been connected for the grace period; its action is never sent.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_without_walk_away_stops_when_no_person_is_connected() {
    let grace = Duration::from_millis(800);
    let (svc, people) = service_with(None, Notifier::none(), grace).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(local_agent(&svc, AGENT).await).await;
    let gate = gated_series(
        &svc,
        &mut p,
        &mut a,
        json!({"to": AGENT, "level": 3, "scope": "series"}),
    )
    .await;
    drop(p);
    tokio::time::sleep(grace + Duration::from_millis(400)).await;
    gate.open.store(true, Ordering::SeqCst);
    let done = series_end(&mut a).await;
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap_or_default();
    assert!(why.contains("no person has been connected"), "{done}");
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(
        gate.calls(),
        ["chamber condition"],
        "no action after the stop"
    );
}

/// The next run of an approved series (no sequence) is refused `person_absent`
/// once no person has been connected for the grace period.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_approved_series_starts_no_run_when_no_person_is_connected() {
    let grace = Duration::from_millis(800);
    let (svc, people) = service_with(None, Notifier::none(), grace).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(local_agent(&svc, AGENT).await).await;
    let short = sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0);
    p.ok("session.claim", json!({"name": "Operator"})).await;
    p.ok("station.select", json!({"kind": "sim"})).await;
    p.ok("random.configure", json!({ "config": short })).await;
    p.ok(
        "seat.hand_off",
        json!({"to": AGENT, "level": 3, "scope": "series"}),
    )
    .await;
    let r = a
        .ok(
            "seat.request",
            json!({"kind": "series", "runs": [{"module": "random", "config": short},
                                               {"module": "random", "config": short}]}),
        )
        .await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
    drop(p);
    tokio::time::sleep(grace + Duration::from_millis(400)).await;
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "person_absent", "{e}");
}

/// A walk-away series stops at its next step once the channel it relies on is
/// removed; its action is never sent.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_walk_away_series_stops_when_its_channel_is_removed() {
    let Some(dir) = seat_folder("lapsed") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);
    admin(&paths, &["set-password"], &[PASSWORD, PASSWORD]).unwrap();
    admin(&paths, &["enable"], &[PASSWORD]).unwrap();
    admin(&paths, &["set-ceiling", "3"], &[PASSWORD]).unwrap();
    admin(&paths, &["walk-away", "on"], &[PASSWORD]).unwrap();
    let (hook, _posted) = webhook(200).await;
    let added = admin(
        &paths,
        &["add-notify", "lab", "webhook"],
        &[PASSWORD, &format!("http://{hook}/x")],
    );
    // Windows refuses every channel for now, so there is no walk-away series to stop.
    if cfg!(windows) {
        let e = added.unwrap_err();
        assert!(e.contains("cannot be configured on Windows"), "{e}");
        return;
    }
    added.unwrap();
    let live = SeatLive::new();
    reread(&paths, &live);
    let notifier = Notifier::start_with(paths.clone(), live.clone(), quick());
    let (svc, people) = service_with(Some(&live), notifier, server::PERSON_GRACE).await;
    admin_live(&paths, &live, &["test-notify", "lab"], &[PASSWORD])
        .await
        .unwrap();
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agent_listener(&svc).await).await;
    let gate = gated_series(&svc, &mut p, &mut a, walk_away()).await;
    admin(&paths, &["remove-notify", "lab"], &[PASSWORD]).unwrap();
    reread(&paths, &live);
    gate.open.store(true, Ordering::SeqCst);
    let done = series_end(&mut a).await;
    assert_eq!(done["state"], "stopped", "{done}");
    let why = done["stop_reason"].as_str().unwrap_or_default();
    assert!(why.contains("walk-away no longer holds"), "{done}");
    assert!(
        why.contains("none is configured"),
        "the setting's reason: {done}"
    );
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(
        gate.calls(),
        ["chamber condition"],
        "no action after the stop"
    );
    let _ = std::fs::remove_dir_all(&dir);
}

// ---- email -----------------------------------------------------------------------

/// What the fake SMTP server was told.
#[derive(Debug, Default, Clone)]
struct Smtp {
    lines: Vec<String>,
    data: String,
}

/// A fake SMTP server on loopback: plain, or TLS from the first byte with
/// `tls`. It refuses the recipient with 550 when `refuse` is set.
async fn fake_smtp(
    tls: Option<tokio_rustls::TlsAcceptor>,
    refuse: bool,
) -> (SocketAddr, mpsc::UnboundedReceiver<Smtp>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let (tx, rx) = mpsc::unbounded_channel();
    tokio::spawn(async move {
        loop {
            let Ok((s, _)) = listener.accept().await else {
                return;
            };
            let tx = tx.clone();
            let tls = tls.clone();
            tokio::spawn(async move {
                let seen = match tls {
                    Some(acceptor) => match acceptor.accept(s).await {
                        Ok(s) => converse(s, refuse).await,
                        Err(_) => return,
                    },
                    None => converse(s, refuse).await,
                };
                let _ = tx.send(seen);
            });
        }
    });
    (addr, rx)
}

async fn converse<S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin>(
    s: S,
    refuse: bool,
) -> Smtp {
    use tokio::io::AsyncBufReadExt;
    let mut s = tokio::io::BufReader::new(s);
    let mut seen = Smtp::default();
    let _ = s.get_mut().write_all(b"220 fake ESMTP\r\n").await;
    let mut in_data = false;
    loop {
        let mut line = String::new();
        if s.read_line(&mut line).await.unwrap_or(0) == 0 {
            return seen;
        }
        if in_data {
            if line == ".\r\n" {
                in_data = false;
                let _ = s.get_mut().write_all(b"250 2.0.0 queued\r\n").await;
            } else {
                seen.data.push_str(&line);
            }
            continue;
        }
        let cmd = line.trim_end().to_owned();
        seen.lines.push(cmd.clone());
        let up = cmd.to_ascii_uppercase();
        let answer: &[u8] = if up.starts_with("EHLO") {
            b"250-fake\r\n250-AUTH PLAIN LOGIN\r\n250 8BITMIME\r\n"
        } else if up.starts_with("AUTH") {
            b"235 2.7.0 ok\r\n"
        } else if up.starts_with("MAIL FROM") {
            b"250 ok\r\n"
        } else if up.starts_with("RCPT TO") {
            if refuse {
                b"550 5.1.1 no such user\r\n"
            } else {
                b"250 ok\r\n"
            }
        } else if up == "DATA" {
            in_data = true;
            b"354 go on\r\n"
        } else if up == "QUIT" {
            let _ = s.get_mut().write_all(b"221 bye\r\n").await;
            return seen;
        } else if up == "RSET" || up == "NOOP" {
            b"250 ok\r\n"
        } else {
            b"502 not here\r\n"
        };
        let _ = s.get_mut().write_all(answer).await;
    }
}

fn email(host: &str, port: u16, security: Security, user: Option<&str>) -> Channel {
    Channel {
        name: "team".into(),
        kind: Kind::Email {
            host: host.into(),
            port,
            security,
            from: "station@example.org".into(),
            to: vec!["lab@example.org".into(), "lead@example.org".into()],
            user: user.map(str::to_owned),
        },
        events: notify::EVENTS.iter().map(|e| (*e).to_owned()).collect(),
        last_test: None,
    }
}

fn alarm() -> Message {
    Message::new(
        notify::Event::Alarm,
        "Hertzforge alarm: the random run ended (aborted)",
        "The random run ended: aborted. Run folder: /data/run",
        json!({}),
    )
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn email_reaches_a_local_smtp_server_signed_in() {
    let (addr, mut seen) = fake_smtp(None, false).await;
    let ch = email("127.0.0.1", addr.port(), Security::None, Some("station"));
    let secret = json!({"password": "smtp-secret-pw"});
    let answer = notify::deliver(&ch, &secret, &alarm(), &Roots::default(), LONG)
        .await
        .unwrap();
    assert_eq!(answer, "SMTP 250");
    let s = tokio::time::timeout(LONG, seen.recv())
        .await
        .unwrap()
        .unwrap();
    // AUTH PLAIN carries "\0station\0smtp-secret-pw" in base64.
    let auth = s
        .lines
        .iter()
        .find(|l| l.starts_with("AUTH"))
        .expect("signed in");
    assert!(
        auth.contains("AHN0YXRpb24Ac210cC1zZWNyZXQtcHc"),
        "{auth} ({:?})",
        s.lines
    );
    assert!(
        s.lines.iter().any(|l| l.contains("<station@example.org>")),
        "{:?}",
        s.lines
    );
    let rcpt: Vec<_> = s
        .lines
        .iter()
        .filter(|l| l.starts_with("RCPT TO"))
        .collect();
    assert_eq!(rcpt.len(), 2, "{:?}", s.lines);
    assert!(
        s.data
            .contains("Subject: Hertzforge alarm: the random run ended (aborted)"),
        "{}",
        s.data
    );
    assert!(s.data.contains("Run folder: /data/run"), "{}", s.data);

    // The server refusing the recipient is a failure, and its words never hold
    // the password.
    let (addr, _seen) = fake_smtp(None, true).await;
    let ch = email("127.0.0.1", addr.port(), Security::None, Some("station"));
    let e = notify::deliver(&ch, &secret, &alarm(), &Roots::default(), LONG)
        .await
        .unwrap_err();
    assert!(e.contains("550") || e.contains("no such user"), "{e}");
    assert!(!notify::scrub(&e, &secret).contains("smtp-secret-pw"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn email_goes_over_tls_and_refuses_a_server_it_cannot_trust() {
    let made = rcgen::generate_simple_self_signed(vec!["localhost".to_owned()]).unwrap();
    let der = made.cert.der().to_vec();
    let key = rustls::pki_types::PrivateKeyDer::try_from(made.key_pair.serialize_der()).unwrap();
    let config = rustls::ServerConfig::builder_with_provider(sds_control::agent_seat::provider())
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(vec![made.cert.der().clone()], key)
        .unwrap();
    let acceptor = tokio_rustls::TlsAcceptor::from(Arc::new(config));
    let (addr, mut seen) = fake_smtp(Some(acceptor), false).await;
    let ch = email("localhost", addr.port(), Security::Tls, Some("station"));
    let secret = json!({"password": "smtp-secret-pw"});
    let trusted = Roots { extra: vec![der] };
    let answer = notify::deliver(&ch, &secret, &alarm(), &trusted, LONG)
        .await
        .unwrap();
    assert_eq!(answer, "SMTP 250");
    let s = tokio::time::timeout(LONG, seen.recv())
        .await
        .unwrap()
        .unwrap();
    assert!(s.data.contains("Subject: Hertzforge alarm"), "{}", s.data);
    // The same server, its certificate not trusted: nothing is sent.
    let e = notify::deliver(&ch, &secret, &alarm(), &Roots::default(), LONG)
        .await
        .unwrap_err();
    assert!(!e.is_empty());
}

#[test]
fn a_mail_server_without_tls_is_refused_off_this_computer() {
    let v = email("mail.example.org", 25, Security::None, None);
    let mut j = v.to_json();
    assert!(Channel::parse(&j).is_err());
    j["host"] = json!("127.0.0.1");
    assert!(Channel::parse(&j).is_ok());
    assert!(notify::check_webhook_url("http://hooks.example.org/x").is_err());
    assert!(notify::check_webhook_url("https://hooks.example.org/x").is_ok());
    assert!(notify::check_webhook_url("http://127.0.0.1:9/x").is_ok());
}

// ---- seat.clients ----------------------------------------------------------------

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn seat_clients_answers_a_person_and_is_refused_to_an_agent() {
    let fp = "ab".repeat(32);
    let live = SeatLive::new();
    live.set(SeatSummary {
        enabled: true,
        site_ceiling: 3,
        listen: Some("10.0.0.5:8794".parse().unwrap()),
        clients: vec![
            InstalledClient {
                name: AGENT.into(),
                sha256: fp.clone(),
                ceiling: 3,
            },
            InstalledClient {
                name: "Spare agent".into(),
                sha256: "cd".repeat(32),
                ceiling: 1,
            },
        ],
        present: true,
        ..SeatSummary::default()
    });
    let (svc, people) = service(&live, Notifier::none()).await;
    let agents = agent_listener(&svc).await;
    let mut p = Client::connect(people).await;
    let mut a = Client::connect(agents).await;
    a.ok("session.state", json!({})).await;

    let r = p.ok("seat.clients", json!({})).await;
    assert_eq!(r["listen"], "10.0.0.5:8794", "{r}");
    assert_eq!(r["enabled"], true, "{r}");
    assert_eq!(
        r["clients"],
        json!([
            {"name": AGENT, "ceiling": 3, "connected": true},
            {"name": "Spare agent", "ceiling": 1, "connected": false},
        ]),
        "{r}"
    );
    let text = r.to_string();
    assert!(!text.contains(&fp) && !text.contains("sha256"), "{text}");

    let e = a.refused("seat.clients", json!({})).await;
    assert_eq!(e["reason"], "person_only", "{e}");
}
