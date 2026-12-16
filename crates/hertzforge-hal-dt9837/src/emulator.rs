//! The DT9837A emulator: a model of the module written from its manual's
//! numbers, behind the same driver seam as the real binding.
//!
//! It is a MODEL, and says where it guesses:
//!
//! - **Rates.** The manual sets the converter clock to the sample rate times 512
//!   from a 48 MHz reference through a PLL, so the rate a scan gets is not the
//!   rate it asked for. [`pll_rate`] models that as `48 MHz * P / Q` (VCO 100 to
//!   400 MHz) divided by an integer `N` and a power-of-two post-divider, and
//!   picks the closest. The real PLL's register limits are not modelled; the
//!   ladder is the right shape, not the real card's exact values. Inputs run
//!   195.3125 Hz to 52.734 kHz, the output 10 kHz to 52.734 kHz; a rate under
//!   the minimum is raised to it (as the library does), one over the maximum
//!   is refused.
//! - **Inputs** saturate at their range. An IEPE input sees the sensor's bias
//!   step when its current comes on, decaying through the AC coupling's
//!   0.1 Hz corner (the DT9837A's, from the manual); the signal itself goes
//!   through the same first-order high-pass when AC coupled.
//! - **Output.** The library takes drive from the host's circular buffer ahead
//!   of the pin (its USB transfers in flight plus the module's 8192-sample
//!   FIFO: the "lead"), copying it at the moment it is taken, and replays the
//!   buffer circularly for as long as the scan runs. The emulator does exactly
//!   that, so drive the host leaves behind in the buffer IS replayed. The
//!   converter adds 29 samples of delay. When the output scan stops, the pin
//!   holds its last value (the manual does not say what the real card does;
//!   holding is the pessimistic guess) until a single value is written. On
//!   unplug the pin goes to 0 V (no power).
//! - **Readback.** The output, read back as the last input column, quantised
//!   to 16 bits over +/-10 V.
//! - **Timing.** Both scans run off one simulated clock, so the emulator's
//!   clock domain is `Shared` by construction. An input scan started `d`
//!   frames after the output sees drive written at output frame `k` at input
//!   frame `k + 29 - d`, plus [`EmulatorParams::io_start_offset_frames`].
//!
//! The simulated clock is wall time times [`EmulatorParams::speed`], plus
//! whatever [`EmulatorProbe::advance`] adds. Speed 0 is a fully manual clock
//! for tests that want every frame placed by hand. The simulation catches up
//! lazily whenever a status is asked for, with the full history, so a host
//! that stops calling sees what the device did meanwhile, as it would on a
//! card that runs on its own.

use crate::driver::{
    Coupling, DeviceDescriptor, DtDriver, InputRange, InputScanSpec, InputSetup, ScanBuffer,
    ScanState, ERR_BAD_RATE, ERR_DEV_NOT_CONNECTED, ERR_OVERRUN, ERR_UNDERRUN,
};
use crate::error::DtError;
use std::collections::VecDeque;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Instant;

/// The device-id prefix every emulated module carries. No real device id is
/// built with it (real ids start `uldaq:`).
pub const EMULATED_PREFIX: &str = "emulated:";

/// Input rate limits, Hz (manual).
pub const INPUT_MIN_HZ: f64 = 195.3125;
pub const INPUT_MAX_HZ: f64 = 52_734.0;
/// Output rate limits, Hz (manual).
pub const OUTPUT_MIN_HZ: f64 = 10_000.0;
pub const OUTPUT_MAX_HZ: f64 = 52_734.0;
/// The output converter's delay, samples (manual: "29 clock pulses").
pub const DAC_DELAY_FRAMES: usize = 29;
/// The DT9837A's AC-coupling corner, Hz (manual).
pub const AC_CORNER_HZ: f64 = 0.1;
/// A typical IEPE sensor bias, volts.
pub const DEFAULT_IEPE_BIAS_V: f64 = 10.0;
/// The module's output FIFO, samples (manual).
pub const OUTPUT_FIFO_SAMPLES: usize = 8192;

// The library's output transfers (its USB code): up to 32 in flight, each about
// 10 ms of samples rounded up to whole 512-byte packets, at most 16384 bytes,
// 4 bytes per output sample.
const XFER_COUNT: usize = 32;
const STAGE_S: f64 = 0.010;
const PACKET_BYTES: usize = 512;
const MAX_STAGE_BYTES: usize = 16_384;
const AO_SAMPLE_BYTES: usize = 4;

/// How many samples the library holds ahead of the output pin at `rate_hz`:
/// its transfers in flight plus the module's FIFO.
pub fn uldaq_output_lead_frames(rate_hz: f64) -> usize {
    let bytes = (STAGE_S * rate_hz * AO_SAMPLE_BYTES as f64).ceil() as usize;
    let bytes = bytes.div_ceil(PACKET_BYTES) * PACKET_BYTES;
    let bytes = bytes.clamp(PACKET_BYTES, MAX_STAGE_BYTES);
    XFER_COUNT * (bytes / AO_SAMPLE_BYTES) + OUTPUT_FIFO_SAMPLES
}

