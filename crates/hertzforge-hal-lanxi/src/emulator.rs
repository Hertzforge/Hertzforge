//! A LAN-XI module on this machine: its commands over HTTP, its state machine, and one
//! stream for each enabled input, over real sockets on 127.0.0.1.
//!
//! It is written from the guide's pages and not from `hertzforge-lanxi-proto`, whose
//! decoder and commands it is there to test: a misreading shared by both would pass.
//! "Page" is the guide's printed page number.
//!
//! What the guide does not say, the emulator has to choose. Its choices are here, and
//! none of them is evidence of what a module does:
//!
//! - The signal ids are 100 plus the input number, so nothing can lean on an id being
//!   an input.
//! - A message's time stamp is the time of its first sample.
//! - The scale factor is for a sample normalized to full scale, as page 97 implies.
//! - Every input's stream begins at the same sample.
//! - A start before every stream is connected is refused with 403. The guide says only
//!   that the module indicates an error (page 17).
//! - It has no generator unless it is given one ([`GeneratorParams`]). Without one a
//!   generator command is counted and refused.
//!
//! What a generator does when its samples stop, and when it is stopped, is not in the guide
//! at all, so here it is whatever a test asks for. The guide's order (page 58) is held to
//! in one thing: no recording starts between a generator's setup and its start (page 67).
//! Its commands are taken in every other state, though the guide lists them for `Idle`,
//! because its own sequence sends them with the recorder open.
//!
//! Modules on one [`Wire`] can keep time together (pages 49 to 55). There the choices are:
//!
//! - A module locks a fixed time after its mode is set, each time it is set, and only
//!   while its domain has one master.
//! - A synchronize or a start on a module that is not the master waits for the master's,
//!   and answers 202 (page 92). Until then the module stays in the state it was in.
//! - A master's trigger reaches only the modules that wait for it at that moment, and a
//!   start reaches only those whose inputs are synchronized. One left out stays silent, and
//!   a module whose clock is lost is left out of the synchronize.
//! - A generator's start in a set is answered at once and plays nothing. It plays from the
//!   trigger that the apply command has the master send (page 67), and every output that
//!   waits for it begins on the same sample. The command is refused on any other module.
//! - After its inputs are set, a module of a set is still in `RecorderConfiguring`,
//!   because the two commands that follow are for that state (page 55).

use serde_json::{json, Value};
use std::collections::VecDeque;
use std::io::{self, ErrorKind, Read, Write};
use std::net::{Ipv4Addr, SocketAddrV4, TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicI64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, Weak};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

/// How often a stream looks for a client, a fault or samples that have come due.
const POLL: Duration = Duration::from_millis(1);
/// Samples of the output that are kept.
const PIN_KEPT: usize = 1 << 21;
/// Ticks in a second of the emulator's time stamps, 2^22.
const TICKS: u64 = 1 << 22;
/// The first sample's time: 2026-01-01.
const EPOCH_S: u64 = 1_767_225_600;

/// Volts at an input's connector: `(input, sample, sample rate)`, the first input 1 and
/// the first sample 0.
pub type Signal = Arc<dyn Fn(u32, u64, f64) -> f64 + Send + Sync>;

/// The network between emulated modules. Those given one wire can keep time together; a
/// module with the default has one to itself.
#[derive(Clone, Default)]
pub struct Wire {
    nodes: Arc<Mutex<Vec<Node>>>,
    said: Arc<Mutex<Vec<(SocketAddrV4, String)>>>,
    obeyed: Arc<Mutex<Vec<(SocketAddrV4, String)>>>,
    cables: Arc<Mutex<Vec<Cable>>>,
}

/// A cable from an output of one module on a wire to an input of any of them, as well as
/// what [`GeneratorParams::wired_to`] connects.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Cable {
    pub from: (SocketAddrV4, u32),
    pub to: (SocketAddrV4, u32),
    pub gain: f64,
    /// Samples later that the input has it. A part of a sample is taken from the two next
    /// to it. Two modules whose clocks are apart have a delay that is as much longer one
    /// way as it is shorter the other.
    pub delay: f64,
}

/// What a wire carries about one module. Locked after the module's own state, never
/// before.
struct Node {
    addr: SocketAddrV4,
    /// For the cables. Weak, as the module has the wire.
    module: Weak<Module>,
    ptp: Option<Ptp>,
    since: Instant,
    lost: bool,
    inputs: Inputs,
    /// It has a start, or for one of a set, waits for the master's.
    waiting: bool,
    started: Option<Instant>,
    /// Its generators have a start and wait for the trigger, and when that came.
    armed: bool,
    fired: Option<Instant>,
}

#[derive(Debug, Clone, PartialEq)]
struct Ptp {
    domain: u64,
    master: bool,
    switch: String,
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum Inputs {
    Unknown,
    SettledAt(Instant),
    /// Asked to synchronize, and waiting for the master.
    Asked,
    Synchronized,
}

impl Wire {
    fn lock(&self) -> MutexGuard<'_, Vec<Node>> {
        self.nodes.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Every command to every module on the wire so far, in the order they came.
    pub fn commands(&self) -> Vec<(SocketAddrV4, String)> {
        self.said.lock().unwrap_or_else(|e| e.into_inner()).clone()
    }

    /// Those of [`Self::commands`] that were not refused.
    pub fn obeyed(&self) -> Vec<(SocketAddrV4, String)> {
        let all = self.obeyed.lock().unwrap_or_else(|e| e.into_inner());
        all.clone()
    }

    /// Take every cable off, and put these on.
    pub fn connect(&self, cables: Vec<Cable>) {
        *self.cables.lock().unwrap_or_else(|e| e.into_inner()) = cables;
    }

    /// The cables to an input, each with the module it comes from.
    fn cables_to(&self, to: (SocketAddrV4, u32)) -> Vec<(Cable, Arc<Module>)> {
        let all = self.cables.lock().unwrap_or_else(|e| e.into_inner());
        let here: Vec<Cable> = all.iter().filter(|c| c.to == to).copied().collect();
        drop(all);
        let from = |c: Cable| Some((c, self.with(c.from.0, |n| n.module.upgrade())??));
        here.into_iter().filter_map(from).collect()
    }

    fn with<T>(&self, addr: SocketAddrV4, f: impl FnOnce(&mut Node) -> T) -> Option<T> {
        self.lock().iter_mut().find(|n| n.addr == addr).map(f)
    }

    fn ptp_status(&self, addr: SocketAddrV4, lock_after: Duration) -> &'static str {
        let nodes = self.lock();
        let Some((node, ptp)) = nodes
            .iter()
            .find(|n| n.addr == addr)
            .and_then(|n| Some((n, n.ptp.as_ref()?)))
        else {
            return "Unknown";
        };
        let masters = nodes
            .iter()
            .filter_map(|n| n.ptp.as_ref())
            .filter(|p| p.domain == ptp.domain && p.master)
            .count();
        if node.lost {
            "Unlock"
        } else if masters != 1 || node.since.elapsed() < lock_after {
            "Settling"
        } else {
            "Locked"
        }
    }

