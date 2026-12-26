//! The peak level holds what MIMO Random sends, not only what it synthesizes.
//!
//! A loop's drive is synthesized at the level the loop starts from and clipped at
//! each output's peak level; the level ramp then scales it, block by block, on its
//! way out, in the segment and in the drive that keeps the output fed after it. So
//! the bound is taken again after the ramp, in the playback step, and the ramp's
//! rise is counted into the drive rms the abort level is held against.
mod common;

use common::*;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_mimo_random::{MimoRandomService, MimoState};
use hertzforge_module_abi::StationClass;
use std::sync::{Arc, Mutex};

/// The simulator, with the largest sample each output was sent.
struct PeakTap {
    inner: Box<dyn Backend>,
    peaks: Arc<Mutex<Vec<f32>>>,
}

impl Backend for PeakTap {
    fn caps(&self) -> Caps {
        self.inner.caps()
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
        self.inner.read_input(out)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let mut peaks = self.peaks.lock().unwrap();
        let n = peaks.len();
        for (i, v) in drive.iter().enumerate() {
            peaks[i % n] = peaks[i % n].max(v.abs());
        }
        drop(peaks);
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
}

/// A 4 by 4 test that climbs `climb_db` over `climb_s` seconds to its first rung,
/// engaged, and the peaks sent since it engaged.
fn climbing(
    tag: &str,
    (climb_db, climb_s): (f64, f64),
    peak_v: Option<f64>,
    feed: bool,
) -> (MimoRandomService, Arc<Mutex<Vec<f32>>>) {
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    cfg.estimation.frames_per_loop = 16;
    cfg.soft_start_db = climb_db;
    cfg.level_ramp_s = climb_s;
    if let Some(v) = peak_v {
        for d in &mut cfg.drives {
            (d.peak_v, d.ceiling_vrms, d.pretest_max_vrms) = (v, v, v);
        }
    }
    let peaks = Arc::new(Mutex::new(vec![0.0f32; 4]));
    let tap = PeakTap {
        inner: backend(&p, &grid, 0x51_4D_00, 1e-4),
        peaks: Arc::clone(&peaks),
    };
    let mut svc = MimoRandomService::new(
        cfg,
        table,
        grid.loop_config(),
        Box::new(tap),
        StationClass::HertzforgeSim,
        data_root(tag),
    )
    .expect("the service builds");
    svc.set_gap_feed(Some(feed));
    let st = svc.run_auto(0).expect("the run engages");
    assert_eq!(st, MimoState::Engaged, "{:?}", svc.trip());
    peaks.lock().unwrap().fill(0.0);
    (svc, peaks)
}

/// Mutation: drop `set_peak_limits` in `MimoRandomService::arm`.
#[test]
fn a_climb_to_level_sends_no_sample_over_a_drives_peak_level() {
    const PEAK_V: f64 = 0.75;
    let (mut svc, peaks) = climbing("peak-climb", (12.0, 4.0), Some(PEAK_V), false);
    let mut loops = 0;
    while loops < 8 && svc.state().is_running() && svc.loop_tick().expect("a loop") {
        loops += 1;
    }
    let sent = peaks.lock().unwrap().clone();
    for (k, &v) in sent.iter().enumerate() {
        assert_eq!(
            f64::from(v),
            PEAK_V,
            "drive {k} sent {v} V: held, never over"
        );
    }
    assert!(
        svc.log()
            .events()
            .iter()
            .any(|e| format!("{e:?}").contains("over a peak level; they were held at it")),
        "the run's log counts what was held"
    );
}

/// The rms the abort level is held against covers the climb through the drive fed
/// after the segment, not only through the segment.
/// Mutation: drop `fed_seconds` from the lift in `loop_tick`.
#[test]
fn the_drive_rms_judged_in_a_climb_counts_the_feed_after_the_segment() {
    const CLIMB_DB: f64 = 120.0;
    const CLIMB_S: f64 = 12.0;
    let rms = |feed: bool| {
        let tag = if feed { "lift-fed" } else { "lift-dry" };
        let (mut svc, _) = climbing(tag, (CLIMB_DB, CLIMB_S), None, feed);
        let segment_s = svc.loop_config().segment_seconds();
        assert!(
            segment_s < 0.6 * CLIMB_S,
            "still climbing after {segment_s} s"
        );
        // So far down the response is all noise, which may end the run after the loop: the
        // rms is taken before that.
        svc.loop_tick().expect("a loop");
        svc.drive_rms()[0]
    };
    // The shortest feed is half a second.
    let rise_db = 20.0 * (rms(true) / rms(false)).log10();
    let through_the_feed_db = 0.5 * CLIMB_DB / CLIMB_S;
    // The two records are two draws, whose rms differ by less than 1 dB.
    assert!(
        rise_db > through_the_feed_db - 1.0,
        "the feed's rise of {through_the_feed_db:.2} dB is counted: {rise_db:.2} dB"
    );
}
