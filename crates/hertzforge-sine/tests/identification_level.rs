//! The identification and the first seconds after it, on a simulated station that holds the
//! drive as long as a USB bus-powered analyzer does (1.1 s at 16384 Hz):
//!
//! * its level comes from the test, and no sample of it passes the drive ceiling;
//! * every part of it starts and ends at rest, and a cancel ends it there;
//! * its length, and what the gain it measures is worth at sharp resonances;
//! * the tone starts at the drive the gain asks for, on the band's edge and where the line at
//!   the tone was not trusted;
//! * a first drive that was wrong is corrected before the bands are judged, and a response that
//!   stays out of them is still an abort.
//!
//! The runs are SIMULATED; nothing here is evidence about hardware.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
    OutputBufferContract, UnderrunPolicy,
};
use hertzforge_hal_sim::plant::{ModalPlant, Mode, ModeResponse, PlantModel};
use hertzforge_hal_sim::SimConfig;
use hertzforge_sine::service::config::{
    CaptureConfig, ColaConfig, ControlChannel, ControlSet, SineMode, SineTestConfig,
};
use hertzforge_sine::service::report::EventKind;
use hertzforge_sine::service::ServiceError;
use hertzforge_sine::{
    BidirSweepConfig, CompositeMode, CompressionPreset, DwellFor, DwellPlan, FeedforwardConfig,
    LadderConfig, NotchGovernorConfig, ProfileRow, RunState, RungFor, SineProfile, SineService,
    SweepDirection, SweepRate, SweepTarget,
};
use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

/// The rate a divided clock gives when 16384 Hz is asked for: no line of a power-of-two grid
/// falls on a round frequency.
const FS: f64 = 16_383.495;
/// What the station plays before the first frame a play writes, and the drive it asks a run to
/// keep written past that.
const LAG: usize = 18_023;
const RESERVE: usize = 410;
const BLOCK: usize = 256;
const SEED: u64 = 0x51E5_0009;

/// What the plant was given and what the input read, and what the test does to it.
#[derive(Default)]
struct Tap {
    starts: usize,
    pauses: usize,
    /// Frames the output needed while it ran and had not been given.
    unfed: usize,
    drive_pk: f64,
    response_pk: f64,
    /// The largest sample a stop cut off, and the largest first sample of a play.
    cut: f64,
    opened: f64,
    last: f64,
    frames: usize,
    /// The response's gain from here on; `None` is 1.
    gain: Option<f64>,
    /// A tone added to the response, (Hz, g pk).
    hum: Option<(f64, f64)>,
    /// Raise this flag once this many frames have played.
    cancel_at: Option<(usize, Arc<AtomicBool>)>,
}

/// The simulator behind an output that holds the drive: a play is heard [`LAG`] frames after
/// it is written, unless what was written before the start fills them, and as late after a
/// pause. It has one input and one output.
struct Held {
    inner: Box<dyn Backend>,
    queue: VecDeque<f32>,
    tap: Arc<Mutex<Tap>>,
}

