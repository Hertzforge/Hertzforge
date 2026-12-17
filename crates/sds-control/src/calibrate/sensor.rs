//! The station as the sensor procedure drives it (docs/sensor-calibration.md,
//! "In the Control Service"): one output drives the shaker's amplifier, and a
//! closed loop holds a sine of a set amplitude on the reference's input.
//!
//! The loop is the Sine module's amplitude servo ([`AmplitudeServo`]), stepped
//! once per correction: the level is read on the reference by a single-bin DFT
//! over whole cycles of the drive, the servo gives the next drive, and the drive
//! changes by the station's ramp. The drive never passes the clamp (the plan's
//! drive limit, itself never above the output's range or
//! [`ABSOLUTE_OUTPUT_LIMIT_V`]). A reference that reads no tone, a level the
//! clamp cannot reach, or a level not held within [`MAX_CORRECTIONS`] is
//! refused, and the station takes its emergency stop: the drive is never pushed
//! up without bound. Every other change of level is a ramp, and the station is
//! at zero and closed whenever no measurement is under way (the run's
//! [`ComparisonStation::zero`]).
//!
//! On the simulator the station is the simulator's calibration stack
//! ([`SimStack`]): a back-to-back stack whose two gauges read volts, run through
//! the same engine, ramps and windows as a hardware station.

use super::station::EngineStation;
use hertzforge_calibration::procedure::Drive;
use hertzforge_calibration::procedure::StationIo;
use hertzforge_calibration::record::ChannelRef;
use hertzforge_calibration::sensor::math::Phasor;
use hertzforge_calibration::sensor::procedure::{ComparisonStation, Hold, Tones};
use hertzforge_dsp::sine::AmplitudeServo;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::{CalibrationStack, PlantModel, SimBackend, SimConfig};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Instant;

/// The simulated stack's rate: the top of a comparison's default band, 2 kHz, is
/// an eighth of the Nyquist frequency.
pub const SIM_RATE_HZ: f64 = 25_600.0;
/// No drive passes this, volts peak, whatever the plan or the output allows.
pub const ABSOLUTE_OUTPUT_LIMIT_V: f64 = 10.0;
/// Seconds a level settles after every change of frequency or amplitude.
pub const SETTLE_S: f64 = 2.0;
/// The shortest block a tone is estimated over, seconds.
pub const MIN_BLOCK_S: f64 = 0.5;
/// The loop stops correcting within this fraction of the level asked.
pub const LOOP_TOLERANCE: f64 = 0.002;
/// The corrections the loop makes before it refuses a level it has not held.
pub const MAX_CORRECTIONS: usize = 8;
/// The largest change one correction makes, dB.
pub const MAX_STEP_DB: f64 = 20.0;
/// A reading below this fraction of the level asked is no tone: a dead or
/// disconnected reference, not a call for more drive.
pub const NO_TONE_FRACTION: f64 = 1e-3;
/// The first drive at a frequency when no gain is known yet, volts peak.
pub const START_DRIVE_V: f64 = 0.1;
/// A drive predicted from the gain found at another frequency starts this far
/// below the prediction, so a level is approached from below.
const FEEDFORWARD_FRACTION: f64 = 0.5;

/// The frames of a block at `hz` on a station at `fs`: whole cycles, at least
/// [`MIN_BLOCK_S`], the first count of cycles that is a whole number of samples
/// (to a millionth of a sample), else the nearest found within 4 s.
pub fn block_len(fs: f64, hz: f64) -> u64 {
    let first = (hz * MIN_BLOCK_S).ceil().max(1.0) as u64;
    let last = ((hz * 4.0).ceil() as u64).max(first);
    let mut best = (f64::INFINITY, first);
    for c in first..=last {
        let n = c as f64 * fs / hz;
        let off = (n - n.round()).abs();
        if off < 1e-6 {
            return n.round() as u64;
        }
        if off < best.0 {
            best = (off, c);
        }
    }
    (best.1 as f64 * fs / hz).round() as u64
}

