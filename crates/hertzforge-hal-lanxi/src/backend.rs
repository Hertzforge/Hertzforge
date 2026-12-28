//! The [`Backend`] for one LAN-XI module, or for the inputs of several kept in step.
//!
//! What a module is told, and when:
//!
//! - `open` reads what it is and opens its recorder. A module that is not idle belongs
//!   to another client, or to a run that ended badly, and is refused. The modules of a
//!   set are first put on one clock ([`crate::set`]) and waited for until they are
//!   locked. They stay on it after `close`, so the next run does not wait again.
//! - `configure` puts the table on its inputs and checks the rate. Nothing is set yet.
//! - `arm` sets the inputs, connects to every stream and starts the recording, because
//!   an IEPE input has to be watched until it settles. The module goes on streaming
//!   from here until `configure`, `close` or an abort, so the sensor current stays on
//!   between runs and a second arm costs nothing.
//! - `start` and `stop` mark where a run begins and ends in that stream.
//!
//! `read_input`, `write_drive`, `stop` and `emergency_stop` touch no socket, and nor does
//! `start` without an output. A thread does that ([`crate::link`]), and what waits does so
//! on memory alone, for a time it sets. With an output `start` sends the start command and
//! waits for its answer, before the run's first tick.
//!
//! Outputs can be driven, several on a module and on several modules, and only those whose
//! type and firmware have been measured ([`crate::shown`]). None has, so on a real module a
//! drive row is refused. With no drive row the generators are sent nothing. The outputs are
//! set up in `arm`, started together in `start` and stopped at the end of each run
//! ([`crate::output`]).
//!
//! What is written plays late: 18,000 samples are always on the module, 137 ms at
//! 131,072 S/s and 1.1 s at 16,384, and more waits here. All of it is in the lookahead the
//! caps state. A run that drives reads a little behind the module ([`crate::pace`]).

use crate::control_thread;
use crate::link::{put_back, reach, Link, Stream};
use crate::output::{Driven, Output, ABORT_TAPER_MS};
use crate::pace::Pace;
use crate::plan::{plan_from_table, plan_outputs, LanXiInput, LanXiOutput};
use crate::set::{wait_for, Member, NotYet, Sync};
use crate::shown::EMULATED_TYPE;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::iepe_settle::{
    IepeSettle, SettleChannel, SettleState, SETTLE_LIMIT_S, SETTLE_WINDOW_S,
};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ClockDomain, ConfiguredActual, HalError,
    InputRead, LoopOwner, OutputBufferContract, UnderrunPolicy,
};
use hertzforge_lanxi_proto::generator::{Generator, StreamedOutput, STREAM_RATES};
use hertzforge_lanxi_proto::{
    http, input_setup, Client, HttpError, ModuleInfo, ModuleState, Quality, Recorder, Refusal,
    Timeouts,
};
use serde_json::Value;
use std::net::{SocketAddr, SocketAddrV4, TcpStream};
use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::{Duration, Instant};

/// How long the backend waits, for what. The guide gives no figure for any of these;
/// the defaults were chosen here.
#[derive(Debug, Clone, Copy)]
pub struct Limits {
    /// For a connection, and for the whole of an answer. Some commands do their work
    /// before they answer (page 92).
    pub timeouts: Timeouts,
    /// How long an input may send no samples. The engine gives up on a silent run
    /// sooner; this one says which input it was.
    pub quiet: Duration,
    /// How long the IEPE inputs may take to settle, in seconds of samples.
    pub settle_s: f64,
    /// How long `open` waits for a set's clocks to lock. Short, because the modules go on
    /// locking after the refusal, and the next try finds them further on.
    pub lock: Duration,
    /// How long the inputs of a set may take to settle, and then to synchronize.
    pub sync: Duration,
    /// How long a running module of a set may not say whether it is still in step.
    pub unsure: Duration,
    /// For each try at the command that stops the output, which is sent until it is taken.
    pub stop: Timeouts,
}

impl Default for Limits {
    fn default() -> Self {
        Limits {
            timeouts: Timeouts {
                connect: Duration::from_secs(3),
                answer: Duration::from_secs(10),
            },
            quiet: Duration::from_secs(5),
            settle_s: SETTLE_LIMIT_S,
            lock: Duration::from_secs(20),
            sync: Duration::from_secs(10),
            unsure: Duration::from_secs(10),
            stop: Timeouts {
                connect: Duration::from_secs(1),
                answer: Duration::from_secs(2),
            },
        }
    }
}

/// Samples kept for a loop that falls behind, and the fewest: several of the longest
/// message there can be (32,767 samples).
const RING_S: f64 = 2.0;
const MIN_RING_FRAMES: usize = 131_072;
/// How long a read waits for a block, in blocks and at least.
const READ_WAIT_BLOCKS: f64 = 2.0;
const MIN_READ_WAIT_S: f64 = 0.010;
/// The most a module may send at a time, in blocks. The engine ends a run that has had no
/// samples for 4 blocks, so a module that sends that many at once is cut off between two
/// messages. This leaves it half of that for the network.
const MOST_AT_A_TIME_BLOCKS: usize = 2;
const READ_POLL: Duration = Duration::from_micros(500);
/// What this side sent the module may not have read yet, and it does not say. A start it
/// refuses is sent again after this.
const FILLING: Duration = Duration::from_millis(20);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum State {
    Closed,
    Open,
    Configured,
    Armed,
    Running,
    Stopped,
}

/// The modules that work alone, and cannot be in a set (page 3).
pub(crate) const ALONE: [&str; 2] = ["3676", "3677"];

/// The inputs of one module, or of several kept in step.
pub struct LanXiBackend {
    addrs: Vec<SocketAddrV4>,
    /// The first of a set is its PTP master.
    members: Vec<Member>,
    sync: Sync,
    physicals: Vec<String>,
    outputs: Vec<String>,
    limits: Limits,
    state: State,
    /// What each module said it is, at `open`.
    infos: Vec<ModuleInfo>,
    plan: Vec<LanXiInput>,
    /// In the order of the drive rows, which is a frame's.
    drives: Vec<LanXiOutput>,
    output: Option<Arc<Output>>,
    /// With an output: when each tick is due.
    pace: Option<Pace>,
    stop_drive: Vec<f32>,
    /// The output was left on by [`Backend::pause`], for the next run to go on from.
    held: bool,
    /// Each module's inputs, as it is told to set them.
    setups: Vec<Value>,
    rate: u32,
    /// What [`LanXiBackend::with_rate`] was given, 0 for nothing.
    asked_rate_hz: f64,
    block_frames: usize,
    link: Option<Link>,
    settled: bool,
    /// The next sample to read and the run's first, counted in the stream.
    pos: u64,
    base: u64,
    scratch: Vec<f64>,
    overloads: Vec<bool>,
    warnings: Vec<String>,
    /// Said once ([`control_thread::raise`]).
    class_refused: bool,
    faulted: bool,
}

