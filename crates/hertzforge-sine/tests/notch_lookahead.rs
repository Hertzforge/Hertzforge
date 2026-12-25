//! A sweep running down into a limit profile that steps down.
//!
//! On a shaker bench (2026-12-04, S5's down leg) a limit channel's bound stepped
//! down 32 dB at 80 Hz (5 g above, 0.12 g below). The notch read the bound at the
//! frequency the sweep was at, so it lowered the drive only once the bound had
//! dropped; the response still on its way from the drive before it read 0.254 g
//! on the first tick below 80 Hz against an abort edge of 0.170 g, and the run
//! aborted. The notch now reads the lowest bound the sweep reaches within the
//! lag and the tracker's settling, so the drive is down before the step. The
//! limit abort itself is unchanged.

use hertzforge_dsp::sine::AmplitudeServo;
use hertzforge_dsp::sweep::SweepRate;
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_engine::ProcessStep;
use hertzforge_sine::scheduler::{BidirSweep, DwellRun};
use hertzforge_sine::service::engine::{
    ColaState, LimitChannelSpec, SchedulerBuild, SineProcessStep, StepBuild, StepHandles,
};
use hertzforge_sine::{
    BidirSweepConfig, BlendConfig, BlendLaw, ColaWaveform, CompositeMode, DriveGuard, DwellFor,
    DwellPlan, LadderConfig, LadderPlan, NotchGovernor, NotchGovernorConfig, ProfileRow, RunMode,
    RungFor, SineProfile, SweepDirection, SweepTarget, TripKind,
};
use std::collections::VecDeque;

const FS_HZ: f64 = 2_048.0;
const TICK_FRAMES: usize = 20;
const LAG_FRAMES: usize = 169;
const TARGET_G: f64 = 0.25;
/// The limit channel reads this many times the control.
const LIMIT_GAIN: f32 = 4.0;

fn step() -> (SineProcessStep, StepHandles) {
    SineProcessStep::new(parts())
}

fn parts() -> StepBuild {
    let mut ctrl = SineProfile::new("flat");
    ctrl.push(
        ProfileRow::accel(40.0, TARGET_G)
            .with_alarm_db(3.0, 3.0)
            .with_abort_db(6.0, 6.0),
    );
    ctrl.push(
        ProfileRow::accel(200.0, TARGET_G)
            .with_alarm_db(3.0, 3.0)
            .with_abort_db(6.0, 6.0),
    );
    // S5's limit: 0.12 g below 80 Hz, 5 g from 80 Hz; a 3 dB abort band.
    let mut limit = SineProfile::new("step");
    limit.push(ProfileRow::accel(40.0, 0.12).with_abort_db(3.0, 3.0));
    limit.push(ProfileRow::accel(79.99, 0.12).with_abort_db(3.0, 3.0));
    limit.push(ProfileRow::accel(80.0, 5.0).with_abort_db(3.0, 3.0));
    limit.push(ProfileRow::accel(200.0, 5.0).with_abort_db(3.0, 3.0));
    let sweep = BidirSweep::new(BidirSweepConfig {
        band: (40.0, 200.0),
        rate: SweepRate::LogOctPerMin(1.0),
        start_hz: 100.0,
        initial_direction: SweepDirection::Down,
        target: SweepTarget::Sweeps(1),
    })
    .unwrap();
    StepBuild {
        fs_hz: FS_HZ,
        control_tick_frames: TICK_FRAMES,
        out_channels: 1,
        profile: ctrl,
        n_input_channels: 2,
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
        notch: Some(
            NotchGovernor::new(
                NotchGovernorConfig {
                    smoothing_ticks: 3.0,
                    drive_floor: 0.01,
                    ..NotchGovernorConfig::default()
                },
                1,
            )
            .unwrap(),
        ),
        limit_channels: vec![LimitChannelSpec {
            input_slot: 1,
            channel_index: 5,
            profile: limit,
            sysid_h: None,
        }],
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
        fault_debounce_ticks: 10_000,
        fault_fraction: 1e-2,
        settle_ticks: 230,
        scalar_abort_debounce: 3,
        start_f_hz: 100.0,
        start_level_scale: TARGET_G,
        run_mode: RunMode::Auto,
        tracking_lag_frames: LAG_FRAMES,
        ring_blocks: 8,
        block_frames: 64,
    }
}

