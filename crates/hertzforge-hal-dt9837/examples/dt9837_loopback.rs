//! `dt9837_loopback`: the bench measurements a DT9837A needs before its output
//! may be used, with the output cabled to input 0 and nothing else on it.
//!
//! ```text
//! cargo run --release -p hertzforge-hal-dt9837 --example dt9837_loopback -- <mode> [options]
//!
//!   rest     starts that play silence: anything input 0 reads of them
//!   levels   a sine at several levels and frequencies: what input 0 reads of each
//!   starts   many starts: how far behind the drive the input reads it, each time
//!   clock    a tone held for minutes: whether the two converters keep one time
//!   sweep    a held tone at each frequency from 10 Hz to 20 kHz, on several inputs at once,
//!            with a line printed while each is steady so a meter can read it
//!
//!   stair    steady voltages up to 9 V (or 0.8 V on the 1 V range), each held for a meter
//!   record   a 1 kHz tone at 0.5 V peak, input 0 saved sample by sample to --csv as
//!            32-bit floats, for --hold seconds (3)
//!
//!   --emulated        the emulator in place of the card
//!   --rate <Hz>       the rate asked for (51200)
//!   --count <n>       starts, for rest and starts (100)
//!   --minutes <m>     how long the tone is held (5)
//!   --offset-ppm <p>  clock: play the tone this much off, a drift the measurement must see
//!   --inputs <list>   sweep: the inputs on the cable (0,1,2,3)
//!   --range <V>       sweep, stair: the inputs' range, 10 or 1 (10); 10 adds 1 kHz at 3 and 6 V peak to the sweep
//!   --hold <s>        sweep, stair: how long each is held (3; 8 for a tone under 30 Hz)
//!   --csv <file>      write every reading
//! ```
//!
//! IEPE current is off on the looped input. No drive goes above 1.0 V peak, or above
//! 9.5 V for sweep and stair on the 10 V range: the backend's ceiling is set there as
//! well as the signal. Nothing but the inputs and a meter may be on the output. Set
//! `HERTZFORGE_ULDAQ_PATH` to a `libuldaq` off the default search path.

use hertzforge_hal::{AcquisitionConfig, Backend, InputRead};
use hertzforge_hal_dt9837::{
    enumerate, DriverChoice, Dt9837Backend, DtConfig, InputRange, Multirate, PRODUCT,
};
use std::f64::consts::PI;
use std::io::Write;
use std::time::{Duration, Instant};

/// The card as a run has it: at a rate the output cannot run at, or runs late at, played and
/// read at a multiple of it.
type Card = Multirate<Dt9837Backend>;

/// Frames of the run's rate a filter there and one back put between the drive and the input.
const FILTERS: usize = 24;

/// How far ahead of the output the driver is written, in the run's frames.
fn lead(b: &Card) -> usize {
    match b.multiple() {
        1 => b.inner().output_lead_frames(),
        m => b.inner().output_lead_frames().div_ceil(m) + FILTERS,
    }
}

/// Above 1.1 times the ceiling on an input the output is not doing what it was told, and the run stops.
const TRIP: f64 = 1.1;
/// A resting output reads under this.
const REST_V: f64 = 0.02;
/// Most frames in a block; at a low rate a block is 20 ms.
const BLOCK: usize = 1024;
fn block(rate: f64) -> usize {
    ((rate / 50.0) as usize).clamp(16, BLOCK)
}
/// The part of the rate a run analyzes; no tone is played above it.
const SPAN: f64 = 0.391;
/// Tone phase is read over this many frames, a whole number of cycles in each.
const PHASE_FRAMES: usize = 51_200;

struct Args {
    mode: String,
    emulated: bool,
    rate: f64,
    count: usize,
    minutes: f64,
    offset_ppm: f64,
    inputs: Vec<usize>,
    range: f64,
    hold: Option<f64>,
    csv: Option<String>,
}

impl Args {
    fn ceiling_v(&self) -> f64 {
        if (self.mode == "sweep" || self.mode == "stair") && self.range == 10.0 {
            9.5
        } else {
            1.0
        }
    }
}

