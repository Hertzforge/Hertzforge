//! An input that reaches the end of its range ends a classical shock run by name, while
//! it identifies and on a pulse, on both loops: no other verdict on that record holds.

use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_dsp::shock::{CompensationConfig, CompensationShape};
use hertzforge_hal_sim::{SimBackend, SimConfig};
use hertzforge_shock_common::{LadderAdvance, ShockLevelSchedule};
use hertzforge_shock_host::service::pacer::VirtualPacer;
use hertzforge_shock_host::{
    BackendPulseFirer, ClassicalControl, ClassicalPulseSpec, ClassicalShape, ClassicalShockService,
    ClassicalTestConfig, RunState, TripKind,
};

const FS: f64 = 5120.0;

type Svc = ClassicalShockService<BackendPulseFirer<SimBackend>>;

/// A 20 g pulse on a wire of 40 g per volt (closed loop) or 1 (open), the control row's
/// range at `range` g.
fn service(closed: bool, range: f64) -> (Svc, u32) {
    let mut spec = ClassicalPulseSpec::new(ClassicalShape::HalfSine, 20.0, 11.0);
    spec.compensation = CompensationConfig {
        shape: CompensationShape::Rectangular,
        pre_frac: 4.0,
        post_frac: 4.0,
        symmetric: true,
    };
    let mut cfg = ClassicalTestConfig::new(spec);
    cfg.schedule = ShockLevelSchedule {
        pulses_per_level: vec![1, 1, 1, 1, 3],
        ..ShockLevelSchedule::auto_default()
    };
    if closed {
        let mut control = ClassicalControl::new(FS, 2.0, 4.0);
        control.sysid.duration_s = 2.0;
        control.sysid.nfft = 2048;
        control.review_hold = false;
        cfg.control = Some(control);
        cfg.schedule.advance = LadderAdvance::OnPass;
    }
    #[allow(deprecated)]
    let mut table = ChannelTable::nonuniform_default_8ch();
    let mut channel = 0;
    for c in &mut table.channels {
        c.range_max = 1e6;
        if c.role == ChannelRole::Control {
            c.range_max = range;
            channel = c.index;
        }
    }
    let backend = SimConfig::new()
        .sample_rate_hz(FS)
        .resonances(Vec::new())
        .noise_level(0.0)
        .feedthrough(if closed { 40.0 } else { 1.0 })
        .shared_clock(true)
        .build();
    let station = hertzforge_module_abi::StationClass::HertzforgeSim;
    let firer = BackendPulseFirer::new(backend, table.clone(), station).unwrap();
    let dir = std::env::temp_dir().join(format!("hertzforge-overload-{}", std::process::id()));
    let mut s = ClassicalShockService::new(cfg, table, firer, Some(dir)).unwrap();
    s.set_pacer(Box::new(VirtualPacer::new(0.010)));
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    (s, channel)
}

fn assert_overloaded(s: &Svc, channel: u32) {
    assert_eq!(s.state(), RunState::Aborted);
    let trip = s.trip().expect("a trip");
    assert_eq!(trip.kind.name(), "input_overload", "{trip:?}");
    let TripKind::InputOverload(o) = trip.kind else {
        panic!("{trip:?}");
    };
    assert_eq!(o.channel, channel);
    assert!(o.value >= o.limit);
}

#[test]
fn an_input_overload_while_identifying_ends_the_run_before_any_pulse() {
    let (mut s, channel) = service(true, 0.01);
    assert_eq!(s.identify().unwrap(), RunState::Aborted);
    assert_overloaded(&s, channel);
    assert!(s.identification_view().is_none());
    assert_eq!(s.report_data().pulses.len(), 0);
}

#[test]
fn an_input_overload_on_a_closed_loop_pulse_ends_the_run_and_is_named() {
    let (mut s, channel) = service(true, 18.0);
    assert_eq!(s.identify().unwrap(), RunState::Firing);
    s.run_auto(100).unwrap();
    assert_overloaded(&s, channel);
    // The lower levels passed; the pulse that overloaded keeps its row.
    let rows = s.report_data().pulses;
    assert!(rows.len() > 1, "{}", rows.len());
    assert!(rows.last().unwrap().peak_g.unwrap() >= 0.98 * 18.0);
}

#[test]
fn an_input_overload_on_an_open_loop_pulse_ends_the_run_and_is_named() {
    let (mut s, channel) = service(false, 18.0);
    s.run_auto(100).unwrap();
    assert_overloaded(&s, channel);
    assert!(s.report_data().pulses.len() > 1);
}

#[test]
fn a_range_the_pulse_stays_inside_ends_nothing() {
    let (mut s, _) = service(true, 1e4);
    assert_eq!(s.identify().unwrap(), RunState::Firing);
    s.run_auto(100).unwrap();
    assert!(s.trip().is_none(), "{:?}", s.trip());
}
