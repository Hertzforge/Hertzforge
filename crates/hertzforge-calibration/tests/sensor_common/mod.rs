//! A complete sensor comparison for the tests: a 10 mV/g sensor checked against
//! a 100 mV/g gauge with a calibration card, side by side on the shaker's table,
//! with the channels swapped. The points are synthetic: each starts from a
//! literal ratio, the swap's result, and the rest is the module's own
//! arithmetic, so the record is what the arithmetic gives and the budget test
//! can redo it by hand. Nothing pinned passes through trigonometry, whose last
//! bit can differ between platforms.
#![allow(dead_code)]

use hertzforge_calibration::date::Date;
use hertzforge_calibration::record::Procedure;
use hertzforge_calibration::sensor::budget::{judge_point, BudgetInputs, ChannelMatch};
use hertzforge_calibration::sensor::math::{deviation, linearity, sensitivity, swap, Phasor};
use hertzforge_calibration::sensor::record::*;
use hertzforge_calibration::sensor::reference::{
    ReferenceClass, ReferenceGauge, SensitivityPoint, StatedUncertainty,
};
use hertzforge_calibration::sensor::spec::SensorSpec;
use hertzforge_calibration::sensor::{Ratio, Swap};
use hertzforge_calibration::uncertainty::{DecisionRule, Distribution};
use std::path::PathBuf;

pub fn spec_file(name: &str) -> SensorSpec {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("specs/sensors")
        .join(name);
    SensorSpec::from_json(&std::fs::read_to_string(path).unwrap()).unwrap()
}

pub fn reference_spec() -> SensorSpec {
    spec_file("generic-100mv-iepe.json")
}

pub fn dut_spec() -> SensorSpec {
    spec_file("generic-10mv-iepe.json")
}

pub fn d(s: &str) -> Date {
    Date::parse(s).unwrap()
}

/// A gauge with a card: 101.3 mV/g at 100 Hz, ±2 % with no confidence stated.
pub fn reference() -> ReferenceGauge {
    ReferenceGauge {
        make: "Generic".into(),
        model: "Generic 100 mV/g IEPE".into(),
        serial: "R-0417".into(),
        reference_class: ReferenceClass::CalibratedGauge,
        certificate: "CARD-0912".into(),
        calibrated_on: Some(d("2026-09-12")),
        due_on: Some(d("2027-09-12")),
        sensitivity: vec![SensitivityPoint {
            hz: 100.0,
            mv_per_g: 101.3,
            phase_deg: None,
            uncertainty: None,
        }],
        uncertainty: Some(StatedUncertainty {
            pct: 2.0,
            distribution: Distribution::Rectangular,
        }),
        spec: Some("Generic 100 mV/g IEPE".into()),
        response_pct: None,
        source_record: None,
    }
}

pub fn mounting() -> Mounting {
    Mounting {
        arrangement: Arrangement::SideBySide,
        torque_nm: Some(2.0),
        adapter: "10-32 studs into the table, a film of grease on each face".into(),
        relative_motion_pct: Some(0.5),
        relative_motion_statement: String::new(),
    }
}

/// The channels' mismatch the swap must cancel: A over B.
pub const CHANNEL_GAIN: f64 = 1.004;
pub const CHANNEL_PHASE_DEG: f64 = 0.3;
pub const SWAP_RESIDUAL_PCT: f64 = 0.05;
pub const SIDE_MOTION_PCT: f64 = 10.0;
pub const RESOLUTION_PCT: f64 = 0.001;
pub const REMOUNTS: [f64; 3] = [10.02, 10.05, 10.04];
pub const REFERENCE_BLOCKS: [f64; 5] = [0.0991, 0.0992, 0.0990, 0.0993, 0.0989];