/// The device id of the module at `addr`: its address, with the port when it is not the
/// module's own.
pub fn device_id(addr: SocketAddrV4) -> String {
    if addr.port() == http::PORT {
        addr.ip().to_string()
    } else {
        addr.to_string()
    }
}

/// A command's failure once the module has been spoken to.
fn failed(device: &str, doing: &str, e: HttpError) -> HalError {
    let text = format!("LAN-XI module at {device}, {doing}: {e}");
    match e {
        HttpError::Refused { .. } | HttpError::Malformed(_) => HalError::Io(text),
        _ => HalError::Disconnected(text),
    }
}

/// A step that `outputs` did not take.
fn not_done(device: &str, doing: &str, outputs: &[&LanXiOutput], why: &str) -> HalError {
    let numbers: Vec<&str> = outputs.iter().map(|o| o.physical.as_str()).collect();
    HalError::Io(format!(
        "LAN-XI module at {device}, {doing} output {}: {why}",
        numbers.join(", ")
    ))
}

/// Whether a start was refused because the module is not there yet (page 93), so that it
/// did not start. It may not have read its samples, and nothing else is worth asking for
/// twice.
fn not_ready(e: &HttpError) -> bool {
    matches!(
        e,
        HttpError::Refused {
            refusal: Refusal::WrongState | Refusal::StateOrLicense,
            ..
        }
    )
}

impl LanXiBackend {
    /// A backend for the module at `addr`. `physicals` are its inputs in the order of
    /// the table's rows, as `<device id>/ai<n>` with 1 the first ([`device_id`]).
    pub fn new(addr: SocketAddrV4, physicals: Vec<String>) -> Self {
        Self::with_limits(addr, physicals, Limits::default())
    }

    /// As [`new`](Self::new), with the limits stated.
    pub fn with_limits(addr: SocketAddrV4, physicals: Vec<String>, limits: Limits) -> Self {
        Self::for_set(vec![addr], physicals, Sync::default(), limits)
    }

    /// A backend for the modules at `addrs`, sampling as one. The first gives the others
    /// the time. With one address `sync` is not used, and the module is on its own.
    pub fn for_set(
        addrs: Vec<SocketAddrV4>,
        physicals: Vec<String>,
        sync: Sync,
        limits: Limits,
    ) -> Self {
        let member = |addr: &SocketAddrV4| Member {
            device: device_id(*addr),
            recorder: Recorder::new(Client::new(*addr, limits.timeouts)),
        };
        LanXiBackend {
            members: addrs.iter().map(member).collect(),
            addrs,
            sync,
            physicals,
            outputs: Vec::new(),
            limits,
            state: State::Closed,
            infos: Vec::new(),
            plan: Vec::new(),
            drives: Vec::new(),
            output: None,
            pace: None,
            stop_drive: Vec::new(),
            held: false,
            setups: Vec::new(),
            rate: 0,
            asked_rate_hz: 0.0,
            block_frames: 0,
            link: None,
            settled: false,
            pos: 0,
            base: 0,
            scratch: Vec::new(),
            overloads: Vec::new(),
            warnings: Vec::new(),
            class_refused: false,
            faulted: false,
        }
    }

    /// With the outputs the table's drive rows go to, as `<device id>/ao<n>` with 1 the
    /// first.
    pub fn with_outputs(mut self, outputs: Vec<String>) -> Self {
        self.outputs = outputs;
        self
    }

    /// With the rate a run is going to ask for. It is the rate the caps state until
    /// `configure` sets one: a controller reads them before that, to ask for the rate
    /// they state.
    pub fn with_rate(mut self, rate_hz: f64) -> Self {
        self.asked_rate_hz = rate_hz;
        self
    }

    /// Whether a module is an emulated one. Its runs are simulated ones.
    pub fn is_emulated(&self) -> bool {
        self.infos
            .iter()
            .any(|i| i.module.kind.number == EMULATED_TYPE)
    }

    /// The modules as they described themselves at `open`.
    pub fn infos(&self) -> &[ModuleInfo] {
        &self.infos
    }

    fn is_set(&self) -> bool {
        self.members.len() > 1
    }

    /// The modules with the master last, the order for all that readies or starts a set
    /// (pages 51 and 52), each with its place in the station.
    fn master_last(&self) -> impl Iterator<Item = (usize, &Member)> {
        let all = || self.members.iter().enumerate();
        all().skip(1).chain(all().take(1))
    }

    /// Put the clocks of a set in step and wait until every module says they are. A
    /// module that is set already is not set again, which would start its locking anew.
    fn lock_clocks(&self) -> Result<(), HalError> {
        for (k, m) in self.members.iter().enumerate() {
            let wanted = self.sync.mode(k == 0);
            if m.recorder.sync_mode().is_ok_and(|now| now.is(wanted)) {
                continue;
            }
            m.recorder
                .set_sync_mode(Some(wanted))
                .and_then(|done| reach(&m.recorder, done, &ModuleState::Idle))
                .map_err(|e| failed(&m.device, "setting how it keeps time", e))?;
        }
        wait_for(
            &self.members,
            |s| s.locked(),
            |s| &s.ptp_status,
            self.limits.lock,
        )
        .map_err(|e| match e {
            NotYet::Failed(device, e) => failed(&device, "waiting for its clock", e),
            NotYet::Late(said) => HalError::Io(format!(
                "the LAN-XI modules' clocks are not locked to each other yet: {said}. They \
                     go on locking by themselves, so try again in a minute. If they never lock, \
                     look at the network between them: they have to reach each other, and more \
                     than two frames need a switch set up for PTP"
            )),
        })
    }

