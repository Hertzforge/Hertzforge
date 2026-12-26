//! A station that holds more drive than a control segment plays.
//!
//! What such a station is sent comes out segments later, so a segment's response is to a
//! drive from before the last change of level or of the law's drive. The station here is the
//! simulator behind an output queue of 30 720 frames, 3.3 segments, on the sample clock and
//! not on the wall clock: a run on it is the same run every time.
mod common;

use common::*;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
    OutputBufferContract, UnderrunPolicy,
};
use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_hal_sim::SimConfig;
use hertzforge_mimo_random::{
    check_times, BurstEnd, LimitSpec, MimoEvent, MimoEventKind, MimoRandomService, MimoState,
    MimoTripKind, ReferenceSpec,
};
use hertzforge_module_abi::StationClass;
use hertzforge_sdm::HermitianStack;
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

const FS_HZ: f64 = 12_800.0;
const BLOCK: usize = 256;
const LOOKAHEAD: usize = 10_240;

struct LongQueue {
    inner: Box<dyn Backend>,
    n_in: usize,
    n_out: usize,
    lookahead: usize,
    queue: VecDeque<f32>,
    wire: Arc<Mutex<Wire>>,
}

/// What came out of the station.
#[derive(Default)]
struct Wire {
    /// The rms of each block, all outputs together.
    rms: Vec<f64>,
    /// Frames the clock took with nothing queued.
    dry: usize,
    /// How much more the structure answers than it did, as a fraction.
    louder: f32,
    /// The rms of a block over which it answers twenty times as much, when it does.
    rattles_over: Option<f64>,
    /// What the station refuses its next read with.
    refusal: Option<&'static str>,
    /// What it refuses its next arm with.
    refuses_arm: Option<&'static str>,
    /// Holds the drive itself, and goes on playing silence in a pause unless this is what
    /// ends it there.
    holds: Option<Result<(), &'static str>>,
}

impl Backend for LongQueue {
    fn caps(&self) -> Caps {
        let mut c = self.inner.caps();
        c.output_buffer = Some(OutputBufferContract {
            min_lookahead_frames: self.lookahead as u32,
            underrun_policy: UnderrunPolicy::RampDownThenAbort,
        });
        c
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
        if let Some(why) = self.wire.lock().unwrap().refuses_arm.take() {
            return Err(HalError::Disconnected(why.into()));
        }
        self.inner.arm()
    }
    fn pause(&mut self) -> Result<bool, HalError> {
        self.stop()?;
        match self.wire.lock().unwrap().holds {
            None => Ok(false),
            Some(Ok(())) => Ok(true),
            Some(Err(why)) => Err(HalError::Disconnected(why.into())),
        }
    }
    fn reserve_frames(&self) -> usize {
        match self.wire.lock().unwrap().holds {
            None => self.lookahead,
            Some(_) => self.lookahead / 4,
        }
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.queue.clear();
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        if let Some(why) = self.wire.lock().unwrap().refusal {
            return Err(HalError::Io(why.into()));
        }
        let n = out.len() / self.n_in * self.n_out;
        let mut due: Vec<f32> = self.queue.drain(..n.min(self.queue.len())).collect();
        {
            let mut wire = self.wire.lock().unwrap();
            wire.dry += (n - due.len()) / self.n_out;
            let power: f64 = due.iter().map(|v| f64::from(*v).powi(2)).sum();
            wire.rms.push((power / n as f64).sqrt());
        }
        due.resize(n, 0.0);
        let louder = {
            let wire = self.wire.lock().unwrap();
            match wire.rattles_over {
                Some(most) if wire.rms.last().is_some_and(|r| *r > most) => 19.0,
                _ => wire.louder,
            }
        };
        due.iter_mut().for_each(|v| *v *= 1.0 + louder);
        assert_eq!(self.inner.write_drive(&due)?, n / self.n_out);
        self.inner.read_input(out)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let space = 3 * self.lookahead - self.queue.len() / self.n_out;
        let n = (drive.len() / self.n_out).min(space);
        self.queue.extend(&drive[..n * self.n_out]);
        Ok(n)
    }
    fn output_space(&mut self) -> Option<usize> {
        Some(3 * self.lookahead - self.queue.len() / self.n_out)
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.queue.clear();
        self.inner.emergency_stop()
    }
}

