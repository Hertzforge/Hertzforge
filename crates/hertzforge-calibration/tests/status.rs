//! Which record applies to the hardware bound now, and its status by date.

mod common;
use common::*;
use hertzforge_calibration::record::Kind;
use hertzforge_calibration::status::{assess, MatchBy, Policy, State};
use hertzforge_calibration::uncertainty::Verdict;

#[test]
fn a_matching_record_is_current_then_due_soon_then_expired() {
    let recs = vec![record("r1", "2026-12-15", devices())];
    let p = Policy::default();
    let a = assess(&recs, &devices(), d("2027-06-01"), &p);
    assert_eq!(
        (a.state, a.matched_by),
        (State::Current, Some(MatchBy::Serial))
    );
    assert_eq!(a.due_on, Some(d("2027-12-15")));
    assert_eq!(
        assess(&recs, &devices(), d("2027-11-15"), &p).state,
        State::DueSoon
    );
    // In date through the due date, expired the day after.
    assert_eq!(
        assess(&recs, &devices(), d("2027-12-15"), &p).state,
        State::DueSoon
    );
    let a = assess(&recs, &devices(), d("2027-12-16"), &p);
    assert_eq!((a.state, a.days_to_due), (State::Expired, Some(-1)));
}

#[test]
fn a_swapped_device_stops_every_record_for_the_old_set_from_matching() {
    let recs = vec![record("r1", "2026-12-15", devices())];
    let mut swapped = devices();
    swapped[1].serial = "B999".into();
    let a = assess(&recs, &swapped, d("2027-01-01"), &Policy::default());
    assert_eq!(
        (a.state, a.record_id.as_deref()),
        (State::DoesNotMatch, Some("r1"))
    );
    let mut more = devices();
    more.push(device("in2", "Example input", "B201"));
    assert_eq!(
        assess(&recs, &more, d("2027-01-01"), &Policy::default()).state,
        State::DoesNotMatch
    );
    assert_eq!(
        assess(&[], &devices(), d("2027-01-01"), &Policy::default()).state,
        State::NotCalibrated
    );
}

#[test]
fn a_device_with_no_serial_matches_by_name_and_says_so() {
    let mut nameless = devices();
    nameless[0].serial.clear();
    let recs = vec![record("r1", "2026-12-15", nameless.clone())];
    let a = assess(&recs, &nameless, d("2027-01-01"), &Policy::default());
    assert_eq!(
        (a.state, a.matched_by),
        (State::Current, Some(MatchBy::Name))
    );
    assert!(a.words().contains("by device name"));
    // A serial on one side only is not a match by name.
    assert_eq!(
        assess(&recs, &devices(), d("2027-01-01"), &Policy::default()).state,
        State::DoesNotMatch
    );
}

#[test]
fn the_newest_matching_calibration_applies_and_a_verification_never_does() {
    let older = record("r1", "2026-01-10", devices());
    let newer = record("r2", "2026-12-15", devices());
    let mut verify = record("v1", "2027-03-01", devices());
    verify.kind = Kind::Verification;
    verify.corrections.clear();
    verify.due_on = None;
    let recs = vec![newer.clone(), verify, older];
    let a = assess(&recs, &devices(), d("2027-04-01"), &Policy::default());
    assert_eq!(a.record_id.as_deref(), Some("r2"));
}

#[test]
fn a_calibration_that_left_a_point_out_of_tolerance_is_not_in_calibration() {
    let mut r = record("r1", "2026-12-15", devices());
    r.points[0].as_left.as_mut().unwrap().verdict = Verdict::ConditionalFail;
    let a = assess(&[r], &devices(), d("2027-01-01"), &Policy::default());
    assert_eq!(a.state, State::OutOfTolerance);
    assert!(!a.state.is_in_calibration());
}

#[test]
fn a_reference_with_no_calibration_date_is_reported_as_not_traceable() {
    let mut r = record("r1", "2026-12-15", devices());
    r.references[0].due_on = None;
    let a = assess(
        &[r.clone()],
        &devices(),
        d("2027-01-01"),
        &Policy::default(),
    );
    assert_eq!(
        a.state,
        State::Current,
        "traceability is reported, not a state of its own"
    );
    assert!(a.words().contains("not traceable"));
    r.references[0].due_on = Some(d("2026-12-01"));
    assert!(r
        .traceability_gap()
        .unwrap()
        .contains("was due for calibration on 2026-12-01"));
}
