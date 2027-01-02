//! A test of LAN-XI generators, with outputs wired to inputs.
//!
//! What a backend has to know before it may drive anything is not in the guide: the volts
//! at full scale, how long a sample takes to come out, whether that time is the same at
//! every start, and what the output does when it is stopped or its samples end. With
//! several outputs there is also whether they start on the same sample and stay together.
//! This plays known signals, reads them back through [`LanXiBackend`] and measures them.
//!
//! It is a test of its own and not a station. No run can use it, and it is no way round
//! the arm gate: it plays fixed signals, never above [`LEVEL_LIMIT_V`].
//!
//! One measurement does for every wiring: one output of a module on one of its inputs
//! ([`Settings::new`]), two on two ([`Settings::two_outputs`]), and two modules with their
//! outputs on each other's inputs ([`Settings::crossed`]). Every output plays at once, each
//! a signal that is not taken for another's, so a cable in the wrong place is named.
//!
//! How the level is kept down when the volts at full scale are not known: an output's
//! gain is [`GAIN`] throughout, and the first signals are at most [`FIND_LEVELS`] of what
//! that leaves. They go up until each is read back, and only then is the level in volts
//! known and the test's own signal sent. If one is not read back it ends there.
//!
//! What it cannot say: how an output ends when the link or this computer goes, or what it
//! does as the module is turned on and off, because the recording goes with them. For
//! those it holds the signal on while a person reads a meter ([`Settings::hold_s`]). Nor
//! can crossed modules say how much of a difference between them is the outputs' and how
//! much the inputs' own clocks: an output is heard only by the other module.

mod bench;
mod signal;

use crate::backend::{device_id, LanXiBackend, Limits};
use crate::set::Sync;
use crate::shown::EMULATED_TYPE;
use bench::Bench;
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_hal::{AcquisitionConfig, Backend, HalError};
use hertzforge_lanxi_proto::generator::{FILL_SAMPLES, STREAM_RATES};
use serde_json::{json, Value};
use signal::{find, signed, tone_hz, Ending, Found, Quiet, Steady, Windows, VOICES_MOST};
use std::net::SocketAddrV4;
use std::path::PathBuf;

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
/// The least samples of tone in a finding signal. It is measured in windows of 1024 samples and
/// needs three, however late the module starts: a quarter second at the lowest rate left 31 ms.
const FIND_TONE: usize = 8_192;
/// Outputs further apart than this did not start on the same sample, or did not stay.
const SAME_SAMPLE: f64 = 0.5;
/// How much of another output an input may hear.
const CROSS_MOST: f64 = 0.01;

/// An output and the input it is wired to, each as its module's place among
/// [`Settings::modules`] and its number there, from 1.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Cable {
    pub output: (usize, u32),
    pub input: (usize, u32),
}

#[derive(Debug, Clone)]
pub struct Settings {
    /// The first gives the others the time.
    pub modules: Vec<SocketAddrV4>,
    pub sync: Sync,
    pub cables: Vec<Cable>,
    /// Every input that is read. One with no cable has to stay quiet.
    pub inputs: Vec<(usize, u32)>,
    pub rate: u32,
    pub level_v: f64,
    pub starts: usize,
    pub steady_s: f64,
    /// Instead of the measurements, play the tone this long for a person with a meter.
    pub hold_s: Option<f64>,
    /// A person has said that nothing but the cable and a meter is on any output.
    pub only_the_cable: bool,
    /// Where to keep each recording, as little-endian 32-bit floats in volts, a sample of
    /// each of `inputs` and then the next.
    pub recordings: Option<PathBuf>,
    pub limits: Limits,
}

impl Settings {
    /// Output 1 on input 1.
    pub fn new(addr: SocketAddrV4) -> Self {
        Self::one_output(addr, 1, 1)
    }

    pub fn one_output(addr: SocketAddrV4, output: u32, input: u32) -> Self {
        Self::wired(vec![addr], vec![((0, output), (0, input))])
    }

    /// Outputs 1 and 2 of one module on its inputs 1 and 2.
    pub fn two_outputs(addr: SocketAddrV4) -> Self {
        Self::wired(vec![addr], vec![((0, 1), (0, 1)), ((0, 2), (0, 2))])
    }

    /// Outputs 1 and 2 of each module on inputs 1 and 2 of the other. Inputs 3 and 4 of each
    /// are read as well, with nothing on them.
    pub fn crossed(first: SocketAddrV4, second: SocketAddrV4) -> Self {
        let cables = vec![
            ((0, 1), (1, 1)),
            ((0, 2), (1, 2)),
            ((1, 1), (0, 1)),
            ((1, 2), (0, 2)),
        ];
        let mut set = Self::wired(vec![first, second], cables);
        set.inputs = (0..2).flat_map(|m| (1..=4).map(move |n| (m, n))).collect();
        set
    }