/// The rate the PLL model gives for `rate_hz` (see the module notes: a model,
/// not the real card's register set).
pub fn pll_rate(rate_hz: f64) -> f64 {
    const REF_HZ: f64 = 48.0e6;
    const TICKS: f64 = 512.0;
    let target = rate_hz * TICKS;
    let mut best = (f64::INFINITY, rate_hz);
    for post in [1u32, 2, 4, 8, 16, 32, 64, 128] {
        for n in 4u32..=127 {
            let vco = target * f64::from(post) * f64::from(n);
            if !(100.0e6..=400.0e6).contains(&vco) {
                continue;
            }
            for q in 2u32..=129 {
                let p = (vco * f64::from(q) / REF_HZ).round();
                if p < 1.0 {
                    continue;
                }
                let actual = REF_HZ * p / f64::from(q) / f64::from(n) / f64::from(post) / TICKS;
                let err = (actual - rate_hz).abs();
                if err < best.0 {
                    best = (err, actual);
                }
            }
        }
    }
    best.1
}

fn rate_for(rate_hz: f64, min: f64, max: f64, what: &str) -> Result<f64, DtError> {
    if !(rate_hz.is_finite() && rate_hz > 0.0) {
        return Err(bad_rate(what, rate_hz));
    }
    // A hair over the maximum is the maximum (the manual's 52.734 kHz is rounded).
    if rate_hz > max * (1.0 + 1e-6) {
        return Err(bad_rate(what, rate_hz));
    }
    Ok(pll_rate(rate_hz.clamp(min, max)))
}

fn bad_rate(what: &str, rate_hz: f64) -> DtError {
    DtError::Driver {
        code: ERR_BAD_RATE,
        text: "rate parameter out of range".into(),
        context: format!("emulated {what} scan at {rate_hz} Hz"),
    }
}

fn not_connected(context: &str) -> DtError {
    DtError::Driver {
        code: ERR_DEV_NOT_CONNECTED,
        text: "device not connected".into(),
        context: format!("emulated module: {context}"),
    }
}

/// A plant: given the simulated time and the output's analog value, fill the
/// four inputs' raw volts (before coupling and saturation).
pub type Plant = Box<dyn FnMut(f64, f64, &mut [f64; 4]) + Send>;

/// What the emulated module is and how it behaves.
#[derive(Debug, Clone)]
pub struct EmulatorParams {
    /// Simulated seconds per wall second. 0 is a manual clock.
    pub speed: f64,
    /// Wire the output into input 0. Replaced by any plant set on the probe.
    pub loopback: bool,
    /// Frames the input scan starts after its start call (a model of the gap
    /// between the two USB start commands). Negative is not allowed.
    pub io_start_offset_frames: usize,
    /// The bias an IEPE sensor sits at, volts.
    pub iepe_bias_v: f64,
    /// The AC-coupling corner, Hz.
    pub ac_corner_hz: f64,
    /// Samples the driver holds ahead of the pin; `None` is the library's lead.
    pub output_lead_frames: Option<usize>,
    /// The product name the module reports (to exercise the refusal of other
    /// variants).
    pub product: String,
    pub serial: String,
    pub firmware: String,
}

impl Default for EmulatorParams {
    fn default() -> Self {
        EmulatorParams {
            speed: 1.0,
            loopback: true,
            io_start_offset_frames: 0,
            iepe_bias_v: DEFAULT_IEPE_BIAS_V,
            ac_corner_hz: AC_CORNER_HZ,
            output_lead_frames: None,
            product: crate::PRODUCT.to_string(),
            serial: "EMU00001".to_string(),
            firmware: "emulator".to_string(),
        }
    }
}

impl EmulatorParams {
    /// The id the module is listed under.
    pub fn device_id(&self) -> String {
        format!("{EMULATED_PREFIX}{}-0", self.product)
    }
}

/// An emulated DT9837A, as a driver. Clone the [`EmulatorProbe`] before handing
/// it to a backend to watch and steer it.
pub struct Emulator {
    sim: Arc<Mutex<Sim>>,
}

/// A handle onto a running [`Emulator`]: advance its clock, read what the
/// output pin did, change the plant, inject faults.
#[derive(Clone)]
pub struct EmulatorProbe {
    sim: Arc<Mutex<Sim>>,
}

impl Emulator {
    pub fn new(params: EmulatorParams) -> Self {
        Emulator {
            sim: Arc::new(Mutex::new(Sim::new(params))),
        }
    }

    pub fn probe(&self) -> EmulatorProbe {
        EmulatorProbe {
            sim: Arc::clone(&self.sim),
        }
    }

