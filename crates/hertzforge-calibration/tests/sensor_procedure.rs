//! The sensor procedure on the simulated calibration stack, whose truth is
//! known: an injected sensitivity and response are recovered within the
//! record's own expanded uncertainty, and far closer with no noise; an injected
//! channel mismatch is removed by the swap; a reference against itself reads
//! 1.000; side motion moves the result by the budget's transverse term; the
//! record's kind follows the reference's class; the plan refuses to run with
//! neither the swap nor a station record; only a person gives the
//! acknowledgment and the review.

mod sensor_sim;

use hertzforge_calibration::date::Date;
use hertzforge_calibration::sensor::procedure::*;
use hertzforge_calibration::sensor::record::{
    Arrangement, Interface, Kind, Mounting, Sensor, SensorRecord, StationInForce,
};
use hertzforge_calibration::sensor::reference::{
    ReferenceClass, ReferenceGauge, SensitivityPoint, StatedUncertainty,
};
use hertzforge_calibration::sensor::spec::SensorSpec;
use hertzforge_calibration::uncertainty::{combined, Distribution, Verdict};
use hertzforge_hal_sim::calibration_stack::{Gauge, InputPath, SecondOrder};
use hertzforge_hal_sim::CalibrationStack;
use sensor_sim::{input, SimStation, FS};
use std::path::PathBuf;

const AT: &str = "2026-12-15T10:00:00Z";

fn spec(name: &str) -> SensorSpec {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("specs/sensors")
        .join(name);
    SensorSpec::from_json(&std::fs::read_to_string(path).unwrap()).unwrap()
}

/// The test gauge's model: the simulator's test gauge is 100 mV/g.
fn dut_spec() -> SensorSpec {
    spec("generic-100mv-iepe.json")
}

/// The reference's model: the simulator's reference is 10 mV/g.
fn ref_spec() -> SensorSpec {
    spec("generic-10mv-iepe.json")
}

fn d(s: &str) -> Date {
    Date::parse(s).unwrap()
}

/// A stack with nothing in it but the gauges: rigid, no side motion, ideal
/// channels with no noise.
fn clean_stack() -> CalibrationStack {
    let mut s = CalibrationStack {
        stack_mode: None,
        channels: vec![InputPath::ideal(); 2],
        ..CalibrationStack::default()
    };
    s.side_motion.ratio = 0.0;
    s.reference.transverse_percent = 0.0;
    s.test.transverse_percent = 0.0;
    s
}

/// A test gauge with a sensitivity and a response to find: 97.3 mV/g, a
/// resonance at 6 kHz (+12.7 % at 2 kHz) and a 0.5 Hz high-pass corner.
fn injected(mut s: CalibrationStack) -> CalibrationStack {
    s.test = Gauge {
        sensitivity_mv_per_g: 97.3,
        resonance: SecondOrder::new(6000.0, 20.0),
        high_pass_hz: Some(0.5),
        transverse_percent: s.test.transverse_percent,
    };
    s
}

/// The test gauge's true sensitivity, mV/g, and phase, degrees, at `hz`.
fn truth(stack: &CalibrationStack, hz: f64) -> (f64, f64) {
    let h = stack.test.response_at(hz, FS);
    (h.norm() * 1000.0, h.arg().to_degrees())
}

/// The reference's entry: a table at every frequency the plan measures, read
/// from the simulated reference's exact response, so the test is of the
/// procedure and not of a table's interpolation.
fn reference_of(stack: &CalibrationStack, hz: &[f64], class: ReferenceClass) -> ReferenceGauge {
    let mut f: Vec<f64> = hz.to_vec();
    f.sort_by(f64::total_cmp);
    f.dedup();
    ReferenceGauge {
        make: "Generic".into(),
        model: "Generic 10 mV/g IEPE".into(),
        serial: "R-1".into(),
        reference_class: class,
        certificate: "C-1".into(),
        calibrated_on: Some(d("2026-06-01")),
        due_on: Some(d("2027-06-01")),
        sensitivity: f
            .iter()
            .map(|&f| {
                let h = stack.reference.response_at(f, FS);
                SensitivityPoint {
                    hz: f,
                    mv_per_g: h.norm() * 1000.0,
                    phase_deg: Some(h.arg().to_degrees()),
                    uncertainty: None,
                }
            })
            .collect(),
        uncertainty: Some(StatedUncertainty {
            pct: 0.5,
            distribution: Distribution::Normal { k: 2.0 },
        }),
        spec: Some("Generic 10 mV/g IEPE".into()),
        response_pct: None,
        source_record: (class == ReferenceClass::Working).then(|| "2026-11-01_sensor_R-1".into()),
    }
}