    /// Open every module's recorder, or none.
    fn open_recorders(&self) -> Result<(), HalError> {
        let mut opened: Vec<&Member> = Vec::new();
        for (_, m) in self.master_last() {
            let did = m
                .recorder
                .open(!self.is_set())
                .and_then(|done| reach(&m.recorder, done, &ModuleState::RecorderOpened));
            if let Err(e) = did {
                for m in opened {
                    let _ = m.recorder.close();
                }
                return Err(failed(&m.device, "opening its recorder", e));
            }
            opened.push(m);
        }
        Ok(())
    }

    /// Set the outputs up, to be started by [`Backend::start`]. The recording is under way,
    /// which is the order the guide needs: none may start between this and the outputs'
    /// start (page 67).
    fn set_up_output(&mut self) -> Result<(), HalError> {
        let Some(output) = &self.output else {
            return Ok(());
        };
        let mut sockets: Vec<Option<TcpStream>> = self.drives.iter().map(|_| None).collect();
        for (k, driven) in output.modules().iter().enumerate() {
            let on: Vec<&LanXiOutput> = output.on_module(k).collect();
            let failed = |doing: &str, why: String| not_done(&driven.device, doing, &on, &why);
            let numbers: Vec<u32> = on.iter().map(|d| d.number).collect();
            let addr = self.addrs[driven.module];
            let generator = Generator::new(Client::new(addr, self.limits.timeouts));
            let _ = generator
                .prepare(&numbers)
                .map_err(|e| failed("readying", e.to_string()))?;
            let setups: Vec<StreamedOutput> = on
                .iter()
                .map(|d| StreamedOutput {
                    number: d.number,
                    gain: d.shown.gain,
                    rate: self.rate,
                })
                .collect();
            let ports = generator
                .set_up(&setups)
                .map_err(|e| failed("setting up", e.to_string()))?;
            for (d, at) in on.iter().zip(ports) {
                let addr = SocketAddr::from((*addr.ip(), at.port));
                let socket = TcpStream::connect_timeout(&addr, self.limits.timeouts.connect)
                    .and_then(|s| {
                        s.set_nodelay(true)?;
                        s.set_nonblocking(true)?;
                        Ok(s)
                    })
                    .map_err(|e| failed("connecting to", e.to_string()))?;
                let row = self.drives.iter().position(|own| own == *d);
                sockets[row.unwrap_or(0)] = Some(socket);
            }
        }
        output.connect(sockets.into_iter().flatten().collect());
        Ok(())
    }

    /// Play what has been written, from its first frame. The input frame at which the
    /// command was sent: the first frame came out then or a little later.
    ///
    /// One command starts every output of a module in sync. In a set each module is sent
    /// it, the master last, and none starts before the command to the master that follows
    /// (page 67). It is needed however few of the set's modules have an output.
    fn start_output(&self, output: &Output) -> Result<u64, HalError> {
        let link = self.link.as_ref().ok_or(HalError::NotConnected)?;
        let all: Vec<&LanXiOutput> = self.drives.iter().collect();
        let master = &self.members[0].device;
        output
            .fill(self.limits.quiet)
            .map_err(|why| not_done(master, "filling", &all, &why))?;
        let until = Instant::now() + self.limits.quiet;
        let at =
            |module: usize| Generator::new(Client::new(self.addrs[module], self.limits.timeouts));
        let start = |k: usize| {
            let numbers: Vec<u32> = output.on_module(k).map(|d| d.number).collect();
            at(output.modules()[k].module).start(&numbers)
        };
        if self.is_set() {
            for (k, driven) in output.modules().iter().enumerate() {
                let on: Vec<&LanXiOutput> = output.on_module(k).collect();
                let failed = |why: String| not_done(&driven.device, "starting", &on, &why);
                while let Err(e) = output.send_start(None, || start(k)).map_err(failed)? {
                    if !not_ready(&e) || Instant::now() > until {
                        return Err(failed(e.to_string()));
                    }
                    std::thread::sleep(FILLING);
                }
            }
        }
        let failed = |why: String| not_done(master, "starting", &all, &why);
        loop {
            let from = link.shared.ring.complete();
            let sent = Instant::now();
            let done = output.send_start(Some(from), || {
                if self.is_set() {
                    at(0).apply()
                } else {
                    start(0)
                }
            });
            match done.map_err(failed)? {
                Ok(_) => {
                    let took = sent.elapsed();
                    output.started(took).map_err(failed)?;
                    // The time an abort takes is worked out from this one.
                    let most = output.start_within();
                    if took > most {
                        return Err(failed(format!(
                            "it took {:.0} ms to answer, and {:.0} ms is the most it was \
                             measured at",
                            1e3 * took.as_secs_f64(),
                            1e3 * most.as_secs_f64()
                        )));
                    }
                    return Ok(from);
                }
                Err(e) if not_ready(&e) && Instant::now() < until => {
                    output.not_started();
                    std::thread::sleep(FILLING);
                }
                Err(e) => return Err(failed(e.to_string())),
            }
        }
    }

    /// Arm a run that goes on from a pause. The outputs are on, so nothing is set up.
    fn arm_held(&mut self) -> Result<(), HalError> {
        let paused = self.output.as_ref().is_some_and(|o| o.is_paused());
        if let Some(l) = self.link.as_ref().filter(|l| paused && !l.ending()) {
            self.pos = l.shared.ring.complete();
            if self.ready().is_ok() {
                self.state = State::Armed;
                return Ok(());
            }
        }
        // Started again, it would be heard after another time than the run has measured.
        let why = self.ready().err().map(|e| format!(": {e}"));
        self.faulted = true;
        self.held = false;
        if let Some(o) = &self.output {
            o.abort();
        }
        Err(HalError::Io(format!(
            "a LAN-XI output was stopped between two plays, and how late the next is heard is \
             not known; start the run again{}",
            why.unwrap_or_default()
        )))
    }

    /// Go on from a pause, and wait until the first sample is due. The input frame it is
    /// due at.
    fn resume_output(&mut self, output: &Output) -> Result<u64, HalError> {
        let first = output
            .resume()
            .map_err(|why| HalError::Io(format!("starting the LAN-XI output: {why}")))?;
        self.pos = self
            .link
            .as_ref()
            .ok_or(HalError::NotConnected)?
            .shared
            .ring
            .complete();
        let left = first.saturating_sub(self.pos);
        let limit = Duration::from_secs_f64(left as f64 / f64::from(self.rate)) + self.limits.quiet;
        if self.wait_for(left, limit)? < left {
            return Err(HalError::Io("the LAN-XI module sends no samples".into()));
        }
        Ok(first)
    }

