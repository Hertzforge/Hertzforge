//! Sweeps that all run one way, and a run whose length the level schedule
//! alone sets.
//!
//! Between two one-way sweeps the drive ramps to zero, the tone goes back to
//! where the sweep starts with nothing driven, and the drive ramps up again.
//! The output samples themselves are read here, so a step, or a tone moved
//! while it drives, cannot hide behind the numbers the controller reports.

use hertzforge_dsp::sine::AmplitudeServo;
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_engine::ProcessStep;
use hertzforge_sine::service::engine::{
    ColaState, Command, LimitChannelSpec, SchedulerBuild, SineProcessStep, StepBuild, StepHandles,
};
use hertzforge_sine::{
    BidirSweep, BidirSweepConfig, BlendConfig, BlendLaw, ColaWaveform, CompositeMode, DriveGuard,
    DwellFor, DwellPlan, DwellRun, LadderConfig, LadderPlan, NotchGovernor, NotchGovernorConfig,
    ProfileRow, RunMode, RungFor, SineProfile, SweepDirection, SweepPath, SweepRate, SweepTarget,
};

const FS_HZ: f64 = 8_192.0;
const TICK_FRAMES: usize = 16;
const TICK_S: f64 = TICK_FRAMES as f64 / FS_HZ;
const SETTLE_TICKS: u32 = 400;
const BAND: (f64, f64) = (100.0, 400.0);
/// Two octaves at 60 octaves a minute: 2 s a sweep.
const SWEEP_S: f64 = 2.0;

struct Run {
    step: SineProcessStep,
    handles: StepHandles,
    prev: Vec<f32>,
    out: Vec<f32>,
    /// Response over drive.
    gain: f32,
}

/// One control tick, as seen from outside.
#[derive(Debug, Clone, Copy)]
struct Seen {
    freq_hz: f64,
    sweeps: u32,
    level_db: f64,
    returning: bool,
    elapsed_s: f64,
    /// The largest output sample of the tick.
    peak: f32,
    /// Its last one: what the output holds when the tone is moved.
    last: f32,
}

fn flat(g: f64) -> SineProfile {
    let mut p = SineProfile::new("flat");
    p.push(ProfileRow::accel(50.0, g));
    p.push(ProfileRow::accel(500.0, g));
    p.global_abort_db = (3.0, 3.0);
    p
}

fn run(
    scheduler: SchedulerBuild,
    start_hz: f64,
    levels: &[(f64, RungFor)],
    mode: RunMode,
    limit_g: Option<f64>,
) -> Run {
    let table: Vec<f64> = levels.iter().map(|l| l.0).collect();
    let (mut step, handles) = SineProcessStep::new(StepBuild {
        fs_hz: FS_HZ,
        control_tick_frames: TICK_FRAMES,
        out_channels: 1,
        profile: flat(1.0),
        n_input_channels: 1,
        control_slots: vec![0],
        control_weights: vec![1.0],
        composite_mode: CompositeMode::WeightedAvg,
        tracking_bw: BandwidthMode::FixedHz(20.0),
        servo: AmplitudeServo::new(1.0, 20.0).with_gains(0.3, 2.0),
        blend: BlendLaw::new(BlendConfig {
            w: 0.0,
            max_step_db_per_tick: 1.0,
        })
        .unwrap(),
        feedforward: None,
        notch: limit_g.map(|_| NotchGovernor::new(NotchGovernorConfig::default(), 1).unwrap()),
        limit_channels: limit_g
            .map(|g| LimitChannelSpec {
                input_slot: 0,
                channel_index: 1,
                profile: flat(g),
                sysid_h: Some((vec![50.0, 500.0], vec![1.0, 1.0])),
            })
            .into_iter()
            .collect(),
        scheduler,
        ladder: LadderPlan::new(LadderConfig {
            sysid_level_db: -20.0,
            start_db: table[0],
            table_db: table.clone(),
            per_rung: RungFor::Sweeps(1),
            full_for: RungFor::Sweeps(1),
        })
        .unwrap()
        .with_holds(levels.iter().map(|l| l.1).collect())
        .unwrap(),
        cola: ColaState {
            enabled: false,
            amp: 0.0,
            waveform: ColaWaveform::Sine,
        },
        drive_guard: DriveGuard::new(5.0, 9.0).unwrap(),
        kinematic_monitor: false,
        max_velocity_ips: None,
        max_displacement_in_pp: None,
        fault_debounce_ticks: 5,
        fault_fraction: 1e-2,
        settle_ticks: SETTLE_TICKS,
        scalar_abort_debounce: 3,
        start_f_hz: start_hz,
        start_level_scale: 10f64.powf(table[0] / 20.0),
        run_mode: mode,
        tracking_lag_frames: TICK_FRAMES,
        ring_blocks: 8,
        block_frames: 64,
    });
    step.end_with_levels();
    Run {
        step,
        handles,
        prev: vec![0.0; TICK_FRAMES],
        out: Vec::new(),
        gain: 1.0,
    }
}

