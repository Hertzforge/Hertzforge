//! The station's sensor library: an entry per serial, written as a new version
//! each time a person accepts a sensitivity, its earlier values kept, its file
//! form pinned by `schema/golden/sensor_library_entry.json` (set
//! `HERTZFORGE_BLESS=1` to rewrite it after a deliberate change), and a
//! sensitivity converted to a channel table row's unit or refused.

mod sensor_common;
use hertzforge_calibration::date::Date;
use hertzforge_calibration::sensor::library::{
    accept, file_stem, find, load, mv_per_eu, Entry, VERSIONS_DIR,
};
use hertzforge_calibration::sensor::record::SensorRecord;
use std::path::PathBuf;

const SHA_A: &str = "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1";
const SHA_B: &str = "b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2";

fn scratch(name: &str) -> PathBuf {
    let p = std::env::temp_dir().join(format!("hf-lib-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&p);
    p
}

/// The golden record, accepted at `mv_per_g` with a due date, under `id`.
fn accepted(id: &str, date: &str, mv_per_g: f64, due: Option<&str>) -> SensorRecord {
    let mut r = sensor_common::record();
    r.record_id = id.into();
    r.date = Date::parse(date).unwrap();
    let a = r.acceptance.as_mut().unwrap();
    a.as_left_mv_per_g = mv_per_g;
    a.due_on = due.map(|d| Date::parse(d).unwrap());
    a.at = format!("{date}T15:10:00Z");
    r.check().unwrap();
    r
}

fn golden() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/sensor_library_entry.json")
}

#[test]
fn an_acceptance_makes_an_entry_and_the_next_one_keeps_it_in_history() {
    let dir = scratch("history");
    let first = accepted("SEN-1", "2026-12-15", 10.04, Some("2027-12-15"));
    let w1 = accept(&dir, &first, SHA_A).unwrap();
    assert_eq!(w1.entry.version, 1);
    assert_eq!(w1.entry.serial, "T-2291");
    assert_eq!(w1.entry.current.sensitivity_mv_per_g, 10.04);
    assert_eq!(w1.entry.current.record_id, "SEN-1");
    assert_eq!(
        w1.entry.current.due_on,
        Some(Date::parse("2027-12-15").unwrap())
    );
    assert!(w1.entry.history.is_empty());
    assert_eq!(w1.path, dir.join("T-2291.json"));

    let second = accepted("SEN-2", "2027-06-01", 10.21, None);
    let w2 = accept(&dir, &second, SHA_B).unwrap();
    assert_eq!(w2.entry.version, 2);
    assert_eq!(w2.entry.current.sensitivity_mv_per_g, 10.21);
    assert_eq!(w2.entry.history, vec![w1.entry.current.clone()]);
    assert_eq!(w2.entry.record_ids(), ["SEN-1", "SEN-2"]);

    // Read back: the entry's file holds the second version, and every version
    // is in its own file, never replaced.
    let read = find(&dir, "T-2291").unwrap().unwrap();
    assert_eq!(read.entry, w2.entry);
    let versions = dir.join(VERSIONS_DIR).join("T-2291");
    let v1 = Entry::from_json(&std::fs::read_to_string(versions.join("v1.json")).unwrap()).unwrap();
    let v2 = Entry::from_json(&std::fs::read_to_string(versions.join("v2.json")).unwrap()).unwrap();
    assert_eq!((v1, v2), (w1.entry, w2.entry.clone()));
    let l = load(&dir);
    assert!(l.refused.is_empty(), "{:?}", l.refused);
    assert_eq!(l.entries.len(), 1);
    assert_eq!(l.by_serial("T-2291").unwrap().entry, w2.entry);
    // No scratch file is left beside the entry.
    let names: Vec<String> = std::fs::read_dir(&dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    assert!(names.iter().all(|n| !n.ends_with(".tmp")), "{names:?}");
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_record_already_taken_or_without_an_acceptance_changes_nothing() {
    let dir = scratch("refused");
    let r = accepted("SEN-1", "2026-12-15", 10.04, None);
    accept(&dir, &r, SHA_A).unwrap();
    let again = accept(&dir, &r, SHA_A).unwrap_err();
    assert!(again.contains("already taken"), "{again}");
    let mut declined = accepted("SEN-3", "2026-12-16", 10.0, None);
    declined.acceptance = None;
    let e = accept(&dir, &declined, SHA_A).unwrap_err();
    assert!(e.contains("no accepted sensitivity"), "{e}");
    let e = accept(&dir, &accepted("SEN-4", "2026-12-16", 10.0, None), "abc").unwrap_err();
    assert!(e.contains("SHA-256"), "{e}");
    assert_eq!(find(&dir, "T-2291").unwrap().unwrap().entry.version, 1);
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_version_already_on_file_is_never_replaced() {
    // Another writer got version 2 out first: this one is refused, and the
    // entry and the version on file are as that writer left them.
    let dir = scratch("race");
    accept(&dir, &accepted("SEN-1", "2026-12-15", 10.04, None), SHA_A).unwrap();
    let versions = dir.join(VERSIONS_DIR).join("T-2291");
    std::fs::write(versions.join("v2.json"), "the other writer's").unwrap();
    let e = accept(&dir, &accepted("SEN-2", "2026-12-16", 10.5, None), SHA_B).unwrap_err();
    assert!(e.contains("already on file"), "{e}");
    assert_eq!(
        std::fs::read_to_string(versions.join("v2.json")).unwrap(),
        "the other writer's"
    );
    assert_eq!(find(&dir, "T-2291").unwrap().unwrap().entry.version, 1);
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn two_serials_that_make_one_file_name_are_not_both_kept() {
    let dir = scratch("collide");
    let mut a = accepted("SEN-1", "2026-12-15", 10.0, None);
    a.sensor.serial = "LW 1234".into();
    let w = accept(&dir, &a, SHA_A).unwrap();
    assert_eq!(w.path, dir.join("LW_1234.json"));
    let mut b = accepted("SEN-2", "2026-12-15", 10.0, None);
    b.sensor.serial = "LW/1234".into();
    let e = accept(&dir, &b, SHA_B).unwrap_err();
    assert!(e.contains("cannot keep both"), "{e}");
    assert_eq!(file_stem("../x"), "_._x");
    assert_eq!(file_stem("NUL"), "_NUL");
    assert_eq!(file_stem(".hidden"), "_hidden");
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn unusable_files_are_reported_and_folders_skipped() {
    let dir = scratch("unusable");
    accept(&dir, &accepted("SEN-1", "2026-12-15", 10.0, None), SHA_A).unwrap();
    std::fs::write(dir.join("broken.json"), "{").unwrap();
    let text = std::fs::read_to_string(dir.join("T-2291.json")).unwrap();
    std::fs::write(dir.join("other.json"), &text).unwrap();
    let l = load(&dir);
    assert_eq!(l.entries.len(), 1);
    assert_eq!(l.refused.len(), 2, "{:?}", l.refused);
    assert!(l
        .refused
        .iter()
        .any(|(_, w)| w.contains("under another name")));
    assert!(load(&scratch("missing")).entries.is_empty());
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn an_entry_that_does_not_add_up_is_refused() {
    let dir = scratch("check");
    let w = accept(&dir, &accepted("SEN-1", "2026-12-15", 10.0, None), SHA_A).unwrap();
    let mut v: serde_json::Value = serde_json::from_str(&w.entry.to_json()).unwrap();
    v["version"] = serde_json::json!(3);
    assert!(Entry::from_json(&v.to_string())
        .unwrap_err()
        .contains("version"));
    let mut v: serde_json::Value = serde_json::from_str(&w.entry.to_json()).unwrap();
    v["current"]["sensitivity_mv_per_g"] = serde_json::json!(0);
    assert!(Entry::from_json(&v.to_string()).is_err());
    let mut v: serde_json::Value = serde_json::from_str(&w.entry.to_json()).unwrap();
    v["surprise"] = serde_json::json!(1);
    assert!(Entry::from_json(&v.to_string())
        .unwrap_err()
        .contains("surprise"));
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_due_date_not_after_the_record_is_refused_in_the_record() {
    let mut r = accepted("SEN-1", "2026-12-15", 10.0, None);
    r.acceptance.as_mut().unwrap().due_on = Some(r.date);
    assert!(r.check().unwrap_err().contains("not after"));
}

#[test]
fn the_golden_entry_is_what_an_entry_serializes_to() {
    let dir = scratch("golden");
    accept(
        &dir,
        &accepted("SEN-1", "2026-12-15", 10.04, Some("2027-12-15")),
        SHA_A,
    )
    .unwrap();
    let w = accept(
        &dir,
        &accepted("SEN-2", "2027-12-10", 10.11, Some("2028-12-10")),
        SHA_B,
    )
    .unwrap();
    let text = w.entry.to_json();
    if std::env::var_os("HERTZFORGE_BLESS").is_some() {
        std::fs::write(golden(), &text).unwrap();
    }
    let on_file = std::fs::read_to_string(golden())
        .unwrap()
        .replace("\r\n", "\n");
    assert_eq!(text, on_file);
    assert_eq!(Entry::from_json(&on_file).unwrap(), w.entry);
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_sensitivity_converts_to_each_acceleration_unit_and_no_other() {
    let close = |a: f64, b: f64| (a - b).abs() < 1e-12 * b.abs().max(1.0);
    assert!(close(mv_per_eu(100.0, "g").unwrap(), 100.0));
    // 100 mV/g is 10.197 mV/(m/s²).
    assert!(close(mv_per_eu(100.0, "m/s**2").unwrap(), 100.0 / 9.806_65));
    assert!(close(mv_per_eu(100.0, "m/s^2").unwrap(), 100.0 / 9.806_65));
    assert!(close(
        mv_per_eu(100.0, "mm/s**2").unwrap(),
        100.0 / 9_806.65
    ));
    // 1 g is 386.09 in/s².
    assert!(close(
        mv_per_eu(100.0, "in/s**2").unwrap(),
        100.0 * 0.0254 / 9.806_65
    ));
    assert!((mv_per_eu(386.088_6, "in/s^2").unwrap() - 1.0).abs() < 1e-6);
    for unit in ["in/s", "V", "lbf", "G", "", "furlong/fortnight**2"] {
        let e = mv_per_eu(100.0, unit).unwrap_err();
        assert!(e.contains("does not convert"), "{unit}: {e}");
    }
}