fn comparison_hz() -> Vec<f64> {
    let mut v = third_octaves(BAND_HZ.0, BAND_HZ.1);
    v.push(REFERENCE_HZ);
    v
}

fn mounting() -> Mounting {
    Mounting {
        arrangement: Arrangement::StackedOnReference,
        torque_nm: Some(2.0),
        adapter: "10-32 stud".into(),
        relative_motion_pct: None,
        relative_motion_statement: "the test sensor is on the reference's top face".into(),
    }
}

fn station_record() -> StationRecordInForce {
    StationRecordInForce {
        record: StationInForce {
            record_id: "2026-12-01_station".into(),
            sha256: "5d1c4a0e9b7f3e2a6c8d0b1f4e7a9c3d2b5e8f1a0c6d9e2b7f4a1c8e3d6b9f0a".into(),
        },
        gain_match_db: 0.01,
    }
}

fn plan_input(
    mode: SensorMode,
    stack: &CalibrationStack,
    class: ReferenceClass,
    swap: bool,
) -> SensorPlanInput {
    let hz = match mode {
        SensorMode::Comparison => comparison_hz(),
        _ => vec![REFERENCE_HZ],
    };
    SensorPlanInput {
        mode,
        test: TestSensor {
            sensor: Sensor {
                make: "Generic".into(),
                model: "Generic 100 mV/g IEPE".into(),
                serial: "T-1".into(),
                interface: Interface::Iepe,
                spec: Some("Generic 100 mV/g IEPE".into()),
                teds: None,
            },
            spec: Some(dut_spec()),
            channel_mv_per_g: None,
        },
        reference: reference_of(stack, &hz, class),
        reference_spec: Some(ref_spec()),
        mounting: mounting(),
        station: StationSide {
            reference_input: input(0),
            test_input: input(1),
            station_record: (!swap).then(station_record),
        },
        options: SensorOptions {
            channel_swap: swap,
            remounts: 0,
            blocks: 4,
        },
        settings: SensorSettings {
            side_motion_pct: Some(stack.side_motion.ratio * 100.0),
            ..SensorSettings::default()
        },
    }
}

fn meta() -> SensorRecordMeta {
    SensorRecordMeta {
        record_id: "2026-12-15_sensor_T-1".into(),
        date: d("2026-12-15"),
        written_at: AT.into(),
        operator: "operator".into(),
        ambient_c: Some(22.0),
        software: "test".into(),
        shaker: "simulated shaker".into(),
    }
}

fn statements() -> Vec<String> {
    SENSOR_ACKNOWLEDGMENT
        .iter()
        .map(|s| (*s).to_owned())
        .collect()
}

/// Walks the session to its end as a person at the station would, acting out
/// the swap and the remounts on the simulator.
fn walk(session: &mut SensorSession, sim: &mut SimStation, accept: bool) {
    loop {
        match session.waiting() {
            SensorWaiting::Acknowledgment { .. } => session
                .acknowledge(Seat::Person, "operator", AT, &statements())
                .unwrap(),
            SensorWaiting::Connection { .. } => session.confirm(AT).unwrap(),
            SensorWaiting::Swap { .. } => {
                sim.swap_cables();
                session.confirm(AT).unwrap();
            }
            SensorWaiting::Remount { mount, .. } => {
                sim.remount(mount);
                session.confirm(AT).unwrap();
            }
            SensorWaiting::Nothing => {
                session.run_next(sim).unwrap();
            }
            SensorWaiting::Review { .. } => session
                .review(Seat::Person, "operator", AT, accept)
                .unwrap(),
            SensorWaiting::Finished => break,
        }
    }
}

fn run(input: SensorPlanInput, sim: &mut SimStation) -> SensorRecord {
    let mut s = SensorSession::new(input).unwrap();
    walk(&mut s, sim, true);
    let r = s.record(meta()).unwrap();
    // The record's file reads back and passes its checks.
    let back = SensorRecord::from_json(&r.to_json()).unwrap();
    assert_eq!(back.kind, r.kind);
    r
}

/// Relative error of every point's sensitivity from the truth, and the
/// largest phase error, degrees.
fn errors(r: &SensorRecord, stack: &CalibrationStack) -> Vec<(f64, f64, f64)> {
    r.points()
        .map(|p| {
            let (s, ph) = truth(stack, p.hz);
            let e = p.sensitivity_mv_per_g / s - 1.0;
            let pe = (p.phase_deg.unwrap() - ph + 540.0).rem_euclid(360.0) - 180.0;
            (p.hz, e, pe)
        })
        .collect()
}

