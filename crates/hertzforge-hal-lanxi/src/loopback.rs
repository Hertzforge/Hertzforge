//! A test of a module's generator, with an output wired to an input of the same module.
//!
//! What a backend has to know before it may drive anything is not in the guide: the volts
//! at full scale, how long a sample takes to come out, whether that time is the same at
//! every start, and what the output does when it is stopped or its samples end. This plays
//! a known signal, reads it back through [`LanXiBackend`] and measures them.
//!
//! It is a test of its own and not a station. No run can use it, and it is no way round
//! the arm gate: it plays one fixed signal, never above [`LEVEL_LIMIT_V`].
//!
//! How the level is kept down when the volts at full scale are not known: the output's
//! gain is [`GAIN`] throughout, and the first signals are at most [`FIND_LEVELS`] of what
//! that leaves. They go up until one is read back, and only then is the level in volts
//! known and the test's own signal sent. If none is read back it ends there.
//!
//! What it cannot say: how an output ends when the link or this computer goes, or what it
//! does as the module is turned on and off, because the recording goes with them. For
//! those it holds the signal on while a person reads a meter ([`Settings::hold_s`]).

use crate::backend::{device_id, LanXiBackend, Limits};
use crate::shown::EMULATED_TYPE;
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_hal::{AcquisitionConfig, Backend, HalError, InputRead};
use hertzforge_lanxi_proto::generator::{
    word, Generator, StreamedOutput, FILL_SAMPLES, STREAM_RATES,
};
use hertzforge_lanxi_proto::{Client, HttpError};
use serde_json::{json, Value};
use std::f64::consts::TAU;
use std::io::{ErrorKind, Write};
use std::net::{SocketAddr, SocketAddrV4, TcpStream};
use std::path::PathBuf;
use std::time::Instant;

/// Whether this build plays a signal on a real module. A release is not built with it.
pub const LANXI_HARDWARE: bool = cfg!(feature = "lanxi-hardware");
/// The highest level that may be asked for, volts peak.
pub const LEVEL_LIMIT_V: f64 = 1.0;
/// The input reading at which everything stops. Over the limit by the overshoot a filter
/// gives a square edge, and no more.
const TRIP_V: f64 = 1.3;
/// The output's gain. Well above the attenuator's step, so that is never crossed.
const GAIN: f64 = 0.1;
/// The samples of the first signals, as fractions of digital full scale.
pub const FIND_LEVELS: [f64; 5] = [0.001, 0.003, 0.01, 0.05, 0.2];

/// The signal: silence, a pattern that comes once and says where it is and which way up,
/// silence, and a tone. All in samples.
const PATTERN_AT: usize = 2048;
const CHIP: usize = 4;
const CHIPS: usize = 255;
const TONE_AT: usize = 4096;
const FADE: usize = 256;
/// The tone's period, whole so that a window of it needs no fit.
const PERIOD: usize = 64;
const WINDOW: usize = 16 * PERIOD;
/// Samples the module is kept ahead by once it plays, past what it has to be sent first.
const SPARE: usize = 6_000;
/// How long the first samples are given to reach the module before it is started.
const FILLING_S: f64 = 0.1;
/// How much of the pattern has to be in what is read for it to be the pattern.
const LIKENESS: f64 = 0.8;

#[derive(Debug, Clone)]
pub struct Settings {
    pub addr: SocketAddrV4,
    /// Both counted from 1.
    pub output: u32,
    pub input: u32,
    pub rate: u32,
    pub level_v: f64,
    pub starts: usize,
    pub steady_s: f64,
    /// Instead of the measurements, play the tone this long for a person with a meter.
    pub hold_s: Option<f64>,
    /// A person has said that nothing but the cable and a meter is on the output.
    pub only_the_cable: bool,
    /// Where to keep each recording, as little-endian 32-bit floats in volts.
    pub recordings: Option<PathBuf>,
    pub limits: Limits,
}