struct Test {
    lookahead: usize,
    /// Input 4 is a limit channel at what it reads at full level, and the other three are
    /// controlled.
    limited: bool,
    /// Limits of 15 and 20 dB, not 3 and 6.
    wide: bool,
}

const LONG: Test = Test {
    lookahead: LOOKAHEAD,
    limited: false,
    wide: false,
};

/// The 4 by 4 test: segments of 9216 frames.
fn service(tag: &str, test: Test) -> (MimoRandomService, Arc<Mutex<Wire>>) {
    let grid = Grid {
        fs_hz: FS_HZ,
        nfft: 2048,
        band_hz: (160.0, 1600.0),
    };
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, mut channels) = physical_config(&p, &grid, 0.5);
    if test.limited {
        let full = &cfg.reference.sdm;
        let mut three = HermitianStack::zeros(full.lines(), 3);
        let mut ceiling = vec![1.0e9; full.lines()];
        let (lo, hi) = grid.band();
        for (line, c) in ceiling.iter_mut().enumerate().take(hi).skip(lo) {
            *c = full.get(line, 3, 3).re;
            for (i, j) in [(0, 0), (0, 1), (0, 2), (1, 1), (1, 2), (2, 2)] {
                three.set(line, i, j, full.get(line, i, j));
            }
        }
        cfg.controls = vec![1, 2, 3];
        cfg.reference = reference(three, &grid);
        cfg.limits = vec![LimitSpec {
            channel_index: 4,
            ceiling_psd: ceiling,
            abort_margin_db: 10.0,
        }];
        channels = table(4, 4, &[1, 2, 3]);
    }
    if test.wide {
        cfg.reference = ReferenceSpec {
            tolerances: tolerances(&cfg.reference.sdm, &grid, 15.0, 20.0),
            sdm: cfg.reference.sdm.clone(),
            band: grid.band(),
            df_hz: grid.df(),
        };
    }
    cfg.estimation.frames_per_loop = 8;
    cfg.estimation.overlap = 0.5;
    cfg.estimation.memory_loops = 4.0;
    cfg.identification.noise_frames = 8;
    cfg.identification.frames = 64;
    cfg.shutdown_ramp_s = 0.5;
    let sim = SimConfig::new()
        .sample_rate_hz(FS_HZ)
        .plant(p.model.clone())
        .noise_level(1e-4)
        .shared_clock(true)
        .seed(0x51_4D_00)
        .output_buffer_frames(1 << 16)
        .build();
    let wire = Arc::new(Mutex::new(Wire::default()));
    let station = LongQueue {
        inner: Box::new(sim),
        n_in: 4,
        n_out: 4,
        lookahead: test.lookahead,
        queue: VecDeque::new(),
        wire: wire.clone(),
    };
    let mut loop_cfg = grid.loop_config();
    loop_cfg.block_frames = BLOCK;
    let svc = MimoRandomService::new(
        cfg,
        channels,
        loop_cfg,
        Box::new(station),
        StationClass::HertzforgeSim,
        data_root(tag),
    )
    .expect("the service builds");
    (svc, wire)
}

/// A stop or an abort that somebody asked for reaches the run as the station's refusal. The
/// log says what was asked for; only another refusal is a fault, and a trip.
///
/// RED-MUTATION: take the refusal of the run's own signal for a fault.
#[test]
fn a_requested_end_that_the_station_took_is_no_trip() {
    let device = "device gone";
    for (refusal, abort) in [
        (hertzforge_hal::RUN_STOP_SIGNAL_REFUSAL, Some(false)),
        (hertzforge_hal::RUN_ABORT_SIGNAL_REFUSAL, Some(true)),
        (device, None),
    ] {
        for engaged in [false, true] {
            let (mut svc, wire) = service(&format!("asked-{abort:?}-{engaged}"), LONG);
            if engaged {
                svc.run_auto(0).unwrap();
                assert!(svc.loop_tick().unwrap());
            } else {
                svc.start().unwrap();
            }
            wire.lock().unwrap().refusal = Some(refusal);
            if engaged {
                assert!(!svc.loop_tick().unwrap());
            } else {
                svc.noise_floor_step().ok();
            }
            assert_eq!(svc.state(), MimoState::Aborted);
            let events = svc.log().events();
            let ends: Vec<bool> = events
                .iter()
                .filter_map(|e| match e.kind {
                    MimoEventKind::RequestedEnd { abort } => Some(abort),
                    _ => None,
                })
                .collect();
            assert_eq!(ends, Vec::from_iter(abort), "{refusal}");
            let tripped = |e: &MimoEvent| matches!(e.kind, MimoEventKind::Trip { .. });
            assert_eq!(events.iter().any(tripped), abort.is_none(), "{refusal}");
            assert_eq!(svc.trip().is_some(), abort.is_none(), "{refusal}");
        }
    }
}