pub fn inputs<'a>(
    reference: &'a ReferenceGauge,
    reference_spec: Option<&'a SensorSpec>,
    mounting: &'a Mounting,
) -> BudgetInputs<'a> {
    BudgetInputs {
        reference,
        reference_spec,
        channel: ChannelMatch::Swap {
            residual_pct: SWAP_RESIDUAL_PCT,
        },
        side_motion_pct: SIDE_MOTION_PCT,
        dut_transverse_pct: dut_spec().transverse_max_pct,
        reference_transverse_pct: reference_spec.map_or(5.0, |s| s.transverse_max_pct),
        mounting,
        resolution_pct: RESOLUTION_PCT,
    }
}

/// Both connections of one point, from the true ratio, through the channels'
/// mismatch, combined.
pub fn swapped(level_v: f64, true_ratio: f64, true_phase_deg: f64) -> Swap {
    let a = Phasor::from_polar(CHANNEL_GAIN, CHANNEL_PHASE_DEG);
    let mul = |p: Phasor, q: Phasor| Phasor {
        re: p.re * q.re - p.im * q.im,
        im: p.re * q.im + p.im * q.re,
    };
    let x_ref = Phasor::from_polar(level_v, 20.0);
    let x_dut = Phasor::from_polar(level_v * true_ratio, 20.0 + true_phase_deg);
    let r1 = Ratio::of(mul(a, x_dut), x_ref).unwrap();
    let r2 = Ratio::of(x_dut, mul(a, x_ref)).unwrap();
    swap(r1, r2).unwrap()
}

/// A value rounded to nine decimals, so a figure that passes through the
/// platform's logarithm is the same bytes on every platform.
fn r9(x: f64) -> f64 {
    (x * 1e9).round() / 1e9
}

/// One point from its combined ratio (the swap's result, given as a literal so
/// the golden file does not depend on the platform's trigonometry).
#[allow(clippy::too_many_arguments)]
fn point(
    hz: f64,
    level_g: f64,
    ratio: f64,
    ratio_phase_deg: f64,
    blocks: &[f64],
    at_reference: Option<f64>,
    coherence: f64,
    distortion_pct: f64,
) -> FrequencyPoint {
    let reference = reference();
    let rs = reference_spec();
    let mount = mounting();
    let inp = inputs(&reference, Some(&rs), &mount);
    let s_ref = reference.at(hz).unwrap();
    let combined = Ratio {
        magnitude: ratio,
        phase_deg: ratio_phase_deg,
    };
    let (s, phase) = sensitivity(s_ref.mv_per_g, s_ref.phase_deg, combined);
    let terms = inp.terms(hz, blocks, &REMOUNTS).unwrap();
    let (dev_pct, dev_db) = deviation(s, at_reference.unwrap_or(s));
    let (error, tol) = match at_reference {
        None => {
            let spec = dut_spec();
            (
                (s / spec.nominal_mv_per_g - 1.0) * 100.0,
                Some(spec.sensitivity_tolerance()),
            )
        }
        Some(_) => (dev_pct, dut_spec().response_tolerance(hz)),
    };
    FrequencyPoint {
        hz,
        level_g,
        ratio,
        ratio_phase_deg,
        reference_mv_per_g: s_ref.mv_per_g,
        sensitivity_mv_per_g: s,
        phase_deg: phase,
        deviation_pct: dev_pct,
        deviation_db: r9(dev_db),
        coherence: Some(coherence),
        distortion_pct: Some(distortion_pct),
        result: judge_point(error, tol, terms, &DecisionRule::default()).unwrap(),
    }
}

/// A value rounded to twelve decimals. The file keeps such a figure in few
/// enough digits that it reads back to the same bits.
fn r12(x: f64) -> f64 {
    (x * 1e12).round() / 1e12
}

/// A point as the golden file holds it: each computed figure to twelve
/// decimals.
pub fn tidy(mut p: FrequencyPoint) -> FrequencyPoint {
    p.sensitivity_mv_per_g = r12(p.sensitivity_mv_per_g);
    p.deviation_pct = r12(p.deviation_pct);
    let j = &mut p.result;
    j.error_pct = r12(j.error_pct);
    j.expanded_pct = r12(j.expanded_pct);
    j.tur = j.tur.map(r12);
    for t in &mut j.terms {
        t.value = r12(t.value);
    }
    p
}

