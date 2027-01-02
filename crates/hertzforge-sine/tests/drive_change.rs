//! A change of the drive amplitude is spread over the control tick that plays it, so the
//! output never steps between two samples. What a limit channel, the ceiling or a stop
//! takes off is off at once. Read on the output samples themselves.

use hertzforge_dsp::sine::AmplitudeServo;
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_engine::ProcessStep;
use hertzforge_sine::service::engine::{
    ColaState, Command, LimitChannelSpec, SchedulerBuild, SineProcessStep, StepBuild, StepHandles,
};
use hertzforge_sine::{
    BlendConfig, BlendLaw, ColaWaveform, CompositeMode, DriveGuard, DwellFor, DwellPlan, DwellRun,
    LadderConfig, LadderPlan, NotchGovernor, NotchGovernorConfig, ProfileRow, RunMode, RungFor,
    SineProfile,
};

const FS_HZ: f64 = 8_192.0;
const TICK_FRAMES: usize = 64;
const SETTLE_TICKS: u32 = 100;
const TONE_HZ: f64 = 200.0;

fn flat(g: f64) -> SineProfile {
    let mut p = SineProfile::new("flat");
    p.push(ProfileRow::accel(50.0, g));
    p.push(ProfileRow::accel(500.0, g));
    p.global_alarm_db = (6.0, 6.0);
    p.global_abort_db = (20.0, 20.0);
    p
}

struct Run {
    step: SineProcessStep,
    handles: StepHandles,
    prev: Vec<f32>,
    out: Vec<f32>,
    /// Response over drive.
    gain: f32,
    /// The drive the last block ended at.
    ended_at: f64,
}

/// One tick: the drive in force before it and once it was played, and what was played.
struct Tick {
    before: f64,
    after: f64,
    notched: bool,
    /// The amplitude at each frame where the tone is clear of its zero crossings.
    amplitude: Vec<f64>,
}

/// A dwell at -6 dB under manual control, 1 g at 0 dB, on a plant of gain 1.
fn dwell(limit_g: Option<f64>) -> Run {
    let (step, handles) = SineProcessStep::new(StepBuild {
        fs_hz: FS_HZ,
        control_tick_frames: TICK_FRAMES,
        out_channels: 1,
        profile: flat(1.0),
        n_input_channels: 1,
        control_slots: vec![0],
        control_weights: vec![1.0],
        composite_mode: CompositeMode::WeightedAvg,
        tracking_bw: BandwidthMode::FixedHz(20.0),
        servo: AmplitudeServo::new(1.0, 120.0).with_gains(0.3, 2.0),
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
        scheduler: SchedulerBuild::Dwell(
            DwellRun::new(DwellPlan {
                freq_hz: TONE_HZ,
                for_: DwellFor::Seconds(1e9),
            })
            .unwrap(),
        ),
        ladder: LadderPlan::new(LadderConfig {
            sysid_level_db: -20.0,
            start_db: -6.0,
            table_db: vec![-6.0, 0.0],
            per_rung: RungFor::Seconds(1e9),
            full_for: RungFor::Seconds(1e9),
        })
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
        start_f_hz: TONE_HZ,
        start_level_scale: 10f64.powf(-6.0 / 20.0),
        run_mode: RunMode::Manual,
        tracking_lag_frames: TICK_FRAMES,
        ring_blocks: 8,
        block_frames: 64,
    });
    Run {
        step,
        handles,
        prev: vec![0.0; TICK_FRAMES],
        out: Vec::new(),
        gain: 1.0,
        ended_at: 10f64.powf(-6.0 / 20.0),
    }
}

impl Run {
    fn tick(&mut self) -> Tick {
        let input: Vec<f32> = self.prev.iter().map(|d| d * self.gain).collect();
        // What this block plays was decided at the end of the block before it.
        let after = self.step.drive_scale();
        let before = std::mem::replace(&mut self.ended_at, after);
        let notched = self.handles.status.read().notch_binding;
        let first = self.out.len();
        let mut drive = Vec::new();
        self.step.process(&input, TICK_FRAMES, &mut drive);
        self.out.extend_from_slice(&drive);
        self.prev = drive;
        let amplitude = (first..self.out.len())
            .filter_map(|n| self.amplitude_at(n))
            .collect();
        Tick {
            before,
            after,
            notched,
            amplitude,
        }
    }

    fn amplitude_at(&self, n: usize) -> Option<f64> {
        let tone = (std::f64::consts::TAU * TONE_HZ * n as f64 / FS_HZ).sin();
        (tone.abs() > 0.3).then(|| f64::from(self.out[n]) / tone)
    }

    /// The amplitude of the newest frame that shows it.
    fn last_amplitude(&self) -> f64 {
        (0..self.out.len())
            .rev()
            .find_map(|n| self.amplitude_at(n))
            .expect("a frame clear of a zero crossing")
    }

    fn ticks(&mut self, n: usize) -> Vec<Tick> {
        (0..n).map(|_| self.tick()).collect()
    }
}

const CLOSE: f64 = 1e-5;
/// What a change may put between 2 and 4 kHz, over the tone.
const ABOVE: f64 = 1e-4;

/// The part of a window of output about frame `at` that is far above the tone, over the tone.
fn far_above_the_tone(out: &[f32], at: usize) -> f64 {
    const N: usize = 1024;
    let x = &out[at - N / 2..at + N / 2];
    let line = |f: f64| {
        let (mut re, mut im) = (0.0, 0.0);
        for (n, v) in x.iter().enumerate() {
            let a = std::f64::consts::TAU * n as f64 / N as f64;
            // four terms, so the tone's own skirts are far under what is looked for
            let w =
                0.35875 - 0.48829 * a.cos() + 0.14128 * (2.0 * a).cos() - 0.01168 * (3.0 * a).cos();
            let (s, c) = (std::f64::consts::TAU * f * n as f64 / FS_HZ).sin_cos();
            re += w * f64::from(*v) * c;
            im += w * f64::from(*v) * s;
        }
        re.hypot(im)
    };
    let df = FS_HZ / N as f64;
    let above = (250..500).map(|k| line(k as f64 * df).powi(2)).sum::<f64>();
    above.sqrt() / line(TONE_HZ)
}

