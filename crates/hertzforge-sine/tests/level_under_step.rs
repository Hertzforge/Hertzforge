//! A level the output cannot make is refused (decided by Kevin, 2026-12-05).
//!
//! Bench S6a (2026-12-04): a -30 dB change asked the NI 9263 for about 30 uV, a
//! tenth of its 305 uV step, so the output never moved and the run aborted low.
//! A level change or a scheduled rung that would move the level down to a drive
//! under one step of the output is now refused with the drive it needs, the step
//! and the level, and the run stays where it is. A station that reports no step
//! behaves as before.
//!
//! The station here is the simulator with its output rounded to a step, as the
//! 9263's is, and reporting that step.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::SimConfig;
use hertzforge_sine::service::config::{
    CaptureConfig, ColaConfig, ControlChannel, ControlSet, SineMode, SineTestConfig,
};
use hertzforge_sine::{
    CompositeMode, CompressionPreset, DwellFor, DwellPlan, FeedforwardConfig, LadderConfig,
    NotchGovernorConfig, ProfileRow, RunMode, RunState, RungFor, ServiceError, SineProfile,
    SineService,
};

const FS: f64 = 8_192.0;

/// The simulator, its drive rounded to `step` volts and the step reported.
struct Stepped {
    sim: Box<dyn Backend>,
    step: Option<f64>,
}

