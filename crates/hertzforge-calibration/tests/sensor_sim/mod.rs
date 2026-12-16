//! A simulated station for the sensor procedure: the simulator's calibration
//! stack, a closed loop that holds the level on the reference's input, and a
//! single-bin DFT over whole cycles that estimates each input's tone.
//!
//! The person steps are the test's to act out: [`SimStation::swap_cables`] for
//! the channel swap and [`SimStation::remount`] for a remount, before the test
//! confirms the step, as an operator would.
#![allow(dead_code)]

use hertzforge_calibration::record::{ChannelRef, Direction};
use hertzforge_calibration::sensor::math::Phasor;
use hertzforge_calibration::sensor::procedure::{ComparisonStation, Hold, Tones};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable};
use hertzforge_hal::{AcquisitionConfig, Backend};
use hertzforge_hal_sim::{CalibrationStack, PlantModel, SimBackend, SimConfig, C64};
use std::f64::consts::TAU;

/// The station's rate: 2 kHz, the top of the default band, is an eighth of
/// the Nyquist frequency.
pub const FS: f64 = 25_600.0;
/// Seconds the level settles after any change of frequency or amplitude.
const SETTLE_S: f64 = 2.0;
/// The shortest block, seconds.
const MIN_BLOCK_S: f64 = 0.5;
/// The closed loop stops correcting within this fraction of the level asked.
const LOOP_TOLERANCE: f64 = 0.002;
const MAX_CORRECTIONS: usize = 6;
/// The largest drive the loop gives, volts peak.
const DRIVE_LIMIT_V: f64 = 20.0;

pub fn input(n: u32) -> ChannelRef {
    ChannelRef {
        device_id: "Mod1".into(),
        channel: format!("ai{n}"),
        direction: Direction::Input,
    }
}

fn table(n_in: usize) -> ChannelTable {
    let mut t = ChannelTable::new();
    for k in 0..=n_in {
        let mut c = Channel::new(k as u32 + 1);
        c.role = if k < n_in {
            ChannelRole::Control
        } else {
            ChannelRole::Drive
        };
        c.range_max = 1e9;
        t.channels.push(c);
    }
    t
}

fn start(stack: &CalibrationStack) -> SimBackend {
    let mut b = SimConfig::new()
        .sample_rate_hz(FS)
        .plant(PlantModel::CalibrationStack(stack.clone()))
        .shared_clock(true)
        .build();
    b.open().unwrap();
    b.configure(&table(stack.n_inputs()), &AcquisitionConfig::new(FS, 512))
        .unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    b
}

/// The number of samples of a block at `hz`: whole cycles, at least
/// [`MIN_BLOCK_S`], the first count of cycles that is a whole number of
/// samples (to a millionth of a sample), else the nearest found in 4 s.
pub fn block_len(hz: f64) -> usize {
    let first = (hz * MIN_BLOCK_S).ceil().max(1.0) as usize;
    let last = ((hz * 4.0).ceil() as usize).max(first);
    let mut best = (f64::INFINITY, first);
    for c in first..=last {
        let n = c as f64 * FS / hz;
        let off = (n - n.round()).abs();
        if off < 1e-6 {
            return n.round() as usize;
        }
        if off < best.0 {
            best = (off, c);
        }
    }
    (best.1 as f64 * FS / hz).round() as usize
}

pub struct SimStation {
    pub stack: CalibrationStack,
    backend: SimBackend,
    /// The drive's phase, radians, kept continuous across changes.
    phase: f64,
    hz: f64,
    amp: f64,
    /// Reference volts per drive volt at the last frequency held.
    gain: Option<f64>,
    /// Every level held, in order.
    pub log: Vec<Hold>,
    pub zeros: usize,
    /// Fail the hold with this number (from 1), once.
    pub fail_on_hold: Option<usize>,
    /// Each mount's factor on the test gauge's sensitivity; mount 0 first.
    pub mount_factors: Vec<f64>,
    base_test_mv_per_g: f64,
}

impl SimStation {
    pub fn new(stack: CalibrationStack) -> SimStation {
        let backend = start(&stack);
        SimStation {
            base_test_mv_per_g: stack.test.sensitivity_mv_per_g,
            stack,
            backend,
            phase: 0.0,
            hz: 0.0,
            amp: 0.0,
            gain: None,
            log: Vec::new(),
            zeros: 0,
            fail_on_hold: None,
            mount_factors: vec![1.0],
        }
    }

