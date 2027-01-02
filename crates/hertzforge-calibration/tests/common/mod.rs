//! A small, complete record and a reference meter specification for the tests.
//! The meter's figures are those of a typical 6½-digit bench meter's published
//! 1-year table; the record is synthetic.
#![allow(dead_code)]

use hertzforge_calibration::correction::Correction;
use hertzforge_calibration::date::Date;
use hertzforge_calibration::record::*;
use hertzforge_calibration::spec::{Coupling, Spec};
use hertzforge_calibration::uncertainty::{DecisionRule, Term, Tolerance, Verdict};

pub const METER: &str = r#"{
  "format": "hertzforge-spec/1",
  "model": "Example 6.5-digit meter",
  "role": "reference",
  "source": "test fixture: a 6.5-digit bench meter's 1-year accuracy table, TCAL ± 5 °C",
  "interval_days": 365,
  "lines": [
    {"function": "dc_voltage", "range_v": 1, "pct_reading": 0.0025, "pct_range": 0.0006},
    {"function": "dc_voltage", "range_v": 10, "pct_reading": 0.0025, "pct_range": 0.0005},
    {"function": "ac_voltage", "range_v": 1, "f_lo_hz": 10, "f_hi_hz": 20000, "pct_reading": 0.06, "pct_range": 0.03},
    {"function": "ac_voltage", "range_v": 10, "f_lo_hz": 10, "f_hi_hz": 20000, "pct_reading": 0.06, "pct_range": 0.03},
    {"function": "frequency", "range_v": 10, "f_lo_hz": 1000, "f_hi_hz": 300000, "pct_reading": 0.009}
  ]
}"#;

pub fn meter() -> Spec {
    Spec::from_json(METER).unwrap()
}

pub fn d(s: &str) -> Date {
    Date::parse(s).unwrap()
}

pub fn device(id: &str, product: &str, serial: &str) -> Device {
    Device {
        device_id: id.into(),
        product: product.into(),
        serial: serial.into(),
    }
}

pub fn devices() -> Vec<Device> {
    vec![
        device("out1", "Example output", "A100"),
        device("in1", "Example input", "B200"),
    ]
}

pub fn out_ch(n: u32) -> ChannelRef {
    ChannelRef {
        device_id: "out1".into(),
        channel: format!("ao{n}"),
        direction: Direction::Output,
    }
}

pub fn in_ch(n: u32) -> ChannelRef {
    ChannelRef {
        device_id: "in1".into(),
        channel: format!("ai{n}"),
        direction: Direction::Input,
    }
}

fn measurement(error: f64, verdict: Verdict) -> Measurement {
    Measurement {
        reference: Some(4.0),
        station: 4.0 + error,
        error,
        terms: vec![Term::rectangular(
            "reference meter, 1-year specification",
            0.00015,
        )],
        expanded: 0.000_173_205_080_756_887_7,
        tur: Some(27.85),
        verdict,
    }
}

/// A calibration made on `date`, due a year later, with one input point and
/// one correction.
pub fn record(id: &str, date: &str, devices: Vec<Device>) -> Record {
    let date = d(date);
    Record {
        format: RECORD_FORMAT.into(),
        record_id: id.into(),
        kind: Kind::Calibration,
        date,
        written_at: format!("{date}T12:00:00Z"),
        operator: "operator".into(),
        ambient_c: Some(22.5),
        warm_up_min: Some(30.0),
        procedure: Procedure {
            name: "station calibration".into(),
            version: "1".into(),
            software: "test".into(),
        },
        station: Station {
            backend: "example".into(),
            devices,
            rate_hz: None,
            driver: String::new(),
        },
        references: vec![Reference {
            identity: "EXAMPLE,METER,0001,1.0".into(),
            model: "Example 6.5-digit meter".into(),
            serial: "0001".into(),
            calibrated_on: Some(d("2026-06-01")),
            due_on: Some(d("2027-06-01")),
            certificate: "C-1".into(),
        }],
        acknowledgment: Some(Acknowledgment {
            by: "operator".into(),
            at: format!("{date}T11:00:00Z"),
            statements: vec![
                "Calibration is about to start.".into(),
                "The drive outputs are disconnected from the amplifier.".into(),
            ],
        }),
        decision_rule: DecisionRule::default(),
        points: vec![Point {
            channel: in_ch(0),
            quantity: Quantity::DcVoltage,
            range_v: 5.0,
            coupling: Some(Coupling::Dc),
            hz: None,
            nominal: 4.0,
            tolerance: Some(Tolerance::symmetric(
                0.004824,
                "input specification, dc_voltage, 5 V range",
            )),
            as_found: measurement(0.0021, Verdict::Pass),
            as_left: Some(measurement(0.0000125, Verdict::Pass)),
        }],
        corrections: vec![ChannelCorrection {
            channel: in_ch(0),
            range_v: 5.0,
            coupling: Some(Coupling::Dc),
            correction: Correction {
                gain: 1.000_5,
                offset_v: 0.000_1,
            },
            rate_hz: None,
            gain_per_hz: None,
            replaces: None,
        }],
        interval_days: 365,
        due_on: Some(date.add_days(365)),
        statements: vec!["Traceable through the reference instrument named.".into()],
    }
}