/// The stream of an input lost before a stored model's check burst or in the pause after an
/// identification ends the run by name. Nothing is recorded from the burst, and no loop is
/// judged on a response read at the delay of an earlier start.
///
/// RED-MUTATION: go on when a cold start is refused, or drop what a pause answers.
#[test]
fn a_stream_lost_between_two_plays_ends_the_run_by_name() {
    const LOST: &str = "the stream of input 1 was closed";
    let named = |svc: &MimoRandomService, when: &str| {
        assert_eq!(svc.state(), MimoState::Aborted, "{when}");
        let trip = svc.trip().unwrap_or_else(|| panic!("{when}: no trip"));
        let MimoTripKind::Plant { message } = &trip.kind else {
            panic!("{when}: {trip:?}");
        };
        assert!(message.contains(LOST), "{when}: {message}");
    };

    let grid = Grid {
        fs_hz: FS_HZ,
        nfft: 2048,
        band_hz: (160.0, 1600.0),
    };
    let model = exact_frf(&StandardPlant::Modal4x4.build(), &grid);
    let (mut svc, wire) = service("lost-burst", LONG);
    svc.start().unwrap();
    svc.run_noise_floor().unwrap();
    svc.begin_check_burst(&model, &[0.05; 4]).unwrap();
    wire.lock().unwrap().refuses_arm = Some(LOST);
    while svc.check_burst_running() {
        let end = svc.check_burst_step().unwrap();
        assert!(!matches!(end, Some(BurstEnd::Recorded(_))), "a record");
    }
    named(&svc, "check burst");

    for holds in [Ok(()), Err(LOST)] {
        let (mut svc, wire) = service(&format!("lost-pause-{}", holds.is_ok()), LONG);
        wire.lock().unwrap().holds = Some(Ok(()));
        svc.start().unwrap();
        svc.run_noise_floor().unwrap();
        wire.lock().unwrap().holds = Some(holds);
        svc.run_auto(0).unwrap();
        assert_eq!(svc.state(), MimoState::Engaged, "{:?}", svc.trip());
        let went_on = svc.loop_tick().unwrap_or(false);
        assert_eq!(went_on, holds.is_ok(), "{:?} {:?}", svc.state(), svc.trip());
        if holds.is_err() {
            named(&svc, "pause");
        }
    }
}

/// Every loop judged on the way up and at full level is near its level, as on a station with
/// a short queue, and the law acts once for each of its drives that has been heard.
///
/// RED-MUTATION: take `held_frames` as 0, or drop the wait after a level or after a drive.
#[test]
fn a_loop_holds_its_controls_through_a_queue_longer_than_its_segments() {
    for (lookahead, behind) in [(512, 0), (LOOKAHEAD, 4)] {
        let (mut svc, wire) = service(&format!("held-{lookahead}"), Test { lookahead, ..LONG });
        svc.run_auto(0).unwrap();
        assert_eq!(
            svc.state(),
            MimoState::Engaged,
            "{lookahead}: {:?}",
            svc.trip()
        );
        let said = svc.log().events().iter().any(|e| match &e.kind {
            MimoEventKind::Note { text } => text.contains("judged 4 loops after"),
            _ => false,
        });
        assert_eq!(said, behind > 0, "{lookahead}");
        let (mut levels, mut acted, mut worst) = (Vec::new(), Vec::new(), 0.0f64);
        for tick in 0..60 {
            let calls = svc.law_stats().calls;
            assert!(svc.loop_tick().unwrap(), "{lookahead}: {:?}", svc.trip());
            if svc.law_stats().calls > calls {
                acted.push(tick);
            }
            let Some(judged) = svc.judged() else {
                continue;
            };
            if levels.last() != Some(&judged.level_db) {
                levels.push(judged.level_db);
            }
            worst = judged.error_db.iter().copied().fold(worst, f64::max);
        }
        println!(
            "{lookahead}: {worst} {levels:?} {acted:?} {:?}",
            svc.error_db()
        );
        assert_eq!(levels, [-6.0, -3.0, 0.0], "{lookahead}");
        assert_eq!(svc.state(), MimoState::FullLevel);
        assert!(worst < 2.0, "{lookahead}: {worst}");
        let least = acted.windows(2).map(|w| w[1] - w[0]).min().unwrap();
        assert_eq!(least, behind + 1, "{lookahead}: {acted:?}");
        assert_eq!(wire.lock().unwrap().dry, 0);
    }
}

