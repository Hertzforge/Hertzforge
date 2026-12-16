//! A comparison point's budget, worked by hand and checked against what the
//! module computes and what the golden record holds.
//!
//! The finding it pins: a 10 mV/g sensor checked against a gauge whose card
//! gives ±2 % at 100 Hz is judged outright at the card's frequency (TUR just
//! over 4 against a ±10 % tolerance), and only conditionally away from it,
//! where the gauge's own ±5 % flatness dominates the budget.

mod sensor_common;
use hertzforge_calibration::sensor::budget::{BudgetInputs, ChannelMatch};
use hertzforge_calibration::sensor::record::{Arrangement, Mounting};
use hertzforge_calibration::uncertainty::{Distribution, Verdict};
use sensor_common::*;

const ROOT3: f64 = 1.732_050_807_568_877_2;

/// The standard uncertainties of the reference point, by hand, in the order
/// the budget lists them.
fn by_hand() -> Vec<(&'static str, f64)> {
    let mean: f64 = (10.02 + 10.05 + 10.04) / 3.0;
    let remount_sd = (((10.02 - mean) * (10.02 - mean)
        + (10.05 - mean) * (10.05 - mean)
        + (10.04 - mean) * (10.04 - mean))
        / 2.0)
        .sqrt()
        / mean
        * 100.0;
    vec![
        ("reference sensitivity", 2.0 / ROOT3),
        // Blocks 0.0991 ± 0.0001, ± 0.0002: s = 0.0001·√(10/4), over √5.
        ("ratio noise", 100.0 * 0.0001 / 0.0991 * 0.5f64.sqrt()),
        ("channel swap residual", 0.05 / ROOT3),
        ("repeatability", remount_sd),
        // 10 % side motion × 5 % transverse sensitivity.
        ("transverse", 0.5 / ROOT3),
        ("mounting relative motion", 0.5 / ROOT3),
        ("resolution", 0.0005 / ROOT3),
    ]
}

#[test]
fn the_reference_point_budget_is_the_hand_worked_one() {
    let p = reference_point();
    let hand = by_hand();
    assert_eq!(p.result.terms.len(), hand.len());
    for (t, (name, u)) in p.result.terms.iter().zip(&hand) {
        assert!(t.name.starts_with(name), "{} is not {name}", t.name);
        assert!((t.standard() - u).abs() < 1e-12, "{name}: {}", t.standard());
    }
    assert!((hand[3].1 - 0.152_194_476_750).abs() < 1e-9);
    let u = hand.iter().map(|(_, u)| u * u).sum::<f64>().sqrt();
    assert!((u - 1.236_562_899_801_6).abs() < 1e-9);
    assert!((p.result.expanded_pct - 2.0 * u).abs() < 1e-12);
    assert!((p.result.expanded_pct - 2.473_125_799_6).abs() < 1e-9);

    // 101.3 mV/g × 0.0991 = 10.03883 mV/g, +0.3883 % from 10 mV/g nominal.
    assert!((p.sensitivity_mv_per_g - 10.038_83).abs() < 1e-12);
    assert!((p.result.error_pct - 0.3883).abs() < 1e-9);
    let tur = p.result.tur.unwrap();
    assert!((tur - 10.0 / (2.0 * u)).abs() < 1e-12);
    assert!((tur - 4.043_465_965_9).abs() < 1e-9);
    assert_eq!(p.result.verdict, Verdict::Pass);
    assert_eq!(p.deviation_pct, 0.0);
}

#[test]
fn away_from_the_cards_frequency_the_gauges_flatness_is_in_the_budget() {
    let r = record();
    let p = r.results.response.iter().find(|p| p.hz == 1000.0).unwrap();
    let flat = &p.result.terms[1];
    assert!(flat.name.contains("away from 100 Hz"), "{}", flat.name);
    assert!(flat.name.contains("Generic 100 mV/g IEPE"));
    assert_eq!(flat.value, 5.0, "the ±5 % band holds 1 kHz");
    assert_eq!(flat.distribution, Distribution::Rectangular);
    assert!((p.deviation_pct - 1.2).abs() < 1e-9);
    assert!((p.result.expanded_pct - 6.279_300_433_8).abs() < 1e-9);
    assert!((p.result.tur.unwrap() - 0.796_267_044_8).abs() < 1e-9);
    assert_eq!(p.result.verdict, Verdict::ConditionalPass);
}

