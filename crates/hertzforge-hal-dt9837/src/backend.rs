//! [`Dt9837Backend`]: `hertzforge_hal::Backend` over a DT9837A.
//!
//! # Lifecycle
//!
//! As the NI backend's: `Closed -> Open -> Configured -> Armed -> Running ->
//! Stopped`, with `arm` again from `Stopped`.
//!
//! - `open` loads the driver, finds the module the plan names, refuses any
//!   product but the DT9837A, sets each input's front end and learns the rate
//!   the module will actually run at.
//! - `configure` replans from the channel table and the new rate. A drive
//!   configuration is refused when the input and output would run at different
//!   rates, or below the output's 10 kHz minimum.
//! - `arm` starts the input scan and, when there are IEPE inputs, runs the
//!   shared IEPE settle gate on it with nothing driving. The input scan then
//!   runs until `configure`, `close` or an abort, so the settle runs once per
//!   input scan and the current never goes off between shots. The output's
//!   ring is made fresh, ready for the caller's prefill.
//! - `start` tops the output up with silence to the driver's lead plus the
//!   lookahead, skips the input to the present, and starts the output scan.
//!   The INPUT is therefore running first and the output starts second, the
//!   reverse of the NI backend: the input scan must run without a break from
//!   the IEPE settle through the run. Where the drive lands in the input is
//!   not assumed; it is measured from the readback at every start
//!   ([`Dt9837Backend::output_to_input_offset_frames`]).
//! - `stop` lets what is queued play, tapers from the last drive frame to zero
//!   over 250 ms, waits for the taper to reach the pin, then zeroes the
//!   buffer, stops the output scan and writes 0 V. `emergency_stop` does not
//!   play out the queue: it replaces the drive the library has not taken yet
//!   with a 25 ms taper starting 25 ms past the library's position, then does
//!   the same, and also stops the input scan.
//!
//! # Latency
//!
//! The library takes drive from the host's buffer well ahead of the pin (its
//! transfers in flight plus the module's FIFO: about 480 ms at 51.2 kHz).
//! Drive inside that lead is committed: neither a stop nor an abort can take it
//! back, so on a real card the abort latency is at least the lead, plus the
//! 25 ms splice margin and the 25 ms taper. That sum is the bound stated, for a
//! real card only at the rates its driver has been timed at
//! ([`DtDriver::abort_timed_hz`]).

use crate::clock::{self, ClockKey};
use crate::config::{plan_from_table, DtConfig, DtInterface, OUTPUT_RANGE_V};
use crate::driver::{Coupling, DtDriver, InputRange, InputScanSpec, InputSetup, ScanBuffer};
use crate::emulator::{Emulator, EmulatorParams, EMULATED_PREFIX, OUTPUT_MIN_HZ};
use crate::error::DtError;
use crate::offset::{self, OffsetMeter};
use crate::ring::{self, OutputRing, Service, Shared};
use crate::sensor_check::{self, SensorCheck, Verdict, Windows};
use crate::watched::Watched;
use crate::DriverChoice;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::iepe_settle::{
    IepeSettle, SettleChannel, SettleState, SETTLE_DRIFT_FRACTION, SETTLE_LIMIT_S,
};
use hertzforge_hal::{
    raised_cosine, AcquisitionConfig, Backend, BackendStatus, Caps, ClockDomain, ConfiguredActual,
    HalError, InputRead, LoopOwner, OutputBufferContract, UnderrunPolicy,
};
use std::sync::Arc;
use std::time::{Duration, Instant};

/// The controlled stop's taper, ms.
pub const CONTROLLED_STOP_RAMP_MS: f64 = 250.0;
/// The abort's taper, ms.
pub const ABORT_RAMP_MS: f64 = 25.0;
/// How far past the driver's position an abort's taper replaces the queued
/// drive: more than two of the library's 10 ms transfers, which it may take
/// while the taper is written.
pub const ABORT_SPLICE_MARGIN_S: f64 = 0.025;
/// The output's resolution: 24 bits over 20 V.
pub const OUTPUT_STEP_V: f64 = 2.0 * OUTPUT_RANGE_V / 16_777_216.0;
/// How long the two scans' counts are watched to place runs on a kept output:
/// more than four of the library's 10 ms transfers, by which both counts step.
pub const AHEAD_WATCH: Duration = Duration::from_millis(45);
/// The input ring holds at least this many seconds.
pub const INPUT_RING_S: f64 = 2.0;
/// The longest wait for a stop's taper to reach the pin.
pub const TAPER_WAIT_CAP: Duration = Duration::from_secs(3);

// A read waits up to two blocks or 10 ms, whichever is longer, as the NI
// backend's does, and then for as long as the driver may be late.
const READ_TIMEOUT_BLOCKS: f64 = 2.0;
const MIN_READ_TIMEOUT_S: f64 = 0.010;
const READ_POLL: Duration = Duration::from_micros(500);
/// How long past the mark's own length it is listened for: the input's transfers, seconds.
const MARK_SLACK_S: f64 = 0.03;
/// How long the input may take to count its first frames before the output opens without
/// a mark.
const INPUT_BEGINS: Duration = Duration::from_millis(500);

/// An input nothing is asked of.
const POWER_OFF: InputSetup = InputSetup {
    range: InputRange::Bip10V,
    coupling: Coupling::Dc,
    iepe: false,
};

/// What the driver says about the open module.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DeviceIdentity {
    pub product: String,
    pub serial: String,
    pub firmware: String,
    /// True for the emulator: no hardware stands behind it.
    pub emulated: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum State {
    Closed,
    Open,
    Configured,
    Armed,
    Running,
    Stopped,
}

/// The input scan, while it runs.
struct InputScan {
    ring: ScanBuffer,
    cols: usize,
    /// Frames the ring holds.
    frames: u64,
    /// Next frame to read, absolute since the scan started.
    pos: u64,
    /// The frame the current run's input starts at.
    base: u64,
    readback: bool,
    /// The driver carries the readback it was asked for.
    readback_live: bool,
}

/// An `hertzforge_hal::Backend` over a DT9837A.
pub struct Dt9837Backend {
    choice: DriverChoice,
    cfg: DtConfig,
    acq: AcquisitionConfig,
    identity: Option<DeviceIdentity>,
    /// A driver handed in before open (the emulator constructor).
    pending: Option<Box<dyn DtDriver>>,
    shared: Option<Arc<Shared>>,
    service: Option<Service>,
    state: State,
    emulated: bool,
    clock: ClockDomain,
    clock_why: String,
    actual_rate_hz: f64,
    lead: usize,
    /// The rates between which a real card's emergency stop has been timed on this driver.
    abort_timed_hz: Option<(f64, f64)>,
    abort_margin: usize,
    lookahead: usize,
    queue_limit: usize,
    input: Option<InputScan>,
    iepe_settled: bool,
    /// Inputs whose IEPE current is on, or may be.
    powered: Vec<u32>,
    check_first_block: bool,
    /// The buffer of an output scan kept playing zeros between runs.
    resting: Option<ScanBuffer>,
    /// The most frames the kept output's count has been ahead of the input's.
    /// Both step by whole transfers, at different moments, so their
    /// difference at any one moment is a transfer more or less; a run placed
    /// from the most comes back after the same delay at every start.
    ahead: Option<i64>,
    /// The input frame at which frame zero of the kept output was heard.
    heard_at: Option<i64>,
    /// A kept output scan was stopped: starting another could pulse the output,
    /// so none is started until the module is opened again.
    cut: bool,
    peak_before_start: Vec<f64>,
    /// Silence `start` added after the caller's prefill.
    pad_frames: u64,
    meter: OffsetMeter,
    meter_reported: bool,
    offset: Option<i64>,
    previous_offset: Option<i64>,
    /// The run's output and input were started from one trigger, as the next run's are.
    started_as_one: bool,
    overloads: Vec<bool>,
    warnings: Vec<String>,
    /// Said once ([`crate::control_thread::raise`]).
    class_refused: bool,
    stop_drive: Vec<f32>,
    faulted: bool,
    frames_read: u64,
    frames_written: u64,
    scratch: Vec<f64>,
}

impl Dt9837Backend {
    /// A backend for `cfg` at `acq` on `choice`'s driver. Nothing touches the
    /// driver until [`Backend::open`].
    pub fn new(choice: DriverChoice, cfg: DtConfig, acq: AcquisitionConfig) -> Self {
        Dt9837Backend {
            choice,
            cfg,
            acq,
            identity: None,
            pending: None,
            shared: None,
            service: None,
            state: State::Closed,
            emulated: false,
            clock: ClockDomain::Unknown,
            clock_why: "not opened".into(),
            actual_rate_hz: acq.requested_rate_hz,
            lead: 0,
            abort_timed_hz: None,
            abort_margin: 0,
            lookahead: 0,
            queue_limit: 0,
            input: None,
            iepe_settled: false,
            powered: Vec::new(),
            check_first_block: false,
            resting: None,
            ahead: None,
            heard_at: None,
            cut: false,
            peak_before_start: Vec::new(),
            pad_frames: 0,
            meter: OffsetMeter::new(offset::SEARCH_FRAMES),
            meter_reported: false,
            offset: None,
            previous_offset: None,
            started_as_one: false,
            overloads: Vec::new(),
            warnings: Vec::new(),
            class_refused: false,
            stop_drive: Vec::new(),
            faulted: false,
            frames_read: 0,
            frames_written: 0,
            scratch: Vec::new(),
        }
    }

    /// A backend on a given emulator, so a test can hold its probe.
    pub fn with_emulator(emulator: Emulator, cfg: DtConfig, acq: AcquisitionConfig) -> Self {
        let mut b = Self::new(DriverChoice::Emulator, cfg, acq);
        b.pending = Some(Box::new(emulator));
        b
    }

    /// The open module's identity, once opened.
    pub fn identity(&self) -> Option<&DeviceIdentity> {
        self.identity.as_ref()
    }

    /// The plan in force.
    pub fn config(&self) -> &DtConfig {
        &self.cfg
    }

    /// Where the drive comes back, measured from the readback at this start:
    /// drive frame `k`, counted from the first frame the caller wrote after
    /// `arm` (its prefill included), is read at input frame `k + offset`,
    /// counted from the first frame `read_input` returned after `start`. It
    /// holds for drive written after `start`. `None` until the drive has risen
    /// out of silence and been read back.
    pub fn output_to_input_offset_frames(&self) -> Option<i64> {
        self.offset
    }