    fn lock(&self) -> MutexGuard<'_, Sim> {
        self.sim.lock().unwrap_or_else(|p| p.into_inner())
    }
}

impl EmulatorProbe {
    fn lock(&self) -> MutexGuard<'_, Sim> {
        self.sim.lock().unwrap_or_else(|p| p.into_inner())
    }

    /// Move the simulated clock on by `seconds`, catching the scans up.
    pub fn advance(&self, seconds: f64) {
        let mut s = self.lock();
        s.manual_s += seconds.max(0.0);
        s.catch_up();
    }

    /// The simulated time, seconds.
    pub fn now_s(&self) -> f64 {
        self.lock().now()
    }

    /// Every sample the output converter has taken off its FIFO, in order,
    /// across every output scan (before the converter's delay).
    pub fn dac_history(&self) -> Vec<f64> {
        let mut s = self.lock();
        s.catch_up();
        s.dac.clone()
    }

    /// The output pin's value now, volts.
    pub fn pin_v(&self) -> f64 {
        let mut s = self.lock();
        s.catch_up();
        let t = s.now();
        s.analog_at(t)
    }

    /// Replace the wiring: `plant(t, drive_v, inputs)`.
    pub fn set_plant(&self, plant: Plant) {
        self.lock().plant = Some(plant);
    }

    /// Wire the output into input 0, or not (ignored while a plant is set).
    pub fn set_loopback(&self, on: bool) {
        self.lock().params.loopback = on;
    }

    /// The first `samples` samples of the next input frame land now, and
    /// the input count includes them (fewer than a frame's columns).
    pub fn land_partial_input_frame(&self, samples: usize) {
        let mut s = self.lock();
        s.catch_up();
        s.land_partial_input(samples);
    }

    /// Whole input frames landed since the input scan started.
    pub fn input_frames(&self) -> u64 {
        let mut s = self.lock();
        s.catch_up();
        s.input.as_ref().map_or(0, |i| i.frames)
    }

    /// Every output status call panics from now on (a fault in the code
    /// that watches the output).
    pub fn panic_on_output_status(&self) {
        self.lock().status_panics = true;
    }

    /// The next `n` output stops fail and leave the scan running (0 clears).
    pub fn fail_output_stops(&self, n: u32) {
        self.lock().failing_stops = n;
    }

    /// The input scan stops with the library's overrun error.
    pub fn inject_input_overrun(&self) {
        let mut s = self.lock();
        s.catch_up();
        if let Some(i) = s.input.as_mut() {
            if i.running {
                i.running = false;
                i.error = Some(ERR_OVERRUN);
            }
        }
    }

    /// The output scan stops with the library's underrun error (the USB side
    /// fell behind). The pin holds its last value.
    pub fn inject_output_underrun(&self) {
        let mut s = self.lock();
        s.catch_up();
        let t = s.now();
        s.end_output(t, Some(ERR_UNDERRUN));
    }

    /// Unplug the module: both scans stop, the pin goes to 0 V, every later
    /// call answers "device not connected".
    pub fn unplug(&self) {
        let mut s = self.lock();
        s.catch_up();
        let t = s.now();
        s.end_output(t, None);
        if let Some(i) = s.input.as_mut() {
            i.running = false;
        }
        s.timeline.push(Event::Level { t, v: 0.0 });
        s.unplugged = true;
    }

    /// True while the output scan runs.
    pub fn output_running(&self) -> bool {
        let mut s = self.lock();
        s.catch_up();
        s.output.as_ref().is_some_and(|o| o.running)
    }

    /// True while the input scan runs.
    pub fn input_running(&self) -> bool {
        let mut s = self.lock();
        s.catch_up();
        s.input.as_ref().is_some_and(|i| i.running)
    }

    /// How many output scans and input scans have been started.
    pub fn scans_started(&self) -> (usize, usize) {
        let s = self.lock();
        (s.output_starts, s.input_starts)
    }

    /// The current front end of input `channel`.
    pub fn input_setup(&self, channel: u32) -> Option<(InputRange, Coupling, bool)> {
        let s = self.lock();
        s.front
            .get(channel as usize)
            .map(|f| (f.range, f.coupling, f.iepe_on_at.is_some()))
    }
}

// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy)]
struct Front {
    range: InputRange,
    coupling: Coupling,
    /// Simulated time the IEPE current came on.
    iepe_on_at: Option<f64>,
}

enum Event {
    /// The pin is set to `v` from `t` (a single-value write, power loss).
    Level { t: f64, v: f64 },
    /// An output scan's converter starts at `t`; its samples are
    /// `dac[first..]` at `rate`.
    Segment {
        t: f64,
        rate: f64,
        first: usize,
        /// The pin's value before the segment's first sample comes through.
        before: f64,
        /// When the scan stopped and the value it held.
        end: Option<(f64, f64)>,
    },
}

