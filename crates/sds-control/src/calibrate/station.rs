//! The station as the calibration procedure drives it: raw volts on every channel,
//! one output at a time, through the engine.
//!
//! The station is opened at the first drive, never before: nothing is opened, let
//! alone driven, until the procedure has its acknowledgment and asks for a level.
//! Every change of level is a ramp, and [`EngineStation::zero`] ramps every output
//! to 0 V, stops the station and closes it, which the run does whenever the
//! procedure waits on a person. An abort is the station's emergency stop, at once.

use hertzforge_calibration::procedure::{Drive, InputStats, StationIo};
use hertzforge_calibration::record::ChannelRef;
use hertzforge_channel_table::ChannelTable;
use hertzforge_engine::{CaptureError, CaptureSink, Engine, EngineConfig, ProcessStep, StopReason};
use hertzforge_hal::{AcquisitionConfig, Backend};
use hertzforge_module_abi::StationClass;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

/// How fast a level changes: full scale of a 10 V output in a tenth of a second.
pub const RAMP_V_PER_S: f64 = 100.0;
/// The blocks a window's spread is taken over, per second.
const BLOCKS_PER_S: f64 = 10.0;
/// The longest a ramp may take before the station is called stuck.
const RAMP_PATIENCE: Duration = Duration::from_secs(30);
/// How often a wait looks again.
const POLL: Duration = Duration::from_millis(2);

/// The flags a run sets to end what the station is doing.
#[derive(Debug, Default)]
pub struct Flags {
    /// A controlled stop: the wait in progress ends, and the procedure ramps the
    /// station to zero.
    pub stop: AtomicBool,
    /// An abort: the station takes its emergency stop at once.
    pub abort: AtomicBool,
}

impl Flags {
    pub fn stopping(&self) -> Option<&'static str> {
        if self.abort.load(Ordering::Acquire) {
            Some("aborted")
        } else if self.stop.load(Ordering::Acquire) {
            Some("stopped")
        } else {
            None
        }
    }
}

/// An opened station: its backend, its class, and what must live as long as it is
/// open (the hardware lock).
pub struct Opened {
    pub backend: Box<dyn Backend>,
    pub class: StationClass,
    pub keep: Option<Box<dyn std::any::Any + Send>>,
}

/// What opens the station.
pub type Opener = Box<dyn FnMut() -> Result<Opened, String> + Send>;

/// A capture of some inputs over a window.
struct Capture {
    idx: Vec<usize>,
    need: u64,
    got: u64,
    block: u64,
    sum: Vec<f64>,
    sq: Vec<f64>,
    bsum: Vec<f64>,
    bsq: Vec<f64>,
    bn: u64,
    block_means: Vec<Vec<f64>>,
    block_rms: Vec<Vec<f64>>,
    done: bool,
}

impl Capture {
    fn new(idx: Vec<usize>, need: u64, block: u64) -> Capture {
        let n = idx.len();
        Capture {
            idx,
            need,
            got: 0,
            block: block.max(1),
            sum: vec![0.0; n],
            sq: vec![0.0; n],
            bsum: vec![0.0; n],
            bsq: vec![0.0; n],
            bn: 0,
            block_means: vec![Vec::new(); n],
            block_rms: vec![Vec::new(); n],
            done: false,
        }
    }

    fn close_block(&mut self) {
        if self.bn == 0 {
            return;
        }
        let n = self.bn as f64;
        for k in 0..self.idx.len() {
            let m = self.bsum[k] / n;
            let var = (self.bsq[k] / n - m * m).max(0.0);
            self.block_means[k].push(m);
            self.block_rms[k].push(var.sqrt());
            self.bsum[k] = 0.0;
            self.bsq[k] = 0.0;
        }
        self.bn = 0;
    }

    fn stats(&self) -> Vec<InputStats> {
        let n = self.got.max(1) as f64;
        (0..self.idx.len())
            .map(|k| {
                let mean = self.sum[k] / n;
                InputStats {
                    mean,
                    rms_ac: (self.sq[k] / n - mean * mean).max(0.0).sqrt(),
                    block_means: self.block_means[k].clone(),
                    block_rms: self.block_rms[k].clone(),
                }
            })
            .collect()
    }
}

