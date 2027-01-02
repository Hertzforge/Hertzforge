//! The rest of the guards, each shown to trip, on the lagged resonant plant of
//! `common`: the kinematic monitor (and its switch), input overload, the random
//! part's rms ceiling and abort, the floor's rms and line aborts, a band's abort
//! naming the band, limit channels lowering the random part only and their own
//! abort catching a tone, a floor law fault ending in the controlled stop, and
//! the engine's health counters.

mod common;
use common::*;
use hertzforge_mixed::{
    MixedConfig, MixedLawFactories, MixedOutcome, MixedPhase, MixedService, MixedState,
    MixedTripKind,
};
use hertzforge_random::{
    ControlError, ControlLaw, LawFault, LawSetup, LevelCommand, LimitKind, LimitProfile,
    LoopDiagnostics, LoopInputs, LoopOutputs,
};
use std::sync::Arc;

fn quick(mut c: MixedConfig) -> MixedConfig {
    c.soft_start_db = 0.0;
    c.floor_settle_s = 3.0;
    c
}

fn build(c: MixedConfig, table: hertzforge_channel_table::ChannelTable) -> MixedService {
    let mut s = MixedService::new(
        c,
        table,
        station(DELAY),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap()
    .with_block_frames(BLOCK);
    s.arm().unwrap();
    s.run_sysid(0).unwrap();
    assert!(s.coherence_gate().unwrap());
    s.proceed_after_review().unwrap();
    s
}

fn kind(s: &MixedService) -> Option<MixedTripKind> {
    s.trip().map(|t| t.kind.clone())
}

/// A 3 g tone at 60 Hz moves the control point at about 3 in/s; a 2.8 in/s
/// velocity abort on the channel ends the run on the velocity axis. (With the
/// core's own monitor switched off, the engine's raw-sample watchdog still
/// trips on the same axis: the raw-sample protection cannot be switched off.)
#[test]
fn a_velocity_limit_on_the_raw_samples_ends_the_run() {
    let mut t = table();
    t.channels[0].abort.velocity_ips = Some(2.8);
    let mut c = quick(config(vec![floor(0.01), tone("t1", fixed(60.0), 3.0)]));
    // Identified at its -12 dB on this floor (0.78 g rms, flat down to 20 Hz)
    // the control point's own velocity peaks reach about 2.8 in/s: the
    // identification is held 8 dB further down so the trip is the tone's.
    c.identification.sysid_level_db = -20.0;
    for on in [true, false] {
        let mut c = c.clone();
        c.limits.kinematic_monitor = on;
        let mut s = build(c, t.clone());
        run_for(&mut s, 15.0);
        assert!(
            matches!(kind(&s), Some(MixedTripKind::Kinematic { ref axis, .. }) if axis == "velocity"),
            "{:?}",
            s.trip()
        );
        assert_eq!(s.state(), MixedState::Aborted);
    }
}

#[test]
fn a_control_channel_overload_ends_the_run_naming_the_channel() {
    let mut t = table();
    t.channels[0].range_max = 5.0;
    let c = quick(config(vec![floor(0.01), tone("t1", fixed(250.0), 6.0)]));
    let mut s = build(c, t);
    run_for(&mut s, 15.0);
    assert_eq!(kind(&s), Some(MixedTripKind::Overload { channel_index: 0 }));
}

/// An overload on a channel the loop does not steer by (a monitor) latches its
/// indicator and the run goes on.
#[test]
fn a_monitor_channel_overload_latches_and_the_run_goes_on() {
    let mut t = table();
    let mut m = hertzforge_channel_table::Channel::new(2);
    m.role = hertzforge_channel_table::ChannelRole::Monitor;
    m.units = hertzforge_channel_table::Units::AccelG;
    m.range_max = 0.5;
    t.channels.push(m);
    let c = quick(config(vec![floor(0.01), tone("t1", fixed(250.0), 2.0)]));
    let sim = hertzforge_hal_sim::SimConfig::new()
        .sample_rate_hz(FS)
        .resonance(FN, Q)
        .feedthrough(1.0)
        .noise_level(1e-4)
        .transport_delay_samples(DELAY)
        .shared_clock(true)
        .max_input_channels(2)
        .seed(5)
        .build();
    let mut s = MixedService::new(
        c,
        t,
        Box::new(sim),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap()
    .with_block_frames(BLOCK);
    s.arm().unwrap();
    s.run_sysid(0).unwrap();
    assert!(s.coherence_gate().unwrap());
    s.proceed_after_review().unwrap();
    assert!(run_for(&mut s, 10.0), "{:?}", s.trip());
    assert_eq!(s.live_status().overloads, vec![2]);
}

#[test]
fn the_random_part_is_held_to_its_rms_ceiling_and_ends_the_run_at_its_abort() {
    // The floor wants about 1.1 V rms at the plant's gain here.
    let mut c = quick(config(vec![floor(0.01)]));
    c.limits.drive_ceiling_vrms = Some(0.5);
    c.limits.max_lines_out = usize::MAX;
    c.floor().unwrap();
    let mut s = build(c, table());
    run_for(&mut s, 6.0);
    let v = s.live_status().totals.drive_vrms;
    eprintln!("random part held to {v:.3} V rms under a 0.5 V ceiling");
    assert!(v <= 0.5 * 1.05 && v > 0.4, "{v}");
    let mut c = quick(config(vec![floor(0.01)]));
    c.limits.drive_abort_vrms = Some(0.5);
    let mut s = build(c, table());
    run_for(&mut s, 6.0);
    assert!(
        matches!(kind(&s), Some(MixedTripKind::RandomVrms { .. })),
        "{:?}",
        s.trip()
    );
}

#[test]
fn the_floor_rms_and_line_aborts_trip() {
    let mut c = quick(config(vec![floor(0.01)]));
    if let hertzforge_mixed::PartBody::Floor(f) = &mut c.parts[0].body {
        f.abort_db = (0.02, 0.02);
    }
    c.limits.max_lines_out = usize::MAX;
    let mut s = build(c, table());
    run_for(&mut s, 20.0);
    assert!(
        matches!(kind(&s), Some(MixedTripKind::FloorRmsAbort { .. })),
        "{:?}",
        s.trip()
    );
    let mut c = quick(config(vec![floor(0.01)]));
    if let hertzforge_mixed::PartBody::Floor(f) = &mut c.parts[0].body {
        f.abort_db = (1.0, 1.0);
    }
    c.limits.max_lines_out = 0;
    let mut s = build(c, table());
    run_for(&mut s, 20.0);
    assert!(
        matches!(kind(&s), Some(MixedTripKind::FloorAbort { .. })),
        "{:?}",
        s.trip()
    );
}

/// A limit channel (the control point itself) with a ceiling under a band's
/// lines: the notch lowers the band, never the floor beside it; the band then
/// reads low and its abort names it.
#[test]
fn a_limit_channel_lowers_the_random_part_and_a_starved_band_aborts_by_name() {
    let mut c = quick(config(vec![
        floor(0.01),
        band("b1", fixed(600.0), 0.2, 40.0),
    ]));
    let lines = 513;
    let mut ceiling = vec![f64::INFINITY; lines];
    for (k, c) in ceiling.iter_mut().enumerate() {
        let f = k as f64 * 4.0;
        if (585.0..=615.0).contains(&f) {
            *c = 0.02;
        }
    }
    c.limits.limit_profiles = vec![LimitProfile {
        channel_index: 0,
        kind: LimitKind::Response,
        resp_ceiling: ceiling,
    }];
    let mut s = build(c, table());
    let (mut limited, mut shown) = (false, Vec::new());
    for _ in 0..80 {
        if !run_for(&mut s, 0.5) {
            break;
        }
        let st = s.live_status();
        limited |= st.parts[0].limiting;
        // the display names the channel on the lines it holds, at its limit, and on no other
        let d = s.display();
        for (k, (by, e)) in d.held_by.iter().zip(&d.held_error_db).enumerate() {
            assert!(
                by.is_none() || (*by == Some(0) && (584..=616).contains(&(k * 4))),
                "line {k}: {by:?}"
            );
            assert_eq!(by.is_none(), e.is_nan(), "line {k}: {by:?}, {e} dB");
        }
        let on: Vec<f64> = d
            .held_error_db
            .iter()
            .map(|e| f64::from(*e))
            .filter(|e| !e.is_nan())
            .collect();
        if !on.is_empty() {
            shown.push(on.iter().sum::<f64>() / on.len() as f64);
        }
        assert!(st.floor.error_db_rms.is_none_or(|e| e.abs() < 1.0));
    }
    assert!(limited);
    // the channel comes up to its limit as the band ramps in and its average fills
    assert!(
        shown.len() > 1 && shown[shown.len() - 1] > shown[0] && shown.iter().all(|e| *e < 1.0),
        "the limit channel coming up to its limit: {shown:?}"
    );
    let t = s.trip().expect("tripped");
    assert!(matches!(t.kind, MixedTripKind::BandAbort { .. }), "{t:?}");
    assert_eq!(t.part.as_deref(), Some("b1"));
}

/// A limit that holds half the floor 10 dB down, from the first level up: the held lines read low
/// on purpose, so neither the lines out nor the rms ends the run. A floor that is low with no limit
/// holding it still does. Mutation: judge the held lines against the floor's own target.
#[test]
fn a_limit_that_holds_the_floor_down_does_not_end_the_run_on_the_floors_own_bands() {
    for limited in [true, false] {
        let mut c = quick(config(vec![floor(0.01)]));
        c.schedule.start_db = -6.0;
        c.schedule.table_db = vec![-6.0, 0.0];
        c.schedule.dwell_s = vec![10.0];
        c.limits.max_lines_out = 3;
        let mut laws = MixedLawFactories::builtin();
        if limited {
            let ceiling = (0..513)
                .map(|k| {
                    if (200..328).contains(&k) {
                        0.001
                    } else {
                        f64::INFINITY
                    }
                })
                .collect();
            c.limits.limit_profiles = vec![LimitProfile {
                channel_index: 0,
                kind: LimitKind::Response,
                resp_ceiling: ceiling,
            }];
        } else {
            laws.floor = Arc::new(
                |_: &LawSetup<'_>| -> Result<Box<dyn ControlLaw + Send>, ControlError> {
                    Ok(Box::new(TenLow(Vec::new())))
                },
            );
        }
        let mut s = engaged_with(c, DELAY, laws);
        run_for(&mut s, 40.0);
        if limited {
            assert!(s.trip().is_none(), "{:?}", s.trip());
            assert!(s.status().at_last_level);
            assert!(s.live_status().parts[0].limiting);
        } else {
            assert!(
                matches!(
                    kind(&s),
                    Some(MixedTripKind::FloorAbort { .. } | MixedTripKind::FloorRmsAbort { .. })
                ),
                "{:?}",
                s.trip()
            );
        }
    }
}

/// A floor law that plays the identification's answer 10 dB low and never corrects it.
struct TenLow(Vec<f64>);
impl TenLow {
    fn out(&self) -> LoopOutputs {
        LoopOutputs {
            drive_psd: self.0.clone(),
            level_cmd_db: 0.0,
            diagnostics: LoopDiagnostics::default(),
        }
    }
}
impl ControlLaw for TenLow {
    fn init(&mut self, i: &LoopInputs) -> Result<LoopOutputs, LawFault> {
        self.0 = (i.target_psd.iter().zip(i.h_mag2))
            .map(|(t, h)| if *h > 0.0 { 0.1 * t / h } else { 0.0 })
            .collect();
        Ok(self.out())
    }
    fn iterate(&mut self, _: &LoopInputs) -> Result<LoopOutputs, LawFault> {
        Ok(self.out())
    }
    fn retarget_level(&mut self, _: LevelCommand) -> Result<LoopOutputs, LawFault> {
        Ok(self.out())
    }
    fn name(&self) -> &str {
        "ten-low"
    }
}

/// A tone is not notched (design Q197): a limit channel whose ceiling sits
/// under a tone's line catches it with its own abort.
#[test]
fn a_limit_channel_abort_catches_a_tone_it_does_not_notch() {
    let mut c = quick(config(vec![floor(0.01), tone("t1", fixed(250.0), 2.0)]));
    let mut ceiling = vec![f64::INFINITY; 513];
    for (k, c) in ceiling.iter_mut().enumerate() {
        if (240.0..=260.0).contains(&(k as f64 * 4.0)) {
            *c = 0.002;
        }
    }
    c.limits.limit_profiles = vec![LimitProfile {
        channel_index: 0,
        kind: LimitKind::Response,
        resp_ceiling: ceiling,
    }];
    c.limits.max_lines_out = 3;
    let mut s = build(c, table());
    run_for(&mut s, 25.0);
    assert!(
        matches!(
            kind(&s),
            Some(MixedTripKind::LimitChannel {
                channel_index: 0,
                ..
            })
        ),
        "{:?}",
        s.trip()
    );
}

/// A floor law that seeds well and then fails every loop.
struct Failing(Vec<f64>);
impl ControlLaw for Failing {
    fn init(&mut self, i: &LoopInputs) -> Result<LoopOutputs, LawFault> {
        let d = i
            .target_psd
            .iter()
            .zip(i.h_mag2)
            .map(|(t, h)| if *h > 0.0 { t / h } else { 0.0 })
            .collect::<Vec<_>>();
        self.0 = d.clone();
        Ok(LoopOutputs {
            drive_psd: d,
            level_cmd_db: 0.0,
            diagnostics: LoopDiagnostics::default(),
        })
    }
    fn iterate(&mut self, _: &LoopInputs) -> Result<LoopOutputs, LawFault> {
        Err(LawFault::Failed("no".into()))
    }
    fn retarget_level(&mut self, _: LevelCommand) -> Result<LoopOutputs, LawFault> {
        Err(LawFault::Failed("no".into()))
    }
    fn name(&self) -> &str {
        "failing"
    }
}

#[test]
fn a_floor_law_fault_ends_the_run_by_the_controlled_stop() {
    let mut laws = MixedLawFactories::builtin();
    laws.floor = Arc::new(
        |_: &LawSetup<'_>| -> Result<Box<dyn ControlLaw + Send>, ControlError> {
            Ok(Box::new(Failing(Vec::new())))
        },
    );
    let c = quick(config(vec![floor(0.01)]));
    let mut s = engaged_with(c, DELAY, laws);
    assert!(s.engine_health().is_some());
    let mut ramp = false;
    for _ in 0..60 {
        let alive = run_for(&mut s, 0.25);
        ramp |= s.live_status().phase == MixedPhase::RampingDown;
        if !alive {
            break;
        }
    }
    assert!(ramp);
    assert!(
        matches!(kind(&s), Some(MixedTripKind::LawFault { .. })),
        "{:?}",
        s.trip()
    );
    assert_eq!(s.report_data().outcome, Some(MixedOutcome::LawFault));
    assert!(s.end_reason().unwrap().starts_with("Floor law fault"));
}