    fn index(&self, c: &ChannelRef) -> Result<usize, String> {
        (0..self.stack.n_inputs())
            .find(|&k| &input(k as u32) == c)
            .ok_or_else(|| format!("no input {}/{}", c.device_id, c.channel))
    }

    /// The operator exchanges the two cables at the chassis.
    pub fn swap_cables(&mut self) {
        self.backend.swap_calibration_channels().unwrap();
        self.stack.swap_channels();
    }

    /// The operator remounts the test sensor: mount `m` has its own factor on
    /// the test gauge's sensitivity. The table stops and starts again.
    pub fn remount(&mut self, m: usize) {
        let f = self.mount_factors.get(m).copied().unwrap_or(1.0);
        self.stack.test.sensitivity_mv_per_g = self.base_test_mv_per_g * f;
        self.backend = start(&self.stack);
        self.amp = 0.0;
        self.hz = 0.0;
    }

    /// Run `frames` at the present drive; with `tones`, the single-bin DFT of
    /// each listed input over them.
    fn run(&mut self, frames: usize, tones: &[usize]) -> Vec<C64> {
        let n_in = self.stack.n_inputs();
        let block = 512;
        let mut drive = vec![0.0f32; block];
        let mut buf = vec![0.0f32; block * n_in];
        let mut acc = vec![C64::new(0.0, 0.0); tones.len()];
        let w = TAU * self.hz / FS;
        let mut done = 0;
        while done < frames {
            let m = block.min(frames - done);
            let mut ph = Vec::with_capacity(m);
            for d in drive[..m].iter_mut() {
                *d = (self.amp * self.phase.sin()) as f32;
                ph.push(self.phase);
                self.phase = (self.phase + w) % TAU;
            }
            assert_eq!(self.backend.write_drive(&drive[..m]).unwrap(), m);
            self.backend.read_input(&mut buf[..m * n_in]).unwrap();
            if !tones.is_empty() {
                for (frame, p) in buf[..m * n_in].chunks(n_in).zip(&ph) {
                    // sin(p) = Re(-j e^{jp}): the drive itself estimates as its amplitude.
                    let (s, c) = p.sin_cos();
                    for (a, &k) in acc.iter_mut().zip(tones) {
                        let v = frame[k] as f64;
                        *a += C64::new(v * s, v * c);
                    }
                }
            }
            done += m;
        }
        acc.iter().map(|a| *a * (2.0 / frames as f64)).collect()
    }
}

impl ComparisonStation for SimStation {
    fn hold_and_measure(
        &mut self,
        hold: &Hold,
        inputs: &[ChannelRef],
        blocks: usize,
    ) -> Result<Tones, String> {
        self.log.push(hold.clone());
        if let Some(n) = self.fail_on_hold {
            if self.log.len() == n {
                self.fail_on_hold = None;
                return Err("the simulated amplifier tripped".into());
            }
        }
        let control = self.index(&hold.control)?;
        let idx: Vec<usize> = inputs
            .iter()
            .map(|c| self.index(c))
            .collect::<Result<_, _>>()?;
        let len = block_len(hold.hz);
        let settle = (SETTLE_S * FS) as usize;
        if self.hz != hold.hz || self.amp == 0.0 {
            self.hz = hold.hz;
            // From the last frequency's gain, or a small level to find it.
            self.amp = match self.gain {
                Some(g) => (hold.peak_v / g).min(DRIVE_LIMIT_V),
                None => 0.1,
            };
        }
        // The closed loop: settle, read the reference, correct.
        let mut held = false;
        for _ in 0..MAX_CORRECTIONS {
            self.run(settle, &[]);
            let v = self.run(len, &[control])[0].norm();
            if v == 0.0 {
                return Err("the reference's input read no tone".into());
            }
            self.gain = Some(v / self.amp);
            if (v / hold.peak_v - 1.0).abs() <= LOOP_TOLERANCE {
                held = true;
                break;
            }
            self.amp = (self.amp * hold.peak_v / v).min(DRIVE_LIMIT_V);
        }
        if !held {
            return Err(format!("the level did not settle at {} Hz", hold.hz));
        }
        let mut out = Vec::with_capacity(blocks);
        for _ in 0..blocks {
            out.push(
                self.run(len, &idx)
                    .into_iter()
                    .map(|c| Phasor { re: c.re, im: c.im })
                    .collect(),
            );
        }
        Ok(Tones {
            blocks: out,
            drive_v: self.amp,
        })
    }

    fn zero(&mut self) -> Result<(), String> {
        self.zeros += 1;
        self.amp = 0.0;
        self.run(512, &[]);
        Ok(())
    }
}