impl Settings {
    pub fn new(addr: SocketAddrV4) -> Self {
        Settings {
            addr,
            output: 1,
            input: 1,
            rate: 65_536,
            level_v: 0.5,
            starts: 5,
            steady_s: 20.0,
            hold_s: None,
            only_the_cable: false,
            recordings: None,
            limits: Limits::default(),
        }
    }
}

/// What was measured. `figures` is for a program and `lines` for a person.
#[derive(Debug, Clone)]
pub struct Report {
    pub figures: Value,
    pub lines: Vec<String>,
    /// What did not go as a generator should.
    pub problems: Vec<String>,
}

/// How a signal is ended.
#[derive(Debug, Clone, Copy, PartialEq)]
enum End {
    /// By the stop command.
    Stop,
    /// No more samples are sent, and the connection stays.
    Dry,
    /// The connection is closed.
    Close,
}

/// One signal played and what came back. Places are counted in samples read.
struct Take {
    volts: Vec<f64>,
    start_sent: usize,
    start_answered: usize,
    stop_sent: usize,
    sent: usize,
}

/// Where the signal is in a take.
#[derive(Debug, Clone, Copy)]
struct Found {
    /// The signal's sample 0.
    zero: usize,
    /// 1, or -1 when it came back upside down.
    sign: f64,
}

struct Bench {
    backend: LanXiBackend,
    generator: Generator,
    set: Settings,
    heard: Vec<f64>,
    block: Vec<f32>,
    /// Signals played so far.
    takes: usize,
}

/// Run the test. `say` is told what is being done, for a person who waits.
///
/// Neither a report nor a refusal says where the module was: they are sent to other people.
pub fn run(set: &Settings, say: &mut dyn FnMut(&str)) -> Result<Report, String> {
    // The address is written with its port and without.
    let (with_port, alone) = (set.addr.to_string(), set.addr.ip().to_string());
    let hide = |text: String| {
        text.replace(&with_port, "the module")
            .replace(&alone, "the module")
    };
    let mut report = test(set, say).map_err(hide)?;
    report.problems = report.problems.into_iter().map(hide).collect();
    report.figures["problems"] = json!(report.problems);
    Ok(report)
}

fn test(set: &Settings, say: &mut dyn FnMut(&str)) -> Result<Report, String> {
    if !(set.level_v > 0.0 && set.level_v <= LEVEL_LIMIT_V) {
        return Err(format!(
            "the level is up to {LEVEL_LIMIT_V} V peak, not {}",
            set.level_v
        ));
    }
    if !STREAM_RATES.iter().any(|(rate, _)| *rate == set.rate) {
        return Err(format!(
            "the rate is one of {:?}, not {}",
            STREAM_RATES.map(|(rate, _)| rate),
            set.rate
        ));
    }
    let device = device_id(set.addr);
    let input = format!("{device}/ai{}", set.input);
    let mut backend = LanXiBackend::with_limits(set.addr, vec![input], set.limits);
    let text = |e: HalError| e.to_string();
    backend.open().map_err(text)?;
    let info = &backend.infos()[0];
    let kind = info.module.kind.number.clone();
    let firmware = info.module.version.firmware.clone();
    if kind != EMULATED_TYPE {
        if !LANXI_HARDWARE {
            return Err(format!(
                "this build plays nothing on a real LAN-XI module, and {device} is a type {kind}. \
                 Build it with --features lanxi-hardware"
            ));
        }
        if !set.only_the_cable {
            return Err(
                "say that only the cable to the input and a meter are on the output, with \
                 --only-the-cable. No amplifier, shaker or other equipment may be on it"
                    .into(),
            );
        }
    }
    let outputs = info.number_of_output_channels;
    if !(1..=outputs).contains(&set.output) {
        return Err(format!(
            "the module at {device} has {outputs} outputs, and no output {}",
            set.output
        ));
    }
    let mut row = Channel::new(1);
    row.role = ChannelRole::Monitor;
    // No sensor current: it would go into the output.
    row.interface = Interface::SingleEnded;
    row.units = Units::VoltageV;
    row.sensitivity_mv_per_eu = 1000.0;
    row.range_max = 2.0 * LEVEL_LIMIT_V;
    let table = ChannelTable {
        channels: vec![row],
        ..ChannelTable::default()
    };
    let acq = AcquisitionConfig::new(f64::from(set.rate), set.rate as usize / 8);
    backend.configure(&table, &acq).map_err(text)?;
    backend.arm().map_err(text)?;
    backend.start().map_err(text)?;
    let mut bench = Bench {
        backend,
        generator: Generator::new(Client::new(set.addr, set.limits.timeouts)),
        set: set.clone(),
        heard: Vec::new(),
        block: vec![0.0; 256],
        takes: 0,
    };
    let measured = bench.measure(say);
    let closed = bench.backend.close().map_err(text);
    let mut report = measured?;
    report.problems.extend(closed.err());
    report.problems.extend(bench.backend.take_warnings());
    report.figures["module_type"] = json!(kind);
    report.figures["firmware"] = json!(firmware);
    report.figures["emulated"] = json!(kind == EMULATED_TYPE);
    report.figures["rate_hz"] = json!(set.rate);
    Ok(report)
}