    /// Wait for the output to be off, and say so if it is not.
    fn output_ends(&mut self, output: &Output, limit: Duration) -> Result<(), HalError> {
        output.wait_off(limit).map_err(|why| {
            self.faulted = true;
            HalError::Io(format!(
                "a LAN-XI output has not been stopped: {why}. It is being sent silence, and told \
                 again"
            ))
        })
    }

    /// The longest one try at the stop command takes.
    fn one_try(&self) -> Duration {
        self.limits.stop.connect + self.limits.stop.answer
    }

    /// The inputs as configured.
    pub fn plan(&self) -> &[LanXiInput] {
        &self.plan
    }

    /// End the recording, if there is one, and put the module back.
    fn end_recording(&mut self) {
        self.settled = false;
        if let Some(Err(why)) = self.link.take().map(Link::join) {
            self.warnings.push(format!(
                "a LAN-XI module may still be recording, with its sensor currents on: {why}"
            ));
        }
    }

    /// Set the inputs of every module and bring those of a set in step.
    fn set_inputs(&self) -> Result<(), HalError> {
        for (k, m) in self.master_last() {
            let r = &m.recorder;
            r.create()
                .and_then(|done| reach(r, done, &ModuleState::RecorderConfiguring))
                .map_err(|e| failed(&m.device, "making a setup", e))?;
            let next = if self.is_set() {
                ModuleState::RecorderConfiguring
            } else {
                ModuleState::RecorderStreaming
            };
            r.set_inputs(&self.setups[k])
                .and_then(|done| reach(r, done, &next))
                .map_err(|e| failed(&m.device, "setting its inputs", e))?;
        }
        if !self.is_set() {
            return Ok(());
        }
        let late = |what: &'static str| {
            move |e| match e {
                NotYet::Failed(device, e) => failed(&device, "waiting for its inputs", e),
                NotYet::Late(said) => {
                    HalError::Io(format!("the LAN-XI modules' inputs did not {what}: {said}"))
                }
            }
        };
        let limit = self.limits.sync;
        wait_for(&self.members, |s| s.settled(), |s| &s.input_status, limit)
            .map_err(late("settle"))?;
        // A module that waits for the master answers before it is done (page 92), so
        // what each says is asked once all of them have been told.
        for (_, m) in self.master_last() {
            let _ = m
                .recorder
                .synchronize()
                .map_err(|e| failed(&m.device, "synchronizing its inputs", e))?;
        }
        wait_for(
            &self.members,
            |s| s.synchronized(),
            |s| &s.input_status,
            limit,
        )
        .map_err(late("synchronize"))?;
        for (_, m) in self.master_last() {
            let r = &m.recorder;
            r.start_streaming()
                .and_then(|done| reach(r, done, &ModuleState::RecorderStreaming))
                .map_err(|e| failed(&m.device, "starting its streaming", e))?;
        }
        Ok(())
    }

    /// Connect to the stream of every input, in the order of the rows.
    fn connect(&self) -> Result<Vec<Stream>, HalError> {
        let mut streams: Vec<Option<Stream>> = self.plan.iter().map(|_| None).collect();
        for (module, m) in self.members.iter().enumerate() {
            let ports = m
                .recorder
                .stream_ports()
                .map_err(|e| failed(&m.device, "asking for its streams", e))?;
            // The ports come in the order of the inputs on the module (page 48), and the
            // rows may be in another.
            let mut order: Vec<usize> = (0..self.plan.len())
                .filter(|k| self.plan[*k].module == module)
                .collect();
            order.sort_by_key(|k| self.plan[*k].setup.channel);
            if ports.len() != order.len() {
                return Err(HalError::Io(format!(
                    "the LAN-XI module at {} gave {} streams for {} inputs",
                    m.device,
                    ports.len(),
                    order.len()
                )));
            }
            for (port, k) in ports.into_iter().zip(order) {
                let name = self.plan[k].physical.clone();
                let addr = SocketAddr::from((*self.addrs[module].ip(), port));
                let socket = TcpStream::connect_timeout(&addr, self.limits.timeouts.connect)
                    .map_err(|e| {
                        HalError::Disconnected(format!(
                            "no connection to the stream of {name}: {e}"
                        ))
                    })?;
                streams[k] = Some(Stream {
                    socket,
                    name,
                    range_v: self.plan[k].range_v,
                });
            }
        }
        Ok(streams.into_iter().flatten().collect())
    }

    /// Set the inputs, connect to their streams and start.
    fn begin_recording(&mut self) -> Result<(), HalError> {
        self.set_inputs()?;
        let streams = self.connect()?;
        let mut told = Vec::new();
        for (_, m) in self.master_last() {
            let done = m
                .recorder
                .start()
                .map_err(|e| failed(&m.device, "starting", e))?;
            told.push((m, done));
        }
        // The master's start is the others', so none is waited for before it.
        for (m, done) in told {
            reach(&m.recorder, done, &ModuleState::RecorderRecording)
                .map_err(|e| failed(&m.device, "starting", e))?;
        }
        let frames = ((RING_S * f64::from(self.rate)) as usize)
            .max(8 * self.block_frames)
            .max(MIN_RING_FRAMES);
        let link = Link::spawn(
            self.members.clone(),
            streams,
            self.rate,
            frames,
            self.limits.quiet,
            self.limits.unsure,
            self.output.clone(),
        )
        .map_err(|e| HalError::Io(format!("no thread for the LAN-XI streams: {e}")))?;
        self.link = Some(link);
        self.pos = 0;
        Ok(())
    }

    /// Frames ready to read, or why there will be no more.
    pub(crate) fn ready(&self) -> Result<u64, HalError> {
        let shared = &self.link.as_ref().ok_or(HalError::NotConnected)?.shared;
        match shared.fault.get() {
            Some(f) => Err(f.into()),
            None => Ok(shared.ring.complete().saturating_sub(self.pos)),
        }
    }

    /// Take `frames` frames into `scratch`, in volts.
    fn take(&mut self, frames: usize) -> Result<(), HalError> {
        let shared = &self.link.as_ref().ok_or(HalError::NotConnected)?.shared;
        shared
            .ring
            .copy(self.pos, frames, &mut self.scratch)
            .map_err(|_| {
                HalError::Io(
                    "LAN-XI input overrun: samples were overwritten before they were read".into(),
                )
            })?;
        self.pos += frames as u64;
        Ok(())
    }

    /// Wait for a block that is due ([`crate::pace`]) and here, for no longer than `limit`
    /// after it is due.
    fn wait_for_tick(&mut self, want: u64, limit: Duration) -> Result<u64, HalError> {
        let Some(mut pace) = self.pace.take() else {
            return self.wait_for(want, limit);
        };
        if !control_thread::raise() && !self.class_refused {
            self.class_refused = true;
            self.warnings.push(
                "macOS refused the class asked for the thread that drives: a busy Mac may stop \
                 the run"
                    .into(),
            );
        }
        let tick = loop {
            let ready = match self.ready() {
                Ok(n) => n,
                Err(e) => break Err(e),
            };
            let now = Instant::now();
            pace.arrived(self.pos + ready, now);
            let due = pace.due(self.pos + want);
            if (ready >= want && now >= due) || now >= due + limit {
                break Ok(ready);
            }
            std::thread::sleep(READ_POLL);
        };
        self.pace = Some(pace);
        tick
    }

    /// Wait for `want` frames, no longer than `limit`. On memory, never on a socket.
    fn wait_for(&self, want: u64, limit: Duration) -> Result<u64, HalError> {
        let until = Instant::now() + limit;
        loop {
            let ready = self.ready()?;
            if ready >= want || Instant::now() >= until {
                return Ok(ready);
            }
            std::thread::sleep(READ_POLL);
        }
    }

    /// Refuse a module that sends so many samples at a time that the loop would take the
    /// wait for the next ones for a lost stream. How many it sends is not in the guide.
    fn often_enough(&self) -> Result<(), HalError> {
        let shared = &self.link.as_ref().ok_or(HalError::NotConnected)?.shared;
        let sent = shared.at_a_time.load(Ordering::Relaxed);
        if sent <= MOST_AT_A_TIME_BLOCKS * self.block_frames {
            return Ok(());
        }
        Err(HalError::Config(format!(
            "a LAN-XI module sends {sent} samples at a time, one message every {:.0} ms at {} \
             Hz. The run reads {} at a time and would take that wait for a lost stream. Use a \
             higher sample rate",
            1e3 * sent as f64 / f64::from(self.rate),
            self.rate,
            self.block_frames
        )))
    }

    /// Hold the arm until every IEPE input has settled.
    fn settle(&mut self) -> Result<(), HalError> {
        let channels: Vec<SettleChannel> = self
            .plan
            .iter()
            .enumerate()
            .filter(|(_, i)| i.iepe)
            .map(|(column, i)| SettleChannel {
                physical: i.physical.clone(),
                table_index: Some(i.row),
                column,
                range_v: i.full_scale_v(),
            })
            .collect();
        if channels.is_empty() || self.settled {
            return Ok(());
        }
        let mut settle = IepeSettle::with_times(
            channels,
            self.plan.len(),
            f64::from(self.rate),
            SETTLE_WINDOW_S,
            self.limits.settle_s,
        );
        let until = Instant::now() + Duration::from_secs_f64(self.limits.settle_s + 5.0);
        let outcome = loop {
            let ready = self.wait_for(1, Duration::from_millis(100))?;
            if ready > 0 {
                let n = ready.min(self.block_frames as u64) as usize;
                self.take(n)?;
                match settle.feed(&self.scratch, n) {
                    SettleState::Pending => {}
                    SettleState::Settled => break Ok(()),
                    SettleState::TimedOut => break Err(HalError::Config(settle.refusal())),
                }
            }
            if Instant::now() > until {
                break Err(HalError::Io(format!(
                    "the LAN-XI inputs gave only {:.2} s of samples in {:.0} s of settling",
                    settle.elapsed_s(),
                    self.limits.settle_s + 5.0
                )));
            }
        };
        self.warnings.extend(settle.report());
        self.settled = outcome.is_ok();
        outcome
    }

    /// Latch each input's overload, from its samples and from the module's own flags.
    fn latch_overloads(&mut self, block: &[f32], flags: &[Quality]) {
        let before = self.overloads.clone();
        let full_scale: Vec<f64> = self.plan.iter().map(|i| i.max_eu).collect();
        hertzforge_hal::mark_overloads(block, &full_scale, &mut self.overloads);
        for (k, i) in self.plan.iter().enumerate() {
            let said = match flags[k] {
                q if q.invalid() => {
                    Some("the module calls it invalid: a cable fault or an overload")
                }
                q if q.clipped() => Some("the module says it was clipped"),
                _ => None,
            };
            self.overloads[k] |= said.is_some();
            if self.overloads[k] && !before[k] {
                let why = said.map(String::from).unwrap_or_else(|| {
                    format!(
                        "a sample reached {:.0} % of its +/-{} full scale",
                        hertzforge_hal::INPUT_OVERLOAD_FRACTION * 100.0,
                        i.max_eu
                    )
                });
                self.warnings
                    .push(format!("input overload on {}: {why}", i.physical));
            }
        }
    }
}