fn parse() -> Result<Args, String> {
    let mut a = Args {
        mode: String::new(),
        emulated: false,
        rate: 51_200.0,
        count: 100,
        minutes: 5.0,
        offset_ppm: 0.0,
        inputs: vec![0],
        range: 10.0,
        hold: None,
        csv: None,
    };
    let mut it = std::env::args().skip(1);
    while let Some(flag) = it.next() {
        let mut number = || -> Result<f64, String> {
            it.next()
                .and_then(|v| v.parse::<f64>().ok())
                .filter(|v| v.is_finite())
                .ok_or(format!("{flag} needs a number"))
        };
        match flag.as_str() {
            "rest" | "levels" | "starts" | "clock" | "sweep" | "stair" | "record"
                if a.mode.is_empty() =>
            {
                if flag == "sweep" {
                    a.inputs = vec![0, 1, 2, 3];
                }
                a.mode = flag;
            }
            "--emulated" => a.emulated = true,
            "--rate" => a.rate = number()?,
            "--count" => a.count = number()?.max(1.0) as usize,
            "--minutes" => a.minutes = number()?,
            "--offset-ppm" => a.offset_ppm = number()?,
            "--range" => a.range = number()?,
            "--hold" => a.hold = Some(number()?.clamp(0.5, 20.0)),
            "--inputs" => {
                a.inputs = it
                    .next()
                    .unwrap_or_default()
                    .split(',')
                    .map(|s| s.trim().parse().map_err(|_| format!("no input {s:?}")))
                    .collect::<Result<_, _>>()?;
            }
            "--csv" => a.csv = Some(it.next().ok_or("--csv needs a file")?),
            other => return Err(format!("unknown argument {other:?}")),
        }
    }
    if a.mode.is_empty() {
        return Err("name a mode: rest, levels, starts, clock, sweep, stair or record".into());
    }
    if a.mode != "sweep" && a.mode != "stair" && (a.inputs != [0] || a.range != 10.0) {
        return Err("--inputs and --range are for sweep and stair".into());
    }
    if a.range != 10.0 && a.range != 1.0 {
        return Err("--range is 10 or 1".into());
    }
    Ok(a)
}

fn open(a: &Args) -> Result<Card, String> {
    let choice = if a.emulated {
        DriverChoice::Emulator
    } else {
        DriverChoice::Native
    };
    let devices = enumerate(choice).map_err(|e| e.to_string())?;
    let dev = devices
        .iter()
        .find(|d| d.product.trim() == PRODUCT)
        .ok_or(format!("no {PRODUCT} found"))?;
    let inputs: Vec<String> = a
        .inputs
        .iter()
        .map(|&i| dev.inputs.get(i).map(|c| c.id.clone()))
        .collect::<Option<_>>()
        .ok_or("the module has no such input")?;
    let output = dev.outputs.first().ok_or("the module lists no output")?;
    let mut cfg = DtConfig::from_physical(&inputs, std::slice::from_ref(&output.id))
        .map_err(|e| e.to_string())?;
    if a.range == 1.0 {
        cfg.inputs
            .iter_mut()
            .for_each(|i| i.range = InputRange::Bip1V);
    }
    cfg.output
        .as_mut()
        .ok_or("no output in the plan")?
        .ceiling_v = a.ceiling_v();
    let mut b = Multirate::built(
        &AcquisitionConfig::new(a.rate, block(a.rate)),
        true,
        |acq| Dt9837Backend::new(choice, cfg, acq),
    );
    b.open().map_err(|e| e.to_string())?;
    if let Some(id) = b.inner().identity() {
        println!(
            "{} serial {:?} firmware {:?}{}  rate {:.6} Hz, the card at {} times it  output lead {} frames",
            id.product,
            id.serial,
            id.firmware,
            if id.emulated { " (EMULATED)" } else { "" },
            b.caps().sample_rate_hz,
            b.multiple(),
            lead(&b)
        );
    }
    Ok(b)
}

