//! A stored model in place of the identification of a Mixed Mode run: the check burst,
//! the model held through the run, and the start at level with its comparisons and its
//! way back. The tones come in as they do after an identification.

mod common;
use common::*;
use hertzforge_channel_table::ChannelTable;
use hertzforge_dsp::check_burst::{BurstEnd, CheckBurst, StoredResponse, CHECK_BURST_S};
use hertzforge_hal::Backend;
use hertzforge_hal_sim::{FrfPlant, MatrixStack, PlantModel, SimBackend, SimConfig, C64};
use hertzforge_mixed::{
    MixedConfig, MixedPhase, MixedService, MixedState, MixedTripKind, PartBody,
};
use hertzforge_random::service::config::{LevelSchedule, LimitKind, LimitProfile};
use hertzforge_random::RunMode;

const TABLE: [f64; 4] = [-18.0, -12.0, -6.0, 0.0];

fn setup() -> MixedConfig {
    let mut c = config(vec![floor(0.01), tone("t1", fixed(250.0), 0.8)]);
    c.schedule = LevelSchedule {
        mode: RunMode::Auto,
        start_db: TABLE[0],
        table_db: TABLE.to_vec(),
        dwell_s: vec![6.0],
    };
    c.full_level_duration_s = Some(8.0);
    c.floor_settle_s = 4.0;
    // The structure has an antiresonance in the band.
    c.limits.drive_vpk_ceiling = 200.0;
    c
}

/// One resonance at `f0` Hz, times `gain`.
fn structure(f0: f64, gain: f64) -> PlantModel {
    let (lines, df) = (513, 4.0);
    let mut stack = MatrixStack::zeros(lines, 1, 1);
    for k in 0..lines {
        let q = k as f64 * df / f0;
        let mode = C64::new(1.0, 0.0) / C64::new(1.0 - q * q, q / 8.0);
        stack.set(k, 0, 0, (mode + 0.4) * gain);
    }
    PlantModel::Frf(FrfPlant::new(stack, df))
}

/// The service on a structure, armed: nothing identified and nothing driven.
fn armed(plant: PlantModel, seed: u64, cfg: MixedConfig) -> MixedService {
    armed_with(table(), plant, seed, cfg)
}

fn armed_with(t: ChannelTable, plant: PlantModel, seed: u64, cfg: MixedConfig) -> MixedService {
    armed_on(Box::new(simulated(plant, seed)), t, cfg)
}

fn simulated(plant: PlantModel, seed: u64) -> SimBackend {
    SimConfig::new()
        .sample_rate_hz(FS)
        .plant(plant)
        .noise_level(1e-4)
        .shared_clock(true)
        .seed(seed)
        .max_input_channels(1)
        .max_output_channels(1)
        .build()
}