impl Bench {
    fn rate(&self) -> f64 {
        f64::from(self.set.rate)
    }

    /// Read a block, waiting for it if need be, and any more that are there already.
    fn pump(&mut self) -> Result<(), String> {
        let text = |e: HalError| e.to_string();
        loop {
            if let InputRead::Frames(n) = self.backend.read_input(&mut self.block).map_err(text)? {
                let new = self.block[..n].iter().map(|v| f64::from(*v));
                self.heard.extend(new);
                if let Some(v) = self.block[..n].iter().find(|v| f64::from(v.abs()) > TRIP_V) {
                    return Err(format!(
                        "the input read {v:.2} V, more than this test ever sends, so the output \
                         was stopped"
                    ));
                }
            }
            // A read waits for a block that is not there, so it is asked only for one that is.
            if self.backend.ready().map_err(text)? < self.block.len() as u64 {
                return Ok(());
            }
        }
    }

    fn listen(&mut self, seconds: f64) -> Result<(), String> {
        let until = self.heard.len() + (seconds * self.rate()) as usize;
        while self.heard.len() < until {
            self.pump()?;
        }
        Ok(())
    }

    /// Play the signal at `level` of digital full scale with `tone` samples of tone. The
    /// output is told to stop whatever happens.
    fn play(&mut self, level: f64, tone: usize, end: End) -> Result<Take, String> {
        self.heard.clear();
        let played = self.play_to_end(level, tone, end);
        let stopped = self.generator.stop(&[self.set.output]);
        self.takes += 1;
        // Kept whether or not it went well: one that did not is the one to look at.
        if let Some(folder) = &self.set.recordings {
            let bytes: Vec<u8> = self
                .heard
                .iter()
                .flat_map(|v| (*v as f32).to_le_bytes())
                .collect();
            let file = folder.join(format!("signal-{:02}.f32", self.takes));
            std::fs::write(&file, bytes)
                .map_err(|e| format!("{} was not written: {e}", file.display()))?;
        }
        let take = played?;
        let _ = stopped.map_err(|e| format!("the output was not told to stop: {e}"))?;
        Ok(take)
    }

