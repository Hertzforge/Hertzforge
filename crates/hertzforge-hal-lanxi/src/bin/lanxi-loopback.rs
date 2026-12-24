//! The loopback test of LAN-XI generators, from a command line. `docs/lanxi.md` says how
//! to connect it. Everything it does is in [`hertzforge_hal_lanxi::loopback`].

use hertzforge_hal_lanxi::loopback::{run, Settings};
use hertzforge_hal_lanxi::{
    parse_address, Cable, Emulator, EmulatorParams, GeneratorParams, PtpSwitch, Sync, Wire,
    PTP_DOMAIN_MAX,
};
use std::net::SocketAddrV4;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::str::FromStr;

const USAGE: &str = "\
lanxi-loopback ADDRESS --only-the-cable [options]
lanxi-loopback ADDRESS --two-outputs --only-the-cable [options]
lanxi-loopback ADDRESS ADDRESS --crossed --only-the-cable [options]
Any of them with --emulate in place of the addresses and --only-the-cable

Plays signals of at most 1 V peak on outputs of LAN-XI modules, reads each on the input it
is wired to, and prints whether each thing it checks passed.

  (neither)         one output of a module, wired to one of its inputs
  --two-outputs     outputs 1 and 2 of a module, wired to its inputs 1 and 2
  --crossed         two modules in different chassis: outputs 1 and 2 of each, wired to
                    inputs 1 and 2 of the other. The first gives the second the time
  --only-the-cable  only the cable to the input and a meter are on each output: no
                    amplifier, no shaker and nothing else
  --emulate         use emulated modules on this computer instead
  --output N        with one output: which, from 1 (1)
  --input N         with one output: the input it is wired to, from 1 (1)
  --domain N        with --crossed: the PTP domain, 0 to 127 (45)
  --switch KIND     with --crossed: ptp or nonptp, what the network switch between the
                    chassis is set up for (ptp)
  --rate HZ         131072, 65536, 32768 or 16384 (65536)
  --level V         volts peak, up to 1 (0.5)
  --starts N        how many times to start (5)
  --steady S        how long to play without a break, seconds (20)
  --hold S          measure nothing and hold the tone on for a meter, seconds
  --folder PATH     also write every figure and recording there";

fn value<T: FromStr>(name: &str, args: &mut impl Iterator<Item = String>) -> Result<T, String> {
    let text = args.next().ok_or(format!("{name} needs a value"))?;
    text.parse()
        .map_err(|_| format!("{text:?} is not a value for {name}"))
}

/// Modules on this computer, wired as the test expects.
fn emulated(set: &Settings, count: usize) -> Result<Vec<Emulator>, String> {
    let wire = Wire::default();
    let start = |_| {
        let params = EmulatorParams {
            outputs: 2,
            generator: Some(GeneratorParams {
                wired_to: None,
                ..GeneratorParams::default()
            }),
            wire: wire.clone(),
            ..EmulatorParams::default()
        };
        Emulator::start(params).map_err(|e| e.to_string())
    };
    let all = (0..count).map(start).collect::<Result<Vec<_>, _>>()?;
    let at = |(module, number): (usize, u32)| (all[module].addr(), number);
    let cables = set.cables.iter().map(|c| Cable {
        from: at(c.output),
        to: at(c.input),
        gain: 1.0,
        delay: 0.0,
    });
    wire.connect(cables.collect());
    Ok(all)
}