impl Backend for LanXiBackend {
    fn caps(&self) -> Caps {
        Caps {
            loop_owner: LoopOwner::HostClosesLoop,
            native_modes: vec![],
            // Of the output against the inputs. An output is planned only where a loopback
            // has shown it, and with none there is nothing to say.
            clock: match self.output {
                Some(_) => ClockDomain::Shared,
                None => ClockDomain::Unknown,
            },
            max_input_channels: self.plan.len() as u32,
            max_output_channels: self.drives.len() as u32,
            abort_latency_bound: self.output.as_ref().map(|o| o.abort_bound()),
            output_buffer: self.output.as_ref().map(|o| OutputBufferContract {
                min_lookahead_frames: o.lookahead() as u32,
                underrun_policy: UnderrunPolicy::RampDownThenAbort,
            }),
            sample_rate_hz: match self.rate {
                0 => self.asked_rate_hz,
                set => f64::from(set),
            },
            delegated_response_observable: false,
            clock_groups: vec![],
        }
    }

    fn open(&mut self) -> Result<(), HalError> {
        if self.state != State::Closed {
            return Err(HalError::Config(format!(
                "open() requires Closed state, was {:?}",
                self.state
            )));
        }
        let mut infos = Vec::new();
        for (m, addr) in self.members.iter().zip(&self.addrs) {
            let info = m
                .recorder
                .info()
                .map_err(|e| HalError::Io(format!("no LAN-XI module answers at {addr}: {e}")))?;
            if info.module_state != ModuleState::Idle {
                return Err(HalError::Io(format!(
                    "the LAN-XI module at {addr} is in the state {:?}, so another client has it, \
                     or a run that ended badly. Close that client, or turn the module off and on",
                    info.module_state
                )));
            }
            let kind = info.module.kind.number.as_str();
            if self.is_set() && ALONE.contains(&kind) {
                return Err(HalError::Config(format!(
                    "the LAN-XI module at {addr} is a type {kind}, which works alone and cannot \
                     be kept in step with others"
                )));
            }
            infos.push(info);
        }
        if self.is_set() {
            self.lock_clocks()?;
        } else if let Some(m) = self.members.first() {
            // One left in a set would wait for that set's master.
            if m.recorder.sync_mode().is_ok_and(|now| now.uses_ptp()) {
                m.recorder
                    .set_sync_mode(None)
                    .and_then(|done| reach(&m.recorder, done, &ModuleState::Idle))
                    .map_err(|e| failed(&m.device, "taking it out of its set", e))?;
            }
        }
        self.open_recorders()?;
        self.infos = infos;
        self.state = State::Open;
        self.faulted = false;
        Ok(())
    }