// ---------------------------------------------------------------------------------
// The plan.

#[test]
fn with_neither_the_swap_nor_a_station_record_the_plan_refuses() {
    let stack = clean_stack();
    let mut inp = plan_input(
        SensorMode::Comparison,
        &stack,
        ReferenceClass::ReferenceStandard,
        false,
    );
    inp.station.station_record = None;
    let e = sensor_plan(&inp).unwrap_err();
    assert!(e.contains("use the channel swap"), "{e}");
    assert!(SensorSession::new(inp.clone()).is_err());
    inp.options.channel_swap = true;
    sensor_plan(&inp).unwrap();
    inp.options.channel_swap = false;
    inp.station.station_record = Some(station_record());
    sensor_plan(&inp).unwrap();
}

#[test]
fn a_swap_at_one_point_needs_its_residual_entered() {
    let stack = clean_stack();
    let mut inp = plan_input(
        SensorMode::SensorCheck,
        &stack,
        ReferenceClass::ReferenceStandard,
        true,
    );
    assert!(sensor_plan(&inp).unwrap_err().contains("enter it"));
    inp.settings.swap_residual_pct = Some(0.05);
    assert_eq!(sensor_plan(&inp).unwrap().swap_hz, [REFERENCE_HZ]);
    // A comparison swaps at three points and measures its own residual.
    let mut inp = plan_input(
        SensorMode::Comparison,
        &stack,
        ReferenceClass::ReferenceStandard,
        true,
    );
    assert_eq!(
        sensor_plan(&inp).unwrap().swap_hz,
        [10.0, REFERENCE_HZ, 2000.0]
    );
    inp.settings.swap_residual_pct = Some(0.05);
    assert!(sensor_plan(&inp).unwrap_err().contains("clear the figure"));
    inp.settings.swap_residual_pct = None;
    inp.settings.swap_at_band_ends = false;
    assert!(sensor_plan(&inp).unwrap_err().contains("enter it"));
}

#[test]
fn the_plan_refuses_a_band_or_a_frequency_it_cannot_judge() {
    let stack = clean_stack();
    let mut inp = plan_input(
        SensorMode::Comparison,
        &stack,
        ReferenceClass::ReferenceStandard,
        true,
    );
    // A reference table from 20 Hz to 1 kHz does not cover 10 Hz to 2 kHz.
    inp.reference = reference_of(
        &stack,
        &[20.0, REFERENCE_HZ, 1000.0],
        ReferenceClass::ReferenceStandard,
    );
    let e = sensor_plan(&inp).unwrap_err();
    assert!(e.contains("outside") && e.contains("covers"), "{e}");
    inp.settings.band_hz = (20.0, 1000.0);
    sensor_plan(&inp).unwrap();
    let mut inp = plan_input(
        SensorMode::SensorCheck,
        &stack,
        ReferenceClass::ReferenceStandard,
        false,
    );
    inp.settings.reference_hz = 80.0;
    assert!(sensor_plan(&inp)
        .unwrap_err()
        .contains("159.2 Hz or 100 Hz"));
    let mut inp = plan_input(
        SensorMode::SensorCheck,
        &stack,
        ReferenceClass::ReferenceStandard,
        false,
    );
    inp.options.blocks = 1;
    assert!(sensor_plan(&inp).unwrap_err().contains("two blocks"));
    let mut inp = plan_input(
        SensorMode::SensorCheck,
        &stack,
        ReferenceClass::ReferenceStandard,
        false,
    );
    inp.settings.side_motion_pct = None;
    assert!(sensor_plan(&inp).unwrap_err().contains("side motion"));
}

