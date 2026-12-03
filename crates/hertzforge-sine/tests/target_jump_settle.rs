//! A jump in the profile's target scales the drive by the target's ratio and re-opens
//! the settle window. On a shaker bench (2026-12-02) a stepped sine stepping across
//! MIL-STD-810H Table 528.1-I's break (displacement halved from 25 to 26 Hz) arrived
//! 5.3 dB over the new target with the drive that held the old one, and the
//! high-side scalar abort tripped before the servo could bring it down. Here a sweep
//! crosses a 6 dB break in two ticks. Before the fix it trips `ScalarAbort { high }`;
//! with the window alone it rides through but over-tests the article by about 6 dB;
//! with the scaling the drive arrives on the new target, and a dead loop afterwards
//! still trips.

use hertzforge_dsp::sine::AmplitudeServo;
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_engine::ProcessStep;
use hertzforge_sine::service::engine::{
    ColaState, Command, SchedulerBuild, SineProcessStep, StepBuild, StepHandles,
};
use hertzforge_sine::{
    BidirSweep, BidirSweepConfig, BlendConfig, BlendLaw, ColaWaveform, CompositeMode, DriveGuard,
    LadderConfig, LadderPlan, ProfileRow, RunMode, RungFor, SineProfile, SweepDirection, SweepRate,
    SweepTarget, TripKind,
};

const FS_HZ: f64 = 8_192.0;
const TICK_FRAMES: usize = 16;
/// Fixed 5 Hz tracking bandwidth: re-acquisition ~1/5 s = ~102 control ticks,
/// far past the 3-tick scalar debounce - the transient is REAL at this scale,
/// as it was on the chassis.
const SETTLE_TICKS: u32 = 400;
/// 50 Hz below the break: about 512 ticks, past the first settle window.
const START_HZ: f64 = 250.0;

fn step() -> (SineProcessStep, StepHandles) {
    // A profile break: the target halves (-6 dB) between 299.9 and 300.1 Hz, the
    // shape of MIL-STD-810H Table 528.1-I's displacement step from 25 to 26 Hz.
    let mut profile = SineProfile::new("break");
    profile.push(ProfileRow::accel(60.0, 1.0));
    profile.push(ProfileRow::accel(299.9, 1.0));
    profile.push(ProfileRow::accel(300.1, 0.5));
    profile.push(ProfileRow::accel(500.0, 0.5));
    let sweep = BidirSweep::new(BidirSweepConfig {
        band: (60.0, 500.0),
        rate: SweepRate::LinearHzPerSec(50.0), // about 0.1 Hz a tick: the break in two ticks
        start_hz: START_HZ,
        initial_direction: SweepDirection::Up,
        target: SweepTarget::Sweeps(1000),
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
        tracking_bw: BandwidthMode::FixedHz(5.0),
        servo: AmplitudeServo::new(1.0, 20.0).with_gains(0.3, 2.0),
        blend: BlendLaw::new(BlendConfig {
            w: 0.0,
            max_step_db_per_tick: 1.0,
        })
        .unwrap(),
        feedforward: None,
        notch: None,
        limit_channels: Vec::new(),
        scheduler: SchedulerBuild::Sweep(sweep),
        ladder: LadderPlan::new(LadderConfig {
            sysid_level_db: -20.0,
            start_db: 0.0,
            table_db: vec![0.0],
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
        fault_debounce_ticks: 10_000, // keep this test about the SCALAR abort
        fault_fraction: 1e-2,
        settle_ticks: SETTLE_TICKS,
        scalar_abort_debounce: 3,
        start_f_hz: START_HZ,
        start_level_scale: 1.0,
        run_mode: RunMode::Auto,
        // No transport lag in this fixture, so the tracking
        // reference is uncompensated and the arithmetic is unchanged.
        tracking_lag_frames: 0,
        ring_blocks: 8,
        block_frames: 64,
    })
}

/// Unity plant with a one-tick transport delay: this tick's input is last
/// tick's drive. The loop is HEALTHY - any low-side trip is the filter
/// transient, not the plant.
fn tick_feedback(step: &mut SineProcessStep, prev_drive: &mut Vec<f32>, ticks: usize) {
    let mut drive = Vec::new();
    for _ in 0..ticks {
        let input: Vec<f32> = if prev_drive.len() == TICK_FRAMES {
            prev_drive.clone()
        } else {
            vec![0.0; TICK_FRAMES]
        };
        step.process(&input, TICK_FRAMES, &mut drive);
        *prev_drive = drive.clone();
    }
}

#[test]
fn a_target_jump_rides_the_settle_window_and_a_dead_loop_still_trips() {
    let (mut step, handles) = step();
    let mut prev = Vec::new();
    // To the break and well past it: 512 ticks to reach it, then the settle window
    // and the servo's recovery.
    tick_feedback(&mut step, &mut prev, 1_200);
    assert!(
        !handles.abort.is_tripped(),
        "crossing a profile break must ride the settle window, not trip the scalar \
         abort: {:?}",
        handles.abort.take_record()
    );
    // The window is a window: kill the plant and the protections must catch it.
    let zeros = vec![0.0f32; TICK_FRAMES];
    let mut drive = Vec::new();
    let mut tripped = None;
    for _ in 0..(SETTLE_TICKS as usize + 200) {
        step.process(&zeros, TICK_FRAMES, &mut drive);
        if handles.abort.is_tripped() {
            tripped = handles.abort.take_record().map(|r| r.kind);
            break;
        }
    }
    match tripped {
        Some(TripKind::ScalarAbort { ref side, .. }) if side == "low" => {}
        other => panic!("a dead loop after the window must trip ScalarAbort low; got {other:?}"),
    }
}

/// The over-test the article sees across the break: the drive (the response, on this
/// unity plant) against the new target, in dB, as the largest 64-sample peak from
/// just after the crossing on. The window alone held the trip off but let the old
/// drive through: about +6 dB.
#[test]
fn a_target_jump_does_not_over_test_the_article() {
    let (mut step, handles) = step();
    let mut prev = Vec::new();
    tick_feedback(&mut step, &mut prev, 500);
    let mut samples = Vec::new();
    let mut drive = Vec::new();
    for _ in 0..700 {
        let input: Vec<f32> = if prev.len() == TICK_FRAMES {
            prev.clone()
        } else {
            vec![0.0; TICK_FRAMES]
        };
        step.process(&input, TICK_FRAMES, &mut drive);
        samples.extend_from_slice(&drive);
        prev = drive.clone();
    }
    assert!(
        !handles.abort.is_tripped(),
        "{:?}",
        handles.abort.take_record()
    );
    // From 30 ticks in (about 303 Hz, past the break) to the end: target 0.5 g.
    let after = &samples[30 * TICK_FRAMES..];
    let worst = after
        .chunks(64)
        .map(|c| c.iter().fold(0.0f32, |m, x| m.max(x.abs())))
        .fold(0.0f32, f32::max);
    let worst_db = 20.0 * (f64::from(worst) / 0.5).log10();
    println!("worst over the new target after the break: {worst_db:+.2} dB");
    assert!(
        worst_db < 1.0,
        "the drive that held the old target reached the article: {worst_db:+.2} dB over the new one"
    );
}