/// The station for a sensor comparison: the engine station, the output that
/// drives the shaker and the clamp on that drive.
pub struct SensorStation {
    station: EngineStation,
    output: ChannelRef,
    limit_v: f64,
    /// Reference volts per drive volt at the last frequency held.
    gain: Option<(f64, f64)>,
    log: Arc<dyn Fn(String) + Send + Sync>,
}

impl SensorStation {
    /// `limit_v` is the clamp, already the smallest of the plan's drive limit,
    /// the output's range and [`ABSOLUTE_OUTPUT_LIMIT_V`].
    pub fn new(
        station: EngineStation,
        output: ChannelRef,
        limit_v: f64,
        log: Arc<dyn Fn(String) + Send + Sync>,
    ) -> SensorStation {
        SensorStation {
            station,
            output,
            limit_v: limit_v.min(ABSOLUTE_OUTPUT_LIMIT_V),
            gain: None,
            log,
        }
    }

    /// The drive clamp, volts peak.
    pub fn limit_v(&self) -> f64 {
        self.limit_v
    }

    /// Whether the station is open (and so possibly driving).
    pub fn is_open(&self) -> bool {
        self.station.is_open()
    }

    fn tones(
        &mut self,
        inputs: &[ChannelRef],
        len: u64,
        blocks: usize,
    ) -> Result<Vec<Vec<Phasor>>, String> {
        Ok(self
            .station
            .read_tones(&self.output, inputs, len, blocks)?
            .into_iter()
            .map(|b| b.into_iter().map(|(re, im)| Phasor { re, im }).collect())
            .collect())
    }

    /// The emergency stop, and the refusal that says why.
    fn refuse(&mut self, why: String) -> Result<Tones, String> {
        self.station.emergency_stop(&why);
        self.gain = None;
        Err(why)
    }

    /// The first drive at `hz`, from the gain found last, else a small one.
    fn start_drive(&self, hold: &Hold) -> f64 {
        let v = match self.gain {
            Some((hz, g)) if hz == hold.hz && g > 0.0 => hold.peak_v / g,
            Some((_, g)) if g > 0.0 => FEEDFORWARD_FRACTION * hold.peak_v / g,
            _ => START_DRIVE_V,
        };
        v.min(self.limit_v)
    }
}

impl ComparisonStation for SensorStation {
    fn hold_and_measure(
        &mut self,
        hold: &Hold,
        inputs: &[ChannelRef],
        blocks: usize,
    ) -> Result<Tones, String> {
        if !(hold.hz.is_finite() && hold.hz > 0.0 && hold.peak_v.is_finite() && hold.peak_v > 0.0) {
            return Err(format!(
                "a level of {} V at {} Hz cannot be held",
                hold.peak_v, hold.hz
            ));
        }
        let fs = self.station.rate_hz();
        if hold.hz >= fs / 2.0 {
            return Err(format!(
                "{} Hz is not below half the station's rate ({fs} Hz)",
                hold.hz
            ));
        }
        let len = block_len(fs, hold.hz);
        let mut drive = self.start_drive(hold);
        let mut servo = AmplitudeServo::new(hold.peak_v, MAX_STEP_DB)
            .with_gains(0.0, 1.0)
            .with_drive_ceiling(self.limit_v)
            .with_fault_fraction(NO_TONE_FRACTION);
        servo.set_feedforward_scale(drive);
        let control = std::slice::from_ref(&hold.control);
        let mut held = false;
        for k in 0..MAX_CORRECTIONS {
            self.station.drive(
                &self.output,
                Drive::Sine {
                    peak_v: drive,
                    hz: hold.hz,
                },
                SETTLE_S,
            )?;
            let v = self.tones(control, len, 1)?[0][0].magnitude();
            (self.log)(format!(
                "the loop at {} Hz, correction {k}: drive {drive:.6} V, reference {v:.6} V \
                 ({:.6} V asked)",
                hold.hz, hold.peak_v
            ));
            if !(v.is_finite()) {
                return self.refuse(format!(
                    "the reference's input read no number at {} Hz",
                    hold.hz
                ));
            }
            if v > 0.0 {
                self.gain = Some((hold.hz, v / drive));
            }
            if (v / hold.peak_v - 1.0).abs() <= LOOP_TOLERANCE {
                held = true;
                break;
            }
            let next = servo.update(v, 1.0);
            if servo.faulted() {
                return self.refuse(format!(
                    "the reference's input read no tone at {} Hz ({v:.3e} V at {drive:.6} V of \
                     drive): the drive is not raised into a dead or disconnected reference",
                    hold.hz
                ));
            }
            if v < hold.peak_v && drive >= self.limit_v * (1.0 - 1e-9) {
                return self.refuse(format!(
                    "the level asked at {} Hz ({:.6} V on the reference) needs more drive than \
                     the clamp of {} V: the reference read {v:.6} V at the clamp",
                    hold.hz, hold.peak_v, self.limit_v
                ));
            }
            drive = next.min(self.limit_v);
        }
        if !held {
            return self.refuse(format!(
                "the level was not held at {} Hz within {MAX_CORRECTIONS} corrections",
                hold.hz
            ));
        }
        let blocks = self.tones(inputs, len, blocks)?;
        Ok(Tones {
            blocks,
            drive_v: drive,
        })
    }

