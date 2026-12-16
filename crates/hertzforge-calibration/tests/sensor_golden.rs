//! The sensor record's file form, pinned:
//! `schema/golden/sensor_calibration_record.json` is what
//! [`sensor_common::record`] serializes to, and it reads back to the same
//! record. The analysis side validates the same file against
//! `schema/sensor-calibration.schema.json`. Set `HERTZFORGE_BLESS=1` to rewrite
//! it after a deliberate change to the format.

mod sensor_common;
use hertzforge_calibration::sensor::record::{Kind, SensorRecord};
use hertzforge_calibration::sensor::reference::ReferenceClass;
use std::path::PathBuf;

fn golden() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden/sensor_calibration_record.json")
}

fn golden_value() -> serde_json::Value {
    serde_json::from_str(&std::fs::read_to_string(golden()).unwrap()).unwrap()
}

#[test]
fn the_golden_record_is_what_a_record_serializes_to() {
    let r = sensor_common::record();
    let text = r.to_json();
    if std::env::var_os("HERTZFORGE_BLESS").is_some() {
        std::fs::write(golden(), &text).unwrap();
    }
    let on_file = std::fs::read_to_string(golden())
        .unwrap()
        .replace("\r\n", "\n");
    assert_eq!(text, on_file);
    assert_eq!(SensorRecord::from_json(&on_file).unwrap(), r);
    assert!(r.passed());
    assert_eq!(r.traceability_gap(), None);
}

#[test]
fn an_unknown_member_is_refused() {
    let mut v = golden_value();
    v["reference"]["surprise"] = serde_json::json!(1);
    assert!(SensorRecord::from_json(&v.to_string())
        .unwrap_err()
        .contains("surprise"));
}

#[test]
fn the_kind_follows_the_reference_class() {
    assert_eq!(ReferenceClass::ReferenceStandard.kind(), Kind::Calibration);
    assert_eq!(ReferenceClass::CalibratedGauge.kind(), Kind::Check);
    assert_eq!(ReferenceClass::Working.kind(), Kind::Check);
}

#[test]
fn a_kind_that_disagrees_with_the_reference_class_is_refused() {
    // The golden is a check against a calibrated gauge; calling it a
    // calibration is refused.
    let mut v = golden_value();
    v["kind"] = serde_json::json!("calibration");
    let e = SensorRecord::from_json(&v.to_string()).unwrap_err();
    assert!(e.contains("follows the reference"), "{e}");

    // So is a reference standard's comparison called a check.
    let mut v = golden_value();
    v["reference"]["reference_class"] = serde_json::json!("reference_standard");
    assert!(SensorRecord::from_json(&v.to_string())
        .unwrap_err()
        .contains("follows the reference"));

    // The two agreeing again are read.
    v["kind"] = serde_json::json!("calibration");
    assert_eq!(
        SensorRecord::from_json(&v.to_string()).unwrap().kind,
        Kind::Calibration
    );
}

#[test]
fn a_record_with_neither_station_record_nor_swap_is_refused() {
    let mut v = golden_value();
    let o = v.as_object_mut().unwrap();
    o.remove("station_record");
    SensorRecord::from_json(&v.to_string()).unwrap();
    v.as_object_mut().unwrap().remove("channel_swap");
    assert!(SensorRecord::from_json(&v.to_string())
        .unwrap_err()
        .contains("mismatch is not accounted for"));
}

#[test]
fn a_mounting_with_no_stated_relative_motion_is_refused() {
    let mut v = golden_value();
    v["mounting"]
        .as_object_mut()
        .unwrap()
        .remove("relative_motion_pct");
    assert!(SensorRecord::from_json(&v.to_string())
        .unwrap_err()
        .contains("relative motion"));
}

#[test]
fn a_working_reference_without_its_source_is_refused() {
    let mut v = golden_value();
    v["reference"]["reference_class"] = serde_json::json!("working");
    assert!(SensorRecord::from_json(&v.to_string())
        .unwrap_err()
        .contains("names the record"));
    v["reference"]["source_record"] = serde_json::json!("2026-11-20_sensor_R-0417");
    SensorRecord::from_json(&v.to_string()).unwrap();
}

#[test]
fn an_out_of_date_reference_is_reported_as_not_traceable() {
    let mut r = sensor_common::record();
    r.reference.due_on = Some(sensor_common::d("2026-12-14"));
    assert!(r.traceability_gap().unwrap().contains("was due"));
}

#[test]
fn the_example_sensor_specifications_load() {
    let a = sensor_common::reference_spec();
    let b = sensor_common::dut_spec();
    assert_eq!(a.nominal_mv_per_g, 100.0);
    assert_eq!(b.nominal_mv_per_g, 10.0);
    assert_eq!(b.response_tolerance(1000.0).unwrap().upper, 5.0);
}

#[test]
fn a_sensor_record_is_written_once_beside_the_station_records() {
    use hertzforge_calibration::store;
    let root = std::env::temp_dir().join(format!("hf-sensor-store-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&root);
    let dir = store::sensor_dir(&root);
    assert_eq!(dir, root.join("calibration").join("sensors"));
    let r = sensor_common::record();
    let (path, sha256) = store::write_new_sensor(&dir, &r).unwrap();
    assert_eq!(path, dir.join(format!("{}.json", r.record_id)));
    assert_eq!(sha256.len(), 64);
    assert_eq!(
        SensorRecord::from_json(&std::fs::read_to_string(&path).unwrap()).unwrap(),
        r
    );
    let again = store::write_new_sensor(&dir, &r).unwrap_err();
    assert!(again.contains("never replaced"), "{again}");
    // A record that does not check is not written.
    let mut bad = r.clone();
    bad.record_id = "another".into();
    bad.station_record = None;
    bad.channel_swap = None;
    assert!(store::write_new_sensor(&dir, &bad).is_err());
    assert!(!dir.join("another.json").exists());
    std::fs::remove_dir_all(&root).unwrap();
}
