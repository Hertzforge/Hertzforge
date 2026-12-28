//! The thread that owns a recording's sockets, from the start to the module being put
//! back.
//!
//! It reads each input's stream, turns the samples into volts and leaves them in the
//! ring. The first thing that goes wrong ends it, and is kept for the loop to find: a
//! lost connection, a stream that goes quiet, samples the module says it lost, samples
//! missing by the time stamps, or bytes that are not the protocol.
//!
//! It also stops the recording and closes the setup when it ends, so that a run's end
//! never waits for the network.
//!
//! With outputs it sends the drive as well ([`crate::output`]). Whatever ends this
//! thread while they are on, a panic included, aborts them first, without the
//! run being asked.

use crate::output::{Output, LEAD, LOW};
use crate::ring::Ring;
use crate::set::{watch, Member};
use hertzforge_hal::HalError;
use hertzforge_lanxi_proto::{
    Decoder, Done, HttpError, Message, ModuleState, Recorder, TimeStamp, VoltScale,
};
use std::io::{ErrorKind, Read};
use std::net::TcpStream;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, AtomicI16, AtomicUsize, Ordering};
use std::sync::{Arc, OnceLock};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

/// How long an accepted command may take to be done. This is a limit chosen here; the
/// guide gives none.
const DONE_WITHIN: Duration = Duration::from_secs(10);
/// How long the module is asked to stop its output after the recording should have ended.
/// The samples have long been silence by then. Counted from the answer to a start that is
/// still open, which has to be followed by a stop.
const STOP_WITHIN: Duration = Duration::from_secs(10);
/// How often the sockets are looked at when none has anything.
const POLL: Duration = Duration::from_micros(500);

/// Why a stream ended.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum StreamFault {
    /// The connection is gone.
    Lost(String),
    /// It is there, and what it carries cannot be used.
    Bad(String),
}

impl From<&StreamFault> for HalError {
    fn from(f: &StreamFault) -> HalError {
        match f {
            StreamFault::Lost(s) => HalError::Disconnected(s.clone()),
            StreamFault::Bad(s) => HalError::Io(s.clone()),
        }
    }
}

/// What the thread and the loop share. Nothing in it is waited for.
pub struct Shared {
    pub ring: Ring,
    /// The first fault.
    pub fault: OnceLock<StreamFault>,
    /// The clipped and invalid flags of each input as the module last gave them.
    pub flags: Vec<AtomicI16>,
    /// Those flags since the loop last took them, so one that came and went is seen.
    pub flagged: Vec<AtomicI16>,
    /// The most samples of an input a message has brought.
    pub at_a_time: AtomicUsize,
    end: AtomicBool,
    /// Tests only: the thread panics.
    #[cfg(test)]
    pub panic: AtomicBool,
}

/// One input's stream, connected.
pub struct Stream {
    pub socket: TcpStream,
    /// For messages: the physical channel.
    pub name: String,
    pub range_v: f64,
}

/// A recording under way.
pub struct Link {
    pub shared: Arc<Shared>,
    thread: Option<JoinHandle<Result<(), String>>>,
}

impl Link {
    pub fn spawn(
        members: Vec<Member>,
        streams: Vec<Stream>,
        rate: u32,
        ring_frames: usize,
        quiet_limit: Duration,
        unsure: Duration,
        output: Option<Arc<Output>>,
    ) -> std::io::Result<Link> {
        let zeros = || streams.iter().map(|_| AtomicI16::new(0)).collect();
        let shared = Arc::new(Shared {
            ring: Ring::new(streams.len(), ring_frames),
            fault: OnceLock::new(),
            flags: zeros(),
            flagged: zeros(),
            at_a_time: AtomicUsize::new(0),
            end: AtomicBool::new(false),
            #[cfg(test)]
            panic: AtomicBool::new(false),
        });
        for s in &streams {
            s.socket.set_nonblocking(true)?;
        }
        let s = Arc::clone(&shared);
        let thread = thread::Builder::new()
            .name("lanxi-link".into())
            .spawn(move || {
                let inputs = streams.into_iter().map(Input::new).collect();
                let over = AtomicBool::new(false);
                let stopped = thread::scope(|scope| {
                    if members.len() > 1 {
                        scope.spawn(|| watch(&members, &s, &over, unsure));
                    }
                    let output = output.as_deref();
                    if let Some(o) = output {
                        for k in 0..o.modules().len() {
                            let over = &over;
                            scope.spawn(move || o.stop_when_asked(k, over));
                        }
                    }
                    let mut clock = Clock::new(rate);
                    let ended = catch_unwind(AssertUnwindSafe(|| {
                        receive(&s, inputs, rate, quiet_limit, output, &mut clock)
                    }));
                    let ended = ended.unwrap_or_else(|_| {
                        Err(StreamFault::Bad("the LAN-XI socket thread panicked".into()))
                    });
                    if let Err(f) = ended {
                        let _ = s.fault.set(f);
                    }
                    let stopped = output.is_none_or(|o| silence(o, &clock));
                    over.store(true, Ordering::Relaxed);
                    stopped
                });
                let back = put_back(&members);
                if stopped {
                    back
                } else {
                    Err("one did not take the command to stop its output".into())
                }
            })?;
        Ok(Link {
            shared,
            thread: Some(thread),
        })
    }