impl Event {
    fn t(&self) -> f64 {
        match self {
            Event::Level { t, .. } | Event::Segment { t, .. } => *t,
        }
    }
}

struct OutScan {
    ring: ScanBuffer,
    rate: f64,
    t0: f64,
    lead: usize,
    /// Samples taken from the ring.
    taken: u64,
    /// Samples converted (gone through the FIFO to the converter).
    converted: u64,
    in_flight: VecDeque<f64>,
    running: bool,
    error: Option<i32>,
    /// Index of this scan's segment in the timeline.
    segment: usize,
}

struct InScan {
    ring: ScanBuffer,
    spec: InputScanSpec,
    rate: f64,
    t0: f64,
    frames: u64,
    running: bool,
    error: Option<i32>,
    /// High-pass state per analog channel: (previous input, previous output).
    hp: Vec<(f64, f64)>,
    /// Samples of frame `frames` already landed.
    partial: usize,
    /// Frame `frames`, computed when part of it landed.
    pending: Option<[f64; 5]>,
}

struct Sim {
    params: EmulatorParams,
    origin: Instant,
    manual_s: f64,
    opened: bool,
    unplugged: bool,
    front: [Front; 4],
    plant: Option<Plant>,
    timeline: Vec<Event>,
    dac: Vec<f64>,
    output: Option<OutScan>,
    input: Option<InScan>,
    output_starts: usize,
    input_starts: usize,
    /// Output stops still to refuse.
    failing_stops: u32,
    /// The output status call panics.
    status_panics: bool,
}

impl Sim {
    fn new(params: EmulatorParams) -> Self {
        let front = Front {
            range: InputRange::Bip10V,
            coupling: Coupling::Dc,
            iepe_on_at: None,
        };
        Sim {
            params,
            origin: Instant::now(),
            manual_s: 0.0,
            opened: false,
            unplugged: false,
            front: [front; 4],
            plant: None,
            timeline: vec![Event::Level {
                t: f64::NEG_INFINITY,
                v: 0.0,
            }],
            dac: Vec::new(),
            output: None,
            input: None,
            output_starts: 0,
            input_starts: 0,
            failing_stops: 0,
            status_panics: false,
        }
    }

    fn now(&self) -> f64 {
        self.origin.elapsed().as_secs_f64() * self.params.speed + self.manual_s
    }

    fn check(&self, context: &str) -> Result<(), DtError> {
        if self.unplugged {
            return Err(not_connected(context));
        }
        if !self.opened {
            return Err(DtError::Config(format!(
                "emulated module: {context} before open"
            )));
        }
        Ok(())
    }

    /// The pin's analog value at `t`.
    fn analog_at(&self, t: f64) -> f64 {
        let Some(ev) = self.timeline.iter().rev().find(|e| e.t() <= t) else {
            return 0.0;
        };
        match ev {
            Event::Level { v, .. } => *v,
            Event::Segment {
                t: t0,
                rate,
                first,
                before,
                end,
            } => {
                if let Some((te, held)) = end {
                    if t >= *te {
                        return *held;
                    }
                }
                let k = ((t - t0) * rate + 1e-9).floor() as i64 - DAC_DELAY_FRAMES as i64;
                if k < 0 {
                    return *before;
                }
                let idx = first + k as usize;
                self.dac
                    .get(idx)
                    .or_else(|| self.dac.last())
                    .copied()
                    .unwrap_or(*before)
            }
        }
    }

    fn end_output(&mut self, t: f64, error: Option<i32>) {
        let Some(o) = self.output.as_mut() else {
            return;
        };
        if !o.running {
            return;
        }
        o.running = false;
        o.error = error;
        let seg = o.segment;
        let held = self.analog_at(t);
        if let Some(Event::Segment { end, .. }) = self.timeline.get_mut(seg) {
            *end = Some((t, held));
        }
    }

    /// Bring both scans up to the simulated time now.
    fn catch_up(&mut self) {
        let t = self.now();
        self.advance_output(t);
        self.advance_input(t);
    }

    fn advance_output(&mut self, t: f64) {
        let Some(o) = self.output.as_mut() else {
            return;
        };
        if !o.running || t < o.t0 {
            return;
        }
        let due = ((t - o.t0) * o.rate + 1e-9).floor() as u64 + 1;
        let c = o.ring.len() as u64;
        while o.converted < due {
            // The library keeps `lead` samples taken ahead of the converter,
            // copied out of the ring at the moment they are taken.
            while o.taken < o.converted + o.lead as u64 + 1 {
                o.in_flight.push_back(o.ring.get((o.taken % c) as usize));
                o.taken += 1;
            }
            let v = o.in_flight.pop_front().unwrap_or(0.0);
            self.dac.push(v);
            o.converted += 1;
        }
    }