    fn input_status(&self, addr: SocketAddrV4) -> &'static str {
        match self.with(addr, |n| n.inputs) {
            Some(Inputs::SettledAt(t)) if Instant::now() < t => "Settling",
            Some(Inputs::SettledAt(_) | Inputs::Asked) => "Settled",
            Some(Inputs::Synchronized) => "Synchronized",
            _ => "Unknown",
        }
    }

    /// Act on this module, and if it is a master, on every module of its domain.
    fn trigger(&self, addr: SocketAddrV4, act: impl Fn(&mut Node)) {
        let mut nodes = self.lock();
        let of = |n: &Node| n.ptp.as_ref().filter(|p| p.master).map(|p| p.domain);
        let Some(domain) = nodes.iter().find(|n| n.addr == addr).map(of) else {
            return;
        };
        for n in nodes.iter_mut() {
            let same = domain.is_some() && n.ptp.as_ref().map(|p| p.domain) == domain;
            if n.addr == addr || same {
                act(n);
            }
        }
    }

    fn is_slave(&self, addr: SocketAddrV4) -> bool {
        self.with(addr, |n| n.ptp.as_ref().is_some_and(|p| !p.master))
            .unwrap_or(false)
    }
}

/// What an output plays once it has no sample to play.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Dry {
    Zero,
    /// The last sample, for as long as it is on.
    Hold,
    /// The last this many samples, over and over.
    Repeat(usize),
}

/// The module's generators, all alike, each wired to an input. They take samples at the
/// rate the inputs are read at and no other.
#[derive(Debug, Clone, PartialEq)]
pub struct GeneratorParams {
    /// The volts at a gain of 1 and digital full scale.
    pub full_scale_v: f64,
    /// Input samples from the start command to the first sample out.
    pub delay: u64,
    /// How many more there are for each output than for the one before it.
    pub apart: u64,
    /// Samples it holds. The socket is not read past it.
    pub holds: usize,
    pub dry: Dry,
    /// Samples still played after a stop command, and then those it takes to reach zero.
    pub stop_after: u64,
    pub ramp: u64,
    /// The input output 1 is wired to, output 2 being on the one after it and so on. `None`
    /// is a cable left off.
    pub wired_to: Option<u32>,
    /// What every other output of the module adds to that input, as a fraction of its own.
    pub cross: f64,
    /// A resonance between the output and that input: its frequency in Hz and its damping
    /// as a fraction of critical. `None` is a plain wire.
    pub resonance: Option<(f64, f64)>,
    /// The output's clock against the input's, in parts per million.
    pub clock_ppm: f64,
}

impl Default for GeneratorParams {
    fn default() -> Self {
        GeneratorParams {
            full_scale_v: 10.0,
            delay: 40,
            apart: 0,
            holds: 32_768,
            dry: Dry::Zero,
            stop_after: 0,
            ramp: 0,
            wired_to: Some(1),
            cross: 0.0,
            resonance: None,
            clock_ppm: 0.0,
        }
    }
}

/// A generator that has been set up.
struct Playing {
    /// 1 is the first.
    number: u32,
    gain: f64,
    rate: u32,
    port: u16,
    queue: VecDeque<f64>,
    /// What it played last, the newest last, for [`Dry`].
    played: VecDeque<f64>,
    taken: u64,
    /// When input sample 0 was. The output goes on by it after the recording has ended.
    begun: Option<Instant>,
    /// The input sample of its first one, and of the stop command.
    from: Option<u64>,
    stopped: Option<u64>,
    /// What came out, in volts, from input sample `pin_from` on.
    pin: VecDeque<f32>,
    pin_from: u64,
    /// The same at the input it is wired to, and the last two of them.
    heard: VecDeque<f64>,
    last: [f64; 2],
    cut: bool,
    end: Arc<AtomicBool>,
}

impl Drop for Playing {
    fn drop(&mut self) {
        self.end.store(true, Ordering::Relaxed);
    }
}

impl Playing {
    /// The input sample that is due now.
    fn now(&self) -> u64 {
        self.due_at(Instant::now())
    }

    fn due_at(&self, t: Instant) -> u64 {
        let since = |b: Instant| t.saturating_duration_since(b).as_secs_f64();
        self.begun
            .map_or(0, |b| (since(b) * f64::from(self.rate)) as u64)
    }

    /// It was started at `t`, with the recording's sample 0 at `recording`. A stop it was
    /// given before counts for nothing: the guide does not say what a module does with a
    /// start after a stop, and this is the worse of the two.
    fn begin(&mut self, recording: Option<Instant>, t: Instant, g: Option<&GeneratorParams>) {
        let delay = g.map_or(0, |g| g.delay + g.apart * u64::from(self.number - 1));
        self.stopped = None;
        self.begun = Some(recording.unwrap_or(t));
        self.pin_from = self.due_at(t);
        self.from = Some(self.pin_from + delay);
    }

    /// Play up to input sample `k`.
    fn play_to(&mut self, p: &GeneratorParams, k: u64) {
        if self.from.is_none() {
            return;
        }
        for k in self.pin_from + self.pin.len() as u64..=k {
            let volts = self.at(p, k) as f32;
            self.pin.push_back(volts);
            let heard = match p.resonance {
                None => f64::from(volts),
                Some((hz, damping)) => {
                    let w = std::f64::consts::TAU * hz / f64::from(self.rate);
                    let r = (-damping * w).exp();
                    let a = 2.0 * r * (w * (1.0 - damping * damping).sqrt()).cos();
                    let gain = 1.0 - a + r * r;
                    gain * f64::from(volts) + a * self.last[0] - r * r * self.last[1]
                }
            };
            self.last = [heard, self.last[0]];
            self.heard.push_back(heard);
            if self.pin.len() > PIN_KEPT {
                self.pin.pop_front();
                self.heard.pop_front();
                self.pin_from += 1;
            }
        }
    }

    /// What the input hears at sample `k`, once it has been played.
    fn heard(&self, k: u64) -> f64 {
        let at = k.checked_sub(self.pin_from);
        at.and_then(|at| self.heard.get(at as usize))
            .copied()
            .unwrap_or(0.0)
    }

    /// The volts at input sample `k`. Asked once for each, in order.
    fn at(&mut self, p: &GeneratorParams, k: u64) -> f64 {
        let Some(from) = self.from.filter(|f| k >= *f) else {
            return 0.0;
        };
        let fade = match self.stopped {
            None => 1.0,
            Some(s) if k < s + p.stop_after => 1.0,
            Some(s) if k < s + p.stop_after + p.ramp => {
                1.0 - (k - s - p.stop_after) as f64 / p.ramp as f64
            }
            Some(_) => return 0.0,
        };
        // Its own clock says how many it has played by now.
        let due = ((k - from + 1) as f64 * (1.0 + p.clock_ppm * 1e-6)) as u64;
        while self.taken < due {
            self.taken += 1;
            let next = self.queue.pop_front().unwrap_or(match p.dry {
                Dry::Zero => 0.0,
                Dry::Hold => self.played.back().copied().unwrap_or(0.0),
                Dry::Repeat(n) => {
                    let at = self.played.len().checked_sub(n);
                    at.map_or(0.0, |at| self.played[at])
                }
            });
            self.played.push_back(next);
            if self.played.len() > 4096 {
                self.played.pop_front();
            }
        }
        self.played.back().copied().unwrap_or(0.0) * self.gain * p.full_scale_v * fade
    }
}