/// One run: `drive(k)` is frame `k` of the output, `sink` takes the inputs in interleaved blocks
/// and says when it has enough. Always ends in the backend's stop.
fn play(
    b: &mut Card,
    ceiling_v: f64,
    mut drive: impl FnMut(u64) -> f64,
    mut sink: impl FnMut(&[f32], &[f64]) -> bool,
) -> Result<Option<i64>, String> {
    let trip_v = ceiling_v * TRIP;
    b.arm().map_err(|e| format!("arm: {e}"))?;
    // The output plays silence from here: long enough to see what starting it did.
    std::thread::sleep(Duration::from_millis(100));
    b.start().map_err(|e| format!("start: {e}"))?;
    let before = b
        .inner()
        .peak_before_start_v()
        .first()
        .copied()
        .unwrap_or(0.0);
    if before > trip_v {
        let _ = b.stop();
        return Err(format!(
            "input 0 reached {before:.3} V before the run, with the output playing silence"
        ));
    }
    let width = b.caps().max_input_channels.max(1) as usize;
    let mut buf = vec![0.0f32; BLOCK * width];
    let mut out = Vec::new();
    let mut k = 0u64;
    let mut heard = Instant::now();
    let mut seen = 0usize;
    let run = loop {
        match b.output_space() {
            Some(space) if space > 0 => {
                out.clear();
                out.extend(
                    (0..space as u64).map(|i| drive(k + i).clamp(-ceiling_v, ceiling_v) as f32),
                );
                match b.write_drive(&out) {
                    Ok(n) => k += n as u64,
                    Err(e) => break Err(format!("drive: {e}")),
                }
            }
            _ => {}
        }
        match b.read_input(&mut buf) {
            Ok(InputRead::Frames(n)) if n > 0 => {
                heard = Instant::now();
                let got = &buf[..n * width];
                // at a multiple of the rate the readback has no frame for each of these
                let back = match b.multiple() {
                    1 => b.inner().last_readback_v(),
                    _ => vec![0.0; n],
                };
                let enough = sink(got, &back);
                if let Some(i) = got.iter().position(|v| f64::from(v.abs()) > trip_v) {
                    break Err(format!(
                        "an input read {:.3} V at frame {}, above the {ceiling_v} V this may play",
                        got[i],
                        seen + i / width
                    ));
                }
                seen += n;
                if enough {
                    break Ok(());
                }
            }
            Ok(InputRead::Ended) => break Err("the input ended".into()),
            Ok(_) if heard.elapsed() > Duration::from_secs(5) => {
                break Err("no input for 5 s".into())
            }
            Ok(_) => std::thread::sleep(Duration::from_millis(1)),
            Err(e) => break Err(format!("input: {e}")),
        }
    };
    let offset = b
        .inner()
        .output_to_input_offset_frames()
        .map(|o| match b.multiple() {
            1 => o,
            m => (o as f64 / m as f64).round() as i64 + FILTERS as i64,
        });
    let stopped = b.stop().map_err(|e| format!("stop: {e}"));
    for w in b.take_warnings() {
        println!("  warning: {w}");
    }
    run?;
    stopped?;
    Ok(offset)
}

/// The tone's cosine and sine parts over `x`, at `cycles` a frame, volts peak.
fn tone(x: &[f64], cycles: f64) -> (f64, f64) {
    let (mut c, mut s) = (0.0, 0.0);
    for (i, v) in x.iter().enumerate() {
        let w = 2.0 * PI * cycles * i as f64;
        c += v * w.cos();
        s += v * w.sin();
    }
    let g = 2.0 / x.len() as f64;
    (c * g, s * g)
}

/// What is left of `x` without its resting level and the tone.
fn beside_tone(x: &[f64], cycles: f64) -> Vec<f64> {
    let (c, s) = tone(x, cycles);
    let mut left: Vec<f64> = x
        .iter()
        .enumerate()
        .map(|(i, v)| {
            let w = 2.0 * PI * cycles * i as f64;
            v - c * w.cos() - s * w.sin()
        })
        .collect();
    let mut sorted = left.clone();
    sorted.sort_by(f64::total_cmp);
    let rest = sorted[sorted.len() / 2];
    left.iter_mut().for_each(|v| *v -= rest);
    left
}

fn save(path: &Option<String>, head: &str, rows: &[String]) -> Result<(), String> {
    if let Some(p) = path {
        let mut f = std::fs::File::create(p).map_err(|e| format!("{p}: {e}"))?;
        writeln!(f, "{head}").map_err(|e| e.to_string())?;
        for r in rows {
            writeln!(f, "{r}").map_err(|e| e.to_string())?;
        }
        println!("readings written: {p}");
    }
    Ok(())
}

