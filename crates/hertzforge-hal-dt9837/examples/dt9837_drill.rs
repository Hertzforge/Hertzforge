//! `dt9837_drill`: one run on a DT9837A's output, ended one way, with the moment it was
//! ended printed, for an instrument on the output to time against.
//!
//! ```text
//! cargo run --release -p hertzforge-hal-dt9837 --example dt9837_drill -- <mode> [options]
//!
//!   silent   open, play silence, stop, close
//!   stop     a tone, then a controlled stop, then close
//!   abort    a tone, then the emergency stop, then close
//!   starve   a tone, then no more drive and no more calls
//!   hold     a tone for --seconds, for whoever pulls the cable or ends the process
//!
//!   --emulated      the emulator in place of the card
//!   --seconds <s>   how long the run lasts before it is ended (1.5)
//!   --again         after `abort` or `starve`, arm again and play a second tone to a stop
//!   --rate <Hz>     the sample rate (51200); the driver queues more time at a low one
//! ```
//!
//! The tone is 1 kHz at 0.5 V peak, the output's ceiling 1.0 V. Nothing may be on the output
//! but input 0 and the instrument. Each line `EVENT <what> <seconds>` is the host's clock,
//! seconds since 1970.

use hertzforge_hal::{AcquisitionConfig, Backend, InputRead};
use hertzforge_hal_dt9837::{enumerate, DriverChoice, Dt9837Backend, DtConfig, Multirate, PRODUCT};
use std::io::Write;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const TONE_V: f64 = 0.5;
const CEILING_V: f64 = 1.0;
const BLOCK: usize = 1024;

fn event(what: &str) {
    let t = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    println!("EVENT {what} {:.6}", t.as_secs_f64());
    let _ = std::io::stdout().flush();
}

/// The run is told now; closing a card that is gone takes seconds more.
fn told(why: String) -> String {
    event("told");
    why
}

/// Start the armed run and play the tone for `seconds`.
fn play(
    b: &mut Multirate<Dt9837Backend>,
    level: f64,
    seconds: f64,
    started: &str,
) -> Result<(), String> {
    b.start().map_err(|e| format!("start: {e}"))?;
    event(started);
    let rate = b.caps().sample_rate_hz;
    let step = 2.0 * std::f64::consts::PI * 1000.0 / rate;
    let mut k = 0u64;
    let mut buf = vec![0.0f32; BLOCK];
    let until = Instant::now() + Duration::from_secs_f64(seconds);
    while Instant::now() < until {
        let space = b.output_space().unwrap_or(0) as u64;
        if space > 0 {
            let d: Vec<f32> = (k..k + space)
                .map(|i| {
                    let rise = (i as f64 / (0.1 * rate)).min(1.0);
                    (level * rise * (step * i as f64).sin()) as f32
                })
                .collect();
            k += b.write_drive(&d).map_err(|e| told(format!("drive: {e}")))? as u64;
        }
        match b
            .read_input(&mut buf)
            .map_err(|e| told(format!("input: {e}")))?
        {
            InputRead::Ended => return Err("the input ended".into()),
            InputRead::Frames(_) => {}
            InputRead::NoDataYet => std::thread::sleep(Duration::from_millis(1)),
        }
    }
    Ok(())
}

fn run(
    mode: &str,
    choice: DriverChoice,
    seconds: f64,
    asked_hz: f64,
    again: bool,
) -> Result<(), String> {
    let devices = enumerate(choice).map_err(|e| e.to_string())?;
    let dev = devices
        .iter()
        .find(|d| d.product.trim() == PRODUCT)
        .ok_or(format!("no {PRODUCT} found"))?;
    let input = dev.inputs.first().ok_or("the module lists no input")?;
    let output = dev.outputs.first().ok_or("the module lists no output")?;
    let mut cfg = DtConfig::from_physical(
        std::slice::from_ref(&input.id),
        std::slice::from_ref(&output.id),
    )
    .map_err(|e| e.to_string())?;
    cfg.output
        .as_mut()
        .ok_or("no output in the plan")?
        .ceiling_v = CEILING_V;
    let mut b = Multirate::built(
        &AcquisitionConfig::new(asked_hz, ((asked_hz / 50.0) as usize).clamp(16, BLOCK)),
        true,
        |acq| Dt9837Backend::new(choice, cfg, acq),
    );
    event("opening");
    b.open().map_err(|e| format!("open: {e}"))?;
    let rate = b.caps().sample_rate_hz;
    println!(
        "  rate {rate:.3} Hz, output lead {} frames",
        b.inner().output_lead_frames() / b.multiple()
    );
    b.arm().map_err(|e| format!("arm: {e}"))?;
    let level = if mode == "silent" { 0.0 } else { TONE_V };
    play(&mut b, level, seconds, "started")?;
    event("ending");
    match mode {
        "abort" => b.emergency_stop().map_err(|e| format!("abort: {e}"))?,
        "starve" => std::thread::sleep(Duration::from_secs(2)),
        _ => b.stop().map_err(|e| format!("stop: {e}"))?,
    }
    event("ended");
    std::thread::sleep(Duration::from_millis(500));
    if again {
        if mode == "starve" {
            b.stop().map_err(|e| format!("stop after the stall: {e}"))?;
        }
        event("rearming");
        b.arm().map_err(|e| format!("arm again: {e}"))?;
        play(&mut b, TONE_V, 1.5, "again")?;
        event("stopping");
        b.stop().map_err(|e| format!("stop: {e}"))?;
        event("stopped");
        std::thread::sleep(Duration::from_millis(500));
    }
    event("closing");
    b.close().map_err(|e| format!("close: {e}"))?;
    event("closed");
    for w in b.take_warnings() {
        println!("  warning: {w}");
    }
    Ok(())
}

fn main() {
    let mut mode = String::new();
    let mut choice = DriverChoice::Native;
    let mut seconds = 1.5;
    let mut rate = 51_200.0;
    let mut again = false;
    let mut it = std::env::args().skip(1);
    while let Some(a) = it.next() {
        match a.as_str() {
            "silent" | "stop" | "abort" | "starve" | "hold" if mode.is_empty() => mode = a,
            "--again" => again = true,
            "--emulated" => choice = DriverChoice::Emulator,
            "--seconds" => match it.next().and_then(|v| v.parse::<f64>().ok()) {
                Some(s) if (0.0..=60.0).contains(&s) => seconds = s,
                _ => {
                    eprintln!("--seconds needs a number from 0 to 60");
                    std::process::exit(2);
                }
            },
            "--rate" => match it.next().and_then(|v| v.parse::<f64>().ok()) {
                Some(r) if (1_000.0..=52_734.0).contains(&r) => rate = r,
                _ => {
                    eprintln!("--rate needs a number from 1000 to 52734");
                    std::process::exit(2);
                }
            },
            other => {
                eprintln!("unknown argument {other:?}");
                std::process::exit(2);
            }
        }
    }
    if mode.is_empty() {
        eprintln!("name a mode: silent, stop, abort, starve or hold");
        std::process::exit(2);
    }
    if again && mode != "abort" && mode != "starve" {
        eprintln!("--again goes with abort or starve");
        std::process::exit(2);
    }
    if let Err(e) = run(&mode, choice, seconds, rate, again) {
        event("failed");
        eprintln!("FAILED: {e}");
        std::process::exit(1);
    }
}