    fn close(&mut self) -> Result<(), HalError> {
        if self.state == State::Closed {
            return Ok(());
        }
        // A run that nobody stopped is stopped here, with its taper.
        if let Err(e) = self.stop() {
            self.warnings.push(e.to_string());
        }
        self.end_recording();
        self.state = State::Closed;
        // Each is closed whether or not the one before it was.
        let mut closed = Ok(());
        for m in &self.members {
            let r = &m.recorder;
            let did = r
                .close()
                .and_then(|done| reach(r, done, &ModuleState::Idle))
                .map_err(|e| failed(&m.device, "closing its recorder", e));
            closed = closed.and(did);
        }
        closed
    }

    fn take_warnings(&mut self) -> Vec<String> {
        std::mem::take(&mut self.warnings)
    }

    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        match self.state {
            State::Closed => return Err(HalError::NotConnected),
            State::Running => return Err(HalError::Config("configure() while running".into())),
            _ => {}
        }
        if acq.block_frames == 0 {
            return Err(HalError::Config("block_frames must be at least 1".into()));
        }
        table
            .validate()
            .map_err(|e| HalError::Config(format!("channel table invalid: {e}")))?;
        let names = self.members.iter().map(|m| m.device.as_str());
        let modules: Vec<_> = names.zip(&self.infos).collect();
        let plan = plan_from_table(table, &modules, &self.physicals)?;
        let drives = plan_outputs(table, &modules, &self.outputs)?;
        // A module runs at the rates it lists and no other, so a rate between them is
        // refused and never moved to the nearest.
        let mut rate = 0;
        for (device, info) in &modules {
            rate = info
                .supported_sample_rates
                .iter()
                .copied()
                .find(|r| f64::from(*r) == acq.requested_rate_hz)
                .ok_or_else(|| {
                    HalError::Config(format!(
                        "the LAN-XI module at {device} does not sample at {} Hz; its rates are \
                         {:?}",
                        acq.requested_rate_hz, info.supported_sample_rates
                    ))
                })?;
        }
        if let Some(d) = drives.first() {
            // The host resamples nothing, so the two have one rate.
            let rates = STREAM_RATES.map(|(r, _)| r);
            if !rates.contains(&rate) {
                return Err(HalError::Config(format!(
                    "channel-table row {}: a LAN-XI output does not play at {rate} Hz; its rates \
                     are {rates:?}",
                    d.row
                )));
            }
        }
        let mut setups = Vec::new();
        for (k, (m, info)) in self.members.iter().zip(&self.infos).enumerate() {
            let on_it = plan.iter().filter(|i| i.module == k);
            let inputs: Vec<_> = on_it.map(|i| i.setup.clone()).collect();
            let default = m
                .recorder
                .default_inputs()
                .map_err(|e| failed(&m.device, "reading its default setup", e))?;
            let setup = input_setup(&default, info, rate, &inputs)
                .map_err(|e| HalError::Config(e.to_string()))?;
            setups.push(setup);
        }
        self.end_recording();
        self.overloads = vec![false; plan.len()];
        self.plan = plan;
        self.setups = setups;
        self.rate = rate;
        self.block_frames = acq.block_frames;
        // The master of a set last, as all that readies or starts one is sent.
        let driven: Vec<Driven> = self
            .master_last()
            .filter(|(k, _)| drives.iter().any(|d| d.module == *k))
            .map(|(module, m)| Driven {
                device: m.device.clone(),
                module,
                generator: Generator::new(Client::new(self.addrs[module], self.limits.stop)),
            })
            .collect();
        self.output = (!drives.is_empty())
            .then(|| Arc::new(Output::new(driven, drives.clone(), rate, acq.block_frames)));
        self.drives = drives;
        self.stop_drive.clear();
        self.state = State::Configured;
        Ok(ConfiguredActual {
            actual_rate_hz: f64::from(rate),
            block_frames: self.block_frames,
            // Not measured, and not in the guide.
            group_delay_frames: None,
        })
    }

    fn arm(&mut self) -> Result<(), HalError> {
        if !matches!(self.state, State::Configured | State::Stopped) {
            return Err(HalError::Config(format!(
                "arm() requires Configured or Stopped, was {:?}",
                self.state
            )));
        }
        self.stop_drive.clear();
        if self.held {
            return self.arm_held();
        }
        let on = self.output.as_ref().is_some_and(|o| !o.is_off());
        // A stream that ended since the last run, by a fault or an abort, begins anew.
        let ending = on || self.link.as_ref().is_some_and(Link::ending);
        if ending || self.ready().is_err() {
            self.end_recording();
            if self.output.as_ref().is_some_and(|o| !o.is_off()) {
                return Err(HalError::Io(
                    "a LAN-XI output of the last run has not been stopped; turn its module off and \
                     on"
                        .into(),
                ));
            }
            self.faulted = false;
        }
        // What came between runs is nobody's. The arm waits for samples newer than this,
        // so a stream that has just gone quiet is not taken for a live one.
        if let Some(l) = &self.link {
            self.pos = l.shared.ring.complete();
        }
        let begun = if self.link.is_some() {
            Ok(())
        } else {
            self.begin_recording()
        };
        let armed = begun.and_then(|()| {
            // Samples from every input: they flow, and they begin together.
            let wait = self.limits.quiet + Duration::from_secs(1);
            if self.wait_for(1, wait)? == 0 {
                return Err(HalError::Io("the LAN-XI module sends no samples".into()));
            }
            self.often_enough()?;
            self.settle()
        });
        // Nothing drives while the sensors settle.
        let armed = armed.and_then(|()| self.set_up_output());
        if let Err(e) = armed {
            if self.link.is_some() {
                self.end_recording();
            } else if let Err(why) = put_back(&self.members) {
                self.warnings
                    .push(format!("a LAN-XI module was left as it was: {why}"));
            }
            return Err(e);
        }
        self.state = State::Armed;
        Ok(())
    }

    fn start(&mut self) -> Result<(), HalError> {
        if self.state != State::Armed {
            return Err(HalError::Config(format!(
                "start() requires Armed, was {:?}",
                self.state
            )));
        }
        self.ready()?;
        let first = match self.output.clone() {
            Some(o) if self.held => Some(self.resume_output(&o).inspect_err(|_| {
                self.faulted = true;
                self.held = false;
                o.abort();
            })?),
            // A start that failed may have started it all the same.
            Some(o) => Some(self.start_output(&o).map_err(|e| {
                self.faulted = true;
                o.abort();
                // What ended it says more.
                self.ready().err().unwrap_or(e)
            })?),
            None => None,
        };
        let shared = &self.link.as_ref().ok_or(HalError::NotConnected)?.shared;
        // The run's first frame is the next one, or the one the output was started at.
        // What came before is nobody's.
        self.pos = first.unwrap_or_else(|| shared.ring.complete());
        self.base = self.pos;
        self.pace = first.map(|_| Pace::new(f64::from(self.rate), self.block_frames));
        // A flag raised and gone before the run is not the run's. One that is still up
        // is, and the module will not say it again.
        for (now, seen) in shared.flags.iter().zip(&shared.flagged) {
            seen.store(now.load(Ordering::Relaxed), Ordering::Relaxed);
        }
        self.state = State::Running;
        Ok(())
    }

    fn pause(&mut self) -> Result<bool, HalError> {
        if self.state == State::Stopped {
            return Ok(self.held);
        }
        let Some(output) = self.output.clone().filter(|_| self.state == State::Running) else {
            self.stop()?;
            return Ok(false);
        };
        let Some(taper) = output.pause() else {
            self.stop()?;
            // It had ended before the pause, and a stop is not what ended it.
            return match self.ready() {
                Ok(_) => Ok(false),
                Err(fault) => {
                    self.faulted = true;
                    Err(fault)
                }
            };
        };
        self.state = State::Stopped;
        self.stop_drive.extend(taper);
        output
            .wait_paused(output.plays_for() + self.limits.quiet)
            .map_err(|why| {
                self.faulted = true;
                self.held = false;
                output.abort();
                // What ended it says more.
                let fault = self.ready().err();
                fault.unwrap_or_else(|| HalError::Io(format!("pausing the LAN-XI output: {why}")))
            })?;
        self.held = true;
        Ok(true)
    }

    fn stop(&mut self) -> Result<(), HalError> {
        if !matches!(self.state, State::Running | State::Armed) && !self.held {
            return Ok(());
        }
        self.held = false;
        self.state = State::Stopped;
        let Some(output) = self.output.clone().filter(|o| !o.is_off()) else {
            return Ok(());
        };
        self.stop_drive.extend(output.end());
        let limit = output.plays_for() + output.abort_bound() + self.one_try();
        self.output_ends(&output, limit).inspect_err(|_| {
            output.abort();
        })
    }

    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        match self.state {
            State::Running => {}
            State::Stopped => return Ok(InputRead::Ended),
            _ => return Err(HalError::NotConnected),
        }
        let width = self.plan.len();
        let want = (out.len() / width).min(self.block_frames);
        if want == 0 {
            return Err(HalError::Config(format!(
                "read_input buffer holds {} samples, less than one {width}-channel frame",
                out.len()
            )));
        }
        let wait = (READ_WAIT_BLOCKS * want as f64 / f64::from(self.rate)).max(MIN_READ_WAIT_S);
        let got = self
            .wait_for_tick(want as u64, Duration::from_secs_f64(wait))
            .and_then(|ready| {
                let n = (ready as usize).min(want);
                self.take(n).map(|()| n)
            });
        let n = match got {
            Ok(n) => n,
            Err(e) => {
                self.faulted = true;
                return Err(e);
            }
        };
        let flags: Vec<Quality> = self
            .link
            .as_ref()
            .map(|l| {
                let take = |f: &std::sync::atomic::AtomicI16| Quality(f.swap(0, Ordering::Relaxed));
                l.shared.flagged.iter().map(take).collect()
            })
            .ok_or(HalError::NotConnected)?;
        for (frame, volts) in out.chunks_mut(width).zip(self.scratch.chunks(width)) {
            for ((eu, v), i) in frame.iter_mut().zip(volts).zip(&self.plan) {
                *eu = i.to_eu(*v) as f32;
            }
        }
        self.latch_overloads(&out[..n * width], &flags);
        Ok(if n == 0 {
            InputRead::NoDataYet
        } else {
            InputRead::Frames(n)
        })
    }

    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let Some(output) = &self.output else {
            return Err(HalError::Unsupported("no drive row is configured"));
        };
        if !matches!(self.state, State::Armed | State::Running) {
            return Err(HalError::Config(format!(
                "write_drive() requires Armed or Running, was {:?}",
                self.state
            )));
        }
        if let Err(e) = self.ready() {
            self.faulted = true;
            return Err(e);
        }
        if output.rested() && !drive.is_empty() {
            self.faulted = true;
            output.abort();
            return Err(HalError::Io(
                "the LAN-XI output: drive underrun: the drive had run out at zero, and more of \
                 it came after"
                    .into(),
            ));
        }
        let (n, held) = output.write(drive);
        for (d, held) in self.drives.iter().zip(held).filter(|(_, held)| *held > 0) {
            self.warnings.push(format!(
                "{held} drive sample(s) past the +/-{} V limit of row {} were held to it",
                d.ceiling_v, d.row
            ));
        }
        Ok(n)
    }

    fn output_space(&mut self) -> Option<usize> {
        let output = self.output.as_ref()?;
        Some(if self.ready().is_ok() {
            output.free()
        } else {
            0
        })
    }

    fn take_stop_drive(&mut self) -> Vec<f32> {
        std::mem::take(&mut self.stop_drive)
    }

    /// The lookahead is a quarter of a second or more, and waits here and on the module.
    fn reserve_frames(&self) -> usize {
        (f64::from(self.rate) * ABORT_TAPER_MS / 1000.0).ceil() as usize
    }

    fn output_step_v(&self) -> Option<f64> {
        self.output.as_ref().map(|o| o.step_v())
    }

    fn input_overloads(&mut self) -> Vec<bool> {
        self.overloads.clone()
    }

    fn poll_status(&mut self) -> BackendStatus {
        let read = self.pos - self.base;
        let devices: Vec<&str> = self.members.iter().map(|m| m.device.as_str()).collect();
        let mut message = format!(
            "{:?}; LAN-XI {}; {} Hz; {} inputs; {read} frames read",
            self.state,
            devices.join(", "),
            self.rate,
            self.plan.len()
        );
        if let Some(o) = &self.output {
            let is = if o.is_off() { "off" } else { "on" };
            let all: Vec<&str> = self.drives.iter().map(|d| d.physical.as_str()).collect();
            message.push_str(&format!("; output {} {is}", all.join(", ")));
        }
        if self.is_emulated() {
            message.push_str("; EMULATED");
        }
        let over: Vec<&str> = self
            .plan
            .iter()
            .zip(&self.overloads)
            .filter(|(_, o)| **o)
            .map(|(i, _)| i.physical.as_str())
            .collect();
        if !over.is_empty() {
            message.push_str(&format!("; INPUT OVERLOAD on {}", over.join(", ")));
        }
        let fault = self.link.as_ref().and_then(|l| l.shared.fault.get());
        if let Some(f) = fault {
            message.push_str(&format!("; {}", HalError::from(f)));
        }
        BackendStatus {
            connected: self.state != State::Closed,
            faulted: self.faulted || fault.is_some(),
            message,
            sample_counter: read,
            epoch: 0,
        }
    }

    /// Bring every output to zero and end the recording. Only they are waited for, on
    /// memory: other threads speak to the modules.
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.held = false;
        let output = self.output.clone().filter(|o| !o.is_off());
        if let Some(o) = &output {
            self.stop_drive.extend(o.abort());
        }
        if let Some(l) = &self.link {
            l.end();
        }
        if matches!(self.state, State::Running | State::Armed) {
            self.state = State::Stopped;
        }
        match output {
            Some(o) => self.output_ends(&o, o.abort_bound() + self.one_try()),
            None => Ok(()),
        }
    }
}

