//! A pause that lost the station's output is not played on from. A station that holds the drive
//! itself is heard late, by a time the identification measures, and started anew it would be
//! heard after another. The start's own check counts the frames ahead, which are the same.

mod common;
#[path = "../../hertzforge-hal/tests/support/holds_output.rs"]
mod holds_output;

use common::*;
use hertzforge_hal_sim::plants::SineStructure;
use hertzforge_mimo_sine::records::Outcome;
use hertzforge_mimo_sine::service::{EngineOptions, MimoSineService, ServiceState};
use hertzforge_module_abi::StationClass;
use holds_output::{Pause, Seen, LOST};
use std::sync::{Arc, Mutex};

const LOOKAHEAD: usize = 512;

fn service(reserve: usize, pauses: &[Pause]) -> (MimoSineService, Arc<Mutex<Seen>>) {
    let s = SineStructure::ALL[0];
    let (station, seen) = holds_output::station(backend(s, NOISE, 7), LOOKAHEAD, reserve, pauses);
    let mut svc = MimoSineService::new(
        setup(s, dwell(60.0, 0.5), "matrix"),
        table(s),
        station,
        law("matrix"),
        EngineOptions {
            block_frames: Some(256),
            law_budget: Some(hertzforge_engine::TEST_RELAX_COMPUTE_BUDGET),
            real_time: true,
            ..EngineOptions::new(StationClass::HertzforgeSim)
        },
    )
    .expect("the setup is accepted");
    svc.arm().expect("arms");
    (svc, seen)
}

/// The run plays three times: the probe, the measured identification, the test. Each pause
/// between them that loses the output ends it, with the reason.
///
/// RED-MUTATION: take the answer of `pause` in `park` for held or not, as it was.
#[test]
fn a_mimo_sine_run_does_not_play_on_after_a_pause_that_lost_the_output() {
    for held_first in [0, 1] {
        for (came_to, why) in [(Pause::Stopped, "it was stopped"), (Pause::Lost, LOST)] {
            let mut pauses = vec![Pause::Held; held_first];
            pauses.push(came_to);
            let (mut svc, seen) = service(LOOKAHEAD / 4, &pauses);
            let said = svc
                .identify()
                .map(|r| r.gate_passed)
                .unwrap_err()
                .to_string();
            assert!(said.contains("not held in a pause"), "{came_to:?}: {said}");
            assert!(said.contains(why), "{came_to:?}: {said}");
            assert!(matches!(svc.state(), ServiceState::Ended(Outcome::Station)));
            assert!(svc.engage().is_err(), "{came_to:?}");
            let seen = seen.lock().unwrap();
            assert_eq!(seen.starts, held_first + 1, "{came_to:?}");
            assert_eq!(seen.starts_after_a_loss, 0, "{came_to:?}");
        }
    }
}

/// Held, it plays all three. A station that does not hold its output is started anew for each,
/// whatever its pause answers.
#[test]
fn a_mimo_sine_run_plays_on_where_no_delay_was_lost() {
    for (reserve, came_to) in [
        (LOOKAHEAD / 4, Pause::Held),
        (LOOKAHEAD, Pause::Stopped),
        (LOOKAHEAD, Pause::Lost),
    ] {
        let (mut svc, seen) = service(reserve, &[came_to; 2]);
        let rep = svc.identify().expect("identifies");
        assert!(rep.gate_passed, "{:?}", rep.band_coherence);
        svc.engage().expect("engages");
        while svc.run_batches(8).expect("runs") {}
        assert!(
            matches!(svc.state(), ServiceState::Ended(Outcome::Completed)),
            "{came_to:?}: {:?} {:?}",
            svc.state(),
            svc.station_note()
        );
        assert_eq!(seen.lock().unwrap().starts, 3, "{came_to:?}");
    }
}
