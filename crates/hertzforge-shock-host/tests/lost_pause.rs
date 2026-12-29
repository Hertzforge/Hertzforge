//! A pause that lost the station's output is not played on from: every pulse is read as late as
//! the identification was heard.

#[path = "../../hertzforge-hal/tests/support/holds_output.rs"]
mod holds_output;

use hertzforge_channel_table::ChannelTable;
use hertzforge_dsp::shock::{CompensationConfig, CompensationShape};
use hertzforge_hal::Backend;
use hertzforge_hal_sim::SimConfig;
use hertzforge_shock_common::{LadderAdvance, ShockLevelSchedule};
use hertzforge_shock_host::service::pacer::VirtualPacer;
use hertzforge_shock_host::{
    BackendPulseFirer, ClassicalControl, ClassicalPulseSpec, ClassicalShape, ClassicalShockService,
    ClassicalTestConfig, RunState,
};
use holds_output::{Pause, Seen, LOST};
use std::sync::{Arc, Mutex};

const FS: f64 = 5120.0;
const LOOKAHEAD: usize = 512;

type Svc = ClassicalShockService<BackendPulseFirer<Box<dyn Backend>>>;

fn spec(shape: ClassicalShape, ms: f64) -> ClassicalPulseSpec {
    let mut spec = ClassicalPulseSpec::new(shape, 20.0, ms);
    spec.compensation = CompensationConfig {
        shape: CompensationShape::Rectangular,
        pre_frac: 4.0,
        post_frac: 4.0,
        symmetric: true,
    };
    spec
}

fn config(spec: ClassicalPulseSpec) -> ClassicalTestConfig {
    let mut cfg = ClassicalTestConfig::new(spec);
    cfg.fs_hz = FS;
    // The plants are about 1 g per volt: the 20 g pulse needs about 20 V.
    let mut control = ClassicalControl::new(FS, 30.0, 40.0);
    control.sysid.duration_s = 2.0;
    control.sysid.nfft = 2048;
    cfg.control = Some(control);
    cfg.schedule = ShockLevelSchedule {
        pulses_per_level: vec![1, 1, 1, 1, 3],
        advance: LadderAdvance::OnPass,
        ..ShockLevelSchedule::auto_default()
    };
    cfg
}

fn run(reserve: usize, came_to: Pause) -> (Svc, Arc<Mutex<Seen>>) {
    #[allow(deprecated)]
    let mut table = ChannelTable::nonuniform_default_8ch();
    // The seed's 5 g control input cannot read these pulses.
    table.channels[0].range_max = 100.0;
    let sim = SimConfig::new()
        .sample_rate_hz(FS)
        .resonances(Vec::new())
        .feedthrough(1.0)
        .noise_level(0.0)
        .shared_clock(true)
        .build();
    let (station, seen) = holds_output::station(Box::new(sim), LOOKAHEAD, reserve, &[came_to]);
    let class = hertzforge_module_abi::StationClass::HertzforgeSim;
    let firer = BackendPulseFirer::new(station, table.clone(), class).unwrap();
    let folder = format!("hertzforge-shock-lost-{}", std::process::id());
    let mut s = ClassicalShockService::new(
        config(spec(ClassicalShape::HalfSine, 11.0)),
        table,
        firer,
        Some(std::env::temp_dir().join(folder)),
    )
    .unwrap();
    s.set_pacer(Box::new(VirtualPacer::new(0.010)));
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    (s, seen)
}

/// RED-MUTATION: drop what `pause` answered after a play, as it was.
#[test]
fn a_shock_run_does_not_play_on_after_a_pause_that_lost_the_output() {
    for (came_to, why) in [(Pause::Stopped, "it was stopped"), (Pause::Lost, LOST)] {
        let (mut s, seen) = run(LOOKAHEAD / 4, came_to);
        let said = s
            .identify()
            .and_then(|_| s.proceed())
            .and_then(|_| s.fire_next_pulse())
            .map_err(|e| e.to_string());
        let seen = seen.lock().unwrap();
        assert_eq!(
            (seen.starts, seen.starts_after_a_loss),
            (1, 0),
            "{came_to:?}"
        );
        let said = said.unwrap_err();
        assert!(said.contains(why), "{came_to:?}: {said}");
    }
}

/// Held, or on a station that does not hold its output, the pulse is played.
#[test]
fn a_shock_run_plays_on_where_no_delay_was_lost() {
    for (reserve, came_to) in [(LOOKAHEAD / 4, Pause::Held), (LOOKAHEAD, Pause::Stopped)] {
        let (mut s, seen) = run(reserve, came_to);
        assert_eq!(
            s.identify().unwrap(),
            RunState::AwaitingReview,
            "{came_to:?}"
        );
        s.proceed().unwrap();
        assert!(s.fire_next_pulse().unwrap(), "{came_to:?}");
        assert_eq!(seen.lock().unwrap().starts, 2, "{came_to:?}");
    }
}