    fn zero(&mut self) -> Result<(), String> {
        self.station.zero()
    }
}

// ---------------------------------------------------------------------------------
// The simulated calibration stack.

/// What the simulated stack has seen, for the tests.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct StackSeen {
    /// How many times the station was opened.
    pub opens: u32,
    /// How many times it was closed.
    pub closes: u32,
    /// The largest drive sample written, volts.
    pub max_drive_v: f64,
    /// The last drive sample written, volts.
    pub last_drive_v: f64,
    /// Drive samples written that were not 0 V.
    pub nonzero_samples: u64,
    /// Emergency stops taken.
    pub emergency_stops: u32,
    /// Channel swaps made.
    pub swaps: u32,
}

struct StackInner {
    sim: SimBackend,
    seen: StackSeen,
}

/// The simulator's calibration stack, kept across the station's openings so a
/// swap made while it is closed holds at the next one.
#[derive(Clone)]
pub struct SimStack {
    inner: Arc<Mutex<StackInner>>,
}

impl SimStack {
    /// A stack, refused when it cannot run at [`SIM_RATE_HZ`].
    pub fn new(stack: CalibrationStack) -> Result<SimStack, String> {
        stack.validate(SIM_RATE_HZ)?;
        let sim = SimConfig::new()
            .sample_rate_hz(SIM_RATE_HZ)
            .plant(PlantModel::CalibrationStack(stack))
            .shared_clock(true)
            .build();
        Ok(SimStack {
            inner: Arc::new(Mutex::new(StackInner {
                sim,
                seen: StackSeen::default(),
            })),
        })
    }

    fn inner(&self) -> MutexGuard<'_, StackInner> {
        self.inner.lock().unwrap_or_else(|p| p.into_inner())
    }

    /// The stack as it stands now, a swap included.
    pub fn stack(&self) -> CalibrationStack {
        match self.inner().sim.plant_model() {
            PlantModel::CalibrationStack(s) => s.clone(),
            _ => unreachable!("a SimStack is built on a calibration stack"),
        }
    }

    /// The person's swap of the two cables at the chassis, as confirmed.
    pub fn swap_channels(&self) -> Result<(), String> {
        let mut g = self.inner();
        g.sim.swap_calibration_channels()?;
        g.seen.swaps += 1;
        Ok(())
    }

    pub fn seen(&self) -> StackSeen {
        self.inner().seen.clone()
    }

    /// A backend over the stack, paced at `speed` times real time (unpaced when
    /// `speed` is not a positive finite number).
    pub fn backend(&self, speed: f64) -> Box<dyn Backend> {
        Box::new(StackBackend {
            stack: self.clone(),
            speed,
            frames: 0,
            started: None,
        })
    }
}

struct StackBackend {
    stack: SimStack,
    speed: f64,
    frames: u64,
    started: Option<Instant>,
}

