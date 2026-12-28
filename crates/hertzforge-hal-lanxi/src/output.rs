//! The outputs of a run, from the arm to the modules' word that they have stopped.
//!
//! However many there are, and on however many modules, they are one drive: one queue of
//! frames, one count of what was sent, one phase. So every output is ended on the same
//! sample, and whatever goes wrong with one of them ends them all.
//!
//! The arm sets the outputs up, what the run writes before its start goes to the module,
//! and the start command plays them from its first frame. From then on a stop and an abort
//! are a change of what is played next, which the run's own thread makes in memory. Two
//! others do the rest:
//!
//! - The socket thread ([`crate::link`]) sends the samples, [`LEAD`] ahead of the one that
//!   is playing. It knows which one that is from the inputs, which are on the same clock.
//!   Were it to send all it could, the network would hold seconds of drive, and a stop
//!   would come after them.
//! - Another for each module sends it the stop command and nothing else
//!   ([`Output::stop_when_asked`]), so a module that is slow to answer, or gone, holds up
//!   neither the samples nor another module's stop. It goes on asking until its module
//!   takes it.
//!
//! What was sent cannot be called back. An abort therefore does two things at once: it
//! asks the modules to stop, which is the quick way, and it ends the samples with a short
//! taper and silence, which brings the output to zero if a module does not listen.

use crate::pace::BEHIND_BLOCKS;
use crate::plan::LanXiOutput;
use hertzforge_hal::raised_cosine;
use hertzforge_lanxi_proto::generator::{word, Generator, FILL_SAMPLES};
use std::collections::VecDeque;
use std::io::{ErrorKind, Read, Write};
use std::net::TcpStream;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

/// Samples of each output kept ahead of the one that is playing. The guide asks for as many before the
/// start (page 58) and says nothing of later, so it is kept to throughout.
pub const LEAD: u64 = FILL_SAMPLES as u64;
/// With fewer than this left the output is stopped, before the module has none.
pub const LOW: u64 = LEAD / 2;
/// The taper of a stop, and the one an abort ends the samples with.
pub const STOP_TAPER_MS: f64 = 250.0;
pub const ABORT_TAPER_MS: f64 = 25.0;
/// The largest fraction of full scale there is a sample for.
const TOP: f64 = 1.0 - 1.0 / 8_388_608.0;
const ASK_AGAIN: Duration = Duration::from_millis(20);
const POLL: Duration = Duration::from_micros(500);

/// How long a run may write nothing before the output is stopped. Random works between
/// its segments with nothing written, and 120 ms of that was measured. What makes up the
/// time waits here, where an abort drops it.
const AWAY_S: f64 = 0.17;

