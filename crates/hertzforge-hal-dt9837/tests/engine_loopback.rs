//! A closed loop through `hertzforge-engine` on the emulator, its output wired
//! into input 0: a sine servo converges on its target level, and the run's end
//! tapers the drive to zero.
//!
//! The servo is a minimal one written here (one gain per block on the measured
//! rms), not the Sine module: what is under test is the backend carrying a
//! closed loop through the engine, at the emulator's real latency (the
//! library's lead at 51.2 kHz is 480 ms).

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_engine::{Engine, EngineConfig, ProcessStep, StopReason, VecCaptureSink};
use hertzforge_hal::{AcquisitionConfig, Backend, ConfiguredActual};
use hertzforge_hal_dt9837::{plan_from_table, Dt9837Backend, Emulator, EmulatorParams};

const DEV: &str = "emulated:DT9837A-0";
const TARGET_RMS_G: f64 = 3.0;
const FREQ_HZ: f64 = 160.0;

struct SineServo {
    phase: f64,
    step: f64,
    amp_v: f64,
    /// The measured rms of each block, g.
    history: Vec<f64>,
}

impl ProcessStep for SineServo {
    fn process(&mut self, input: &[f32], n_frames: usize, drive_out: &mut Vec<f32>) {
        let n = n_frames.min(input.len());
        if n > 0 {
            let rms = (input[..n]
                .iter()
                .map(|v| f64::from(*v).powi(2))
                .sum::<f64>()
                / n as f64)
                .sqrt();
            self.history.push(rms);
            // Gentle: the loop's delay is a dozen blocks.
            if rms > 1e-3 {
                self.amp_v *= (TARGET_RMS_G / rms).powf(0.05);
            } else {
                self.amp_v *= 1.05;
            }
            self.amp_v = self.amp_v.clamp(0.0, 2.0);
        }
        for _ in 0..n_frames {
            self.phase += self.step;
            drive_out.push((self.amp_v * self.phase.sin()) as f32);
        }
    }
}

#[test]
fn a_sine_servo_converges_in_loopback_and_the_end_tapers_to_zero() {
    // Input 0: a control accelerometer at 100 mV/g, 50 g (5 V, the 10 V range),
    // single-ended so the loopback reads straight through. Output: 10 V.
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.interface = Interface::SingleEnded;
    ctrl.units = Units::AccelG;
    ctrl.sensitivity_mv_per_eu = 100.0;
    ctrl.range_max = 50.0;
    ctrl.abort.accel_g = Some(40.0);
    let mut drive = Channel::new(2);
    drive.role = ChannelRole::Drive;
    drive.units = Units::VoltageV;
    drive.sensitivity_mv_per_eu = 1000.0;
    drive.range_max = 5.0;
    let table = ChannelTable {
        channels: vec![ctrl, drive],
        ..ChannelTable::default()
    };
    let cfg = plan_from_table(&table, &[format!("{DEV}/ai0")], &[format!("{DEV}/ao0")]).unwrap();
    let emu = Emulator::new(EmulatorParams::default());
    let probe = emu.probe();
    let block = 2048;
    let mut backend =
        Dt9837Backend::with_emulator(emu, cfg, AcquisitionConfig::new(51_200.0, block));
    backend.open().unwrap();
    let caps = backend.caps();
    let rate = caps.sample_rate_hz;
    let actual = ConfiguredActual {
        actual_rate_hz: rate,
        block_frames: block,
        group_delay_frames: None,
    };
    backend.arm().unwrap();
    // The host's scheduling is not under test: a loaded build machine must
    // not end the run, so the guards are relaxed by their test names.
    let mut ecfg = EngineConfig::with_block(1, 1, &actual);
    ecfg.jitter_frac = hertzforge_engine::TEST_DISABLE_JITTER_GUARD;
    ecfg.compute_budget = Some(hertzforge_engine::block::TEST_RELAX_COMPUTE_BUDGET);
    let mut engine = Engine::new(ecfg, &table, &backend);
    let mut servo = SineServo {
        phase: 0.0,
        step: 2.0 * std::f64::consts::PI * FREQ_HZ / rate,
        amp_v: 0.05,
        history: Vec::new(),
    };
    let mut sink = VecCaptureSink::default();
    engine.prefill_output(&mut backend).unwrap();
    backend.start().unwrap();
    let seconds = 10.0;
    let ticks = (seconds * rate / block as f64).ceil() as u64;
    let report = engine.run(&mut backend, &mut servo, &mut sink, ticks);

    assert!(
        matches!(report.reason, StopReason::InputEnded),
        "{:?}",
        report.reason
    );
    // Converged: the last second within 2 % of the target, every block.
    let per_s = (rate / block as f64) as usize;
    let tail = &servo.history[servo.history.len() - per_s..];
    for rms in tail {
        assert!(
            (rms / TARGET_RMS_G - 1.0).abs() < 0.02,
            "rms {rms} g against {TARGET_RMS_G} g; tail {tail:?}"
        );
    }
    // The run's end tapered the drive to zero at the pin.
    let taper = backend.take_stop_drive();
    assert_eq!(taper.len(), (0.25 * rate).round() as usize);
    assert_eq!(*taper.last().unwrap(), 0.0);
    let dac = probe.dac_history();
    let last_drive = dac.iter().rposition(|v| *v != 0.0).unwrap();
    let played: Vec<f32> = dac[last_drive + 1 - (taper.len() - 1)..=last_drive]
        .iter()
        .map(|v| *v as f32)
        .collect();
    assert_eq!(
        played,
        taper[..taper.len() - 1],
        "the pin did not end on the taper"
    );
    assert_eq!(probe.pin_v(), 0.0);
    backend.close().unwrap();
    assert!(!probe.output_running());
    assert_eq!(probe.pin_v(), 0.0);
    let offset = backend.output_to_input_offset_frames();
    assert!(offset.is_some(), "the offset was not measured");
    println!(
        "loopback: {} blocks, final rms {:.4} g, offset {:?} frames, taper {} frames",
        servo.history.len(),
        tail.last().unwrap(),
        offset,
        taper.len()
    );
}
