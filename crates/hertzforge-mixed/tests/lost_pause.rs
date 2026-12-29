//! A pause that lost the station's output is not played on from: the test would be heard after
//! another delay than the identification measured.

mod common;
#[path = "../../hertzforge-hal/tests/support/holds_output.rs"]
mod holds_output;

use common::*;
use hertzforge_mixed::MixedService;
use holds_output::{Pause, Seen, LOST};
use std::sync::{Arc, Mutex};

const LOOKAHEAD: usize = 256;

fn run(reserve: usize, pauses: &[Pause]) -> (MixedService, Arc<Mutex<Seen>>) {
    let (station, seen) = holds_output::station(station(DELAY), LOOKAHEAD, reserve, pauses);
    let class = hertzforge_module_abi::StationClass::HertzforgeSim;
    let mut s = MixedService::new(config(vec![floor(1e-3)]), table(), station, class, 1, None)
        .unwrap()
        .with_block_frames(BLOCK);
    s.arm().unwrap();
    (s, seen)
}

fn to_engaged(s: &mut MixedService) -> Result<(), String> {
    s.run_sysid(0).map_err(|e| e.to_string())?;
    assert!(s.coherence_gate().map_err(|e| e.to_string())?);
    s.proceed_after_review().map_err(|e| e.to_string())
}

/// The identification plays its noise several times, at one level after another. A loss after
/// the first of them and one after the last, before the test, each end the run.
///
/// RED-MUTATION: drop what `pause` answered in `park`, as it was.
#[test]
fn a_mixed_run_does_not_play_on_after_a_pause_that_lost_the_output() {
    let (mut s, seen) = run(LOOKAHEAD / 4, &[]);
    to_engaged(&mut s).unwrap();
    let plays = seen.lock().unwrap().starts;
    assert!(plays > 2, "{plays}");
    for before in [1, plays - 1] {
        for (came_to, why) in [(Pause::Stopped, "it was stopped"), (Pause::Lost, LOST)] {
            let mut pauses = vec![Pause::Held; before - 1];
            pauses.push(came_to);
            let (mut s, seen) = run(LOOKAHEAD / 4, &pauses);
            let said = to_engaged(&mut s);
            let seen = seen.lock().unwrap();
            assert_eq!(
                (seen.starts, seen.starts_after_a_loss),
                (before, 0),
                "{came_to:?}"
            );
            let said = said.unwrap_err();
            assert!(said.contains(why), "{came_to:?}: {said}");
        }
    }
}

/// On a station that does not hold its output, the test starts.
#[test]
fn a_mixed_run_plays_on_where_no_delay_was_lost() {
    let (mut s, seen) = run(LOOKAHEAD, &[Pause::Stopped; 8]);
    to_engaged(&mut s).unwrap();
    assert!(s.run_chunk().unwrap());
    assert!(seen.lock().unwrap().starts > 2);
}