impl StackBackend {
    /// Hold the pace: the frames played may not run ahead of the clock.
    fn pace(&self) {
        let (Some(t0), true) = (self.started, self.speed.is_finite() && self.speed > 0.0) else {
            return;
        };
        let due = self.frames as f64 / (SIM_RATE_HZ * self.speed);
        let now = t0.elapsed().as_secs_f64();
        if due > now {
            std::thread::sleep(std::time::Duration::from_secs_f64(due - now));
        }
    }
}

impl Backend for StackBackend {
    fn caps(&self) -> Caps {
        self.stack.inner().sim.caps()
    }

    fn open(&mut self) -> Result<(), HalError> {
        let mut g = self.stack.inner();
        g.seen.opens += 1;
        g.sim.open()
    }

    fn close(&mut self) -> Result<(), HalError> {
        let mut g = self.stack.inner();
        g.seen.closes += 1;
        g.sim.close()
    }

    fn take_warnings(&mut self) -> Vec<String> {
        self.stack.inner().sim.take_warnings()
    }

    fn configure(
        &mut self,
        table: &hertzforge_channel_table::ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.stack.inner().sim.configure(table, acq)
    }

    fn arm(&mut self) -> Result<(), HalError> {
        self.stack.inner().sim.arm()
    }

    fn start(&mut self) -> Result<(), HalError> {
        self.started = Some(Instant::now());
        self.frames = 0;
        self.stack.inner().sim.start()
    }

    fn stop(&mut self) -> Result<(), HalError> {
        self.stack.inner().sim.stop()
    }

    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        self.pace();
        let r = self.stack.inner().sim.read_input(out);
        if let Ok(InputRead::Frames(n)) = &r {
            self.frames += *n as u64;
        }
        r
    }

    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let mut g = self.stack.inner();
        for v in drive {
            let v = f64::from(*v).abs();
            if v > 0.0 {
                g.seen.nonzero_samples += 1;
            }
            g.seen.max_drive_v = g.seen.max_drive_v.max(v);
        }
        if let Some(v) = drive.last() {
            g.seen.last_drive_v = f64::from(*v);
        }
        g.sim.write_drive(drive)
    }

    fn output_space(&mut self) -> Option<usize> {
        self.stack.inner().sim.output_space()
    }

    fn input_overloads(&mut self) -> Vec<bool> {
        self.stack.inner().sim.input_overloads()
    }

    fn poll_status(&mut self) -> BackendStatus {
        self.stack.inner().sim.poll_status()
    }

    fn emergency_stop(&mut self) -> Result<(), HalError> {
        let mut g = self.stack.inner();
        g.seen.emergency_stops += 1;
        g.sim.emergency_stop()
    }

    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.stack.inner().sim.take_stop_drive()
    }

    fn output_step_v(&self) -> Option<f64> {
        self.stack.inner().sim.output_step_v()
    }

    /// The TEDS the stack was given for the gauge on `input` (`<device>/ai<k>`),
    /// decoded as a sensor's memory is.
    fn read_teds(&mut self, input: &str) -> Result<Option<hertzforge_hal::Teds>, HalError> {
        let k = input
            .rsplit_once("/ai")
            .and_then(|(_, k)| k.parse::<usize>().ok())
            .ok_or_else(|| HalError::Config(format!("the stack has no input {input:?}")))?;
        self.stack
            .stack()
            .teds_on(k)
            .map(hertzforge_hal::Teds::decode)
            .transpose()
            .map_err(HalError::Io)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_block_holds_whole_cycles_of_at_least_half_a_second() {
        for &hz in &[10.0, 31.5, 100.0, 159.2, 1000.0, 2000.0] {
            for &fs in &[SIM_RATE_HZ, 51_200.0] {
                let n = block_len(fs, hz);
                assert!(n as f64 >= MIN_BLOCK_S * fs - 1.0, "{hz} Hz at {fs}: {n}");
                let cycles = n as f64 * hz / fs;
                assert!(
                    (cycles - cycles.round()).abs() < 1e-3,
                    "{hz} Hz at {fs}: {cycles}"
                );
            }
        }
    }
}