/// What the emulated module is.
#[derive(Clone)]
pub struct EmulatorParams {
    pub type_number: String,
    pub firmware: String,
    pub inputs: u32,
    /// What `module/info` says. They are emulated only with `generator`.
    pub outputs: u32,
    pub generator: Option<GeneratorParams>,
    pub sample_rates: Vec<u32>,
    pub ranges: Vec<String>,
    pub filters: Vec<String>,
    /// Samples in each SignalData message.
    pub message_samples: usize,
    /// How far a client may fall behind before samples are lost, in seconds.
    pub buffer_s: f64,
    pub signal: Signal,
    pub wire: Wire,
    /// How long after its sync mode is set the module is locked.
    pub lock_after: Duration,
    /// How long the inputs of a set take to settle.
    pub settle_after: Duration,
}

impl Default for EmulatorParams {
    fn default() -> Self {
        let own = |v: &[&str]| v.iter().map(|s| s.to_string()).collect();
        EmulatorParams {
            // Not a type a module can have.
            type_number: "EMULATED".into(),
            firmware: "emulated".into(),
            inputs: 4,
            outputs: 0,
            generator: None,
            sample_rates: (7..=17).rev().map(|k| 1 << k).collect(),
            ranges: own(&["0.316 Vpeak", "1 Vpeak", "10 Vpeak", "31.6 Vpeak"]),
            filters: own(&["DC", "0.7 Hz", "7.0 Hz", "22.4 Hz"]),
            message_samples: 256,
            buffer_s: 1.0,
            signal: Arc::new(|_, _, _| 0.0),
            wire: Wire::default(),
            lock_after: Duration::from_millis(100),
            settle_after: Duration::from_millis(50),
        }
    }
}

/// Something that goes wrong. A stream's fault acts on the input it names, once.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Fault {
    /// Close the input's stream.
    DropStream(u32),
    /// Send nothing more on the input's stream, and leave it open.
    StallStream(u32),
    /// Lose 100 samples and say so with an overrun flag.
    Overrun(u32),
    /// Lose 100 samples and say nothing.
    Gap(u32),
    /// Say this of the input's quality.
    Quality(u32, i16),
    /// Send bytes that are not a message.
    Garbage(u32),
    /// Describe the input again, with its scale factor doubled.
    Rescale(u32),
    /// From the next start, begin the input's stream this many samples in.
    StartLate(u32, u64),
    /// Wait this long before each answer from now on.
    SlowAnswers(Duration),
    /// Answer each command from now on with 202, and be in its new state only this long
    /// after (page 92).
    AcceptOnly(Duration),
    /// Refuse the next command with this path under `/rest/rec/`, with 403.
    Refuse(&'static str),
    /// Carry out the next start of a generator only this long after it came, and every other
    /// command meanwhile.
    LateStart(Duration),
    /// The module's clock is no longer in step with the master's, and it says so.
    LoseLock,
    /// Its time stamps are this many ticks off, 2^22 to the second, and it says nothing.
    ClockOff(i64),
    /// Close the connection this output takes its samples on.
    DropGenerator(u32),
}

