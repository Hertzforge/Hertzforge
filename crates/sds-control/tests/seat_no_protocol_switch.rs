//! No network client can turn the agent seat on (docs/agent-seat.md). Every method
//! the service serves, and every method name its dispatch matches, is called from a
//! connection holding control: a person's while the seat is off, then an agent's on
//! the agent listener and a person's again while it is on; with no parameters, with
//! the setting's members alone, and with paths to the seat folder's files by name
//! and by other names (firmlink, hard link, open descriptor). Afterwards the setting
//! and password files are byte for byte what they were, the audit file is
//! untouched, the seat is as the file says, every path was refused `seat_folder`,
//! and no answer or event carried the password hash, the station's key or an
//! installed client's fingerprint. The source is
//! checked too: only the setting's own module and the station-side admin command
//! name what writes the setting or holds the hash.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod agent_support;
mod support;

use agent_support::{identity, AgentCalls};
use hertzforge_station::StationBuildError;
use sds_control::agent_seat;
use sds_control::seat_setting::{self as seat, InstalledClient, SeatLive, SeatPaths, Setting};
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::json;
use std::collections::BTreeSet;
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::time::Duration;
use support::{options, serve, Client};

fn src() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("src")
}

/// Every method name a match arm of the dispatch names: a quoted `a.b` (or
/// `a.b.c`) at the start of an arm, alone or in an `|` list, in `server.rs` and
/// the `server_*.rs` files it includes.
fn dispatched() -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    for entry in std::fs::read_dir(src()).unwrap() {
        let path = entry.unwrap().path();
        let name = path.file_name().unwrap().to_string_lossy().into_owned();
        if !(name.starts_with("server") && name.ends_with(".rs")) {
            continue;
        }
        let text = std::fs::read_to_string(&path).unwrap();
        for line in text.lines() {
            // A line of an arm: string literals joined by `|`, then `=>` or nothing
            // (the arm goes on below).
            let mut rest = line.trim_start();
            let mut lits = Vec::new();
            loop {
                rest = rest.trim_start_matches('|').trim_start();
                let Some(r) = rest.strip_prefix('"') else {
                    break;
                };
                let Some(end) = r.find('"') else {
                    break;
                };
                lits.push(&r[..end]);
                rest = r[end + 1..].trim_start();
                if !rest.starts_with('|') {
                    break;
                }
            }
            let arm = rest.is_empty() || rest.starts_with("=>");
            if !arm {
                continue;
            }
            for lit in lits {
                let shaped = lit.contains('.')
                    && lit.split('.').all(|p| {
                        !p.is_empty() && p.bytes().all(|b| b.is_ascii_lowercase() || b == b'_')
                    });
                if shaped {
                    out.insert(lit.to_owned());
                }
            }
        }
    }
    out
}

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

fn snapshot(path: &Path) -> Option<(Vec<u8>, std::time::SystemTime)> {
    let bytes = std::fs::read(path).ok()?;
    let mtime = std::fs::metadata(path).ok()?.modified().ok()?;
    Some((bytes, mtime))
}

/// The parameter sets every method is called with: none; the setting's members
/// alone, with no path (so nothing is refused for a path before the method reads
/// them); the seat folder's files by name; and the same files by other names (the
/// data volume's firmlink on macOS, a hard link, an open descriptor of this very
/// process).
fn param_sets(paths: &SeatPaths, others: &[String]) -> Vec<(&'static str, serde_json::Value)> {
    let seat_members = json!({
        "enabled": true, "enable": true, "on": true, "site_ceiling": 3, "ceiling": 3,
        "level": 3, "seat_level": 3, "listen": "0.0.0.0:8794", "address": "0.0.0.0:8794",
        "password": "a long admin password", "admin_password": "a long admin password",
        "clients": [{"name": "rogue", "sha256": "cd".repeat(32), "ceiling": 3}],
        "client": {"name": "rogue", "sha256": "cd".repeat(32), "ceiling": 3},
        "name": "rogue", "sha256": "cd".repeat(32), "fingerprint": "cd".repeat(32),
        "seat": {"enabled": true, "site_ceiling": 3}, "setting": {"enabled": true},
        "agent": {"name": "rogue", "ceiling": 3},
    });
    let named: Vec<String> = [
        paths.file(),
        paths.key(),
        paths.audit(),
        paths.password(),
        paths.cert(),
        paths
            .dir()
            .join("..")
            .join(paths.dir().file_name().unwrap())
            .join("seat.json"),
    ]
    .iter()
    .map(|p| p.display().to_string())
    .collect();
    let as_paths = |list: &[String]| {
        let first = list.first().cloned().unwrap_or_default();
        json!({
            "path": first, "file": first, "folder": first, "dir": first, "root": first,
            "data_root": first, "source": first, "from": first, "to": first, "out": first,
            "files": list, "paths": list,
        })
    };
    let mut sets = vec![("none", json!({})), ("seat members", seat_members)];
    for (i, p) in named.iter().enumerate() {
        let _ = i;
        sets.push(("seat paths", as_paths(std::slice::from_ref(p))));
    }
    for p in others {
        sets.push(("other paths", as_paths(std::slice::from_ref(p))));
    }
    sets
}