#[test]
fn the_golden_records_points_are_the_arithmetics() {
    let golden = std::fs::read_to_string(
        std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../schema/golden/sensor_calibration_record.json"),
    )
    .unwrap();
    let on_file = hertzforge_calibration::sensor::SensorRecord::from_json(&golden).unwrap();
    let (f, p) = (&on_file.results.reference_point, reference_point());
    assert!((f.sensitivity_mv_per_g - p.sensitivity_mv_per_g).abs() < 1e-11);
    assert!((f.result.expanded_pct - p.result.expanded_pct).abs() < 1e-11);
    assert!((f.result.tur.unwrap() - p.result.tur.unwrap()).abs() < 1e-11);
    assert_eq!(f.result.verdict, p.result.verdict);
    for (a, b) in f.result.terms.iter().zip(&p.result.terms) {
        assert_eq!(a.name, b.name);
        assert!((a.value - b.value).abs() < 1e-11, "{}", a.name);
    }
}

#[test]
fn the_swap_in_the_fixture_recovers_the_ratio_it_was_made_from() {
    let s = swapped(0.1013, 0.0991, -0.4);
    assert!((s.ratio.magnitude / 0.0991 - 1.0).abs() < 1e-12);
    assert!((s.ratio.phase_deg + 0.4).abs() < 1e-9);
    assert!((s.channel_gain_ratio - CHANNEL_GAIN).abs() < 1e-12);
    assert!((s.channel_phase_deg - CHANNEL_PHASE_DEG).abs() < 1e-9);
}

#[test]
fn a_one_value_reference_with_no_stated_flatness_is_refused_away_from_its_frequency() {
    let reference = reference();
    let mount = mounting();
    let inp = inputs(&reference, None, &mount);
    // At the card's frequency nothing about flatness is needed.
    let at_card = inp.terms(100.0, &REFERENCE_BLOCKS, &[]).unwrap();
    assert!(at_card
        .iter()
        .all(|t| !t.name.contains("frequency response")));
    // Away from it, neither a specification nor a figure: refused, not invented.
    let e = inp.terms(1000.0, &REFERENCE_BLOCKS, &[]).unwrap_err();
    assert!(
        e.contains("nothing states its frequency response at 1000 Hz"),
        "{e}"
    );

    // An entered figure is used, and says it was entered.
    let mut entered = reference.clone();
    entered.response_pct = Some(7.0);
    let inp = inputs(&entered, None, &mount);
    let t = inp.terms(1000.0, &REFERENCE_BLOCKS, &[]).unwrap();
    let flat = t
        .iter()
        .find(|t| t.name.contains("frequency response"))
        .unwrap();
    assert_eq!(flat.value, 7.0);
    assert!(flat.name.contains("entered by the operator"));

    // A specification that does not reach the frequency is no statement there.
    let spec = reference_spec();
    let inp = inputs(&reference, Some(&spec), &mount);
    assert!(inp.terms(10_000.0, &REFERENCE_BLOCKS, &[]).is_ok());
    assert!(reference
        .at(20_000.0)
        .is_ok_and(|a| a.away_from_hz.is_some()));
    assert!(inp.terms(20_000.0, &REFERENCE_BLOCKS, &[]).is_err());
}

#[test]
fn a_specification_for_another_model_is_refused() {
    let reference = reference();
    let other = dut_spec();
    let mount = mounting();
    let inp = inputs(&reference, Some(&other), &mount);
    assert!(inp
        .terms(1000.0, &REFERENCE_BLOCKS, &[])
        .unwrap_err()
        .contains("names the specification"));
}