    fn play_to_end(&mut self, level: f64, tone: usize, end: End) -> Result<Take, String> {
        let output = self.set.output;
        let failed = |what: &str, e: String| format!("the LAN-XI generator, {what}: {e}");
        let _ = self
            .generator
            .prepare(&[output])
            .map_err(|e| failed("getting ready", e.to_string()))?;
        let port = self
            .generator
            .set_up(&[StreamedOutput {
                number: output,
                gain: GAIN,
                rate: self.set.rate,
            }])
            .map_err(|e| failed("being set up", e.to_string()))?[0]
            .port;
        let addr = SocketAddr::from((*self.set.addr.ip(), port));
        let socket = TcpStream::connect_timeout(&addr, self.set.limits.timeouts.connect)
            .and_then(|s| {
                s.set_nodelay(true)?;
                s.set_nonblocking(true)?;
                Ok(s)
            })
            .map_err(|e| failed("connecting to its stream", e.to_string()))?;
        let total = TONE_AT + tone;
        // A signal ended by a command goes on until the command.
        let last = if end == End::Stop { usize::MAX } else { total };
        let mut feed = Feed {
            socket,
            waiting: Vec::new(),
            sent: 0,
            level,
        };
        let until = Instant::now() + self.set.limits.quiet;
        let fill = FILL_SAMPLES + SPARE;
        while !feed.to(fill.min(last))? {
            if Instant::now() > until {
                return Err(failed(
                    "being filled",
                    format!("it took only {} samples", feed.taken()),
                ));
            }
            self.pump()?;
        }
        // What this end has sent the module may not have read yet, and it does not say.
        self.listen(FILLING_S)?;
        let start_sent = loop {
            self.pump()?;
            let at = self.heard.len();
            match self.generator.start(&[output]) {
                Ok(_) => break at,
                // A refusal is the one answer that says it did not start (page 93).
                Err(HttpError::Refused { .. }) if Instant::now() < until => {}
                Err(e) => return Err(failed("starting", e.to_string())),
            }
        };
        self.pump()?;
        let start_answered = self.heard.len();
        loop {
            let out = self.heard.len() - start_sent;
            let done = feed.to((out + fill).min(last))?;
            match end {
                End::Stop if out >= total => break,
                End::Dry | End::Close if done && feed.sent == last => break,
                _ => self.pump()?,
            }
        }
        let sent = feed.sent;
        if end == End::Close {
            drop(feed);
        }
        let after = (FILL_SAMPLES + SPARE) as f64 / self.rate() + 1.0;
        if end != End::Stop {
            self.listen(after)?;
        }
        self.pump()?;
        let stop_sent = self.heard.len();
        let _ = self
            .generator
            .stop(&[output])
            .map_err(|e| failed("stopping", e.to_string()))?;
        self.listen(after)?;
        Ok(Take {
            volts: self.heard.clone(),
            start_sent,
            start_answered,
            stop_sent,
            sent,
        })
    }

