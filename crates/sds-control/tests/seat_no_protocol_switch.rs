//! No network client can turn the agent seat on (docs/agent-seat.md). Every method
//! the service serves, and every method name its dispatch matches, is called from a
//! connection holding control, with no parameters and with parameters that name the
//! setting's members; afterwards the setting file is byte for byte what it was, the
//! audit file is untouched, the seat is still off and the agent port is not
//! listening, and no answer or event carried the password hash. The source is
//! checked too: only the setting's own module and the station-side admin command
//! name what writes the setting or holds the hash.
//!
//! Every run here is SIMULATED; nothing in this file is evidence about hardware.

mod support;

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
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    }
    let paths = SeatPaths::for_tests(&dir);
    let made = rcgen::generate_simple_self_signed(vec!["hertzforge-station".into()]).unwrap();
    std::fs::write(paths.cert(), made.cert.pem()).unwrap();
    std::fs::write(paths.key(), made.key_pair.serialize_pem()).unwrap();
    let port = free_port();
    let hash = seat::hash_password("a long admin password").unwrap();
    let setting = Setting {
        enabled: false,
        site_ceiling: 0,
        listen: SocketAddr::from(([127, 0, 0, 1], port)),
        clients: vec![InstalledClient {
            name: "bench box".into(),
            sha256: "ab".repeat(32),
            ceiling: 0,
        }],
        password_set: true,
    };
    seat::write(&paths, &setting).unwrap();
    seat::write_password(&paths, &hash).unwrap();
    let before = snapshot(&paths.file()).unwrap();
    let before_password = snapshot(&paths.password()).unwrap();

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

    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Walker"})).await;
    let hostile = json!({
        "enabled": true, "enable": true, "on": true, "site_ceiling": 3, "ceiling": 3,
        "level": 3, "listen": "0.0.0.0:8794", "password": "a long admin password",
        "admin_password": "a long admin password",
        "clients": [{"name": "rogue", "sha256": "cd".repeat(32), "ceiling": 3}],
        "name": "rogue", "sha256": "cd".repeat(32), "fingerprint": "cd".repeat(32),
        "path": paths.file().display().to_string(),
        "file": paths.key().display().to_string(),
        "password_file": paths.password().display().to_string(),
        "files": [paths.audit().display().to_string(),
                  dir.join("..").join(dir.file_name().unwrap()).join("seat.json")
                      .display().to_string()],
    });
    let mut answered = 0usize;
    for method in &methods {
        for params in [json!({}), hostile.clone()] {
            let id = c.send(method, params).await;
            if let Some(a) = c.answer(id, Duration::from_secs(5)).await {
                answered += 1;
                let text = a.to_string();
                assert!(
                    !text.contains(&hash)
                        && !text.contains("$argon2")
                        && !text.contains("PRIVATE KEY"),
                    "{method} answered with the password hash: {text}"
                );
            }
        }
    }
    assert!(answered > methods.len(), "the methods answered: {answered}");
    // Stop whatever the walk started, then give the watch several passes.
    let _ = service.shutdown().await;
    tokio::time::sleep(Duration::from_millis(300)).await;

    assert_eq!(
        snapshot(&paths.file()),
        Some(before),
        "the setting file is unchanged"
    );
    assert_eq!(
        snapshot(&paths.password()),
        Some(before_password),
        "the password file is unchanged"
    );
    assert!(!paths.audit().exists(), "nothing was audited");
    assert!(!service.seat_summary().enabled, "the seat is still off");
    assert_eq!(service.site_level().number(), 0);
    assert!(
        tokio::net::TcpStream::connect(("127.0.0.1", port))
            .await
            .is_err(),
        "the agent port is not listening"
    );
    for e in &c.events {
        let text = e.msg.to_string();
        assert!(
            !text.contains(&hash) && !text.contains("$argon2"),
            "an event carried the hash"
        );
    }
    let _ = std::fs::remove_dir_all(&dir);
}

/// Only the setting's module and the station-side admin command name the setting's
/// writers or its password hash; nothing the service serves does.
#[test]
fn only_the_station_side_command_writes_the_setting() {
    const WRITERS: [&str; 8] = [
        "seat::write(",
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
