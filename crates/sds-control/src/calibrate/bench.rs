//! The simulated calibration bench: the station a calibration runs on when the
//! simulator is selected.
//!
//! Two outputs and four inputs, each with a known gain and offset error, and one
//! node: the output a connection step puts on the node, the meter's terminals and
//! whichever inputs the step connects. The bench is a backend, so a simulated
//! calibration runs through the same engine, ramps and windows as one on hardware;
//! only what sits behind the backend differs.

use hertzforge_calibration::record::{ChannelRef, Direction};
use hertzforge_calibration::spec::{Function, Spec};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ClockDomain, ConfiguredActual, HalError,
    InputRead, LoopOwner,
};
use std::collections::VecDeque;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Instant;

/// The bench's sample rate: a whole number of samples in every period of the
/// procedure's 1 kHz AC points, so a window holds whole periods.
pub const RATE_HZ: f64 = 20_000.0;
/// The device the outputs are on.
pub const OUTPUT_DEVICE: &str = "SimCalOut";
/// The device the inputs are on.
pub const INPUT_DEVICE: &str = "SimCalIn";
/// The outputs' model, which names their specification.
pub const OUTPUT_MODEL: &str = "Hertzforge simulated output";
/// The inputs' model.
pub const INPUT_MODEL: &str = "Hertzforge simulated input";
/// The simulated reference meter's model.
pub const METER_MODEL: &str = "Hertzforge simulated meter";
/// The outputs' range, volts.
pub const OUTPUT_RANGE_V: f64 = 10.0;
/// The inputs' range, volts.
pub const INPUT_RANGE_V: f64 = 5.0;
/// How much of the node's recent past the meter reads, seconds: whole periods at
/// 1 kHz, about what a meter integrating over ten power-line cycles takes, and well
/// inside the procedure's settling time once the station's output latency is
/// counted.
const METER_WINDOW_S: f64 = 0.2;

/// One channel's error: what it reads or puts out per volt, and its offset.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ChannelError {
    pub gain: f64,
    pub offset_v: f64,
}

/// The bench's errors.
#[derive(Debug, Clone, PartialEq)]
pub struct Errors {
    pub outputs: Vec<ChannelError>,
    pub inputs: Vec<ChannelError>,
    /// The noise on every input sample, volts RMS.
    pub noise_v: f64,
    pub seed: u64,
}

impl Default for Errors {
    /// Errors a few times the specification's half-width: an as-found that fails,
    /// a correction that makes it pass.
    fn default() -> Errors {
        let e = |gain, offset_v| ChannelError { gain, offset_v };
        Errors {
            outputs: vec![e(1.0030, 0.004), e(0.9975, -0.003)],
            inputs: vec![
                e(1.0020, 0.0015),
                e(0.9985, -0.0020),
                e(1.0025, 0.0005),
                e(0.9980, 0.0025),
            ],
            noise_v: 50e-6,
            seed: 0x5eed_ca1b,
        }
    }
}

/// The bench's channels: outputs, then inputs.
pub fn outputs(errors: &Errors) -> Vec<ChannelRef> {
    (0..errors.outputs.len())
        .map(|k| ChannelRef {
            device_id: OUTPUT_DEVICE.into(),
            channel: format!("ao{k}"),
            direction: Direction::Output,
        })
        .collect()
}

pub fn inputs(errors: &Errors) -> Vec<ChannelRef> {
    (0..errors.inputs.len())
        .map(|k| ChannelRef {
            device_id: INPUT_DEVICE.into(),
            channel: format!("ai{k}"),
            direction: Direction::Input,
        })
        .collect()
}

/// The bench's own specifications: its outputs, inputs and meter.
pub fn specs() -> Vec<Spec> {
    let out = r#"{"format": "hertzforge-spec/1", "model": "Hertzforge simulated output",
        "role": "output", "source": "the simulated calibration bench", "interval_days": 365,
        "lines": [
          {"function": "dc_voltage", "range_v": 10, "pct_reading": 0.05, "pct_range": 0.02},
          {"function": "ac_voltage", "range_v": 10, "f_lo_hz": 10, "f_hi_hz": 20000,
           "pct_reading": 0.1, "pct_range": 0.02}
        ],
        "output_current_a": 0.01}"#;
    let inp = r#"{"format": "hertzforge-spec/1", "model": "Hertzforge simulated input",
        "role": "input", "source": "the simulated calibration bench", "interval_days": 365,
        "lines": [
          {"function": "dc_voltage", "range_v": 5, "pct_reading": 0.05, "pct_range": 0.02},
          {"function": "ac_voltage", "range_v": 5, "f_lo_hz": 10, "f_hi_hz": 20000,
           "pct_reading": 0.1, "pct_range": 0.02}
        ],
        "input_impedance_ohm": 1000000}"#;
    let meter = r#"{"format": "hertzforge-spec/1", "model": "Hertzforge simulated meter",
        "role": "reference", "source": "the simulated calibration bench", "interval_days": 365,
        "lines": [
          {"function": "dc_voltage", "range_v": 1, "pct_reading": 0.002, "pct_range": 0.0005},
          {"function": "dc_voltage", "range_v": 10, "pct_reading": 0.002, "pct_range": 0.0005},
          {"function": "ac_voltage", "range_v": 1, "f_lo_hz": 10, "f_hi_hz": 20000,
           "pct_reading": 0.01, "pct_range": 0.003},
          {"function": "ac_voltage", "range_v": 10, "f_lo_hz": 10, "f_hi_hz": 20000,
           "pct_reading": 0.01, "pct_range": 0.003}
        ]}"#;
    [out, inp, meter]
        .iter()
        .map(|t| Spec::from_json(t).expect("the bench's specifications are valid"))
        .collect()
}

