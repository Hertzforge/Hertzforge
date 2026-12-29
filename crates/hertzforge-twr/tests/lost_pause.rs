//! A pause that lost the station's output is not played on from: the delay is measured on the
//! first record of a run, and every record after it is lined up by that one.

#[path = "../../hertzforge-hal/tests/support/holds_output.rs"]
mod holds_output;

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable};
use hertzforge_hal::Backend;
use hertzforge_hal_sim::SimConfig;
use hertzforge_twr::player::ReferencePlayer;
use hertzforge_twr::sysid::{Excitation, SysIdConfig};
use hertzforge_twr::BackendReferencePlayer;
use holds_output::{Pause, Seen, LOST};
use std::sync::{Arc, Mutex};

const FS: f64 = 8192.0;
const LOOKAHEAD: usize = 512;

fn player(
    reserve: usize,
    came_to: Pause,
) -> (BackendReferencePlayer<Box<dyn Backend>>, Arc<Mutex<Seen>>) {
    let sim = SimConfig::new()
        .sample_rate_hz(FS)
        .resonances(Vec::new())
        .feedthrough(1.0)
        .noise_level(1e-4)
        .shared_clock(true)
        .build();
    let (station, seen) = holds_output::station(Box::new(sim), LOOKAHEAD, reserve, &[came_to]);
    let mut table = ChannelTable::new();
    for (k, role) in [ChannelRole::Control, ChannelRole::Drive]
        .into_iter()
        .enumerate()
    {
        let mut c = Channel::new(k as u32 + 1);
        c.role = role;
        table.channels.push(c);
    }
    let class = hertzforge_module_abi::StationClass::HertzforgeSim;
    let mut p = BackendReferencePlayer::new(station, table, class).unwrap();
    p.arm().unwrap();
    (p, seen)
}

fn record() -> Vec<f64> {
    SysIdConfig {
        excitation: Excitation::Random,
        drive_rms: 0.05,
        duration_s: 0.5,
        nfft: 512,
        f_lo_hz: 50.0,
        f_hi_hz: 2000.0,
        min_mean_coherence: 0.8,
    }
    .build_excitation(FS)
}

/// RED-MUTATION: drop what `pause` answered after a play, as it was.
#[test]
fn a_twr_run_does_not_play_on_after_a_pause_that_lost_the_output() {
    for (came_to, why) in [(Pause::Stopped, "it was stopped"), (Pause::Lost, LOST)] {
        let (mut p, seen) = player(LOOKAHEAD / 4, came_to);
        let drive = record();
        let said = p
            .play(&drive)
            .and_then(|_| p.play(&drive))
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

/// Held, or on a station that does not hold its output, the next record is played.
#[test]
fn a_twr_run_plays_on_where_no_delay_was_lost() {
    for (reserve, came_to) in [(LOOKAHEAD / 4, Pause::Held), (LOOKAHEAD, Pause::Stopped)] {
        let (mut p, seen) = player(reserve, came_to);
        let drive = record();
        p.play(&drive).unwrap();
        p.play(&drive).unwrap();
        assert_eq!(seen.lock().unwrap().starts, 2, "{came_to:?}");
    }
}