/// The drive a run writes ahead: what the module has to have, what waits here for a run
/// that is away ([`AWAY_S`]), what plays while the run reads behind the module, and two
/// blocks.
pub fn lookahead_frames(rate_hz: f64, block_frames: usize) -> usize {
    let away = (AWAY_S * rate_hz).ceil().max((LEAD - LOW) as f64) as usize;
    LOW as usize + away + (BEHIND_BLOCKS + 2) * block_frames
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Phase {
    /// Every module has said it stopped, or was never started.
    Off,
    /// Set up and taking samples.
    Ready,
    Playing,
    /// The run's drive ended at zero and it wrote no more. Silence until it stops.
    Resting,
    /// What is queued is played, its taper last, and then silence.
    Ending,
    /// The same, but the modules are not told to stop: the next run goes on from here.
    Pausing,
    /// Silence between two runs. What the next one writes waits for its start.
    Paused,
    Aborting,
}

/// One output's part of the feed.
struct Line {
    /// Gone once its module has stopped it.
    socket: Option<TcpStream>,
    /// Sent, as far as this side goes, and not yet taken by the connection.
    bytes: Vec<u8>,
    last_queued: f32,
    last_sent: f32,
    /// Samples held to the row's limit since the run last asked.
    held: u64,
}

struct Feed {
    phase: Phase,
    lines: Vec<Line>,
    /// Drive not sent yet, volts, a sample for each output and then the next frame's.
    queue: VecDeque<f32>,
    /// Frames.
    sent: u64,
    /// The input frame at which the start command was sent. The first sample is played
    /// then or later, by up to `late` frames.
    from: Option<u64>,
    late: u64,
    /// The sample the run began with. Not 0 after a pause.
    run_at: u64,
    /// The input frame that is due.
    clock: u64,
    /// The frame after the taper's last.
    ends_at: Option<u64>,
    stop_asked: bool,
    /// A start command has been sent and not answered yet.
    start_open: bool,
    /// Whether each module has still to say it stopped, and what it said instead.
    on: Vec<bool>,
    refused: Vec<Option<String>>,
}

/// A module with outputs.
pub struct Driven {
    /// For messages: its address.
    pub device: String,
    /// Its place in the station.
    pub module: usize,
    pub generator: Generator,
}

/// See the module's own notes.
pub struct Output {
    feed: Mutex<Feed>,
    changed: Condvar,
    modules: Vec<Driven>,
    outputs: Vec<LanXiOutput>,
    rate: f64,
    /// Drive that may wait to be played, here and on the module, and what a start has.
    limit: usize,
    lookahead: usize,
}

impl Output {
    /// `outputs` in the order of a frame's samples, each on one of `modules`.
    pub fn new(
        modules: Vec<Driven>,
        outputs: Vec<LanXiOutput>,
        rate: u32,
        block_frames: usize,
    ) -> Self {
        let rate = f64::from(rate);
        let lookahead = lookahead_frames(rate, block_frames);
        Output {
            feed: Mutex::new(Feed {
                phase: Phase::Off,
                lines: Vec::new(),
                queue: VecDeque::new(),
                sent: 0,
                from: None,
                late: 0,
                run_at: 0,
                clock: 0,
                ends_at: None,
                stop_asked: false,
                start_open: false,
                on: vec![false; modules.len()],
                refused: vec![None; modules.len()],
            }),
            changed: Condvar::new(),
            modules,
            outputs,
            rate,
            limit: lookahead + block_frames,
            lookahead,
        }
    }

    fn lock(&self) -> MutexGuard<'_, Feed> {
        self.feed.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// The modules with outputs, as they were given.
    pub fn modules(&self) -> &[Driven] {
        &self.modules
    }

    /// The outputs on one of [`Self::modules`].
    pub fn on_module(&self, k: usize) -> impl Iterator<Item = &LanXiOutput> {
        let place = self.modules[k].module;
        self.outputs.iter().filter(move |o| o.module == place)
    }

    fn numbers(&self, k: usize) -> Vec<u32> {
        self.on_module(k).map(|o| o.number).collect()
    }

    fn longest(&self, of: impl Fn(&LanXiOutput) -> Duration) -> Duration {
        self.outputs.iter().map(of).max().unwrap_or_default()
    }

    /// The longest from the command that starts the outputs to their first sample.
    pub fn start_within(&self) -> Duration {
        self.longest(|o| o.start_within)
    }

    /// The longest an abort takes to bring every output to zero, when a module does not
    /// take the stop command or is out of reach. With the command it is much shorter.
    pub fn abort_bound(&self) -> Duration {
        let samples = LEAD as f64 / self.rate + ABORT_TAPER_MS / 1000.0;
        Duration::from_secs_f64(samples)
            + self.start_within()
            + self.longest(|o| o.shown.stop_within.max(o.shown.lost_within))
    }

    /// The drive a run writes ahead, frames. All of it plays before what is written next.
    pub fn lookahead(&self) -> usize {
        self.lookahead
    }

    /// One step of the coarsest converter, volts.
    pub fn step_v(&self) -> f64 {
        let scales = self.outputs.iter().map(|o| o.shown.full_scale_v);
        scales.fold(0.0, f64::max) * (1.0 - TOP)
    }

    pub fn is_off(&self) -> bool {
        self.lock().phase == Phase::Off
    }

    // ------------------------------------------------ the arm

    /// Send to these connections from now on, one for each output. Nothing plays until
    /// [`Self::starting`].
    pub fn connect(&self, sockets: Vec<TcpStream>) {
        let line = |socket| Line {
            socket: Some(socket),
            bytes: Vec::new(),
            last_queued: 0.0,
            last_sent: 0.0,
            held: 0,
        };
        let mut f = self.lock();
        f.phase = Phase::Ready;
        f.lines = sockets.into_iter().map(line).collect();
        f.queue.clear();
        (f.sent, f.from, f.late, f.run_at) = (0, None, 0, 0);
        (f.ends_at, f.stop_asked, f.start_open) = (None, false, false);
        f.on.fill(true);
        f.refused.fill(None);
    }

    // ------------------------------------------------ the start

    /// Make what was written up to the lookahead with silence, and wait until the module
    /// has been sent what it needs before a start.
    pub fn fill(&self, limit: Duration) -> Result<(), String> {
        {
            let mut f = self.lock();
            let there = self.queued(&f) + f.sent as usize;
            if there < self.lookahead {
                let more = (self.lookahead - there) * self.outputs.len();
                f.queue.extend(std::iter::repeat_n(0.0, more));
                f.lines.iter_mut().for_each(|l| l.last_queued = 0.0);
            }
        }
        let until = Instant::now() + limit;
        loop {
            {
                let f = self.lock();
                if f.phase != Phase::Ready {
                    return Err("a stream ended".into());
                }
                if handed(&f) >= LEAD {
                    return Ok(());
                }
                if Instant::now() > until {
                    return Err(format!("the module took only {} samples", handed(&f)));
                }
            }
            std::thread::sleep(POLL);
        }
    }

    /// Send a start command with `send`, unless the output has been stopped since it was set
    /// up. `clock` is the input frame it is sent at, if it is the one the outputs begin by.
    ///
    /// The stop command goes from another thread, so a module may be given the two in either
    /// order. No start is sent once a stop was asked for, and a stop sent while a start had
    /// not been answered is sent again after the answer ([`Self::stop_when_asked`]): the
    /// last command a module gets is the stop.
    pub fn send_start<T>(&self, clock: Option<u64>, send: impl FnOnce() -> T) -> Result<T, String> {
        {
            let mut f = self.lock();
            if f.phase != Phase::Ready {
                return Err("it was stopped before it had started".into());
            }
            f.start_open = true;
            if let Some(clock) = clock {
                (f.from, f.clock) = (Some(clock), clock);
            }
        }
        let answer = send();
        self.lock().start_open = false;
        self.changed.notify_all();
        Ok(answer)
    }

    /// Whether a start command has still to be answered.
    pub fn is_starting(&self) -> bool {
        self.lock().start_open
    }

    /// The module refused the start, not being ready for it.
    pub fn not_started(&self) {
        let mut f = self.lock();
        (f.from, f.clock) = (None, 0);
    }

    /// It was answered, this long after. The run has the output from here.
    pub fn started(&self, took: Duration) -> Result<(), String> {
        let mut f = self.lock();
        f.late = ((took + self.start_within()).as_secs_f64() * self.rate) as u64;
        if f.phase != Phase::Ready {
            return Err("a stream ended".into());
        }
        f.phase = Phase::Playing;
        Ok(())
    }

    /// Go on after a pause with what was written since, made up to the lookahead with
    /// silence. The input frame at which its first sample is due, counted as
    /// [`Self::starting`] counts it. The modules never stopped, so what is heard is as late
    /// after that frame as it was in the run before, to the sample.
    pub fn resume(&self) -> Result<u64, String> {
        let mut f = self.lock();
        let (Phase::Paused, Some(from)) = (f.phase, f.from) else {
            return Err("it was stopped between two runs".into());
        };
        let more = self.lookahead.saturating_sub(self.queued(&f)) * self.outputs.len();
        if more > 0 {
            f.queue.extend(std::iter::repeat_n(0.0, more));
            f.lines.iter_mut().for_each(|l| l.last_queued = 0.0);
        }
        f.run_at = f.sent;
        f.phase = Phase::Playing;
        Ok(from + f.run_at)
    }

    // ------------------------------------------------ the run's thread

    /// Frames that wait here.
    fn queued(&self, f: &Feed) -> usize {
        f.queue.len() / self.outputs.len()
    }

    /// Drive that can be written now, frames.
    pub fn free(&self) -> usize {
        let f = self.lock();
        match f.phase {
            Phase::Paused => self.limit.saturating_sub(self.queued(&f)),
            Phase::Ready | Phase::Playing => {
                let there = f.sent.saturating_sub(played(&f).max(f.run_at)) as usize;
                self.limit.saturating_sub(self.queued(&f) + there)
            }
            _ => 0,
        }
    }

    /// Whether the drive ended at zero and its silence has begun. What is written now would
    /// come out later than the run counts it.
    pub fn rested(&self) -> bool {
        self.lock().phase == Phase::Resting
    }

    /// Queue as many frames of `drive` as there is room for, in volts. The count, and how
    /// many samples of each output were held to its row's limit, or none if none were. One
    /// that is not a number is played as zero and counted.
    pub fn write(&self, drive: &[f32]) -> (usize, Vec<u64>) {
        let width = self.outputs.len();
        let n = (drive.len() / width).min(self.free());
        let mut guard = self.lock();
        let f = &mut *guard;
        for frame in drive[..n * width].chunks(width) {
            for ((v, o), line) in frame.iter().zip(&self.outputs).zip(&mut f.lines) {
                let v = f64::from(*v);
                let to = if v.is_nan() {
                    0.0
                } else {
                    v.clamp(-o.ceiling_v, o.ceiling_v)
                };
                line.held += u64::from(to != v);
                line.last_queued = to as f32;
                f.queue.push_back(to as f32);
            }
        }
        if f.lines.iter().all(|l| l.held == 0) {
            return (n, Vec::new());
        }
        let held = f.lines.iter_mut().map(|l| std::mem::take(&mut l.held));
        (n, held.collect())
    }

    /// Taper what is queued to zero, and stop the generators once that has been played.
    /// The taper, in frames.
    pub fn end(&self) -> Vec<f32> {
        let mut f = self.lock();
        match f.phase {
            Phase::Playing => {
                let taper = self.taper(&f, |l| l.last_queued, STOP_TAPER_MS);
                f.queue.extend(&taper);
                f.phase = Phase::Ending;
                taper
            }
            // On their way to zero.
            Phase::Resting | Phase::Pausing => {
                f.phase = Phase::Ending;
                Vec::new()
            }
            // Never started, so there is nothing to play out.
            Phase::Ready | Phase::Paused => {
                f.queue.clear();
                f.phase = Phase::Ending;
                self.ask_to_stop(&mut f);
                Vec::new()
            }
            _ => Vec::new(),
        }
    }

    /// Taper what is queued to zero and play silence after it, with the modules left on.
    /// The taper, in frames. Nothing if no output is playing.
    pub fn pause(&self) -> Option<Vec<f32>> {
        let mut f = self.lock();
        let taper = match f.phase {
            Phase::Playing => self.taper(&f, |l| l.last_queued, STOP_TAPER_MS),
            Phase::Resting => Vec::new(),
            _ => return None,
        };
        f.queue.extend(&taper);
        f.phase = Phase::Pausing;
        Some(taper)
    }

    /// Wait until what was queued at the pause has been played. On memory, never on a
    /// socket.
    pub fn wait_paused(&self, limit: Duration) -> Result<(), String> {
        let until = Instant::now() + limit;
        let mut f = self.lock();
        loop {
            match f.phase {
                Phase::Paused => return Ok(()),
                Phase::Pausing => {}
                _ => return Err("it was stopped".into()),
            }
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return Err("its last samples were not played in time".into());
            }
            f = self
                .changed
                .wait_timeout(f, left)
                .unwrap_or_else(|e| e.into_inner())
                .0;
        }
    }

    pub fn is_paused(&self) -> bool {
        self.lock().phase == Phase::Paused
    }

    /// Ask every module to stop at once, and end the samples with a taper from the last one
    /// sent. The taper, in frames.
    pub fn abort(&self) -> Vec<f32> {
        let mut f = self.lock();
        if matches!(f.phase, Phase::Off | Phase::Aborting) {
            return Vec::new();
        }
        f.phase = Phase::Aborting;
        f.queue.clear();
        let taper = self.taper(&f, |l| l.last_sent, ABORT_TAPER_MS);
        f.queue.extend(&taper);
        self.ask_to_stop(&mut f);
        taper
    }

    /// Every output from its own last sample to zero, over the same frames.
    fn taper(&self, f: &Feed, from: impl Fn(&Line) -> f32, ms: f64) -> Vec<f32> {
        let each: Vec<Vec<f32>> = f
            .lines
            .iter()
            .map(|l| raised_cosine(from(l), ms, self.rate))
            .collect();
        // One that is at zero already has none.
        let frames = each.iter().map(Vec::len).max().unwrap_or(0);
        (0..frames)
            .flat_map(|k| each.iter().map(move |t| t.get(k).copied().unwrap_or(0.0)))
            .collect()
    }

    fn ask_to_stop(&self, f: &mut Feed) {
        f.stop_asked = true;
        self.changed.notify_all();
    }

    /// The longest what is queued and sent takes to play.
    pub fn plays_for(&self) -> Duration {
        let f = self.lock();
        let samples = self.queued(&f) as u64 + LEAD + f.late;
        Duration::from_secs_f64(samples as f64 / self.rate)
    }

    /// Wait until every module has said it stopped. On memory, never on a socket.
    pub fn wait_off(&self, limit: Duration) -> Result<(), String> {
        let until = Instant::now() + limit;
        let mut f = self.lock();
        while f.phase != Phase::Off {
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                let still = (0..self.modules.len()).filter(|k| f.on[*k]).map(|k| {
                    let why = f.refused[k].as_deref();
                    let why = why.unwrap_or("it has not answered the stop command");
                    format!("the module at {}: {why}", self.modules[k].device)
                });
                return Err(still.collect::<Vec<_>>().join("; "));
            }
            f = self
                .changed
                .wait_timeout(f, left)
                .unwrap_or_else(|e| e.into_inner())
                .0;
        }
        Ok(())
    }

    // ------------------------------------------------ the socket thread

    /// Send what is due with the inputs at frame `clock`. An error is a reason to abort.
    pub fn pump(&self, clock: u64) -> Result<(), String> {
        let mut guard = self.lock();
        let f = &mut *guard;
        if f.phase == Phase::Off {
            return Ok(());
        }
        f.clock = f.clock.max(clock);
        let played = played(f);
        while f.sent < played + LEAD {
            let silent = f.queue.is_empty() || f.phase == Phase::Paused;
            if silent {
                match f.phase {
                    Phase::Ready => break,
                    Phase::Playing if !rests(f, played) => break,
                    Phase::Playing => f.phase = Phase::Resting,
                    _ => {}
                }
                if f.phase != Phase::Paused {
                    f.ends_at.get_or_insert(f.sent);
                }
            }
            for (line, o) in f.lines.iter_mut().zip(&self.outputs) {
                let next = if silent {
                    0.0
                } else {
                    f.queue.pop_front().unwrap_or(0.0)
                };
                line.last_sent = next;
                if line.socket.is_some() {
                    let part = (f64::from(next) / o.shown.full_scale_v).clamp(-TOP, TOP);
                    line.bytes.extend(word(part).unwrap_or_default());
                }
            }
            f.sent += 1;
        }
        // Every one is sent what it takes, whatever has become of the one before it.
        let mut sent = Ok(());
        for (line, o) in f.lines.iter_mut().zip(&self.outputs) {
            let Some(socket) = line.socket.as_mut() else {
                continue;
            };
            let did = send(socket, &mut line.bytes).map_err(|why| format!("{}: {why}", o.physical));
            // The stop command is on its way, and there is nothing more to do about it.
            if did.is_err() && f.phase == Phase::Aborting {
                line.socket = None;
            }
            sent = sent.and(did);
        }
        if f.phase == Phase::Aborting {
            return Ok(());
        }
        sent?;
        if f.ends_at.is_some_and(|at| played >= at + f.late) {
            match f.phase {
                Phase::Ending => self.ask_to_stop(f),
                Phase::Pausing => {
                    f.phase = Phase::Paused;
                    f.ends_at = None;
                    self.changed.notify_all();
                }
                _ => {}
            }
        }
        if f.from.is_some() && handed(f) < played + LOW {
            return Err(if f.phase == Phase::Playing && f.queue.is_empty() {
                "drive underrun: the run gave it no more samples".into()
            } else {
                "a module does not take its samples".to_string()
            });
        }
        Ok(())
    }

    // ------------------------------------------------ the thread for the stop command

    /// Send one of [`Self::modules`] the stop command whenever it is asked for, again and
    /// again until the module takes it, and return once `over`. One it took with a start
    /// still unanswered may have come before that start, so it does not count.
    pub fn stop_when_asked(&self, k: usize, over: &AtomicBool) {
        let numbers = self.numbers(k);
        loop {
            let unsure = {
                let mut f = self.lock();
                while !(f.stop_asked && f.on[k]) {
                    if over.load(Ordering::Relaxed) {
                        return;
                    }
                    f = self
                        .changed
                        .wait_timeout(f, ASK_AGAIN)
                        .unwrap_or_else(|e| e.into_inner())
                        .0;
                }
                f.start_open
            };
            match self.modules[k].generator.stop(&numbers) {
                Ok(_) if unsure => {
                    let f = self.lock();
                    if f.start_open {
                        let _ = self.changed.wait_timeout(f, ASK_AGAIN);
                    }
                }
                Ok(_) => {
                    let mut guard = self.lock();
                    let f = &mut *guard;
                    f.on[k] = false;
                    let place = self.modules[k].module;
                    for (l, _) in f
                        .lines
                        .iter_mut()
                        .zip(&self.outputs)
                        .filter(|(_, o)| o.module == place)
                    {
                        l.socket = None;
                    }
                    if !f.on.contains(&true) {
                        f.phase = Phase::Off;
                        f.stop_asked = false;
                        f.queue.clear();
                    }
                    self.changed.notify_all();
                }
                Err(e) => {
                    self.lock().refused[k] = Some(e.to_string());
                    if over.load(Ordering::Relaxed) {
                        return;
                    }
                    std::thread::sleep(ASK_AGAIN);
                }
            }
        }
    }
}