    fn wired(modules: Vec<SocketAddrV4>, cables: Vec<((usize, u32), (usize, u32))>) -> Self {
        Settings {
            modules,
            sync: Sync::default(),
            inputs: cables.iter().map(|c| c.1).collect(),
            cables: cables
                .into_iter()
                .map(|(output, input)| Cable { output, input })
                .collect(),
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

    /// What a module is called in a report, which gives no address.
    fn module_name(&self, module: usize) -> String {
        match self.modules.len() {
            1 => "the module".into(),
            _ => format!("module {}", module + 1),
        }
    }

    fn place(&self, kind: &str, (module, number): (usize, u32)) -> String {
        match self.modules.len() {
            1 => format!("{kind} {number}"),
            _ => format!("{kind} {number} of {}", self.module_name(module)),
        }
    }

    fn output_name(&self, cable: usize) -> String {
        self.place("output", self.cables[cable].output)
    }

    fn input_name(&self, input: usize) -> String {
        self.place("input", self.inputs[input])
    }

    /// The input an output is wired to, among those read.
    fn input_of(&self, cable: usize) -> usize {
        let wired = self.cables[cable].input;
        self.inputs.iter().position(|i| *i == wired).unwrap_or(0)
    }
}

/// What was measured. `figures` is for a program and `lines` for a person.
#[derive(Debug, Clone)]
pub struct Report {
    pub figures: Value,
    pub lines: Vec<String>,
    /// What did not go as a generator should.
    pub problems: Vec<String>,
    /// What was judged. Empty when the tone was only held for a meter.
    pub checks: Vec<Judged>,
    /// What was tested, and the figures a person passes on with the result.
    pub what: String,
    pub numbers: Vec<String>,
}

/// One thing the test judges, and what was wrong with it.
#[derive(Debug, Clone)]
pub struct Judged {
    pub what: String,
    pub problems: Vec<String>,
}

impl Report {
    /// Something was judged and nothing was wrong.
    pub fn passed(&self) -> bool {
        !self.checks.is_empty() && self.problems.is_empty()
    }

    /// The result, for a person to pass on as text. It has what a module's row in
    /// [`crate::shown`] needs, and what says where to look when something failed.
    pub fn summary(&self) -> String {
        let result = match (self.checks.is_empty(), self.passed()) {
            (true, _) => "NOTHING WAS JUDGED. What the meter did is the result",
            (_, true) => "PASSED",
            (_, false) => "FAILED",
        };
        let mut all = vec![
            format!("RESULT: {result}"),
            self.what.clone(),
            String::new(),
        ];
        for c in &self.checks {
            let word = if c.problems.is_empty() {
                "pass"
            } else {
                "FAIL"
            };
            all.push(format!("  {word}  {}", c.what));
            all.extend(c.problems.iter().map(|p| format!("        {p}")));
        }
        if self.checks.is_empty() {
            all.extend(self.problems.iter().map(|p| format!("  {p}")));
        }
        if !self.numbers.is_empty() {
            all.push(String::new());
            all.extend(self.numbers.iter().map(|n| format!("  {n}")));
        }
        all.join("\n").trim_end().to_string()
    }
}

/// What the test judges.
#[derive(Debug, Clone, Copy, PartialEq)]
enum Check {
    Polarity,
    Level,
    Stop,
    Whole,
    Dry,
    Closed,
    SameSample,
    Together,
    Cross,
    Reading,
}

/// Those that a test of one output has, and those that one of several has as well.
const CHECKS: [Check; 7] = [
    Check::Polarity,
    Check::Level,
    Check::Stop,
    Check::Whole,
    Check::Dry,
    Check::Closed,
    Check::Reading,
];
const CHECKS_OF_SEVERAL: [Check; 3] = [Check::SameSample, Check::Together, Check::Cross];

impl Check {
    fn what(self) -> &'static str {
        match self {
            Check::Polarity => "A positive sample is a positive voltage",
            Check::Level => "The level came back as sent at every start",
            Check::Stop => "Every output stopped when told to",
            Check::Whole => "The long tone had no breaks",
            Check::Dry => "Every output went to zero when its samples ended",
            Check::Closed => "Every output went to zero when its connection was closed",
            Check::SameSample => "The outputs started on the same sample every time",
            Check::Together => "The outputs stayed together over the long tone",
            Check::Cross => "No input heard an output that is not wired to it",
            Check::Reading => "The modules reported nothing wrong",
        }
    }
}

/// A report before it is known what goes with which check.
struct Outcome {
    figures: Value,
    lines: Vec<String>,
    problems: Vec<(Check, String)>,
    judged: Vec<Check>,
    what: String,
    numbers: Vec<String>,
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

/// One playing of every output and what came back. Places are counted in frames read.
struct Take {
    /// By input.
    heard: Vec<Vec<f64>>,
    start_sent: usize,
    start_answered: usize,
    stop_sent: usize,
    /// Samples each output was sent.
    sent: usize,
}

/// Run the test. `say` is told what is being done, for a person who waits.
///
/// Neither a report nor a refusal says where a module was: they are sent to other people.
pub fn run(set: &Settings, say: &mut dyn FnMut(&str)) -> Result<Report, String> {
    let hide = |mut text: String| {
        // The address is written with its port and without, and the first holds the second.
        for (k, addr) in set.modules.iter().enumerate() {
            text = text.replace(&addr.to_string(), &set.module_name(k));
        }
        for (k, addr) in set.modules.iter().enumerate() {
            text = text.replace(&addr.ip().to_string(), &set.module_name(k));
        }
        text
    };
    let mut found = test(set, say).map_err(hide)?;
    let problems: Vec<(Check, String)> = found
        .problems
        .into_iter()
        .map(|(c, text)| (c, hide(text)))
        .collect();
    let of = |check: Check| Judged {
        what: check.what().into(),
        problems: problems
            .iter()
            .filter(|p| p.0 == check)
            .map(|p| p.1.clone())
            .collect(),
    };
    let checks = found.judged.into_iter().map(of).collect();
    let problems: Vec<String> = problems.iter().map(|p| p.1.clone()).collect();
    found.figures["problems"] = json!(problems);
    Ok(Report {
        figures: found.figures,
        lines: found.lines,
        problems,
        checks,
        what: found.what,
        numbers: found.numbers,
    })
}

fn test(set: &Settings, say: &mut dyn FnMut(&str)) -> Result<Outcome, String> {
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
    if set.starts == 0 {
        return Err("the test starts the outputs at least once".into());
    }
    if set.cables.is_empty() || set.cables.len() > VOICES_MOST {
        return Err(format!("the test plays 1 to {VOICES_MOST} outputs"));
    }
    if (1..set.modules.len()).any(|k| set.modules[..k].contains(&set.modules[k])) {
        return Err("the two modules have one address between them".into());
    }
    let physical =
        |(module, number): &(usize, u32)| format!("{}/ai{number}", device_id(set.modules[*module]));
    let inputs = set.inputs.iter().map(physical).collect();
    let mut backend = LanXiBackend::for_set(set.modules.clone(), inputs, set.sync, set.limits);
    let text = |e: HalError| e.to_string();
    backend.open().map_err(text)?;
    for (k, info) in backend.infos().iter().enumerate() {
        may_play(set, k, &info.module.kind.number)?;
        let outputs = info.number_of_output_channels;
        let device = device_id(set.modules[k]);
        for (_, number) in set.cables.iter().map(|c| c.output).filter(|o| o.0 == k) {
            if !(1..=outputs).contains(&number) {
                return Err(format!(
                    "the module at {device} has {outputs} outputs, and no output {number}"
                ));
            }
        }
    }
    let row = |n: usize| {
        let mut row = Channel::new(n as u32 + 1);
        row.role = ChannelRole::Monitor;
        // No sensor current: it would go into the output.
        row.interface = Interface::SingleEnded;
        row.units = Units::VoltageV;
        row.sensitivity_mv_per_eu = 1000.0;
        row.range_max = 2.0 * LEVEL_LIMIT_V;
        row
    };
    let table = ChannelTable {
        channels: (0..set.inputs.len()).map(row).collect(),
        ..ChannelTable::default()
    };
    let acq = AcquisitionConfig::new(f64::from(set.rate), set.rate as usize / 8);
    backend.configure(&table, &acq).map_err(text)?;
    if set.modules.len() > 1 {
        say("Waiting for the modules' clocks to lock to the first one's, up to 20 s");
    }
    backend.arm().map_err(text)?;
    backend.start().map_err(text)?;
    let mut bench = Bench::new(backend, set.clone());
    let measured = measure(&mut bench, set, say);
    let closed = bench.backend.close().map_err(text);
    let mut report = measured?;
    let said = closed
        .err()
        .into_iter()
        .chain(bench.backend.take_warnings());
    report.problems.extend(said.map(|w| (Check::Reading, w)));
    let modules: Vec<Value> = bench
        .backend
        .infos()
        .iter()
        .map(|i| {
            json!({"module_type": i.module.kind.number, "firmware": i.module.version.firmware,
                "emulated": i.module.kind.number == EMULATED_TYPE})
        })
        .collect();
    // For one module they are with the rest.
    match &modules[..] {
        [one] => {
            for name in ["module_type", "firmware", "emulated"] {
                report.figures[name] = one[name].clone();
            }
        }
        _ => {
            report.figures["emulated"] = json!(bench.backend.is_emulated());
            report.figures["modules"] = json!(modules);
        }
    }
    report.figures["rate_hz"] = json!(set.rate);
    Ok(report)
}

/// Nothing is played on a module that is not emulated unless the build and the person both
/// say so.
fn may_play(set: &Settings, module: usize, kind: &str) -> Result<(), String> {
    if kind == EMULATED_TYPE {
        return Ok(());
    }
    if !LANXI_HARDWARE {
        return Err(format!(
            "this build plays nothing on a real LAN-XI module, and {} is a type {kind}. \
             Build it with --features lanxi-hardware",
            device_id(set.modules[module])
        ));
    }
    if !set.only_the_cable {
        return Err(
            "say that only the cable to the input and a meter are on each output, with \
             --only-the-cable. No amplifier, shaker or other equipment may be on it"
                .into(),
        );
    }
    Ok(())
}

/// What is known of one output.
struct Measured {
    full_scale_v: f64,
    inverted: bool,
    /// Volts, and the fraction of digital full scale that gives them.
    level_v: f64,
    level: f64,
    levels: Vec<f64>,
    /// From the start command's answer, and from its sending, in samples.
    delays: Vec<(f64, f64)>,
    stops: Vec<Ending>,
}

fn measure(
    bench: &mut Bench,
    set: &Settings,
    say: &mut dyn FnMut(&str),
) -> Result<Outcome, String> {
    let rate = bench.rate();
    let ms = |samples: f64| 1e3 * samples / rate;
    let alone = set.cables.len() == 1;
    let every = 0..set.cables.len();
    // What starts a line about one output, and a problem with it.
    let whose = |n: usize| match alone {
        true => String::new(),
        false => {
            let mut name = set.output_name(n);
            name[..1].make_ascii_uppercase();
            format!("{name}. ")
        }
    };
    let the = |n: usize| match alone {
        true => "the output".to_string(),
        false => set.output_name(n),
    };
    let kinds: Vec<String> = bench
        .backend
        .infos()
        .iter()
        .map(|i| {
            format!(
                "Type {}, firmware {}",
                i.module.kind.number, i.module.version.firmware
            )
        })
        .collect();
    let mut lines = vec![match (bench.backend.is_emulated(), kinds.len()) {
        (true, 1) => {
            "SIMULATED: this was an emulated module, and shows nothing about a real one.".into()
        }
        (true, _) => {
            "SIMULATED: these were emulated modules, and show nothing about real ones.".into()
        }
        (false, 1) => format!("A LAN-XI {}, at {rate} samples a second.", kinds[0]),
        (false, _) => format!(
            "LAN-XI modules at {rate} samples a second, the first giving the time: {}.",
            kinds.join("; ")
        ),
    }];
    let wiring = match (set.modules.len(), set.cables.len()) {
        (1, 1) => "One output",
        (1, _) => "Two outputs of one module",
        _ => "Two modules, each playing into the other",
    };
    let about = match bench.backend.is_emulated() {
        true => format!(
            "SIMULATED, so nothing about a real module. {wiring}, {rate} samples/s, {} V",
            set.level_v
        ),
        false => format!(
            "{wiring}, {}, {rate} samples/s, {} V",
            kinds.join("; "),
            set.level_v
        ),
    };
    let mut problems = Vec::new();

    say(match set.inputs.len() {
        1 => "Reading the input with the output off",
        _ => "Reading the inputs with every output off",
    });
    let quiet: Vec<Quiet> = bench.quiet(0.5)?.iter().map(|v| Quiet::of(v)).collect();
    for (i, quiet) in quiet.iter().enumerate() {
        let what = match alone {
            true => "the input".to_string(),
            false => set.input_name(i),
        };
        lines.push(format!(
            "With the output{} off {what} reads {:.6} V, with {:.6} V RMS of noise.",
            if alone { "" } else { "s" },
            quiet.mean,
            quiet.rms
        ));
        if quiet.peak > 0.05 {
            return Err(format!(
                "{what} reads up to {:.3} V with the output off. Something else is on it, or \
                 it is picking up noise",
                quiet.peak
            ));
        }
    }

    say("Finding the level, from far below 1 V up");
    let mut all: Vec<Measured> = find_levels(bench, set, &quiet)?
        .into_iter()
        .map(|(full_scale_v, sign)| {
            let level_v = set.level_v.min(0.9 * GAIN * full_scale_v);
            Measured {
                full_scale_v,
                inverted: sign < 0.0,
                level_v,
                level: level_v / (GAIN * full_scale_v),
                levels: Vec::new(),
                delays: Vec::new(),
                stops: Vec::new(),
            }
        })
        .collect();
    for (n, m) in all.iter().enumerate() {
        lines.push(format!(
            "{}At a gain of 1, digital full scale is {:.4} V peak, and a positive sample is a {} \
             voltage.",
            whose(n),
            m.full_scale_v,
            if m.inverted { "negative" } else { "positive" }
        ));
        if m.inverted {
            let said = match alone {
                true => "a positive sample comes out as a negative voltage".to_string(),
                false => format!("a positive sample on {} is a negative voltage", the(n)),
            };
            problems.push((Check::Polarity, said));
        }
    }
    let levels: Vec<f64> = all.iter().map(|m| m.level).collect();

    if let Some(hold_s) = set.hold_s {
        let held: Vec<String> = every
            .clone()
            .map(|n| {
                let on = if alone {
                    String::new()
                } else {
                    format!(" on {}", the(n))
                };
                format!(
                    "{:.0} Hz at {:.3} V peak, {:.3} V RMS on a meter{on}",
                    tone_hz(n, rate),
                    all[n].level_v,
                    all[n].level_v / 2f64.sqrt()
                )
            })
            .collect();
        say(&format!("Playing {}, for {hold_s:.0} s", held.join("; ")));
        bench.play(&levels, (hold_s * rate) as usize, End::Stop)?;
        lines.push(format!(
            "The tone was held on for {hold_s:.0} s and stopped."
        ));
        let each = all
            .iter()
            .map(|m| json!({"full_scale_v": m.full_scale_v, "level_v": m.level_v}));
        return Ok(Outcome {
            figures: figures_of(set, each.collect()),
            lines,
            problems,
            judged: Vec::new(),
            what: about,
            numbers: Vec::new(),
        });
    }

    // By start, when each output's first sample was at its input, against the first's.
    let mut apart: Vec<Vec<f64>> = Vec::new();
    for start in 1..=set.starts {
        say(&format!("Start {start} of {}", set.starts));
        // Not the same length each time, so the stop comes at another place in the tone.
        let tone = (0.5 * rate) as usize + 37 * start;
        let take = bench.play(&levels, tone, End::Stop)?;
        let found = find_all(&take, set)?;
        let windows = Windows::of(&found, take.stop_sent)?;
        let mut zeros = Vec::new();
        for (n, m) in all.iter_mut().enumerate() {
            let input = set.input_of(n);
            let v = &take.heard[input];
            m.delays.push((
                found[n].zero as f64 - take.start_answered as f64,
                found[n].zero as f64 - take.start_sent as f64,
            ));
            let steady = Steady::of(v, n, found[n], windows);
            m.levels.push(steady.level_v);
            zeros.push(steady.zero_at[0]);
            m.stops
                .push(Ending::of(v, take.stop_sent, &quiet[input], m.level_v));
        }
        apart.push(zeros.iter().map(|z| z - zeros[0]).collect());
    }
    for (n, m) in all.iter().enumerate() {
        let sent = |f: fn(f64, f64) -> f64, first| m.delays.iter().map(|d| d.1).fold(first, f);
        let answered = m.delays.iter().map(|d| d.0).fold(f64::INFINITY, f64::min);
        lines.push(format!(
            "{}From sending the start command to the first sample at the input: {:.2} to {:.2} ms \
             over {} starts. The shortest from the command's answer: {:.2} ms.",
            whose(n),
            ms(sent(f64::min, f64::INFINITY)),
            ms(sent(f64::max, 0.0)),
            m.delays.len(),
            ms(answered)
        ));
        for (start, level) in m.levels.iter().enumerate() {
            if (level / m.level_v - 1.0).abs() > 0.02 {
                problems.push((
                    Check::Level,
                    format!(
                        "{}start {} came back at {level:.4} V for {:.4} V sent",
                        whose(n),
                        start + 1,
                        m.level_v
                    ),
                ));
            }
        }
        describe(
            &whose(n),
            "After the stop command",
            &m.stops,
            rate,
            &mut lines,
        );
        for e in m.stops.iter().filter(|e| e.quiet_after.is_none()) {
            problems.push((
                Check::Stop,
                format!(
                    "{} did not stop when told to; it still read {:.3} V RMS",
                    the(n),
                    e.rest_rms
                ),
            ));
        }
    }

    say(&format!("Playing {:.0} s without a break", set.steady_s));
    let take = bench.play(&levels, (set.steady_s * rate) as usize, End::Stop)?;
    let found = find_all(&take, set)?;
    let windows = Windows::of(&found, take.stop_sent)?;
    let steady: Vec<Steady> = every
        .clone()
        .map(|n| Steady::of(&take.heard[set.input_of(n)], n, found[n], windows))
        .collect();
    for (n, s) in steady.iter().enumerate() {
        lines.push(format!(
            "{}Over {:.1} s the output ran {} parts per million fast of the input, with {} \
             breaks. The tone was {:.4} V.",
            whose(n),
            s.seconds(rate),
            signed(s.ppm, 4),
            s.breaks,
            s.level_v
        ));
        if s.breaks > 0 {
            problems.push((
                Check::Whole,
                format!(
                    "{}the signal was not whole: {} breaks in {:.1} s",
                    whose(n),
                    s.breaks,
                    s.seconds(rate)
                ),
            ));
        }
    }
    let together = (!alone).then(|| {
        let hears = |i: usize, n: usize| {
            let level = windows.level_of(&take.heard[i], n, found[n]);
            level / all[n].level_v
        };
        let cross: Vec<(usize, usize, f64)> = (0..set.inputs.len())
            .flat_map(|i| every.clone().map(move |n| (i, n)))
            .filter(|(i, n)| set.input_of(*n) != *i)
            .map(|(i, n)| (i, n, hears(i, n)))
            .collect();
        compared(
            set,
            rate,
            &apart,
            &steady,
            &cross,
            &mut lines,
            &mut problems,
        )
    });

    let mut ends: Vec<Vec<Ending>> = Vec::new();
    for (end, check, name, what) in [
        (
            End::Dry,
            Check::Dry,
            "dry",
            "After the last sample, with the connection open",
        ),
        (
            End::Close,
            Check::Closed,
            "closed",
            "After the last sample, with the connection closed",
        ),
    ] {
        say(what);
        // Longer than the module has to have before it starts, at any rate.
        let take = bench.play(&levels, 2 * FILL_SAMPLES, end)?;
        let found = find_all(&take, set)?;
        let mut each = Vec::new();
        for n in every.clone() {
            let input = set.input_of(n);
            let from = found[n].zero + take.sent;
            let before = &take.heard[input][..take.stop_sent];
            let ending = Ending::of(
                before,
                from.min(before.len()),
                &quiet[input],
                all[n].level_v,
            );
            describe(
                &whose(n),
                what,
                std::slice::from_ref(&ending),
                rate,
                &mut lines,
            );
            if ending.quiet_after.is_none() {
                problems.push((
                    check,
                    format!(
                    "with no more samples ({name}) {} did not go to zero; it read {:.3} V mean \
                     and {:.3} V RMS until the stop command",
                    the(n),
                    ending.rest_mean,
                    ending.rest_rms
                ),
                ));
            }
            each.push(ending);
        }
        ends.push(each);
    }
    let mut numbers: Vec<String> = every
        .clone()
        .map(|n| {
            let m = &all[n];
            let sent = m.delays.iter().map(|d| d.1);
            let least = sent.clone().fold(f64::INFINITY, f64::min);
            let zero = |ends: &[Ending]| {
                let after = ends.iter().map(|e| e.quiet_after);
                match after.collect::<Option<Vec<usize>>>() {
                    Some(all) => format!("{:.2} ms", ms(all.into_iter().max().unwrap_or(0) as f64)),
                    None => "NEVER".into(),
                }
            };
            format!(
                "{}Full scale {:.3} V. Starts {:.2} to {:.2} ms after the command. At zero after: \
                 stop {}, no samples {}, closed {}. Runs {} ppm fast. Reads {:.4} V for \
                 {:.4} V.",
                whose(n),
                m.full_scale_v,
                ms(least),
                ms(sent.fold(0.0, f64::max)),
                zero(&m.stops),
                zero(&ends[0][n..=n]),
                zero(&ends[1][n..=n]),
                signed(steady[n].ppm, 3),
                steady[n].level_v,
                m.level_v
            )
        })
        .collect();
    if let Some(t) = &together {
        numbers.extend(against_the_first(set, t));
    }
    let each = every.map(|n| {
        let (m, s) = (&all[n], &steady[n]);
        json!({
            "full_scale_v": m.full_scale_v,
            "inverted": m.inverted,
            "level_v": m.level_v,
            "levels_v": m.levels,
            "noise_rms_v": quiet[set.input_of(n)].rms,
            "start_delay_samples": m.delays.iter().map(|d| d.1).collect::<Vec<_>>(),
            "start_delay_after_answer_samples": m.delays.iter().map(|d| d.0).collect::<Vec<_>>(),
            "stops": m.stops.iter().map(Ending::figures).collect::<Vec<_>>(),
            "steady": {"seconds": s.seconds(rate), "ppm": s.ppm, "breaks": s.breaks,
                "level_v": s.level_v},
            "dry": ends[0][n].figures(),
            "closed": ends[1][n].figures(),
        })
    });
    let mut figures = figures_of(set, each.collect());
    if let Some(together) = together {
        figures["together"] = together;
    }
    let mut judged = CHECKS.to_vec();
    if !alone {
        judged.extend(CHECKS_OF_SEVERAL);
    }
    Ok(Outcome {
        figures,
        lines,
        problems,
        judged,
        what: about,
        numbers,
    })
}

/// The figures of one output as they are, and of several in a list that says which is which.
fn figures_of(set: &Settings, mut each: Vec<Value>) -> Value {
    if each.len() == 1 {
        return each.remove(0);
    }
    for (f, c) in each.iter_mut().zip(&set.cables) {
        f["output"] = json!({"module": c.output.0 + 1, "number": c.output.1});
        f["input"] = json!({"module": c.input.0 + 1, "number": c.input.1});
    }
    let inputs = set.inputs.iter();
    json!({
        "outputs": each,
        "recorded": inputs
            .map(|i| json!({"module": i.0 + 1, "number": i.1}))
            .collect::<Vec<_>>(),
    })
}

/// What the outputs did against one another: at each start, over the long tone, and at the
/// inputs that are not theirs.
fn compared(
    set: &Settings,
    rate: f64,
    apart: &[Vec<f64>],
    steady: &[Steady],
    cross: &[(usize, usize, f64)],
    lines: &mut Vec<String>,
    problems: &mut Vec<(Check, String)>,
) -> Value {
    let first = set.output_name(0);
    let us = |samples: f64| 1e6 * samples / rate;
    let range = |v: &[f64]| {
        let least = v.iter().copied().fold(f64::INFINITY, f64::min);
        (least, v.iter().copied().fold(f64::NEG_INFINITY, f64::max))
    };
    let mut moved = vec![0.0];
    for n in 1..set.cables.len() {
        let name = set.output_name(n);
        let at: Vec<f64> = apart.iter().map(|a| a[n]).collect();
        let (least, most) = range(&at);
        lines.push(format!(
            "At {} starts {name} came back {} to {} samples after {first}, which is {} to {} \
             microseconds.",
            at.len(),
            signed(least, 3),
            signed(most, 3),
            signed(us(least), 2),
            signed(us(most), 2)
        ));
        for (start, a) in at.iter().enumerate().filter(|a| a.1.abs() > SAME_SAMPLE) {
            problems.push((
                Check::SameSample,
                format!(
                "at start {} {name} came back {a:+.2} samples after {first}, so they did not start \
                 on the same sample",
                start + 1
            ),
            ));
        }
        let gap = steady[n].zero_at.iter().zip(&steady[0].zero_at);
        let (least, most) = range(&gap.map(|(a, b)| a - b).collect::<Vec<_>>());
        moved.push(most - least);
        lines.push(format!(
            "Over {:.1} s it moved {:.3} samples against {first}.",
            steady[n].seconds(rate),
            most - least
        ));
        if most - least > SAME_SAMPLE {
            problems.push((
                Check::Together,
                format!(
                "{name} and {first} did not stay together: they moved {:.2} samples against each \
                 other in {:.1} s",
                most - least,
                steady[n].seconds(rate)
            ),
            ));
        }
    }
    if set.modules.len() > 1 {
        lines.push(
            "Between outputs of different modules this holds the difference between the modules' \
             input clocks as well. This wiring cannot tell the two apart."
                .into(),
        );
    }
    let loudest = cross.iter().max_by(|a, b| a.2.total_cmp(&b.2));
    if let Some((i, n, part)) = loudest {
        lines.push(format!(
            "The most an input heard of an output it is not wired to was {:.4} % of it: {} at {}.",
            100.0 * part,
            set.output_name(*n),
            set.input_name(*i)
        ));
    }
    for (i, n, part) in cross.iter().filter(|c| c.2 > CROSS_MOST) {
        problems.push((
            Check::Cross,
            format!(
                "{} hears {:.1} % of {}, which is not wired to it",
                set.input_name(*i),
                100.0 * part,
                set.output_name(*n)
            ),
        ));
    }
    json!({
        "after_the_first_samples": apart,
        "moved_samples": moved,
        "cross": cross
            .iter()
            .map(|(i, n, part)| {
                let (o, i) = (set.cables[*n].output, set.inputs[*i]);
                json!({"output": {"module": o.0 + 1, "number": o.1},
                    "input": {"module": i.0 + 1, "number": i.1}, "part": part})
            })
            .collect::<Vec<_>>(),
    })
}

/// The figures of [`compared`], a line for each output but the first: those of one module are
/// not mixed with those of two.
fn against_the_first(set: &Settings, together: &Value) -> Vec<String> {
    let none = Vec::new();
    let list = |v: &Value| v.as_array().unwrap_or(&none).clone();
    let starts = list(&together["after_the_first_samples"]);
    let mut lines: Vec<String> = (1..set.cables.len())
        .map(|n| {
            let at: Vec<String> = starts
                .iter()
                .filter_map(|s| s[n].as_f64())
                .map(|v| signed(v, 3))
                .collect();
            format!(
                "Samples from {} to {}, by start: {}. Moved {:.3}.",
                set.output_name(0),
                set.output_name(n),
                at.join(", "),
                together["moved_samples"][n].as_f64().unwrap_or(f64::NAN)
            )
        })
        .collect();
    let cross = list(&together["cross"]);
    let heard = cross.iter().filter_map(|c| c["part"].as_f64());
    lines.push(format!(
        "The most an input heard of another output: {:.3} %.",
        100.0 * heard.fold(0.0, f64::max)
    ));
    lines
}

/// Where each output's signal is at its input.
fn find_all(take: &Take, set: &Settings) -> Result<Vec<Found>, String> {
    let one = |n: usize| {
        find(take, set.input_of(n), n).map_err(|e| match set.cables.len() {
            1 => e,
            _ => format!("{}: {e}", set.output_name(n)),
        })
    };
    (0..set.cables.len()).map(one).collect()
}

/// The volts at a gain of 1 and digital full scale of each output, and which way up it is.
fn find_levels(
    bench: &mut Bench,
    set: &Settings,
    quiet: &[Quiet],
) -> Result<Vec<(f64, f64)>, String> {
    let every = 0..set.cables.len();
    let mut known: Vec<Option<(f64, f64)>> = vec![None; every.len()];
    let mut levels = vec![0.0; every.len()];
    let mut said = String::new();
    for level in FIND_LEVELS {
        // One that has been read back gets no louder while the others are looked for.
        for n in every.clone().filter(|n| known[*n].is_none()) {
            levels[n] = level;
        }
        let take = bench.play(&levels, (set.rate as usize / 4).max(FIND_TONE), End::Stop)?;
        let peaks: Vec<f64> = take.heard.iter().map(|v| Quiet::of(v).peak).collect();
        // One that is barely there gives a poor figure, and the next is larger.
        let there = |i: usize| peaks[i] > 5.0 * quiet[i].peak;
        for n in every.clone() {
            let input = set.input_of(n);
            match find(&take, input, n) {
                Ok(found) if there(input) && known[n].is_none() => {
                    let windows = Windows::of(&[found], take.stop_sent)?;
                    let steady = Steady::of(&take.heard[input], n, found, windows);
                    known[n] = Some((steady.level_v / (GAIN * level), found.sign));
                }
                Ok(_) => {}
                Err(e) => said = e,
            }
        }
        // A cable in the wrong place, before anything gets louder.
        for n in every.clone().filter(|n| known[*n].is_none()) {
            let elsewhere = (0..set.inputs.len())
                .filter(|i| *i != set.input_of(n) && there(*i))
                .find(|i| find(&take, *i, n).is_ok());
            if let Some(i) = elsewhere {
                return Err(format!(
                    "the signal of {} came back at {} and not at {}. Look at the cables: nothing \
                     louder was sent",
                    set.output_name(n),
                    set.input_name(i),
                    set.input_name(set.input_of(n))
                ));
            }
        }
        // What came back and is not the signal does not get louder.
        for i in 0..set.inputs.len() {
            let whose = every
                .clone()
                .find(|n| set.cables[*n].input == set.inputs[i]);
            if peaks[i] > (20.0 * quiet[i].peak).max(0.02)
                && whose.is_none_or(|n| known[n].is_none())
            {
                return Err(match (whose, every.len()) {
                    (_, 1) => said,
                    (Some(n), _) => {
                        let why = find(&take, i, n).err().unwrap_or_default();
                        format!(
                            "{}, wired to {}: {why}",
                            set.input_name(i),
                            set.output_name(n)
                        )
                    }
                    (None, _) => format!(
                        "{} read {:.3} V and has no output wired to it",
                        set.input_name(i),
                        peaks[i]
                    ),
                });
            }
        }
        if let Some(all) = known.iter().copied().collect() {
            return Ok(all);
        }
    }
    let lost: Vec<String> = every
        .filter(|n| known[*n].is_none())
        .map(|n| {
            let input = set.input_name(set.input_of(n));
            format!("from {} to {input}", set.output_name(n))
        })
        .collect();
    Err(format!(
        "the signal did not come back, up to {} of full scale. Look at the cable {}. Nothing \
         louder was sent. {said}",
        GAIN * FIND_LEVELS[FIND_LEVELS.len() - 1],
        lost.join(" and ")
    ))
}

fn describe(whose: &str, what: &str, ends: &[Ending], rate: f64, lines: &mut Vec<String>) {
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
            "{whose}{what}: the output was at zero {least:.2} to {most:.2} ms later. The largest change \
             between two samples as it ended was {step:.3} V."
        )
    } else {
        format!(
            "{whose}{what}: the output did not go to zero in {} of {}.",
            ends.len() - quiet.len(),
            ends.len()
        )
    });
}
