//! A run at rates under the output's own, on the emulator with its output wired
//! into input 0.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_hal::{AcquisitionConfig, Backend, HalError, InputRead};
use hertzforge_hal_dt9837::{
    plan_from_table, run_lookahead_frames, Dt9837Backend, Emulator, EmulatorParams, EmulatorProbe,
    Multirate,
};
use std::time::{Duration, Instant};

const DEV: &str = "emulated:DT9837A-0";
const TAU: f64 = 2.0 * std::f64::consts::PI;

fn table() -> ChannelTable {
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.interface = Interface::SingleEnded;
    ctrl.units = Units::AccelG;
    ctrl.sensitivity_mv_per_eu = 100.0;
    ctrl.range_max = 50.0;
    ctrl.abort.accel_g = Some(40.0);
    let mut drive = Channel::new(2);
    drive.role = ChannelRole::Drive;
    drive.units = Units::VoltageV;
    drive.sensitivity_mv_per_eu = 1000.0;
    drive.range_max = 5.0;
    ChannelTable {
        channels: vec![ctrl, drive],
        ..ChannelTable::default()
    }
}

struct Bench {
    b: Multirate<Dt9837Backend>,
    probe: EmulatorProbe,
    rate: f64,
    block: usize,
    /// Drive frames written since the arm.
    written: usize,
    read: Vec<f32>,
}

fn bench(rate: f64) -> Bench {
    let t = table();
    let cfg = plan_from_table(&t, &[format!("{DEV}/ai0")], &[format!("{DEV}/ao0")]).unwrap();
    let emu = Emulator::new(EmulatorParams::default());
    let probe = emu.probe();
    let block = (rate * 0.02) as usize;
    let card = Dt9837Backend::with_emulator(emu, cfg, AcquisitionConfig::new(51_200.0, block));
    let mut b = Multirate::new(card);
    b.open().unwrap();
    let actual = b
        .configure(&t, &AcquisitionConfig::new(rate, block))
        .unwrap();
    assert!(
        (actual.actual_rate_hz / rate - 1.0).abs() < 1e-3,
        "{actual:?}"
    );
    assert_eq!(actual.block_frames, block);
    assert_eq!(b.caps().sample_rate_hz, actual.actual_rate_hz);
    Bench {
        b,
        probe,
        rate: actual.actual_rate_hz,
        block,
        written: 0,
        read: Vec::new(),
    }
}

impl Bench {
    fn tone(&self, from: usize, n: usize, hz: f64) -> Vec<f32> {
        (from..from + n)
            .map(|k| (0.5 * (TAU * hz * k as f64 / self.rate).sin()) as f32)
            .collect()
    }

    fn fill(&mut self, hz: f64) -> Result<(), HalError> {
        while let Some(space @ 1..) = self.b.output_space() {
            let part = self.tone(self.written, space, hz);
            let n = self.b.write_drive(&part)?;
            if n == 0 {
                break;
            }
            self.written += n;
        }
        Ok(())
    }

    fn begin(&mut self, hz: f64) {
        self.written = 0;
        self.read.clear();
        self.b.arm().unwrap();
        self.fill(hz).unwrap();
        self.b.start().unwrap();
    }

    fn play(&mut self, seconds: f64, hz: f64) {
        let mut buf = vec![0.0f32; self.block];
        let until = Instant::now() + Duration::from_secs_f64(seconds);
        while Instant::now() < until {
            if let InputRead::Frames(n) = self.b.read_input(&mut buf).unwrap() {
                self.read.extend_from_slice(&buf[..n]);
            }
            self.fill(hz).unwrap();
        }
    }

    /// Amplitude (g) and phase (radians) at `hz` over the last second read, on the
    /// drive's own time axis.
    fn heard(&self, hz: f64) -> (f64, f64) {
        let n = (self.rate as usize).min(self.read.len());
        let from = self.read.len() - n;
        let (mut s, mut c) = (0.0, 0.0);
        for k in from..self.read.len() {
            let (x, w) = (f64::from(self.read[k]), TAU * hz * k as f64 / self.rate);
            s += x * w.sin();
            c += x * w.cos();
        }
        (2.0 * f64::hypot(s, c) / n as f64, c.atan2(s))
    }
}

/// The amplitude at `hz` in a record of the output pin.
fn at_pin(dac: &[f64], hz: f64, rate: f64) -> f64 {
    let (s, c) = dac.iter().enumerate().fold((0.0, 0.0), |(s, c), (k, x)| {
        let w = TAU * hz * k as f64 / rate;
        (s + x * w.sin(), c + x * w.cos())
    });
    2.0 * f64::hypot(s, c) / dac.len() as f64
}