impl Drop for LanXiBackend {
    fn drop(&mut self) {
        let _ = self.close();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Emulator, EmulatorParams, GeneratorParams};
    use hertzforge_channel_table::{Channel, ChannelRole, Interface};

    /// One emulated module with its output at 1 V on its input, and the run on it.
    fn driving() -> (Emulator, LanXiBackend) {
        let e = Emulator::start(EmulatorParams {
            outputs: 1,
            generator: Some(GeneratorParams::default()),
            ..EmulatorParams::default()
        })
        .unwrap();
        let device = device_id(e.addr());
        let mut b = LanXiBackend::new(e.addr(), vec![format!("{device}/ai1")])
            .with_outputs(vec![format!("{device}/ao1")]);
        let row = |index, role| {
            let mut c = Channel::new(index);
            c.role = role;
            c.interface = Interface::SingleEnded;
            c.sensitivity_mv_per_eu = 1000.0;
            c.range_max = 2.0;
            c
        };
        let table = ChannelTable {
            channels: vec![row(1, ChannelRole::Control), row(2, ChannelRole::Drive)],
            ..ChannelTable::default()
        };
        b.open().unwrap();
        b.configure(&table, &AcquisitionConfig::new(65_536.0, 512))
            .unwrap();
        b.arm().unwrap();
        let space = b.output_space().unwrap();
        b.write_drive(&vec![1.0; space]).unwrap();
        b.start().unwrap();
        (e, b)
    }