impl Fault {
    fn input(self) -> Option<u32> {
        match self {
            Fault::DropStream(i)
            | Fault::StallStream(i)
            | Fault::Overrun(i)
            | Fault::Gap(i)
            | Fault::Quality(i, _)
            | Fault::Garbage(i)
            | Fault::Rescale(i) => Some(i),
            Fault::StartLate(..)
            | Fault::SlowAnswers(_)
            | Fault::AcceptOnly(_)
            | Fault::Refuse(_)
            | Fault::LateStart(_)
            | Fault::LoseLock
            | Fault::ClockOff(_)
            | Fault::DropGenerator(_) => None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum State {
    Idle,
    RecorderOpened,
    RecorderConfiguring,
    RecorderStreaming,
    RecorderRecording,
}

struct Inner {
    state: State,
    update_tag: u64,
    setup: Option<Value>,
    streams: Vec<Stream>,
    /// Goes up at each start, so a stream knows a new recording from the last one.
    recording: u64,
    /// The recorder was opened as one of a set.
    in_set: bool,
    slow: Duration,
    accept_only: Duration,
    refuse: Option<&'static str>,
    late_start: Option<Duration>,
    /// The state still reported, and until when, after an accepted command.
    busy: Option<(State, Instant)>,
    late: Option<(u32, u64)>,
    playing: Vec<Playing>,
    commands: Vec<String>,
    refused_clients: usize,
    overruns: usize,
}

struct Stream {
    port: u16,
    connected: Arc<AtomicBool>,
    end: Arc<AtomicBool>,
    faults: Arc<Mutex<VecDeque<Fault>>>,
    input: u32,
    thread: Option<JoinHandle<()>>,
}

impl Drop for Stream {
    fn drop(&mut self) {
        self.end.store(true, Ordering::Relaxed);
    }
}

struct Module {
    params: EmulatorParams,
    addr: SocketAddrV4,
    clock_off: AtomicI64,
    inner: Mutex<Inner>,
    end: AtomicBool,
}

/// A running emulated module. It ends when this is dropped.
pub struct Emulator {
    module: Arc<Module>,
    addr: SocketAddrV4,
    server: Option<JoinHandle<()>>,
}

impl Emulator {
    pub fn start(params: EmulatorParams) -> io::Result<Emulator> {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
        let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, listener.local_addr()?.port());
        let module = Arc::new(Module {
            params,
            addr,
            clock_off: AtomicI64::new(0),
            inner: Mutex::new(Inner {
                state: State::Idle,
                update_tag: 1,
                setup: None,
                streams: Vec::new(),
                recording: 0,
                in_set: false,
                slow: Duration::ZERO,
                accept_only: Duration::ZERO,
                refuse: None,
                late_start: None,
                busy: None,
                late: None,
                playing: Vec::new(),
                commands: Vec::new(),
                refused_clients: 0,
                overruns: 0,
            }),
            end: AtomicBool::new(false),
        });
        module.params.wire.lock().push(Node {
            addr,
            module: Arc::downgrade(&module),
            ptp: None,
            since: Instant::now(),
            lost: false,
            inputs: Inputs::Unknown,
            waiting: false,
            started: None,
            armed: false,
            fired: None,
        });
        let m = Arc::clone(&module);
        let server = thread::Builder::new()
            .name("lanxi-emulator".into())
            .spawn(move || serve(&m, &listener))?;
        Ok(Emulator {
            module,
            addr,
            server: Some(server),
        })
    }

    /// Where the module's commands go.
    pub fn addr(&self) -> SocketAddrV4 {
        self.addr
    }

    pub fn inject(&self, fault: Fault) {
        let mut i = self.module.lock();
        match fault {
            Fault::SlowAnswers(d) => i.slow = d,
            Fault::AcceptOnly(d) => i.accept_only = d,
            Fault::Refuse(command) => i.refuse = Some(command),
            Fault::LateStart(d) => i.late_start = Some(d),
            Fault::StartLate(input, by) => i.late = Some((input, by)),
            Fault::LoseLock => {
                let _ = self.module.wire(|n| n.lost = true);
            }
            Fault::DropGenerator(number) => {
                if let Some(p) = i.playing.iter_mut().find(|p| p.number == number) {
                    p.cut = true;
                }
            }
            Fault::ClockOff(ticks) => self.module.clock_off.store(ticks, Ordering::Relaxed),
            _ => {
                for s in i.streams.iter().filter(|s| Some(s.input) == fault.input()) {
                    s.faults
                        .lock()
                        .unwrap_or_else(|e| e.into_inner())
                        .push_back(fault);
                }
            }
        }
    }

    /// Every command so far, such as `PUT /rest/rec/open`.
    pub fn commands(&self) -> Vec<String> {
        self.module.lock().commands.clone()
    }

    /// Those of [`Self::commands`] that were not refused. A start is refused, and sent again,
    /// for as long as the module has not read its samples, so how often it is sent depends
    /// on how busy the computer is, and how often it is obeyed does not.
    pub fn obeyed(&self) -> Vec<String> {
        let mut all = self.module.params.wire.obeyed();
        all.retain(|(addr, _)| *addr == self.addr);
        all.into_iter().map(|(_, command)| command).collect()
    }

    /// The name of the state the module is in.
    pub fn state(&self) -> String {
        format!("{:?}", self.module.lock().state)
    }

    /// The setup in force.
    pub fn setup(&self) -> Option<Value> {
        self.module.lock().setup.clone()
    }

    /// Clients turned away because an input's stream already had one (page 14).
    pub fn refused_clients(&self) -> usize {
        self.module.lock().refused_clients
    }

    /// [`Self::output_of`] the first output.
    pub fn output(&self) -> Vec<f32> {
        self.output_of(1)
    }

    /// The input sample at which an output was started.
    pub fn output_from(&self, number: u32) -> Option<u64> {
        let mut i = self.module.lock();
        self.module.begin_fired(&mut i);
        i.playing.iter().find(|p| p.number == number)?.from
    }

    /// What has come out of an output since it was last started, in volts, a sample for
    /// each of the input's. It is there after the recording and the connections have ended.
    pub fn output_of(&self, number: u32) -> Vec<f32> {
        let mut i = self.module.lock();
        self.module.begin_fired(&mut i);
        let Some((p, g)) = i
            .playing
            .iter_mut()
            .find(|p| p.number == number)
            .zip(self.module.params.generator.as_ref())
        else {
            return Vec::new();
        };
        p.play_to(g, p.now());
        p.pin.iter().copied().collect()
    }

    /// Times a client fell so far behind that samples were lost.
    pub fn overruns(&self) -> usize {
        self.module.lock().overruns
    }
}

impl Drop for Emulator {
    fn drop(&mut self) {
        self.module.end.store(true, Ordering::Relaxed);
        // The server waits in accept; a connection wakes it.
        let _ = TcpStream::connect(self.addr);
        if let Some(t) = self.server.take() {
            let _ = t.join();
        }
        self.module.end_streams();
        let addr = self.addr;
        self.module.params.wire.lock().retain(|n| n.addr != addr);
    }
}

impl Module {
    fn wire<T>(&self, f: impl FnOnce(&mut Node) -> T) -> Option<T> {
        self.params.wire.with(self.addr, f)
    }

    /// Begin the generators that waited for a trigger, once it has come. Asked before
    /// anything is played, so the time it is asked does not matter.
    fn begin_fired(&self, i: &mut Inner) {
        let Some((Some(t), recording)) = self.wire(|n| (n.fired.take(), n.started)) else {
            return;
        };
        for p in i.playing.iter_mut().filter(|p| p.from.is_none()) {
            p.begin(recording, t, self.params.generator.as_ref());
        }
    }

    fn lock(&self) -> MutexGuard<'_, Inner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn end_streams(&self) {
        // Joined without the lock, which a stream takes when it turns a client away.
        let mut streams = std::mem::take(&mut self.lock().streams);
        for s in &streams {
            s.end.store(true, Ordering::Relaxed);
        }
        for t in streams.iter_mut().filter_map(|s| s.thread.take()) {
            let _ = t.join();
        }
    }
}

// ---------------------------------------------------------------- commands

fn serve(module: &Arc<Module>, listener: &TcpListener) {
    for socket in listener.incoming() {
        if module.end.load(Ordering::Relaxed) {
            return;
        }
        let Ok(mut socket) = socket else { continue };
        let _ = socket.set_read_timeout(Some(Duration::from_secs(2)));
        let Ok((method, path, body)) = read_request(&mut socket) else {
            continue;
        };
        let late = path.ends_with("generator/start");
        let late = late.then(|| module.lock().late_start.take()).flatten();
        let Some(late) = late else {
            carry_out(module, &mut socket, &method, &path, &body);
            continue;
        };
        let module = Arc::clone(module);
        thread::spawn(move || {
            thread::sleep(late);
            carry_out(&module, &mut socket, &method, &path, &body);
        });
    }
}

fn carry_out(module: &Arc<Module>, socket: &mut TcpStream, method: &str, path: &str, body: &[u8]) {
    let (status, body) = answer(module, method, path, body);
    // Before the answer goes out, so the next command comes after it.
    if status.starts_with('2') {
        let obeyed = &module.params.wire.obeyed;
        let mut obeyed = obeyed.lock().unwrap_or_else(|e| e.into_inner());
        obeyed.push((module.addr, format!("{method} {path}")));
    }
    let slow = module.lock().slow;
    thread::sleep(slow);
    let _ = write!(
        socket,
        "HTTP/1.0 {status}\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    );
}

fn read_request(socket: &mut TcpStream) -> io::Result<(String, String, Vec<u8>)> {
    let mut got = Vec::new();
    let mut piece = [0; 4096];
    loop {
        if let Some(at) = got.windows(4).position(|w| w == b"\r\n\r\n") {
            let head = String::from_utf8_lossy(&got[..at]).into_owned();
            let length = head
                .lines()
                .filter_map(|l| l.split_once(':'))
                .find(|(name, _)| name.eq_ignore_ascii_case("content-length"))
                .and_then(|(_, v)| v.trim().parse::<usize>().ok())
                .unwrap_or(0);
            if got.len() >= at + 4 + length {
                let mut line = head.lines().next().unwrap_or("").split(' ');
                let method = line.next().unwrap_or("").to_string();
                // The commands are case-insensitive (page 15).
                let path = line.next().unwrap_or("").to_ascii_lowercase();
                return Ok((method, path, got[at + 4..at + 4 + length].to_vec()));
            }
        }
        match socket.read(&mut piece)? {
            0 => return Err(ErrorKind::UnexpectedEof.into()),
            n => got.extend_from_slice(&piece[..n]),
        }
    }
}

type Answer = (&'static str, String);

fn ok(body: String) -> Answer {
    ("200 OK", body)
}

fn answer(module: &Arc<Module>, method: &str, path: &str, body: &[u8]) -> Answer {
    use State::*;
    if (method, path) == ("POST", "/rest/rec/measurements") {
        // A client's connect returns before the stream's own thread has taken the
        // connection, so give that a moment before calling it missing.
        let all = || {
            let i = module.lock();
            i.streams
                .iter()
                .all(|s| s.connected.load(Ordering::Relaxed))
        };
        let until = Instant::now() + Duration::from_millis(100);
        while !all() && Instant::now() < until {
            thread::sleep(POLL);
        }
    }
    let mut i = module.lock();
    i.busy = i.busy.filter(|(_, until)| Instant::now() < *until);
    let wire = &module.params.wire;
    // A start that waits for the master's has not happened yet.
    let real = match i.state {
        RecorderRecording if module.wire(|n| n.started.is_none()) == Some(true) => {
            RecorderStreaming
        }
        s => s,
    };
    let shown = i.busy.map_or(real, |(s, _)| s);
    i.commands.push(format!("{method} {path}"));
    wire.said
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .push((module.addr, format!("{method} {path}")));
    let command = path.strip_prefix("/rest/rec/").unwrap_or("");
    if method != "GET" && i.refuse == Some(command) {
        i.refuse = None;
        return ("403 Forbidden", "refused by the test".into());
    }
    // The states each command is for and the one it leads to (pages 17 to 49).
    let step: (&[State], State) = match (method, command) {
        ("GET", "module/info") => return ok(info(&module.params, shown).to_string()),
        ("GET", "onchange") => {
            let recording = shown == RecorderRecording;
            let status = json!({
                "moduleState": format!("{shown:?}"),
                "lastUpdateTag": i.update_tag,
                "canStartStreaming": shown == RecorderStreaming,
                "inputStatus": match wire.input_status(module.addr) {
                    "Unknown" if recording => "Settled",
                    s => s,
                },
                "ptpStatus": wire.ptp_status(module.addr, module.params.lock_after),
            });
            return ok(status.to_string());
        }
        ("GET", "channels/input/default") => return ok(default_setup(&module.params).to_string()),
        ("GET", "syncmode") => return ok(sync_mode(module).to_string()),
        ("PUT", "syncmode") => (&[Idle], Idle),
        ("PUT", "synchronize") => (&[RecorderConfiguring], RecorderConfiguring),
        ("PUT", "startstreaming") => (&[RecorderConfiguring], RecorderStreaming),
        ("GET", "channels/input") => (&[RecorderStreaming], RecorderStreaming),
        ("GET", "destination/sockets") => (&[RecorderStreaming, RecorderRecording], i.state),
        ("PUT", "open") => (&[Idle], RecorderOpened),
        ("PUT", "close") => (&[RecorderOpened], Idle),
        ("PUT", "create") => (&[RecorderOpened], RecorderConfiguring),
        ("PUT", "cancel") => (&[RecorderConfiguring], RecorderOpened),
        ("PUT", "channels/input") if i.in_set => (&[RecorderConfiguring], RecorderConfiguring),
        ("PUT", "channels/input") => (&[RecorderConfiguring], RecorderStreaming),
        ("PUT", "finish") => (&[RecorderStreaming], RecorderOpened),
        ("POST", "measurements") => (&[RecorderStreaming], RecorderRecording),
        ("PUT", "measurements/stop") => (&[RecorderRecording], RecorderStreaming),
        (_, c) if c.starts_with("generator/") || c == "apply" => {
            return match module.params.generator.is_some() {
                true => generator(module, &mut i, method, c, body),
                false => ("400 Bad Request", "no generator on this module".into()),
            }
        }
        (
            _,
            "open" | "close" | "create" | "cancel" | "finish" | "channels/input" | "measurements"
            | "measurements/stop" | "syncmode" | "synchronize" | "startstreaming",
        ) => return ("405 Method Not Allowed", String::new()),
        _ => return ("404 Not Found", String::new()),
    };
    let (from, to) = step;
    if !from.contains(&shown) {
        let text = format!("{method} {command} is not allowed in state {shown:?}");
        return ("403 Forbidden", text);
    }
    let reply = match (method, command) {
        ("GET", "channels/input") => i.setup.clone().unwrap_or(Value::Null).to_string(),
        ("GET", "destination/sockets") => {
            let ports: Vec<u16> = i.streams.iter().map(|s| s.port).collect();
            json!({ "tcpPorts": ports }).to_string()
        }
        ("PUT", "open") => {
            let asked: Value = serde_json::from_slice(body).unwrap_or(Value::Null);
            // On its own unless told otherwise (page 21).
            i.in_set = asked["singleModule"] == json!(false);
            String::new()
        }
        ("PUT", "syncmode") => match read_sync_mode(body) {
            Ok(ptp) => {
                module.wire(|n| {
                    n.ptp = ptp;
                    n.since = Instant::now();
                    n.lost = false;
                });
                String::new()
            }
            Err(why) => return ("400 Bad Request", why),
        },
        ("PUT", "synchronize") => {
            if wire.input_status(module.addr) != "Settled" {
                return ("403 Forbidden", "the inputs have not settled".into());
            }
            module.wire(|n| n.inputs = Inputs::Asked);
            if wire.is_slave(module.addr) {
                return ("202 Accepted", String::new());
            }
            wire.trigger(module.addr, |n| {
                if n.inputs == Inputs::Asked && !n.lost {
                    n.inputs = Inputs::Synchronized;
                }
            });
            String::new()
        }
        ("PUT", "startstreaming") => {
            if i.setup.is_none() {
                return ("403 Forbidden", "the inputs are not set".into());
            }
            String::new()
        }
        ("PUT", "channels/input") => match set_inputs(module, body) {
            Ok((setup, streams)) => {
                if i.in_set {
                    let at = Instant::now() + module.params.settle_after;
                    module.wire(|n| n.inputs = Inputs::SettledAt(at));
                }
                i.setup = Some(setup);
                i.streams = streams;
                String::new()
            }
            Err(why) => return ("400 Bad Request", why),
        },
        ("POST", "measurements") => {
            module.begin_fired(&mut i);
            if i.playing.iter().any(|p| p.from.is_none()) {
                let text = "a generator is set up and not started";
                return ("403 Forbidden", text.into());
            }
            if let Some(s) = i
                .streams
                .iter()
                .find(|s| !s.connected.load(Ordering::Relaxed))
            {
                let text = format!("the stream of input {} is not connected", s.input);
                return ("403 Forbidden", text);
            }
            i.recording += 1;
            module.wire(|n| n.waiting = true);
            if i.in_set && wire.is_slave(module.addr) {
                i.state = RecorderRecording;
                return ("202 Accepted", String::new());
            }
            let now = Instant::now();
            let set = i.in_set;
            wire.trigger(module.addr, |n| {
                if n.waiting && (!set || n.inputs == Inputs::Synchronized) {
                    n.started = Some(now);
                    n.waiting = false;
                }
            });
            String::new()
        }
        ("PUT", "measurements/stop") => {
            module.wire(|n| n.started = None);
            String::new()
        }
        ("PUT", "finish" | "cancel") => {
            i.setup = None;
            module.wire(|n| {
                n.inputs = Inputs::Unknown;
                n.waiting = false;
            });
            let done = moved(&mut i, to);
            drop(i);
            module.end_streams();
            return done;
        }
        _ => String::new(),
    };
    if method == "GET" {
        return ok(reply);
    }
    moved(&mut i, to)
}

/// Go to a new state, at once or as [`Fault::AcceptOnly`] says.
fn moved(i: &mut Inner, to: State) -> Answer {
    let from = std::mem::replace(&mut i.state, to);
    i.update_tag += 1;
    if i.accept_only.is_zero() {
        return ok(String::new());
    }
    i.busy = Some((from, Instant::now() + i.accept_only));
    ("202 Accepted", String::new())
}

/// Pages 59 to 68.
fn generator(
    module: &Arc<Module>,
    i: &mut Inner,
    method: &str,
    command: &str,
    body: &[u8],
) -> Answer {
    let bad = |why: &str| ("400 Bad Request", why.to_string());
    let body: Value = serde_json::from_slice(body).unwrap_or(Value::Null);
    if (method, command) == ("PUT", "apply") {
        // For the trigger master, which the PTP master always is (pages 49 and 67).
        let wire = &module.params.wire;
        if !i.in_set || wire.is_slave(module.addr) {
            return (
                "403 Forbidden",
                "it is not the trigger master of a set".into(),
            );
        }
        let now = Instant::now();
        wire.trigger(module.addr, |n| {
            if std::mem::take(&mut n.armed) {
                n.fired = Some(now);
            }
        });
        return ok(String::new());
    }
    let asked = body["outputs"].as_array().cloned().unwrap_or_default();
    let numbers: Vec<u32> = asked
        .iter()
        .filter_map(|o| u32::try_from(o["number"].as_u64()?).ok())
        .filter(|n| (1..=module.params.outputs).contains(n))
        .collect();
    if method == "PUT" && (numbers.is_empty() || numbers.len() != asked.len()) {
        return bad("an output this module does not have");
    }
    match (method, command) {
        ("PUT", "generator/prepare") => {
            i.playing.retain(|p| !numbers.contains(&p.number));
            ok(String::new())
        }
        ("PUT", "generator/output") => {
            let mut answers = Vec::new();
            for (o, number) in asked.iter().zip(numbers) {
                let stream = &o["inputs"][0];
                let (Some(gain), "stream", Some(code @ 0..=3)) = (
                    o["gain"].as_f64().filter(|g| (0.0..1.0).contains(g)),
                    stream["signalType"].as_str().unwrap_or(""),
                    stream["samplingRate"].as_u64(),
                ) else {
                    return bad("only a stream is emulated");
                };
                let end = Arc::new(AtomicBool::new(false));
                let port = match take_samples(module, &end) {
                    Ok(port) => port,
                    Err(e) => return ("500 Internal Server Error", e.to_string()),
                };
                i.playing.retain(|p| p.number != number);
                i.playing.push(Playing {
                    number,
                    gain,
                    rate: 131_072 >> code,
                    port,
                    queue: VecDeque::new(),
                    played: VecDeque::new(),
                    taken: 0,
                    begun: None,
                    from: None,
                    stopped: None,
                    pin: VecDeque::new(),
                    pin_from: 0,
                    heard: VecDeque::new(),
                    last: [0.0; 2],
                    cut: false,
                    end,
                });
                answers.push(json!({"number": number, "gain": gain, "inputs": [
                    {"number": 1, "signalType": "stream", "source": "socket", "port": port,
                     "samplingRate": code, "errorcode": 0}]}));
            }
            ok(json!({ "outputs": answers }).to_string())
        }
        ("PUT", "generator/start") => {
            let mine = |p: &&mut Playing| numbers.contains(&p.number);
            if i.playing.iter_mut().filter(mine).count() != numbers.len() {
                return ("403 Forbidden", "the generator is not set up".into());
            }
            if let Some(p) = i
                .playing
                .iter_mut()
                .filter(mine)
                .find(|p| p.queue.len() < 18_000)
            {
                let text = format!("generator {} has {} samples", p.number, p.queue.len());
                return ("403 Forbidden", text);
            }
            if i.in_set {
                module.wire(|n| n.armed = true);
                return ok(String::new());
            }
            let (now, recording) = (Instant::now(), module.wire(|n| n.started).flatten());
            for p in i.playing.iter_mut().filter(mine) {
                p.begin(recording, now, module.params.generator.as_ref());
            }
            ok(String::new())
        }
        ("PUT", "generator/stop") => {
            module.begin_fired(i);
            module.wire(|n| n.armed = false);
            for p in i.playing.iter_mut().filter(|p| numbers.contains(&p.number)) {
                p.stopped = p.stopped.or(Some(p.now()));
            }
            ok(String::new())
        }
        _ => ("405 Method Not Allowed", String::new()),
    }
}

/// Take one client's samples for the generator that is set up, until `end`.
fn take_samples(module: &Arc<Module>, end: &Arc<AtomicBool>) -> io::Result<u16> {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
    listener.set_nonblocking(true)?;
    let port = listener.local_addr()?.port();
    let (module, end) = (Arc::clone(module), Arc::clone(end));
    let holds = module.params.generator.as_ref().map_or(0, |g| g.holds);
    thread::Builder::new()
        .name("lanxi-emulator-generator".into())
        .spawn(move || {
            let cut = |m: &Module| {
                let i = m.lock();
                i.playing.iter().any(|p| p.port == port && p.cut)
            };
            let over = || end.load(Ordering::Relaxed) || module.end.load(Ordering::Relaxed);
            let mut client: Option<TcpStream> = None;
            let mut got = Vec::new();
            let mut piece = [0; 4096];
            while !over() {
                if client.is_none() && !cut(&module) {
                    client = listener.accept().ok().map(|(s, _)| s);
                    if let Some(s) = &client {
                        let _ = s.set_nonblocking(true);
                    }
                }
                let full = {
                    let mut i = module.lock();
                    module.begin_fired(&mut i);
                    let mine = i.playing.iter_mut().find(|p| p.port == port);
                    let params = module.params.generator.as_ref();
                    mine.zip(params).is_none_or(|(p, g)| {
                        p.play_to(g, p.now());
                        if p.cut {
                            client = None;
                        }
                        p.cut || p.queue.len() + piece.len() / 4 > holds
                    })
                };
                let read = match client.as_mut() {
                    Some(s) if !full => s.read(&mut piece).unwrap_or(0),
                    _ => 0,
                };
                if read == 0 {
                    thread::sleep(POLL);
                    continue;
                }
                got.extend_from_slice(&piece[..read]);
                let whole = got.len() / 4 * 4;
                let mut i = module.lock();
                if let Some(p) = i.playing.iter_mut().find(|p| p.port == port) {
                    // The upper 24 bits of each word (page 62).
                    p.queue
                        .extend(got.drain(..whole).as_slice().chunks(4).map(|w| {
                            let count = i32::from_le_bytes([w[0], w[1], w[2], w[3]]) >> 8;
                            f64::from(count) / 8_388_608.0
                        }));
                }
            }
        })?;
    Ok(port)
}

/// Page 53, as the command is written. The guide shows no answer of its own.
fn sync_mode(module: &Module) -> Value {
    let how = match module.wire(|n| n.ptp.clone()).flatten() {
        None => json!({"mode": "stand-alone"}),
        Some(p) => json!({
            "mode": "ptp", "domain": p.domain, "triggerDomain": p.domain,
            "preferredMaster": p.master, "triggerMaster": p.master, "usegps": false,
            "switchmethod": p.switch, "UtcTaiOffset": 37,
        }),
    };
    json!({ "synchronization": how })
}

/// Pages 53 to 55.
fn read_sync_mode(body: &[u8]) -> Result<Option<Ptp>, String> {
    let body: Value = serde_json::from_slice(body).map_err(|e| format!("bad JSON: {e}"))?;
    let s = &body["synchronization"];
    match s["mode"].as_str() {
        Some("stand-alone") => return Ok(None),
        Some("ptp") => {}
        _ => return Err("mode".into()),
    }
    s["usegps"].as_bool().ok_or("usegps")?;
    let switch = s["switchmethod"].as_str().unwrap_or("ptp");
    if !["ptp", "nonptp"].contains(&switch) {
        return Err("switchmethod".into());
    }
    Ok(Some(Ptp {
        domain: s["domain"].as_u64().filter(|d| *d <= 127).ok_or("domain")?,
        master: s["preferredMaster"].as_bool().ok_or("preferredMaster")?,
        switch: switch.to_string(),
    }))
}

/// Pages 23 to 25.
fn info(p: &EmulatorParams, state: State) -> Value {
    json!({
        "license": "noLicense",
        "module": {
            "serial": 0,
            "type": {"model": "", "number": p.type_number, "prefix": "", "variant": ""},
            "version": {"firmware": p.firmware, "hardware": "emulated"},
        },
        "moduleState": format!("{state:?}"),
        "numberOfInputChannels": p.inputs,
        "numberOfOutputChannels": p.outputs,
        "sdCardInserted": false,
        "supportedFilters": p.filters,
        "supportedRanges": p.ranges,
        "supportedSampleRates": p.sample_rates,
    })
}

/// Pages 26 to 30. Everything is on and goes to the card, so a client that leaves
/// something as it found it is seen to.
fn default_setup(p: &EmulatorParams) -> Value {
    let channels: Vec<Value> = (1..=p.inputs)
        .map(|n| {
            json!({
                "bandwidth": "50 Hz", "ccld": true, "channel": n, "destinations": ["sd"],
                "enabled": true, "filter": "7.0 Hz", "floating": false,
                "name": format!("Channel {n}"), "polVolt": true, "range": "10 Vpeak",
                "transducer": {"requires200V": false, "requiresCcld": false,
                    "sensitivity": 1, "serialNumber": 0, "unit": "V"},
            })
        })
        .collect();
    json!({"channels": channels, "name": "Default setup", "recordingMode": "Single"})
}

/// Check a setup as a module would have to, and open its streams.
fn set_inputs(module: &Arc<Module>, body: &[u8]) -> Result<(Value, Vec<Stream>), String> {
    let p = &module.params;
    let setup: Value = serde_json::from_slice(body).map_err(|e| format!("bad JSON: {e}"))?;
    let channels = setup["channels"].as_array().ok_or("no channels")?;
    let mut rate = None;
    let mut inputs = Vec::new();
    for c in channels {
        let n = c["channel"]
            .as_u64()
            .and_then(|n| u32::try_from(n).ok())
            .filter(|n| (1..=p.inputs).contains(n))
            .ok_or("a channel this module does not have")?;
        if c["destinations"] != json!(["multiSocket"]) {
            return Err(format!("channel {n}: only multiSocket is emulated"));
        }
        let r = c["bandwidth"]
            .as_str()
            .and_then(bandwidth_rate)
            .filter(|r| p.sample_rates.contains(r))
            .ok_or(format!("channel {n}: bandwidth"))?;
        // The same for all channels (page 28).
        if *rate.get_or_insert(r) != r {
            return Err("the channels have different bandwidths".into());
        }
        if c["enabled"] != json!(true) {
            continue;
        }
        let known = |member: &str, list: &[String]| {
            c[member]
                .as_str()
                .filter(|v| list.iter().any(|l| l == v))
                .ok_or(format!("channel {n}: {member}"))
        };
        known("filter", &p.filters)?;
        let range = known("range", &p.ranges)?;
        let volts: f64 = range
            .split(' ')
            .next()
            .and_then(|v| v.parse().ok())
            .ok_or(format!("channel {n}: range"))?;
        let sensitivity = c["transducer"]["sensitivity"]
            .as_f64()
            .filter(|s| *s > 0.0)
            .ok_or(format!("channel {n}: sensitivity"))?;
        let unit = c["transducer"]["unit"].as_str().unwrap_or("").to_string();
        inputs.push((n, volts, sensitivity, unit));
    }
    if inputs.is_empty() {
        return Err("no channel is enabled".into());
    }
    let rate = rate.ok_or("no bandwidth")?;
    let streams = inputs
        .into_iter()
        .map(|(input, volts, sensitivity, unit)| {
            Source {
                module: Arc::clone(module),
                input,
                rate,
                // The input range and 1.5 dB above it (page 97).
                full_scale: volts * 10f64.powf(1.5 / 20.0),
                sensitivity,
                unit,
            }
            .open()
        })
        .collect::<io::Result<Vec<_>>>()
        .map_err(|e| e.to_string())?;
    Ok((setup, streams))
}

/// The sample rate is 2.56 times the bandwidth (page 28).
fn bandwidth_rate(name: &str) -> Option<u32> {
    let (number, unit) = name.split_once(' ')?;
    let scale = match unit {
        "Hz" => 1.0,
        "kHz" => 1000.0,
        _ => return None,
    };
    Some((number.parse::<f64>().ok()? * scale * 2.56).round() as u32)
}

// ----------------------------------------------------------------- streams

/// One input and what its samples are.
struct Source {
    module: Arc<Module>,
    input: u32,
    rate: u32,
    full_scale: f64,
    sensitivity: f64,
    unit: String,
}

impl Source {
    fn open(self) -> io::Result<Stream> {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
        listener.set_nonblocking(true)?;
        let port = listener.local_addr()?.port();
        let connected = Arc::new(AtomicBool::new(false));
        let end = Arc::new(AtomicBool::new(false));
        let faults = Arc::new(Mutex::new(VecDeque::new()));
        let input = self.input;
        let (c, e, f) = (
            Arc::clone(&connected),
            Arc::clone(&end),
            Arc::clone(&faults),
        );
        let thread = thread::Builder::new()
            .name(format!("lanxi-emulator-{input}"))
            .spawn(move || self.run(&listener, &c, &e, &f))?;
        Ok(Stream {
            port,
            connected,
            end,
            faults,
            input,
            thread: Some(thread),
        })
    }

    fn run(
        &self,
        listener: &TcpListener,
        connected: &AtomicBool,
        end: &AtomicBool,
        faults: &Mutex<VecDeque<Fault>>,
    ) {
        let mut client: Option<TcpStream> = None;
        // Bytes the client has not taken yet.
        let mut out: Vec<u8> = Vec::new();
        let mut recording = 0;
        let mut next = 0u64;
        let mut stalled = false;
        let mut clipped = false;
        while !end.load(Ordering::Relaxed) {
            if let Ok((socket, _)) = listener.accept() {
                if client.is_some() {
                    self.module.lock().refused_clients += 1;
                } else if socket.set_nonblocking(true).is_ok() {
                    client = Some(socket);
                    connected.store(true, Ordering::Relaxed);
                }
            }
            let (now_recording, started, late) = {
                let i = self.module.lock();
                let started = self.module.wire(|n| n.started).flatten();
                (i.recording, started, i.late)
            };
            if now_recording != recording {
                recording = now_recording;
                next = late.filter(|l| l.0 == self.input).map_or(0, |l| l.1);
                out.extend(message(8, self.time(next), &self.describe(1.0)));
            }
            let fault = faults.lock().unwrap_or_else(|e| e.into_inner()).pop_front();
            match fault {
                Some(Fault::DropStream(_)) => {
                    client = None;
                    connected.store(false, Ordering::Relaxed);
                }
                Some(Fault::StallStream(_)) => stalled = true,
                Some(Fault::Overrun(_)) => {
                    next += 100;
                    out.extend(self.quality(next, 16));
                }
                Some(Fault::Gap(_)) => next += 100,
                Some(Fault::Quality(_, flags)) => out.extend(self.quality(next, flags)),
                Some(Fault::Garbage(_)) => out.extend([0xDE, 0xAD, 0xBE, 0xEF]),
                Some(Fault::Rescale(_)) => {
                    out.extend(message(8, self.time(next), &self.describe(2.0)));
                }
                _ => {}
            }
            if let (Some(t), false) = (started, stalled) {
                let due = (t.elapsed().as_secs_f64() * f64::from(self.rate)) as u64;
                let n = self.module.params.message_samples as u64;
                // Data loss is reported in the next quality message (page 76).
                if due.saturating_sub(next) as f64
                    > self.module.params.buffer_s * f64::from(self.rate)
                {
                    next = due - due % n;
                    out.extend(self.quality(next, 16));
                    self.module.lock().overruns += 1;
                }
                // One buffer at a time: what the client does not take holds the rest up.
                while out.len() < 65_536 && next + n <= due {
                    let (content, clips) = self.samples(next, n);
                    if clips != clipped {
                        clipped = clips;
                        out.extend(self.quality(next, if clips { 2 } else { 0 }));
                    }
                    out.extend(message(1, self.time(next), &content));
                    next += n;
                }
            }
            if let Some(socket) = client.as_mut() {
                match socket.write(&out) {
                    Ok(n) => {
                        out.drain(..n);
                    }
                    Err(e) if e.kind() == ErrorKind::WouldBlock => {}
                    Err(_) => {
                        client = None;
                        connected.store(false, Ordering::Relaxed);
                    }
                }
            } else {
                // Nobody to send to. What was not sent is not kept for the next client.
                out.clear();
            }
            thread::sleep(POLL);
        }
    }

    fn id(&self) -> i16 {
        100 + self.input as i16
    }

    fn time(&self, sample: u64) -> [u8; 12] {
        let ticks = EPOCH_S * TICKS + sample * (TICKS / u64::from(self.rate));
        stamp(ticks.saturating_add_signed(self.module.clock_off.load(Ordering::Relaxed)))
    }

    /// The descriptors of pages 85 and 86, `scale` times the right scale factor.
    fn describe(&self, scale: f64) -> Vec<u8> {
        let mut c = Vec::new();
        let mut add = |kind: i16, value: &[u8]| {
            for w in [self.id(), kind, 0, value.len() as i16] {
                c.extend(w.to_le_bytes());
            }
            c.extend(value);
            c.resize(c.len().next_multiple_of(4), 0);
        };
        add(1, &3i16.to_le_bytes());
        add(
            2,
            &(scale * self.full_scale / self.sensitivity).to_le_bytes(),
        );
        add(3, &0f64.to_le_bytes());
        add(4, &stamp(TICKS / u64::from(self.rate)));
        let mut unit = (self.unit.len() as i16).to_le_bytes().to_vec();
        unit.extend(self.unit.as_bytes());
        add(5, &unit);
        add(6, &0i16.to_le_bytes());
        add(7, &1i16.to_le_bytes());
        c
    }

    /// Pages 79 and 80.
    fn quality(&self, sample: u64, flags: i16) -> Vec<u8> {
        let content: Vec<u8> = [1, self.id(), flags, 0]
            .iter()
            .flat_map(|w: &i16| w.to_le_bytes())
            .collect();
        message(2, self.time(sample), &content)
    }

    /// Page 79: `n` samples from `first`, and whether any was past full scale.
    fn samples(&self, first: u64, n: u64) -> (Vec<u8>, bool) {
        let mut c = Vec::with_capacity(8 + 3 * n as usize);
        for w in [1, 0, self.id(), n as i16] {
            c.extend(w.to_le_bytes());
        }
        let mut clips = false;
        let generator = self.module.params.generator.as_ref();
        // The output that is wired to it.
        let own = generator.and_then(|g| (self.input + 1).checked_sub(g.wired_to?));
        let mut wired = generator.zip(own.filter(|n| *n > 0)).map(|(g, own)| {
            let mut i = self.module.lock();
            self.module.begin_fired(&mut i);
            (g, own, i)
        });
        let mut all: Vec<f64> = Vec::with_capacity(n as usize);
        for k in first..first + n {
            let mut volts = (self.module.params.signal)(self.input, k, f64::from(self.rate));
            if let Some((g, own, i)) = wired.as_mut() {
                for p in i.playing.iter_mut().filter(|p| p.rate == self.rate) {
                    p.play_to(g, k);
                    let part = if p.number == *own { 1.0 } else { g.cross };
                    volts += part * p.heard(k);
                }
            }
            all.push(volts);
        }
        // One module's lock at a time: two that are wired to each other would wait for ever.
        drop(wired);
        let to = (self.module.addr, self.input);
        for (cable, module) in self.module.params.wire.cables_to(to) {
            let Some(g) = module.params.generator.as_ref() else {
                continue;
            };
            let mut i = module.lock();
            module.begin_fired(&mut i);
            let of = |p: &&mut Playing| p.number == cable.from.1 && p.rate == self.rate;
            let Some(p) = i.playing.iter_mut().find(of) else {
                continue;
            };
            for (k, volts) in (first..).zip(&mut all) {
                let at = (k as f64 - cable.delay).max(0.0);
                let (whole, part) = (at as u64, at.fract());
                p.play_to(g, whole + 1);
                *volts += cable.gain * (p.heard(whole) * (1.0 - part) + p.heard(whole + 1) * part);
            }
        }
        for volts in all {
            let count = (volts / self.full_scale * 8_388_608.0).round();
            clips |= !(-8_388_608.0..=8_388_607.0).contains(&count);
            let count = count.clamp(-8_388_608.0, 8_388_607.0) as i32;
            c.extend(&count.to_le_bytes()[..3]);
        }
        (c, clips)
    }
}

/// Page 74: the exponents of 2, 3, 5 and 7, then the ticks.
fn stamp(ticks: u64) -> [u8; 12] {
    let mut b = [0; 12];
    b[0] = 22;
    b[4..].copy_from_slice(&ticks.to_le_bytes());
    b
}

/// Page 77.
fn message(kind: i16, time: [u8; 12], content: &[u8]) -> Vec<u8> {
    let mut m = b"BK".to_vec();
    for w in [20i16, kind, 0, 0, 0] {
        m.extend(w.to_le_bytes());
    }
    m.extend(time);
    m.extend((content.len() as u32).to_le_bytes());
    m.extend(content);
    m
}
