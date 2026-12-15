//! The record's file form, pinned: `schema/golden/calibration_record.json` is
//! what [`common::record`] serializes to, and it reads back to the same record.
//! The analysis side validates the same file against
//! `schema/calibration.schema.json`. Set `HERTZFORGE_BLESS=1` to rewrite it after
//! a deliberate change to the format.

mod common;
use hertzforge_calibration::record::Record;
use std::path::PathBuf;

fn golden() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/calibration_record.json")
}

#[test]
fn the_golden_record_is_what_a_record_serializes_to() {
    let r = common::record("2026-12-15_station", "2026-12-15", common::devices());
    let text = r.to_json();
    if std::env::var_os("HERTZFORGE_BLESS").is_some() {
        std::fs::write(golden(), &text).unwrap();
    }
    let on_file = std::fs::read_to_string(golden())
        .unwrap()
        .replace("\r\n", "\n");
    assert_eq!(text, on_file);
    assert_eq!(Record::from_json(&on_file).unwrap(), r);
}

#[test]
fn an_unknown_member_is_refused() {
    let text = std::fs::read_to_string(golden()).unwrap();
    let mut v: serde_json::Value = serde_json::from_str(&text).unwrap();
    v["surprise"] = serde_json::json!(1);
    assert!(Record::from_json(&v.to_string())
        .unwrap_err()
        .contains("surprise"));
}