/// What the run asks of the step.
struct Ctl {
    generation: u64,
    dc: Vec<f64>,
    amp: Vec<f64>,
    hz: Vec<f64>,
    capture: Option<Capture>,
}

/// Shared between the station and its pump.
struct Shared {
    ctl: Mutex<Ctl>,
    /// Frames the step has processed.
    frames: AtomicU64,
    /// The generation the step has reached, with every output at its level.
    settled: AtomicU64,
    quit: AtomicBool,
    ended: Mutex<Option<String>>,
}

impl Shared {
    fn ctl(&self) -> MutexGuard<'_, Ctl> {
        self.ctl.lock().unwrap_or_else(|p| p.into_inner())
    }

    fn ended(&self) -> Option<String> {
        self.ended.lock().unwrap_or_else(|p| p.into_inner()).clone()
    }

    fn end(&self, why: String) {
        let mut e = self.ended.lock().unwrap_or_else(|p| p.into_inner());
        if e.is_none() {
            *e = Some(why);
        }
    }
}

/// The process step: each output's level ramps to its target; the inputs are
/// summed while a capture is open.
struct CalStep {
    shared: Arc<Shared>,
    fs: f64,
    n_in: usize,
    n_out: usize,
    volts_per_eu: Vec<f64>,
    step_v: f64,
    dc: Vec<f64>,
    amp: Vec<f64>,
    hz: Vec<f64>,
    phase: Vec<f64>,
}

fn toward(cur: f64, target: f64, step: f64) -> f64 {
    if (target - cur).abs() <= step {
        target
    } else {
        cur + step * (target - cur).signum()
    }
}

impl ProcessStep for CalStep {
    fn process(&mut self, input: &[f32], n_frames: usize, drive_out: &mut Vec<f32>) {
        // The engine hands the same vector back each block; it reads from the start.
        drive_out.clear();
        let shared = self.shared.clone();
        let mut ctl = shared.ctl();
        let generation = ctl.generation;
        for f in 0..n_frames {
            for k in 0..self.n_out {
                self.dc[k] = toward(self.dc[k], ctl.dc[k], self.step_v);
                // A new frequency waits for the old sine to ramp out.
                let amp_target = if ctl.hz[k] == self.hz[k] {
                    ctl.amp[k]
                } else {
                    0.0
                };
                self.amp[k] = toward(self.amp[k], amp_target, self.step_v);
                if self.amp[k] == 0.0 && ctl.hz[k] != self.hz[k] {
                    self.hz[k] = ctl.hz[k];
                    self.phase[k] = 0.0;
                }
                let v = self.dc[k] + self.amp[k] * self.phase[k].sin();
                self.phase[k] = (self.phase[k] + std::f64::consts::TAU * self.hz[k] / self.fs)
                    % std::f64::consts::TAU;
                drive_out.push(v as f32);
            }
            if let Some(c) = ctl.capture.as_mut().filter(|c| !c.done) {
                for (k, &i) in c.idx.iter().enumerate() {
                    let v = f64::from(input[f * self.n_in + i]) * self.volts_per_eu[i];
                    c.sum[k] += v;
                    c.sq[k] += v * v;
                    c.bsum[k] += v;
                    c.bsq[k] += v * v;
                }
                c.bn += 1;
                c.got += 1;
                if c.bn >= c.block {
                    c.close_block();
                }
                if c.got >= c.need {
                    c.close_block();
                    c.done = true;
                }
            }
        }
        let at_level = (0..self.n_out).all(|k| {
            self.dc[k] == ctl.dc[k] && self.amp[k] == ctl.amp[k] && self.hz[k] == ctl.hz[k]
        });
        drop(ctl);
        if at_level {
            shared.settled.store(generation, Ordering::Release);
        }
        shared.frames.fetch_add(n_frames as u64, Ordering::AcqRel);
    }
}

/// A sink that keeps nothing: the step reads what it needs as the frames pass.
struct NoSink;

impl CaptureSink for NoSink {
    fn write_block(
        &mut self,
        _samples: &[f32],
        _meta: hertzforge_engine::BlockMeta,
    ) -> Result<(), CaptureError> {
        Ok(())
    }
}