/// Frames played, or a few more: it counts from the start command.
fn played(f: &Feed) -> u64 {
    f.from.map_or(0, |from| f.clock.saturating_sub(from))
}

/// Whether the drive is over rather than late: it is about to run out, and its last sample
/// was zero on every output. A test that plays a record writes the last of it and then
/// only reads, until the response is in.
fn rests(f: &Feed, played: u64) -> bool {
    f.from.is_some() && f.sent < played + LOW && f.lines.iter().all(|l| l.last_sent == 0.0)
}

/// Samples every connection that is still wanted has taken.
fn handed(f: &Feed) -> u64 {
    let wanted = f.lines.iter().filter(|l| l.socket.is_some());
    let most = wanted.map(|l| l.bytes.len().div_ceil(4)).max();
    f.sent - most.unwrap_or(0) as u64
}

/// Send what the connection takes, and notice if the other end has closed it.
fn send(socket: &mut TcpStream, bytes: &mut Vec<u8>) -> Result<(), String> {
    let lost = |e: std::io::Error| format!("its connection was lost: {e}");
    let waits =
        |e: &std::io::Error| matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::Interrupted);
    match socket.read(&mut [0; 64]) {
        Ok(0) => return Err("the module closed its connection".into()),
        Ok(_) => {}
        Err(e) if waits(&e) => {}
        Err(e) => return Err(lost(e)),
    }
    while !bytes.is_empty() {
        match socket.write(bytes) {
            Ok(0) => return Err("the module closed its connection".into()),
            Ok(n) => {
                bytes.drain(..n);
            }
            Err(e) if waits(&e) => break,
            Err(e) => return Err(lost(e)),
        }
    }
    Ok(())
}