fn rest(a: &Args) -> Result<(), String> {
    let mut b = open(a)?;
    let want = lead(&b) + (0.2 * b.caps().sample_rate_hz) as usize;
    let mut rows = Vec::new();
    let mut failed = None;
    for i in 0..a.count {
        // every tenth start from a card opened afresh
        if i > 0 && i % 10 == 0 {
            let _ = b.close();
            b = open(a)?;
        }
        let mut x: Vec<f64> = Vec::with_capacity(want + BLOCK);
        let ran = play(
            &mut b,
            a.ceiling_v(),
            |_| 0.0,
            |block, _| {
                x.extend(block.iter().map(|s| f64::from(*s)));
                x.len() >= want
            },
        );
        let (at, peak) =
            x.iter().enumerate().fold(
                (0, 0.0f64),
                |m, (k, v)| if v.abs() > m.1.abs() { (k, *v) } else { m },
            );
        let over = x.iter().filter(|v| v.abs() > REST_V).count();
        println!("  start {i:>3}: furthest from zero {peak:+.6} V at frame {at}, {over} frames over {REST_V} V; before the start {:.6} V", b.inner().peak_before_start_v().first().copied().unwrap_or(0.0));
        if over > 0 {
            let to = (at + 200).min(x.len());
            let from = at.saturating_sub(200);
            rows.extend((from..to).map(|k| format!("{i},{k},{}", x[k])));
        }
        if let Err(e) = ran {
            failed = Some(e);
            break;
        }
    }
    save(&a.csv, "start,frame,input_0_v", &rows)?;
    failed.map_or(Ok(()), Err)
}

fn levels(a: &Args) -> Result<(), String> {
    let mut b = open(a)?;
    let fs = b.caps().sample_rate_hz;
    let n = (0.5 * fs) as usize;
    let mut rows = Vec::new();
    println!("  asked Hz  asked V pk  read V pk      ratio     dB      mean V    rest rms V");
    let tones = [20.0, 100.0, 1000.0, 5000.0];
    for hz in tones.into_iter().filter(|hz| *hz < SPAN * fs) {
        // a whole number of cycles in the frames read
        let cycles = (hz / fs * n as f64).round() / n as f64;
        for v in [0.1, 0.5, 1.0] {
            let rise = 0.1 * fs;
            let skip = (lead(&b) as f64 + fs * 0.6) as usize;
            let mut x: Vec<f64> = Vec::with_capacity(skip + n + BLOCK);
            play(
                &mut b,
                a.ceiling_v(),
                |k| v * (k as f64 / rise).min(1.0) * (2.0 * PI * cycles * k as f64).sin(),
                |block, _| {
                    x.extend(block.iter().map(|s| f64::from(*s)));
                    x.len() >= skip + n
                },
            )?;
            let w = &x[skip..skip + n];
            let mean = w.iter().sum::<f64>() / n as f64;
            let (c, s) = tone(w, cycles);
            let got = c.hypot(s);
            let power = w.iter().map(|q| (q - mean).powi(2)).sum::<f64>() / n as f64;
            let rest = (power - got * got / 2.0).max(0.0).sqrt();
            println!(
                "  {:>8.2}  {v:>10.3}  {got:>9.6}  {:>9.6}  {:>+6.3}  {mean:>+9.6}  {rest:>9.6}",
                cycles * fs,
                got / v,
                20.0 * (got / v).max(1e-9).log10()
            );
            rows.push(format!("{},{v},{got},{mean},{rest}", cycles * fs));
        }
    }
    save(
        &a.csv,
        "tone_hz,asked_v_pk,read_v_pk,mean_v,rest_rms_v",
        &rows,
    )
}

/// How long a tone is held once steady, for a meter to read beside it: longer at the
/// frequencies an AC meter settles slowly on.
fn hold_s(a: &Args, hz: f64) -> f64 {
    if let Some(s) = a.hold {
        s
    } else if hz < 30.0 {
        8.0
    } else {
        3.0
    }
}