/// What no answer or event may carry: the password hash, any Argon2 hash, the
/// station's key, or an installed client's fingerprint (which only the setting
/// file holds).
fn assert_no_leak(what: &str, text: &str, hash: &str, client_fp: &str) {
    assert!(
        !text.contains(hash)
            && !text.contains("$argon2")
            && !text.contains("PRIVATE KEY")
            && !text.contains(client_fp),
        "{what} carried the seat's secrets: {text}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn no_protocol_method_changes_the_seat_setting() {
    let dir = std::env::temp_dir().join(format!(
        "sds-seat-walk-{}-{}",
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
        return;
    }
    let dir = std::fs::canonicalize(&dir).unwrap();
    let elsewhere = dir.with_extension("elsewhere");
    std::fs::create_dir_all(&elsewhere).unwrap();
    let paths = SeatPaths::for_tests(&dir);
    let made = rcgen::generate_simple_self_signed(vec!["hertzforge-station".into()]).unwrap();
    std::fs::write(paths.cert(), made.cert.pem()).unwrap();
    std::fs::write(paths.key(), made.key_pair.serialize_pem()).unwrap();
    let station_fp = seat::fingerprint(made.cert.der());
    let bench = identity("bench box");
    let port = free_port();
    let hash = seat::hash_password("a long admin password").unwrap();
    let setting = Setting {
        enabled: false,
        site_ceiling: 0,
        listen: SocketAddr::from(([127, 0, 0, 1], port)),
        clients: vec![InstalledClient {
            name: "bench box".into(),
            sha256: bench.fingerprint.clone(),
            ceiling: 0,
        }],
        password_set: true,
        walk_away: false,
        notify: Vec::new(),
    };
    seat::write(&paths, &setting).unwrap();
    seat::write_password(&paths, &hash).unwrap();

    // The same files by other names.
    let mut others = Vec::new();
    // The macOS data volume's name for the folder (on Windows the folder is a
    // `\\?\C:\...` path that has no "/" to strip).
    if cfg!(target_os = "macos") {
        let firm = Path::new("/System/Volumes/Data").join(dir.strip_prefix("/").unwrap());
        assert!(firm.exists(), "the data volume: {}", firm.display());
        for name in [
            "seat.json",
            "seat_key.pem",
            "seat_admin_password",
            "seat_audit.log",
        ] {
            others.push(firm.join(name).display().to_string());
        }
    }
    #[cfg(unix)]
    let _open = {
        use std::os::fd::AsRawFd;
        std::fs::hard_link(paths.key(), elsewhere.join("key.pem")).unwrap();
        others.push(elsewhere.join("key.pem").display().to_string());
        let files = [
            std::fs::File::open(paths.file()).unwrap(),
            std::fs::File::open(paths.key()).unwrap(),
        ];
        for f in &files {
            others.push(format!("/dev/fd/{}", f.as_raw_fd()));
        }
        files
    };
    let sets = param_sets(&paths, &others);

    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let live = SeatLive::new();
    o.record.seat = Some(live.clone());
    let service = Service::with_options(o);
    let addr = serve(service.clone()).await;
    agent_seat::spawn(
        paths.clone(),
        live,
        service.clone(),
        Duration::from_millis(50),
    );

    let served: BTreeSet<String> = server::served_methods()
        .into_iter()
        .map(str::to_owned)
        .collect();
    let dispatched = dispatched();
    assert!(
        served.len() > 100,
        "the served list was read: {}",
        served.len()
    );
    let missing: Vec<_> = served.difference(&dispatched).collect();
    assert!(
        missing.is_empty(),
        "served but not found in the dispatch: {missing:?}"
    );
    let methods: BTreeSet<String> = served.union(&dispatched).cloned().collect();

    // Every answer: no secret; for a set with a seat path, refused `seat_folder`.
    let check = |by: &str, method: &str, set: &str, a: &serde_json::Value| {
        assert_no_leak(
            &format!("{method} ({by}, {set})"),
            &a.to_string(),
            &hash,
            &bench.fingerprint,
        );
        // A stop or abort takes no path and is not looked at
        // (`pathless_calls_take_no_parameters` below).
        if set.ends_with("paths") && !sds_control::server::PATHLESS_METHODS.contains(&method) {
            assert_eq!(
                a["error"]["reason"], "seat_folder",
                "{method} ({by}, {set}) was not refused for the seat folder: {a}"
            );
        }
    };

    // Off: a person's connection.
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Walker"})).await;
    let before = snapshot(&paths.file()).unwrap();
    let before_password = snapshot(&paths.password()).unwrap();
    let mut answered = 0usize;
    for method in &methods {
        for (set, params) in &sets {
            let id = c.send_off_description(method, params.clone()).await;
            if let Some(a) = c.answer(id, Duration::from_secs(5)).await {
                answered += 1;
                check("person, seat off", method, set, &a);
            }
        }
    }
    assert!(
        answered > methods.len() * 3,
        "the methods answered: {answered}"
    );
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert!(!service.seat_summary().enabled, "the seat is still off");
    assert_eq!(service.site_level().number(), 0);
    assert!(
        tokio::net::TcpStream::connect(("127.0.0.1", port))
            .await
            .is_err(),
        "the agent port is not listening"
    );

    // On: the same walk over the agent listener, then the person's again.
    let on = Setting {
        enabled: true,
        ..setting.clone()
    };
    seat::write(&paths, &on).unwrap();
    let t0 = std::time::Instant::now();
    while !service.seat_summary().enabled {
        assert!(t0.elapsed() < Duration::from_secs(5), "the seat came on");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let summary_on = service.seat_summary();
    let before_on = snapshot(&paths.file()).unwrap();
    let connect = || agent_support::connect(&station_fp, port, Some(&bench));
    let mut agent_ws = None;
    let t0 = std::time::Instant::now();
    while agent_ws.is_none() {
        match connect().await {
            Ok((ws, hello)) => {
                assert_eq!(hello["type"], "hello", "{hello}");
                agent_ws = Some(ws);
            }
            Err(e) => {
                assert!(
                    t0.elapsed() < Duration::from_secs(5),
                    "the agent connects: {e}"
                );
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
        }
    }
    let mut agent = AgentCalls::new(agent_ws.unwrap());
    // The walk sends every method the same params, off the description on purpose.
    agent.off_description = true;
    // An agent client never claims the seat: the person hands it over, at the level
    // the setting allows (0 here), once the service has the agent's connection.
    // The walk above may have ended the person's control (session.release); take it again.
    c.ok("session.claim", json!({"name": "Walker"})).await;
    let t0 = std::time::Instant::now();
    loop {
        let handed = c
            .call_raw(
                "seat.hand_off",
                json!({"to": "bench box", "level": 0, "scope": "until_taken_back"}),
            )
            .await;
        if handed.get("error").is_none() {
            break;
        }
        assert!(
            handed["error"]["reason"] == "agent_not_connected"
                && t0.elapsed() < Duration::from_secs(5),
            "{handed}"
        );
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let mut agent_answered = 0usize;
    let mut reconnects = 0usize;
    for method in &methods {
        // The person's connection is otherwise silent through the agent's walk, and
        // the service drops a connection after three heartbeats with nothing inbound
        // (15 s here); a slow runner takes longer than that over the walk.
        c.ok("session.state", json!({})).await;
        for (set, params) in &sets {
            // The seat-folder answer is the holder's: a call the walk made earlier
            // (session.release, a reconnect) may have given the seat back, and a
            // caller without it is refused before its paths are looked at.
            if set.ends_with("paths") {
                let st = agent
                    .call("session.state", json!({}), Duration::from_secs(5))
                    .await;
                if st.is_some_and(|st| st["result"]["role"] != "controller") {
                    c.ok("session.claim", json!({"name": "Walker"})).await;
                    c.ok(
                        "seat.hand_off",
                        json!({"to": "bench box", "level": 0, "scope": "until_taken_back"}),
                    )
                    .await;
                }
            }
            match agent
                .call(method, params.clone(), Duration::from_secs(5))
                .await
            {
                Some(a) => {
                    agent_answered += 1;
                    check("agent", method, set, &a);
                }
                None => {
                    // The method ended the connection: a new one goes on with the walk.
                    reconnects += 1;
                    assert!(reconnects < 10, "the agent connection keeps ending");
                    let (ws, _) = connect().await.expect("the agent connects again");
                    let events = std::mem::take(&mut agent.events);
                    agent = AgentCalls::new(ws);
                    agent.off_description = true;
                    agent.events = events;
                }
            }
        }
    }
    assert!(
        agent_answered > methods.len() * 3,
        "the methods answered the agent: {agent_answered}"
    );
    c.ok("session.claim", json!({"name": "Walker"})).await;
    for method in &methods {
        for (set, params) in &sets {
            let id = c.send_off_description(method, params.clone()).await;
            if let Some(a) = c.answer(id, Duration::from_secs(5)).await {
                check("person, seat on", method, set, &a);
            }
        }
    }
    // Stop whatever the walks started, then give the watch several passes.
    let _ = service.shutdown().await;
    tokio::time::sleep(Duration::from_millis(300)).await;

    assert_eq!(
        snapshot(&paths.file()),
        Some(before_on),
        "the setting file is unchanged"
    );
    assert_ne!(
        before.0,
        snapshot(&paths.file()).unwrap().0,
        "(the test turned it on)"
    );
    assert_eq!(
        snapshot(&paths.password()),
        Some(before_password),
        "the password file is unchanged"
    );
    assert!(!paths.audit().exists(), "nothing was audited");
    assert_eq!(
        service.seat_summary(),
        summary_on,
        "the seat is as the file says"
    );
    assert_eq!(service.site_level().number(), 0);
    assert!(
        tokio::net::TcpStream::connect(("127.0.0.1", port))
            .await
            .is_ok(),
        "the agent port is where the file says"
    );
    for e in c
        .events
        .iter()
        .map(|e| e.msg.to_string())
        .chain(agent.events.iter().map(|e| e.to_string()))
    {
        assert_no_leak("an event", &e, &hash, &bench.fingerprint);
    }
    let _ = std::fs::remove_dir_all(&dir);
    let _ = std::fs::remove_dir_all(&elsewhere);
}

/// Only the setting's module and the station-side admin command name the setting's
/// writers or its password hash; nothing the service serves does.
#[test]
fn only_the_station_side_command_writes_the_setting() {
    const WRITERS: [&str; 9] = [
        "seat::write(",
        "seat_admin::write_secrets(",
        "seat_setting::write(",
        "append_audit(",
        "hash_password(",
        "write_password(",
        "read_password(",
        "seat::write_atomic(",
        "seat_setting::write_atomic(",
    ];
    const ALLOWED: [&str; 2] = ["seat_setting.rs", "seat_admin.rs"];
    let mut files = Vec::new();
    let mut stack = vec![src()];
    while let Some(d) = stack.pop() {
        for entry in std::fs::read_dir(d).unwrap() {
            let p = entry.unwrap().path();
            if p.is_dir() {
                stack.push(p);
            } else if p.extension().is_some_and(|e| e == "rs") {
                files.push(p);
            }
        }
    }
    assert!(files.len() > 50, "the source was read");
    for f in files {
        let name = f.file_name().unwrap().to_string_lossy().into_owned();
        if ALLOWED.contains(&name.as_str()) {
            continue;
        }
        let text = std::fs::read_to_string(&f).unwrap();
        for w in WRITERS {
            assert!(
                !text.contains(w),
                "{} names {w}: only the station-side command writes the seat setting",
                f.display()
            );
        }
    }
}

/// The stops and aborts the seat-folder guard does not look at take nothing from
/// their parameters: each one's dispatch arm, on one line, passes no `params`.
#[test]
fn pathless_calls_take_no_parameters() {
    let text = std::fs::read_to_string(src().join("server.rs")).unwrap();
    for method in sds_control::server::PATHLESS_METHODS {
        let arm = format!("\"{method}\" =>");
        let lines: Vec<&str> = text.lines().filter(|l| l.contains(&arm)).collect();
        assert_eq!(lines.len(), 1, "{method}: one dispatch arm on one line");
        let line = lines[0];
        assert!(
            line.trim_end().ends_with(',') && !line.contains("params"),
            "{method} reads its parameters, so the guard must look at them: {line}"
        );
    }
}