/// What the bench has seen, for the tests.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Seen {
    /// How many times the station was opened.
    pub opens: u32,
    /// The largest drive sample written, volts.
    pub max_drive_v: f64,
    /// Drive samples written that were not 0 V.
    pub nonzero_samples: u64,
    /// Emergency stops taken.
    pub emergency_stops: u32,
    /// Drive samples other than 0 V written while drive was not allowed.
    pub forbidden_samples: u64,
}

struct Node {
    /// The output on the node, if any.
    output: Option<usize>,
    /// The inputs on the node.
    inputs: Vec<bool>,
    /// The node's recent past, volts.
    past: VecDeque<f64>,
    seen: Seen,
    /// Whether drive is allowed: a test sets it to catch a drive before the
    /// acknowledgment.
    drive_allowed: bool,
}

/// The bench: its errors and its node, shared by its backend and the meter.
#[derive(Clone)]
pub struct Bench {
    errors: Arc<Errors>,
    node: Arc<Mutex<Node>>,
}

impl Bench {
    pub fn new(errors: Errors) -> Bench {
        let n_in = errors.inputs.len();
        Bench {
            errors: Arc::new(errors),
            node: Arc::new(Mutex::new(Node {
                output: None,
                inputs: vec![false; n_in],
                past: VecDeque::new(),
                seen: Seen::default(),
                drive_allowed: true,
            })),
        }
    }

    fn node(&self) -> MutexGuard<'_, Node> {
        self.node.lock().unwrap_or_else(|p| p.into_inner())
    }

    pub fn errors(&self) -> &Errors {
        &self.errors
    }

    /// A connection step was confirmed: `outputs` (the first, if any) on the node,
    /// with `inputs`.
    pub fn wire(&self, outputs: &[ChannelRef], inputs: &[ChannelRef]) {
        let outs = self::outputs(&self.errors);
        let ins = self::inputs(&self.errors);
        let mut n = self.node();
        n.output = outputs
            .first()
            .and_then(|o| outs.iter().position(|c| c == o));
        n.inputs = ins.iter().map(|c| inputs.contains(c)).collect();
        n.past.clear();
    }

    /// What the bench has seen.
    pub fn seen(&self) -> Seen {
        self.node().seen.clone()
    }

    /// For the tests: whether a drive other than 0 V is allowed now. One written
    /// while it is not counts in [`Seen::forbidden_samples`].
    pub fn allow_drive(&self, allowed: bool) {
        self.node().drive_allowed = allowed;
    }

    /// The true value at the meter's terminals: the node's mean (DC) or its RMS
    /// about the mean (AC) over the last 0.2 s.
    pub fn at_meter(&self, function: Function) -> f64 {
        let n = self.node();
        let len = n.past.len().max(1) as f64;
        let mean = n.past.iter().sum::<f64>() / len;
        match function {
            Function::AcVoltage => {
                (n.past.iter().map(|v| (v - mean) * (v - mean)).sum::<f64>() / len).sqrt()
            }
            _ => mean,
        }
    }

    /// A backend over the bench, paced at `speed` times real time (unpaced when
    /// `speed` is not a positive finite number).
    pub fn backend(&self, speed: f64) -> Box<dyn Backend> {
        Box::new(BenchBackend {
            bench: self.clone(),
            speed,
            block: 0,
            queue: VecDeque::new(),
            frames: 0,
            started: None,
            rng: self.errors.seed.max(1),
            spare: None,
            overloads: vec![false; self.errors.inputs.len()],
        })
    }
}

struct BenchBackend {
    bench: Bench,
    speed: f64,
    block: usize,
    /// Drive frames written and not yet played.
    queue: VecDeque<f32>,
    frames: u64,
    started: Option<Instant>,
    rng: u64,
    spare: Option<f64>,
    overloads: Vec<bool>,
}

impl BenchBackend {
    fn n_out(&self) -> usize {
        self.bench.errors.outputs.len()
    }

    fn n_in(&self) -> usize {
        self.bench.errors.inputs.len()
    }

    fn normal(&mut self) -> f64 {
        if let Some(z) = self.spare.take() {
            return z;
        }
        let mut u = || {
            self.rng ^= self.rng >> 12;
            self.rng ^= self.rng << 25;
            self.rng ^= self.rng >> 27;
            let x = self.rng.wrapping_mul(0x2545_F491_4F6C_DD1D);
            ((x >> 11) as f64 + 0.5) / (1u64 << 53) as f64
        };
        let (u1, u2) = (u(), u());
        let r = (-2.0 * u1.ln()).sqrt();
        let t = std::f64::consts::TAU * u2;
        self.spare = Some(r * t.sin());
        r * t.cos()
    }