struct Live {
    shared: Arc<Shared>,
    pump: Option<JoinHandle<()>>,
    /// Dropped once the station has closed.
    _keep: Option<Box<dyn std::any::Any + Send>>,
}

/// The station, in raw volts.
pub struct EngineStation {
    opener: Opener,
    table: ChannelTable,
    fs: f64,
    outputs: Vec<ChannelRef>,
    inputs: Vec<ChannelRef>,
    volts_per_eu: Vec<f64>,
    flags: Arc<Flags>,
    live: Option<Live>,
    /// The frames between a level made and the level at the output, once open.
    latency_frames: u64,
    /// Lines for the run's log.
    log: Arc<dyn Fn(String) + Send + Sync>,
}

impl EngineStation {
    /// A station over `table`, whose enabled non-drive rows are `inputs` and whose
    /// drive rows are `outputs`, in table order, at `fs`.
    pub fn new(
        opener: Opener,
        table: ChannelTable,
        fs: f64,
        outputs: Vec<ChannelRef>,
        inputs: Vec<ChannelRef>,
        flags: Arc<Flags>,
        log: Arc<dyn Fn(String) + Send + Sync>,
    ) -> EngineStation {
        let volts_per_eu = table
            .channels
            .iter()
            .filter(|c| c.enabled && c.role != hertzforge_channel_table::ChannelRole::Drive)
            .map(|c| c.sensitivity_mv_per_eu / 1000.0)
            .collect();
        EngineStation {
            opener,
            table,
            fs,
            outputs,
            inputs,
            volts_per_eu,
            flags,
            live: None,
            latency_frames: 0,
            log,
        }
    }

    /// Whether the station is open (and so possibly driving).
    pub fn is_open(&self) -> bool {
        self.live.is_some()
    }

