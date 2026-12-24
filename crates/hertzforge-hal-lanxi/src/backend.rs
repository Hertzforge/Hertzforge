//! The [`Backend`] for the inputs of one LAN-XI module, or of several kept in step.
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
//! `start`, `read_input`, `stop` and `emergency_stop` touch no socket. A thread does
//! that ([`crate::link`]), and `read_input` waits, for a time it sets, on memory alone.
//!
//! There are no outputs. A drive row is refused, and nothing here sends a command to a
//! generator. The one thing in this crate that does is a test ([`crate::loopback`]).

use crate::link::{put_back, reach, Link, Stream};
use crate::plan::{plan_from_table, LanXiInput};
use crate::set::{wait_for, Member, NotYet, Sync};
use crate::shown::EMULATED_TYPE;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::iepe_settle::{
    IepeSettle, SettleChannel, SettleState, SETTLE_LIMIT_S, SETTLE_WINDOW_S,
};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ClockDomain, ConfiguredActual, HalError,
    InputRead, LoopOwner,
};
use hertzforge_lanxi_proto::{
    http, input_setup, Client, HttpError, ModuleInfo, ModuleState, Quality, Recorder, Timeouts,
};
use serde_json::Value;
use std::net::{SocketAddr, SocketAddrV4, TcpStream};
use std::sync::atomic::Ordering;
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
    limits: Limits,
    state: State,
    /// What each module said it is, at `open`.
    infos: Vec<ModuleInfo>,
    plan: Vec<LanXiInput>,
    /// Each module's inputs, as it is told to set them.
    setups: Vec<Value>,
    rate: u32,
    block_frames: usize,
    link: Option<Link>,
    settled: bool,
    /// The next sample to read and the run's first, counted in the stream.
    pos: u64,
    base: u64,
    scratch: Vec<f64>,
    overloads: Vec<bool>,
    warnings: Vec<String>,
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
            limits,
            state: State::Closed,
            infos: Vec::new(),
            plan: Vec::new(),
            setups: Vec::new(),
            rate: 0,
            block_frames: 0,
            link: None,
            settled: false,
            pos: 0,
            base: 0,
            scratch: Vec::new(),
            overloads: Vec::new(),
            warnings: Vec::new(),
            faulted: false,
        }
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
            // Not claimed until a loopback on the module shows it.
            clock: ClockDomain::Unknown,
            max_input_channels: self.plan.len() as u32,
            max_output_channels: 0,
            abort_latency_bound: None,
            output_buffer: None,
            sample_rate_hz: f64::from(self.rate),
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
        // A stream that ended since the last run, by a fault or an abort, begins anew.
        let ending = self.link.as_ref().is_some_and(Link::ending);
        if ending || self.ready().is_err() {
            self.end_recording();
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
        let shared = &self.link.as_ref().ok_or(HalError::NotConnected)?.shared;
        // The run's first frame is the next one. What came before is nobody's.
        self.pos = shared.ring.complete();
        self.base = self.pos;
        // A flag raised and gone before the run is not the run's. One that is still up
        // is, and the module will not say it again.
        for (now, seen) in shared.flags.iter().zip(&shared.flagged) {
            seen.store(now.load(Ordering::Relaxed), Ordering::Relaxed);
        }
        self.state = State::Running;
        Ok(())
    }

    fn stop(&mut self) -> Result<(), HalError> {
        if matches!(self.state, State::Running | State::Armed) {
            self.state = State::Stopped;
        }
        Ok(())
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
            .wait_for(want as u64, Duration::from_secs_f64(wait))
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

    fn write_drive(&mut self, _drive: &[f32]) -> Result<usize, HalError> {
        Err(HalError::Unsupported("this LAN-XI backend has no outputs"))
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

    /// End the recording. There is no output to bring down, so nothing is waited for:
    /// the socket thread stops the module.
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        if let Some(l) = &self.link {
            l.end();
        }
        self.stop()
    }
}

impl Drop for LanXiBackend {
    fn drop(&mut self) {
        let _ = self.close();
    }
}