    /// The largest magnitude each input read between arm's settle and the last
    /// start, volts, in plan order and then the output readback: what the
    /// output did when it was started and was playing silence.
    pub fn peak_before_start_v(&self) -> &[f64] {
        &self.peak_before_start
    }

    /// The output readback of the last block read, volts: the module's own
    /// measure of its output, frame for frame with that block. Empty without one.
    pub fn last_readback_v(&self) -> Vec<f64> {
        let n_in = self.cfg.inputs.len();
        if self.cfg.output.is_none() {
            return Vec::new();
        }
        self.scratch
            .chunks_exact(n_in + 1)
            .map(|f| f[n_in])
            .collect()
    }

    /// Frames the driver holds ahead of the output pin at the configured rate.
    pub fn output_lead_frames(&self) -> usize {
        self.lead
    }

    /// Why the clock domain is what it is.
    pub fn clock_reason(&self) -> &str {
        &self.clock_why
    }

    fn shared(&self) -> Result<Arc<Shared>, HalError> {
        self.shared.clone().ok_or(HalError::NotConnected)
    }

    fn rate(&self) -> f64 {
        if self.actual_rate_hz > 0.0 {
            self.actual_rate_hz
        } else {
            self.acq.requested_rate_hz.max(1.0)
        }
    }

    fn check_acq(acq: &AcquisitionConfig) -> Result<(), DtError> {
        if !(acq.requested_rate_hz.is_finite() && acq.requested_rate_hz > 0.0) {
            return Err(DtError::config(format!(
                "requested rate {} Hz must be a positive number",
                acq.requested_rate_hz
            )));
        }
        if acq.block_frames == 0 {
            return Err(DtError::config("block_frames must be at least 1"));
        }
        Ok(())
    }

    fn make_driver(&mut self) -> Result<Box<dyn DtDriver>, DtError> {
        let driver: Box<dyn DtDriver> = match (self.pending.take(), self.choice) {
            (Some(d), _) => d,
            (None, DriverChoice::Emulator) => Box::new(Emulator::new(EmulatorParams::default())),
            (None, DriverChoice::Native) => crate::uldaq::native_driver()?,
        };
        // Only this library has been seen to hold a call once its module was gone.
        if driver.clock_binding().0 == clock::DriverBinding::Uldaq {
            return Ok(Box::new(Watched::new(driver)?));
        }
        Ok(driver)
    }

    /// Set every input's front end and learn the rates. Refuses a drive plan
    /// the module cannot run at one rate.
    fn apply_plan(&mut self) -> Result<(), DtError> {
        self.cfg.validate()?;
        let shared = self
            .shared
            .clone()
            .ok_or(DtError::Config("not open".into()))?;
        let mut drv = shared.driver();
        // Every current stays off until arm watches it come on; the rate probe's scan is
        // what puts these on the card.
        for &c in &self.powered {
            drv.configure_input(c, POWER_OFF)?;
        }
        for i in &self.cfg.inputs {
            let off = InputSetup {
                iepe: false,
                ..i.setup()
            };
            drv.configure_input(i.channel, off)?;
        }
        let want = self.acq.requested_rate_hz;
        let with_output = self.cfg.output.is_some();
        if with_output && want < OUTPUT_MIN_HZ {
            return Err(DtError::config(format!(
                "a drive configuration at {want} Hz is refused: the DT9837A's output runs at \
                 {OUTPUT_MIN_HZ} Hz or more, so it could not run at the input's rate. Ask for \
                 10 kHz or more"
            )));
        }
        let (input, output) = drv.probe_rates(want, with_output)?;
        self.powered.clear();
        if let Some(out) = output {
            if out != input {
                return Err(DtError::config(format!(
                    "for {want} Hz the input would run at {input} Hz and the output at {out} Hz; \
                     a drive needs both at one rate, so this configuration is refused"
                )));
            }
        }
        if (input - want).abs() > want * 1e-9 {
            self.warnings.push(format!(
                "requested {want} Hz; the module runs at {input} Hz (its clock is a PLL)"
            ));
        }
        self.actual_rate_hz = input;
        self.lead = drv.output_lead_frames(input);
        self.abort_timed_hz = drv.abort_timed_hz();
        self.abort_margin = drv.abort_margin_frames();
        self.lookahead =
            ring::lookahead_frames(self.cfg.lookahead_blocks, self.acq.block_frames, input);
        self.queue_limit = ring::queue_limit_frames(self.lookahead, self.acq.block_frames);
        self.overloads = vec![false; self.cfg.inputs.len()];
        Ok(())
    }

    fn stop_input_scan(&mut self) {
        if self.input.take().is_some() {
            if let Some(s) = self.shared.as_ref() {
                let _ = s.driver().stop_input_scan();
            }
        }
        self.iepe_settled = false;
        self.ahead = None;
        self.heard_at = None;
    }

    fn start_input_scan(&mut self) -> Result<(), HalError> {
        self.start_input_scan_on(None)
    }

    /// Start the input scan on the rows' ranges, or every input on `range`.
    fn start_input_scan_on(&mut self, range: Option<InputRange>) -> Result<(), HalError> {
        if self.input.is_some() {
            return Ok(());
        }
        let shared = self.shared()?;
        let readback = self.cfg.output.is_some();
        // The ring holds the channels in ascending order; the plan's order is
        // mapped onto it when read.
        let mut channels: Vec<_> = self
            .cfg
            .inputs
            .iter()
            .map(|i| (i.channel, range.unwrap_or(i.range)))
            .collect();
        channels.sort_by_key(|c| c.0);
        let spec = InputScanSpec {
            channels,
            with_readback: readback,
            rate_hz: self.acq.requested_rate_hz,
            block_frames: self.acq.block_frames,
        };
        let cols = spec.columns();
        let frames = ((INPUT_RING_S * self.rate()).ceil() as usize)
            .max(8 * self.acq.block_frames)
            .max(1);
        let ring = ScanBuffer::zeros(frames * cols);
        let (rate, readback_live) = {
            let mut d = shared.driver();
            let rate = d.start_input_scan(&spec, &ring).map_err(HalError::from)?;
            for note in d.take_notes() {
                if !self.warnings.contains(&note) {
                    self.warnings.push(note);
                }
            }
            (rate, d.readback_live())
        };
        if rate != self.actual_rate_hz {
            let _ = shared.driver().stop_input_scan();
            return Err(HalError::Config(format!(
                "the input scan started at {rate} Hz, not the {} Hz configured",
                self.actual_rate_hz
            )));
        }
        self.input = Some(InputScan {
            ring,
            cols,
            frames: frames as u64,
            pos: 0,
            base: 0,
            readback,
            readback_live,
        });
        self.iepe_settled = false;
        Ok(())
    }

    /// The ring column of each planned input (the ring is in channel order).
    fn columns(&self) -> Vec<usize> {
        let mut chans: Vec<u32> = self.cfg.inputs.iter().map(|i| i.channel).collect();
        chans.sort_unstable();
        self.cfg
            .inputs
            .iter()
            .map(|i| chans.iter().position(|c| *c == i.channel).unwrap_or(0))
            .collect()
    }

    /// Frames ready in the input ring, or why none can be read. Reading is
    /// behind the driver's count; a reader more than a ring behind has lost
    /// samples, and that is an overrun, never skipped data.
    fn input_ready(&mut self) -> Result<u64, DtError> {
        let shared = self
            .shared
            .clone()
            .ok_or(DtError::Config("not open".into()))?;
        let st = shared.driver().input_status()?;
        let inp = self
            .input
            .as_ref()
            .ok_or(DtError::Config("no input scan".into()))?;
        if let Some(e) = st.error {
            return Err(e);
        }
        // In samples: the library counts samples, and its transfers land in
        // stages that need not end on a frame. The first unread sample is
        // overwritten as soon as the count passes it by a whole ring.
        let cols = inp.cols as u64;
        let unread_from = inp.pos * cols;
        if st.total_samples.saturating_sub(unread_from) > inp.frames * cols {
            return Err(DtError::Overrun(format!(
                "the input reader fell {} samples behind a ring of {}: samples were \
                 overwritten before they were read",
                st.total_samples - unread_from,
                inp.frames * cols
            )));
        }
        let total = st.total_samples / cols;
        if !st.running {
            return Err(DtError::Overrun(
                "the input scan stopped on its own while it was being read".into(),
            ));
        }
        Ok(total.saturating_sub(inp.pos))
    }

    /// Copy `n` frames of raw volts into `self.scratch` (plan order, plus the
    /// readback last when present) and check none was overwritten meanwhile.
    fn take_frames(&mut self, n: u64) -> Result<(), DtError> {
        let cols_of = self.columns();
        let inp = self
            .input
            .as_ref()
            .ok_or(DtError::Config("no input scan".into()))?;
        let width = cols_of.len() + usize::from(inp.readback);
        self.scratch.clear();
        self.scratch.reserve(n as usize * width);
        let len = inp.ring.len() as u64;
        for f in inp.pos..inp.pos + n {
            let base = f * inp.cols as u64;
            for &c in &cols_of {
                self.scratch
                    .push(inp.ring.get(((base + c as u64) % len) as usize));
            }
            if inp.readback {
                self.scratch
                    .push(inp.ring.get(((base + inp.cols as u64 - 1) % len) as usize));
            }
        }
        // The driver may have lapped the frames while they were copied: the
        // check refuses a reader more than a ring behind.
        self.input_ready()?;
        let inp = self.input.as_mut().expect("checked above");
        inp.pos += n;
        Ok(())
    }

    fn settle_channels(&self) -> Vec<SettleChannel> {
        self.cfg
            .inputs
            .iter()
            .enumerate()
            .filter(|(_, i)| i.interface == DtInterface::Iepe)
            .map(|(column, i)| SettleChannel {
                physical: i.physical.clone(),
                table_index: i.table_index,
                column,
                range_v: i.range_volts(),
            })
            .collect()
    }