#[test]
fn a_comparison_plan_is_in_the_order_the_procedure_states() {
    let stack = clean_stack();
    let mut inp = plan_input(
        SensorMode::Comparison,
        &stack,
        ReferenceClass::ReferenceStandard,
        true,
    );
    inp.options.remounts = 2;
    let p = sensor_plan(&inp).unwrap();
    let kinds: Vec<String> = p
        .steps
        .iter()
        .map(|s| match s {
            SensorStep::Acknowledge => "ack".into(),
            SensorStep::Connect { .. } => "connect".into(),
            SensorStep::Measure(m) => {
                format!("{:?} {} {:?} {}", m.role, m.hz, m.connection, m.mount)
            }
            SensorStep::SwapCables { .. } => "swap".into(),
            SensorStep::Remount { mount, .. } => format!("remount {mount}"),
            SensorStep::Review => "review".into(),
        })
        .collect();
    assert_eq!(
        kinds[..4],
        [
            "ack",
            "connect",
            "Reference 159.2 Direct 0",
            "Response 10 Direct 0"
        ]
    );
    assert_eq!(kinds[26], "Response 2000 Direct 0");
    assert_eq!(
        kinds[27..],
        [
            "swap",
            "Response 10 Swapped 0",
            "Reference 159.2 Swapped 0",
            "Response 2000 Swapped 0",
            "remount 1",
            "Remount 159.2 Swapped 1",
            "remount 2",
            "Remount 159.2 Swapped 2",
            "review"
        ]
    );
    // A sensor check writes no new sensitivity, so it has no review.
    let inp = plan_input(
        SensorMode::SensorCheck,
        &stack,
        ReferenceClass::ReferenceStandard,
        false,
    );
    assert!(!sensor_plan(&inp)
        .unwrap()
        .steps
        .contains(&SensorStep::Review));
}

// ---------------------------------------------------------------------------------
// Who may give what.

#[test]
fn the_agent_seat_cannot_give_the_acknowledgment_and_nothing_is_driven_before_it() {
    let stack = clean_stack();
    let mut sim = SimStation::new(stack.clone());
    let mut s = SensorSession::new(plan_input(
        SensorMode::SensorCheck,
        &stack,
        ReferenceClass::ReferenceStandard,
        false,
    ))
    .unwrap();
    let e = s
        .acknowledge(Seat::Agent, "agent", AT, &statements())
        .unwrap_err();
    assert!(e.contains("agent seat cannot"), "{e}");
    assert!(!s.acknowledged());
    // Not word for word, or unnamed: refused.
    let mut short = statements();
    short.pop();
    assert!(s.acknowledge(Seat::Person, "operator", AT, &short).is_err());
    assert!(s.acknowledge(Seat::Person, " ", AT, &statements()).is_err());
    // The step after it cannot be skipped to a measurement.
    assert!(s.run_next(&mut sim).is_err());
    assert!(s.confirm(AT).is_err());
    assert!(
        sim.log.is_empty(),
        "the station was driven before the acknowledgment"
    );
    s.acknowledge(Seat::Person, "operator", AT, &statements())
        .unwrap();
    s.confirm(AT).unwrap();
    s.run_next(&mut sim).unwrap();
    assert_eq!(sim.log.len(), 1);
}

#[test]
fn only_a_person_accepts_a_sensitivity() {
    let stack = injected(clean_stack());
    let mut sim = SimStation::new(stack.clone());
    let mut inp = plan_input(
        SensorMode::Linearity,
        &stack,
        ReferenceClass::ReferenceStandard,
        false,
    );
    inp.settings.linearity_levels_g = vec![1.0, 2.0];
    inp.test.channel_mv_per_g = Some(100.0);
    let mut s = SensorSession::new(inp.clone()).unwrap();
    while !matches!(s.waiting(), SensorWaiting::Review { .. }) {
        match s.waiting() {
            SensorWaiting::Acknowledgment { .. } => s
                .acknowledge(Seat::Person, "operator", AT, &statements())
                .unwrap(),
            SensorWaiting::Connection { .. } => s.confirm(AT).unwrap(),
            SensorWaiting::Nothing => {
                s.run_next(&mut sim).unwrap();
            }
            w => panic!("{w:?}"),
        }
    }
    let e = s.review(Seat::Agent, "agent", AT, true).unwrap_err();
    assert!(e.contains("agent seat cannot"), "{e}");
    let found = match s.waiting() {
        SensorWaiting::Review {
            sensitivity_mv_per_g,
            as_found_mv_per_g,
            ..
        } => {
            assert_eq!(as_found_mv_per_g, Some(100.0));
            sensitivity_mv_per_g
        }
        w => panic!("{w:?}"),
    };
    s.review(Seat::Person, "operator", AT, true).unwrap();
    let r = s.record(meta()).unwrap();
    let a = r.acceptance.unwrap();
    assert_eq!(a.as_left_mv_per_g, found);
    assert_eq!(a.as_found_mv_per_g, Some(100.0));
    // Due a year from the record's date by default.
    assert_eq!(a.due_on, Some(d("2026-12-15").add_days(365)));
    // A shorter interval set for the procedure is the one taken.
    let mut short = inp.clone();
    short.settings.interval_days = 90;
    let mut s90 = SensorSession::new(short).unwrap();
    let mut sim90 = SimStation::new(stack.clone());
    walk(&mut s90, &mut sim90, true);
    assert_eq!(
        s90.record(meta()).unwrap().acceptance.unwrap().due_on,
        Some(d("2026-12-15").add_days(90))
    );
    let mut none = inp.clone();
    none.settings.interval_days = 0;
    let e = SensorSession::new(none)
        .err()
        .expect("an interval of no days is refused");
    assert!(e.contains("interval"), "{e}");
    // Declined: no acceptance in the record.
    let mut s = SensorSession::new(inp).unwrap();
    let mut sim = SimStation::new(stack);
    walk(&mut s, &mut sim, false);
    assert_eq!(s.record(meta()).unwrap().acceptance, None);
}