fn armed_on(backend: Box<dyn Backend>, t: ChannelTable, cfg: MixedConfig) -> MixedService {
    let mut s = MixedService::new(
        cfg,
        t,
        backend,
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap()
    .with_block_frames(BLOCK);
    s.arm().unwrap();
    s
}

/// What a run's own identification of the unchanged structure would be stored as.
fn stored() -> StoredResponse {
    let mut s = armed(structure(300.0, 1.0), 7, setup());
    s.run_sysid(0).unwrap();
    let found = s.identified().expect("kept").clone();
    let (h, coherence) = found.spectra.response(0);
    assert!(!s.model_held());
    // The same response the run controls on, in the same convention.
    let own = &s.frf_complex().unwrap()[0];
    for k in 20..200 {
        let (d, m) = (
            (h[k].0 - own[k].0).hypot(h[k].1 - own[k].1),
            h[k].0.hypot(h[k].1),
        );
        assert!(d < 0.05 * m, "line {k}: {:?} against {:?}", h[k], own[k]);
    }
    StoredResponse {
        channels: found.spectra.channels.clone(),
        h: vec![h],
        coherence: vec![Some(coherence)],
        known: vec![true],
        drive_vrms: found.spectra.drive_rms(s.band()),
    }
}

/// Play the burst to its end; `None` when a protection ended the run.
fn burst(s: &mut MixedService, m: &StoredResponse) -> Option<BurstEnd> {
    s.begin_check_burst(m).expect("begins");
    loop {
        if let Some(end) = s.check_burst_step().expect("plays") {
            return Some(end);
        }
        if s.state() != MixedState::SysId {
            return None;
        }
    }
}

fn recorded(s: &mut MixedService, m: &StoredResponse) -> Box<CheckBurst> {
    match burst(s, m) {
        Some(BurstEnd::Recorded(b)) => b,
        other => panic!("{other:?}"),
    }
}

/// A run on the model, engaged; `at_level` with the start-up shortened.
fn on_model(plant: PlantModel, at_level: bool) -> MixedService {
    on_model_with(setup(), plant, at_level)
}

fn on_model_with(cfg: MixedConfig, plant: PlantModel, at_level: bool) -> MixedService {
    let m = stored();
    let mut s = armed(plant, 11, cfg);
    let b = recorded(&mut s, &m);
    s.adopt_model(&m, &b).expect("taken");
    if at_level {
        s.start_at_level().expect("shortened");
    }
    assert!(s.coherence_gate().unwrap());
    s.proceed_after_review().unwrap();
    s
}

#[test]
fn a_burst_is_never_louder_than_the_model_or_the_identification() {
    let m = stored();
    let c = setup();
    let grms = c.floor().unwrap().breakpoints.grms_of_table().unwrap();
    let level = grms * 10f64.powf(c.identification.sysid_level_db / 20.0);
    // The model measured ten times louder: the identification's level is the most.
    let loud = StoredResponse {
        drive_vrms: 10.0 * m.drive_vrms,
        ..m.clone()
    };
    let mut s = armed(structure(300.0, 1.0), 11, setup());
    let b = recorded(&mut s, &loud);
    let db = 20.0 * (b.response_rms[0] / level).log10();
    assert!(db.abs() < 0.5, "{db:.2} dB from the identification's level");
    assert!(b.seconds >= CHECK_BURST_S && b.spectra.frames >= 16);
    assert!(s.drive_is_zero(), "nothing plays between the bursts");
    // The model measured quieter: its own level is the most.
    let quiet = StoredResponse {
        drive_vrms: 0.25 * m.drive_vrms,
        ..m.clone()
    };
    let b = recorded(&mut s, &quiet);
    assert!((b.drive_rms / quiet.drive_vrms - 1.0).abs() < 0.05);
    // The operator's own limit on the identification's drive bounds it too.
    let mut cfg = setup();
    cfg.identification.pretest_max_vrms = Some(0.1 * m.drive_vrms);
    let mut s = armed(structure(300.0, 1.0), 11, cfg);
    let b = recorded(&mut s, &m);
    assert!(b.drive_rms < 0.105 * m.drive_vrms);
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
    let c = setup();
    let grms = c.floor().unwrap().breakpoints.grms_of_table().unwrap();
    let mut low = setup();
    low.schedule.table_db = vec![-40.0, -30.0];
    low.schedule.start_db = -40.0;
    let mut limited = setup();
    // 30 dB under the background on every line.
    limited.limits.limit_profiles = vec![LimitProfile {
        channel_index: c.control.channels[0].channel_index,
        kind: LimitKind::Response,
        resp_ceiling: vec![1e-5; 4096],
    }];
    let mut s = armed(structure(300.0, 1.0), 11, low);
    let b = recorded(&mut s, &m);
    let db = 20.0 * (b.response_rms[0] / grms).log10();
    assert!((db + 30.0).abs() < 0.5, "{db:.2} dB from full level");
    assert!(b.response_peak[0] > 3.0 * b.response_rms[0]);
    let mut s = armed(structure(300.0, 1.0), 11, limited);
    let b = recorded(&mut s, &m);
    let worst = worst_line_db(&b, 1e-5);
    assert!((-3.0..0.0).contains(&worst), "{worst:.2} dB from the limit");
    assert!(b.response_rms[0] < grms * 10f64.powf(-30.0 / 20.0));
}

#[test]
fn a_response_far_over_the_prediction_ends_the_burst_at_its_first_step() {
    let m = stored();
    let mut s = armed(structure(300.0, 5.0), 11, setup());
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
    assert_eq!((channel_index, step_db), (0, -20.0));
    assert!(measured_rms > 3.2 * predicted_rms);
    assert!(!s.model_held() && s.drive_is_zero());
}

#[test]
fn a_protection_ends_the_run_during_a_burst() {
    let m = stored();
    let mut t = table();
    t.channels[0].abort.velocity_ips = Some(0.01);
    let mut s = armed_with(t, structure(300.0, 1.0), 11, setup());
    assert!(burst(&mut s, &m).is_none());
    assert_eq!(s.state(), MixedState::Aborted);
    assert!(matches!(
        s.trip().map(|t| &t.kind),
        Some(MixedTripKind::Kinematic {
            channel_index: 0,
            ..
        })
    ));
    assert!(s.begin_check_burst(&m).is_err());
}

#[test]
fn a_stop_ends_the_burst() {
    let m = stored();
    let mut s = armed(structure(300.0, 1.0), 11, setup());
    s.begin_check_burst(&m).unwrap();
    s.sysid_cancel_flag()
        .store(true, std::sync::atomic::Ordering::SeqCst);
    assert!(s.check_burst_step().is_err());
    assert!(s.drive_is_zero() && !s.model_held());
}

/// A stop, or a station that is gone, at any moment after a limit was reached, while the noise
/// comes down, ends the same burst with the same reading.
#[test]
fn a_stop_after_a_limit_was_reached_does_not_take_its_reading() {
    let m = stored();
    let limited = |stop_at: Option<f64>, gone: bool| {
        let mut cfg = setup();
        cfg.limits.limit_profiles = vec![LimitProfile {
            channel_index: cfg.control.channels[0].channel_index,
            kind: LimitKind::Response,
            resp_ceiling: vec![1e-5; 4096],
        }];
        let (tapped, taps) = Tapped::new(simulated(structure(300.0, 3.0), 11), None);
        let mut s = armed_on(Box::new(tapped), table(), cfg);
        let last = std::sync::Arc::new(std::sync::Mutex::new(0.0f64));
        let (seen, cancel) = (last.clone(), s.sysid_cancel_flag());
        s.set_burst_pacer(Box::new(move |t| {
            *seen.lock().unwrap() = t;
            if stop_at.is_some_and(|at| t >= at) && gone {
                taps.gone_at.store(1, std::sync::atomic::Ordering::Relaxed);
            } else if stop_at.is_some_and(|at| t >= at) {
                cancel.store(true, std::sync::atomic::Ordering::SeqCst);
            }
        }));
        let end = burst(&mut s, &m);
        let t = *last.lock().unwrap();
        let aborted = s.state() == MixedState::Aborted;
        assert_eq!(aborted, gone && stop_at.is_some(), "{:?}", s.state());
        (end, t)
    };
    let (Some(BurstEnd::LimitReached { response_rms, .. }), over) = limited(None, false) else {
        panic!("the limit is reached");
    };
    for (gone, back) in [
        (false, 0.0),
        (false, 0.05),
        (false, 0.1),
        (false, 0.2),
        (true, 0.1),
        (true, 0.2),
    ] {
        let (end, _) = limited(Some(over - back), gone);
        let Some(BurstEnd::LimitReached {
            response_rms: r, ..
        }) = end
        else {
            panic!("the reading is lost {back} s before the drive is at zero, gone: {gone}");
        };
        assert_eq!(r, response_rms);
    }
}

#[test]
fn a_held_model_is_not_changed_by_the_run_and_the_tone_comes_in_as_ever() {
    let m = stored();
    let mut s = on_model(structure(300.0, 1.0), false);
    assert!(s.model_held() && s.identified().is_none());
    assert_eq!(s.live_status().phase, MixedPhase::FloorOnly);
    while s.run_chunk().unwrap() {}
    assert!(s.trip().is_none(), "{:?}", s.trip());
    assert_eq!(s.frf_complex().unwrap()[0][20..200], m.h[0][20..200]);
    assert!(s.start_checks().is_empty() && !s.starts_at_level());
    let r = s.report_data();
    let tone = r.parts.iter().find(|p| p.id == "t1").unwrap();
    assert!(tone.error_db.unwrap().abs() < 1.0, "{tone:?}");
}

#[test]
fn a_burst_after_a_run_plays_none_of_the_runs_tones() {
    let m = stored();
    let mut s = on_model(structure(300.0, 1.0), false);
    while s.run_chunk().unwrap() {}
    assert_eq!(s.state(), MixedState::Stopped);
    let b = recorded(&mut s, &m);
    let before = recorded(&mut armed(structure(300.0, 1.0), 11, setup()), &m);
    let (after, before) = (b.response_rms[0], before.response_rms[0]);
    assert!(
        (after / before - 1.0).abs() < 0.1,
        "{after} against {before}"
    );
}

/// The burst's first step after a run that completed comes up from nothing, as quiet as a
/// fresh run's: none of the drive the run ended on is left in it.
#[test]
fn a_burst_after_a_run_starts_from_zero_drive() {
    let m = stored();
    let backend = simulated(structure(300.0, 1.0), 11);
    let (tapped, taps) = Tapped::new(backend, None);
    let mut s = armed_on(Box::new(tapped), table(), setup());
    let played = |s: &mut MixedService| {
        taps.drive.lock().unwrap().clear();
        let b = recorded(s, &m);
        (taps.drive.lock().unwrap().clone(), b)
    };
    let (before, b) = played(&mut s);
    s.adopt_model(&m, &b).unwrap();
    assert!(s.coherence_gate().unwrap());
    s.proceed_after_review().unwrap();
    while s.run_chunk().unwrap() {}
    assert_eq!(s.state(), MixedState::Stopped);
    assert!(s.drive_is_zero());
    let (after, _) = played(&mut s);
    let peak = |of: &[f32]| of.iter().fold(0.0f32, |p, v| p.max(v.abs()));
    // The ramp up of the first step, a quarter of a second, in tenths.
    let tenth = (0.025 * FS) as usize;
    for (k, (a, b)) in after
        .chunks(tenth)
        .zip(before.chunks(tenth))
        .take(10)
        .enumerate()
    {
        println!("{k}: {} V after, {} V before", peak(a), peak(b));
    }
    assert!(peak(&after[..tenth]) < 0.25 * peak(&after[..10 * tenth]));
    let (a, b) = (peak(&after[..10 * tenth]), peak(&before[..10 * tenth]));
    assert!(b > 0.0 && a < 1.5 * b, "{a} V against {b} V");
}

#[test]
fn a_start_at_level_compares_twice_before_full_level_counts() {
    let mut s = on_model(structure(300.0, 1.0), true);
    let mut most = f64::MIN;
    while s.run_chunk().unwrap() {
        let st = s.live_status();
        if s.start_checks().is_empty() {
            assert_eq!(st.phase, MixedPhase::FloorOnly, "the parts wait for it");
            most = most.max(st.level_db);
        }
        if s.state() == MixedState::FullLevel {
            assert_eq!(s.start_checks().len(), 2, "both comparisons came first");
        }
    }
    assert!(s.trip().is_none(), "{:?}", s.trip());
    assert!(most <= -6.0 + 1e-6, "{most} dB before the first comparison");
    let checks = s.start_checks();
    assert_eq!(checks.len(), 2, "{checks:?}");
    assert_eq!((checks[0].level_db, checks[1].level_db), (-6.0, 0.0));
    assert!(checks.iter().all(|c| c.passed), "{checks:?}");
    assert!(s.starts_at_level());
}

#[test]
fn a_start_at_level_that_fails_never_raises_the_level_and_climbs_the_own_schedule() {
    // 4 dB more than the model: every line is out at the first comparison. The tone
    // starts from the same response, so its own abort limit is wide open here.
    let mut c = setup();
    if let PartBody::Tone(t) = &mut c.parts[1].body {
        t.abort_db = (9.0, 9.0);
    }
    let mut s = on_model_with(c, structure(300.0, 1.6), true);
    while s.start_checks().is_empty() {
        assert!(s.run_chunk().unwrap(), "{:?}", s.trip());
        assert!(s.live_status().level_db <= -6.0 + 1e-6);
    }
    assert!(!s.start_checks()[0].passed && s.start_checks()[0].lines_out > 0.9);
    assert!(!s.starts_at_level());
    // Back at the own start level before the tone comes in, and up from there.
    let mut seen = Vec::new();
    while s.run_chunk().unwrap() {
        let st = s.live_status();
        if st.phase == MixedPhase::PartsRampingIn {
            assert!((st.level_db - TABLE[0]).abs() < 0.1, "{} dB", st.level_db);
        }
        if st.phase == MixedPhase::Running {
            seen.push(st.level_db);
        }
    }
    assert!(s.trip().is_none(), "{:?}", s.trip());
    assert_eq!(s.start_checks().len(), 1, "nothing more is compared");
    assert!(seen.iter().any(|l| (l - TABLE[1]).abs() < 0.1));
    assert!(seen.iter().any(|l| l.abs() < 0.1));
}

#[test]
fn taking_the_level_over_puts_the_own_schedule_back() {
    let mut s = on_model(structure(300.0, 1.0), true);
    assert!(s.run_chunk().unwrap());
    s.set_run_mode(RunMode::Manual).unwrap();
    assert!(!s.starts_at_level());
    // The level does not move, and the schedule is where the level is.
    while s.live_status().phase != MixedPhase::Running {
        assert!(s.run_chunk().unwrap());
    }
    assert!(run_for(&mut s, 10.0));
    let st = s.live_status();
    assert!((st.level_db + 6.0).abs() < 0.1, "{} dB", st.level_db);
    assert_eq!(s.state(), MixedState::Engaged);
    assert!(s.start_checks().is_empty());
}

#[test]
fn only_a_run_on_a_model_with_an_automatic_schedule_starts_at_level() {
    let mut s = armed(structure(300.0, 1.0), 11, setup());
    assert!(s.start_at_level().is_err());
    s.run_sysid(0).unwrap();
    assert!(s.start_at_level().is_err(), "it identified");

    let m = stored();
    let mut cfg = setup();
    cfg.schedule.mode = RunMode::Manual;
    let mut s = armed(structure(300.0, 1.0), 11, cfg);
    let b = recorded(&mut s, &m);
    let mut other = m.clone();
    other.channels = vec![3];
    assert!(s.adopt_model(&other, &b).is_err());
    s.adopt_model(&m, &b).unwrap();
    assert!(s.start_at_level().is_err());
}

#[test]
fn an_input_overload_ends_the_run_during_a_burst_and_is_named() {
    let m = stored();
    let mut t = table();
    t.channels[0].range_max = 0.5;
    let mut s = armed_with(t, structure(300.0, 1.0), 11, setup());
    assert!(burst(&mut s, &m).is_none());
    assert_eq!(s.state(), MixedState::Aborted);
    assert!(matches!(
        s.trip().map(|t| &t.kind),
        Some(MixedTripKind::Overload { channel_index: 0 })
    ));
}