    /// Set the IEPE rows' current. It reaches the card as the next input scan starts.
    fn set_sensor_power(&mut self, on: bool) -> Result<(), HalError> {
        let shared = self.shared()?;
        let mut drv = shared.driver();
        for i in &self.cfg.inputs {
            if i.interface != DtInterface::Iepe {
                continue;
            }
            if on && !self.powered.contains(&i.channel) {
                self.powered.push(i.channel);
            }
            let setup = InputSetup {
                iepe: on,
                ..i.setup()
            };
            drv.configure_input(i.channel, setup)
                .map_err(HalError::from)?;
        }
        Ok(())
    }

    /// Turn off every IEPE current this backend turned on, with the short scan that puts
    /// it on the card: the library alone would leave it on after the module is closed.
    fn power_down_sensors(&mut self) {
        if self.powered.is_empty() {
            return;
        }
        self.stop_input_scan();
        let Some(shared) = self.shared.clone() else {
            return;
        };
        let mut drv = shared.driver();
        let mut done = Ok(());
        for &c in &self.powered {
            done = done.and(drv.configure_input(c, POWER_OFF));
        }
        done = done.and(
            drv.probe_rates(self.acq.requested_rate_hz, false)
                .map(|_| ()),
        );
        drop(drv);
        match done.map_err(HalError::from) {
            // An unplugged module has no current to turn off.
            Ok(()) | Err(HalError::Disconnected(_)) => self.powered.clear(),
            Err(e) => self.warnings.push(format!(
                "sensor power (IEPE) may still be on ({e}): do not connect that input's cable \
                 to an output until the module has been unplugged"
            )),
        }
    }

    /// Start the input scan, turn the IEPE currents on, refuse an open or shorted sensor
    /// by name, and wait for the rest to settle, with nothing driving.
    fn settle_iepe_inputs(&mut self) -> Result<(), HalError> {
        let channels = self.settle_channels();
        if channels.is_empty() || self.iepe_settled {
            self.start_input_scan()?;
            self.iepe_settled = true;
            return Ok(());
        }
        let outcome = self.power_check_and_settle(channels);
        if outcome.is_err() {
            self.stop_input_scan();
            self.power_down_sensors();
        }
        outcome?;
        self.iepe_settled = true;
        Ok(())
    }

    /// Wait for input and copy up to a block of it into `self.scratch`.
    fn next_settle_block(&mut self, started: Instant) -> Result<usize, HalError> {
        let wall_limit = Duration::from_secs_f64(SETTLE_LIMIT_S + 10.0);
        loop {
            let ready = self.input_ready().map_err(HalError::from)?;
            if ready > 0 {
                let n = ready.min(self.acq.block_frames as u64);
                self.take_frames(n).map_err(HalError::from)?;
                return Ok(n as usize);
            }
            if started.elapsed() > wall_limit {
                return Err(HalError::Io(format!(
                    "the IEPE settle was still short of input after {:.0} s; the input scan is \
                     not clocking",
                    wall_limit.as_secs_f64()
                )));
            }
            std::thread::sleep(Duration::from_millis(1));
        }
    }

    fn power_check_and_settle(&mut self, channels: Vec<SettleChannel>) -> Result<(), HalError> {
        let started = Instant::now();
        let columns: Vec<usize> = channels.iter().map(|c| c.column).collect();

        // Off, until what an earlier run left in the coupling has mostly gone.
        let mut rest = vec![0.0; columns.len()];
        self.watch_inputs(false, &columns, started, |n, means| {
            rest.copy_from_slice(means);
            let waited = (n + 1) as f64 * sensor_check::WINDOW_S;
            waited >= sensor_check::REST_LIMIT_S
                || (waited >= sensor_check::REST_MIN_S
                    && rest.iter().all(|v| v.abs() <= sensor_check::REST_V))
        })?;
        let mut checks: Vec<SensorCheck> = rest.iter().map(|v| SensorCheck::new(*v)).collect();
        self.watch_inputs(true, &columns, started, |n, means| {
            for (c, v) in checks.iter_mut().zip(means) {
                c.on(*v);
            }
            n + 1 >= sensor_check::windows_in(sensor_check::ON_S)
        })?;
        self.watch_inputs(false, &columns, started, |n, means| {
            for (c, v) in checks.iter_mut().zip(means) {
                c.off(n, *v);
            }
            n >= sensor_check::windows_in(sensor_check::LEFT_AFTER_S)
        })?;
        self.judge_sensors(&channels, &checks)?;

        self.set_sensor_power(true)?;
        self.start_input_scan()?;
        let width = self.cfg.inputs.len() + usize::from(self.cfg.output.is_some());
        let mut settle = settle_watch(channels, width, self.rate());
        let outcome = loop {
            let n = self.next_settle_block(started)?;
            match settle.feed(&self.scratch, n) {
                SettleState::Pending => {}
                SettleState::Settled => break Ok(()),
                SettleState::TimedOut => break Err(HalError::Config(settle.refusal())),
            }
        };
        self.warnings.extend(settle.report());
        outcome
    }

    /// Scan every input on the +/-10 V range with the IEPE currents on or off, and give
    /// `each` the means of every window, numbered from 0, until it says that is enough.
    fn watch_inputs(
        &mut self,
        power: bool,
        columns: &[usize],
        started: Instant,
        mut each: impl FnMut(usize, &[f64]) -> bool,
    ) -> Result<(), HalError> {
        self.stop_input_scan();
        self.set_sensor_power(power)?;
        self.start_input_scan_on(Some(InputRange::Bip10V))?;
        let width = self.cfg.inputs.len() + usize::from(self.cfg.output.is_some());
        let mut windows = Windows::new(columns.to_vec(), width, self.rate());
        let (mut n, mut enough) = (0, false);
        while !enough {
            self.next_settle_block(started)?;
            windows.feed(&self.scratch, |means| {
                if !enough {
                    enough = each(n, means);
                    n += 1;
                }
            });
        }
        self.stop_input_scan();
        Ok(())
    }

    /// Refuse the arm if any input's cable is open or shorted, naming every one.
    fn judge_sensors(
        &mut self,
        channels: &[SettleChannel],
        checks: &[SensorCheck],
    ) -> Result<(), HalError> {
        let mut bad = Vec::new();
        for (ch, check) in channels.iter().zip(checks) {
            let name = match ch.table_index {
                Some(i) => format!("channel {i} ({})", ch.physical),
                None => ch.physical.clone(),
            };
            let (moved, left) = (check.moved_v(), 100.0 * check.left());
            match check.verdict() {
                Verdict::Sensor => self.warnings.push(format!(
                    "{name}: sensor found; {left:.0} % of its reading was left 1 s after its power \
                     was cut, and an open cable keeps over {:.0} %",
                    100.0 * sensor_check::OPEN_LEFT
                )),
                Verdict::Open => bad.push(format!(
                    "{name} is OPEN: {left:.0} % of its reading was left 1 s after its power was \
                     cut, and a sensor drains more than that"
                )),
                Verdict::Shorted => bad.push(format!(
                    "{name} is SHORTED: the input moved only {moved:.2} V when its power came on"
                )),
            }
        }
        if bad.is_empty() {
            return Ok(());
        }
        Err(HalError::Config(format!(
            "sensor check failed: {}. Check the sensor and its cable, or turn IEPE off on an input \
             with no sensor, then arm again.",
            bad.join("; ")
        )))
    }

    /// Append a raised-cosine taper from the last drive frame to zero, let
    /// everything written reach the pin, and keep what was appended for
    /// `take_stop_drive`. The service thread's underrun check is off while it
    /// drains: the end of the drive is expected.
    /// True when the whole taper was played.
    fn taper_and_drain(&mut self, ms: f64) -> bool {
        let Some(shared) = self.shared.clone() else {
            return false;
        };
        let rate = self.rate();
        let start = {
            let mut g = shared.ring();
            let Some(r) = g.as_mut() else {
                return false;
            };
            if !r.started || r.tripped.is_some() {
                return false;
            }
            r.set_closing();
            r.last_frame
        };
        let ramp = raised_cosine(start, ms, rate);
        let deadline = Instant::now() + Duration::from_secs_f64((ms * 4.0 / 1000.0).max(0.05));
        let mut sent = 0usize;
        while sent < ramp.len() && Instant::now() < deadline {
            let took = {
                let mut g = shared.ring();
                let Some(r) = g.as_mut() else { break };
                let mut d = shared.driver();
                if r.refresh(d.as_mut()).is_err() {
                    break;
                }
                if r.device >= r.write {
                    // The drive ran dry before the taper was written: the rest
                    // would land in slots that have played.
                    self.warnings.push(
                        "the drive ran dry before the stop taper was written; the output \
                         ends there"
                            .into(),
                    );
                    break;
                }
                let first = r.write;
                let took = r.write(&ramp[sent..]);
                self.meter.note_drive(first, &ramp[sent..sent + took]);
                took
            };
            if took == 0 {
                std::thread::sleep(Duration::from_micros(200));
            }
            sent += took;
        }
        self.frames_written += sent as u64;
        self.stop_drive = ramp[..sent].to_vec();
        let mut whole = sent == ramp.len();
        if !whole {
            whole = shared.ring().as_mut().is_some_and(|r| r.end_on_fade());
            self.warnings.push(format!(
                "stop taper incomplete: {sent} of {} frames accepted before the deadline; the \
                 drive {} where the taper stopped",
                ramp.len(),
                if whole { "fades out" } else { "is cut" }
            ));
        }
        self.wait_played(&shared, rate) && whole
    }

    /// The abort's taper. Rather than play out everything queued and then
    /// taper, it replaces the drive the driver has not taken yet: a 25 ms
    /// taper starting [`ABORT_SPLICE_MARGIN_S`] past the driver's position,
    /// then silence. What the driver has already taken (on a real card, the
    /// uldaq lead in its transfers) still plays; the margin covers the
    /// transfers it may take while the splice is written. If the driver
    /// reached the splice meanwhile, the taper may step, and that is
    /// reported. A queue shorter than the margin is tapered at its end.
    /// True when the whole taper was played.
    fn abort_taper(&mut self) -> bool {
        let Some(shared) = self.shared.clone() else {
            return false;
        };
        let rate = self.rate();
        let margin = (ABORT_SPLICE_MARGIN_S * rate).ceil() as u64;
        let spliced = {
            let mut g = shared.ring();
            let Some(r) = g.as_mut() else {
                return false;
            };
            if !r.started || r.tripped.is_some() {
                return false;
            }
            let mut d = shared.driver();
            if r.refresh(d.as_mut()).is_err() {
                return false;
            }
            let at = r.device + margin;
            if at >= r.write {
                None
            } else {
                r.set_closing();
                let ramp = raised_cosine(r.value_at(at - 1), ABORT_RAMP_MS, rate);
                r.splice(at, &ramp);
                let torn = r.refresh(d.as_mut()).is_ok() && r.device > at;
                Some((ramp, torn))
            }
        };
        let Some((ramp, torn)) = spliced else {
            return self.taper_and_drain(ABORT_RAMP_MS);
        };
        if torn {
            self.warnings.push(
                "the driver took drive while the abort taper replaced it; the taper may step"
                    .into(),
            );
        }
        self.stop_drive = ramp;
        self.wait_played(&shared, rate)
    }