    fn open(&mut self) -> Result<Arc<Shared>, String> {
        if let Some(l) = &self.live {
            return Ok(l.shared.clone());
        }
        let Opened {
            mut backend,
            class,
            keep,
        } = (self.opener)()?;
        let fs = self.fs;
        let block = hertzforge_hal::default_block_frames(fs);
        backend
            .open()
            .map_err(|e| format!("the station did not open: {e}"))?;
        let actual = match backend.configure(&self.table, &AcquisitionConfig::new(fs, block)) {
            Ok(a) => a,
            Err(e) => {
                let _ = backend.close();
                return Err(format!("the station refused its configuration: {e}"));
            }
        };
        if (actual.actual_rate_hz - fs).abs() > 1e-9 {
            let _ = backend.close();
            return Err(format!(
                "the station programmed {} Hz, not the {fs} Hz the calibration asks",
                actual.actual_rate_hz
            ));
        }
        if let Err(e) = hertzforge_module_abi::arm_gate(
            &backend.caps(),
            class,
            hertzforge_module_abi::Resolution::host_open_loop(),
            Some(fs),
            actual.actual_rate_hz,
        ) {
            let _ = backend.close();
            return Err(format!("the station refused to arm: {e:?}"));
        }
        let (n_in, n_out) = (self.inputs.len(), self.outputs.len());
        let mut ecfg = EngineConfig::with_block(n_in, n_out, &actual);
        if !class.is_hardware() {
            ecfg.jitter_frac = hertzforge_engine::TEST_DISABLE_JITTER_GUARD;
            ecfg.compute_budget = Some(hertzforge_engine::TEST_RELAX_COMPUTE_BUDGET);
        }
        let mut engine = Engine::new(ecfg, &self.table, backend.as_ref());
        if let Err(e) = backend.arm() {
            let _ = backend.close();
            return Err(format!("the station did not arm: {e}"));
        }
        let primed = engine.health().output_queued as u64;
        let prefilled = match engine.prefill_output(backend.as_mut()) {
            Ok(n) => n as u64,
            Err(r) => {
                let _ = backend.emergency_stop();
                let _ = backend.close();
                return Err(format!("the station refused its lead-in of zeros: {r:?}"));
            }
        };
        // How far the drive the step makes runs ahead of the drive at the output:
        // the engine's lookahead, the lead-in, the station's own buffer and a block.
        // Settling is counted from when a level reaches the output, not when it is
        // made.
        let lookahead = backend
            .caps()
            .output_buffer
            .map_or(0, |c| u64::from(c.min_lookahead_frames));
        self.latency_frames = primed + prefilled + lookahead + actual.block_frames as u64;
        let shared = Arc::new(Shared {
            ctl: Mutex::new(Ctl {
                generation: 0,
                dc: vec![0.0; n_out],
                amp: vec![0.0; n_out],
                hz: vec![0.0; n_out],
                capture: None,
            }),
            frames: AtomicU64::new(0),
            settled: AtomicU64::new(0),
            quit: AtomicBool::new(false),
            ended: Mutex::new(None),
        });
        let mut step = CalStep {
            shared: shared.clone(),
            fs,
            n_in,
            n_out,
            volts_per_eu: self.volts_per_eu.clone(),
            step_v: RAMP_V_PER_S / fs,
            dc: vec![0.0; n_out],
            amp: vec![0.0; n_out],
            hz: vec![0.0; n_out],
            phase: vec![0.0; n_out],
        };
        if let Err(e) = backend.start() {
            let _ = backend.emergency_stop();
            let _ = backend.close();
            return Err(format!("the station did not start: {e}"));
        }
        let (sh, flags) = (shared.clone(), self.flags.clone());
        let pump = std::thread::Builder::new()
            .name("calibrate-pump".into())
            .spawn(move || {
                let mut sink = NoSink;
                loop {
                    if flags.abort.load(Ordering::Acquire) {
                        let _ = backend.emergency_stop();
                        sh.end("aborted: the station took its emergency stop".into());
                        break;
                    }
                    if sh.quit.load(Ordering::Acquire) {
                        let _ = backend.stop();
                        sh.end("closed".into());
                        break;
                    }
                    let caught = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                        engine.run_ticks(backend.as_mut(), &mut step, &mut sink, 2)
                    }));
                    match caught.map(|r| r.reason) {
                        Ok(StopReason::InputEnded) => {}
                        Ok(other) => {
                            let _ = backend.emergency_stop();
                            sh.end(format!("the station stopped: {other:?}"));
                            break;
                        }
                        Err(_) => {
                            let _ = backend.emergency_stop();
                            sh.end(
                                "the station's loop panicked; the emergency stop was issued".into(),
                            );
                            break;
                        }
                    }
                    if backend.input_overloads().iter().any(|o| *o) {
                        // An overloaded input reads nothing a calibration can use.
                        let _ = backend.emergency_stop();
                        sh.end("an input overloaded; the station took its emergency stop".into());
                        break;
                    }
                }
                let _ = backend.close();
            })
            .map_err(|e| format!("the station's thread did not start: {e}"))?;
        (self.log)(format!("the station opened at {fs} Hz"));
        self.live = Some(Live {
            shared: shared.clone(),
            pump: Some(pump),
            _keep: keep,
        });
        Ok(shared)
    }

    /// Wait until `done` holds, ending early on a stop, an abort or the station
    /// ending.
    fn wait(
        &self,
        shared: &Shared,
        patience: Duration,
        what: &str,
        mut done: impl FnMut() -> bool,
    ) -> Result<(), String> {
        let t0 = Instant::now();
        loop {
            if done() {
                return Ok(());
            }
            if let Some(why) = self.flags.stopping() {
                return Err(format!("{what}: {why}"));
            }
            if let Some(why) = shared.ended() {
                return Err(format!("{what}: {why}"));
            }
            if t0.elapsed() > patience {
                return Err(format!(
                    "{what}: the station did not answer in {patience:?}"
                ));
            }
            std::thread::sleep(POLL);
        }
    }

    fn frames_for(&self, seconds: f64) -> u64 {
        (seconds * self.fs).round().max(1.0) as u64
    }

    fn patience_for(&self, frames: u64) -> Duration {
        // Ten times real time, and never under the ramp's own patience.
        RAMP_PATIENCE + Duration::from_secs_f64(10.0 * frames as f64 / self.fs)
    }
}