/// A controlled stop is played to the end of its ramp, 40 dB down, before the station is
/// stopped.
#[test]
fn a_stop_is_played_to_the_end_of_its_ramp() {
    let (mut svc, wire) = service("stop", LONG);
    svc.run_auto(40).unwrap();
    assert_eq!(svc.state(), MimoState::FullLevel, "{:?}", svc.trip());
    let full = wire.lock().unwrap().rms.iter().rev().take(20).sum::<f64>() / 20.0;
    svc.request_stop().unwrap();
    let ticks = (0..40).take_while(|_| svc.loop_tick().unwrap()).count();
    assert_eq!(svc.state(), MimoState::Stopped, "{:?}", svc.trip());
    assert!(ticks < 10, "{ticks} segments");
    let last = *wire.lock().unwrap().rms.last().unwrap();
    let down = 20.0 * (last / full).log10();
    assert!((-46.0..-34.0).contains(&down), "{down} dB");
}

/// A limit channel is held to the level its response is to. A drop of 20 dB is no trip while
/// what was played before it is still arriving.
#[test]
fn a_limit_is_judged_at_the_level_that_is_being_heard() {
    let (mut svc, wire) = service(
        "limit",
        Test {
            limited: true,
            ..LONG
        },
    );
    svc.run_auto(40).unwrap();
    assert_eq!(svc.state(), MimoState::FullLevel, "{:?}", svc.trip());
    svc.set_level(-20.0, false);
    for _ in 0..12 {
        assert!(svc.loop_tick().unwrap(), "{:?}", svc.trip());
    }
    assert_eq!(svc.judged().unwrap().level_db, -20.0);
    // Back up, and over the ceiling of the level that is being left while it is still heard.
    svc.set_level(0.0, false);
    for _ in 0..12 {
        assert!(svc.loop_tick().unwrap(), "{:?}", svc.trip());
    }
    svc.set_level(-20.0, false);
    wire.lock().unwrap().louder = 9.0;
    assert!(!svc.loop_tick().unwrap());
    let kind = &svc.trip().unwrap().kind;
    assert!(
        matches!(
            kind,
            MimoTripKind::Limit {
                channel_index: 4,
                ..
            }
        ),
        "{kind:?}"
    );
}

/// A structure that starts to answer 5 dB more at full level: the law brings it back a drive
/// at a time, and an error that stands while a drive is on its way is not taken for one the
/// law makes worse.
#[test]
fn a_correction_on_its_way_is_not_divergence() {
    let (mut svc, wire) = service(
        "louder",
        Test {
            // Fourteen segments behind, where five loops in a row that are no better are
            // divergence.
            lookahead: 4 * LOOKAHEAD,
            wide: true,
            ..LONG
        },
    );
    svc.run_auto(100).unwrap();
    assert_eq!(svc.state(), MimoState::FullLevel, "{:?}", svc.trip());
    assert!(
        svc.error_db().iter().all(|e| *e < 1.5),
        "{:?}",
        svc.error_db()
    );
    wire.lock().unwrap().louder = 10f32.powf(5.0 / 20.0) - 1.0;
    let mut most = 0.0f64;
    for _ in 0..120 {
        assert!(svc.loop_tick().unwrap(), "{:?} after {most} dB", svc.trip());
        most = most.max(svc.error_db()[0]);
    }
    assert!(most > 4.0, "{most}");
    assert!(
        svc.error_db().iter().all(|e| *e < 1.5),
        "{:?}",
        svc.error_db()
    );
}

