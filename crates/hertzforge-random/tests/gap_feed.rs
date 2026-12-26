//! The output stays fed between segments.
//!
//! The defect (MIMO Random on the cDAQ loopback, 2026-12-13): a segment ends
//! once its record is handed to the device, whose queue then covers about one
//! output lookahead (about 60 ms on the NI 9263). The caller's work before the
//! next segment ran with nothing writing the output; a 4 by 4 loop takes 60 to
//! 400 ms there, and about half the hardware runs faulted with the output clock
//! stopped.
//!
//! The fix: the caller hands the plant loop a continuation of the record
//! (`keep_fed`) the moment the segment returns; a thread plays it, tick by tick,
//! through the same engine path until the caller takes it back (`take_fed`) and
//! fades its unplayed continuation into the next record's head.
//!
//! RED-MUTATIONS for this file (each named check reds under one):
//!  * `keep_fed` does nothing                 -> `the_gap_is_played` reds;
//!  * the feed drops the carried queue        -> `wire_is_one_stream` reds;
//!  * the feed's split into played/unplayed is off by any frame
//!    -> `wire_is_one_stream` reds;
//!  * the feed runs on HERTZFORGE-SIM by default -> `sim_has_no_feed` reds;
//!  * the fill ignores the measured gap      -> `the_fill_follows_the_gap` reds.
//!
//! The double paces its reads to the wall clock (the Sim alone runs flat out),
//! declares an output contract, and records every drive write in order.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
    OutputBufferContract, UnderrunPolicy,
};
use hertzforge_hal_sim::{SimBackend, SimConfig};
use hertzforge_module_abi::StationClass;
use hertzforge_random::service::engine::{
    crossfade_head, PlantLoop, GAP_FILL_MAX_S, GAP_FILL_MIN_S,
};
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_random::LoopConfig;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const LOOKAHEAD_FRAMES: u32 = 64;
const FS: f64 = 8192.0;
const BLOCK: usize = 128;

#[derive(Default)]
struct WriteLog {
    wire: Vec<f32>,
}

struct PacedStation {
    inner: SimBackend,
    log: Arc<Mutex<WriteLog>>,
    t0: Option<Instant>,
    frames_read: u64,
}

impl PacedStation {
    fn new(log: Arc<Mutex<WriteLog>>) -> Self {
        PacedStation {
            inner: SimConfig::new()
                .sample_rate_hz(FS)
                .resonances(vec![(200.0, 2.5)])
                .noise_level(2e-4)
                .feedthrough(0.35)
                .shared_clock(true)
                .seed(0x6A_9F)
                .max_input_channels(1)
                .max_output_channels(1)
                .build(),
            log,
            t0: None,
            frames_read: 0,
        }
    }
}

impl Backend for PacedStation {
    fn caps(&self) -> Caps {
        Caps {
            abort_latency_bound: Some(Duration::from_millis(20)),
            output_buffer: Some(OutputBufferContract {
                min_lookahead_frames: LOOKAHEAD_FRAMES,
                underrun_policy: UnderrunPolicy::RampDownThenAbort,
            }),
            ..self.inner.caps()
        }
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
            let t0 = *self.t0.get_or_insert_with(Instant::now);
            self.frames_read += n as u64;
            let due = t0 + Duration::from_secs_f64(self.frames_read as f64 / FS);
            let now = Instant::now();
            if due > now {
                std::thread::sleep(due - now);
            }
        }
        Ok(r)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let accepted = self.inner.write_drive(drive)?;
        self.log
            .lock()
            .unwrap()
            .wire
            .extend_from_slice(&drive[..accepted]);
        Ok(accepted)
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
    t.channels.push(ctrl);
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    t.channels.push(drv);
    t
}

/// Position-identifying, nonzero samples, offset per buffer so each buffer's
/// span on the wire is recognizable.
fn marked(len: usize, offset: f64) -> Vec<f64> {
    (0..len).map(|i| offset + 1e-4 * (i as f64 + 1.0)).collect()
}

fn open(log: &Arc<Mutex<WriteLog>>) -> (PlantLoop, LoopConfig) {
    let mut cfg = LoopConfig::demo_default();
    cfg.block_frames = BLOCK;
    let backend = Box::new(PacedStation::new(Arc::clone(log)));
    let plant = PlantLoop::open(backend, StationClass::HertzforgeSim, &mut cfg, table())
        .expect("open must succeed");
    (plant, cfg)
}