    fn advance_input(&mut self, t: f64) {
        let Some(mut i) = self.input.take() else {
            return;
        };
        if i.running && t >= i.t0 {
            let due = ((t - i.t0) * i.rate + 1e-9).floor() as u64 + 1;
            let cols = i.spec.columns();
            let c = i.ring.len() as u64;
            while i.frames < due {
                let vals = match i.pending.take() {
                    Some(v) => v,
                    None => self.frame_values(&mut i),
                };
                let base = i.frames * cols as u64;
                for (k, v) in vals.iter().take(cols).enumerate() {
                    i.ring.set(((base + k as u64) % c) as usize, *v);
                }
                i.partial = 0;
                i.frames += 1;
            }
        }
        self.input = Some(i);
    }

    /// The samples of input frame `i.frames`, in ring column order.
    fn frame_values(&mut self, i: &mut InScan) -> [f64; 5] {
        let tau = 1.0 / (2.0 * std::f64::consts::PI * self.params.ac_corner_hz.max(1e-6));
        let dt = 1.0 / i.rate;
        let alpha = tau / (tau + dt);
        let mut raw = [0.0f64; 4];
        let mut out = [0.0f64; 5];
        let tf = i.t0 + i.frames as f64 / i.rate;
        let drive = self.analog_at(tf);
        match self.plant.as_mut() {
            Some(p) => p(tf, drive, &mut raw),
            None => {
                if self.params.loopback {
                    raw[0] = drive;
                }
            }
        }
        for (k, &(ch, range)) in i.spec.channels.iter().enumerate() {
            let f = self.front[ch as usize];
            let x = raw[ch as usize];
            let mut v = match f.coupling {
                Coupling::Dc => x,
                Coupling::Ac => {
                    let (px, py) = if i.frames == 0 { (x, 0.0) } else { i.hp[k] };
                    let y = alpha * (py + x - px);
                    i.hp[k] = (x, y);
                    y
                }
            };
            if let Some(on) = f.iepe_on_at {
                v += match f.coupling {
                    Coupling::Ac => self.params.iepe_bias_v * (-(tf - on).max(0.0) / tau).exp(),
                    Coupling::Dc => self.params.iepe_bias_v,
                };
            }
            let rail = range.volts();
            out[k] = v.clamp(-rail, rail);
        }
        if i.spec.with_readback {
            let step = 20.0 / 65_536.0;
            let q = (drive / step).round() * step;
            out[i.spec.channels.len()] = q.clamp(-10.0, 10.0);
        }
        out
    }

    /// Land the first `k` samples of the next input frame, as the library's
    /// transfers do: they arrive in stages that need not end on a frame.
    fn land_partial_input(&mut self, k: usize) {
        let Some(mut i) = self.input.take() else {
            return;
        };
        let cols = i.spec.columns();
        if i.running && k < cols {
            let vals = match i.pending.take() {
                Some(v) => v,
                None => self.frame_values(&mut i),
            };
            let c = i.ring.len() as u64;
            let base = i.frames * cols as u64;
            for (n, v) in vals.iter().take(k).enumerate() {
                i.ring.set(((base + n as u64) % c) as usize, *v);
            }
            i.partial = k;
            i.pending = Some(vals);
        }
        self.input = Some(i);
    }

    fn status_of(running: bool, total: u64, ring_len: usize, error: Option<i32>) -> ScanState {
        ScanState {
            running,
            total_samples: total,
            current_index: if ring_len == 0 {
                -1
            } else {
                (total % ring_len as u64) as i64
            },
            error: error.map(|code| match code {
                ERR_OVERRUN => DtError::Overrun("the emulated input scan overran".into()),
                ERR_UNDERRUN => DtError::Underrun("the emulated output scan underran".into()),
                _ => DtError::Driver {
                    code,
                    text: "scan error".into(),
                    context: "emulated scan".into(),
                },
            }),
        }
    }
}

impl DtDriver for Emulator {
    fn list_devices(&mut self) -> Result<Vec<DeviceDescriptor>, DtError> {
        let s = self.lock();
        if s.unplugged {
            return Ok(Vec::new());
        }
        Ok(vec![DeviceDescriptor {
            id: s.params.device_id(),
            product: s.params.product.clone(),
            serial: s.params.serial.clone(),
            simulated: true,
        }])
    }

    fn open(&mut self, id: &str) -> Result<(), DtError> {
        let mut s = self.lock();
        if s.unplugged || id != s.params.device_id() {
            return Err(DtError::NoDevice(format!(
                "no {} found with id {id:?} (the emulator shows {})",
                crate::PRODUCT,
                s.params.device_id()
            )));
        }
        s.opened = true;
        Ok(())
    }