    /// Ask the thread to end. It does not wait.
    pub fn end(&self) {
        self.shared.end.store(true, Ordering::Relaxed);
    }

    /// Whether it was asked to.
    pub fn ending(&self) -> bool {
        self.shared.end.load(Ordering::Relaxed)
    }

    /// End the recording and wait until the module has been put back, or say why it was
    /// not.
    pub fn join(mut self) -> Result<(), String> {
        self.end();
        match self.thread.take().map(JoinHandle::join) {
            Some(Ok(r)) => r,
            _ => Err("the LAN-XI socket thread panicked".into()),
        }
    }
}

struct Input {
    stream: Stream,
    decoder: Decoder,
    signal: Option<i16>,
    /// The first message's time, and samples since.
    first: Option<TimeStamp>,
    samples: u64,
    heard: Instant,
}

impl Input {
    fn new(stream: Stream) -> Self {
        Input {
            stream,
            decoder: Decoder::new(),
            signal: None,
            first: None,
            samples: 0,
            heard: Instant::now(),
        }
    }
}

/// The input frame that is due, which tells the output's too.
struct Clock {
    rate: f64,
    frame: u64,
    at: Instant,
}

impl Clock {
    fn new(rate: u32) -> Self {
        Clock {
            rate: f64::from(rate),
            frame: 0,
            at: Instant::now(),
        }
    }

    fn see(&mut self, frame: u64) {
        if frame != self.frame {
            (self.frame, self.at) = (frame, Instant::now());
        }
    }

    /// Frames gone by since the last were seen.
    fn since(&self) -> u64 {
        (self.at.elapsed().as_secs_f64() * self.rate) as u64
    }
}

/// Bring an output that is still on to zero. With the inputs gone this computer's clock
/// says when the samples are due.
fn silence(output: &Output, clock: &Clock) -> bool {
    output.abort();
    let mut until = Instant::now() + STOP_WITHIN;
    while !output.is_off() {
        if output.is_starting() {
            until = Instant::now() + STOP_WITHIN;
        }
        if Instant::now() > until {
            return false;
        }
        let _ = output.pump(clock.frame + clock.since());
        thread::sleep(POLL);
    }
    true
}

fn receive(
    shared: &Shared,
    mut inputs: Vec<Input>,
    rate: u32,
    quiet_limit: Duration,
    output: Option<&Output>,
    clock: &mut Clock,
) -> Result<(), StreamFault> {
    let mut piece = vec![0; 65_536];
    // The first sample of the first input heard from. Every input has to begin there.
    let mut origin: Option<TimeStamp> = None;
    // A fault from elsewhere is a set's modules falling out of step.
    while !shared.end.load(Ordering::Relaxed) && shared.fault.get().is_none() {
        #[cfg(test)]
        assert!(!shared.panic.load(Ordering::Relaxed), "asked to");
        if let Some(o) = output {
            clock.see(shared.ring.complete());
            let bad = |why: String| StreamFault::Bad(format!("the LAN-XI output: {why}"));
            o.pump(clock.frame).map_err(bad)?;
            // The output plays on while the inputs say nothing, so the count of what it
            // has left is wrong by as much.
            if !o.is_off() && clock.since() > LEAD - LOW {
                return Err(bad("the inputs it is timed by have stopped".into()));
            }
        }
        let mut idle = true;
        for (k, input) in inputs.iter_mut().enumerate() {
            match input.stream.socket.read(&mut piece) {
                Ok(0) => {
                    return Err(StreamFault::Lost(format!(
                        "the LAN-XI module closed the stream of {}",
                        input.stream.name
                    )))
                }
                Ok(n) => {
                    idle = false;
                    input.decoder.push(&piece[..n]);
                    take_messages(shared, k, input, rate, &mut origin)?;
                }
                Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::Interrupted) => {}
                Err(e) => {
                    return Err(StreamFault::Lost(format!(
                        "the stream of {} was lost: {e}",
                        input.stream.name
                    )))
                }
            }
            if input.heard.elapsed() > quiet_limit {
                return Err(StreamFault::Bad(format!(
                    "{} has sent no samples for {:.1} s",
                    input.stream.name,
                    quiet_limit.as_secs_f64()
                )));
            }
        }
        if idle {
            thread::sleep(POLL);
        }
    }
    Ok(())
}