    /// Wait for the last frame written to reach the pin: the driver has taken
    /// it plus its lead. False when it did not in time.
    fn wait_played(&mut self, shared: &Arc<Shared>, rate: f64) -> bool {
        let (target, behind) = {
            let g = shared.ring();
            match g.as_ref() {
                Some(r) => {
                    let target = r.played_out();
                    (target, target.saturating_sub(r.device))
                }
                None => return false,
            }
        };
        let budget = Duration::from_secs_f64(2.0 * behind as f64 / rate)
            .max(Duration::from_millis(50))
            .min(TAPER_WAIT_CAP);
        let until = Instant::now() + budget;
        loop {
            let reached = {
                let mut g = shared.ring();
                let Some(r) = g.as_mut() else {
                    return false;
                };
                let mut d = shared.driver();
                if r.refresh(d.as_mut()).is_err() {
                    break;
                }
                r.device >= target
            };
            if reached {
                return true;
            }
            if Instant::now() >= until {
                break;
            }
            std::thread::sleep(Duration::from_micros(200));
        }
        self.warnings.push(format!(
            "the stop taper had not reached the output within {:.0} ms; the drive is cut there",
            budget.as_secs_f64() * 1e3
        ));
        false
    }

    /// Wait for the fade of a stalled run to reach the pin.
    fn finish_fade(&mut self) {
        let Some(shared) = self.shared.clone() else {
            return;
        };
        let until = Instant::now() + TAPER_WAIT_CAP;
        while Instant::now() < until {
            let mut g = shared.ring();
            match g.as_mut() {
                Some(r) if r.fading => r.follow_fade(shared.driver().as_mut()),
                _ => return,
            }
            drop(g);
            std::thread::sleep(Duration::from_micros(200));
        }
    }

    /// End the run on the output. A scan the driver keeps is left playing zeros
    /// when the drive's taper was `played` to its end, or the drive ran out and has
    /// faded; anything else is stopped.
    fn end_output(&mut self, played: bool) {
        self.finish_fade();
        let kept = self.resting.is_some();
        let rested = kept
            && self.shared.as_ref().is_some_and(|s| {
                let mut g = s.ring();
                match g.as_mut() {
                    Some(r) if r.faded => {
                        self.warnings
                            .extend(r.tripped.take().map(|w| w.to_string()));
                        true
                    }
                    Some(r) if r.tripped.is_some() || r.stop_pending => false,
                    // Armed and never started: its drive never reached the buffer.
                    Some(r) if !r.started => true,
                    Some(r) if played => {
                        r.rest();
                        true
                    }
                    Some(_) => false,
                    None => true,
                }
            });
        if !rested {
            self.halt_output();
            return;
        }
        self.end_service();
        if let Some(s) = self.shared.as_ref() {
            *s.ring() = None;
        }
        self.mute_between_runs();
    }

    /// Nothing is played until the next arm, which undoes it: muted at the converter, the output
    /// gives an amplifier left on no converter noise. It plays zeros either way, so a mute that
    /// fails is said and nothing more.
    fn mute_between_runs(&mut self) {
        let Some(shared) = self.shared.clone().filter(|_| self.resting.is_some()) else {
            return;
        };
        let muted = shared.driver().mute_output(true);
        if let Err(e) = muted {
            self.warnings.push(format!(
                "the output could not be muted between runs ({e}); it plays silence"
            ));
        }
    }

    /// Zero the output ring, stop the output scan, put 0 V on the output and
    /// end the service thread.
    ///
    /// When the stop fails the ring (all zeros) and the service thread are
    /// kept, so the buffer stays alive while the card may still play it and
    /// the service keeps retrying the stop. The backend is then faulted and
    /// refuses to arm until the stop has gone through.
    fn halt_output(&mut self) {
        let Some(shared) = self.shared.clone().filter(|_| self.cfg.output.is_some()) else {
            self.end_service();
            return;
        };
        let outcome = {
            let mut g = shared.ring();
            let mut d = shared.driver();
            match g.as_mut() {
                Some(r) => r.stop_at_zero(d.as_mut()).map_err(|e| {
                    if r.stop_pending && r.tripped.is_none() {
                        r.tripped = Some(e.clone());
                    }
                    (e, r.stop_pending)
                }),
                None => match d.stop_output_scan() {
                    Err(e) => Err((e, true)),
                    // Between runs the kept scan plays only zeros.
                    Ok(()) if self.resting.is_some() => Ok(()),
                    Ok(()) => d.zero_stopped_output().map_err(|e| (e, false)),
                },
            }
        };
        match outcome {
            Err((e, true)) => {
                self.faulted = true;
                self.warnings.push(format!(
                    "the output scan did not stop ({e}); its buffer is all zeros and is kept, and \
                     the stop is retried"
                ));
                if self.service.is_none() && shared.ring().is_some() {
                    match Service::spawn(Arc::clone(&shared)) {
                        Ok(s) => self.service = Some(s),
                        Err(e) => self.warnings.push(format!(
                            "could not start the thread that retries the output stop: {e}"
                        )),
                    }
                }
                return;
            }
            Err((e, false)) => self.warnings.push(format!(
                "writing 0 V to the output after the stop failed: {e}"
            )),
            Ok(()) => {}
        }
        // Stopped: the service has nothing left to watch. It is joined
        // without either lock held.
        self.end_service();
        if self.resting.take().is_some() {
            self.cut = true;
        }
        let mut g = shared.ring();
        if let Some(why) = g.as_mut().and_then(|r| r.tripped.take()) {
            self.warnings.push(why.to_string());
        }
        *g = None;
    }

    /// Start a continuous output scan on `buf` at the rate the plan was given.
    fn start_scan(
        d: &mut dyn DtDriver,
        warnings: &mut Vec<String>,
        want_hz: f64,
        buf: &ScanBuffer,
    ) -> Result<(), HalError> {
        let started = d.start_output_scan(want_hz, buf);
        warnings.extend(d.take_notes());
        let rate = started.map_err(HalError::from)?;
        if rate != want_hz {
            let _ = d.stop_output_scan();
            let _ = d.zero_stopped_output();
            return Err(HalError::Config(format!(
                "the output scan started at {rate} Hz, not the {want_hz} Hz configured"
            )));
        }
        Ok(())
    }

    /// The buffer of the scan the driver keeps, started on zeros the first time.
    fn kept_output(&mut self, shared: &Shared) -> Result<ScanBuffer, HalError> {
        if let Some(b) = &self.resting {
            return Ok(b.clone());
        }
        let n = ring::capacity_frames(self.lead, self.queue_limit, self.rate());
        let buf = ScanBuffer::zeros(n);
        let from = self.hears_marks(shared, n)?;
        if from.is_some() {
            lay_mark(&buf, offset::MARK_FROM as u64);
        }
        Self::start_scan(
            shared.driver().as_mut(),
            &mut self.warnings,
            self.actual_rate_hz,
            &buf,
        )?;
        self.resting = Some(buf.clone());
        if let Some(from) = from {
            let heard = self.hear_mark(shared, &buf, offset::MARK_FROM as u64, from, 0);
            clear_mark(&buf, offset::MARK_FROM as u64);
            self.heard_at = heard?;
        }
        Ok(buf)
    }

    /// Mark a kept output that is playing zeros, to find it again in an input started since.
    fn mark_kept(&mut self, shared: &Shared) -> Result<(), HalError> {
        let Some(buf) = self.resting.clone() else {
            return Ok(());
        };
        if let Some(from) = self.hears_marks(shared, buf.len())? {
            let margin = (ABORT_SPLICE_MARGIN_S * self.rate()).ceil() as u64;
            let taken = shared
                .driver()
                .output_status()
                .map_err(HalError::from)?
                .total_samples;
            lay_mark(&buf, taken + margin);
            let behind = self.lead as u64 + margin;
            let heard = self.hear_mark(shared, &buf, taken + margin, from, behind);
            clear_mark(&buf, taken + margin);
            self.heard_at = heard?;
        }
        if self.heard_at.is_none() {
            self.warnings.push(
                "the output's delay was not measured: a run may be heard a few thousand frames \
                 from where it is expected"
                    .into(),
            );
        }
        Ok(())
    }

    /// The input frame from which a mark on an output ring of `cap` frames can be listened
    /// for, once the input counts; `None` if none could be heard.
    fn hears_marks(&self, shared: &Shared, cap: usize) -> Result<Option<u64>, HalError> {
        let can = self.input.as_ref().is_some_and(|i| i.readback_live)
            && self
                .cfg
                .output
                .as_ref()
                .is_some_and(|o| o.ceiling_v >= offset::MARK_V)
            && cap > 2 * (offset::MARK_FROM + offset::MARK_FRAMES);
        let asked = Instant::now();
        while can && asked.elapsed() < INPUT_BEGINS {
            let now = self.input_count(shared)?;
            if now > 0 {
                return Ok(Some(now));
            }
            std::thread::sleep(READ_POLL);
        }
        Ok(None)
    }

    /// Input frames taken so far.
    fn input_count(&self, shared: &Shared) -> Result<u64, HalError> {
        let Some(i) = self.input.as_ref() else {
            return Ok(0);
        };
        let st = shared.driver().input_status().map_err(HalError::from)?;
        match st.error {
            Some(e) => Err(HalError::from(e)),
            None => Ok(st.total_samples / i.cols as u64),
        }
    }