/// The reference point: 100 Hz at 1 g, ratio 0.0991 at −0.4°.
pub fn reference_point() -> FrequencyPoint {
    point(
        100.0,
        1.0,
        0.0991,
        -0.4,
        &REFERENCE_BLOCKS,
        None,
        0.9999,
        0.4,
    )
}

pub fn record() -> SensorRecord {
    let raw = reference_point();
    let s0 = raw.sensitivity_mv_per_g;
    let reference_point = tidy(raw);
    let response = vec![
        tidy(point(
            20.0,
            1.0,
            0.098_703_6,
            0.8,
            &[0.09871, 0.09873, 0.09868, 0.09872, 0.09869],
            Some(s0),
            0.9996,
            0.6,
        )),
        tidy(point(
            1000.0,
            1.0,
            0.100_289_2,
            -1.5,
            &[0.10029, 0.10030, 0.10026, 0.10031, 0.10028],
            Some(s0),
            0.9998,
            0.3,
        )),
    ];
    let levels = [(1.0, 10.04), (5.0, 10.03), (10.0, 10.05)];
    let (mean, worst) = linearity(&levels.map(|l| l.1)).unwrap();
    SensorRecord {
        format: SENSOR_RECORD_FORMAT.into(),
        record_id: "2026-12-15_sensor_T-2291".into(),
        kind: ReferenceClass::CalibratedGauge.kind(),
        procedure: Procedure {
            name: "accelerometer comparison".into(),
            version: "1".into(),
            software: "test".into(),
        },
        date: d("2026-12-15"),
        written_at: "2026-12-15T15:12:00Z".into(),
        operator: "operator".into(),
        ambient_c: Some(22.8),
        sensor: Sensor {
            make: "Generic".into(),
            model: "Generic 10 mV/g IEPE".into(),
            serial: "T-2291".into(),
            interface: Interface::Iepe,
            spec: Some("Generic 10 mV/g IEPE".into()),
            teds: None,
        },
        mounting: mounting(),
        reference: reference(),
        station_record: Some(StationInForce {
            record_id: "2026-12-15_station".into(),
            sha256: "5d1c4a0e9b7f3e2a6c8d0b1f4e7a9c3d2b5e8f1a0c6d9e2b7f4a1c8e3d6b9f0a".into(),
        }),
        channel_swap: Some(ChannelSwap {
            hz: 100.0,
            channel_gain_ratio: CHANNEL_GAIN,
            channel_phase_deg: CHANNEL_PHASE_DEG,
            residual_pct: SWAP_RESIDUAL_PCT,
        }),
        shaker: "small permanent-magnet shaker, 100 N, with its amplifier".into(),
        decision_rule: DecisionRule::default(),
        results: Results {
            nominal_mv_per_g: Some(dut_spec().nominal_mv_per_g),
            reference_point,
            response,
            linearity: Some(Linearity {
                hz: 100.0,
                levels: levels
                    .iter()
                    .map(|&(level_g, s)| Level {
                        level_g,
                        sensitivity_mv_per_g: s,
                    })
                    .collect(),
                mean_mv_per_g: r12(mean),
                max_deviation_pct: r12(worst),
            }),
        },
        acceptance: Some(Acceptance {
            as_found_mv_per_g: Some(10.12),
            as_left_mv_per_g: 10.04,
            by: "operator".into(),
            at: "2026-12-15T15:10:00Z".into(),
            due_on: Some(d("2027-12-15")),
        }),
        statements: vec![
            "A check against a gauge with a calibration card, not a reference standard.".into(),
            "Traceable through the reference accelerometer named, by its card.".into(),
            "Not an accredited certificate.".into(),
        ],
    }
}