#[test]
fn a_drive_change_is_spread_over_its_tick_and_never_leaves_the_two_amplitudes() {
    let mut r = dwell(None);
    r.ticks(200);
    for to_db in [0.0, -6.0] {
        r.handles.mailbox.post(Command::SetLevelDb(to_db));
        let seen = r.ticks(200);
        let mut changes = 0;
        for t in &seen {
            let (lo, hi) = (t.before.min(t.after), t.before.max(t.after));
            for a in &t.amplitude {
                assert!(
                    (lo - CLOSE..=hi + CLOSE).contains(a),
                    "{a} V outside {lo} to {hi} V"
                );
            }
            let change = (t.after - t.before).abs();
            if change < 0.005 {
                continue;
            }
            changes += 1;
            // The frames that show the amplitude are at most a few apart.
            let most = t
                .amplitude
                .windows(2)
                .map(|w| (w[1] - w[0]).abs())
                .chain([(t.amplitude[0] - t.before).abs()])
                .fold(0.0, f64::max);
            assert!(
                most < 0.25 * change,
                "{most} V of a change of {change} V between two frames"
            );
        }
        assert!(changes >= 3, "{changes} ticks changed the drive");
        let want = 10f64.powf(to_db / 20.0);
        // on to the level, as the law settles
        assert!((r.step.drive_scale() / want - 1.0).abs() < 0.1);
    }
}

#[test]
fn a_drive_change_puts_little_far_above_the_tone() {
    let mut r = dwell(None);
    r.ticks(200);
    r.handles.mailbox.post(Command::SetLevelDb(0.0));
    let first = r.out.len();
    let seen = r.ticks(100);
    let (k, t) = seen
        .iter()
        .enumerate()
        .max_by(|a, b| {
            let c = |t: &Tick| (t.after - t.before).abs();
            c(a.1).total_cmp(&c(b.1))
        })
        .unwrap();
    assert!(t.after - t.before > 0.02, "{} V", t.after - t.before);
    let above = far_above_the_tone(&r.out, first + k * TICK_FRAMES);
    assert!(above < ABOVE, "{above:e} of the tone, 2 to 4 kHz");
}

/// The gain of a limit channel goes up: what the limit takes off is off on the first frame.
#[test]
fn a_drive_taken_down_by_a_limit_channel_is_down_on_the_first_frame() {
    let mut r = dwell(Some(0.8));
    r.handles.mailbox.post(Command::SetLevelDb(0.0));
    r.gain = 0.5;
    r.ticks(300);
    r.gain = 1.4;
    let (mut falls, mut held) = (0, 0);
    for t in r.ticks(200) {
        if t.after < t.before - 1e-3 {
            falls += 1;
            held += u32::from(t.notched);
            for a in &t.amplitude {
                assert!(
                    *a <= t.after + CLOSE,
                    "{a} V, the limit allows {} V (from {} V)",
                    t.after,
                    t.before
                );
            }
        }
    }
    assert!(
        falls >= 3 && held >= 3,
        "{falls} falls, {held} of them held"
    );
}

/// A control reading over its alarm band comes down on the first frame too.
#[test]
fn a_control_over_its_alarm_band_comes_down_on_the_first_frame() {
    let mut r = dwell(None);
    r.ticks(300);
    r.gain = 4.0;
    let (mut falls, mut over) = (0, true);
    while over && falls < 100 {
        // what this block plays was decided on this reading
        over = r.handles.status.read().measured_g > 1.05 * 2.0 * 10f64.powf(-6.0 / 20.0);
        let t = r.tick();
        if over && t.after < t.before - 1e-3 {
            falls += 1;
            for a in &t.amplitude {
                assert!(*a <= t.after + CLOSE, "{a} V, asked {} V", t.after);
            }
        }
        over |= falls == 0;
    }
    assert!((3..100).contains(&falls), "{falls} falls");
}

/// A stop in the middle of a rise ramps down from what was playing, not from where the rise
/// was going.
#[test]
fn a_stop_during_a_rise_ramps_down_from_what_was_playing() {
    let mut r = dwell(None);
    r.ticks(200);
    r.handles.mailbox.post(Command::SetLevelDb(0.0));
    let rising = (0..50).any(|_| {
        r.tick();
        r.step.drive_scale() > r.last_amplitude() + 0.02
    });
    assert!(rising, "the level step raises the drive");
    // a quarter of the tick, then the stop
    let mut drive = Vec::new();
    let quarter = TICK_FRAMES / 4;
    let input = r.prev[..quarter].to_vec();
    r.step.process(&input, quarter, &mut drive);
    r.out.extend_from_slice(&drive);
    let (playing, going) = (r.last_amplitude(), r.step.drive_scale());
    assert!(playing < going - 0.01, "{playing} V of {going} V");
    r.step.begin_ramp_down();
    let first = r.out.len();
    r.step.process(&vec![0.0; 512], 512, &mut drive);
    r.out.extend_from_slice(&drive);
    let mut last = playing + CLOSE;
    for a in (first..r.out.len()).filter_map(|n| r.amplitude_at(n)) {
        assert!(a <= last + 1e-7, "{a} V after {last} V");
        last = a;
    }
    assert!(last < 0.9 * playing, "{last} V of {playing} V");
}