// ---------------------------------------------------------------------------------
// Recovering what was injected.

#[test]
fn the_injected_sensitivity_and_response_are_recovered_with_no_noise() {
    let stack = injected(clean_stack());
    let mut sim = SimStation::new(stack.clone());
    let r = run(
        plan_input(
            SensorMode::Comparison,
            &stack,
            ReferenceClass::ReferenceStandard,
            false,
        ),
        &mut sim,
    );
    assert_eq!(r.results.response.len(), 24);
    let mut worst = (0.0f64, 0.0f64);
    for (p, (hz, e, pe)) in r.points().zip(errors(&r, &stack)) {
        worst = (worst.0.max(e.abs()), worst.1.max(pe.abs()));
        // Far inside the record's own expanded uncertainty.
        assert!(
            e.abs() * 100.0 < p.result.expanded_pct / 1000.0,
            "{hz} Hz: {e}"
        );
        assert!(e.abs() < 2e-5, "{hz} Hz: sensitivity off by {e}");
        assert!(pe.abs() < 2e-3, "{hz} Hz: phase off by {pe} degrees");
    }
    eprintln!(
        "no noise: worst sensitivity {:.2e}, worst phase {:.2e} deg",
        worst.0, worst.1
    );
    // The response the injected resonance gives is the one reported.
    let top = r.results.response.last().unwrap();
    let s0 = truth(&stack, REFERENCE_HZ).0;
    let want = (truth(&stack, 2000.0).0 / s0 - 1.0) * 100.0;
    assert!(
        (top.deviation_pct - want).abs() < 2e-3,
        "{} {want}",
        top.deviation_pct
    );
    assert!(want > 10.0);
}

#[test]
fn with_noise_mismatch_and_remounts_every_point_is_within_its_stated_uncertainty() {
    let mut stack = injected(clean_stack());
    stack.channels = vec![
        InputPath {
            gain: 0.995,
            delay_s: 0.0,
            noise_v_rms: 5e-4,
        },
        InputPath {
            gain: 1.006,
            delay_s: 12e-6,
            noise_v_rms: 5e-4,
        },
    ];
    let mut sim = SimStation::new(stack.clone());
    sim.mount_factors = vec![1.0, 1.002, 0.997];
    let mut inp = plan_input(
        SensorMode::Comparison,
        &stack,
        ReferenceClass::ReferenceStandard,
        true,
    );
    inp.options.remounts = 2;
    let r = run(inp, &mut sim);
    let (mut worst, mut worst_measured): (f64, f64) = (0.0, 0.0);
    for (p, (hz, e, _)) in r.points().zip(errors(&r, &stack)) {
        let share = e.abs() * 100.0 / p.result.expanded_pct;
        worst = worst.max(share);
        // Not only inside the reference's own uncertainty, which is large: inside
        // three times what this run measured of itself (noise, swap, remounts).
        let measured: Vec<_> = p
            .result
            .terms
            .iter()
            .filter(|t| {
                t.name.starts_with("ratio noise")
                    || t.name.starts_with("channel swap")
                    || t.name.starts_with("repeatability")
            })
            .cloned()
            .collect();
        let u = combined(&measured);
        worst_measured = worst_measured.max(e.abs() * 100.0 / u);
        assert!(
            e.abs() * 100.0 <= 3.0 * u,
            "{hz} Hz: off by {:.4} %, u = {u:.4} %",
            e * 100.0
        );
        assert!(
            share <= 1.0,
            "{hz} Hz: off by {:.4} %, U = {:.4} %",
            e * 100.0,
            p.result.expanded_pct
        );
        assert!(p
            .result
            .terms
            .iter()
            .any(|t| t.name.starts_with("repeatability over 3 mounts")));
    }
    eprintln!(
        "noise: the worst point is off by {worst:.3} of its expanded uncertainty and \
         {worst_measured:.3} of its measured standard uncertainty"
    );
    let sw = r.channel_swap.as_ref().unwrap();
    assert!(
        (sw.channel_gain_ratio / (1.006 / 0.995) - 1.0).abs() < 1e-3,
        "{sw:?}"
    );
}