fn sweep(a: &Args) -> Result<(), String> {
    let mut b = open(a)?;
    let fs = b.caps().sample_rate_hz;
    let width = a.inputs.len();
    let mut rows = Vec::new();
    let mut tones: Vec<(f64, f64)> = [
        10.0, 20.0, 50.0, 100.0, 200.0, 500.0, 1000.0, 2000.0, 5000.0, 10_000.0, 20_000.0,
    ]
    .map(|hz| (hz, 0.8))
    .to_vec();
    if a.range == 10.0 {
        tones.extend([(1000.0, 3.0), (1000.0, 6.0)]);
    }
    tones.retain(|(hz, _)| *hz < SPAN * fs);
    for (hz, v) in tones {
        let hold = hold_s(a, hz);
        let n = (hold * fs) as usize;
        let cycles = (hz / fs * n as f64).round() / n as f64;
        let rise = 0.1 * fs;
        let skip = lead(&b) + (fs * 0.6) as usize;
        let mut x: Vec<f64> = Vec::with_capacity((skip + n + BLOCK) * width);
        let mut told = false;
        play(
            &mut b,
            a.ceiling_v(),
            |k| v * (k as f64 / rise).min(1.0) * (2.0 * PI * cycles * k as f64).sin(),
            |block, _| {
                x.extend(block.iter().map(|s| f64::from(*s)));
                if !told && x.len() >= skip * width {
                    told = true;
                    println!("STEADY {:.6}@{v} {hold}", cycles * fs);
                    let _ = std::io::stdout().flush();
                }
                x.len() >= (skip + n) * width
            },
        )?;
        for (c, input) in a.inputs.iter().enumerate() {
            let one: Vec<f64> = x[skip * width..(skip + n) * width]
                .iter()
                .skip(c)
                .step_by(width)
                .copied()
                .collect();
            let (re, im) = tone(&one, cycles);
            let mean = one.iter().sum::<f64>() / n as f64;
            println!(
                "READ {:.6}@{v} ai{input} {:.9} {mean:.9}",
                cycles * fs,
                re.hypot(im)
            );
            rows.push(format!(
                "{},{input},{v},{},{mean}",
                cycles * fs,
                re.hypot(im)
            ));
        }
    }
    save(&a.csv, "tone_hz,input,asked_v_pk,read_v_pk,mean_v", &rows)
}

/// The steady levels, up and then down through zero, so a level is met from both sides.
const STAIR_10: [f64; 15] = [
    0.0, 1.0, 4.0, 5.0, 8.0, 9.0, 4.0, 0.0, -1.0, -4.0, -5.0, -8.0, -9.0, -4.0, 0.0,
];
const STAIR_1: [f64; 6] = [0.0, 0.4, 0.8, -0.4, -0.8, 0.0];

fn stair(a: &Args) -> Result<(), String> {
    let levels: &[f64] = if a.range == 10.0 { &STAIR_10 } else { &STAIR_1 };
    let mut b = open(a)?;
    let fs = b.caps().sample_rate_hz;
    let width = a.inputs.len();
    let hold = a.hold.unwrap_or(3.0);
    let step = ((hold + 0.45) * fs) as usize;
    let rise = 0.02 * fs;
    let at = |k: u64| {
        let j = (k as usize / step).min(levels.len() - 1);
        let from = if j == 0 { 0.0 } else { levels[j - 1] };
        let part = ((k as usize - j * step) as f64 / rise).min(1.0);
        // back to zero past the last level, which is zero already
        from + (levels[j] - from) * part
    };
    // Level j is on the input from j * step plus the lag, which is within 0.1 s of the lead.
    let from = |j: usize| j * step + lead(&b) + (0.3 * fs) as usize;
    let n = (hold * fs) as usize;
    let begins: Vec<usize> = (0..levels.len()).map(from).collect();
    let end = begins[levels.len() - 1] + n;
    let mut x: Vec<f64> = Vec::with_capacity((end + BLOCK) * width);
    let mut told = 0;
    play(&mut b, a.ceiling_v(), at, |block, _| {
        x.extend(block.iter().map(|s| f64::from(*s)));
        if told < levels.len() && x.len() >= begins[told] * width {
            println!("STEADY {told}@{} {hold}", levels[told]);
            let _ = std::io::stdout().flush();
            told += 1;
        }
        x.len() >= end * width
    })?;
    let mut rows = Vec::new();
    for (j, v) in levels.iter().enumerate() {
        for (c, input) in a.inputs.iter().enumerate() {
            let part = x[begins[j] * width..(begins[j] + n) * width]
                .iter()
                .skip(c)
                .step_by(width);
            let mean = part.clone().sum::<f64>() / n as f64;
            let sd = (part.map(|q| (q - mean).powi(2)).sum::<f64>() / n as f64).sqrt();
            println!("READ {j}@{v} ai{input} {mean:.9} {sd:.9}");
            rows.push(format!("{j},{v},{input},{mean},{sd}"));
        }
    }
    save(&a.csv, "step,asked_v,input,read_v,sd_v", &rows)
}