    /// The loop's thread gets the class that wakes it on time, and only where the loop
    /// drives. What the class is worth is in [`crate::control_thread`].
    ///
    /// RED-MUTATION: take the call to `raise` out of `wait_for_tick`, and this reds.
    #[cfg(target_os = "macos")]
    #[test]
    fn the_thread_that_drives_is_woken_on_time() {
        let raised = |read: bool| {
            let ran = std::thread::spawn(move || {
                let (_e, mut b) = driving();
                if read {
                    b.read_input(&mut [0.0; 512]).unwrap();
                }
                assert!(b.take_warnings().is_empty());
                crate::control_thread::raised()
            });
            ran.join().unwrap()
        };
        assert_eq!((raised(false), raised(true)), (false, true));
    }

    /// The thread that sends the drive has failed with the output on. Nobody has to notice
    /// for it to be stopped.
    ///
    /// RED-MUTATION: take `catch_unwind` or the call to `silence` out of `Link::spawn`.
    #[test]
    fn a_socket_thread_that_panics_stops_the_output_first() {
        let (e, mut b) = driving();
        let until = Instant::now() + Duration::from_secs(10);
        let wait = |what: &str, there: &dyn Fn() -> bool| {
            while !there() {
                assert!(Instant::now() < until, "{what}");
                std::thread::sleep(Duration::from_millis(1));
            }
        };
        wait("it never drove", &|| {
            e.output().last().is_some_and(|v| *v > 0.9)
        });
        let link = b.link.as_ref().unwrap();
        link.shared.panic.store(true, Ordering::Relaxed);
        wait("still on", &|| e.output().last() == Some(&0.0));
        let stopped = |c: &String| c.ends_with("generator/stop");
        wait("never told to stop", &|| e.commands().iter().any(stopped));
        let why = b.read_input(&mut [0.0; 512]).unwrap_err().to_string();
        assert!(why.contains("panicked"), "{why}");
    }
}