#[test]
fn the_swap_removes_an_injected_channel_mismatch() {
    let mut stack = injected(clean_stack());
    let tau = 25e-6;
    stack.channels = vec![
        InputPath {
            gain: 0.98,
            ..InputPath::ideal()
        },
        InputPath {
            gain: 1.02,
            delay_s: tau,
            ..InputPath::ideal()
        },
    ];
    let mut sim = SimStation::new(stack.clone());
    let r = run(
        plan_input(
            SensorMode::Comparison,
            &stack,
            ReferenceClass::ReferenceStandard,
            true,
        ),
        &mut sim,
    );
    for (hz, e, pe) in errors(&r, &stack) {
        assert!(e.abs() < 2e-5, "{hz} Hz: sensitivity off by {e}");
        assert!(pe.abs() < 2e-3, "{hz} Hz: phase off by {pe} degrees");
    }
    // The mismatch observed is the one injected: channel A (the test sensor's
    // first input) over channel B.
    let sw = r.channel_swap.as_ref().unwrap();
    assert!((sw.channel_gain_ratio - 1.02 / 0.98).abs() < 1e-6, "{sw:?}");
    let want = -360.0 * REFERENCE_HZ * tau;
    assert!((sw.channel_phase_deg - want).abs() < 1e-3, "{sw:?} {want}");
    // A flat gain mismatch leaves no spread across the swap points.
    assert!(sw.residual_pct < 1e-4, "{sw:?}");
    // Without the swap, the same channels put the sensitivity 4 % out.
    let mut sim = SimStation::new(stack.clone());
    let r = run(
        plan_input(
            SensorMode::SensorCheck,
            &stack,
            ReferenceClass::ReferenceStandard,
            false,
        ),
        &mut sim,
    );
    let e = errors(&r, &stack)[0].1;
    assert!((e - (1.02 / 0.98 - 1.0)).abs() < 2e-5, "{e}");
}

#[test]
fn a_reference_against_itself_reads_one() {
    let mut stack = CalibrationStack {
        stack_mode: None,
        ..CalibrationStack::default()
    };
    stack.test = stack.reference;
    let mut sim = SimStation::new(stack.clone());
    let r = run(
        plan_input(
            SensorMode::Comparison,
            &stack,
            ReferenceClass::ReferenceStandard,
            false,
        ),
        &mut sim,
    );
    let mut worst: f64 = 0.0;
    for p in r.points() {
        worst = worst.max((p.ratio - 1.0).abs());
        assert!((p.ratio - 1.0).abs() < 1e-4, "{} Hz: {}", p.hz, p.ratio);
        assert!((p.ratio - 1.0).abs() * 100.0 <= p.result.expanded_pct);
        assert!(
            p.ratio_phase_deg.abs() < 1e-2,
            "{} Hz: {}",
            p.hz,
            p.ratio_phase_deg
        );
    }
    eprintln!("against itself: the worst ratio is 1 {worst:+.2e}");
}

#[test]
fn side_motion_moves_the_result_by_the_budgets_transverse_term() {
    let check = |side: f64| {
        let mut stack = injected(clean_stack());
        stack.side_motion.ratio = side;
        stack.test.transverse_percent = 5.0;
        let mut inp = plan_input(
            SensorMode::SensorCheck,
            &stack,
            ReferenceClass::ReferenceStandard,
            false,
        );
        inp.settings.dut_transverse_pct = Some(5.0);
        inp.settings.reference_transverse_pct = Some(0.0);
        let mut sim = SimStation::new(stack);
        run(inp, &mut sim)
    };
    let still = check(0.0);
    let side = check(0.10);
    let shift = (side.results.reference_point.sensitivity_mv_per_g
        / still.results.reference_point.sensitivity_mv_per_g
        - 1.0)
        * 100.0;
    let term = side
        .results
        .reference_point
        .result
        .terms
        .iter()
        .find(|t| t.name.starts_with("transverse"))
        .unwrap()
        .value;
    assert!((term - 0.5).abs() < 1e-12, "{term}");
    // In phase with the axial motion, the side motion gives the term's whole
    // half-width, and no more.
    assert!(
        (shift - term).abs() < 1e-3,
        "shift {shift} %, term {term} %"
    );
    let still_term = still
        .results
        .reference_point
        .result
        .terms
        .iter()
        .find(|t| t.name.starts_with("transverse"))
        .unwrap()
        .value;
    assert_eq!(still_term, 0.0);
}