fn go() -> Result<bool, String> {
    let mut args = std::env::args().skip(1);
    let mut addresses: Vec<SocketAddrV4> = Vec::new();
    let (mut emulate, mut two, mut crossed, mut folder) = (false, false, false, None);
    let (mut output, mut input, mut domain, mut switch) = (None, None, None, None);
    // The wiring is known once every option is.
    let mut asked = Settings::new(parse_address("127.0.0.1")?);
    while let Some(arg) = args.next() {
        let args = &mut args;
        match arg.as_str() {
            "--only-the-cable" => asked.only_the_cable = true,
            "--emulate" => emulate = true,
            "--two-outputs" => two = true,
            "--crossed" => crossed = true,
            "--output" => output = Some(value(&arg, args)?),
            "--input" => input = Some(value(&arg, args)?),
            "--domain" => domain = Some(value::<u8>(&arg, args)?),
            "--switch" => {
                let name: String = value(&arg, args)?;
                let known = [PtpSwitch::Ptp, PtpSwitch::NonPtp];
                let kind = known.into_iter().find(|k| k.name() == name);
                switch = Some(kind.ok_or(format!("{name:?} is not a value for --switch"))?);
            }
            "--rate" => asked.rate = value(&arg, args)?,
            "--level" => asked.level_v = value(&arg, args)?,
            "--starts" => asked.starts = value(&arg, args)?,
            "--steady" => asked.steady_s = value(&arg, args)?,
            "--hold" => asked.hold_s = Some(value(&arg, args)?),
            "--folder" => folder = Some(value::<PathBuf>(&arg, args)?),
            "--help" | "-h" => {
                println!("{USAGE}");
                return Ok(true);
            }
            a if a.starts_with('-') => return Err(format!("{a:?} is not an option\n\n{USAGE}")),
            a => addresses.push(parse_address(a)?),
        }
    }
    if two && crossed {
        return Err("--two-outputs and --crossed are two different tests".into());
    }
    if (two || crossed) && (output.is_some() || input.is_some()) {
        return Err("--output and --input are for the test of one output".into());
    }
    if !crossed && (domain.is_some() || switch.is_some()) {
        return Err("--domain and --switch are for --crossed".into());
    }
    let count = if crossed { 2 } else { 1 };
    if addresses.len() != if emulate { 0 } else { count } {
        let wanted = ["an address", "two addresses"][count - 1];
        return Err(format!("give {wanted} or --emulate\n\n{USAGE}"));
    }
    let wired = |at: &[SocketAddrV4]| match at {
        [first, second] => Settings::crossed(*first, *second),
        _ if two => Settings::two_outputs(at[0]),
        _ => Settings::one_output(at[0], output.unwrap_or(1), input.unwrap_or(1)),
    };
    let mut emulators = Vec::new();
    if emulate {
        let anywhere = vec![parse_address("127.0.0.1")?; count];
        emulators = emulated(&wired(&anywhere), count)?;
        addresses = emulators.iter().map(Emulator::addr).collect();
    }
    let sync = Sync {
        domain: domain.unwrap_or(asked.sync.domain),
        switch: switch.unwrap_or_default(),
    };
    if sync.domain > PTP_DOMAIN_MAX {
        return Err(format!("the PTP domain is 0 to {PTP_DOMAIN_MAX}"));
    }
    let wiring = wired(&addresses);
    let mut set = Settings {
        modules: wiring.modules,
        cables: wiring.cables,
        inputs: wiring.inputs,
        sync,
        ..asked
    };
    if let Some(folder) = &folder {
        std::fs::create_dir_all(folder).map_err(|e| unwritten(folder, &e))?;
        set.recordings = Some(folder.clone());
    }
    let report = run(&set, &mut |doing| println!("{doing}"));
    drop(emulators);
    let summary = match &report {
        Ok(r) => r.summary(),
        Err(why) => format!("RESULT: DID NOT FINISH\n  {why}"),
    };
    println!(
        "\n---------- copy from here ----------\nlanxi-loopback {}\n{summary}\n\
         ----------- to here ------------",
        env!("CARGO_PKG_VERSION")
    );
    if let Some(folder) = &folder {
        let write = |name: &str, text: String| {
            std::fs::write(folder.join(name), text).map_err(|e| unwritten(folder, &e))
        };
        let lines = report
            .as_ref()
            .map_or(String::new(), |r| r.lines.join("\n"));
        write("report.txt", format!("{summary}\n\n{lines}\n"))?;
        if let Ok(r) = &report {
            write("report.json", r.figures.to_string())?;
        }
        println!("\nWritten to {}", folder.display());
    }
    // A tone held for a meter has done what it was asked, and judged nothing.
    Ok(report.is_ok_and(|r| r.problems.is_empty()))
}

fn unwritten(folder: &Path, why: &std::io::Error) -> String {
    format!("{} was not written: {why}", folder.display())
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