    /// The input frame at which frame zero of the kept output was heard, from the mark at its
    /// frame `at`, played some `behind` frames from now; `None` when it is not there. How far a
    /// card plays behind what the driver hands it differs from one opening to the next, by a
    /// thousand frames and more.
    fn hear_mark(
        &self,
        shared: &Shared,
        buf: &ScanBuffer,
        at: u64,
        from: u64,
        behind: u64,
    ) -> Result<Option<i64>, HalError> {
        let mark = (offset::MARK_FROM + offset::MARK_FRAMES) as u64;
        let slack = (MARK_SLACK_S * self.rate()).ceil() as u64;
        let until = self.input_count(shared)? + behind + mark + slack;
        let limit = Duration::from_secs_f64((until - from) as f64 / self.rate() + 0.3);
        let started = Instant::now();
        let mut laid = true;
        loop {
            let now = self.input_count(shared)?;
            if laid {
                let st = shared.driver().output_status().map_err(HalError::from)?;
                if st.total_samples >= at + offset::MARK_FRAMES as u64 {
                    clear_mark(buf, at);
                    laid = false;
                }
            }
            if now >= until {
                break;
            }
            if started.elapsed() > limit {
                return Ok(None);
            }
            std::thread::sleep(READ_POLL);
        }
        let Some(i) = self.input.as_ref() else {
            return Ok(None);
        };
        let from = from.max(until.saturating_sub(i.frames * 3 / 4));
        let rb: Vec<f64> = (from..until)
            .map(|f| i.ring.get(((f % i.frames) as usize) * i.cols + i.cols - 1))
            .collect();
        Ok(offset::find_mark(&rb).map(|k| (from + k as u64) as i64 - at as i64))
    }

    /// Watch both scans' counts for [`AHEAD_WATCH`] and keep the most the
    /// output's was ahead.
    fn watch_ahead(&mut self, shared: &Shared) -> Result<(), HalError> {
        let Some(cols) = self.input.as_ref().map(|i| i.cols as u64) else {
            return Ok(());
        };
        let until = Instant::now() + AHEAD_WATCH;
        let mut most: Option<i64> = None;
        loop {
            {
                let mut d = shared.driver();
                let a = d.input_status().map_err(HalError::from)?;
                let o = d.output_status().map_err(HalError::from)?;
                let b = d.input_status().map_err(HalError::from)?;
                if let Some(e) = a.error.or(o.error).or(b.error) {
                    return Err(HalError::from(e));
                }
                // Only a pair with nothing landing between its two readings.
                if a.total_samples == b.total_samples {
                    let g = o.total_samples as i64 - (a.total_samples / cols) as i64;
                    most = Some(most.map_or(g, |m| m.max(g)));
                }
            }
            if Instant::now() >= until {
                break;
            }
            std::thread::sleep(READ_POLL);
        }
        self.ahead = most;
        Ok(())
    }

    /// Wait until the run's first frame plays, `plays_in` frames from the start, and count
    /// the run's input from there: drive is then heard as late as it was queued.
    fn wait_for_first_frame(&mut self, plays_in: u64) -> Result<(), HalError> {
        if plays_in == 0 {
            return Ok(());
        }
        let limit = Duration::from_secs_f64(plays_in as f64 / self.rate() + 1.0);
        let started = Instant::now();
        while self.input_ready().map_err(HalError::from)? < plays_in {
            if let Some(e) = self.ring_error() {
                return Err(e);
            }
            if started.elapsed() > limit {
                return Err(HalError::Io(
                    "the input scan stopped counting while the output was started".into(),
                ));
            }
            std::thread::sleep(READ_POLL);
        }
        if let Some(inp) = self.input.as_mut() {
            inp.pos += plays_in;
            inp.base = inp.pos;
        }
        let shared = self.shared()?;
        let mut g = shared.ring();
        let r = g.as_mut().ok_or(HalError::NotConnected)?;
        let played = r.first_frame_plays(shared.driver().as_mut());
        played.map_err(HalError::from)
    }

    fn end_service(&mut self) {
        if let Some(mut s) = self.service.take() {
            s.shutdown();
        }
    }

    /// True while an output scan from an earlier run has not stopped.
    fn output_stop_pending(&self) -> bool {
        self.shared
            .as_ref()
            .is_some_and(|s| s.ring().as_ref().is_some_and(|r| r.stop_pending))
    }

    fn ring_error(&mut self) -> Option<HalError> {
        let shared = self.shared.as_ref()?;
        let why = shared.ring().as_ref()?.tripped.clone()?;
        self.faulted = true;
        Some(HalError::from(why))
    }

    fn note_offset(&mut self) {
        if self.meter_reported {
            return;
        }
        match self.meter.result().cloned() {
            Some(Ok(l)) => {
                self.meter_reported = true;
                let off = l + self.pad_frames as i64;
                self.offset = Some(off);
                self.warnings.push(format!(
                    "drive reaches the input {off} frames after it is written ({:.2} ms), \
                     measured from the readback",
                    off as f64 / self.rate() * 1e3
                ));
                if let Some(prev) = self.previous_offset {
                    // Where the delay is known a run is placed by it, and how far ahead of
                    // its drive it is read is the test's own choice.
                    if prev != off && self.heard_at.is_none() {
                        self.warnings.push(format!(
                            "the output-to-input offset moved from {prev} frames at the previous \
                             start to {off} at this one"
                        ));
                    }
                }
                self.previous_offset = Some(off);
            }
            Some(Err(why)) => {
                self.meter_reported = true;
                self.warnings
                    .push(format!("output-to-input offset not measured: {why}"));
            }
            None => {}
        }
    }

    fn latch_overloads(&mut self, block: &[f32]) {
        let full_scale: Vec<f64> = self.cfg.inputs.iter().map(|i| i.max_eu).collect();
        if self.overloads.len() != full_scale.len() {
            self.overloads = vec![false; full_scale.len()];
        }
        let before = self.overloads.clone();
        if hertzforge_hal::mark_overloads(block, &full_scale, &mut self.overloads) {
            for (k, i) in self.cfg.inputs.iter().enumerate() {
                if self.overloads[k] && !before[k] {
                    let sensor = match i.interface {
                        DtInterface::Iepe => {
                            "; a sensor or cable that came loose or shorted does this too"
                        }
                        DtInterface::SingleEnded => "",
                    };
                    self.warnings.push(format!(
                        "input overload on {}: a sample reached {:.0} % of its +/-{} full scale\
                         {sensor}",
                        i.physical,
                        hertzforge_hal::INPUT_OVERLOAD_FRACTION * 100.0,
                        i.max_eu
                    ));
                }
            }
        }
    }

    /// The abort latency: the lead the driver has taken and the splice margin
    /// play before the abort's taper, then the taper, plus a service poll. For a
    /// real card only between the rates its emergency stops have been timed at.
    fn abort_bound(&self) -> Option<Duration> {
        if self.cfg.output.is_none() || self.shared.is_none() {
            return None;
        }
        if !self.emulated {
            // The module's PLL lands a few parts per million off the rate asked.
            let (lo, hi) = self.abort_timed_hz?;
            if !(lo * 0.999..=hi * 1.001).contains(&self.rate()) {
                return None;
            }
        }
        let frames =
            (self.lead + self.abort_margin) as f64 + (ABORT_SPLICE_MARGIN_S * self.rate()).ceil();
        let s = frames / self.rate() + ABORT_RAMP_MS / 1000.0;
        Some(Duration::from_secs_f64(s) + ring::SERVICE_POLL)
    }
}

/// Lay the mark into an output ring from its scan's frame `at`.
fn lay_mark(buf: &ScanBuffer, at: u64) {
    for (k, v) in offset::mark().into_iter().enumerate() {
        buf.set(((at + k as u64) % buf.len() as u64) as usize, v);
    }
}

/// Zeros where [`lay_mark`] laid it.
fn clear_mark(buf: &ScanBuffer, at: u64) {
    for k in 0..offset::MARK_FRAMES as u64 {
        buf.set(((at + k) % buf.len() as u64) as usize, 0.0);
    }
}

/// The settle watch on this module's inputs. Its +/-1 V range asks for no less drift than its
/// +/-10 V range: a still accelerometer's half-second mean wandered 106 uV (median) between
/// windows, against the 10 uV a fraction of 1 V would ask for.
fn settle_watch(channels: Vec<SettleChannel>, width: usize, fs_hz: f64) -> IepeSettle {
    IepeSettle::new(channels, width, fs_hz)
        .with_drift_floor(SETTLE_DRIFT_FRACTION * InputRange::Bip10V.volts())
}