/// The check burst of a stored model waits as well: each step is heard before the next one is
/// played, the record is all of the burst's own level, and a start at level compares loops that
/// have been heard.
///
/// RED-MUTATION: play no segment before one is taken for a step's response.
#[test]
fn a_check_burst_is_judged_on_what_was_heard() {
    let grid = Grid {
        fs_hz: FS_HZ,
        nfft: 2048,
        band_hz: (160.0, 1600.0),
    };
    let mut model = exact_frf(&StandardPlant::Modal4x4.build(), &grid);
    let (lo, hi) = grid.band();
    for line in (0..grid.lines()).filter(|l| !(lo..hi).contains(l)) {
        for (i, j) in (0..4).flat_map(|i| (0..4).map(move |j| (i, j))) {
            model.set(line, i, j, Default::default());
        }
    }
    let end = |svc: &mut MimoRandomService| loop {
        if let Some(end) = svc.check_burst_step().unwrap() {
            break end;
        }
        assert!(svc.check_burst_running(), "{:?}", svc.trip());
    };
    let armed = |tag: &str, lookahead: usize| {
        let (mut svc, wire) = service(tag, Test { lookahead, ..LONG });
        svc.start().unwrap();
        svc.run_noise_floor().unwrap();
        (svc, wire)
    };
    // The drives' own burst on a station: how far its response is from the model, as a
    // fraction, its level and the most that was played.
    let burst = |tag: &str, lookahead: usize| {
        let (mut svc, wire) = armed(tag, lookahead);
        svc.begin_check_burst(&model, &[0.05; 4]).unwrap();
        let BurstEnd::Recorded(b) = end(&mut svc) else {
            panic!("the burst was ended early");
        };
        // As long as it is said to be, with what this station holds.
        let said = check_times(svc.config(), svc.loop_config(), svc.held_frames());
        assert!(
            (said.burst_s - b.seconds).abs() < 1e-6,
            "{said:?} {}",
            b.seconds
        );
        let (mut off, mut all) = (0.0, 0.0);
        for (a, m) in b.frf.data().iter().zip(model.data()) {
            off += (a.norm() - m.norm()).powi(2);
            all += m.norm_sqr();
        }
        let most = wire.lock().unwrap().rms.iter().copied().fold(0.0, f64::max);
        println!(
            "{lookahead}: {} {} {}",
            (off / all).sqrt(),
            b.level_db,
            b.lag_frames
        );
        (svc, b, (off / all).sqrt(), most)
    };

    let (_, short, short_off, _) = burst("burst-short", 512);
    let (mut svc, b, off, played) = burst("burst", LOOKAHEAD);
    assert!(b.lag_frames >= 3 * LOOKAHEAD, "{} frames", b.lag_frames);
    assert!((off - short_off).abs() < 0.01, "{off}, not {short_off}");
    let apart = b.level_db - short.level_db;
    assert!(apart.abs() < 0.1, "{apart} dB");
    svc.adopt_model(model.clone(), None, &b).unwrap();
    svc.start_at_level().unwrap();
    svc.proceed().unwrap();
    svc.proceed().unwrap();
    for _ in 0..60 {
        assert!(svc.loop_tick().unwrap(), "{:?}", svc.trip());
    }
    assert_eq!(svc.state(), MimoState::FullLevel);
    let checks = svc.start_checks();
    assert!(checks.len() == 2 && svc.starts_at_level(), "{checks:?}");

    // A structure that answers twenty times what the model says, from the start or once the
    // second step comes out: the burst ends at that step, and the next one never comes out.
    for (over, at) in [(0.0, -20.0), (0.2 * played, -10.0)] {
        let (mut svc, wire) = armed(&format!("burst-over{at}"), LOOKAHEAD);
        wire.lock().unwrap().rattles_over = Some(over);
        svc.begin_check_burst(&model, &[0.05; 4]).unwrap();
        let BurstEnd::OverPrediction { step_db, .. } = end(&mut svc) else {
            panic!("the burst went on");
        };
        let most = wire.lock().unwrap().rms.iter().copied().fold(0.0, f64::max);
        assert_eq!(step_db, at, "{most} of {played}");
        assert!(most < 0.5 * played, "{most} of {played}");
    }
}