impl Backend for Stepped {
    fn caps(&self) -> Caps {
        self.sim.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.sim.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.sim.close()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        self.sim.take_warnings()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.sim.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.sim.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.sim.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.sim.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        self.sim.read_input(out)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        match self.step {
            Some(q) => {
                let rounded: Vec<f32> = drive
                    .iter()
                    .map(|&v| ((f64::from(v) / q).round() * q) as f32)
                    .collect();
                self.sim.write_drive(&rounded)
            }
            None => self.sim.write_drive(drive),
        }
    }
    fn output_space(&mut self) -> Option<usize> {
        self.sim.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.sim.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.sim.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.sim.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.sim.take_stop_drive()
    }
    fn output_step_v(&self) -> Option<f64> {
        self.step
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

/// A 1 g dwell at 400 Hz, off the simulator's 250 Hz resonance, on a ladder of
/// `table_db` from 0 dB with `per_rung_s` a rung.
fn config(table_db: Vec<f64>, per_rung_s: f64) -> SineTestConfig {
    let mut profile = SineProfile::new("flat");
    profile.push(ProfileRow::accel(60.0, 1.0));
    profile.push(ProfileRow::accel(1000.0, 1.0));
    SineTestConfig {
        profile,
        mode: SineMode::Dwell(DwellPlan {
            freq_hz: 400.0,
            for_: DwellFor::Seconds(600.0),
        }),
        control: ControlSet {
            channels: vec![ControlChannel {
                index: 1,
                weight: 1.0,
            }],
            mode: CompositeMode::WeightedAvg,
        },
        limit_profiles: Vec::new(),
        blend_w: 1.0,
        compression: CompressionPreset::Fast,
        tracking_bw: BandwidthMode::Proportional {
            pct: 10.0,
            max_hz: 100.0,
        },
        feedforward: FeedforwardConfig::default(),
        notch: NotchGovernorConfig::default(),
        // The identification's burst must itself be over the step to see the
        // station: -20 dB under the 5 V ceiling is 0.5 V.
        ladder: LadderConfig {
            sysid_level_db: -20.0,
            start_db: 0.0,
            table_db,
            per_rung: RungFor::Seconds(per_rung_s),
            full_for: RungFor::Seconds(600.0),
        },
        sysid_level_db: -20.0,
        coherence_floor: 0.0,
        drive_vpk_ceiling: 5.0,
        drive_vpk_abort: 10.0,
        fault_debounce_ticks: 0,
        kinematic_monitor: false,
        capture: CaptureConfig::default(),
        cola: ColaConfig::default(),
        shaker: None,
        moving_mass: Default::default(),
        review_hold: false,
        control_tick_frames: 64,
        fs_hz: None,
        metadata: Vec::new(),
        law_guards: None,
        control_tick_s: None,
        schedule: Default::default(),
    }
}

fn sim() -> SimConfig {
    SimConfig::new()
        .sample_rate_hz(FS)
        .resonance(250.0, 20.0)
        .noise_level(1e-4)
        .feedthrough(0.35)
        .shared_clock(true)
        .max_output_channels(2)
        .seed(0x51E5_0001)
}

/// The run engaged on the stepped simulator, in `mode`.
fn engaged(k: SineTestConfig, step: Option<f64>, mode: RunMode) -> SineService {
    let sim = sim();
    let seed = sim.seed;
    let mut svc = SineService::new(
        k,
        table(),
        Box::new(Stepped {
            sim: Box::new(sim.build()),
            step,
        }),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        seed,
        None,
    )
    .expect("construction");
    svc.set_run_mode(mode).expect("mode");
    svc.assess_feasibility().expect("no shaker configured");
    svc.arm().expect("arm");
    svc.run_sysid(4096).expect("identification");
    assert!(svc.coherence_gate().expect("gate"), "the gate passes");
    assert_eq!(svc.state(), RunState::Engaged);
    svc
}

fn chunks(svc: &mut SineService, n: usize) {
    for _ in 0..n {
        let r = svc.run_chunk();
        assert!(
            matches!(r, Ok(true)),
            "the run ended: {r:?}, {:?}, trip {:?}",
            svc.state(),
            svc.trip()
        );
    }
}

fn notes(svc: &SineService) -> Vec<String> {
    svc.log()
        .events()
        .iter()
        .filter_map(|e| match &e.kind {
            hertzforge_sine::EventKind::Note { text } => Some(text.clone()),
            _ => None,
        })
        .collect()
}

/// The drive the run settles on at 0 dB with no step reported.
fn settled_drive(k: &SineTestConfig, mode: RunMode) -> f64 {
    let mut svc = engaged(k.clone(), None, mode);
    chunks(&mut svc, 20);
    let d = svc.status().drive_vpk;
    assert!(d > 0.0, "the run drives: {d}");
    d
}

/// A level change whose drive would be under one output step is refused, naming
/// the drive it needs, the step and the level, and the run stays at its level; a
/// change whose drive stays over one step is accepted. Red before: the -30 dB
/// change was taken and the output could not make it.
#[test]
fn a_level_change_under_one_output_step_is_refused_and_the_run_stays() {
    let k = config(vec![-30.0, -20.0, 0.0], 600.0);
    let d = settled_drive(&k, RunMode::Manual);
    // A step between the drives -20 dB and -30 dB need.
    let step = d * 10f64.powf(-25.0 / 20.0);
    let mut svc = engaged(k, Some(step), RunMode::Manual);
    chunks(&mut svc, 20);
    let at = svc.status();
    assert_eq!(at.level_db, 0.0);
    let refused = |r: Result<(), ServiceError>| match r {
        Err(ServiceError::LevelUnderStep(u)) => u,
        other => panic!("not refused for the step: {other:?}"),
    };
    let u = refused(svc.jump_to_level(0));
    assert_eq!((u.from_db, u.to_db, u.scheduled), (0.0, -30.0, false));
    assert_eq!(u.step_v, step);
    let expect = at.drive_vpk * 10f64.powf(-30.0 / 20.0);
    assert!(
        (u.needed_vpk / expect - 1.0).abs() < 1e-9 && u.needed_vpk < step,
        "{u:?} against {expect}"
    );
    let words = ServiceError::LevelUnderStep(u).to_string();
    assert!(
        words.contains("the level change to -30 dB is refused")
            && words.contains("under one step of the output")
            && words.contains("the run stays at 0 dB"),
        "{words}"
    );
    refused(svc.step_level(-30.0));
    assert!(matches!(
        svc.set_level_db(-30.0),
        Err(ServiceError::LevelUnderStep(_))
    ));
    chunks(&mut svc, 4);
    assert_eq!(svc.status().level_db, 0.0, "the run stays at its level");
    // -20 dB needs a drive over one step: taken.
    svc.jump_to_level(1)
        .expect("a level over one step is taken");
    chunks(&mut svc, 4);
    assert_eq!(svc.status().level_db, -20.0);
}

/// A scheduled rung that would move the level down under one output step is
/// refused the same way, logged once, and the run stays on its rung; the
/// identification warns of the rung first. A station that reports no step runs
/// the schedule as before, with no warning.
#[test]
fn a_scheduled_rung_under_one_output_step_is_refused_once_and_the_run_stays() {
    // 0 dB for a quarter second, then -30 dB.
    let k = config(vec![0.0, -30.0], 0.25);
    let d = settled_drive(&config(vec![0.0, -30.0], 600.0), RunMode::Auto);
    let step = d * 10f64.powf(-25.0 / 20.0);
    for (reported, moved) in [(Some(step), false), (None, true)] {
        let mut svc = engaged(k.clone(), reported, RunMode::Auto);
        chunks(&mut svc, 40);
        let level = svc.status().level_db;
        let n = notes(&svc);
        let refusals: Vec<&String> = n
            .iter()
            .filter(|t| t.contains("the schedule's rung at -30 dB is refused"))
            .collect();
        let warned: Vec<&String> = n
            .iter()
            .filter(|t| t.contains("needs about") && t.contains("under one step of the output"))
            .collect();
        if moved {
            assert_eq!(level, -30.0, "no step: the schedule runs as before");
            assert!(refusals.is_empty() && warned.is_empty(), "{n:?}");
        } else {
            assert_eq!(level, 0.0, "the run stays on its rung");
            assert_eq!(refusals.len(), 1, "logged once: {n:?}");
            assert!(
                refusals[0].contains("the run stays at 0 dB"),
                "{}",
                refusals[0]
            );
            assert_eq!(warned.len(), 1, "the -30 dB rung only: {warned:?}");
            assert!(warned[0].contains("rung at -30 dB"), "{}", warned[0]);
        }
    }
}