    fn identity(&mut self) -> Result<(String, String, String), DtError> {
        let s = self.lock();
        s.check("identity")?;
        Ok((
            s.params.product.clone(),
            s.params.serial.clone(),
            s.params.firmware.clone(),
        ))
    }

    fn configure_input(&mut self, channel: u32, setup: InputSetup) -> Result<(), DtError> {
        let mut s = self.lock();
        s.check("configure input")?;
        s.catch_up();
        let now = s.now();
        let f = s
            .front
            .get_mut(channel as usize)
            .ok_or_else(|| DtError::config(format!("emulated module has no input {channel}")))?;
        f.range = setup.range;
        f.coupling = setup.coupling;
        f.iepe_on_at = match (setup.iepe, f.iepe_on_at) {
            (true, Some(t)) => Some(t),
            (true, None) => Some(now),
            (false, _) => None,
        };
        Ok(())
    }

    fn probe_rates(
        &mut self,
        rate_hz: f64,
        with_output: bool,
    ) -> Result<(f64, Option<f64>), DtError> {
        self.lock().check("probe rates")?;
        let input = rate_for(rate_hz, INPUT_MIN_HZ, INPUT_MAX_HZ, "input")?;
        let output = if with_output {
            Some(rate_for(rate_hz, OUTPUT_MIN_HZ, OUTPUT_MAX_HZ, "output")?)
        } else {
            None
        };
        Ok((input, output))
    }

    fn start_input_scan(
        &mut self,
        spec: &InputScanSpec,
        ring: &ScanBuffer,
    ) -> Result<f64, DtError> {
        let mut s = self.lock();
        s.check("start input scan")?;
        s.catch_up();
        if s.input.as_ref().is_some_and(|i| i.running) {
            return Err(DtError::config("emulated input scan already running"));
        }
        let cols = spec.columns();
        if cols == 0 || ring.is_empty() || !ring.len().is_multiple_of(cols) {
            return Err(DtError::config(format!(
                "emulated input ring of {} samples does not hold whole {cols}-column frames",
                ring.len()
            )));
        }
        let rate = rate_for(spec.rate_hz, INPUT_MIN_HZ, INPUT_MAX_HZ, "input")?;
        let now = s.now();
        let t0 = ((now * rate).ceil() + s.params.io_start_offset_frames as f64) / rate;
        s.input = Some(InScan {
            ring: ring.clone(),
            spec: spec.clone(),
            rate,
            t0,
            frames: 0,
            running: true,
            error: None,
            hp: vec![(0.0, 0.0); spec.channels.len()],
            partial: 0,
            pending: None,
        });
        s.input_starts += 1;
        Ok(rate)
    }

    fn input_status(&mut self) -> Result<ScanState, DtError> {
        let mut s = self.lock();
        s.check("input status")?;
        s.catch_up();
        Ok(match s.input.as_ref() {
            Some(i) => Sim::status_of(
                i.running,
                i.frames * i.spec.columns() as u64 + i.partial as u64,
                i.ring.len(),
                i.error,
            ),
            None => Sim::status_of(false, 0, 0, None),
        })
    }

    fn stop_input_scan(&mut self) -> Result<(), DtError> {
        let mut s = self.lock();
        if s.unplugged {
            return Err(not_connected("stop input scan"));
        }
        s.catch_up();
        if let Some(i) = s.input.as_mut() {
            i.running = false;
        }
        Ok(())
    }

    fn start_output_scan(&mut self, rate_hz: f64, ring: &ScanBuffer) -> Result<f64, DtError> {
        let mut s = self.lock();
        s.check("start output scan")?;
        s.catch_up();
        if s.output.as_ref().is_some_and(|o| o.running) {
            return Err(DtError::config("emulated output scan already running"));
        }
        if ring.is_empty() {
            return Err(DtError::config("emulated output ring is empty"));
        }
        let rate = rate_for(rate_hz, OUTPUT_MIN_HZ, OUTPUT_MAX_HZ, "output")?;
        let lead = s
            .params
            .output_lead_frames
            .unwrap_or_else(|| uldaq_output_lead_frames(rate));
        let now = s.now();
        let t0 = (now * rate).ceil() / rate;
        let before = s.analog_at(t0);
        let first = s.dac.len();
        s.timeline.push(Event::Segment {
            t: t0,
            rate,
            first,
            before,
            end: None,
        });
        let segment = s.timeline.len() - 1;
        s.output = Some(OutScan {
            ring: ring.clone(),
            rate,
            t0,
            lead,
            taken: 0,
            converted: 0,
            in_flight: VecDeque::new(),
            running: true,
            error: None,
            segment,
        });
        // The library fills its transfers at the start call.
        if let Some(o) = s.output.as_mut() {
            let c = o.ring.len() as u64;
            while o.taken < o.lead as u64 {
                o.in_flight.push_back(o.ring.get((o.taken % c) as usize));
                o.taken += 1;
            }
        }
        s.output_starts += 1;
        Ok(rate)
    }