fn take_messages(
    shared: &Shared,
    k: usize,
    input: &mut Input,
    rate: u32,
    origin: &mut Option<TimeStamp>,
) -> Result<(), StreamFault> {
    let name = input.stream.name.clone();
    let bad = |why: String| StreamFault::Bad(format!("{name}: {why}"));
    loop {
        let message = input
            .decoder
            .next_message()
            .map_err(|e| bad(e.to_string()))?;
        match message {
            None => return Ok(()),
            Some(Message::SignalData { time, blocks }) => {
                for block in blocks {
                    // One input to a socket: a second signal on it is not this input.
                    if *input.signal.get_or_insert(block.signal) != block.signal {
                        return Err(bad(format!(
                            "its stream carries signals {} and {}",
                            input.signal.unwrap_or(0),
                            block.signal
                        )));
                    }
                    let info = input.decoder.signal(block.signal);
                    let period = info.period.and_then(|p| p.rate_hz());
                    if period != Some(f64::from(rate)) {
                        return Err(bad(format!(
                            "the module samples it at {period:?} Hz, not the {rate} Hz asked for"
                        )));
                    }
                    let scale = VoltScale::resolve(info, input.stream.range_v)
                        .map_err(|e| bad(e.to_string()))?;
                    let from = *origin.get_or_insert(time);
                    let first = *input.first.get_or_insert(time);
                    // Every input has to begin at the same sample, or its columns are
                    // not the same instant.
                    if input.samples == 0 && !same_instant(from, first, rate) {
                        return Err(bad(format!(
                            "its stream does not begin at the same instant as the others: {}",
                            apart(from, first, rate)
                        )));
                    }
                    // The module says when it loses samples (page 76). Its time stamps
                    // say so too, if they keep step with the count.
                    let at = samples_between(first, time, rate);
                    if at != Some(input.samples as i128) {
                        return Err(bad(format!(
                            "its time stamps put this sample at {at:?} and the count is {}",
                            input.samples
                        )));
                    }
                    input.samples += block.counts.len() as u64;
                    shared
                        .at_a_time
                        .fetch_max(block.counts.len(), Ordering::Relaxed);
                    input.heard = Instant::now();
                    shared
                        .ring
                        .push(k, block.counts.iter().map(|c| scale.volts(*c)));
                }
            }
            Some(Message::DataQuality { signals, .. }) => {
                for s in signals {
                    if s.quality.overrun() {
                        return Err(bad("the module lost samples (overrun)".into()));
                    }
                    shared.flags[k].store(s.quality.0, Ordering::Relaxed);
                    shared.flagged[k].fetch_or(s.quality.0, Ordering::Relaxed);
                }
            }
            Some(_) => {}
        }
    }
}

/// Samples from `a` to `b`, to the nearest. `None` when the two are not on one clock.
fn samples_between(a: TimeStamp, b: TimeStamp, rate: u32) -> Option<i128> {
    let per_second = i128::try_from(a.ticks_per_second()?).ok()?;
    if a.exponents != b.exponents {
        return None;
    }
    let scaled = (i128::from(b.ticks) - i128::from(a.ticks)) * i128::from(rate);
    Some((2 * scaled + per_second).div_euclid(2 * per_second))
}

/// The part of a sample two streams' beginnings may be apart. Streams on one clock have
/// the same stamp; the guide gives no figure for modules kept in step, so this allows
/// 1 %, which is under 2 degrees at the highest frequency a rate can hold.
const SAME_INSTANT: i128 = 100;

/// `b - a` in ticks, and the ticks in a second.
fn ticks_apart(a: TimeStamp, b: TimeStamp) -> Option<(i128, i128)> {
    let per_second = i128::try_from(a.ticks_per_second()?).ok()?;
    let same_clock = a.exponents == b.exponents;
    same_clock.then_some((i128::from(b.ticks) - i128::from(a.ticks), per_second))
}