#[test]
fn a_tone_comes_back_at_its_level_at_rates_the_output_cannot_run_at() {
    for (rate, m) in [(1024.0, 50), (4096.0, 12), (8192.0, 6), (16_384.0, 3)] {
        let mut t = bench(rate);
        assert_eq!(t.b.multiple(), m);
        assert!(t.b.inner().caps().sample_rate_hz > 48_000.0);
        let hz = (rate * 0.3).round();
        t.begin(hz);
        t.play(2.5, hz);
        // 0.5 V on 100 mV/g.
        let (g, _) = t.heard(hz);
        assert!((g / 5.0 - 1.0).abs() < 0.01, "{rate} Hz: {g} g");
        // Nothing of the run's own rate is on the output: the tone, and not its image.
        let fast = t.b.inner().caps().sample_rate_hz;
        let dac = t.probe.dac_history();
        let tail = &dac[dac.len() - fast as usize / 2..];
        assert!(at_pin(tail, hz, fast) > 0.49);
        let image = at_pin(tail, t.rate - hz, fast);
        assert!(image < 1e-3, "{rate} Hz: {image} V at the image");
        t.b.stop().unwrap();
        assert_eq!(t.probe.pin_v(), 0.0);
        let taper = t.b.take_stop_drive();
        assert!((taper.len() as f64 / t.rate - 0.25).abs() < 0.01);
        assert_eq!(*taper.last().unwrap(), 0.0);
        t.b.close().unwrap();
    }
}

/// What the delay is for: at 4096 Hz the queue is the one of the rate the card runs at.
#[test]
fn the_queue_is_half_a_second_and_stated_in_the_runs_frames() {
    for rate in [1024.0, 4096.0, 16_384.0] {
        let t = bench(rate);
        let stated = t.b.caps().output_buffer.unwrap().min_lookahead_frames as usize;
        let s = stated as f64 / t.rate;
        assert!((0.4..0.75).contains(&s), "{rate} Hz: {s} s");
        let said = run_lookahead_frames(
            hertzforge_hal_dt9837::config::DEFAULT_LOOKAHEAD_BLOCKS,
            t.block,
            t.rate,
        );
        assert!(said.abs_diff(stated) <= 1, "{said} against {stated}");
        assert!(t.b.reserve_frames() < stated);
    }
}

#[test]
fn an_emergency_stop_takes_the_output_to_zero_within_the_cards_own_bound() {
    let mut t = bench(4096.0);
    t.begin(200.0);
    t.play(1.0, 200.0);
    let bound = t.b.caps().abort_latency_bound.unwrap();
    assert_eq!(Some(bound), t.b.inner().caps().abort_latency_bound);
    let asked = Instant::now();
    t.b.emergency_stop().unwrap();
    assert!(asked.elapsed() < bound + Duration::from_millis(500));
    assert_eq!(t.probe.pin_v(), 0.0);
    assert!(!t.b.take_stop_drive().is_empty());
}

/// A loop that stops writing gets the card's own underrun, not an old drive again.
#[test]
fn a_silent_writer_still_ends_at_zero() {
    let mut t = bench(4096.0);
    t.begin(200.0);
    t.play(0.5, 200.0);
    std::thread::sleep(Duration::from_millis(1500));
    assert!(t.b.write_drive(&[0.1; 64]).is_err());
    assert!(t.b.poll_status().faulted);
    assert_eq!(t.probe.pin_v(), 0.0);
}

/// The delay counts both filters, and is the same at each play of a run.
#[test]
fn every_play_is_heard_as_late_as_the_first() {
    let mut t = bench(4096.0);
    let hz = 16.0;
    let mut phases = Vec::new();
    for _ in 0..3 {
        t.begin(hz);
        t.play(2.2, hz);
        phases.push(t.heard(hz).1);
        assert!(
            t.b.pause().unwrap(),
            "the station was stopped between plays"
        );
    }
    // A run's frame is 0.0245 radians here.
    for p in &phases[1..] {
        let d = (p - phases[0] + 9.42477796).rem_euclid(TAU) - std::f64::consts::PI;
        assert!(d.abs() < 0.02, "{phases:?}");
    }
}

#[test]
fn without_a_drive_the_inputs_run_at_the_rate_asked() {
    let mut t = table();
    t.channels.pop();
    let cfg = plan_from_table(&t, &[format!("{DEV}/ai0")], &[]).unwrap();
    let card = Dt9837Backend::with_emulator(
        Emulator::new(EmulatorParams::default()),
        cfg,
        AcquisitionConfig::new(51_200.0, 64),
    );
    let mut b = Multirate::new(card);
    b.open().unwrap();
    b.configure(&t, &AcquisitionConfig::new(1000.0, 64))
        .unwrap();
    assert_eq!(b.multiple(), 1);
    assert!((b.inner().caps().sample_rate_hz - 1000.0).abs() < 1.0);
}