    fn output_status(&mut self) -> Result<ScanState, DtError> {
        let mut s = self.lock();
        if s.status_panics {
            drop(s);
            panic!("emulated fault in the output status call");
        }
        s.check("output status")?;
        s.catch_up();
        Ok(match s.output.as_ref() {
            Some(o) => Sim::status_of(o.running, o.taken, o.ring.len(), o.error),
            None => Sim::status_of(false, 0, 0, None),
        })
    }

    fn stop_output_scan(&mut self) -> Result<(), DtError> {
        let mut s = self.lock();
        if s.unplugged {
            return Err(not_connected("stop output scan"));
        }
        s.catch_up();
        if s.failing_stops > 0 && s.output.as_ref().is_some_and(|o| o.running) {
            s.failing_stops -= 1;
            return Err(DtError::Driver {
                code: 1,
                text: "unhandled exception".into(),
                context: "emulated module: stop output scan".into(),
            });
        }
        let t = s.now();
        s.end_output(t, None);
        Ok(())
    }

    fn write_output_value(&mut self, volts: f64) -> Result<(), DtError> {
        let mut s = self.lock();
        s.check("write output value")?;
        s.catch_up();
        if s.output.as_ref().is_some_and(|o| o.running) {
            return Err(DtError::config(
                "emulated module: a single output value while the output scan runs",
            ));
        }
        let t = s.now();
        s.timeline.push(Event::Level {
            t,
            v: volts.clamp(-10.0, 10.0),
        });
        Ok(())
    }

    fn output_lead_frames(&self, rate_hz: f64) -> usize {
        self.lock()
            .params
            .output_lead_frames
            .unwrap_or_else(|| uldaq_output_lead_frames(rate_hz))
    }

    /// The emulator models the `uldaq` binding and its start order.
    fn clock_binding(&self) -> (crate::clock::DriverBinding, &'static str) {
        (
            crate::clock::DriverBinding::Uldaq,
            crate::clock::START_SEPARATE_INPUT_FIRST,
        )
    }