fn same_instant(a: TimeStamp, b: TimeStamp, rate: u32) -> bool {
    ticks_apart(a, b).is_some_and(|(ticks, s)| ticks.abs() * i128::from(rate) * SAME_INSTANT <= s)
}

fn apart(a: TimeStamp, b: TimeStamp, rate: u32) -> String {
    match ticks_apart(a, b) {
        Some((ticks, s)) => {
            let samples = ticks as f64 * f64::from(rate) / s as f64;
            format!("{samples:+.3} samples from the first of them")
        }
        None => "it is on another clock".into(),
    }
}

/// Wait until the module is in `state` after a command it took.
pub fn reach(recorder: &Recorder, done: Done, state: &ModuleState) -> Result<(), HttpError> {
    if done == Done::Yes {
        return Ok(());
    }
    let until = Instant::now() + DONE_WITHIN;
    while recorder.status()?.module_state != *state {
        if Instant::now() > until {
            return Err(HttpError::Timeout);
        }
        thread::sleep(Duration::from_millis(20));
    }
    Ok(())
}

/// Take the modules back to an open recorder with nothing set, from wherever this
/// backend left them. One that cannot be does not keep the others from it.
pub fn put_back(members: &[Member]) -> Result<(), String> {
    let mut failed: Vec<Option<String>> = vec![None; members.len()];
    // All of them stop before any finishes, the master of a set first (page 52).
    for recording in [true, false] {
        for (m, failed) in members.iter().zip(&mut failed) {
            if failed.is_none() {
                *failed = step_back(&m.recorder, recording)
                    .err()
                    .map(|why| format!("{}: {why}", m.device));
            }
        }
    }
    let failed: Vec<String> = failed.into_iter().flatten().collect();
    if failed.is_empty() {
        Ok(())
    } else {
        Err(failed.join("; "))
    }
}

/// Stop the module if it records, or else end what was set up.
fn step_back(recorder: &Recorder, recording: bool) -> Result<(), String> {
    use ModuleState::*;
    let state = recorder.status().map_err(|e| e.to_string())?.module_state;
    let (sent, next) = match (state, recording) {
        (RecorderRecording, true) => (recorder.stop(), RecorderStreaming),
        (RecorderStreaming, false) => (recorder.finish(), RecorderOpened),
        (RecorderConfiguring, false) => (recorder.cancel(), RecorderOpened),
        (RecorderRecording, false) => return Err("the module is still recording".into()),
        (Other(s), _) => return Err(format!("the module is in the state {s}")),
        _ => return Ok(()),
    };
    sent.and_then(|done| reach(recorder, done, &next))
        .map_err(|e| format!("the module was not taken to {next:?}: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(ticks: u64) -> TimeStamp {
        TimeStamp {
            exponents: [22, 0, 0, 0],
            ticks,
        }
    }

    #[test]
    fn samples_between_two_times_are_exact_and_need_one_clock() {
        // 32 ticks to a sample at 131,072 S/s, a day in.
        let day = 86_400 << 22;
        assert_eq!(samples_between(at(day), at(day + 32 * 7), 131_072), Some(7));
        assert_eq!(samples_between(at(day + 32), at(day), 131_072), Some(-1));
        // To the nearest sample either way.
        assert_eq!(samples_between(at(0), at(15), 131_072), Some(0));
        assert_eq!(samples_between(at(0), at(17), 131_072), Some(1));
        let other = TimeStamp {
            exponents: [22, 1, 0, 0],
            ticks: 0,
        };
        assert_eq!(samples_between(at(0), other, 131_072), None);
    }

    /// 128 ticks to a sample at 32,768 S/s, so one tick is inside 1 % and two are not.
    #[test]
    fn streams_begin_together_to_a_hundredth_of_a_sample_on_one_clock() {
        let same = |a, b| same_instant(at(a), at(b), 32_768);
        assert!(same(1000, 1000) && same(1000, 1001) && same(1001, 1000));
        assert!(!same(1000, 1002) && !same(1002, 1000));
        let other = TimeStamp {
            exponents: [22, 1, 0, 0],
            ticks: 1000,
        };
        assert!(!same_instant(at(1000), other, 32_768));
        assert_eq!(
            apart(at(1000), at(1064), 32_768),
            "+0.500 samples from the first of them"
        );
    }
}