impl Backend for Held {
    fn caps(&self) -> Caps {
        let mut c = self.inner.caps();
        c.output_buffer = Some(OutputBufferContract {
            min_lookahead_frames: LAG as u32,
            underrun_policy: UnderrunPolicy::RampDownThenAbort,
        });
        c
    }
    fn reserve_frames(&self) -> usize {
        RESERVE
    }
    fn pause(&mut self) -> Result<bool, HalError> {
        self.stop()?;
        self.tap.lock().unwrap().pauses += 1;
        Ok(true)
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
        if self.queue.len() < LAG {
            self.queue.resize(LAG, 0.0);
        }
        let mut t = self.tap.lock().unwrap();
        t.starts += 1;
        t.opened = t.opened.max(f64::from(self.queue[0].abs()));
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        let mut t = self.tap.lock().unwrap();
        t.cut = t.cut.max(t.last.abs());
        t.last = 0.0;
        self.queue.clear();
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let queued = out.len().min(self.queue.len());
        let mut due: Vec<f32> = self.queue.drain(..queued).collect();
        due.resize(out.len(), 0.0);
        {
            let mut t = self.tap.lock().unwrap();
            t.unfed += out.len() - queued;
            for v in due.iter().map(|v| f64::from(*v)) {
                t.drive_pk = t.drive_pk.max(v.abs());
                t.last = v;
            }
        }
        self.inner.write_drive(&due)?;
        let read = self.inner.read_input(out)?;
        if let InputRead::Frames(n) = read {
            let mut t = self.tap.lock().unwrap();
            let gain = t.gain.unwrap_or(1.0);
            for x in &mut out[..n] {
                *x = (f64::from(*x) * gain) as f32;
                if let Some((hz, pk)) = t.hum {
                    let at = t.frames as f64 / FS;
                    *x += (pk * (std::f64::consts::TAU * hz * at).sin()) as f32;
                }
                t.response_pk = t.response_pk.max(f64::from(x.abs()));
                t.frames += 1;
            }
            if let Some((at, flag)) = &t.cancel_at {
                if t.frames >= *at {
                    flag.store(true, Ordering::Release);
                }
            }
        }
        Ok(read)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let n = drive.len().min(self.output_space().unwrap_or(0));
        self.queue.extend(&drive[..n]);
        Ok(n)
    }
    fn output_space(&mut self) -> Option<usize> {
        Some((2 * LAG).saturating_sub(self.queue.len()))
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.queue.clear();
        self.inner.emergency_stop()
    }
}

fn table() -> ChannelTable {
    let mut t = ChannelTable::new();
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.units = Units::AccelG;
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    t.channels.push(ctrl);
    t.channels.push(drv);
    t
}

/// 0.0097 in pk-pk from 20 Hz, crossing to 1 g at 45 Hz and on to 2000 Hz.
fn displacement_then_1g() -> SineProfile {
    let mut p = SineProfile::new("displacement, then 1 g");
    p.push(ProfileRow::displacement(20.0, 0.0097));
    p.push(ProfileRow::accel(45.0, 1.0));
    p.push(ProfileRow::accel(2000.0, 1.0));
    p
}

fn flat(lo: f64, hi: f64, g: f64) -> SineProfile {
    let mut p = SineProfile::new("flat");
    p.push(ProfileRow::accel(lo, g));
    p.push(ProfileRow::accel(hi, g));
    p
}

fn sweep(band: (f64, f64)) -> SineMode {
    SineMode::Sweep(BidirSweepConfig {
        band,
        rate: SweepRate::LogOctPerMin(4.0),
        start_hz: band.0,
        initial_direction: SweepDirection::Up,
        target: SweepTarget::Sweeps(1),
    })
}

fn dwell(freq_hz: f64) -> SineMode {
    SineMode::Dwell(DwellPlan {
        freq_hz,
        for_: DwellFor::Seconds(600.0),
    })
}

fn cfg(profile: SineProfile, mode: SineMode, start_db: f64) -> SineTestConfig {
    SineTestConfig {
        profile,
        mode,
        control: ControlSet {
            channels: vec![ControlChannel {
                index: 1,
                weight: 1.0,
            }],
            mode: CompositeMode::WeightedAvg,
        },
        limit_profiles: Vec::new(),
        blend_w: 0.5,
        compression: CompressionPreset::Slow,
        tracking_bw: BandwidthMode::Proportional {
            pct: 10.0,
            max_hz: 250.0,
        },
        feedforward: FeedforwardConfig::default(),
        notch: NotchGovernorConfig::default(),
        ladder: LadderConfig {
            sysid_level_db: -20.0,
            start_db,
            table_db: vec![start_db],
            per_rung: RungFor::Seconds(600.0),
            full_for: RungFor::Seconds(600.0),
        },
        sysid_level_db: -20.0,
        coherence_floor: 0.5,
        drive_vpk_ceiling: 9.0,
        drive_vpk_abort: 9.9,
        fault_debounce_ticks: 0,
        kinematic_monitor: false,
        capture: CaptureConfig::default(),
        cola: ColaConfig::default(),
        shaker: None,
        moving_mass: Default::default(),
        review_hold: false,
        control_tick_frames: 164,
        fs_hz: None,
        metadata: Vec::new(),
        law_guards: None,
        control_tick_s: None,
        schedule: Default::default(),
    }
}