/// Sweep down from 100 Hz past 80 Hz on a unity plant `LAG_FRAMES` late; the limit
/// channel reads `LIMIT_GAIN` times it. Returns the trip, if any, and the lowest
/// frequency reached.
fn run(ticks: usize) -> (Option<(TripKind, f64)>, f64) {
    let (mut s, handles) = step();
    let mut line: VecDeque<f32> = VecDeque::from(vec![0.0f32; LAG_FRAMES]);
    let mut drive = Vec::new();
    let mut input = vec![0.0f32; TICK_FRAMES * 2];
    let mut lowest = f64::INFINITY;
    for _ in 0..ticks {
        s.process(&input, TICK_FRAMES, &mut drive);
        lowest = lowest.min(s.freq_hz());
        if handles.abort.is_tripped() {
            let r = handles.abort.take_record().unwrap();
            return (Some((r.kind, r.at_freq_hz)), lowest);
        }
        for (k, &d) in drive.iter().enumerate() {
            line.push_back(d);
            let y = line.pop_front().unwrap();
            input[2 * k] = y;
            input[2 * k + 1] = y * LIMIT_GAIN;
        }
    }
    (None, lowest)
}

#[test]
fn a_sweep_down_into_a_stepped_down_limit_is_not_aborted_by_the_step() {
    // 100 to 78 Hz at 1 oct/min is about 22 s: 2300 ticks.
    let (trip, lowest) = run(2_300);
    assert!(trip.is_none(), "the step aborted the sweep: {trip:?}");
    assert!(lowest < 79.0, "the sweep did not pass the step: {lowest}");
}

#[test]
fn the_lowest_bound_between_two_frequencies_finds_a_step_between_rows() {
    let mut p = SineProfile::new("step");
    p.push(ProfileRow::accel(40.0, 0.12));
    p.push(ProfileRow::accel(79.99, 0.12));
    p.push(ProfileRow::accel(80.0, 5.0));
    p.push(ProfileRow::accel(200.0, 5.0));
    // Entirely above the step: the bound there.
    assert_eq!(p.min_accel_g_pk_between(81.0, 90.0), Some(5.0));
    // Reaching across it, either order: the bound below it.
    let across = p.min_accel_g_pk_between(80.5, 79.9).unwrap();
    assert!((across - 0.12).abs() < 1e-9, "{across}");
    // Never above the bound at either end, and the same as it for one frequency.
    assert_eq!(
        p.min_accel_g_pk_between(90.0, 90.0),
        p.target_accel_g_pk(90.0)
    );
    // Out of band at both ends: none.
    assert_eq!(p.min_accel_g_pk_between(1.0, 2.0), None);
}

/// A limit channel is over its bound on a station that holds 1.3 s of drive: what it reads
/// is the response to a drive from then, and the notch divides by that one. Divided by the
/// drive in force, the cut is asked for again until it is heard, and the drive swings.
///
/// RED-MUTATION: put `current_drive_scale` back in the notch's request, and this reds.
#[test]
fn a_cut_not_heard_yet_is_not_made_again() {
    let lag = (1.3 * FS_HZ) as usize;
    let mut bound = SineProfile::new("flat");
    for hz in [40.0, 200.0] {
        bound.push(ProfileRow::accel(hz, 0.7).with_abort_db(20.0, 20.0));
    }
    let mut ctrl = SineProfile::new("flat");
    for hz in [40.0, 200.0] {
        ctrl.push(ProfileRow::accel(hz, TARGET_G).with_abort_db(20.0, 20.0));
    }
    let (mut s, handles) = SineProcessStep::new(StepBuild {
        profile: ctrl,
        limit_channels: vec![LimitChannelSpec {
            input_slot: 1,
            channel_index: 5,
            profile: bound,
            sysid_h: None,
        }],
        scheduler: SchedulerBuild::Dwell(
            DwellRun::new(DwellPlan {
                freq_hz: 100.0,
                for_: DwellFor::Seconds(600.0),
            })
            .unwrap(),
        ),
        tracking_lag_frames: lag,
        ..parts()
    });
    s.allow_for_unheard_drive();
    let mut line: VecDeque<f32> = VecDeque::from(vec![0.0f32; lag]);
    let (mut drive, mut input) = (Vec::new(), vec![0.0f32; TICK_FRAMES * 2]);
    let mut reads = Vec::new();
    for _ in 0..3_000 {
        s.process(&input, TICK_FRAMES, &mut drive);
        assert!(!handles.abort.is_tripped());
        reads.push(f64::from(LIMIT_GAIN) * s.drive_scale());
        for (k, &d) in drive.iter().enumerate() {
            line.push_back(d);
            let y = line.pop_front().unwrap();
            (input[2 * k], input[2 * k + 1]) = (y, y * LIMIT_GAIN);
        }
    }
    let lowest = reads.iter().copied().fold(f64::MAX, f64::min);
    assert!(lowest > 0.55, "cut to {lowest} g for a bound of 0.7 g");
    let settled = &reads[1_500..];
    let most = settled.iter().copied().fold(0.0, f64::max);
    let least = settled.iter().copied().fold(f64::MAX, f64::min);
    assert!(most < 0.72 && most - least < 0.05, "{least} to {most} g");
}