fn sweep(path: SweepPath, levels: &[(f64, RungFor)], mode: RunMode) -> Run {
    sweep_limited(path, levels, mode, None)
}

fn sweep_limited(
    path: SweepPath,
    levels: &[(f64, RungFor)],
    mode: RunMode,
    limit_g: Option<f64>,
) -> Run {
    let sweep = BidirSweep::new(BidirSweepConfig {
        band: BAND,
        rate: SweepRate::LogOctPerMin(60.0),
        start_hz: if path == SweepPath::EveryDown {
            BAND.1
        } else {
            BAND.0
        },
        initial_direction: SweepDirection::Up,
        target: SweepTarget::Sweeps(u32::MAX),
    })
    .unwrap()
    .with_path(path);
    let start = sweep.freq_hz();
    run(SchedulerBuild::Sweep(sweep), start, levels, mode, limit_g)
}

impl Run {
    /// Run until the schedule is done, the run trips, or `most_s` has passed.
    fn go(&mut self, most_s: f64) -> Vec<Seen> {
        self.go_until(most_s, |_| false)
    }

    fn go_until(&mut self, most_s: f64, stop: impl Fn(&Seen) -> bool) -> Vec<Seen> {
        let mut seen = Vec::new();
        let mut drive = Vec::new();
        for _ in 0..(most_s / TICK_S) as usize {
            let input: Vec<f32> = self.prev.iter().map(|d| d * self.gain).collect();
            self.step.process(&input, TICK_FRAMES, &mut drive);
            self.out.extend_from_slice(&drive);
            self.prev.clone_from(&drive);
            let s = self.handles.status.read();
            let now = Seen {
                freq_hz: s.freq_hz,
                sweeps: s.sweeps_done,
                level_db: s.level_db,
                returning: s.returning,
                elapsed_s: s.elapsed_test_s,
                peak: drive.iter().fold(0.0, |m, x| m.max(x.abs())),
                last: drive.last().copied().unwrap_or(0.0),
            };
            seen.push(now);
            if self.step.scheduler_done() || self.handles.abort.is_tripped() || stop(&now) {
                break;
            }
        }
        seen
    }

    fn assert_no_trip(&self) {
        assert!(
            !self.handles.abort.is_tripped(),
            "the run tripped: {:?}",
            self.handles.abort.take_record()
        );
    }
}

const ONE: RungFor = RungFor::Sweeps(1);
const TWO: RungFor = RungFor::Sweeps(2);

#[test]
fn every_sweep_up_goes_back_with_nothing_driven_and_counts_only_the_sweeps() {
    let mut r = sweep(
        SweepPath::EveryUp,
        &[(-6.0, ONE), (0.0, TWO)],
        RunMode::Auto,
    );
    let seen = r.go(60.0);
    r.assert_no_trip();
    assert!(r.step.scheduler_done(), "the schedule ended the run");
    let last = seen.last().unwrap();
    assert_eq!(last.sweeps, 3);
    assert!(
        (last.elapsed_s - 3.0 * SWEEP_S).abs() < 2.0 * TICK_S,
        "the returns are not test time: {} s",
        last.elapsed_s
    );

    // The tone goes back twice, each time with the output at zero.
    let mut moves = 0;
    for w in seen.windows(2) {
        if w[1].freq_hz < w[0].freq_hz - 1.0 {
            moves += 1;
            assert!(w[0].returning && w[1].returning);
            assert_eq!(w[1].last, 0.0, "the tone moved while it drove: {:?}", w[1]);
            assert!((w[0].freq_hz - BAND.1).abs() < 1e-6);
            assert!((w[1].freq_hz - BAND.0).abs() < 1e-6);
        }
    }
    assert_eq!(moves, 2);

    // No sample of the output steps by more than the tone itself moves in one.
    let steepest = std::f64::consts::TAU * BAND.1 / FS_HZ;
    for (i, w) in r.out.windows(2).enumerate() {
        let step = f64::from((w[1] - w[0]).abs());
        assert!(step < 1.2 * steepest, "a step of {step} V at frame {i}");
    }

    // Each sweep is at its level once the drive is back, from its first tick.
    for level in [-6.0, 0.0] {
        let want = 10f64.powf(level / 20.0);
        for s in seen.iter().filter(|s| !s.returning && s.level_db == level) {
            assert!(
                f64::from(s.peak) < 1.06 * want,
                "{} V at {} Hz, {level} dB",
                s.peak,
                s.freq_hz
            );
        }
    }
}