    /// Hold the pace: the frames played may not run ahead of the clock.
    fn pace(&self) {
        let (Some(t0), true) = (self.started, self.speed.is_finite() && self.speed > 0.0) else {
            return;
        };
        let due = self.frames as f64 / (RATE_HZ * self.speed);
        let now = t0.elapsed().as_secs_f64();
        if due > now {
            std::thread::sleep(std::time::Duration::from_secs_f64(due - now));
        }
    }
}

impl Backend for BenchBackend {
    fn caps(&self) -> Caps {
        Caps {
            loop_owner: LoopOwner::HostClosesLoop,
            native_modes: vec![],
            clock: ClockDomain::Shared,
            max_input_channels: self.n_in() as u32,
            max_output_channels: self.n_out() as u32,
            abort_latency_bound: None,
            output_buffer: None,
            sample_rate_hz: RATE_HZ,
            delegated_response_observable: false,
            clock_groups: vec![],
        }
    }

    fn open(&mut self) -> Result<(), HalError> {
        self.bench.node().seen.opens += 1;
        Ok(())
    }

    fn close(&mut self) -> Result<(), HalError> {
        Ok(())
    }

    fn configure(
        &mut self,
        t: &ChannelTable,
        a: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        let enabled = t.channels.iter().filter(|c| c.enabled);
        let drives = enabled
            .clone()
            .filter(|c| c.role == ChannelRole::Drive)
            .count();
        let ins = enabled.filter(|c| c.role != ChannelRole::Drive).count();
        if drives != self.n_out() || ins != self.n_in() {
            return Err(HalError::Config(format!(
                "the calibration bench has {} inputs and {} outputs; the table has {ins} and \
                 {drives}",
                self.n_in(),
                self.n_out()
            )));
        }
        self.block = a.block_frames.max(1);
        self.overloads = vec![false; self.n_in()];
        Ok(ConfiguredActual {
            actual_rate_hz: RATE_HZ,
            block_frames: self.block,
            group_delay_frames: None,
        })
    }

    fn arm(&mut self) -> Result<(), HalError> {
        Ok(())
    }

    fn start(&mut self) -> Result<(), HalError> {
        self.started = Some(Instant::now());
        self.frames = 0;
        Ok(())
    }

    fn stop(&mut self) -> Result<(), HalError> {
        self.queue.clear();
        Ok(())
    }

    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        self.pace();
        let (n_in, n_out) = (self.n_in(), self.n_out());
        let frames = self.block.min(out.len() / n_in.max(1));
        if frames == 0 {
            return Ok(InputRead::NoDataYet);
        }
        let errors = self.bench.errors.clone();
        let keep = (METER_WINDOW_S * RATE_HZ) as usize;
        let mut drive = vec![0.0f32; n_out];
        let noise = errors.noise_v;
        let mut noises = vec![0.0; frames * n_in];
        for z in noises.iter_mut() {
            *z = noise * self.normal();
        }
        let mut node = self.bench.node();
        for f in 0..frames {
            for d in drive.iter_mut() {
                *d = self.queue.pop_front().unwrap_or(0.0);
            }
            let at_node = node.output.map(|k| {
                let e = errors.outputs[k];
                f64::from(drive[k]) * e.gain + e.offset_v
            });
            let v_node = at_node.unwrap_or(0.0);
            for (i, e) in errors.inputs.iter().enumerate() {
                let on = node.inputs.get(i).copied().unwrap_or(false);
                let v = if on { v_node } else { 0.0 };
                let read = v * e.gain + e.offset_v + noises[f * n_in + i];
                if read.abs() >= hertzforge_hal::INPUT_OVERLOAD_FRACTION * INPUT_RANGE_V {
                    self.overloads[i] = true;
                }
                // The table's inputs are in volts.
                out[f * n_in + i] = read as f32;
            }
            node.past.push_back(v_node);
            while node.past.len() > keep {
                node.past.pop_front();
            }
        }
        self.frames += frames as u64;
        Ok(InputRead::Frames(frames))
    }

    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let n_out = self.n_out().max(1);
        {
            let mut node = self.bench.node();
            for v in drive {
                let v = f64::from(*v).abs();
                if v > 0.0 {
                    node.seen.nonzero_samples += 1;
                    if !node.drive_allowed {
                        node.seen.forbidden_samples += 1;
                    }
                }
                if v > node.seen.max_drive_v {
                    node.seen.max_drive_v = v;
                }
            }
        }
        self.queue.extend(drive.iter().copied());
        Ok(drive.len() / n_out)
    }

    fn input_overloads(&mut self) -> Vec<bool> {
        self.overloads.clone()
    }

    fn poll_status(&mut self) -> BackendStatus {
        BackendStatus::default()
    }

    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.queue.clear();
        self.bench.node().seen.emergency_stops += 1;
        Ok(())
    }
}
