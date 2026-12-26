//! A control service for one browser script (`tools/e2e-sim/stored_model_sim.mjs`), on the
//! simulator alone: Mixed Mode and TWR play a structure from a plant file as Random does, which
//! the service itself refuses, so the script can put the same structure under all three with a
//! resonance moved between two runs; and its time runs faster than the clock.
//!
//! This is an example of the `sds-control` package. It is never installed or shipped.
//!
//! ```text
//! cargo run --release -p sds-control --example stored_model_bench -- <port> <data folder> <speed>
//! ```
//!
//! It serves until it is ended.

use sds_control::server::{self, Service, ServiceOptions};
use tokio::net::TcpListener;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let [port, data_root, speed] = &args[..] else {
        return Err("usage: stored_model_bench <port> <data folder> <speed>".into());
    };
    let listener = TcpListener::bind(("127.0.0.1", port.parse()?)).await?;
    let at = format!("ws://{}/", listener.local_addr()?);
    let service = Service::with_options(ServiceOptions {
        bind: at.clone(),
        data_root: data_root.into(),
        sim_speed: speed.parse()?,
        simulate: true,
        plant_file_in_mixed_and_twr: true,
        ..ServiceOptions::default()
    });
    println!("stored_model_bench listening on {at}");
    server::serve(listener, service).await?;
    Ok(())
}
