//! A level step on a station that holds about a second of drive (a USB card's buffers), and
//! on an article louder than its identification said: how far over the new level the article
//! goes before the loop has settled.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
    OutputBufferContract, UnderrunPolicy,
};
use hertzforge_hal_sim::{SimBackend, SimConfig};
use hertzforge_random::service::config::{LevelSchedule, RandomTestConfig, RunMode};
use hertzforge_random::service::RandomService;
use hertzforge_random::LoopConfig;
use std::sync::{Arc, Mutex};

/// The simulator, holding `late` frames of drive ahead of what it plays, with an article
/// whose gain can move. Every response it gave is kept.
struct LateStation {
    inner: SimBackend,
    late: usize,
    said: Arc<Mutex<Vec<f32>>>,
    gain: Arc<Mutex<f32>>,
}

impl Backend for LateStation {
    fn caps(&self) -> Caps {
        let mut caps = self.inner.caps();
        if self.late > 0 {
            let policy = caps
                .output_buffer
                .map_or(UnderrunPolicy::RampDownThenAbort, |b| b.underrun_policy);
            caps.output_buffer = Some(OutputBufferContract {
                min_lookahead_frames: self.late as u32,
                underrun_policy: policy,
            });
        }
        caps
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let r = self.inner.read_input(out)?;
        if let InputRead::Frames(n) = r {
            let gain = *self.gain.lock().unwrap();
            for x in &mut out[..n] {
                *x *= gain;
            }
            self.said.lock().unwrap().extend_from_slice(&out[..n]);
        }
        Ok(r)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        self.inner.write_drive(drive)
    }
    fn pause(&mut self) -> Result<bool, HalError> {
        self.stop().map(|()| true)
    }
    fn reserve_frames(&self) -> usize {
        if self.late > 0 {
            64
        } else {
            self.inner.reserve_frames()
        }
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
}

fn table() -> ChannelTable {
    let mut t = ChannelTable::new();
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.units = Units::AccelG;
    ctrl.range_max = 100.0;
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    t.channels.push(ctrl);
    t.channels.push(drv);
    t
}

/// Control loops at each level.
const LOOPS: usize = 14;

/// One run up and down the levels of `order`, on a station holding `late_s` seconds of drive
/// and an article `louder_db` over its identification. Returns how far the article is from
/// the level, dB, loop by loop.
fn run(late_s: f64, order: &[f64], louder_db: f32, seed: u64) -> Vec<f64> {
    let mut lc = LoopConfig::demo_default();
    lc.cola_seed ^= seed;
    let fs = lc.fs_hz;
    let said = Arc::new(Mutex::new(Vec::new()));
    let gain = Arc::new(Mutex::new(1.0f32));
    let station = LateStation {
        inner: SimConfig::new()
            .sample_rate_hz(fs)
            .resonances(vec![(200.0, 20.0), (550.0, 25.0)])
            .noise_level(2e-4)
            .feedthrough(0.35)
            .shared_clock(true)
            .seed(seed)
            .max_input_channels(1)
            .max_output_channels(1)
            .build(),
        late: (late_s * fs) as usize,
        said: said.clone(),
        gain: gain.clone(),
    };
    let mut flat = BreakpointTable::new("flat");
    flat.push(BreakpointRow::psd(60.0, 0.01));
    flat.push(BreakpointRow::psd(780.0, 0.01));
    let mut cfg = RandomTestConfig::siso(flat, 1);
    let mut levels = order.to_vec();
    levels.sort_by(f64::total_cmp);
    levels.dedup();
    cfg.schedule = LevelSchedule {
        mode: RunMode::Manual,
        start_db: levels[0],
        dwell_s: vec![600.0; levels.len()],
        table_db: levels.clone(),
    };
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.level_ramp_s = 3.0;
    let mut svc = RandomService::new(
        cfg,
        table(),
        lc.clone(),
        Box::new(station),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-late-station")),
    )
    .expect("service builds");
    svc.set_review_after_sysid(false);
    svc.assess_feasibility().expect("feasibility");
    svc.arm().expect("arm");
    svc.run_sysid(8).expect("sysid");
    assert!(svc.coherence_gate().expect("gate"));
    *gain.lock().unwrap() = 10f32.powf(louder_db / 20.0);
    let full = svc.full_target_grms();
    let segment = (lc.segment_seconds() * fs) as usize;
    let mut over = Vec::new();
    for (n, level) in order.iter().enumerate() {
        if n > 0 {
            let i = levels.iter().position(|l| l == level).unwrap();
            svc.jump_to_table_level(i).expect("level");
        }
        for _ in 0..LOOPS {
            assert!(svc.loop_tick().expect("tick"), "ended: {:?}", svc.trip());
            let said = said.lock().unwrap();
            let last = &said[said.len() - segment..];
            let power = last.iter().map(|x| f64::from(*x).powi(2)).sum::<f64>() / segment as f64;
            over.push(10.0 * power.log10() - 20.0 * full.log10() - svc.schedule_level_db());
        }
    }
    over
}

/// The same run with eight different drives, averaged: what is left is the loop's own doing.
fn average(late_s: f64, order: &[f64], louder_db: f32) -> Vec<f64> {
    let mut mean = vec![0.0; order.len() * LOOPS];
    for seed in 0..8 {
        for (m, x) in mean
            .iter_mut()
            .zip(run(late_s, order, louder_db, 7919 * seed))
        {
            *m += x / 8.0;
        }
    }
    mean
}

/// A 12 dB step up and down with 1.1 s of drive held: the ramp is 3 s and a loop 1.5 s, so
/// the first loop after the ramp hears mostly the ramp. Read as the new level it drove the
/// article 0.89 dB past it.
#[test]
fn a_level_step_on_a_station_that_answers_late_does_not_overshoot() {
    let over = average(1.1, &[-12.0, 0.0, -12.0], 0.0);
    println!("{over:.2?}");
    for level in 1..3 {
        for (n, x) in over[level * LOOPS..][..LOOPS].iter().enumerate().skip(3) {
            assert!(x.abs() < 0.5, "step {level}, loop {n}: {x:+.2} dB");
        }
    }
}

/// An article 2 dB louder than identified: the loop takes the 2 dB off at the first level,
/// and the next level does not bring it back.
#[test]
fn a_level_step_does_not_give_back_what_the_loop_took_off() {
    let over = average(0.0, &[-12.0, -9.0, 0.0], 2.0);
    println!("{over:.2?}");
    assert!(
        over[2] > 1.5,
        "the first level finds it: {:+.2} dB",
        over[2]
    );
    for level in 1..3 {
        for (n, x) in over[level * LOOPS..][..LOOPS].iter().enumerate() {
            assert!(*x < 0.5, "step {level}, loop {n}: {x:+.2} dB");
        }
    }
}
