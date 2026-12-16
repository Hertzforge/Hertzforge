//! `dt9837_selftest`: the bench's first step with a DT9837A.
//!
//! Lists the modules the driver sees, opens the first DT9837A, prints its
//! identity and the rate the card gives for a few requests, then reads one
//! second from each input with the IEPE current off. The output is never
//! driven unless `--drive-1v` is given; then it plays a 1.0 V peak, 100 Hz
//! sine for one second with the output ceiling set to 1.0 V, and stops with
//! the controlled taper.
//!
//! ```text
//! cargo run -p hertzforge-hal-dt9837 --example dt9837_selftest -- [--drive-1v] [--emulated]
//! ```
//!
//! `--emulated` runs the same steps on the emulator. Set
//! `HERTZFORGE_ULDAQ_PATH` to a `libuldaq` build that is not on the default
//! search path.

use hertzforge_hal::{AcquisitionConfig, Backend, InputRead};
use hertzforge_hal_dt9837::{enumerate, DriverChoice, Dt9837Backend, DtConfig, PRODUCT};
use std::time::{Duration, Instant};

const RATE_REQUESTS_HZ: [f64; 4] = [10_000.0, 25_600.0, 48_000.0, 51_200.0];
const READ_RATE_HZ: f64 = 51_200.0;
const BLOCK: usize = 1024;
const DRIVE_PEAK_V: f64 = 1.0;
const DRIVE_TONE_HZ: f64 = 100.0;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let Some(bad) = args
        .iter()
        .find(|a| *a != "--drive-1v" && *a != "--emulated")
    {
        eprintln!("unknown argument {bad:?}; use --drive-1v and/or --emulated");
        std::process::exit(2);
    }
    let drive = args.iter().any(|a| a == "--drive-1v");
    let choice = if args.iter().any(|a| a == "--emulated") {
        DriverChoice::Emulator
    } else {
        DriverChoice::Native
    };
    if let Err(e) = run(choice, drive) {
        eprintln!("FAILED: {e}");
        std::process::exit(1);
    }
}

fn run(choice: DriverChoice, drive: bool) -> Result<(), String> {
    let devices = enumerate(choice).map_err(|e| e.to_string())?;
    println!("driver sees {} module(s)", devices.len());
    for d in &devices {
        println!(
            "  {} product {:?} serial {:?}{}",
            d.id,
            d.product,
            d.serial,
            if d.simulated { " (simulated)" } else { "" }
        );
    }
    let dev = devices
        .iter()
        .find(|d| d.product.trim() == PRODUCT)
        .ok_or_else(|| format!("no {PRODUCT} found"))?;
    let inputs: Vec<String> = dev.inputs.iter().map(|c| c.id.clone()).collect();

    // The rate ladder: what the card programs for each request.
    println!("rate ladder (inputs only):");
    for (k, req) in RATE_REQUESTS_HZ.iter().copied().enumerate() {
        let cfg = DtConfig::from_physical(&inputs, &[]).map_err(|e| e.to_string())?;
        let mut b = Dt9837Backend::new(choice, cfg, AcquisitionConfig::new(req, BLOCK));
        match b.open() {
            Ok(()) => {
                if k == 0 {
                    if let Some(id) = b.identity() {
                        println!(
                            "  identity: {} serial {:?} firmware {:?}{}",
                            id.product,
                            id.serial,
                            id.firmware,
                            if id.emulated { " (emulated)" } else { "" }
                        );
                    }
                    println!("  clock: {}", b.clock_reason());
                }
                println!(
                    "  request {req:>8.1} Hz -> {:.4} Hz",
                    b.caps().sample_rate_hz
                );
                let _ = b.close();
            }
            Err(e) => println!("  request {req:>8.1} Hz -> refused: {e}"),
        }
    }

    // One second from each input, IEPE off: from_physical plans every input
    // single-ended, DC coupled, on the +/-10 V range.
    let outputs: Vec<String> = if drive {
        dev.outputs.iter().map(|c| c.id.clone()).collect()
    } else {
        Vec::new()
    };
    let mut cfg = DtConfig::from_physical(&inputs, &outputs).map_err(|e| e.to_string())?;
    if let Some(o) = cfg.output.as_mut() {
        o.ceiling_v = DRIVE_PEAK_V;
    }
    let n_in = cfg.n_inputs();
    let mut b = Dt9837Backend::new(choice, cfg, AcquisitionConfig::new(READ_RATE_HZ, BLOCK));
    b.open().map_err(|e| e.to_string())?;
    let rate = b.caps().sample_rate_hz;
    b.arm().map_err(|e| e.to_string())?;
    b.start().map_err(|e| e.to_string())?;
    let want = rate.round() as usize;
    let mut buf = vec![0.0f32; BLOCK * n_in];
    let mut got: Vec<Vec<f64>> = vec![Vec::with_capacity(want); n_in];
    let mut phase = 0.0f64;
    let step = 2.0 * std::f64::consts::PI * DRIVE_TONE_HZ / rate;
    let mut tone = Vec::new();
    let deadline = Instant::now() + Duration::from_secs(5);
    let mut result = Ok(());
    while got[0].len() < want {
        if Instant::now() > deadline {
            result = Err("the input did not deliver one second within 5 s".to_string());
            break;
        }
        match b.read_input(&mut buf) {
            Ok(InputRead::Frames(n)) => {
                for f in 0..n {
                    for (c, col) in got.iter_mut().enumerate() {
                        col.push(buf[f * n_in + c] as f64);
                    }
                }
            }
            Ok(InputRead::NoDataYet) => std::thread::sleep(Duration::from_millis(1)),
            Ok(InputRead::Ended) => {
                result = Err("the input ended".to_string());
                break;
            }
            Err(e) => {
                result = Err(e.to_string());
                break;
            }
        }
        if drive {
            if let Some(space) = b.output_space().filter(|s| *s > 0) {
                tone.clear();
                for _ in 0..space {
                    tone.push((DRIVE_PEAK_V * phase.sin()) as f32);
                    phase += step;
                }
                if let Err(e) = b.write_drive(&tone) {
                    result = Err(e.to_string());
                    break;
                }
            }
        }
    }
    let _ = b.stop();
    for w in b.take_warnings() {
        println!("  warning: {w}");
    }
    if let Some(off) = b.output_to_input_offset_frames() {
        println!("  output-to-input offset: {off} frames");
    }
    let overloads = b.input_overloads();
    let _ = b.close();
    result?;
    println!(
        "one second at {rate:.4} Hz, IEPE off{}:",
        if drive { ", driving 1.0 V peak" } else { "" }
    );
    for (c, col) in got.iter().enumerate() {
        let n = col.len().max(1) as f64;
        let mean = col.iter().sum::<f64>() / n;
        let rms = (col.iter().map(|v| v * v).sum::<f64>() / n).sqrt();
        let (lo, hi) = col
            .iter()
            .fold((f64::MAX, f64::MIN), |(l, h), v| (l.min(*v), h.max(*v)));
        println!(
            "  {}: mean {mean:+.5} V  rms {rms:.5} V  min {lo:+.5} V  max {hi:+.5} V  overload {}",
            inputs[c],
            overloads.get(c).copied().unwrap_or(false)
        );
    }
    Ok(())
}