#[test]
fn sim_has_no_feed() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    assert!(
        !plant.gap_feed(),
        "HERTZFORGE-SIM runs no gap feed by default"
    );
    assert_eq!(plant.gap_fill_frames(512), 0, "and asks for no fill");
    let lead = marked(plant.cold_leadin_frames(), 0.1);
    let seg = plant.run_segment(lead, marked(cfg.window_len(), 0.2));
    assert!(seg.faulted.is_none(), "{:?}", seg.faulted);
    plant.keep_fed(marked(4096, 0.3));
    assert!(
        plant.take_fed().is_none(),
        "keep_fed is a no-op with the feed off"
    );
}

#[test]
fn the_gap_is_played_and_the_wire_is_one_stream() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    plant.set_gap_feed(true);

    let a = marked(plant.cold_leadin_frames(), 0.1);
    let b = marked(cfg.window_len(), 0.2);
    let seg = plant.run_segment(a.clone(), b.clone());
    assert!(
        seg.faulted.is_none(),
        "segment 1 faulted: {:?}",
        seg.faulted
    );

    let c = marked((0.5 * FS) as usize, 0.3);
    plant.keep_fed(c.clone());
    // The caller's work between segments; the output keeps playing.
    std::thread::sleep(Duration::from_millis(150));
    let g = plant.take_fed().expect("a feed was playing");

    // --- the_gap_is_played ---
    let p = g.played.len();
    assert!(
        p >= (0.08 * FS) as usize,
        "150 ms of gap must play well over 80 ms of the feed, played {p} frames"
    );
    assert_eq!(
        p + g.remainder.len(),
        c.len(),
        "played and unplayed split the feed"
    );
    assert_eq!(g.played[..], c[..p], "played is the feed's head");
    assert_eq!(g.remainder[..], c[p..], "unplayed is its continuation");
    assert_eq!(g.zero_filled, 0, "the feed outlasted the gap");
    assert!(
        g.interleaved.len() >= (0.08 * FS) as usize,
        "inputs acquired during the gap come back: {}",
        g.interleaved.len()
    );

    // --- wire_is_one_stream: [lead-in][record][feed played][next record] ---
    let mut d = marked(cfg.window_len(), 0.4);
    let faded = crossfade_head(&mut d, &g.remainder, 1, 1.0, 32, &[f64::INFINITY]);
    assert_eq!(faded, 32);
    let seg = plant.run_segment(Vec::new(), d.clone());
    assert!(
        seg.faulted.is_none(),
        "segment 2 faulted: {:?}",
        seg.faulted
    );

    let expected: Vec<f32> = a
        .iter()
        .chain(&b)
        .chain(&c[..p])
        .chain(&d)
        .map(|&v| v as f32)
        .collect();
    let wire = log.lock().unwrap().wire.clone();
    assert!(
        wire.len() > a.len() + b.len() + p,
        "the next record reached the wire ({} written)",
        wire.len()
    );
    for (i, v) in wire.iter().enumerate() {
        assert_eq!(
            *v, expected[i],
            "wire sample {i} diverges from [lead-in][record][feed][record]: a dropped \
             queue, a gap or a misplaced split shows up exactly here"
        );
    }
}

#[test]
fn the_fill_follows_the_gap() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    plant.set_gap_feed(true);
    let hop = 512;
    let first = plant.gap_fill_frames(hop);
    assert_eq!(first % hop, 0, "whole hops");
    assert!(first as f64 >= GAP_FILL_MIN_S * FS, "at least the minimum");

    let lead = marked(plant.cold_leadin_frames(), 0.1);
    let seg = plant.run_segment(lead, marked(cfg.window_len(), 0.2));
    assert!(seg.faulted.is_none(), "{:?}", seg.faulted);
    plant.keep_fed(marked((2.0 * FS) as usize, 0.3));
    std::thread::sleep(Duration::from_millis(400));
    let g = plant.take_fed().expect("a feed was playing");
    let next = plant.gap_fill_frames(hop);
    assert!(
        next as f64 >= 2.0 * g.seconds * FS,
        "after a {:.3} s gap the fill must cover twice it: {next} frames",
        g.seconds
    );
    assert!(
        next as f64 <= GAP_FILL_MAX_S * FS + hop as f64,
        "and no more than the cap"
    );
}