/// A tone, and every sample of input 0 while it plays.
fn record(a: &Args) -> Result<(), String> {
    let path = a.csv.as_ref().ok_or("record needs --csv <file>")?;
    let mut b = open(a)?;
    let fs = b.caps().sample_rate_hz;
    let end = (a.hold.unwrap_or(3.0) * fs) as usize + lead(&b);
    let step = std::f64::consts::TAU * 1000.0 / fs;
    let mut x: Vec<f32> = Vec::with_capacity(end + BLOCK);
    // The latest a sample can have been taken, from when its block was in hand.
    let mut zero = f64::INFINITY;
    play(
        &mut b,
        a.ceiling_v(),
        |k| 0.5 * (step * k as f64).sin(),
        |block, _| {
            x.extend_from_slice(block);
            let t = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0.0, |d| d.as_secs_f64());
            zero = zero.min(t - x.len() as f64 / fs);
            x.len() >= end
        },
    )?;
    println!(
        "RECORD rate {fs:.6} first sample at {zero:.6}, {} samples",
        x.len()
    );
    let bytes: Vec<u8> = x.iter().flat_map(|v| v.to_le_bytes()).collect();
    std::fs::write(path, bytes).map_err(|e| format!("{path}: {e}"))
}

/// A repeatable burst: smoothed noise after 4096 frames of silence.
fn burst() -> Vec<f64> {
    let mut s = 0x2545_F491_4F6C_DD1Du64;
    let raw: Vec<f64> = (0..8192 + 16)
        .map(|_| {
            s ^= s << 13;
            s ^= s >> 7;
            s ^= s << 17;
            (s >> 11) as f64 / (1u64 << 53) as f64 * 2.0 - 1.0
        })
        .collect();
    let mut out = vec![0.0; 4096];
    out.extend(raw.windows(16).map(|w| w.iter().sum::<f64>() / 16.0 * 1.5));
    out
}

/// Where `x` carries `drive`, in frames to a fraction of one, and how alike they are:
/// looked for about `near`, or about where `x` first moves.
fn delay(drive: &[f64], x: &[f64], near: Option<i64>) -> Option<(f64, f64)> {
    const FROM: usize = 4096;
    const LEN: usize = 4096;
    let part = &drive[FROM..FROM + LEN];
    let peak = part.iter().fold(0.0f64, |m, v| m.max(v.abs()));
    let near = match near {
        Some(n) => n,
        None => x.iter().position(|v| v.abs() > peak * 0.2)? as i64 - FROM as i64,
    };
    let score = |lag: i64| -> f64 {
        let at = FROM as i64 + lag;
        if at < 0 || at as usize + LEN > x.len() {
            return -1.0;
        }
        let w = &x[at as usize..at as usize + LEN];
        let (mut xy, mut xx, mut yy) = (0.0, 0.0, 0.0);
        for (p, q) in part.iter().zip(w) {
            xy += p * q;
            xx += p * p;
            yy += q * q;
        }
        xy / (xx * yy).sqrt().max(1e-30)
    };
    let (lag, best) = (near - 300..=near + 300)
        .map(|l| (l, score(l)))
        .max_by(|p, q| p.1.total_cmp(&q.1))?;
    let (l, r) = (score(lag - 1), score(lag + 1));
    let bend = l - 2.0 * best + r;
    let part = if bend < 0.0 {
        0.5 * (l - r) / bend
    } else {
        0.0
    };
    Some((lag as f64 + part, best))
}