#[test]
fn the_records_kind_follows_the_references_class() {
    let stack = injected(clean_stack());
    for (class, kind, first) in [
        (
            ReferenceClass::ReferenceStandard,
            Kind::Calibration,
            "A calibration",
        ),
        (
            ReferenceClass::CalibratedGauge,
            Kind::Check,
            "A check against a gauge",
        ),
        (
            ReferenceClass::Working,
            Kind::Check,
            "A check against a working reference",
        ),
    ] {
        let mut sim = SimStation::new(stack.clone());
        let r = run(
            plan_input(SensorMode::SensorCheck, &stack, class, false),
            &mut sim,
        );
        assert_eq!(r.kind, kind, "{class:?}");
        assert!(r.statements[0].starts_with(first), "{:?}", r.statements);
        assert_eq!(r.procedure.name, "accelerometer sensor check");
    }
}

#[test]
fn a_sensor_check_compares_with_the_channel_tables_sensitivity() {
    let stack = injected(clean_stack());
    let mut inp = plan_input(
        SensorMode::SensorCheck,
        &stack,
        ReferenceClass::CalibratedGauge,
        false,
    );
    inp.settings.reference_hz = 100.0;
    inp.reference = reference_of(&stack, &[100.0], ReferenceClass::CalibratedGauge);
    inp.test.channel_mv_per_g = Some(98.0);
    inp.settings.check_tolerance_pct = Some(5.0);
    let mut sim = SimStation::new(stack.clone());
    let r = run(inp, &mut sim);
    let p = &r.results.reference_point;
    assert_eq!(p.hz, 100.0);
    let want = (truth(&stack, 100.0).0 / 98.0 - 1.0) * 100.0;
    assert!(
        (p.result.error_pct - want).abs() < 2e-3,
        "{} {want}",
        p.result.error_pct
    );
    let tol = p.result.tolerance.as_ref().unwrap();
    assert!(
        tol.source.contains("channel table") && tol.upper == 5.0,
        "{tol:?}"
    );
    assert_eq!(p.result.verdict, Verdict::Pass);
    assert!(r.acceptance.is_none());
    assert!(r.results.response.is_empty());
}

#[test]
fn linearity_with_a_one_point_swap_reads_each_level() {
    let mut stack = injected(clean_stack());
    stack.channels[1].gain = 1.03;
    let mut inp = plan_input(
        SensorMode::Linearity,
        &stack,
        ReferenceClass::ReferenceStandard,
        true,
    );
    inp.settings.swap_residual_pct = Some(0.05);
    inp.settings.linearity_levels_g = vec![0.5, 1.0, 2.0, 5.0];
    let mut sim = SimStation::new(stack.clone());
    let r = run(inp, &mut sim);
    let lin = r.results.linearity.as_ref().unwrap();
    let s = truth(&stack, REFERENCE_HZ).0;
    assert_eq!(lin.levels.len(), 4);
    for l in &lin.levels {
        assert!((l.sensitivity_mv_per_g / s - 1.0).abs() < 2e-5, "{l:?}");
    }
    assert!(lin.max_deviation_pct < 2e-3, "{lin:?}");
    let sw = r.channel_swap.as_ref().unwrap();
    assert_eq!(sw.residual_pct, 0.05);
    assert!(r
        .statements
        .iter()
        .any(|t| t.contains("entered by the operator")));
}

// ---------------------------------------------------------------------------------
// Interruptions and the run's timeline.

#[test]
fn an_interruption_zeroes_the_drive_and_asks_for_the_acknowledgment_again() {
    let stack = injected(clean_stack());
    let mut sim = SimStation::new(stack.clone());
    sim.fail_on_hold = Some(2);
    let mut inp = plan_input(
        SensorMode::Linearity,
        &stack,
        ReferenceClass::ReferenceStandard,
        false,
    );
    inp.settings.linearity_levels_g = vec![1.0, 2.0];
    let mut s = SensorSession::new(inp).unwrap();
    s.acknowledge(Seat::Person, "operator", AT, &statements())
        .unwrap();
    s.confirm(AT).unwrap();
    s.run_next(&mut sim).unwrap();
    let e = s.run_next(&mut sim).unwrap_err();
    assert!(e.contains("tripped"), "{e}");
    assert_eq!(sim.zeros, 1);
    assert!(matches!(s.waiting(), SensorWaiting::Acknowledgment { .. }));
    assert!(s.run_next(&mut sim).is_err());
    assert_eq!(sim.log.len(), 2);
    walk(&mut s, &mut sim, true);
    let r = s.record(meta()).unwrap();
    assert_eq!(r.results.linearity.unwrap().levels.len(), 2);
    let d = s.run_data();
    assert!(d
        .events
        .iter()
        .any(|e| matches!(&e.event, SensorEventKind::Interrupted { reason } if reason.contains("tripped"))));
    assert_eq!(
        d.events
            .iter()
            .filter(|e| matches!(e.event, SensorEventKind::Acknowledged { .. }))
            .count(),
        2
    );
}

