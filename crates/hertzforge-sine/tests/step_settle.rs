//! A step test's step to its next frequency. The tracking filters read the old
//! frequency's state until the response at the new one has arrived (the transport lag)
//! and they have settled on it. On a shaker bench (2026-12-04: 2048 Hz, 10 ms ticks, a
//! proportional tracker at 10 % of the frequency, an 82 ms lag, linear steps from 40 Hz,
//! a flat 0.15 g profile with a 6 dB abort band) the tracked amplitude fell 19 dB 0.18 s
//! after the first step while the armature held its level, and the low-side scalar
//! abort tripped on that reading. A step now holds the drive and keeps the band,
//! servo-fault and kinematic aborts off for the lag plus three of the tracker's
//! settling times at the new frequency; the drive ceiling and the drive abort stay on.
//! A loop that is really dead after the step still trips once that window is spent.

use hertzforge_dsp::sine::AmplitudeServo;
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_engine::ProcessStep;
use hertzforge_sine::service::engine::{
    ColaState, SchedulerBuild, SineProcessStep, StepBuild, StepHandles,
};
use hertzforge_sine::{
    BlendConfig, BlendLaw, ColaWaveform, CompositeMode, DriveGuard, DwellFor, LadderConfig,
    LadderPlan, ProfileRow, RunMode, RungFor, SineProfile, StepSine, StepSineConfig, StepSpacing,
    TripKind,
};
use std::collections::VecDeque;

const FS_HZ: f64 = 2_048.0;
const TICK_FRAMES: usize = 20;
/// The lag the engine compensates the tracker for: the identification's measured 169
/// frames at 2048 Hz.
const LAG_FRAMES: usize = 169;
/// The plant's own lag in this fixture: the compensated lag plus the station's declared
/// output latency (128 frames on the bench's chassis). A tracker compensated for a lag
/// that is not exactly the plant's reads the old tone against the new reference for the
/// difference, which is what collapsed the bench's reading.
const PLANT_LAG_FRAMES: usize = LAG_FRAMES + 128;
const TARGET_G: f64 = 0.15;
/// The engage's settle window, as the service sizes it for the default compression.
const SETTLE_TICKS: u32 = 230;
/// Each step's dwell; the first step comes at 3 s, after the engage's window.
const DWELL_S: f64 = 3.0;

fn step() -> (SineProcessStep, StepHandles) {
    let mut profile = SineProfile::new("flat");
    profile.push(
        ProfileRow::accel(40.0, TARGET_G)
            .with_alarm_db(3.0, 3.0)
            .with_abort_db(6.0, 6.0),
    );
    profile.push(
        ProfileRow::accel(100.0, TARGET_G)
            .with_alarm_db(3.0, 3.0)
            .with_abort_db(6.0, 6.0),
    );
    let steps = StepSine::new(StepSineConfig {
        band: (40.0, 100.0),
        steps_per_octave: 7.0 / (100f64 / 40.0).log2(),
        spacing: StepSpacing::Linear,
        dwell: Some(DwellFor::Seconds(DWELL_S)),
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
        scheduler: SchedulerBuild::StepSine(steps),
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
        fault_debounce_ticks: 10_000, // keep these tests about the SCALAR abort
        fault_fraction: 1e-2,
        settle_ticks: SETTLE_TICKS,
        scalar_abort_debounce: 3,
        start_f_hz: 40.0,
        start_level_scale: TARGET_G,
        run_mode: RunMode::Auto,
        tracking_lag_frames: LAG_FRAMES,
        ring_blocks: 8,
        block_frames: 64,
    })
}

/// Run `ticks` control ticks on a unity plant whose output is the drive `LAG_FRAMES`
/// samples late (a healthy loop). From tick `dead_from` on the plant gives nothing.
/// Returns the tick of the first frequency step, the trip (with its tick) if any, and the
/// lowest and highest drive peak (the article's level on this unity plant) from tick 250 on.
type Run = (Option<usize>, Option<(usize, TripKind)>, (f64, f64));
fn run(ticks: usize, dead_from: Option<usize>) -> Run {
    let (mut s, handles) = step();
    let mut line: VecDeque<f32> = VecDeque::from(vec![0.0f32; PLANT_LAG_FRAMES]);
    let mut drive = Vec::new();
    let mut input = vec![0.0f32; TICK_FRAMES];
    let mut first_step = None;
    let mut span = (f64::INFINITY, 0.0f64);
    for t in 0..ticks {
        s.process(&input, TICK_FRAMES, &mut drive);
        if t >= 250 {
            let pk = f64::from(drive.iter().fold(0.0f32, |m, x| m.max(x.abs())));
            span = (span.0.min(pk), span.1.max(pk));
        }
        if first_step.is_none() && s.freq_hz() > 40.5 {
            first_step = Some(t);
        }
        if handles.abort.is_tripped() {
            let kind = handles.abort.take_record().map(|r| r.kind).unwrap();
            return (first_step, Some((t, kind)), span);
        }
        let dead = dead_from.is_some_and(|d| t >= d);
        for (k, &d) in drive.iter().enumerate() {
            line.push_back(if dead { 0.0 } else { d });
            input[k] = line.pop_front().unwrap();
        }
    }
    (first_step, None, span)
}

#[test]
fn a_step_test_rides_its_frequency_steps_on_a_healthy_loop() {
    // Three steps (40, 48.6, 57.1 and 65.7 Hz) at 3 s each.
    let (first_step, trip, (lo, hi)) = run(1_150, None);
    assert!(first_step.is_some(), "the step test never stepped");
    assert!(
        trip.is_none(),
        "a healthy loop tripped at a frequency step (first step at tick {first_step:?}): {trip:?}"
    );
    // The servo held off the collapsed reading: the article stayed on its level. The
    // tick-peak of a 40 to 66 Hz tone in 20 samples reads a little under the amplitude.
    let lo_db = 20.0 * (lo / TARGET_G).log10();
    let hi_db = 20.0 * (hi / TARGET_G).log10();
    assert!(
        lo_db > -1.5 && hi_db < 1.0,
        "the drive left the target: {lo_db:+.2} to {hi_db:+.2} dB"
    );
}

#[test]
fn a_loop_dead_after_a_step_still_trips_the_low_side_abort() {
    // The plant dies at the first step (tick 300, 3 s in). The window is a window:
    // once it is spent the low-side scalar abort must catch the dead loop, well
    // inside the step's dwell.
    let (first_step, trip, _) = run(700, Some(300));
    let first_step = first_step.expect("the step test stepped");
    match trip {
        Some((t, TripKind::ScalarAbort { ref side, .. })) if side == "low" => {
            assert!(
                t < first_step + 150,
                "the dead loop tripped only at tick {t}, {} ticks after the step",
                t - first_step
            );
        }
        other => panic!("a dead loop after a step must trip ScalarAbort low; got {other:?}"),
    }
}