fn starts(a: &Args) -> Result<(), String> {
    let sig = burst();
    let mut b = open(a)?;
    let fs = b.caps().sample_rate_hz;
    let want = lead(&b) + sig.len() + (0.5 * fs) as usize;
    let mut rows = Vec::new();
    let mut got = Vec::new();
    let mut odd = 0;
    for i in 0..a.count {
        // every tenth start from a card opened afresh
        if i > 0 && i % 10 == 0 {
            let _ = b.close();
            b = open(a)?;
        }
        let mut x: Vec<f64> = Vec::with_capacity(want + BLOCK);
        let mut y: Vec<f64> = Vec::with_capacity(want + BLOCK);
        let own = play(
            &mut b,
            a.ceiling_v(),
            |k| sig.get(k as usize).copied().unwrap_or(0.0),
            |block, back| {
                y.extend_from_slice(back);
                x.extend(block.iter().map(|s| f64::from(*s)));
                x.len() >= want
            },
        )?;
        let Some((d, like)) = delay(&sig, &x, own) else {
            return Err(format!(
                "start {i}: the burst never reached input 0; check the cable"
            ));
        };
        // the burst is silent for its first 4096 frames, and so is everything before it
        let quiet = &x[..(d.max(0.0) as usize + 4096 - 32).min(x.len())];
        let (at, stray) = quiet.iter().enumerate().fold((0, 0.0f64), |m, (k, v)| {
            if v.abs() > m.1.abs() {
                (k, *v)
            } else {
                m
            }
        });
        if like < 0.9 || stray.abs() > REST_V {
            odd += 1;
            println!("  start {i:>3}: NOT CLEAN, match {like:.5}, {stray:+.4} V at frame {at} before the burst");
            if let Some(p) = &a.csv {
                let all: Vec<String> = x
                    .iter()
                    .enumerate()
                    .map(|(k, v)| format!("{k},{v},{}", y[k]))
                    .collect();
                save(
                    &Some(format!("{p}.start_{i}.csv")),
                    "frame,input_0_v,readback_v",
                    &all,
                )?;
            }
        }
        println!(
            "  start {i:>3}: input 0 is {d:>10.3} frames behind, match {like:.5}, readback says {}, {stray:+.4} V at most before it",
            own.map_or("nothing".into(), |o| o.to_string())
        );
        rows.push(format!(
            "{i},{d},{like},{},{stray},{at}",
            own.map_or(String::new(), |o| o.to_string())
        ));
        got.push((d, own));
    }
    let (lo, hi) = got
        .iter()
        .fold((f64::MAX, f64::MIN), |(l, h), g| (l.min(g.0), h.max(g.0)));
    println!(
        "{} starts: {lo:.3} to {hi:.3} frames, a spread of {:.3} frames ({:.1} us)",
        got.len(),
        hi - lo,
        (hi - lo) / fs * 1e6
    );
    // the readback tells each start's delay when input 0 stays a fixed distance from it
    let off: Vec<f64> = got
        .iter()
        .filter_map(|g| g.1.map(|o| g.0 - o as f64))
        .collect();
    if off.is_empty() {
        println!("the readback measured no start");
    } else {
        let (l, h) = off
            .iter()
            .fold((f64::MAX, f64::MIN), |(l, h), v| (l.min(*v), h.max(*v)));
        println!(
            "input 0 less the readback, {} of {} starts: {l:.3} to {h:.3} frames",
            off.len(),
            got.len()
        );
    }
    println!("{odd} starts not clean");
    save(
        &a.csv,
        "start,delay_frames,match,readback_offset_frames,before_v,before_frame",
        &rows,
    )
}