impl Backend for Dt9837Backend {
    fn caps(&self) -> Caps {
        Caps {
            loop_owner: LoopOwner::HostClosesLoop,
            // A DAQ module has no control modes of its own.
            native_modes: vec![],
            clock: self.clock,
            max_input_channels: self.cfg.inputs.len() as u32,
            max_output_channels: self.cfg.n_outputs() as u32,
            abort_latency_bound: self.abort_bound(),
            output_buffer: self.cfg.output.as_ref().map(|_| OutputBufferContract {
                min_lookahead_frames: if self.lookahead > 0 {
                    self.lead + self.lookahead
                } else {
                    crate::output_lookahead_frames(
                        self.cfg.lookahead_blocks,
                        self.acq.block_frames,
                        self.rate(),
                    )
                } as u32,
                underrun_policy: UnderrunPolicy::RampDownThenAbort,
            }),
            sample_rate_hz: self.actual_rate_hz,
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
        Self::check_acq(&self.acq).map_err(HalError::from)?;
        self.cfg.validate().map_err(HalError::from)?;
        let mut drv = self.make_driver().map_err(HalError::from)?;
        let devices = drv.list_devices().map_err(HalError::from)?;
        let Some(dev) = devices.iter().find(|d| d.id == self.cfg.device).cloned() else {
            let seen: Vec<String> = devices
                .iter()
                .map(|d| format!("{} ({})", d.id, d.product))
                .collect();
            return Err(HalError::from(DtError::NoDevice(format!(
                "no {} found with id {:?}; the driver sees {}",
                crate::PRODUCT,
                self.cfg.device,
                if seen.is_empty() {
                    "no modules".to_string()
                } else {
                    seen.join(", ")
                }
            ))));
        };
        drv.open(&dev.id).map_err(HalError::from)?;
        let (binding, start_method) = drv.clock_binding();
        let (product, serial, firmware) = match drv.identity() {
            Ok(i) => i,
            Err(e) => {
                drv.close();
                return Err(HalError::from(e));
            }
        };
        if product.trim() != crate::PRODUCT {
            drv.close();
            return Err(HalError::from(DtError::config(format!(
                "{} is a {product}; this backend drives the {} only. The other variants differ \
                 in rates, output and IEPE current and are refused rather than guessed at",
                dev.id,
                crate::PRODUCT
            ))));
        }
        // Emulated only when the emulator made it: its flag and its prefix.
        self.emulated = dev.simulated && dev.id.starts_with(EMULATED_PREFIX);
        let (clock, why) = clock::resolve_clock(
            self.emulated,
            &ClockKey {
                product: product.clone(),
                firmware: firmware.clone(),
                binding,
                start_method: start_method.into(),
            },
        );
        self.clock = clock;
        self.clock_why = why;
        self.identity = Some(DeviceIdentity {
            product,
            serial,
            firmware,
            emulated: self.emulated,
        });
        self.shared = Some(Arc::new(Shared::new(drv)));
        if let Err(e) = self.apply_plan() {
            let _ = self.close();
            return Err(HalError::from(e));
        }
        self.state = State::Open;
        self.faulted = false;
        self.resting = None;
        self.cut = false;
        Ok(())
    }

    fn close(&mut self) -> Result<(), HalError> {
        if self.state == State::Running {
            let _ = self.stop();
        }
        // An output between runs plays zeros and is left alone meanwhile, as it is through
        // a configure; one that is not at rest is stopped first.
        if self.resting.is_some() {
            self.power_down_sensors();
        }
        self.halt_output();
        self.power_down_sensors();
        self.stop_input_scan();
        if let Some(s) = self.shared.take() {
            s.driver().close();
        }
        self.end_service();
        self.state = State::Closed;
        Ok(())
    }

    fn take_warnings(&mut self) -> Vec<String> {
        std::mem::take(&mut self.warnings)
    }

    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        if self.state == State::Closed {
            return Err(HalError::NotConnected);
        }
        if self.state == State::Running {
            return Err(HalError::Config("configure() while running".into()));
        }
        Self::check_acq(acq).map_err(HalError::from)?;
        table
            .validate()
            .map_err(|e| HalError::Config(format!("channel table invalid: {e}")))?;
        let fresh = plan_from_table(
            table,
            &self.cfg.input_physicals(),
            &self.cfg.output_physicals(),
        )
        .map_err(HalError::from)?;
        self.end_output(false);
        self.stop_input_scan();
        let previous = (self.cfg.clone(), self.acq);
        let rate_before = self.actual_rate_hz;
        self.cfg = DtConfig {
            lookahead_blocks: self.cfg.lookahead_blocks,
            ..fresh
        };
        self.acq = *acq;
        if let Err(e) = self.apply_plan() {
            (self.cfg, self.acq) = previous;
            return Err(HalError::from(e));
        }
        let fits = self.cfg.output.is_some()
            && self.resting.as_ref().is_some_and(|b| {
                b.len() == ring::capacity_frames(self.lead, self.queue_limit, self.rate())
            })
            && self.actual_rate_hz == rate_before;
        if self.resting.is_some() && !fits {
            self.halt_output();
        }
        self.state = State::Configured;
        Ok(ConfiguredActual {
            actual_rate_hz: self.actual_rate_hz,
            block_frames: self.acq.block_frames,
            // The converters' delays are known, the start offset is not: it is
            // measured at each start, so nothing is claimed here.
            group_delay_frames: None,
        })
    }

    fn arm(&mut self) -> Result<(), HalError> {
        match self.state {
            State::Open | State::Configured | State::Stopped => {}
            other => {
                return Err(HalError::Config(format!(
                    "arm() requires Open/Configured/Stopped, was {other:?}"
                )))
            }
        }
        let shared = self.shared()?;
        if self.output_stop_pending() {
            // Retry here as well; the service thread is retrying too.
            self.halt_output();
            if self.output_stop_pending() {
                return Err(HalError::Io(
                    "the output scan from the last run has not stopped; its buffer is all zeros \
                     and the stop is being retried"
                        .into(),
                ));
            }
        }
        // A run that ended on the kept scan leaves no ring: one still here was
        // stopped, by the service thread or by a stop that had to be retried.
        if self.resting.is_some() && shared.ring().is_some() {
            self.halt_output();
        }
        if self.cut && self.cfg.output.is_some() {
            return Err(HalError::Io(
                "the output was stopped, and starting it again while the module is open can put \
                 a pulse of up to 10 V on it. Close the station and open it again"
                    .into(),
            ));
        }
        self.settle_iepe_inputs()?;
        if let Some(out) = self.cfg.output.as_ref() {
            let silence = ring::writer_silence_limit(self.acq.block_frames, self.rate());
            let mut r = OutputRing::new(
                self.lead,
                self.queue_limit,
                self.rate(),
                silence,
                out.ceiling_v,
            );
            if shared.driver().keeps_output() {
                // A run left it muted, or a program that has since gone; it plays silence by now.
                let muted = shared.driver().mute_output(false);
                muted.map_err(HalError::from)?;
                r = r.on_kept(self.kept_output(&shared)?);
                if self.ahead.is_none() {
                    self.watch_ahead(&shared)?;
                }
                if self.heard_at.is_none() {
                    self.mark_kept(&shared)?;
                }
            }
            *shared.ring() = Some(r);
        }
        self.pad_frames = 0;
        self.meter = OffsetMeter::new(if self.resting.is_some() {
            offset::KEPT_SEARCH_FRAMES
        } else {
            offset::SEARCH_FRAMES
        });
        self.meter_reported = false;
        if self.cfg.output.is_some() && self.input.as_ref().is_some_and(|i| !i.readback_live) {
            // A readback column of zeros would line up with any shift: say the
            // offset is unmeasured rather than measure it from nothing.
            self.meter_reported = true;
            self.warnings.push(
                "output-to-input offset not measured: the input scan runs without the output \
                 readback"
                    .into(),
            );
        }
        self.offset = None;
        self.stop_drive.clear();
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
        let shared = self.shared()?;
        // The present is the run's input frame zero. What the scan read
        // between runs is nobody's data, so a lapped ring is not an overrun
        // here.
        let st = shared.driver().input_status().map_err(HalError::from)?;
        if let Some(e) = st.error {
            return Err(HalError::from(e));
        }
        if let Some(inp) = self.input.as_mut() {
            let now = st.total_samples / inp.cols as u64;
            // The oldest frames may be overwritten while they are looked at.
            let from = inp.pos.max(now.saturating_sub(inp.frames * 3 / 4));
            let mut peak = vec![0.0f64; inp.cols];
            for f in from..now {
                for (c, p) in peak.iter_mut().enumerate() {
                    let v = inp.ring.get(((f % inp.frames) as usize) * inp.cols + c);
                    *p = p.max(v.abs());
                }
            }
            inp.pos = now;
            inp.base = now;
            let readback = inp.readback.then(|| peak[inp.cols - 1]);
            self.peak_before_start = self
                .columns()
                .into_iter()
                .map(|c| peak[c])
                .chain(readback)
                .collect();
        }
        let mut plays_in = 0;
        if self.cfg.output.is_some() {
            let mut g = shared.ring();
            let r = g.as_mut().ok_or(HalError::NotConnected)?;
            // Silence to the driver's lead plus the lookahead, after whatever
            // the caller prefilled.
            let want = r.taken_at_start() + self.lookahead as u64;
            if r.write < want {
                let pad = vec![0.0f32; (want - r.write) as usize];
                self.pad_frames = r.write(&pad) as u64;
            }
            let mut d = shared.driver();
            if self.resting.is_some() {
                let margin = (ABORT_SPLICE_MARGIN_S * self.actual_rate_hz).ceil() as u64;
                let from = match (self.ahead, self.input.as_ref()) {
                    (Some(g), Some(i)) => (i.base as i64 + g).max(0) as u64,
                    _ => 0,
                };
                match r.begin_on_kept(d.as_mut(), from, margin) {
                    Ok(at) => {
                        plays_in = match (self.heard_at, self.input.as_ref()) {
                            (Some(o), Some(i)) => r.heard_in(o, i.base),
                            _ => at,
                        }
                    }
                    Err(e) => {
                        r.trip(d.as_mut(), e.clone());
                        self.faulted = true;
                        return Err(HalError::from(e));
                    }
                }
            } else {
                d.set_output_frontier(Arc::clone(&r.frontier));
                Self::start_scan(d.as_mut(), &mut self.warnings, self.actual_rate_hz, &r.buf)?;
                r.started = true;
                let at = d.input_restarted_at().map_err(HalError::from)?;
                self.started_as_one = at.is_some();
                if let (Some(at), Some(i)) = (at, self.input.as_mut()) {
                    // What came in since the count was read above is not the run's.
                    i.pos = at / i.cols as u64;
                    i.base = i.pos;
                }
                r.last_write = Instant::now();
            }
            if let Err(e) = r.refresh(d.as_mut()) {
                r.trip(d.as_mut(), e.clone());
                return Err(HalError::from(e));
            }
            drop(d);
            drop(g);
            match Service::spawn(Arc::clone(&shared)) {
                Ok(s) => self.service = Some(s),
                Err(e) => {
                    // Nothing would watch the output: it must not run.
                    self.halt_output();
                    return Err(HalError::Io(format!(
                        "could not start the output service thread ({e}); the output was \
                         stopped and set to 0 V"
                    )));
                }
            }
        }
        self.check_first_block = !self.settle_channels().is_empty();
        self.state = State::Running;
        if let Err(e) = self.wait_for_first_frame(plays_in) {
            let _ = self.emergency_stop();
            self.faulted = true;
            return Err(e);
        }
        Ok(())
    }

    /// A run ends on the kept scan, which plays on in silence, and the next one is placed
    /// on it as this one was: heard as late, to the sample. Where the output and the input
    /// start as one, the output is stopped, and the next start is heard as late as this was.
    fn pause(&mut self) -> Result<bool, HalError> {
        // What ended the output before the pause, if anything did.
        let ended = self.ring_error();
        self.stop()?;
        if let Some(why) = ended {
            return Err(why);
        }
        let at_rest = self
            .shared
            .as_ref()
            .is_some_and(|s| s.ring().as_ref().is_none());
        let as_late = self.started_as_one || (self.resting.is_some() && !self.cut);
        Ok(as_late && !self.faulted && at_rest)
    }

