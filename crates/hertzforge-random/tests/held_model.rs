//! A stored model in place of the identification: the check burst, the model held
//! through the run, and the start at level with its comparisons and its way back.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::{FrfPlant, MatrixStack, PlantModel, SimBackend, SimConfig, C64};
use hertzforge_random::service::config::{
    LevelSchedule, LimitKind, LimitProfile, RandomTestConfig, RunMode,
};
use hertzforge_random::service::held::{BurstEnd, CheckBurst, StoredResponse, CHECK_BURST_S};
use hertzforge_random::service::report::RunState;
use hertzforge_random::service::RandomService;
use hertzforge_random::{LoopConfig, TripKind};
use std::sync::{Arc, Mutex};

const TABLE: [f64; 4] = [-18.0, -12.0, -6.0, 0.0];

fn loop_cfg() -> LoopConfig {
    let mut lc = LoopConfig::demo_default();
    lc.fs_hz = 2048.0;
    lc.nfft = 1024;
    lc.blocks_per_window = 4;
    lc.band_lo_hz = 20.0;
    lc.band_hi_hz = 500.0;
    lc
}

/// One resonance at `f0` Hz, times `gain`.
fn structure(f0: f64, gain: f64) -> FrfPlant {
    let lc = loop_cfg();
    let mut stack = MatrixStack::zeros(lc.nbins(), 1, 1);
    for k in 0..lc.nbins() {
        let q = k as f64 * lc.df() / f0;
        let mode = C64::new(1.0, 0.0) / C64::new(1.0 - q * q, q / 8.0);
        stack.set(k, 0, 0, (mode + 0.4) * gain);
    }
    FrfPlant::new(stack, lc.df())
}

fn config() -> RandomTestConfig {
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(20.0, 1e-3));
    bt.push(BreakpointRow::psd(500.0, 1e-3));
    let mut cfg = RandomTestConfig::siso(bt, 1);
    cfg.schedule = LevelSchedule {
        mode: RunMode::Auto,
        start_db: TABLE[0],
        table_db: TABLE.to_vec(),
        dwell_s: vec![8.0, 8.0, 8.0],
    };
    cfg.full_level_duration_s = 16.0;
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.pretest_reference_db = Some(-20.0);
    cfg.pretest_max_vrms = Some(5.0);
    cfg
}

/// The Sim, with every accepted drive sample recorded in order.
struct DriveTap {
    inner: SimBackend,
    drive: Arc<Mutex<Vec<f32>>>,
}

impl Backend for DriveTap {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        self.inner.take_warnings()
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
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        self.inner.read_input(out)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let n = self.inner.write_drive(drive)?;
        self.drive.lock().unwrap().extend_from_slice(&drive[..n]);
        Ok(n)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
}

/// The service on a structure, armed: nothing identified and nothing driven.
fn armed(plant: FrfPlant, seed: u64, cfg: RandomTestConfig) -> RandomService {
    armed_and_tapped(plant, seed, cfg).0
}