    fn measure(&mut self, say: &mut dyn FnMut(&str)) -> Result<Report, String> {
        let rate = self.rate();
        let ms = |samples: f64| 1e3 * samples / rate;
        let kind = &self.backend.infos()[0].module;
        let mut lines = vec![if self.backend.is_emulated() {
            "SIMULATED: this was an emulated module, and shows nothing about a real one.".into()
        } else {
            format!(
                "A LAN-XI Type {}, firmware {}, at {rate} samples a second.",
                kind.kind.number, kind.version.firmware
            )
        }];
        let mut problems = Vec::new();
        say("Reading the input with the output off");
        self.heard.clear();
        self.listen(0.5)?;
        let quiet = Quiet::of(&self.heard);
        lines.push(format!(
            "With the output off the input reads {:.6} V, with {:.6} V RMS of noise.",
            quiet.mean, quiet.rms
        ));
        if quiet.peak > 0.05 {
            return Err(format!(
                "the input reads up to {:.3} V with the output off. Something else is on it, or \
                 it is picking up noise",
                quiet.peak
            ));
        }

        say("Finding the level, from far below 1 V up");
        let (full_scale_v, sign) = self.find_level(&quiet)?;
        let inverted = sign < 0.0;
        lines.push(format!(
            "At a gain of 1, digital full scale is {full_scale_v:.4} V peak, and a positive \
             sample is a {} voltage.",
            if inverted { "negative" } else { "positive" }
        ));
        if inverted {
            problems.push("a positive sample comes out as a negative voltage".into());
        }
        let most = 0.9 * GAIN * full_scale_v;
        let level_v = self.set.level_v.min(most);
        let level = level_v / (GAIN * full_scale_v);

        if let Some(hold_s) = self.set.hold_s {
            let tone_hz = rate / PERIOD as f64;
            say(&format!(
                "Playing {tone_hz:.0} Hz at {level_v:.3} V peak, {:.3} V RMS on a meter, for \
                 {hold_s:.0} s",
                level_v / 2f64.sqrt()
            ));
            self.play(level, (hold_s * rate) as usize, End::Stop)?;
            lines.push(format!(
                "The tone was held on for {hold_s:.0} s and stopped."
            ));
            let figures = json!({"full_scale_v": full_scale_v, "level_v": level_v});
            return Ok(Report {
                figures,
                lines,
                problems,
            });
        }

        let mut delays = Vec::new();
        let mut stops = Vec::new();
        let mut levels = Vec::new();
        for n in 1..=self.set.starts {
            say(&format!("Start {n} of {}", self.set.starts));
            // Not the same length each time, so the stop comes at another place in the tone.
            let tone = (0.5 * rate) as usize + 37 * n;
            let take = self.play(level, tone, End::Stop)?;
            let found = find(&take)?;
            delays.push((
                found.zero as f64 - take.start_answered as f64,
                found.zero as f64 - take.start_sent as f64,
            ));
            let steady = Steady::of(&take.volts, found, take.stop_sent)?;
            levels.push(steady.level_v);
            stops.push(Ending::of(&take.volts, take.stop_sent, &quiet, level_v));
        }
        let least = delays.iter().map(|d| d.1).fold(f64::INFINITY, f64::min);
        let most = delays.iter().map(|d| d.1).fold(0.0, f64::max);
        let answered = delays.iter().map(|d| d.0).fold(f64::INFINITY, f64::min);
        lines.push(format!(
            "From sending the start command to the first sample at the input: {:.2} to {:.2} ms \
             over {} starts. The shortest from the command's answer: {:.2} ms.",
            ms(least),
            ms(most),
            delays.len(),
            ms(answered)
        ));
        for (n, level) in levels.iter().enumerate() {
            if (level / level_v - 1.0).abs() > 0.02 {
                problems.push(format!(
                    "start {} came back at {level:.4} V for {level_v:.4} V sent",
                    n + 1
                ));
            }
        }
        describe("After the stop command", &stops, rate, &mut lines);
        for e in stops.iter().filter(|e| e.quiet_after.is_none()) {
            problems.push(format!(
                "the output did not stop when told to; it still read {:.3} V RMS",
                e.rest_rms
            ));
        }

        say(&format!(
            "Playing {:.0} s without a break",
            self.set.steady_s
        ));
        let take = self.play(level, (self.set.steady_s * rate) as usize, End::Stop)?;
        let found = find(&take)?;
        let steady = Steady::of(&take.volts, found, take.stop_sent)?;
        lines.push(format!(
            "Over {:.1} s the output ran {:+.4} parts per million fast of the input, with {} \
             breaks. The tone was {:.4} V.",
            steady.seconds(rate),
            steady.ppm,
            steady.breaks,
            steady.level_v
        ));
        if steady.breaks > 0 {
            problems.push(format!(
                "the signal was not whole: {} breaks in {:.1} s",
                steady.breaks,
                steady.seconds(rate)
            ));
        }

        let mut ends = Vec::new();
        for (end, name, what) in [
            (
                End::Dry,
                "dry",
                "After the last sample, with the connection open",
            ),
            (
                End::Close,
                "closed",
                "After the last sample, with the connection closed",
            ),
        ] {
            say(what);
            // Longer than the module has to have before it starts, at any rate.
            let take = self.play(level, 2 * FILL_SAMPLES, end)?;
            let found = find(&take)?;
            let from = found.zero + take.sent;
            let before = &take.volts[..take.stop_sent];
            let ending = Ending::of(before, from.min(before.len()), &quiet, level_v);
            describe(what, std::slice::from_ref(&ending), rate, &mut lines);
            if ending.quiet_after.is_none() {
                problems.push(format!(
                    "with no more samples ({name}) the output did not go to zero; it read {:.3} V \
                     mean and {:.3} V RMS until the stop command",
                    ending.rest_mean, ending.rest_rms
                ));
            }
            ends.push((name, ending));
        }
        let figures = json!({
            "full_scale_v": full_scale_v,
            "inverted": inverted,
            "level_v": level_v,
            "levels_v": levels,
            "noise_rms_v": quiet.rms,
            "start_delay_samples": delays.iter().map(|d| d.1).collect::<Vec<_>>(),
            "start_delay_after_answer_samples": delays.iter().map(|d| d.0).collect::<Vec<_>>(),
            "stops": stops.iter().map(Ending::figures).collect::<Vec<_>>(),
            "steady": {"seconds": steady.seconds(rate), "ppm": steady.ppm,
                "breaks": steady.breaks, "level_v": steady.level_v},
            "dry": ends[0].1.figures(),
            "closed": ends[1].1.figures(),
        });
        Ok(Report {
            figures,
            lines,
            problems,
        })
    }