#[test]
fn a_dry_feed_plays_silence_and_says_so() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    plant.set_gap_feed(true);
    let lead = marked(plant.cold_leadin_frames(), 0.1);
    let seg = plant.run_segment(lead, marked(cfg.window_len(), 0.2));
    assert!(seg.faulted.is_none(), "{:?}", seg.faulted);
    plant.keep_fed(marked(256, 0.3));
    std::thread::sleep(Duration::from_millis(150));
    let g = plant.take_fed().expect("a feed was playing");
    assert_eq!(g.played.len(), 256, "the whole feed played");
    assert!(g.remainder.is_empty());
    assert!(
        g.zero_filled > 0,
        "the rest of the gap is counted as silence"
    );
}

#[test]
fn suspend_and_drop_take_the_backend_back() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    plant.set_gap_feed(true);
    let lead = marked(plant.cold_leadin_frames(), 0.1);
    let seg = plant.run_segment(lead, marked(cfg.window_len(), 0.2));
    assert!(seg.faulted.is_none(), "{:?}", seg.faulted);
    plant.keep_fed(marked(4096, 0.3));
    std::thread::sleep(Duration::from_millis(50));
    plant.suspend();
    assert!(plant.take_fed().is_none(), "the suspend halted the feed");
    // Cold again, and the device answers: a fresh segment runs.
    let lead = marked(plant.cold_leadin_frames(), 0.5);
    assert!(!lead.is_empty(), "a suspended loop is cold");
    let seg = plant.run_segment(lead, marked(cfg.window_len(), 0.6));
    assert!(
        seg.faulted.is_none(),
        "after the suspend: {:?}",
        seg.faulted
    );
    plant.keep_fed(marked(4096, 0.7));
    drop(plant); // must not hang or leak the thread
}

#[test]
fn crossfade_is_continuous_and_held_to_the_peak() {
    let cont = vec![1.0; 64];
    let mut rec = vec![-1.0; 128];
    let m = crossfade_head(&mut rec, &cont, 1, 0.5, 64, &[2.0]);
    assert_eq!(m, 64);
    // Starts on the (scaled) continuation, ends on the record.
    assert!((rec[0] - 0.5).abs() < 0.05, "first faded sample {}", rec[0]);
    assert!(
        (rec[63] + 1.0).abs() < 0.05,
        "last faded sample {}",
        rec[63]
    );
    assert!(
        rec[64..].iter().all(|&v| v == -1.0),
        "past the fade, untouched"
    );
    // Each faded sample is held to its output's peak.
    let mut rec = vec![-1.0; 128];
    crossfade_head(&mut rec, &vec![1.0; 64], 1, 1.0, 64, &[0.9]);
    assert!(
        rec[..64].iter().all(|&v| v.abs() <= 0.9),
        "held to the peak"
    );
    // Two outputs interleaved, a short continuation bounds the fade.
    let mut rec2 = vec![0.0; 20];
    let m = crossfade_head(&mut rec2, &[1.0, 2.0, 1.0, 2.0], 2, 1.0, 8, &[]);
    assert_eq!(m, 2);
}

/// The peak limit the three tests below hold the output at, volts.
const PEAK_V: f64 = 1.0;

/// `len` samples at 0.9 of the peak limit, alternating in sign: under the limit as
/// synthesized, as a caller's own clip leaves them.
fn near_peak(len: usize) -> Vec<f64> {
    (0..len)
        .map(|i| 0.9 * PEAK_V * if i % 2 == 0 { 1.0 } else { -1.0 })
        .collect()
}

/// Wait until the station has taken `more` samples than it has now.
fn wait_for_wire(log: &Arc<Mutex<WriteLog>>, more: usize) {
    let len = || log.lock().unwrap().wire.len();
    let want = len() + more;
    let t0 = Instant::now();
    while len() < want {
        assert!(t0.elapsed() < Duration::from_secs(60), "the feed stopped");
        std::thread::sleep(Duration::from_millis(1));
    }
}

fn wire_peak(log: &Arc<Mutex<WriteLog>>) -> f64 {
    let log = log.lock().unwrap();
    log.wire.iter().fold(0.0, |m, v| f64::from(v.abs()).max(m))
}

