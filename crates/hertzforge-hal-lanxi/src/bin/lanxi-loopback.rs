//! The loopback test of a LAN-XI generator, from a command line. `docs/lanxi.md` says how
//! to connect it. Everything it does is in [`hertzforge_hal_lanxi::loopback`].

use hertzforge_hal_lanxi::loopback::{run, Settings};
use hertzforge_hal_lanxi::{parse_address, Emulator, EmulatorParams, GeneratorParams};
use std::path::PathBuf;
use std::process::ExitCode;
use std::str::FromStr;
use std::time::{SystemTime, UNIX_EPOCH};

const USAGE: &str = "\
lanxi-loopback ADDRESS --only-the-cable [options]
lanxi-loopback --emulate [options]

Plays a signal of at most 1 V peak on one output of a LAN-XI module, reads it on an input
wired to that output, and writes what it measured to a folder.

  --only-the-cable  only the cable to the input and a meter are on the output: no
                    amplifier, no shaker and nothing else
  --emulate         use an emulated module on this computer instead
  --output N        the output, from 1 (1)
  --input N         the input it is wired to, from 1 (1)
  --rate HZ         131072, 65536, 32768 or 16384 (65536)
  --level V         volts peak, up to 1 (0.5)
  --starts N        how many times to start it (5)
  --steady S        how long to play without a break, seconds (20)
  --hold S          measure nothing and hold the tone on for a meter, seconds
  --folder PATH     where to write (lanxi-loopback-TIME, here)";

fn value<T: FromStr>(name: &str, args: &mut impl Iterator<Item = String>) -> Result<T, String> {
    let text = args.next().ok_or(format!("{name} needs a value"))?;
    text.parse()
        .map_err(|_| format!("{text:?} is not a value for {name}"))
}

fn go() -> Result<bool, String> {
    let mut args = std::env::args().skip(1);
    // The address is set once it is known.
    let mut set = Settings::new(parse_address("127.0.0.1")?);
    let (mut address, mut emulate, mut folder) = (None, false, None);
    while let Some(arg) = args.next() {
        let args = &mut args;
        match arg.as_str() {
            "--only-the-cable" => set.only_the_cable = true,
            "--emulate" => emulate = true,
            "--output" => set.output = value(&arg, args)?,
            "--input" => set.input = value(&arg, args)?,
            "--rate" => set.rate = value(&arg, args)?,
            "--level" => set.level_v = value(&arg, args)?,
            "--starts" => set.starts = value(&arg, args)?,
            "--steady" => set.steady_s = value(&arg, args)?,
            "--hold" => set.hold_s = Some(value(&arg, args)?),
            "--folder" => folder = Some(value::<PathBuf>(&arg, args)?),
            "--help" | "-h" => {
                println!("{USAGE}");
                return Ok(true);
            }
            a if a.starts_with('-') || address.is_some() => {
                return Err(format!("{a:?} is not an option\n\n{USAGE}"))
            }
            a => address = Some(parse_address(a)?),
        }
    }
    let emulator = match (emulate, address) {
        (true, None) => {
            let params = EmulatorParams {
                outputs: 1,
                generator: Some(GeneratorParams {
                    wired_to: Some(set.input),
                    ..GeneratorParams::default()
                }),
                ..EmulatorParams::default()
            };
            Some(Emulator::start(params).map_err(|e| e.to_string())?)
        }
        (false, Some(a)) => {
            set.addr = a;
            None
        }
        _ => return Err(format!("give an address or --emulate\n\n{USAGE}")),
    };
    if let Some(e) = &emulator {
        set.addr = e.addr();
    }
    let folder = folder.unwrap_or_else(|| {
        let now = SystemTime::now().duration_since(UNIX_EPOCH);
        format!("lanxi-loopback-{}", now.map_or(0, |t| t.as_secs())).into()
    });
    let unwritten = |e: std::io::Error| format!("{} was not written: {e}", folder.display());
    std::fs::create_dir_all(&folder).map_err(unwritten)?;
    set.recordings = Some(folder.clone());
    let report = run(&set, &mut |doing| println!("{doing}"));
    let (text, figures) = match &report {
        Ok(r) => {
            let mut text = r.lines.join("\n");
            text.push_str("\n\n");
            text.push_str(&match r.problems.len() {
                0 => "Nothing it measured was out of order.".to_string(),
                _ => format!("Problems:\n{}", r.problems.join("\n")),
            });
            (text, r.figures.to_string())
        }
        Err(why) => (format!("It did not finish: {why}."), String::new()),
    };
    std::fs::write(folder.join("report.txt"), format!("{text}\n")).map_err(unwritten)?;
    if !figures.is_empty() {
        std::fs::write(folder.join("report.json"), figures).map_err(unwritten)?;
    }
    println!("\n{text}\n\nWritten to {}", folder.display());
    Ok(report.is_ok_and(|r| r.problems.is_empty()))
}

fn main() -> ExitCode {
    match go() {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::FAILURE,
        Err(why) => {
            eprintln!("{why}");
            ExitCode::from(2)
        }
    }
}