    /// The volts at a gain of 1 and digital full scale, and which way up.
    fn find_level(&mut self, quiet: &Quiet) -> Result<(f64, f64), String> {
        let mut said = String::new();
        for level in FIND_LEVELS {
            let take = self.play(level, self.set.rate as usize / 4, End::Stop)?;
            let peak = take.volts.iter().fold(0f64, |m, v| m.max(v.abs()));
            // One that is barely there gives a poor figure, and the next is larger.
            match find(&take) {
                Ok(found) if peak > 5.0 * quiet.peak => {
                    let steady = Steady::of(&take.volts, found, take.stop_sent)?;
                    return Ok((steady.level_v / (GAIN * level), found.sign));
                }
                Ok(_) => {}
                Err(e) => said = e,
            }
            // What came back and is not the signal does not get louder.
            if peak > (20.0 * quiet.peak).max(0.02) {
                return Err(said);
            }
        }
        Err(format!(
            "the signal did not come back, up to {} of full scale. Look at the cable from output \
             {} to input {}. Nothing louder was sent. {said}",
            GAIN * FIND_LEVELS[FIND_LEVELS.len() - 1],
            self.set.output,
            self.set.input
        ))
    }
}

/// The connection to the generator, and the signal's next sample.
struct Feed {
    socket: TcpStream,
    waiting: Vec<u8>,
    sent: usize,
    level: f64,
}

impl Feed {
    /// Send up to sample `to`, as far as the connection takes it. True when it took all.
    fn to(&mut self, to: usize) -> Result<bool, String> {
        while self.sent < to {
            let v = self.level * signal(self.sent);
            self.waiting.extend(word(v).map_err(|e| e.to_string())?);
            self.sent += 1;
        }
        while !self.waiting.is_empty() {
            match self.socket.write(&self.waiting) {
                Ok(0) => return Err("the LAN-XI module closed the generator's stream".into()),
                Ok(n) => {
                    self.waiting.drain(..n);
                }
                Err(e) if e.kind() == ErrorKind::WouldBlock => return Ok(false),
                Err(e) if e.kind() == ErrorKind::Interrupted => {}
                Err(e) => return Err(format!("the generator's stream was lost: {e}")),
            }
        }
        Ok(true)
    }

    fn taken(&self) -> usize {
        self.sent - self.waiting.len().div_ceil(4)
    }
}

