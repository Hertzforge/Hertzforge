//! A control service for tests only, with the agent seat on and its setting in a
//! folder the test names: the Python client's end-to-end test of an agent over the
//! agent listener (`tests/test_client_agent_seat.py`) runs it, because the real
//! service reads the seat setting only from the station's system folder, which only
//! an administrator can write.
//!
//! This is an example of the `sds-control` package, built only by
//! `cargo build -p sds-control --examples` (or `cargo test`), and only with the
//! package's `seat-test-folder` feature, which its own dev-dependency turns on. It is
//! never installed or shipped: no package, installer or desktop build carries it.
//!
//! ```text
//! cargo run -p sds-control --example seat_test_service -- <folder>
//! ```
//!
//! In `<folder>` (made if missing) it writes a seat setting that is on, with a site
//! ceiling of 3, an admin password file, the station's certificate and key, and one
//! installed agent client, `test agent` at ceiling 3, with its own certificate and
//! key (`agent_cert.pem`, `agent_key.pem`). Run records go under `<folder>/data`.
//! It serves people on a loopback port and agents on another, both picked by the
//! system, all on the simulator, and writes one JSON line to standard output:
//! `{"people","agents","station_cert","station_key","station_sha256","agent","agent_cert",
//! "agent_key"}`.
//! It ends when its standard input closes.

use sds_control::agent_seat;
use sds_control::seat_setting::{self as seat, InstalledClient, SeatLive, SeatPaths, Setting};
use sds_control::server::{self, Service, ServiceOptions};
use std::io::Read;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::time::Duration;
use tokio::net::TcpListener;

/// The installed agent client's name.
const AGENT: &str = "test agent";

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .expect("a loopback port")
        .local_addr()
        .expect("its address")
        .port()
}

fn write_pem(path: &std::path::Path, text: &str, mode: u32) {
    seat::write_atomic(path, text.as_bytes(), mode).expect("the folder is writable");
}

#[tokio::main]
async fn main() {
    let Some(dir) = std::env::args().nth(1).map(PathBuf::from) else {
        eprintln!("usage: seat_test_service <folder>");
        std::process::exit(2);
    };
    std::fs::create_dir_all(&dir).expect("the folder can be made");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755))
            .expect("the folder's mode can be set");
    }
    let paths = SeatPaths::for_tests(&dir);

    let station = rcgen::generate_simple_self_signed(vec!["hertzforge-station".into()])
        .expect("a station certificate");
    write_pem(&paths.cert(), &station.cert.pem(), 0o644);
    write_pem(&paths.key(), &station.key_pair.serialize_pem(), 0o600);
    let agent = rcgen::generate_simple_self_signed(vec![AGENT.into()]).expect("a certificate");
    let agent_cert = dir.join("agent_cert.pem");
    let agent_key = dir.join("agent_key.pem");
    write_pem(&agent_cert, &agent.cert.pem(), 0o644);
    write_pem(&agent_key, &agent.key_pair.serialize_pem(), 0o600);

    let agents = SocketAddr::from(([127, 0, 0, 1], free_port()));
    seat::write_password(
        &paths,
        &seat::hash_password("a test admin password").expect("a hash"),
    )
    .expect("the password file is writable");
    seat::write(
        &paths,
        &Setting {
            enabled: true,
            site_ceiling: 3,
            listen: agents,
            clients: vec![InstalledClient {
                name: AGENT.into(),
                sha256: seat::fingerprint(agent.cert.der()),
                ceiling: 3,
            }],
            password_set: true,
            walk_away: false,
            notify: Vec::new(),
        },
    )
    .expect("the setting is writable");

    let data = dir.join("data");
    std::fs::create_dir_all(&data).expect("the data folder can be made");
    let listener = TcpListener::bind("127.0.0.1:0")
        .await
        .expect("a loopback port");
    let people = listener.local_addr().expect("its address");
    let live = SeatLive::new();
    let mut options = ServiceOptions {
        bind: format!("ws://{people}/"),
        data_root: data.clone(),
        capture_root: Some(data),
        ..ServiceOptions::default()
    };
    options.record.seat = Some(live.clone());
    let service = Service::with_options(options);
    let _watch = agent_seat::spawn(paths, live, service.clone(), Duration::from_millis(200));
    tokio::spawn(server::serve(listener, service.clone()));

    // The agent listener is open once the setting has been read.
    for _ in 0..100 {
        if tokio::net::TcpStream::connect(agents).await.is_ok() {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    println!(
        "{}",
        serde_json::json!({
            "people": format!("ws://{people}/"),
            "agents": format!("wss://{agents}/"),
            "station_cert": dir.join(seat::CERT),
            "station_key": dir.join(seat::KEY),
            "station_sha256": seat::fingerprint(station.cert.der()),
            "agent": AGENT,
            "agent_cert": agent_cert,
            "agent_key": agent_key,
        })
    );

    // Until standard input closes.
    let _ = tokio::task::spawn_blocking(|| {
        let mut sink = Vec::new();
        let _ = std::io::stdin().read_to_end(&mut sink);
    })
    .await;
    service.shutdown().await;
}