/// `gain` g/V well above a table's suspension resonance at 40 Hz, a quarter of it at 20 Hz.
fn shaker(gain: f64) -> ModalPlant {
    let mut p = ModalPlant::new(
        1,
        1,
        vec![Mode {
            response: ModeResponse::Acceleration,
            ..Mode::new(40.0, 0.9, vec![1.0], vec![gain])
        }],
    );
    p.feedthrough = 0.0;
    p
}

struct Bench {
    svc: SineService,
    tap: Arc<Mutex<Tap>>,
    sim: SimConfig,
}

impl Bench {
    fn new(cfg: SineTestConfig, plant: ModalPlant, noise: f64) -> Self {
        let sim = SimConfig::new()
            .sample_rate_hz(FS)
            .noise_level(noise)
            .shared_clock(true)
            .seed(SEED)
            .plant(PlantModel::Modal(plant));
        let tap = Arc::new(Mutex::new(Tap::default()));
        let station = Box::new(Held {
            inner: Box::new(sim.clone().build()),
            queue: VecDeque::new(),
            tap: Arc::clone(&tap),
        });
        let class = hertzforge_module_abi::StationClass::HertzforgeSim;
        let mut svc = SineService::new(cfg, table(), station, class, SEED, None)
            .unwrap()
            .with_block_frames(BLOCK);
        svc.keep_law_records(true);
        svc.assess_feasibility().unwrap();
        svc.arm().unwrap();
        Bench { svc, tap, sim }
    }

    /// The plant's own gain at `f`, g/V.
    fn gain(&self, f: f64) -> f64 {
        self.sim.plant.analytic_frf_at(&[f], FS).get(0, 0, 0).norm()
    }

    fn engage(&mut self) {
        assert!(self.svc.coherence_gate().unwrap(), "the gate passes");
        assert_eq!(self.svc.state(), RunState::Engaged);
    }

    /// Run for `s` seconds of test time or to the run's end.
    fn run_for(&mut self, s: f64) {
        let to = self.tap.lock().unwrap().frames + (s * FS) as usize;
        while self.tap.lock().unwrap().frames < to {
            if !matches!(self.svc.run_chunk(), Ok(true)) {
                break;
            }
        }
    }

    fn notes(&self) -> Vec<String> {
        self.svc
            .log()
            .events()
            .iter()
            .filter_map(|e| match &e.kind {
                EventKind::Note { text } => Some(text.clone()),
                _ => None,
            })
            .collect()
    }
}

// ---------------------------------------------------------------------------------------
// The level
// ---------------------------------------------------------------------------------------

/// Before, the burst peaked 20 dB under the 9 V ceiling whatever the test: 0.9 V, which is
/// 27 g peak on this article for a 1 g test.
#[test]
fn a_1g_test_under_a_9v_ceiling_is_identified_under_1g() {
    let mut b = Bench::new(
        cfg(displacement_then_1g(), sweep((20.0, 2000.0)), -12.0),
        shaker(30.0),
        1e-4,
    );
    b.svc.run_sysid(4096).unwrap();
    let t = b.tap.lock().unwrap();
    assert!(
        t.response_pk < 1.0,
        "the largest response of the identification was {} g",
        t.response_pk
    );
    assert!(t.drive_pk <= 9.0, "{} V", t.drive_pk);
    // It is not quiet by being absent: 20 dB under the test's 0.66 g rms, as peaks go in noise.
    assert!(t.response_pk > 0.15, "{} g", t.response_pk);
    drop(t);
    let said = b.notes();
    let last = said
        .iter()
        .rfind(|t| t.starts_with("identification: the control response was"))
        .expect("the level it was played at is logged");
    let at: f64 = last
        .split("correlated with the drive, ")
        .nth(1)
        .and_then(|t| t.split(" dB").next())
        .and_then(|t| t.parse().ok())
        .expect(last);
    assert!((at + 20.0).abs() <= 1.0, "{last}");
}