/// Until identification the station is armed and not started; between the
/// identification and the engage it is parked: no engine, nothing played;
/// proceeding restarts it and the run closes its loop.
#[test]
fn the_station_is_parked_through_the_gate_and_review_and_restarts_at_engage() {
    let mut s = MixedService::new(
        quick(config(vec![floor(0.01), tone("t1", fixed(250.0), 2.0)])),
        table(),
        station(DELAY),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap()
    .with_block_frames(BLOCK);
    s.arm().unwrap();
    // Armed, not started: a hardware output that does not regenerate runs dry
    // if it is started and left unfed; identification starts it.
    assert!(s.engine_health().is_none() && s.drive_is_zero());
    s.run_sysid(0).unwrap();
    assert!(s.engine_health().is_none() && s.drive_is_zero());
    assert!(s.coherence_gate().unwrap());
    assert_eq!(s.state(), MixedState::AwaitingReview);
    assert!(s.engine_health().is_none());
    s.proceed_after_review().unwrap();
    assert!(s.engine_health().is_some());
    assert!(run_for(&mut s, 12.0));
    assert_eq!(s.live_status().phase, MixedPhase::Running);
}

/// The line rule: with tones, the exclusion must cover at least two lines
/// (lines no wider than half of `exclusion_hz`); a grid of 4 Hz lines with a
/// 2 Hz exclusion is refused at arm, naming the field.
#[test]
fn an_exclusion_narrower_than_two_lines_is_refused_at_arm() {
    let mut c = config(vec![floor(0.01), tone("t1", fixed(250.0), 2.0)]);
    c.exclusion_hz = 2.0;
    let mut s = MixedService::new(
        c,
        table(),
        station(DELAY),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap();
    let e = s.arm().unwrap_err();
    assert_eq!(e.name(), "bad_config", "{e}");
    assert!(e.to_string().contains("exclusion_hz"), "{e}");
    // The same grid with an 8 Hz exclusion arms.
    let mut c = config(vec![floor(0.01), tone("t1", fixed(250.0), 2.0)]);
    c.exclusion_hz = 8.0;
    let mut s = MixedService::new(
        c,
        table(),
        station(DELAY),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap();
    s.arm().unwrap();
}

/// Every enabled input reports its rms with the tones in, in its own unit: a
/// tone of 1 g peak alone on the control input reads at least its own rms.
#[test]
fn every_enabled_input_reports_its_rms_with_the_tones_in() {
    let c = quick(config(vec![floor(1e-5), tone("t1", fixed(250.0), 1.0)]));
    let mut s = build(c, table());
    assert!(run_for(&mut s, 15.0), "{:?}", s.trip());
    let st = s.live_status();
    assert!(
        st.parts.iter().all(|p| p.on),
        "every part in: {:?}",
        st.phase
    );
    let rms = st.input_rms;
    assert_eq!(rms.len(), 1, "{rms:?}");
    assert_eq!(rms[0].0, 0, "{rms:?}");
    let tone_rms = 1.0 / 2f64.sqrt();
    assert!(
        rms[0].1 > 0.8 * tone_rms && rms[0].1 < 1.5,
        "the control input's rms {} against the tone's {tone_rms}",
        rms[0].1
    );
}

/// A limit is stated at full level and moves with the level: the channel sits at its ceiling less
/// the level, and the display reads it against the same.
#[test]
fn a_limit_on_the_floor_moves_with_the_level() {
    const CEILING: f64 = 0.005;
    let mut c = quick(config(vec![floor(0.01)]));
    c.schedule.start_db = -9.0;
    c.schedule.table_db = vec![-9.0, 0.0];
    c.schedule.mode = hertzforge_random::service::config::RunMode::Manual;
    let mut ceiling = vec![f64::INFINITY; 513];
    for (k, c) in ceiling.iter_mut().enumerate() {
        if (500.0..=700.0).contains(&(k as f64 * 4.0)) {
            *c = CEILING;
        }
    }
    c.limits.limit_profiles = vec![LimitProfile {
        channel_index: 0,
        kind: LimitKind::Response,
        resp_ceiling: ceiling,
    }];
    let mut s = build(c, table());
    // Up 6 dB, and back down: a step down is not read as the limit passed.
    for level_db in [-9.0, -3.0, -9.0] {
        s.set_level_db(level_db).unwrap();
        run_for(&mut s, 30.0);
        assert!(s.trip().is_none(), "{level_db} dB: {:?}", s.trip());
        let d = s.display();
        let inside = 130..170;
        let read = d.residual[inside.clone()].iter().map(|p| f64::from(*p));
        let mean = read.sum::<f64>() / inside.len() as f64;
        let over = 10.0 * (mean / (CEILING * 10f64.powf(level_db / 10.0))).log10();
        println!("{level_db} dB: {over:+.2} dB against the ceiling at the level");
        assert!(over.abs() < 1.0, "{level_db} dB: {over:+.2} dB");
        let on: Vec<f64> = (d.held_error_db[inside].iter())
            .map(|e| f64::from(*e))
            .filter(|e| !e.is_nan())
            .collect();
        assert!(on.len() > 30, "{} lines held", on.len());
        let shown = on.iter().sum::<f64>() / on.len() as f64;
        assert!(shown.abs() < 1.0, "{level_db} dB: shown {shown:+.2} dB");
    }
}

/// A limit's own abort moves with the level too: a tone that would pass it at full level ends the
/// run at the first level, and one that would not runs up, and back down, without a trip.
#[test]
fn a_limit_channels_abort_moves_with_the_level() {
    // The two lines beside the tone read about 0.2 g^2/Hz each at full level, and the margin
    // is 6 dB.
    for (ceiling_value, trips) in [(0.03, true), (0.3, false)] {
        let mut c = quick(config(vec![floor(0.01), tone("t1", fixed(250.0), 2.0)]));
        c.schedule.start_db = -12.0;
        c.schedule.table_db = vec![-12.0, 0.0];
        c.schedule.mode = hertzforge_random::service::config::RunMode::Manual;
        let mut ceiling = vec![f64::INFINITY; 513];
        for (k, c) in ceiling.iter_mut().enumerate() {
            if (240.0..=260.0).contains(&(k as f64 * 4.0)) {
                *c = ceiling_value;
            }
        }
        c.limits.limit_profiles = vec![LimitProfile {
            channel_index: 0,
            kind: LimitKind::Response,
            resp_ceiling: ceiling,
        }];
        c.limits.max_lines_out = 1;
        let mut s = build(c, table());
        run_for(&mut s, 25.0);
        let limit = matches!(kind(&s), Some(MixedTripKind::LimitChannel { .. }));
        assert_eq!(limit, trips, "{ceiling_value}: {:?}", s.trip());
        if !trips {
            for level_db in [0.0, -12.0] {
                s.set_level_db(level_db).unwrap();
                run_for(&mut s, 15.0);
                assert!(s.trip().is_none(), "{level_db} dB: {:?}", s.trip());
            }
        }
    }
}