    fn close(&mut self) {
        let mut s = self.lock();
        s.catch_up();
        let t = s.now();
        s.end_output(t, None);
        if let Some(i) = s.input.as_mut() {
            i.running = false;
        }
        s.opened = false;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn manual(lead: usize) -> (Emulator, EmulatorProbe) {
        let e = Emulator::new(EmulatorParams {
            speed: 0.0,
            output_lead_frames: Some(lead),
            ..EmulatorParams::default()
        });
        let p = e.probe();
        (e, p)
    }

    fn opened(lead: usize) -> (Emulator, EmulatorProbe) {
        let (mut e, p) = manual(lead);
        let id = e.list_devices().unwrap()[0].id.clone();
        e.open(&id).unwrap();
        (e, p)
    }

    #[test]
    fn the_rate_ladder_coerces_and_stays_inside_the_manuals_limits() {
        for want in [195.3125, 1000.0, 10_000.0, 25_600.0, 51_200.0, 52_734.0] {
            let got = pll_rate(want);
            assert!((got - want).abs() / want < 1e-3, "{want} -> {got}");
        }
        let mut e = opened(64).0;
        let (i, o) = e.probe_rates(100.0, true).unwrap();
        assert!((i - INPUT_MIN_HZ).abs() / INPUT_MIN_HZ < 1e-3, "{i}");
        assert!(o.unwrap() >= OUTPUT_MIN_HZ * 0.999);
        let err = e.probe_rates(60_000.0, false).unwrap_err();
        assert!(
            matches!(
                err,
                DtError::Driver {
                    code: ERR_BAD_RATE,
                    ..
                }
            ),
            "{err:?}"
        );
        // The same request gives both scans the same rate.
        let (i, o) = e.probe_rates(51_200.0, true).unwrap();
        assert_eq!(Some(i), o);
    }

    #[test]
    fn the_uldaq_lead_is_its_transfers_plus_the_fifo() {
        // 10 ms at 51.2 kHz is 2048 bytes, four packets: 512 samples per stage.
        assert_eq!(uldaq_output_lead_frames(51_200.0), 32 * 512 + 8192);
        // At 10 kHz, 400 bytes round up to one 512-byte packet: 128 samples.
        assert_eq!(uldaq_output_lead_frames(10_000.0), 32 * 128 + 8192);
    }

    #[test]
    fn the_output_replays_its_circular_buffer_and_reaches_input_zero_29_frames_late() {
        let (mut e, p) = opened(4);
        let ring = ScanBuffer::zeros(8);
        for k in 0..8 {
            ring.set(k, k as f64 + 1.0);
        }
        let rate = e.start_output_scan(10_000.0, &ring).unwrap();
        let spec = InputScanSpec {
            channels: vec![(0, InputRange::Bip10V)],
            with_readback: true,
            rate_hz: rate,
            block_frames: 0,
        };
        let inr = ScanBuffer::zeros(2 * 64);
        e.start_input_scan(&spec, &inr).unwrap();
        p.advance(40.5 / rate);
        let dac = p.dac_history();
        // Replayed exactly, circularly.
        assert_eq!(
            &dac[..10],
            &[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 1.0, 2.0]
        );
        // Input frame k + 29 carries output frame k.
        assert_eq!(inr.get(2 * 28), 0.0);
        assert_eq!(inr.get(2 * 29), 1.0);
        assert_eq!(inr.get(2 * 30), 2.0);
        // The readback column agrees, to 16 bits.
        assert!((inr.get(2 * 30 + 1) - 2.0).abs() < 20.0 / 65_536.0);
    }

    #[test]
    fn drive_is_copied_when_taken_so_a_late_write_inside_the_lead_is_not_heard() {
        let (mut e, p) = opened(4);
        let ring = ScanBuffer::zeros(16);
        let rate = e.start_output_scan(10_000.0, &ring).unwrap();
        // The first four samples were taken at the start call.
        for k in 0..16 {
            ring.set(k, 1.0);
        }
        p.advance(9.5 / rate);
        let dac = p.dac_history();
        assert_eq!(&dac[..4], &[0.0; 4]);
        assert_eq!(dac[4], 1.0);
    }

    #[test]
    fn the_pin_holds_its_last_value_on_stop_and_goes_to_zero_on_unplug() {
        let (mut e, p) = opened(2);
        let ring = ScanBuffer::zeros(4);
        for k in 0..4 {
            ring.set(k, 0.5);
        }
        let rate = e.start_output_scan(10_000.0, &ring).unwrap();
        p.advance(100.0 / rate);
        assert_eq!(p.pin_v(), 0.5);
        e.stop_output_scan().unwrap();
        p.advance(100.0 / rate);
        assert_eq!(p.pin_v(), 0.5, "a stopped scan holds");
        e.write_output_value(0.0).unwrap();
        assert_eq!(p.pin_v(), 0.0);
        e.write_output_value(0.25).unwrap();
        p.unplug();
        assert_eq!(p.pin_v(), 0.0);
        let err = e.output_status().unwrap_err();
        assert!(matches!(
            err,
            DtError::Driver {
                code: ERR_DEV_NOT_CONNECTED,
                ..
            }
        ));
    }

    #[test]
    fn an_iepe_input_starts_at_its_bias_decays_through_the_coupling_and_saturates() {
        let (mut e, p) = opened(2);
        e.configure_input(
            1,
            InputSetup {
                range: InputRange::Bip1V,
                coupling: Coupling::Ac,
                iepe: true,
            },
        )
        .unwrap();
        let spec = InputScanSpec {
            channels: vec![(1, InputRange::Bip1V)],
            with_readback: false,
            rate_hz: 1000.0,
            block_frames: 0,
        };
        let ring = ScanBuffer::zeros(100_000);
        let rate = e.start_input_scan(&spec, &ring).unwrap();
        p.advance(30.0);
        // Saturated at the 1 V rail at first ...
        assert_eq!(ring.get(0), 1.0);
        // ... off the rail once the 10 V bias has decayed below 1 V
        // (tau = 1.59 s: about 3.7 s) ...
        let at = |s: f64| ring.get((s * rate) as usize);
        assert!(at(5.0) < 1.0 && at(5.0) > 0.0, "{}", at(5.0));
        // ... and near zero after many time constants.
        assert!(at(29.0).abs() < 1e-6, "{}", at(29.0));
    }

    #[test]
    fn faults_stop_the_scans_with_the_librarys_errors() {
        let (mut e, p) = opened(2);
        let spec = InputScanSpec {
            channels: vec![(0, InputRange::Bip10V)],
            with_readback: false,
            rate_hz: 10_000.0,
            block_frames: 0,
        };
        e.start_input_scan(&spec, &ScanBuffer::zeros(64)).unwrap();
        e.start_output_scan(10_000.0, &ScanBuffer::zeros(64))
            .unwrap();
        p.inject_input_overrun();
        let s = e.input_status().unwrap();
        assert!(!s.running);
        assert!(matches!(s.error, Some(DtError::Overrun(_))));
        p.inject_output_underrun();
        let s = e.output_status().unwrap();
        assert!(matches!(s.error, Some(DtError::Underrun(_))));
    }

    #[test]
    fn emulated_ids_carry_the_prefix_and_are_marked_simulated() {
        let (mut e, _) = manual(2);
        let d = e.list_devices().unwrap();
        assert_eq!(d.len(), 1);
        assert!(d[0].id.starts_with(EMULATED_PREFIX));
        assert!(d[0].simulated);
        assert!(e.open("uldaq:anything").is_err());
    }
}