/// The article needs 100 times the drive the ceiling allows: the level is refused in words an
/// operator can act on, and the ceiling held at every sample on the way.
#[test]
fn a_ceiling_too_low_for_the_level_is_said_and_never_passed() {
    let mut c = cfg(flat(20.0, 2000.0, 1.0), sweep((20.0, 2000.0)), 0.0);
    c.drive_vpk_ceiling = 0.05;
    c.drive_vpk_abort = 0.1;
    let mut b = Bench::new(c, shaker(0.02), 1e-5);
    let e = b.svc.run_sysid(4096).unwrap_err();
    assert!(
        matches!(e, ServiceError::SysIdLevelUnreachable { .. }),
        "{e}"
    );
    let said = e.to_string();
    assert!(
        said.contains("drive ceiling") && said.contains("0.05 V"),
        "{said}"
    );
    let t = b.tap.lock().unwrap();
    assert!(
        t.drive_pk <= 0.05 && t.drive_pk > 0.045,
        "the ceiling was used and not passed: {} V",
        t.drive_pk
    );
}

/// The level asks for more than the ceiling by a little: the search stands on the ceiling, and
/// the burst's largest sample is under it too.
#[test]
fn the_burst_itself_is_held_under_the_ceiling() {
    let mut c = cfg(flat(100.0, 2000.0, 1.0), sweep((100.0, 2000.0)), 0.0);
    // -20 dB of 0.707 g rms on 1 g/V is 0.0707 V rms; the noise peaks near 4 times that.
    c.drive_vpk_ceiling = 0.32;
    c.drive_vpk_abort = 0.64;
    let mut b = Bench::new(c, shaker(1.0), 1e-5);
    let r = b.svc.run_sysid(4096);
    let t = b.tap.lock().unwrap();
    assert!(t.drive_pk <= 0.32, "{} V, {r:?}", t.drive_pk);
    assert!(t.drive_pk > 0.2, "{} V, {r:?}", t.drive_pk);
}

// ---------------------------------------------------------------------------------------
// How it is played
// ---------------------------------------------------------------------------------------

/// Each play rises from zero and has returned to it before the output is stopped, and there
/// is a pause for every start.
#[test]
fn every_part_of_the_identification_starts_and_ends_at_rest() {
    let mut b = Bench::new(
        cfg(flat(100.0, 2000.0, 1.0), sweep((100.0, 2000.0)), 0.0),
        shaker(30.0),
        1e-4,
    );
    b.svc.run_sysid(4096).unwrap();
    assert_eq!(b.svc.sysid_lag_frames(), LAG);
    let t = b.tap.lock().unwrap();
    assert!(
        t.starts >= 3,
        "level steps and the burst: {} starts",
        t.starts
    );
    assert_eq!(t.starts, t.pauses);
    assert_eq!((t.opened, t.cut), (0.0, 0.0));
    assert_eq!(t.unfed, 0, "the output ran without samples to play");
}

/// The flag stands in for Stop: it ends the identification inside a level step, within a few
/// blocks and the drive already queued, and nothing starts again.
#[test]
fn a_cancel_ends_the_level_steps() {
    let mut b = Bench::new(
        cfg(flat(20.0, 2000.0, 1.0), sweep((20.0, 2000.0)), 0.0),
        shaker(30.0),
        1e-4,
    );
    let at = (6.0 * FS) as usize;
    let flag = b.svc.sysid_cancel_flag();
    b.tap.lock().unwrap().cancel_at = Some((at, Arc::clone(&flag)));
    let e = b.svc.run_sysid(4096).unwrap_err().to_string();
    assert!(e.contains("CANCEL"), "{e}");
    let starts = b.tap.lock().unwrap().starts;
    assert_eq!(starts, 2, "cancelled in the second step");
    let played = b.tap.lock().unwrap().frames;
    assert!(
        played < at + 2 * LAG,
        "{} s went on after the cancel",
        (played - at) as f64 / FS
    );
    assert!(b.svc.run_sysid(4096).is_err());
}

