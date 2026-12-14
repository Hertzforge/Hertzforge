//! The overload mark on a step DOWN in level.
//!
//! The mark latches when a control channel's tracked amplitude reaches 95 % of the
//! abort band's top at the CURRENT level. On a step down the edge drops on the step's
//! tick, but the article is still at the old level for the transport lag and the
//! tracker's settling (the settle window the step opens is for exactly that). A 6 dB
//! step down under a 6 dB abort band read the old amplitude at the new edge and
//! latched the mark for the rest of the run, with nothing wrong (bench, 2026-12-04).
//! The mark now reads the higher of the old and new edges until the window closes; a
//! real overload over the old edge still latches it.

use hertzforge_dsp::sine::AmplitudeServo;
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_engine::ProcessStep;
use hertzforge_sine::scheduler::DwellRun;
use hertzforge_sine::service::engine::{
    ColaState, Command, SchedulerBuild, SineProcessStep, StepBuild, StepHandles,
};
use hertzforge_sine::{
    BlendConfig, BlendLaw, ColaWaveform, CompositeMode, DriveGuard, DwellFor, DwellPlan,
    LadderConfig, LadderPlan, ProfileRow, RunMode, RungFor, SineProfile,
};
use std::collections::VecDeque;

const FS_HZ: f64 = 2_048.0;
const TICK_FRAMES: usize = 20;
const LAG_FRAMES: usize = 169;
const TARGET_G: f64 = 0.25;
const SETTLE_TICKS: u32 = 230;

fn step() -> (SineProcessStep, StepHandles) {
    let mut profile = SineProfile::new("flat");
    profile.push(
        ProfileRow::accel(20.0, TARGET_G)
            .with_alarm_db(3.0, 3.0)
            .with_abort_db(6.0, 6.0),
    );
    profile.push(
        ProfileRow::accel(100.0, TARGET_G)
            .with_alarm_db(3.0, 3.0)
            .with_abort_db(6.0, 6.0),
    );
    let dwell = DwellRun::new(DwellPlan {
        freq_hz: 40.0,
        for_: DwellFor::Seconds(600.0),
    })
    .unwrap();
    SineProcessStep::new(StepBuild {
        fs_hz: FS_HZ,
        control_tick_frames: TICK_FRAMES,
        out_channels: 1,
        profile,
        n_input_channels: 1,
        control_slots: vec![0],
        control_weights: vec![1.0],
        composite_mode: CompositeMode::WeightedAvg,
        tracking_bw: BandwidthMode::Proportional {
            pct: 10.0,
            max_hz: 100.0,
        },
        servo: AmplitudeServo::new(1.0, 20.0).with_gains(0.3, 2.0),
        blend: BlendLaw::new(BlendConfig {
            w: 0.5,
            max_step_db_per_tick: 1.0,
        })
        .unwrap(),
        feedforward: None,
        notch: None,
        limit_channels: Vec::new(),
        scheduler: SchedulerBuild::Dwell(dwell),
        ladder: LadderPlan::new(LadderConfig {
            sysid_level_db: -20.0,
            start_db: 0.0,
            table_db: vec![-6.0, 0.0],
            per_rung: RungFor::Seconds(600.0),
            full_for: RungFor::Seconds(600.0),
        })
        .unwrap(),
        cola: ColaState {
            enabled: false,
            amp: 0.0,
            waveform: ColaWaveform::Sine,
        },
        drive_guard: DriveGuard::new(1e6, 1e7).unwrap(),
        kinematic_monitor: false,
        max_velocity_ips: None,
        max_displacement_in_pp: None,
        fault_debounce_ticks: 10_000,
        fault_fraction: 1e-2,
        settle_ticks: SETTLE_TICKS,
        scalar_abort_debounce: 3,
        start_f_hz: 40.0,
        start_level_scale: TARGET_G,
        run_mode: RunMode::Manual,
        tracking_lag_frames: LAG_FRAMES,
        ring_blocks: 8,
        block_frames: 64,
    })
}

/// Run on a unity plant `LAG_FRAMES` late, scaled by `gain`; at tick `down_at` step
/// the level down 6 dB. From tick `hot_from`, the plant's gain is `hot` instead.
/// Returns whether the mark latched, and the first tick it did.
fn run(ticks: usize, down_at: usize, hot_from: Option<(usize, f32)>) -> Option<usize> {
    let (mut s, handles) = step();
    let mut line: VecDeque<f32> = VecDeque::from(vec![0.0f32; LAG_FRAMES]);
    let mut drive = Vec::new();
    let mut input = vec![0.0f32; TICK_FRAMES];
    for t in 0..ticks {
        if t == down_at {
            handles.mailbox.post(Command::StepLevel(-6.0));
        }
        s.process(&input, TICK_FRAMES, &mut drive);
        assert!(!handles.abort.is_tripped(), "tripped at tick {t}");
        if handles.status.read().overload_latched.first() == Some(&true) {
            return Some(t);
        }
        let g = match hot_from {
            Some((from, g)) if t >= from => g,
            _ => 1.0,
        };
        for (k, &d) in drive.iter().enumerate() {
            line.push_back(d * g);
            input[k] = line.pop_front().unwrap();
        }
    }
    None
}

#[test]
fn a_six_db_step_down_does_not_latch_the_overload_mark() {
    let latched = run(900, 400, None);
    assert_eq!(
        latched, None,
        "the mark latched on the step down at tick {latched:?}"
    );
}

#[test]
fn a_response_over_the_old_edge_after_a_step_down_still_latches_the_mark() {
    // The plant's gain jumps 2.5x (+8 dB) on the step: the response passes the old,
    // higher edge as well as the new one, inside the window.
    let latched = run(900, 400, Some((400, 2.5)));
    assert!(
        latched.is_some_and(|t| t >= 400),
        "a real overload must latch: {latched:?}"
    );
}
