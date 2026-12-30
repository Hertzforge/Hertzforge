//! A pause that lost the station's output is not played on from: the test would be heard after
//! another delay than the identification measured.

mod common;
#[path = "../../hertzforge-hal/tests/support/holds_output.rs"]
mod holds_output;
mod service_common;

use hertzforge_hal_sim::plants::SineStructure;
use hertzforge_mimo_mixed::service::*;
use hertzforge_module_abi::StationClass;
use holds_output::{Pause, Seen, LOST};
use service_common::*;
use std::sync::{Arc, Mutex};

const LOOKAHEAD: usize = 512;

fn run(reserve: usize, came_to: Pause) -> (MimoMixedService, Arc<Mutex<Seen>>) {
    let s = SineStructure::ALL[0];
    let (station, seen) = holds_output::station(backend(s, 7), LOOKAHEAD, reserve, &[came_to]);
    let cfg = run_config(s, 0.0, vec![], 1.0);
    let laws = MimoMixedLaws::builtin(&cfg).expect("built-in laws");
    let mut svc = MimoMixedService::new(cfg, table(s), station, StationClass::HertzforgeSim, laws)
        .expect("service")
        .with_law_clocks(Arc::new(StoppedClock), Arc::new(StoppedClock))
        .with_real_time(true);
    svc.arm().expect("arm");
    (svc, seen)
}

/// RED-MUTATION: drop what `pause` answered in `park`, as it was.
#[test]
fn a_mimo_mixed_run_does_not_play_on_after_a_pause_that_lost_the_output() {
    for (came_to, why) in [(Pause::Stopped, "it was stopped"), (Pause::Lost, LOST)] {
        let (mut svc, seen) = run(LOOKAHEAD / 4, came_to);
        let said = svc.identify().map(|_| ()).unwrap_err().to_string();
        assert!(said.contains("not held in a pause"), "{came_to:?}: {said}");
        assert!(said.contains(why), "{came_to:?}: {said}");
        assert_eq!(svc.state(), MimoMixedState::Ended);
        let end = svc.end().expect("an end");
        assert_eq!(end.name, "run_error");
        assert!(end.words.contains(why), "{}", end.words);
        let seen = seen.lock().unwrap();
        assert_eq!(
            (seen.starts, seen.starts_after_a_loss),
            (1, 0),
            "{came_to:?}"
        );
    }
}

/// Held, or on a station that does not hold its output, the test starts.
#[test]
fn a_mimo_mixed_run_plays_on_where_no_delay_was_lost() {
    for (reserve, came_to) in [
        (LOOKAHEAD / 4, Pause::Held),
        (LOOKAHEAD, Pause::Stopped),
        (LOOKAHEAD, Pause::Lost),
    ] {
        let (mut svc, seen) = run(reserve, came_to);
        svc.identify().expect("identify");
        assert!(svc.coherence_gate().expect("gate"), "{came_to:?}");
        svc.proceed().expect("proceed");
        assert!(svc.run_chunk().expect("runs"), "{came_to:?}");
        assert_eq!(seen.lock().unwrap().starts, 2, "{came_to:?}");
    }
}