// ---------------------------------------------------------------------------------------
// The length, and what the gain is worth
// ---------------------------------------------------------------------------------------

/// 30 s of burst from 20 Hz, where eight blocks sized for the lowest frequency took 128 s, and
/// the gain at a resonance's peak within 1 dB at every sharpness up to Q 50.
#[test]
fn half_a_minute_of_burst_reads_sharp_resonances_within_1_db() {
    let s = hertzforge_sine::service::sysid_burst_frames(20.0, FS) as f64 / FS;
    assert!((s - 30.0).abs() < 0.01, "{s} s");
    for (f_n, q) in [
        (25.0, 10.0),
        (25.0, 25.0),
        (25.0, 50.0),
        (200.0, 50.0),
        (1500.0, 50.0),
    ] {
        let plant = ModalPlant {
            feedthrough: 1.0,
            ..ModalPlant::new(1, 1, vec![Mode::new(f_n, q, vec![1.0], vec![1.0])])
        };
        let mut b = Bench::new(
            cfg(flat(20.0, 2000.0, 1.0), sweep((20.0, 2000.0)), 0.0),
            plant,
            5e-3,
        );
        b.svc.run_sysid(4096).unwrap();
        let frf = b.svc.frf().unwrap();
        let k = frf.freqs.iter().position(|&f| f >= f_n).unwrap();
        let worst = (k - 1..=k)
            .map(|k| 20.0 * (frf.h_mag[k] / b.gain(frf.freqs[k])).log10())
            .fold(0.0f64, |a, e| if e.abs() > a.abs() { e } else { a });
        eprintln!("{f_n} Hz, Q {q}: {worst:+.2} dB at the peak");
        assert!(worst.abs() < 1.0, "{f_n} Hz, Q {q}: {worst:+.2} dB");
        assert!(frf.trusted[k - 1] && frf.trusted[k]);
    }
}

// ---------------------------------------------------------------------------------------
// The first drive
// ---------------------------------------------------------------------------------------

/// The sweep starts on the profile's own first frequency, between two lines of the grid of
/// which one is under the profile. Before, that line had no target, so there was no prediction
/// at 20 Hz and the tone started at a fixed 0.05 V under full level: twice the drive.
#[test]
fn a_sweep_from_the_profiles_edge_starts_at_the_drive_its_gain_asks_for() {
    for (profile, start_db) in [
        (displacement_then_1g(), -12.0),
        (flat(20.0, 2000.0, 1.0), -6.0),
    ] {
        let target = profile.target_accel_g_pk(20.0).unwrap() * 10f64.powf(start_db / 20.0);
        let mut b = Bench::new(
            cfg(profile, sweep((20.0, 2000.0)), start_db),
            shaker(30.0),
            1e-4,
        );
        b.svc.run_sysid(4096).unwrap();
        b.engage();
        let want = target / b.gain(20.0);
        let first = b.svc.drive_scale();
        assert!(
            (first / want - 1.0).abs() < 0.1,
            "{first} V at 20 Hz for {want} V"
        );
        b.run_for(0.5);
        let records = b.svc.take_law_records();
        assert!(records.len() > 10, "{}", records.len());
        for r in &records {
            assert!(
                r.prediction_db.is_finite(),
                "tick {} at {} Hz has no prediction",
                r.tick,
                r.freq_hz
            );
        }
        assert!(
            !b.notes().iter().any(|t| t.contains("not trusted at")),
            "{:?}",
            b.notes()
        );
    }
}

