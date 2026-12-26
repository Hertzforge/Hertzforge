//! A control service for tests only: the browser check of the Series board
//! (`tools/e2e-sim/series_sim.mjs`) runs it for the two things the real service cannot show
//! on any computer, an agent at the seat's side and a hardware station.
//!
//! The agent connects to a loopback port of its own, as in the service's tests
//! (`tests/series_service.rs`), with no certificate: the real agent listener is
//! `seat_test_service`'s. The hardware station's modules are a fixed list; no driver is asked
//! for anything, and nobody starts anything on it. Everything that plays is the simulator.
//!
//! This is an example of the `sds-control` package, built only by
//! `cargo build -p sds-control --examples` (or `cargo test`). It is never installed or
//! shipped: no package, installer or desktop build carries it.
//!
//! ```text
//! cargo run -p sds-control --example series_test_service -- <folder>
//! ```
//!
//! It keeps its data in `<folder>`, serves people and the agent on loopback ports the system
//! picks, writes one JSON line to standard output, `{"people", "agents", "agent",
//! "devices"}`, and ends when its standard input closes. A line `fault` there fails the
//! simulator's next read of a MIMO Random run, as a module that drops out does.

use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::mimo::adapter::{self, AdapterOptions};
use sds_control::seat::Level;
use sds_control::server::{self, Service, ServiceOptions};
use sds_control::station::{FixedScanner, NiScanner};
use std::io::BufRead;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::net::TcpListener;

/// The agent's name.
const AGENT: &str = "Bench agent";

fn device(id: &str, slot: u32, inputs: usize, outputs: usize) -> DiscoveredDevice {
    let mut d = DiscoveredDevice::new(id, "made-up module");
    d.serial = format!("T-{id}");
    d.parent = (slot > 0).then(|| "Bench".into());
    d.slot = (slot > 0).then_some(slot);
    let channels = |n: usize, kind: &str| {
        (0..n)
            .map(|k| DiscoveredChannel::new(format!("{id}/{kind}{k}"), format!("{kind}{k}")))
            .collect()
    };
    d.inputs = channels(inputs, "ai");
    d.outputs = channels(outputs, "ao");
    d
}

#[tokio::main]
async fn main() {
    let Some(dir) = std::env::args().nth(1).map(PathBuf::from) else {
        eprintln!("usage: series_test_service <folder>");
        std::process::exit(2);
    };
    std::fs::create_dir_all(&dir).expect("the folder can be made");
    let listener = TcpListener::bind("127.0.0.1:0")
        .await
        .expect("a loopback port");
    let url = format!("ws://{}/", listener.local_addr().expect("its address"));
    let scanner: Arc<dyn NiScanner> = Arc::new(FixedScanner(Ok(vec![
        device("Bench", 0, 0, 0),
        device("BenchIn", 1, 4, 0),
        device("BenchOut", 2, 0, 4),
    ])));
    let fault = Arc::new(AtomicBool::new(false));
    let mut mimo = AdapterOptions::local(&dir, scanner.clone());
    mimo.sim_speed = 1.0;
    mimo.sim_fault = Some(fault.clone());
    let service = Service::with_options(ServiceOptions {
        bind: url.clone(),
        scanner,
        mimo_driver: Some(adapter::factory(mimo)),
        data_root: dir.clone(),
        capture_root: Some(dir),
        ..ServiceOptions::default()
    });
    service.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
    let agents = TcpListener::bind("127.0.0.1:0")
        .await
        .expect("a loopback port");
    let agents_url = format!("ws://{}/", agents.local_addr().expect("its address"));
    tokio::spawn(server::serve(listener, service.clone()));
    tokio::spawn(server::serve_as_agent(
        agents,
        service.clone(),
        AgentClient::for_tests(AGENT, Level::Run),
    ));
    println!(
        "{}",
        serde_json::json!({"people": url, "agents": agents_url, "agent": AGENT,
                           "devices": ["BenchIn", "BenchOut"]})
    );
    // Until standard input closes.
    let _ = tokio::task::spawn_blocking(move || {
        for line in std::io::stdin().lock().lines().map_while(Result::ok) {
            if line == "fault" {
                fault.store(true, Ordering::SeqCst);
            }
        }
    })
    .await;
    service.shutdown().await;
}
