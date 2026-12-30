//! A shot is not fired after a pause that lost the station's output, and the run says why.

mod common;
#[path = "../../hertzforge-hal/tests/support/holds_output.rs"]
mod holds_output;

use common::*;
use hertzforge_hal_sim::SimConfig;
use hertzforge_srs::service::pacer::VirtualPacer;
use hertzforge_srs::service::plant::HalPulsePlant;
use hertzforge_srs::{FirePath, SrsShockService};
use holds_output::{Pause, Seen, LOST};
use std::sync::{Arc, Mutex};

const LOOKAHEAD: usize = 512;

fn run(reserve: usize, pauses: &[Pause]) -> (SrsShockService, Arc<Mutex<Seen>>) {
    let sim = SimConfig::new()
        .sample_rate_hz(FS)
        .resonances(Vec::new())
        .feedthrough(1.0)
        .noise_level(1e-4)
        .shared_clock(true)
        .build();
    let (station, seen) = holds_output::station(Box::new(sim), LOOKAHEAD, reserve, pauses);
    let class = hertzforge_module_abi::StationClass::HertzforgeSim;
    let plant = HalPulsePlant::new(station, siso_table(), class)
        .unwrap()
        .with_block_frames(256);
    let folder = format!("hertzforge-srs-lost-{}", std::process::id());
    let mut s = SrsShockService::new(
        closed_cfg(1.0),
        siso_table(),
        FirePath::Host(Box::new(plant)),
        Some(std::env::temp_dir().join(folder)),
    )
    .unwrap();
    s.set_pacer(Box::new(VirtualPacer::new(0.010)));
    (s, seen)
}

/// Everything the run answered and logged, up to its second shot.
fn play(s: &mut SrsShockService) -> String {
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    let said = s
        .run_sysid()
        .and_then(|()| s.proceed_after_review())
        .and_then(|()| s.fire_pulse())
        .and_then(|_| s.fire_pulse());
    format!("{said:?} {:?}", s.log().events())
}

/// The pauses are after the identification's burst, for the review, and after a shot.
///
/// RED-MUTATION: drop what `pause` answered in the plant, as it was.
#[test]
fn an_srs_run_does_not_play_on_after_a_pause_that_lost_the_output() {
    for (held_first, plays) in [(0, 1), (1, 1), (2, 2)] {
        for (came_to, why) in [(Pause::Stopped, "it was stopped"), (Pause::Lost, LOST)] {
            let mut pauses = vec![Pause::Held; held_first];
            pauses.push(came_to);
            let (mut s, seen) = run(LOOKAHEAD / 4, &pauses);
            let said = play(&mut s);
            let seen = seen.lock().unwrap();
            let starts = (seen.starts, seen.starts_after_a_loss);
            assert_eq!(starts, (plays, 0), "{held_first} {came_to:?}");
            assert!(said.contains(why), "{held_first} {came_to:?}: {said}");
        }
    }
}

/// Held, or on a station that does not hold its output, every shot is fired.
#[test]
fn an_srs_run_plays_on_where_no_delay_was_lost() {
    for (reserve, came_to) in [(LOOKAHEAD / 4, Pause::Held), (LOOKAHEAD, Pause::Stopped)] {
        let (mut s, seen) = run(reserve, &[came_to; 4]);
        play(&mut s);
        assert_eq!(seen.lock().unwrap().starts, 3, "{came_to:?}");
    }
}