#[test]
fn the_timeline_holds_the_connection_the_swap_and_each_remount() {
    let stack = injected(clean_stack());
    let mut sim = SimStation::new(stack.clone());
    let mut inp = plan_input(
        SensorMode::Comparison,
        &stack,
        ReferenceClass::ReferenceStandard,
        true,
    );
    inp.options.remounts = 2;
    inp.settings.band_hz = (100.0, 400.0);
    let mut s = SensorSession::new(inp).unwrap();
    walk(&mut s, &mut sim, true);
    let d = s.run_data();
    let kinds: Vec<String> = d
        .events
        .iter()
        .map(|e| match &e.event {
            SensorEventKind::Acknowledged { .. } => "acknowledged".into(),
            SensorEventKind::Connected { .. } => "connected".into(),
            SensorEventKind::ChannelsSwapped {
                reference_input, ..
            } => {
                format!("swapped, reference on {}", reference_input.channel)
            }
            SensorEventKind::Remounted { mount } => format!("remounted {mount}"),
            SensorEventKind::Interrupted { .. } => "interrupted".into(),
            SensorEventKind::Reviewed { accepted, .. } => format!("reviewed {accepted}"),
        })
        .collect();
    assert_eq!(
        kinds,
        [
            "acknowledged",
            "connected",
            "swapped, reference on ai1",
            "remounted 1",
            "remounted 2",
            "reviewed true"
        ]
    );
    let measured = s
        .plan()
        .steps
        .iter()
        .filter(|x| matches!(x, SensorStep::Measure(_)))
        .count();
    assert_eq!(d.points.len(), measured);
    assert!(d.points.iter().all(|p| p.blocks.len() == 4));
    assert_eq!(d.swap_points.len(), 3);
    // The run's data is plain serde data.
    let text = serde_json::to_string(&d).unwrap();
    let back: SensorRunData = serde_json::from_str(&text).unwrap();
    assert_eq!(back.events, d.events);
    assert_eq!(back.points.len(), d.points.len());
}

#[test]
fn the_swap_residual_is_the_spread_of_the_mismatch_across_the_swap_points() {
    let mut stack = injected(clean_stack());
    stack.channels = vec![
        InputPath {
            gain: 0.99,
            delay_s: 0.0,
            noise_v_rms: 1e-3,
        },
        InputPath {
            gain: 1.01,
            delay_s: 0.0,
            noise_v_rms: 1e-3,
        },
    ];
    let mut sim = SimStation::new(stack.clone());
    let mut s = SensorSession::new(plan_input(
        SensorMode::Comparison,
        &stack,
        ReferenceClass::ReferenceStandard,
        true,
    ))
    .unwrap();
    walk(&mut s, &mut sim, true);
    let r = s.record(meta()).unwrap();
    let seen: Vec<f64> = s
        .run_data()
        .swap_points
        .iter()
        .map(|w| w.channel_gain_ratio)
        .collect();
    assert_eq!(seen.len(), 3);
    let mean = seen.iter().sum::<f64>() / 3.0;
    let dev: Vec<f64> = seen.iter().map(|g| (g / mean - 1.0) * 100.0).collect();
    let sd = (dev.iter().map(|d| d * d).sum::<f64>() / 2.0).sqrt();
    let sw = r.channel_swap.as_ref().unwrap();
    assert!(sd > 0.0);
    // Entered as the rectangular half-width whose standard uncertainty is the spread.
    assert!(
        (sw.residual_pct - sd * 3f64.sqrt()).abs() < 1e-12,
        "{sw:?} {sd}"
    );
    let term = r
        .results
        .reference_point
        .result
        .terms
        .iter()
        .find(|t| t.name == "channel swap residual")
        .unwrap();
    assert!((term.standard() - sd).abs() < 1e-12);
}