#[test]
fn a_table_reference_needs_no_flatness_term_inside_its_table() {
    use hertzforge_calibration::sensor::reference::{ReferenceClass, SensitivityPoint};
    let mut r = reference();
    r.reference_class = ReferenceClass::ReferenceStandard;
    r.spec = None;
    r.sensitivity = [(10.0, 100.9), (100.0, 101.3), (1000.0, 101.8)]
        .iter()
        .map(|&(hz, mv)| SensitivityPoint {
            hz,
            mv_per_g: mv,
            phase_deg: None,
            uncertainty: None,
        })
        .collect();
    let mount = mounting();
    let inp = inputs(&r, None, &mount);
    let t = inp.terms(500.0, &REFERENCE_BLOCKS, &[]).unwrap();
    assert!(t.iter().all(|t| !t.name.contains("frequency response")));
    assert!(inp
        .terms(2000.0, &REFERENCE_BLOCKS, &[])
        .unwrap_err()
        .contains("outside"));
}

#[test]
fn the_channel_term_follows_the_station_record_when_not_swapped() {
    let reference = reference();
    let spec = reference_spec();
    let mount = mounting();
    let inp = BudgetInputs {
        channel: ChannelMatch::Station {
            record_id: "2026-12-15_station".into(),
            gain_db: 0.04,
        },
        ..inputs(&reference, Some(&spec), &mount)
    };
    let t = inp.terms(100.0, &REFERENCE_BLOCKS, &[]).unwrap();
    let ch = t.iter().find(|t| t.name.starts_with("channel")).unwrap();
    assert!(ch.name.contains("station record 2026-12-15_station"));
    // ±0.04 dB is ±0.4616 %.
    assert!((ch.value - 0.461_579_8).abs() < 1e-6, "{}", ch.value);
    assert!(t.iter().all(|t| !t.name.contains("swap")));
}

#[test]
fn ratio_noise_needs_repeated_blocks() {
    let reference = reference();
    let spec = reference_spec();
    let mount = mounting();
    let inp = inputs(&reference, Some(&spec), &mount);
    assert!(inp
        .terms(100.0, &[0.0991], &[])
        .unwrap_err()
        .contains("two or more"));
}

#[test]
fn no_relative_motion_is_claimed_only_on_the_references_face_with_a_statement() {
    let reference = reference();
    let spec = reference_spec();
    let mut mount = Mounting {
        relative_motion_pct: None,
        ..mounting()
    };
    let try_it =
        |m: &Mounting| inputs(&reference, Some(&spec), m).terms(100.0, &REFERENCE_BLOCKS, &[]);
    assert!(try_it(&mount).unwrap_err().contains("not stacked"));
    mount.arrangement = Arrangement::StackedOnBlock;
    mount.relative_motion_pct = Some(0.0);
    assert!(try_it(&mount).is_err());
    mount.arrangement = Arrangement::StackedOnReference;
    assert!(try_it(&mount).unwrap_err().contains("state why"));
    mount.relative_motion_statement =
        "the test sensor is on the reference's top face, one rigid stack".into();
    let t = try_it(&mount).unwrap();
    let m = t
        .iter()
        .find(|t| t.name.starts_with("mounting relative motion"))
        .unwrap();
    assert_eq!(m.value, 0.0);
}

#[test]
fn the_transverse_term_takes_the_larger_of_the_two_gauges() {
    let reference = reference();
    let spec = reference_spec();
    let mount = mounting();
    for (dut, refr) in [(5.0, 2.0), (2.0, 5.0)] {
        let inp = BudgetInputs {
            dut_transverse_pct: dut,
            reference_transverse_pct: refr,
            ..inputs(&reference, Some(&spec), &mount)
        };
        let t = inp.terms(100.0, &REFERENCE_BLOCKS, &[]).unwrap();
        let tr = t.iter().find(|t| t.name.starts_with("transverse")).unwrap();
        // 10 % side motion × 5 %.
        assert!(
            (tr.value - 0.5).abs() < 1e-15,
            "{dut}, {refr}: {}",
            tr.value
        );
        assert_eq!(tr.distribution, Distribution::Rectangular);
    }
}