fn clock(a: &Args) -> Result<(), String> {
    let mut b = open(a)?;
    let fs = b.caps().sample_rate_hz;
    let cycles = 1000.0 / PHASE_FRAMES as f64;
    let played = cycles * (1.0 + a.offset_ppm * 1e-6);
    let hz = cycles * fs;
    let skip = lead(&b) + (2.0 * fs) as usize;
    let blocks = ((a.minutes * 60.0 * fs / PHASE_FRAMES as f64).ceil() as usize).max(3);
    println!(
        "tone {hz:.4} Hz, 0.5 V peak, {blocks} readings{}",
        if a.offset_ppm == 0.0 {
            String::new()
        } else {
            format!(", played {:+} ppm off", a.offset_ppm)
        }
    );
    let mut wait = skip;
    let mut held: Vec<f64> = Vec::with_capacity(PHASE_FRAMES + BLOCK);
    let mut read: Vec<f64> = Vec::with_capacity(PHASE_FRAMES + BLOCK);
    let mut stray = 0;
    let mut us: Vec<f64> = Vec::new();
    let mut last = None;
    let mut turns = 0.0;
    let mut weak = false;
    play(
        &mut b,
        a.ceiling_v(),
        |k| 0.5 * (k as f64 / (0.1 * fs)).min(1.0) * (2.0 * PI * (played * k as f64).fract()).sin(),
        |block, back| {
            let drop = wait.min(block.len());
            wait -= drop;
            held.extend(block[drop..].iter().map(|s| f64::from(*s)));
            read.extend_from_slice(&back[drop..]);
            while held.len() >= PHASE_FRAMES {
                let (c, s) = tone(&held[..PHASE_FRAMES], cycles);
                let x: Vec<f64> = held.drain(..PHASE_FRAMES).collect();
                let y: Vec<f64> = read.drain(..PHASE_FRAMES).collect();
                let (rx, ry) = (beside_tone(&x, cycles), beside_tone(&y, cycles));
                for (what, v) in [("input 0", &rx), ("readback", &ry)] {
                    let over: Vec<usize> = (0..v.len()).filter(|k| v[*k].abs() > REST_V).collect();
                    if let (Some(from), Some(to)) = (over.first(), over.last()) {
                        let peak = v
                            .iter()
                            .fold(0.0f64, |m, q| if q.abs() > m.abs() { *q } else { m });
                        println!(
                            "  reading {}: {what} leaves the tone by {peak:+.4} V, {} frames in {from}..={to}",
                            us.len(), over.len()
                        );
                    }
                }
                if rx.iter().chain(&ry).any(|v| v.abs() > REST_V) {
                    stray += 1;
                    if let (Some(p), true) = (&a.csv, stray <= 10) {
                        let all: Vec<String> = (0..x.len())
                            .map(|k| format!("{k},{},{},{},{}", x[k], y[k], rx[k], ry[k]))
                            .collect();
                        if let Err(e) = save(
                            &Some(format!("{p}.reading_{}.csv", us.len())),
                            "frame,input_0_v,readback_v,input_0_beside_tone_v,readback_beside_tone_v",
                            &all,
                        ) {
                            println!("  {e}");
                        }
                    }
                }
                if c.hypot(s) < 0.05 {
                    weak = true;
                    return true;
                }
                let p = c.atan2(s) / (2.0 * PI);
                if let Some(q) = last {
                    let step: f64 = p - q;
                    turns += step - step.round();
                }
                last = Some(p);
                us.push(turns / hz * 1e6);
                if us.len().is_multiple_of(30) {
                    println!("  {:>4} readings: {:+.4} us", us.len(), us[us.len() - 1]);
                }
            }
            us.len() >= blocks
        },
    )?;
    if weak {
        return Err("the tone is not on input 0; check the cable".into());
    }
    println!("{stray} readings left the tone by more than {REST_V} V");
    let every = PHASE_FRAMES as f64 / fs;
    let n = us.len() as f64;
    let (mt, mu) = ((n - 1.0) / 2.0, us.iter().sum::<f64>() / n);
    let (mut tu, mut tt) = (0.0, 0.0);
    for (i, u) in us.iter().enumerate() {
        tu += (i as f64 - mt) * (u - mu);
        tt += (i as f64 - mt).powi(2);
    }
    let ppm = tu / tt / every;
    let (lo, hi) = us
        .iter()
        .fold((f64::MAX, f64::MIN), |(l, h), v| (l.min(*v), h.max(*v)));
    println!(
        "{:.1} min: drift {ppm:+.5} ppm, the tone moved {:.4} us end to end of its range",
        n * every / 60.0,
        hi - lo
    );
    println!(
        "{}",
        if ppm.abs() < 0.05 {
            "flat within 0.05 ppm: the two converters keep one time"
        } else {
            "drifting: the two converters do not keep one time"
        }
    );
    let rows: Vec<String> = us
        .iter()
        .enumerate()
        .map(|(i, u)| format!("{},{u}", i as f64 * every))
        .collect();
    save(&a.csv, "t_s,moved_us", &rows)
}

fn main() {
    let a = match parse() {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };
    let done = match a.mode.as_str() {
        "rest" => rest(&a),
        "levels" => levels(&a),
        "starts" => starts(&a),
        "sweep" => sweep(&a),
        "stair" => stair(&a),
        "record" => record(&a),
        _ => clock(&a),
    };
    if let Err(e) = done {
        eprintln!("FAILED: {e}");
        std::process::exit(1);
    }
}
