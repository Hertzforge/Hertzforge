//! An input that reaches the end of its range ends an SRS run by name, while it
//! identifies and on a pulse: no other verdict on that record holds.

mod common;

use common::*;
use hertzforge_channel_table::ChannelRole;
use hertzforge_hal_sim::SimConfig;
use hertzforge_srs::service::pacer::VirtualPacer;
use hertzforge_srs::service::report::{RunState, TripKind};
use hertzforge_srs::{FirePath, HalPulsePlant, SrsShockService};

/// A 1 g target on a wire of 1 g per volt, the control row's range at `range` g.
fn sim_service(range: f64) -> SrsShockService {
    let mut table = siso_table();
    for c in &mut table.channels {
        if c.role == ChannelRole::Control {
            c.range_max = range;
        }
    }
    let backend = SimConfig::new()
        .sample_rate_hz(12800.0)
        .resonances(Vec::new())
        .noise_level(0.0)
        .feedthrough(1.0)
        .shared_clock(true)
        .build();
    let station = hertzforge_module_abi::StationClass::HertzforgeSim;
    let plant = HalPulsePlant::new(backend, table.clone(), station).unwrap();
    let dir = std::env::temp_dir().join(format!("hertzforge-srs-overload-{}", std::process::id()));
    let path = FirePath::Host(Box::new(plant));
    let mut s = SrsShockService::new(closed_cfg(1.0), table, path, Some(dir)).unwrap();
    s.set_pacer(Box::new(VirtualPacer::new(0.010)));
    s
}

fn assert_overloaded(s: &SrsShockService) {
    assert_eq!(s.state(), RunState::Aborted);
    let trip = s.trip().expect("a trip");
    assert_eq!(trip.kind.name(), "input_overload", "{trip:?}");
    let TripKind::InputOverload(o) = trip.kind else {
        panic!("{trip:?}");
    };
    assert_eq!(o.channel, 2);
    assert!(o.value >= o.limit);
}

#[test]
fn an_input_overload_while_identifying_ends_the_run_before_any_pulse() {
    let mut s = sim_service(1e-4);
    assert_eq!(identify(&mut s), RunState::Aborted);
    assert_overloaded(&s);
    assert_eq!(s.report_data().pulses.len(), 0);
}

#[test]
fn an_input_overload_on_a_pulse_ends_the_run_and_is_named() {
    let mut s = sim_service(1e4);
    run(&mut s);
    assert!(s.trip().is_none(), "{:?}", s.trip());
    let rows = s.report_data().pulses;
    let peaks: Vec<f64> = rows.iter().map(|r| r.peak_accel_g).collect();
    let (first, last) = (peaks[0], peaks[peaks.len() - 1]);
    assert!(last > 1.5 * first, "{peaks:?}");

    // The range holds the first level and not full level.
    let mut s = sim_service(0.9 * last);
    run(&mut s);
    assert_overloaded(&s);
    let n = s.report_data().pulses.len();
    assert!(n > 1 && n < peaks.len(), "{n} of {peaks:?}");
}