impl StationIo for EngineStation {
    fn drive(&mut self, output: &ChannelRef, drive: Drive, settle_s: f64) -> Result<(), String> {
        let k = self
            .outputs
            .iter()
            .position(|o| o == output)
            .ok_or_else(|| {
                format!(
                    "{}/{} is not an output of this station",
                    output.device_id, output.channel
                )
            })?;
        if let Some(why) = self.flags.stopping() {
            return Err(format!("not driven: {why}"));
        }
        let shared = self.open()?;
        let generation = {
            let mut ctl = shared.ctl();
            ctl.generation += 1;
            for j in 0..ctl.dc.len() {
                ctl.dc[j] = 0.0;
                ctl.amp[j] = 0.0;
            }
            match drive {
                Drive::Dc { volts } => ctl.dc[k] = volts,
                Drive::Sine { peak_v, hz } => {
                    ctl.amp[k] = peak_v;
                    ctl.hz[k] = hz;
                }
            }
            ctl.generation
        };
        self.wait(&shared, RAMP_PATIENCE, "the ramp", || {
            shared.settled.load(Ordering::Acquire) >= generation
        })?;
        let f0 = shared.frames.load(Ordering::Acquire);
        let n = self.frames_for(settle_s) + self.latency_frames;
        self.wait(&shared, self.patience_for(n), "the settling time", || {
            shared.frames.load(Ordering::Acquire) >= f0 + n
        })
    }

    fn zero(&mut self) -> Result<(), String> {
        let Some(mut live) = self.live.take() else {
            return Ok(());
        };
        let shared = live.shared.clone();
        let mut result = Ok(());
        if !self.flags.abort.load(Ordering::Acquire) && shared.ended().is_none() {
            let generation = {
                let mut ctl = shared.ctl();
                ctl.generation += 1;
                for j in 0..ctl.dc.len() {
                    ctl.dc[j] = 0.0;
                    ctl.amp[j] = 0.0;
                }
                ctl.capture = None;
                ctl.generation
            };
            let t0 = Instant::now();
            while shared.settled.load(Ordering::Acquire) < generation {
                if self.flags.abort.load(Ordering::Acquire) || shared.ended().is_some() {
                    break;
                }
                if t0.elapsed() > RAMP_PATIENCE {
                    // The ramp did not finish: the emergency stop instead.
                    self.flags.abort.store(true, Ordering::Release);
                    result = Err("the ramp to zero did not finish; the station took its \
                                  emergency stop"
                        .to_owned());
                    break;
                }
                std::thread::sleep(POLL);
            }
        }
        shared.quit.store(true, Ordering::Release);
        if let Some(p) = live.pump.take() {
            let _ = p.join();
        }
        let ended = shared.ended().unwrap_or_default();
        (self.log)(format!("the station went to zero and closed ({ended})"));
        if ended.starts_with("aborted") || ended == "closed" {
            result
        } else {
            result.and(Err(ended))
        }
    }

    fn read_inputs(
        &mut self,
        inputs: &[ChannelRef],
        window_s: f64,
    ) -> Result<Vec<InputStats>, String> {
        let idx: Vec<usize> = inputs
            .iter()
            .map(|c| {
                self.inputs.iter().position(|i| i == c).ok_or_else(|| {
                    format!(
                        "{}/{} is not an input of this station",
                        c.device_id, c.channel
                    )
                })
            })
            .collect::<Result<_, _>>()?;
        let shared = self
            .live
            .as_ref()
            .map(|l| l.shared.clone())
            .ok_or("the station is not open: an input is read with a level driven")?;
        let need = self.frames_for(window_s);
        let block = self.frames_for(1.0 / BLOCKS_PER_S);
        shared.ctl().capture = Some(Capture::new(idx, need, block));
        let r = self.wait(
            &shared,
            self.patience_for(need),
            "the reading window",
            || shared.ctl().capture.as_ref().is_some_and(|c| c.done),
        );
        let cap = shared.ctl().capture.take();
        r?;
        cap.map(|c| c.stats())
            .ok_or_else(|| "the reading window was lost".to_owned())
    }
}

impl Drop for EngineStation {
    fn drop(&mut self) {
        let _ = self.zero();
    }
}