/// [`armed`], with every sample of drive the station takes.
fn armed_and_tapped(
    plant: FrfPlant,
    seed: u64,
    cfg: RandomTestConfig,
) -> (RandomService, Arc<Mutex<Vec<f32>>>) {
    let lc = loop_cfg();
    let mut t = ChannelTable::new();
    let mut control = Channel::new(1);
    control.role = ChannelRole::Control;
    control.units = Units::AccelG;
    control.range_max = 1000.0;
    let mut drive = Channel::new(2);
    drive.role = ChannelRole::Drive;
    drive.units = Units::VoltageV;
    t.channels.extend([control, drive]);
    let backend = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .plant(PlantModel::Frf(plant))
        .noise_level(2e-4)
        .shared_clock(true)
        .seed(seed)
        .max_input_channels(1)
        .max_output_channels(1)
        .build();
    let drive = Arc::new(Mutex::new(Vec::new()));
    let backend = DriveTap {
        inner: backend,
        drive: drive.clone(),
    };
    let mut s = RandomService::new(
        cfg,
        t,
        lc,
        Box::new(backend),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-held-model")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    assert_eq!(s.state(), RunState::SysId);
    (s, drive)
}

/// What a run's own identification of the unchanged structure would be stored as.
fn stored() -> StoredResponse {
    let mut s = armed(structure(150.0, 1.0), 7, config());
    s.run_sysid(8).expect("sysid");
    let found = s.identified().expect("kept").clone();
    let (h, coherence) = found.spectra.response(0);
    assert!(!s.model_held());
    StoredResponse {
        channels: found.spectra.channels.clone(),
        h: vec![h],
        coherence: vec![Some(coherence)],
        known: vec![true],
        drive_vrms: found.spectra.drive_rms(s.band()),
    }
}

/// Play the burst to its end; `None` when a protection ended the run.
fn burst(s: &mut RandomService, m: &StoredResponse) -> Option<BurstEnd> {
    s.begin_check_burst(m).expect("begins");
    while s.check_burst_running() {
        if let Some(end) = s.check_burst_step().expect("plays") {
            return Some(end);
        }
    }
    None
}

fn recorded(s: &mut RandomService, m: &StoredResponse) -> Box<CheckBurst> {
    match burst(s, m) {
        Some(BurstEnd::Recorded(b)) => b,
        other => panic!("{other:?}"),
    }
}

/// A run on the model, engaged; `at_level` with the start-up shortened.
fn on_model(plant: FrfPlant, at_level: bool) -> RandomService {
    on(&stored(), plant, at_level)
}

fn on(m: &StoredResponse, plant: FrfPlant, at_level: bool) -> RandomService {
    let mut s = armed(plant, 11, config());
    let b = recorded(&mut s, m);
    s.adopt_model(m, &b).expect("taken");
    if at_level {
        s.start_at_level().expect("shortened");
    }
    assert!(s.coherence_gate().expect("gate"));
    assert_eq!(s.state(), RunState::Engaged);
    s
}

#[test]
fn a_burst_is_never_louder_than_the_model_or_the_identification() {
    let m = stored();
    let level = config_level();
    // The model measured ten times louder: the identification's level is the most.
    let loud = StoredResponse {
        drive_vrms: 10.0 * m.drive_vrms,
        ..m.clone()
    };
    let mut s = armed(structure(150.0, 1.0), 11, config());
    let b = recorded(&mut s, &loud);
    let db = 20.0 * (b.response_rms[0] / level).log10();
    assert!(db.abs() < 0.5, "{db:.2} dB from the identification's level");
    assert!(b.seconds >= CHECK_BURST_S && b.spectra.frames >= 16);
    // The model measured quieter: its own level is the most.
    let quiet = StoredResponse {
        drive_vrms: 0.25 * m.drive_vrms,
        ..m.clone()
    };
    let mut s = armed(structure(150.0, 1.0), 11, config());
    let b = recorded(&mut s, &quiet);
    assert!((b.drive_rms / quiet.drive_vrms - 1.0).abs() < 0.05);
    // The operator's own limit on the identification's drive bounds it too.
    let mut cfg = config();
    cfg.pretest_max_vrms = Some(0.1 * m.drive_vrms);
    let mut s = armed(structure(150.0, 1.0), 11, cfg);
    let b = recorded(&mut s, &m);
    assert!(b.drive_rms < 0.105 * m.drive_vrms);
}

/// The control's rms at the identification level.
fn config_level() -> f64 {
    let s = armed(structure(150.0, 1.0), 11, config());
    s.status().target_grms / 10f64.powf(s.schedule_level_db() / 20.0) * 0.1
}

/// The recorded response's worst line against a flat `ceiling`, dB of power.
fn worst_line_db(b: &CheckBurst, ceiling: f64) -> f64 {
    let s = &b.spectra;
    let worst = (s.auto.iter().step_by(s.channels.len())).fold(0.0, |m: f64, p| m.max(*p));
    10.0 * (worst / ceiling).log10()
}

/// A test that ends under the identification's level holds the burst down with it, and so
/// does a channel limit: that one by its worst line, where the burst would be cut.
#[test]
fn a_burst_is_never_louder_than_the_test_at_full_level() {
    let m = stored();
    let level = config_level();
    let mut low = config();
    low.schedule.table_db = vec![-40.0, -30.0];
    low.schedule.dwell_s = vec![8.0];
    low.schedule.start_db = -40.0;
    let mut limited = config();
    // 30 dB under the reference on every line.
    limited.limit_profiles = vec![LimitProfile {
        channel_index: 1,
        kind: LimitKind::Response,
        resp_ceiling: vec![1e-6; loop_cfg().nbins()],
    }];
    let mut s = armed(structure(150.0, 1.0), 11, low);
    let b = recorded(&mut s, &m);
    let db = 20.0 * (b.response_rms[0] / level).log10();
    assert!(
        (db + 10.0).abs() < 0.5,
        "{db:.2} dB from the identification's level"
    );
    assert!(b.response_peak[0] > 3.0 * b.response_rms[0]);
    let mut s = armed(structure(150.0, 1.0), 11, limited);
    let b = recorded(&mut s, &m);
    let worst = worst_line_db(&b, 1e-6);
    assert!((-3.0..0.0).contains(&worst), "{worst:.2} dB from the limit");
    assert!(b.response_rms[0] < level * 10f64.powf(-10.0 / 20.0));
}

#[test]
fn a_response_far_over_the_prediction_ends_the_burst_at_its_first_step() {
    let m = stored();
    let mut s = armed(structure(150.0, 5.0), 11, config());
    let Some(BurstEnd::OverPrediction {
        channel_index,
        measured_rms,
        predicted_rms,
        step_db,
        ..
    }) = burst(&mut s, &m)
    else {
        panic!("a response 14 dB over the prediction was played on")
    };
    assert_eq!((channel_index, step_db), (1, -20.0));
    assert!(measured_rms > 3.2 * predicted_rms);
    // The run is where it was, and nothing was taken.
    assert_eq!(s.state(), RunState::SysId);
    assert!(!s.model_held());
}

#[test]
fn a_protection_ends_the_run_during_a_burst() {
    let m = stored();
    let mut cfg = config();
    cfg.drive_abort_vrms = Some(0.05 * m.drive_vrms);
    let mut s = armed(structure(150.0, 1.0), 11, cfg);
    assert!(burst(&mut s, &m).is_none());
    assert_eq!(s.state(), RunState::Aborted);
    assert!(matches!(
        s.trip().map(|t| &t.kind),
        Some(TripKind::DriveVrms { .. })
    ));
    assert!(s.begin_check_burst(&m).is_err());
}

#[test]
fn a_held_model_is_not_changed_by_the_run() {
    // Ten lines the model says little of: they are held at the start, and trusted again
    // once the run's own level shows them, which does not change the model's gain.
    let mut m = stored();
    let doubted = 100..110;
    m.coherence[0].as_mut().unwrap()[doubted.clone()].fill(0.1);
    let mut s = on(&m, structure(150.0, 1.0), false);
    assert!(s.model_held() && s.identified().is_none());
    assert_eq!(s.untrusted_lines(), doubted.collect::<Vec<_>>());
    assert_eq!(s.commanded_level_db(), TABLE[0], "the test's own schedule");
    while s.loop_tick().expect("tick") {}
    assert!(s.trip().is_none() && s.schedule_complete());
    assert!(!s.trust_released_lines().is_empty());
    let gain = s.frf_mag2().to_vec();
    let (lo, hi) = s.band();
    for k in lo..hi {
        let h = m.h[0][k];
        assert!(
            (gain[k] / (h.0 * h.0 + h.1 * h.1) - 1.0).abs() < 1e-9,
            "{k}"
        );
    }
    assert!(s.start_checks().is_empty() && !s.starts_at_level());
}

/// A run ends with its shutdown ramp, 40 dB down, and the station stops there. The burst
/// starts it again and comes up from nothing.
#[test]
fn a_burst_after_a_run_starts_from_zero_drive() {
    let m = stored();
    let mut cfg = config();
    cfg.shutdown_ramp_s = 3.0;
    let (mut s, drive) = armed_and_tapped(structure(150.0, 1.0), 11, cfg);
    let b = recorded(&mut s, &m);
    s.adopt_model(&m, &b).expect("taken");
    assert!(s.coherence_gate().expect("gate"));
    drive.lock().unwrap().clear();
    while s.loop_tick().expect("tick") {}
    assert_eq!(s.state(), RunState::Stopped);
    let run = std::mem::take(&mut *drive.lock().unwrap());
    s.begin_check_burst(&m).expect("begins");
    s.check_burst_step().expect("plays");
    let after = drive.lock().unwrap().clone();
    let peak = |of: &[f32]| of.iter().fold(0.0f32, |p, v| p.max(v.abs()));
    let (last, first) = (peak(&run[run.len() - 16..]), peak(&after[..4]));
    println!("{last} V, then {first} V, up to {} V", peak(&after));
    assert!(last < 0.01 * peak(&run), "the run ends at {last} V");
    assert!(first < 0.05 * peak(&after), "the burst starts at {first} V");
}

#[test]
fn a_burst_after_a_run_starts_as_quietly_as_one_before_it() {
    let m = stored();
    let (mut s, drive) = armed_and_tapped(structure(150.0, 1.0), 11, config());
    let peak = |of: &[f32]| of.iter().fold(0.0f32, |p, v| p.max(v.abs()));
    let first = |s: &mut RandomService| {
        drive.lock().unwrap().clear();
        s.begin_check_burst(&m).expect("begins");
        assert!(s.check_burst_step().expect("plays").is_none());
        let of = drive.lock().unwrap().clone();
        loop {
            match s.check_burst_step().expect("plays") {
                Some(BurstEnd::Recorded(b)) => return (peak(&of), b),
                None => {}
                other => panic!("{other:?}"),
            }
        }
    };
    let (before, b) = first(&mut s);
    s.adopt_model(&m, &b).expect("taken");
    assert!(s.coherence_gate().expect("gate"));
    while s.loop_tick().expect("tick") {}
    let (after, _) = first(&mut s);
    assert!(
        before > 0.0 && after < 1.5 * before,
        "{after} V against {before} V"
    );
}

#[test]
fn a_start_at_level_compares_twice_before_full_level_counts() {
    let mut s = on_model(structure(150.0, 1.0), true);
    let mut levels = vec![s.commanded_level_db()];
    loop {
        let more = s.loop_tick().expect("tick");
        if s.state() == RunState::FullLevel {
            assert_eq!(s.start_checks().len(), 2, "both comparisons came first");
        }
        if !more {
            break;
        }
        if levels.last() != Some(&s.commanded_level_db()) {
            levels.push(s.commanded_level_db());
        }
    }
    assert_eq!(levels[..2], [-6.0, 0.0]);
    let checks = s.start_checks();
    assert_eq!((checks[0].level_db, checks[1].level_db), (-6.0, 0.0));
    assert!(checks.iter().all(|c| c.passed && c.lines_out <= 0.03));
    assert!(s.starts_at_level() && s.schedule_complete());
}

#[test]
fn a_start_at_level_that_fails_never_raises_the_level_and_climbs_the_own_schedule() {
    // 4 dB more than the model: every line is out at the first comparison.
    let mut s = on_model(structure(150.0, 1.6), true);
    let mut before = s.commanded_level_db();
    assert_eq!(before, -6.0);
    while s.start_checks().is_empty() {
        assert!(s.loop_tick().expect("tick"), "{:?}", s.trip());
        assert!(s.commanded_level_db() <= before);
        before = s.commanded_level_db();
    }
    assert!(!s.start_checks()[0].passed && s.start_checks()[0].lines_out > 0.9);
    assert!(!s.starts_at_level());
    assert_eq!(s.commanded_level_db(), -6.0);
    assert_eq!(s.config().schedule.table_db, TABLE);
    assert_eq!(s.state(), RunState::Engaged);
    while s.loop_tick().expect("tick") {}
    assert_eq!(s.start_checks().len(), 1, "nothing more is compared");
    assert!(s.schedule_complete());
}

#[test]
fn taking_the_level_over_puts_the_own_schedule_back() {
    let mut s = on_model(structure(150.0, 1.0), true);
    assert!(s.loop_tick().expect("tick"));
    s.set_run_mode(RunMode::Manual).expect("manual");
    assert_eq!(s.commanded_level_db(), -6.0, "the level does not move");
    assert_eq!(s.config().schedule.table_db, TABLE);
    assert!(!s.starts_at_level());
    assert_eq!(s.jump_to_table_level(1).expect("a rung"), -12.0);
}

#[test]
fn only_a_run_on_a_model_with_an_automatic_schedule_starts_at_level() {
    let mut s = armed(structure(150.0, 1.0), 11, config());
    assert!(s.start_at_level().is_err());
    s.run_sysid(4).expect("sysid");
    assert!(s.start_at_level().is_err(), "it identified");

    let mut cfg = config();
    cfg.schedule.mode = RunMode::Manual;
    let mut s = armed(structure(150.0, 1.0), 11, cfg);
    let m = stored();
    let b = recorded(&mut s, &m);
    // A model of other lines or channels is not taken.
    let mut other = m.clone();
    other.channels = vec![3];
    assert!(s.adopt_model(&other, &b).is_err());
    s.adopt_model(&m, &b).expect("taken");
    assert!(s.start_at_level().is_err());
}