    fn stop(&mut self) -> Result<(), HalError> {
        if matches!(self.state, State::Running | State::Armed) {
            let played = self.state == State::Running
                && self.cfg.output.is_some()
                && self.taper_and_drain(CONTROLLED_STOP_RAMP_MS);
            self.end_output(played);
            self.state = State::Stopped;
        }
        Ok(())
    }

    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let n_in = self.cfg.inputs.len();
        if n_in == 0 {
            return Err(HalError::Config("no input channels configured".into()));
        }
        match self.state {
            State::Running => {}
            State::Stopped => return Ok(InputRead::Ended),
            _ => return Err(HalError::NotConnected),
        }
        if let Some(e) = self.ring_error() {
            return Err(e);
        }
        if self.cfg.output.is_some() && !crate::control_thread::raise() && !self.class_refused {
            self.class_refused = true;
            self.warnings.push(
                "macOS refused the real-time class for the thread that drives: a busy Mac may \
                 stop the run"
                    .into(),
            );
        }
        let want = (out.len() / n_in).min(self.acq.block_frames) as u64;
        if want == 0 {
            return Err(HalError::Config(format!(
                "read_input buffer holds {} samples, smaller than one {n_in}-channel frame",
                out.len()
            )));
        }
        let timeout = Duration::from_secs_f64(
            (READ_TIMEOUT_BLOCKS * want as f64 / self.rate()).max(MIN_READ_TIMEOUT_S),
        ) + self.shared()?.driver().input_late_by();
        let until = Instant::now() + timeout;
        let ready = loop {
            let ready = match self.input_ready() {
                Ok(n) => n,
                Err(e) => {
                    self.faulted = true;
                    return Err(HalError::from(e));
                }
            };
            if ready >= want || Instant::now() >= until {
                break ready;
            }
            std::thread::sleep(READ_POLL);
        };
        if ready == 0 {
            return Ok(InputRead::NoDataYet);
        }
        let got = ready.min(want);
        let first = self.input.as_ref().map(|i| i.pos - i.base).unwrap_or(0);
        if let Err(e) = self.take_frames(got) {
            self.faulted = true;
            return Err(HalError::from(e));
        }
        let width = n_in + usize::from(self.cfg.output.is_some());
        let got = got as usize;
        if std::mem::take(&mut self.check_first_block) {
            for (c, i) in self.cfg.inputs.iter().enumerate() {
                if i.interface != DtInterface::Iepe {
                    continue;
                }
                let rail = hertzforge_hal::INPUT_OVERLOAD_FRACTION * i.range_volts();
                if let Some(v) = (0..got)
                    .map(|f| self.scratch[f * width + c])
                    .find(|v| v.abs() >= rail)
                {
                    self.warnings.push(format!(
                        "IEPE input {} read {v:.2} V, its rail, in the first block after this \
                         start: its current went off after the settle. Check the bench before \
                         driving",
                        i.physical
                    ));
                }
            }
        }
        for f in 0..got {
            for (c, i) in self.cfg.inputs.iter().enumerate() {
                out[f * n_in + c] = i.to_eu(self.scratch[f * width + c]) as f32;
            }
        }
        if self.cfg.output.is_some() && !self.meter_reported {
            let scratch = &self.scratch;
            self.meter
                .note_readback(first, (0..got).map(|f| scratch[f * width + n_in] as f32));
            self.note_offset();
        }
        self.frames_read += got as u64;
        self.latch_overloads(&out[..got * n_in]);
        Ok(InputRead::Frames(got))
    }

    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        if self.cfg.output.is_none() {
            return Err(HalError::Unsupported("no drive channel configured"));
        }
        if !matches!(self.state, State::Armed | State::Running) {
            return Err(HalError::Config(format!(
                "write_drive() requires Armed or Running, was {:?}",
                self.state
            )));
        }
        let shared = self.shared()?;
        let (n, clipped) = {
            let mut g = shared.ring();
            let r = g.as_mut().ok_or(HalError::NotConnected)?;
            if let Some(why) = r.tripped.clone() {
                self.faulted = true;
                return Err(HalError::from(why));
            }
            if r.started {
                let mut d = shared.driver();
                // The verdict too, not only the refresh: a writer that comes
                // back after the driver passed the frontier must hear the
                // underrun, not fill slots that have already played.
                if let Some(e) = r.check(d.as_mut()).or_else(|| r.too_late()) {
                    self.faulted = true;
                    return Err(HalError::from(e));
                }
            }
            let first = r.write;
            let n = r.write(drive);
            // Drive frames are counted from the ring's first frame; the
            // caller's prefill and the start's silence are in it.
            self.meter.note_drive(first, &drive[..n]);
            (n, std::mem::take(&mut r.clipped))
        };
        if clipped > 0 {
            let c = self
                .cfg
                .output
                .as_ref()
                .map(|o| o.ceiling_v)
                .unwrap_or(OUTPUT_RANGE_V);
            self.warnings.push(format!(
                "{clipped} drive sample(s) beyond the +/-{c} V ceiling were clipped to it"
            ));
        }
        self.frames_written += n as u64;
        Ok(n)
    }

    fn output_space(&mut self) -> Option<usize> {
        self.cfg.output.as_ref()?;
        let shared = self.shared.clone()?;
        let mut g = shared.ring();
        let Some(r) = g.as_mut() else {
            return Some(0);
        };
        if r.started {
            let mut d = shared.driver();
            if r.tripped.is_none() && r.check(d.as_mut()).is_some() {
                self.faulted = true;
                return Some(0);
            }
        }
        Some(r.free())
    }

    fn input_overloads(&mut self) -> Vec<bool> {
        self.overloads.clone()
    }

    fn poll_status(&mut self) -> BackendStatus {
        let overloaded: Vec<String> = self
            .cfg
            .inputs
            .iter()
            .zip(self.overloads.iter())
            .filter(|(_, o)| **o)
            .map(|(i, _)| i.physical.clone())
            .collect();
        let tripped = self
            .shared
            .as_ref()
            .and_then(|s| s.ring().as_ref().and_then(|r| r.tripped.clone()));
        let mut message = format!(
            "{:?}; {} Hz actual; clock {:?}; in {} / out {} ch; frames r/w {}/{}",
            self.state,
            self.actual_rate_hz,
            self.clock,
            self.cfg.inputs.len(),
            self.cfg.n_outputs(),
            self.frames_read,
            self.frames_written,
        );
        if self.emulated {
            message.push_str("; EMULATED");
        }
        if !overloaded.is_empty() {
            message.push_str(&format!("; INPUT OVERLOAD on {}", overloaded.join(", ")));
        }
        if let Some(t) = &tripped {
            message.push_str(&format!("; OUTPUT STOPPED: {t}"));
        }
        if !self.warnings.is_empty() {
            message.push_str(&format!(
                "; {} warning(s), latest: {}",
                self.warnings.len(),
                self.warnings.last().cloned().unwrap_or_default()
            ));
        }
        BackendStatus {
            connected: self.shared.is_some() && self.state != State::Closed,
            faulted: self.faulted || tripped.is_some(),
            message,
            sample_counter: self.frames_read,
            epoch: 0,
        }
    }

    /// The output is muted at once, where the driver can: what it still holds is half a second
    /// or more. The taper replaces the rest of the drive either way.
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        let playing = self.state == State::Running && self.cfg.output.is_some();
        if let Some(shared) = self.shared.clone().filter(|_| playing) {
            let muted = shared.driver().mute_output(true);
            if let Err(e) = muted {
                self.warnings.push(format!(
                    "the output could not be muted ({e}); it tapers once what the driver holds \
                     has played"
                ));
            }
        }
        let played = playing && self.abort_taper();
        self.end_output(played);
        // An abort ends the test: the input scan goes too, and the next arm
        // settles again.
        self.stop_input_scan();
        if matches!(self.state, State::Running | State::Armed) {
            self.state = State::Stopped;
        }
        Ok(())
    }

    fn take_stop_drive(&mut self) -> Vec<f32> {
        std::mem::take(&mut self.stop_drive)
    }

    /// The driver holds the drive for half a second or more; a loop keeps only a taper.
    fn reserve_frames(&self) -> usize {
        crate::output_reserve_frames(self.rate())
    }

    fn output_step_v(&self) -> Option<f64> {
        self.cfg.output.as_ref().map(|_| OUTPUT_STEP_V)
    }
}

impl Drop for Dt9837Backend {
    fn drop(&mut self) {
        if self.state == State::Closed {
            return;
        }
        if std::thread::panicking() {
            // Unwinding: no taper, nothing that could panic again. Stop the
            // output at 0 V and release the module.
            self.halt_output();
            self.stop_input_scan();
            if let Some(s) = self.shared.take() {
                s.driver().close();
            }
            self.state = State::Closed;
            return;
        }
        let _ = self.close();
    }
}

