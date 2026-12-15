//! The station's records on disk: written once, read back with their hash,
//! and every unusable file reported.

mod common;
use common::*;
use hertzforge_calibration::record::Record;
use hertzforge_calibration::store::{load, write_new};

fn scratch(name: &str) -> std::path::PathBuf {
    let p = std::env::temp_dir().join(format!("hf-cal-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&p);
    p
}

#[test]
fn a_record_is_written_once_and_read_back_with_its_hash() {
    let dir = scratch("once");
    let r = record("2026-12-15_r1", "2026-12-15", devices());
    let w = write_new(&dir, &r).unwrap();
    assert_eq!(w.sha256.len(), 64);
    let again = write_new(&dir, &r).unwrap_err();
    assert!(again.contains("never replaced"), "{again}");
    let l = load(&dir);
    assert!(l.refused.is_empty(), "{:?}", l.refused);
    assert_eq!(l.records.len(), 1);
    assert_eq!(l.records[0].record, r);
    assert_eq!(l.records[0].sha256, w.sha256);
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn unusable_files_are_reported_with_the_reason() {
    let dir = scratch("refused");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("broken.json"), "{").unwrap();
    let r = record("r1", "2026-12-15", devices());
    std::fs::write(dir.join("renamed.json"), r.to_json()).unwrap();
    std::fs::write(dir.join("notes.txt"), "not a record").unwrap();
    let l = load(&dir);
    assert!(l.records.is_empty());
    assert_eq!(l.refused.len(), 2, "{:?}", l.refused);
    assert!(l
        .refused
        .iter()
        .any(|(_, why)| why.contains("under another name")));
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_missing_folder_holds_nothing() {
    let l = load(&scratch("missing"));
    assert!(l.records.is_empty() && l.refused.is_empty());
}

#[test]
fn a_record_that_does_not_check_is_not_written() {
    let dir = scratch("check");
    let mut r: Record = record("r1", "2026-12-15", devices());
    r.due_on = Some(r.date);
    assert!(write_new(&dir, &r)
        .unwrap_err()
        .contains("not after its date"));
    let mut r = record("NUL", "2026-12-15", devices());
    assert!(write_new(&dir, &r).unwrap_err().contains("reserves"));
    r.record_id = "../escape".into();
    assert!(write_new(&dir, &r).is_err());
    assert!(!dir.exists() || std::fs::read_dir(&dir).unwrap().next().is_none());
    let _ = std::fs::remove_dir_all(&dir);
}