/// A sweep that starts on the profile's last frequency has its prediction too.
#[test]
fn a_sweep_down_from_the_profiles_top_starts_at_the_drive_its_gain_asks_for() {
    let mut mode = sweep((20.0, 2000.0));
    if let SineMode::Sweep(s) = &mut mode {
        s.start_hz = 2000.0;
        s.initial_direction = SweepDirection::Down;
    }
    let mut b = Bench::new(cfg(flat(20.0, 2000.0, 1.0), mode, -6.0), shaker(30.0), 1e-4);
    b.svc.run_sysid(4096).unwrap();
    b.engage();
    let want = 10f64.powf(-6.0 / 20.0) / b.gain(2000.0);
    let first = b.svc.drive_scale();
    assert!((first / want - 1.0).abs() < 0.1, "{first} V for {want} V");
}

/// A dwell at 100 Hz with a hum at 100 Hz on the input: the lines at the tone read a low
/// coherence, and those beside them a good one.
#[test]
fn a_dwell_whose_own_line_is_untrusted_starts_from_the_nearest_trusted_one() {
    let mut b = Bench::new(
        cfg(flat(20.0, 2000.0, 1.0), dwell(100.0), 0.0),
        shaker(4.0),
        1e-4,
    );
    b.tap.lock().unwrap().hum = Some((100.0, 0.02));
    b.svc.run_sysid(4096).unwrap();
    let frf = b.svc.frf().unwrap();
    let k = frf.freqs.iter().position(|&f| f >= 100.0).unwrap();
    assert!(!frf.trusted[k] || !frf.trusted[k - 1]);
    b.engage();
    let want = 1.0 / b.gain(100.0);
    let first = b.svc.drive_scale();
    // The fixed figure is 0.05 V, this 0.25 V.
    assert!((first / want - 1.0).abs() < 0.1, "{first} V for {want} V");
    assert!(
        b.notes().iter().any(
            |t| t.contains("not trusted at the start frequency, 100.00 Hz")
                && t.contains("nearest frequency")
        ),
        "{:?}",
        b.notes()
    );
    // Only the first drive is taken from beside: the law is told there is no prediction here.
    b.run_for(0.2);
    let records = b.svc.take_law_records();
    assert!(records[1..].iter().all(|r| r.prediction_db.is_nan()));
}

// ---------------------------------------------------------------------------------------
// The settle window
// ---------------------------------------------------------------------------------------

/// The article answers louder or quieter than was identified, 6 dB either way, at both rates
/// the law may move at. The law waits one delay before its first correction and that is heard
/// one later, so the engage's window holds the delay twice: with none every run here aborts on
/// the response to the first drive, and with one the fast ones and the quieter slow one do.
#[test]
fn a_wrong_first_drive_is_corrected_before_the_bands_are_judged() {
    for compression in [CompressionPreset::Slow, CompressionPreset::Fast] {
        for gain in [2.0, 1.585, 0.631, 0.5] {
            let mut c = cfg(displacement_then_1g(), sweep((20.0, 2000.0)), -6.0);
            c.compression = compression;
            let mut b = Bench::new(c, shaker(30.0), 1e-4);
            b.svc.run_sysid(4096).unwrap();
            b.tap.lock().unwrap().gain = Some(gain);
            b.engage();
            b.run_for(12.0);
            assert_eq!(
                b.svc.state(),
                RunState::Engaged,
                "{compression:?}, gain {gain}: {:?}",
                b.svc.trip()
            );
        }
    }
}

/// An article that answers 50 dB under what was identified cannot be brought to its band: the
/// abort comes, once the window is over.
#[test]
fn a_response_that_stays_out_of_its_band_still_aborts() {
    let mut b = Bench::new(
        cfg(displacement_then_1g(), sweep((20.0, 2000.0)), -6.0),
        shaker(30.0),
        1e-4,
    );
    b.svc.run_sysid(4096).unwrap();
    b.tap.lock().unwrap().gain = Some(0.003);
    b.engage();
    let engaged = b.tap.lock().unwrap().frames;
    b.run_for(12.0);
    assert_eq!(b.svc.state(), RunState::Aborted);
    let after = (b.tap.lock().unwrap().frames - engaged) as f64 / FS;
    assert!(after < 8.0, "{after} s");
}
