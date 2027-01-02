//! A protection that trips while a Mixed Mode run identifies ends the run there, by
//! name: not at the coherence gate, and not without a reason.

mod common;
use common::*;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::Backend;
use hertzforge_mixed::{MixedError, MixedService, MixedState, MixedTripKind};
use std::sync::atomic::Ordering;

fn identify(table: ChannelTable) -> (MixedService, Result<(), MixedError>) {
    identify_on(station(DELAY), table)
}

fn identify_on(
    station: Box<dyn Backend>,
    table: ChannelTable,
) -> (MixedService, Result<(), MixedError>) {
    let mut s = MixedService::new(
        config(vec![floor(0.01), tone("t1", fixed(250.0), 0.8)]),
        table,
        station,
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap()
    .with_block_frames(BLOCK);
    s.arm().unwrap();
    let r = s.run_sysid(0);
    (s, r)
}

fn assert_ended(s: &mut MixedService, r: Result<(), MixedError>) {
    let words = r
        .expect_err("the identification went on after its trip")
        .to_string();
    // Words for a person, not the core's own form of the trip.
    assert!(
        words.contains("the identification was stopped. "),
        "{words}"
    );
    assert!(!words.contains(['{', '}', '_']), "{words}");
    assert_eq!(s.state(), MixedState::Aborted);
    assert!(s.end_reason().is_some());
    assert!(s.drive_is_zero());
    assert!(s.coherence_gate().is_err());
}

#[test]
fn an_input_overload_ends_the_identification_and_is_named() {
    let mut t = table();
    t.channels[0].range_max = 0.1;
    let (mut s, r) = identify(t);
    assert!(
        matches!(
            s.trip().map(|t| &t.kind),
            Some(MixedTripKind::Overload { channel_index: 0 })
        ),
        "{:?} in {:?}",
        s.trip(),
        s.state()
    );
    // The noise ends with the trip: played on, this identification takes 6.2 s.
    let at = s.trip().unwrap().t_s;
    assert!(at < 5.0, "ended {at} s into the identification");
    assert_ended(&mut s, r);
}

/// The record is in and the noise is on its way out, down to its last block: an abort's own
/// ramp may then still be running when the noise has ended.
#[test]
fn an_input_overload_as_the_noise_ends_is_not_passed_over() {
    let mut t = table();
    t.channels[0].range_max = 1e3;
    let (plain, taps) = tapped(None);
    let (_, r) = identify_on(Box::new(plain), t.clone());
    r.unwrap();
    let frames = taps.read.load(Ordering::Relaxed);
    for before_the_end in [900, 500, 200, 100, 50, 10] {
        let (spiked, _) = tapped(Some(frames - before_the_end));
        let (mut s, r) = identify_on(Box::new(spiked), t.clone());
        let trip = s.trip();
        assert!(
            matches!(
                trip.map(|t| &t.kind),
                Some(MixedTripKind::Overload { channel_index: 0 })
            ),
            "{before_the_end} frames before the end: {trip:?}"
        );
        assert_ended(&mut s, r);
    }
}

#[test]
fn a_kinematic_stop_ends_the_identification_and_is_named() {
    let mut t = table();
    t.channels[0].abort.velocity_ips = Some(0.01);
    let (mut s, r) = identify(t);
    assert!(
        matches!(
            s.trip().map(|t| &t.kind),
            Some(MixedTripKind::Kinematic {
                channel_index: 0,
                ..
            })
        ),
        "{:?} in {:?}",
        s.trip(),
        s.state()
    );
    assert_ended(&mut s, r);
}

#[test]
fn an_identification_nothing_trips_goes_on() {
    let (mut s, r) = identify(table());
    r.unwrap();
    assert!(s.trip().is_none());
    assert!(s.coherence_gate().unwrap());
}