#[test]
fn every_sweep_down_starts_each_one_at_the_top() {
    let mut r = sweep(SweepPath::EveryDown, &[(0.0, TWO)], RunMode::Auto);
    let seen = r.go(60.0);
    r.assert_no_trip();
    assert_eq!(seen.last().unwrap().sweeps, 2);
    assert!((seen[0].freq_hz - BAND.1).abs() < 1.0);
    let up: Vec<_> = seen
        .windows(2)
        .filter(|w| w[1].freq_hz > w[0].freq_hz)
        .collect();
    assert_eq!(up.len(), 1, "one return, and no sweep up");
    assert!((up[0][1].freq_hz - BAND.1).abs() < 1e-6);
}

#[test]
fn up_and_down_by_turns_never_stops_driving_and_each_level_runs_its_own_count() {
    let levels = [(-6.0, TWO), (0.0, RungFor::Sweeps(3))];
    let mut r = sweep(SweepPath::UpDown, &levels, RunMode::Auto);
    let seen = r.go(60.0);
    r.assert_no_trip();
    assert_eq!(seen.last().unwrap().sweeps, 5);
    assert!(seen.iter().all(|s| !s.returning));
    let at_low = seen.iter().filter(|s| s.level_db == -6.0).count() as f64 * TICK_S;
    assert!((at_low - 2.0 * SWEEP_S).abs() < 0.01, "{at_low} s at -6 dB");
}

#[test]
fn a_manual_run_goes_on_past_the_schedule_until_it_is_stopped() {
    let mut r = sweep(SweepPath::EveryUp, &[(0.0, ONE)], RunMode::Manual);
    let seen = r.go(20.0);
    r.assert_no_trip();
    assert!(!r.step.scheduler_done());
    assert!(seen.last().unwrap().sweeps >= 4, "{:?}", seen.last());
}

#[test]
fn a_dwell_runs_each_level_for_its_own_seconds_and_ends_with_the_last() {
    let dwell = DwellRun::new(DwellPlan {
        freq_hz: 200.0,
        for_: DwellFor::Seconds(1e9),
    })
    .unwrap();
    let levels = [(-6.0, RungFor::Seconds(1.0)), (0.0, RungFor::Seconds(2.5))];
    let mut r = run(
        SchedulerBuild::Dwell(dwell),
        200.0,
        &levels,
        RunMode::Auto,
        None,
    );
    let seen = r.go(60.0);
    r.assert_no_trip();
    assert!(r.step.scheduler_done());
    assert!((seen.len() as f64 * TICK_S - 3.5).abs() < 0.01);
}

#[test]
fn a_go_to_during_a_return_moves_the_tone_only_with_nothing_driven() {
    let mut r = sweep(SweepPath::EveryUp, &[(0.0, TWO)], RunMode::Auto);
    // Into the ramp back up, where the tone is at the start and drives.
    r.go_until(20.0, |s| {
        s.returning && s.freq_hz < 101.0 && s.peak > 0.1 && s.peak < 0.5
    });
    r.handles.mailbox.post(Command::GoTo(250.0));
    let seen = r.go_until(20.0, |s| !s.returning);
    r.assert_no_trip();
    assert!((seen.last().unwrap().freq_hz - 250.0).abs() < 1.0);
    let steepest = std::f64::consts::TAU * BAND.1 / FS_HZ;
    assert!(r
        .out
        .windows(2)
        .all(|w| f64::from((w[1] - w[0]).abs()) < 1.2 * steepest));
    // The ramp went down again before the next tone: a whole tick of silence.
    assert!(seen.iter().any(|s| s.peak == 0.0));
}

#[test]
fn a_stop_during_a_return_ends_at_zero() {
    let mut r = sweep(SweepPath::EveryUp, &[(0.0, TWO)], RunMode::Auto);
    r.go_until(20.0, |s| s.returning && s.freq_hz < 101.0 && s.peak > 0.1);
    r.handles.mailbox.post(Command::Stop);
    let seen = r.go(2.0);
    assert!(r.step.drive_is_zero());
    assert_eq!(seen.last().unwrap().peak, 0.0);
    assert!(seen.iter().skip(2).all(|s| s.peak < 0.6));
}

#[test]
fn a_return_ramps_up_under_a_limit_channels_limit() {
    // The limit is 6 dB under the target all along the band.
    let limit = Some(0.5);
    let mut r = sweep_limited(SweepPath::EveryUp, &[(0.0, TWO)], RunMode::Auto, limit);
    let seen = r.go(60.0);
    r.assert_no_trip();
    let after = seen.iter().position(|s| s.returning).unwrap();
    let top = seen[after..].iter().map(|s| s.peak).fold(0.0, f32::max);
    assert!(top < 0.53, "{top} V, over a limit of 0.5 g at 1 g a volt");
}

#[test]
fn a_dead_loop_after_a_return_still_trips() {
    let mut r = sweep(SweepPath::EveryUp, &[(0.0, TWO)], RunMode::Auto);
    r.go_until(20.0, |s| s.returning && s.freq_hz < 101.0);
    r.gain = 0.0;
    r.go(20.0);
    assert!(r.handles.abort.is_tripped(), "a dead control ran on");
}