/// A list of another length than the outputs is refused by name, and the bound that was
/// in force still holds what is sent.
/// Mutation: take such a list as no bound in `PlantLoop::set_peak_limits`.
#[test]
fn a_peak_limit_list_of_the_wrong_length_is_refused_and_the_bound_stays() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    plant.set_peak_limits(vec![PEAK_V]).unwrap();
    let e = plant.set_peak_limits(vec![PEAK_V; 2]).unwrap_err();
    assert_eq!(e, "2 peak limits were given for 1 outputs");
    let lead: Vec<f64> = near_peak(plant.cold_leadin_frames())
        .iter()
        .map(|v| 4.0 * v)
        .collect();
    plant.run_segment(lead, near_peak(cfg.window_len()));
    assert_eq!(wire_peak(&log), PEAK_V, "the bound in force is gone");
}

/// The level climbs over a segment and on through the feed after it; the drive was
/// synthesized at the level the climb started from.
/// Mutation: drop the `hold_at_peaks` call in `PlaybackStep::process`.
#[test]
fn a_climbing_level_takes_no_sample_over_the_peak_limit() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    plant.set_gap_feed(true);
    plant.set_peak_limits(vec![PEAK_V]).unwrap();
    let ramp = Arc::new(DriveRamp::new(40.0, 1.0));
    ramp.set(-12.0);
    ramp.ramp_to(0.0, 12.0 / (2.0 * cfg.segment_seconds()));
    plant.set_drive_ramp(Some((Arc::clone(&ramp), -12.0)));
    let lead = near_peak(plant.cold_leadin_frames());
    let seg = plant.run_segment(lead, near_peak(cfg.window_len()));
    plant.keep_fed(near_peak((4.0 * FS) as usize));
    assert!(seg.faulted.is_none(), "{:?}", seg.faulted);
    assert!(ramp.level_db() > -7.0, "the level climbed in the segment");
    wait_for_wire(&log, 1024);
    let g = plant.take_fed().expect("a feed was playing");
    assert_eq!(wire_peak(&log), PEAK_V, "held at the limit, never over it");
    assert_eq!(seg.drive_peak, PEAK_V, "the peak said is the peak sent");
    assert!(seg.peak_held > 0, "the segment's held samples are counted");
    assert!(g.peak_held > 0, "and the feed's");
}

/// A level step with no ramp, taken while the feed still plays drive synthesized at
/// the old level: the feed gets the whole step at once.
/// Mutation: drop the `hold_at_peaks` call in `PlaybackStep::process`.
#[test]
fn an_instant_level_step_during_the_feed_takes_no_sample_over_the_peak_limit() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    plant.set_gap_feed(true);
    plant.set_peak_limits(vec![PEAK_V]).unwrap();
    let ramp = Arc::new(DriveRamp::new(40.0, 1.0));
    ramp.set(-12.0);
    plant.set_drive_ramp(Some((Arc::clone(&ramp), -12.0)));
    let lead = near_peak(plant.cold_leadin_frames());
    let seg = plant.run_segment(lead, near_peak(cfg.window_len()));
    plant.keep_fed(near_peak((4.0 * FS) as usize));
    assert!(seg.faulted.is_none(), "{:?}", seg.faulted);
    assert_eq!(seg.peak_held, 0, "nothing to hold before the step");
    ramp.set(0.0);
    wait_for_wire(&log, 1024);
    let g = plant.take_fed().expect("a feed was playing");
    assert_eq!(wire_peak(&log), PEAK_V, "held at the limit, never over it");
    assert!(g.peak_held > 0, "and counted");
}

/// A cold start's lead-in goes to the device and the engine's queue, past the
/// playback step: it is held at the same limit, whatever it was synthesized at.
/// Mutation: drop the `hold_at_peaks` call on the lead-in in `run_segment_inner`.
#[test]
fn a_cold_starts_lead_in_takes_no_sample_over_the_peak_limit() {
    let log = Arc::new(Mutex::new(WriteLog::default()));
    let (mut plant, cfg) = open(&log);
    plant.set_peak_limits(vec![PEAK_V]).unwrap();
    let lead: Vec<f64> = near_peak(plant.cold_leadin_frames())
        .iter()
        .map(|v| 2.0 * v)
        .collect();
    assert!(!lead.is_empty(), "the start is cold");
    let seg = plant.run_segment(lead.clone(), near_peak(cfg.window_len()));
    assert!(seg.faulted.is_none(), "{:?}", seg.faulted);
    assert_eq!(wire_peak(&log), PEAK_V, "held at the limit, never over it");
    assert_eq!(seg.peak_held, lead.len(), "each of them counted");
}
