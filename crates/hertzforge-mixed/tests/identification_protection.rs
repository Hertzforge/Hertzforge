//! A protection that trips while a Mixed Mode run identifies ends the run there, by
//! name: not at the coherence gate, and not without a reason.

mod common;
use common::*;
use hertzforge_channel_table::ChannelTable;
use hertzforge_mixed::{MixedError, MixedService, MixedState, MixedTripKind};

fn identify(table: ChannelTable) -> (MixedService, Result<(), MixedError>) {
    let mut s = MixedService::new(
        config(vec![floor(0.01), tone("t1", fixed(250.0), 0.8)]),
        table,
        station(DELAY),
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
    assert!(r.is_err(), "the identification went on after its trip");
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