/// The signal, over -1 to 1.
fn signal(k: usize) -> f64 {
    if (PATTERN_AT..PATTERN_AT + CHIP * CHIPS).contains(&k) {
        return chip((k - PATTERN_AT) / CHIP);
    }
    if k < TONE_AT {
        return 0.0;
    }
    let fade = ((k - TONE_AT) as f64 / FADE as f64).min(1.0);
    fade * (TAU * (k % PERIOD) as f64 / PERIOD as f64).sin()
}

/// A maximal-length sequence: it is like itself in one place only.
fn chip(n: usize) -> f64 {
    let mut s = 1u8;
    for _ in 0..n {
        let bit = (s >> 7 ^ s >> 5 ^ s >> 4 ^ s >> 3) & 1;
        s = s << 1 | bit;
    }
    if s & 1 == 1 {
        1.0
    } else {
        -1.0
    }
}

/// Where the pattern is, in the two seconds after the start command.
fn find(take: &Take) -> Result<Found, String> {
    let pattern: Vec<f64> = (0..CHIP * CHIPS).map(|k| signal(PATTERN_AT + k)).collect();
    let v = &take.volts;
    let from = take.start_sent;
    let to = v.len().saturating_sub(pattern.len());
    let mut best = (0.0f64, 0);
    for at in from..to.min(from + 2 * 65_536) {
        let heard = &v[at..at + pattern.len()];
        let (mut both, mut own) = (0.0, 0.0);
        for (a, b) in heard.iter().zip(&pattern) {
            both += a * b;
            own += a * a;
        }
        let likeness = both / (own * pattern.len() as f64).sqrt();
        if likeness.abs() > best.0.abs() {
            best = (likeness, at);
        }
    }
    if best.0.abs() < LIKENESS || best.1 < PATTERN_AT {
        let q = Quiet::of(&v[from..]);
        let up = v[from..]
            .windows(2)
            .filter(|w| w[0] < q.mean && w[1] >= q.mean);
        return Err(format!(
            "what came back is not the signal that was sent: {:.6} V RMS, crossing its mean \
             upward {} times in {} samples, and {:.0} % like the pattern at best",
            q.rms,
            up.count(),
            v.len() - from,
            100.0 * best.0.abs()
        ));
    }
    Ok(Found {
        zero: best.1 - PATTERN_AT,
        sign: best.0.signum(),
    })
}

struct Quiet {
    mean: f64,
    rms: f64,
    peak: f64,
}

impl Quiet {
    fn of(v: &[f64]) -> Self {
        let n = v.len().max(1) as f64;
        let mean = v.iter().sum::<f64>() / n;
        Quiet {
            mean,
            rms: (v.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / n).sqrt(),
            peak: v.iter().fold(0.0, |m, x| m.max(x.abs())),
        }
    }
}

/// The tone over a take, a window at a time.
struct Steady {
    level_v: f64,
    /// How much faster the output's clock is than the input's.
    ppm: f64,
    /// Windows where the tone was not what the ones around it say.
    breaks: usize,
    windows: usize,
}

