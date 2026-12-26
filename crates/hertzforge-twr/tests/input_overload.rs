//! An input that reaches the end of its range ends a TWR run by name, while it
//! identifies and during a play: what a clipped input reads is not the response.

mod common;

use common::{config, sim_backend, table, FS};
use hertzforge_twr::player::BackendReferencePlayer;
use hertzforge_twr::service::Advanced;
use hertzforge_twr::{TripKind, TwrService, TwrState};

type Svc = TwrService<BackendReferencePlayer<hertzforge_hal_sim::SimBackend>>;

/// The common run with the control row's range at `range`.
fn service(range: f64) -> Svc {
    let mut t = table();
    t.channels[0].range_max = range;
    let player = BackendReferencePlayer::new(
        sim_backend(),
        t,
        hertzforge_module_abi::StationClass::HertzforgeSim,
    )
    .unwrap()
    .with_reference_rate_hz(FS);
    let mut cfg = config();
    // An identification quieter than the plays, so a range can hold it and not them.
    cfg.sysid.drive_rms *= 0.2;
    TwrService::new(player, cfg).unwrap()
}

/// Run to the end; the trip's channel and value, and how many plays were counted.
fn end(s: &mut Svc) -> (u32, f64, usize) {
    while !matches!(s.advance().unwrap(), Advanced::Terminal(_)) {}
    let status = s.status();
    assert_eq!(s.state(), TwrState::Aborted, "{:?}", status.abort_reason);
    let trip = status.trip.expect("a trip");
    let reason = status.abort_reason.expect("a reason");
    let TripKind::InputOverload(o) = trip.kind else {
        panic!("{:?}", trip.kind);
    };
    assert!(o.value >= o.limit);
    assert!(
        reason.contains(&format!("input overload on channel {}", o.channel)),
        "{reason}"
    );
    (o.channel, o.value, s.plays().len())
}

#[test]
fn an_input_overload_while_identifying_ends_the_run_and_is_named() {
    let mut whole = service(1e6);
    whole.advance().unwrap();
    let mut s = service(1e-3);
    let control = table().channels[0].index;
    let (channel, _, plays) = end(&mut s);
    assert_eq!((channel, plays), (control, 0));
    // Cut at once: the rest of the excitation is not played.
    let (cut, whole) = (s.station_frames(), whole.station_frames());
    assert!(cut > 0 && cut < whole / 2, "{cut} of {whole} frames");
}

#[test]
fn an_input_overload_during_a_play_cuts_it_short_and_is_named() {
    let mut s = service(1e6);
    while !matches!(s.advance().unwrap(), Advanced::Terminal(_)) {}
    assert_eq!(s.state(), TwrState::Complete);
    let peaks: Vec<f64> = s.plays().iter().map(|p| p.response_peak).collect();
    let (first, last) = (peaks[0], peaks[peaks.len() - 1]);
    assert!(last > 1.5 * first, "{peaks:?}");

    // The range holds the identification and the levels below full, and not full level.
    let mut s = service(0.95 * last);
    let (_, value, plays) = end(&mut s);
    assert!(plays >= 1 && plays < peaks.len(), "{plays} of {peaks:?}");
    assert!(value <= last * 1.1);
    let cut = s.status().trip.unwrap();
    assert_eq!(cut.play, Some(plays as u64));
    assert_eq!(cut.at_level_db, 0.0);
}