#[cfg(test)]
impl Dt9837Backend {
    /// A backend on any driver (tests only).
    pub(crate) fn with_driver(
        driver: Box<dyn DtDriver>,
        cfg: DtConfig,
        acq: AcquisitionConfig,
    ) -> Self {
        let mut b = Self::new(DriverChoice::Native, cfg, acq);
        b.pending = Some(driver);
        b
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::clock::DriverBinding;
    use crate::driver::{DeviceDescriptor, InputSetup, ScanState};

    /// The emulator dressed as something else: its devices relabelled, its
    /// rates optionally split.
    struct Disguised {
        inner: Emulator,
        id: String,
        simulated: bool,
        split_rates: bool,
        timed_hz: Option<(f64, f64)>,
    }

    impl DtDriver for Disguised {
        fn list_devices(&mut self) -> Result<Vec<DeviceDescriptor>, DtError> {
            let mut d = self.inner.list_devices()?;
            for x in &mut d {
                x.id = self.id.clone();
                x.simulated = self.simulated;
            }
            Ok(d)
        }
        fn open(&mut self, _id: &str) -> Result<(), DtError> {
            let id = self.inner.list_devices()?[0].id.clone();
            self.inner.open(&id)
        }
        fn identity(&mut self) -> Result<(String, String, String), DtError> {
            self.inner.identity()
        }
        fn configure_input(&mut self, c: u32, s: InputSetup) -> Result<(), DtError> {
            self.inner.configure_input(c, s)
        }
        fn probe_rates(&mut self, r: f64, o: bool) -> Result<(f64, Option<f64>), DtError> {
            let (i, out) = self.inner.probe_rates(r, o)?;
            Ok((
                i,
                if self.split_rates {
                    out.map(|x| x + 1.0)
                } else {
                    out
                },
            ))
        }
        fn start_input_scan(&mut self, s: &InputScanSpec, b: &ScanBuffer) -> Result<f64, DtError> {
            self.inner.start_input_scan(s, b)
        }
        fn input_status(&mut self) -> Result<ScanState, DtError> {
            self.inner.input_status()
        }
        fn stop_input_scan(&mut self) -> Result<(), DtError> {
            self.inner.stop_input_scan()
        }
        fn start_output_scan(&mut self, r: f64, b: &ScanBuffer) -> Result<f64, DtError> {
            self.inner.start_output_scan(r, b)
        }
        fn output_status(&mut self) -> Result<ScanState, DtError> {
            self.inner.output_status()
        }
        fn stop_output_scan(&mut self) -> Result<(), DtError> {
            self.inner.stop_output_scan()
        }
        fn write_output_value(&mut self, v: f64) -> Result<(), DtError> {
            self.inner.write_output_value(v)
        }
        fn output_lead_frames(&self, r: f64) -> usize {
            self.inner.output_lead_frames(r)
        }
        fn close(&mut self) {
            self.inner.close()
        }
        fn clock_binding(&self) -> (DriverBinding, &'static str) {
            self.inner.clock_binding()
        }
        fn abort_timed_hz(&self) -> Option<(f64, f64)> {
            self.timed_hz
        }
        fn zero_after_stop(&self) -> Duration {
            self.inner.zero_after_stop()
        }
        fn keeps_output(&self) -> bool {
            self.inner.keeps_output()
        }
    }

    fn disguised(id: &str, simulated: bool, split_rates: bool) -> Box<dyn DtDriver> {
        Box::new(disguise(id, simulated, split_rates))
    }

    fn disguise(id: &str, simulated: bool, split_rates: bool) -> Disguised {
        Disguised {
            inner: Emulator::new(EmulatorParams {
                speed: 0.0,
                ..EmulatorParams::default()
            }),
            id: id.into(),
            simulated,
            split_rates,
            timed_hz: None,
        }
    }

    fn plan(dev: &str) -> DtConfig {
        DtConfig::from_physical(&[format!("{dev}/ai0")], &[format!("{dev}/ao0")]).unwrap()
    }

    #[test]
    fn a_real_card_never_claims_a_shared_clock_nor_a_bound_nobody_timed() {
        // A real module, and two that look half emulated: neither the flag
        // alone nor the prefix alone makes a module the emulator.
        for (id, simulated) in [
            ("uldaq:01ABCDEF", false),
            ("uldaq:01ABCDEF", true),
            ("emulated:DT9837A-0", false),
        ] {
            let mut b = Dt9837Backend::with_driver(
                disguised(id, simulated, false),
                plan(id),
                AcquisitionConfig::new(51_200.0, 1024),
            );
            b.open().unwrap();
            let caps = b.caps();
            assert_eq!(
                caps.clock,
                ClockDomain::Unknown,
                "{id} simulated={simulated}"
            );
            assert_eq!(caps.abort_latency_bound, None, "{id} simulated={simulated}");
            assert!(!b.identity().unwrap().emulated);
            assert!(caps.native_modes.is_empty());
        }
    }

    /// The stops timed on a card with a meter on its output, worst at each rate, ms.
    #[test]
    fn a_real_cards_abort_bound_is_past_every_stop_timed_and_only_where_timed() {
        let id = "uldaq:01ABCDEF";
        let bound = |rate: f64, timed: bool| {
            let mut b = Dt9837Backend::with_driver(
                Box::new(Disguised {
                    timed_hz: timed.then_some((10_000.0, 51_200.0)),
                    ..disguise(id, false, false)
                }),
                plan(id),
                AcquisitionConfig::new(rate, 1024),
            );
            b.open().unwrap();
            b.caps().abort_latency_bound
        };
        for (rate, worst_ms) in [
            (51_200.0, 444.9),
            (46_875.0, 490.1),
            (25_600.0, 523.7),
            (12_800.0, 698.0),
            (10_000.0, 893.7),
        ] {
            let ms = bound(rate, true).expect("timed").as_secs_f64() * 1e3;
            assert!(ms > worst_ms + 80.0, "{rate} Hz: {ms} for {worst_ms}");
            assert_eq!(
                bound(rate, false),
                None,
                "{rate} Hz on a driver never timed"
            );
        }
        assert_eq!(bound(52_734.0, true), None, "past the highest rate timed");
    }

    #[test]
    fn the_emulator_claims_shared_and_states_its_abort_bound() {
        let id = EmulatorParams::default().device_id();
        let mut b = Dt9837Backend::with_driver(
            disguised(&id, true, false),
            plan(&id),
            AcquisitionConfig::new(51_200.0, 1024),
        );
        b.open().unwrap();
        let caps = b.caps();
        assert_eq!(caps.clock, ClockDomain::Shared);
        let bound = caps
            .abort_latency_bound
            .expect("the emulator states a bound");
        // The lead (24576 frames at 51.2 kHz) alone is 480 ms.
        assert!(bound > Duration::from_millis(480), "{bound:?}");
    }

    #[test]
    fn a_drive_configuration_with_split_or_sub_10_khz_rates_is_refused() {
        let id = "uldaq:01ABCDEF";
        let mut b = Dt9837Backend::with_driver(
            disguised(id, false, true),
            plan(id),
            AcquisitionConfig::new(51_200.0, 1024),
        );
        let e = b.open().unwrap_err().to_string();
        assert!(e.contains("one rate"), "{e}");

        let mut b = Dt9837Backend::with_driver(
            disguised(id, false, false),
            plan(id),
            AcquisitionConfig::new(5_000.0, 256),
        );
        let e = b.open().unwrap_err().to_string();
        assert!(e.contains("10000 Hz or more"), "{e}");

        // Without the output, 5 kHz is fine.
        let cfg = DtConfig::from_physical(&[format!("{id}/ai0")], &[]).unwrap();
        let mut b = Dt9837Backend::with_driver(
            disguised(id, false, false),
            cfg,
            AcquisitionConfig::new(5_000.0, 256),
        );
        b.open().unwrap();
    }

    /// If the thread that watches the output cannot start, the output scan
    /// that start just began is stopped at 0 V before the error returns.
    #[test]
    fn a_service_that_cannot_start_leaves_no_output_running() {
        let emu = Emulator::new(EmulatorParams {
            output_lead_frames: Some(64),
            ..EmulatorParams::default()
        });
        let p = emu.probe();
        let id = EmulatorParams::default().device_id();
        let cfg = DtConfig::from_physical(&[format!("{id}/ai0")], &[format!("{id}/ao0")]).unwrap();
        let mut b = Dt9837Backend::with_emulator(emu, cfg, AcquisitionConfig::new(10_000.0, 200));
        b.open().unwrap();
        b.arm().unwrap();
        crate::ring::FAIL_NEXT_SPAWN.with(|f| f.set(true));
        let e = b.start().unwrap_err();
        assert!(e.to_string().contains("service thread"), "{e}");
        assert!(!p.output_running(), "the output runs unwatched");
        assert_eq!(p.pin_v(), 0.0);
    }

    /// The thread that reads gets the class that wakes it on time, where the run drives, and
    /// so does the driver's thread, which every look at the module waits on. What the class is
    /// worth is in [`crate::control_thread`].
    #[cfg(target_os = "macos")]
    #[test]
    fn the_threads_that_keep_a_run_going_are_woken_on_time() {
        let raised = |drives: bool| {
            // Named: one with no name may be taken for the library's in another test.
            let named = std::thread::Builder::new().name("reads".into());
            let ran = named.spawn(move || {
                let id = EmulatorParams::default().device_id();
                let out = if drives {
                    vec![format!("{id}/ao0")]
                } else {
                    vec![]
                };
                let cfg = DtConfig::from_physical(&[format!("{id}/ai0")], &out).unwrap();
                let emu = Emulator::new(EmulatorParams::default());
                let acq = AcquisitionConfig::new(10_000.0, 200);
                let mut b = Dt9837Backend::with_emulator(emu, cfg, acq);
                b.open().unwrap();
                b.arm().unwrap();
                b.start().unwrap();
                assert!(!crate::control_thread::raised(), "before it reads");
                b.read_input(&mut [0.0; 200]).unwrap();
                crate::control_thread::raised()
            });
            ran.unwrap().join().unwrap()
        };
        assert_eq!((raised(false), raised(true)), (false, true));
    }

    /// Seconds to settle on an offset drifting `uv` microvolts a half second; `None` at the limit.
    fn settles_on(range_v: f64, uv: f64) -> Option<f64> {
        let ch = SettleChannel {
            physical: "ai2".into(),
            table_index: Some(1),
            column: 0,
            range_v,
        };
        let mut w = settle_watch(vec![ch], 1, 1000.0);
        for n in 0.. {
            let block: Vec<f64> = (0..100)
                .map(|k| (n * 100 + k) as f64 / 500.0 * uv * 1e-6)
                .collect();
            match w.feed(&block, 100) {
                SettleState::Pending => {}
                SettleState::Settled => return Some(w.elapsed_s()),
                SettleState::TimedOut => return None,
            }
        }
        None
    }

    #[test]
    fn a_still_sensor_settles_alike_on_both_ranges() {
        for range in [1.0, 10.0] {
            assert_eq!(settles_on(range, 60.0), Some(1.0), "+/-{range} V");
            assert_eq!(settles_on(range, 150.0), None, "+/-{range} V");
        }
    }

    #[test]
    fn caps_before_open_claim_nothing() {
        let b = Dt9837Backend::new(
            DriverChoice::Emulator,
            plan("emulated:DT9837A-0"),
            AcquisitionConfig::new(51_200.0, 1024),
        );
        let caps = b.caps();
        assert_eq!(caps.clock, ClockDomain::Unknown);
        assert_eq!(caps.abort_latency_bound, None);
        assert_eq!(caps.loop_owner, LoopOwner::HostClosesLoop);
        assert_eq!(b.output_step_v(), Some(20.0 / 16_777_216.0));
    }
}