impl Steady {
    fn of(v: &[f64], found: Found, to: usize) -> Result<Self, String> {
        let from = found.zero + TONE_AT + 2 * FADE;
        let whole = to.min(v.len()).saturating_sub(from) / WINDOW;
        if whole < 3 {
            return Err("the tone was too short to measure".into());
        }
        // Whole periods, so the mean and the two halves of the tone do not mix.
        let windows: Vec<(f64, f64)> = (0..whole)
            .map(|w| {
                let at = from + w * WINDOW;
                let (mut s, mut c) = (0.0, 0.0);
                for (k, x) in v[at..at + WINDOW].iter().enumerate() {
                    let a = TAU * ((at - found.zero + k) % PERIOD) as f64 / PERIOD as f64;
                    s += x * a.sin();
                    c += x * a.cos();
                }
                let half = found.sign * WINDOW as f64 / 2.0;
                ((s / half).hypot(c / half), (c / half).atan2(s / half))
            })
            .collect();
        let steps: Vec<f64> = windows
            .windows(2)
            .map(|w| (w[1].1 - w[0].1 + TAU / 2.0).rem_euclid(TAU) - TAU / 2.0)
            .collect();
        // The middle one of each, which a break does not move.
        let middle = |mut v: Vec<f64>| {
            v.sort_by(f64::total_cmp);
            v[v.len() / 2]
        };
        let step = middle(steps.clone());
        let level_v = middle(windows.iter().map(|w| w.0).collect());
        let broken = |k: &usize| {
            (steps[*k] - step).abs() > 0.02 || (windows[*k].0 / level_v - 1.0).abs() > 0.01
        };
        let breaks = (0..steps.len()).filter(broken).count();
        // With no break the whole length gives the rate, and far better than one step.
        let mean = steps.iter().sum::<f64>() / steps.len() as f64;
        let turn = if breaks == 0 { mean } else { step };
        Ok(Steady {
            level_v,
            ppm: 1e6 * turn / (TAU * (WINDOW / PERIOD) as f64),
            breaks,
            windows: whole,
        })
    }

    fn seconds(&self, rate: f64) -> f64 {
        (self.windows * WINDOW) as f64 / rate
    }
}

/// What the output did from a place on.
#[derive(Debug, Clone, Copy)]
struct Ending {
    /// Samples until it was at zero and stayed there. `None`: it did not.
    quiet_after: Option<usize>,
    /// The largest change from one sample to the next as it ended, volts.
    step_v: f64,
    /// The last quarter second.
    rest_mean: f64,
    rest_rms: f64,
}

impl Ending {
    fn of(v: &[f64], from: usize, quiet: &Quiet, level_v: f64) -> Self {
        let over = (3.0 * (quiet.peak - quiet.mean.abs())).max(0.02 * level_v);
        let loud = v[from..]
            .iter()
            .rposition(|x| (x - quiet.mean).abs() > over)
            .map_or(0, |k| k + 1);
        let last = from + loud;
        // It has to have been quiet for longer than a tone takes to pass through zero.
        let ended = v.len() - last > 4 * PERIOD;
        let near = &v[last.saturating_sub(PERIOD)..(last + PERIOD).min(v.len())];
        let rest = &v[v.len().saturating_sub(16_384.min(v.len() - from).max(1))..];
        let n = rest.len() as f64;
        Ending {
            quiet_after: ended.then_some(loud),
            step_v: near.windows(2).fold(0.0, |m, w| m.max((w[1] - w[0]).abs())),
            rest_mean: rest.iter().sum::<f64>() / n,
            rest_rms: (rest.iter().map(|x| x * x).sum::<f64>() / n).sqrt(),
        }
    }

    fn figures(&self) -> Value {
        json!({"quiet_after_samples": self.quiet_after, "largest_step_v": self.step_v,
            "rest_mean_v": self.rest_mean, "rest_rms_v": self.rest_rms})
    }
}

fn describe(what: &str, ends: &[Ending], rate: f64, lines: &mut Vec<String>) {
    let quiet: Vec<f64> = ends
        .iter()
        .filter_map(|e| e.quiet_after)
        .map(|n| 1e3 * n as f64 / rate)
        .collect();
    let step = ends.iter().map(|e| e.step_v).fold(0.0, f64::max);
    lines.push(if quiet.len() == ends.len() {
        let least = quiet.iter().copied().fold(f64::INFINITY, f64::min);
        let most = quiet.iter().copied().fold(0.0, f64::max);
        format!(
            "{what}: the output was at zero {least:.2} to {most:.2} ms later. The largest change \
             between two samples as it ended was {step:.3} V."
        )
    } else {
        format!(
            "{what}: the output did not go to zero in {} of {}.",
            ends.len() - quiet.len(),
            ends.len()
        )
    });
}
