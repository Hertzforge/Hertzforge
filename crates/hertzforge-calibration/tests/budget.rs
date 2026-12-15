//! The budgets of the points that decide how a station is calibrated, worked
//! from the specifications as data and checked against the figures worked by
//! hand from the published tables.
//!
//! The finding they pin: against a 24-bit input's 1-year limit, a 6½-digit
//! meter is a strong reference at DC (TUR near 30) and not a sufficient one for
//! an absolute AC level (TUR below 1). Gain and offset are therefore set at DC.

mod common;
use common::meter;
use hertzforge_calibration::spec::{built_in, Coupling, Function, Spec};
use hertzforge_calibration::uncertainty::{judge, tur, DecisionRule, Term, Tolerance, Verdict};

fn device(model: &str) -> Spec {
    built_in().into_iter().find(|s| s.model == model).unwrap()
}

#[test]
fn the_output_limits_match_the_published_test_limits() {
    let out = device("NI 9263");
    let line = out.line(Function::DcVoltage, 10.0, None, None).unwrap();
    // The published Revision E limits: 9.5 V within 9.482770 to 9.517230, 0 V within ±0.009630.
    assert!((line.half_width(9.5) - 0.017_23).abs() < 1e-12);
    assert!((line.half_width(0.0) - 0.009_63).abs() < 1e-12);
}

#[test]
fn the_input_limits_match_the_published_test_limits() {
    let inp = device("NI 9234");
    let line = inp
        .line(Function::DcVoltage, 5.0, Some(Coupling::Dc), None)
        .unwrap();
    // Published: 4.0 V within 3.9952 to 4.0048; 0 V within ±0.0012. The table
    // rounds the offset term (0.024 % of 5.1 V is 1.224 mV).
    assert!((line.half_width(4.0) - 0.0048).abs() < 3e-5);
    assert!((line.half_width(0.0) - 0.0012).abs() < 3e-5);
    assert!(
        inp.line(Function::DcVoltage, 5.0, Some(Coupling::Ac), None)
            .is_none(),
        "the DC accuracy line is stated for DC coupling only"
    );
}

fn meter_dc(volts: f64) -> f64 {
    let m = meter();
    let range = m.smallest_range_for(Function::DcVoltage, volts).unwrap();
    m.line(Function::DcVoltage, range, None, None)
        .unwrap()
        .half_width(volts)
}

#[test]
fn at_dc_the_meter_is_some_thirty_times_better_than_the_input() {
    let tol_half = device("NI 9234")
        .line(Function::DcVoltage, 5.0, Some(Coupling::Dc), None)
        .unwrap()
        .half_width(4.0);
    let meter_half = meter_dc(4.0);
    assert!(
        (meter_half - 0.000_15).abs() < 1e-12,
        "10 V range: 0.0025 % of 4 V + 0.0005 % of 10 V"
    );
    assert!(
        (tol_half / meter_half - 32.16).abs() < 0.01,
        "the ratio of the two specifications"
    );

    // As a budget: the meter's figure as a rectangular half-width, expanded at k = 2.
    let rule = DecisionRule::default();
    let u = rule.expanded(&[Term::rectangular("meter", meter_half)]);
    let ratio = tur(&Tolerance::symmetric(tol_half, "spec"), u);
    assert!((ratio - 27.85).abs() < 0.01, "TUR {ratio}");
    assert_eq!(
        judge(
            0.004,
            Some(&Tolerance::symmetric(tol_half, "spec")),
            u,
            &rule
        )
        .unwrap()
        .0,
        Verdict::Pass
    );
}

#[test]
fn at_dc_the_meter_is_some_sixty_times_better_than_the_output() {
    let tol_half = device("NI 9263")
        .line(Function::DcVoltage, 10.0, None, None)
        .unwrap()
        .half_width(9.5);
    assert!((tol_half / meter_dc(9.5) - 59.93).abs() < 0.01);
}

#[test]
fn at_one_kilohertz_the_meter_cannot_verify_the_input_gain_outright() {
    let m = meter();
    let vrms = 1.0 / 2f64.sqrt();
    let meter_half = m
        .line(Function::AcVoltage, 1.0, None, Some(1000.0))
        .unwrap()
        .half_width(vrms);
    assert!(
        (meter_half - 0.000_724_264).abs() < 1e-9,
        "0.06 % of 0.7071 V + 0.03 % of 1 V"
    );
    let gain_half = 0.09 / 100.0 * vrms; // the input's gain term alone
    let rule = DecisionRule::default();
    let u = rule.expanded(&[Term::rectangular("meter", meter_half)]);
    let tol = Tolerance::symmetric(gain_half, "gain term");
    assert!(tur(&tol, u) < 1.0, "TUR {}", tur(&tol, u));
    // So even a zero error is only a conditional pass at this point.
    assert_eq!(
        judge(0.0, Some(&tol), u, &rule).unwrap().0,
        Verdict::ConditionalPass
    );
}
