//! A pause that lost the station's output is not played on from: the sweep would be heard after
//! another delay than the identification measured, and its tracking is told that one.

#[path = "../../hertzforge-hal/tests/support/holds_output.rs"]
mod holds_output;

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_hal_sim::SimConfig;
use hertzforge_sine::service::config::{
    CaptureConfig, ColaConfig, ControlChannel, ControlSet, SineMode, SineTestConfig,
};
use hertzforge_sine::{
    BidirSweepConfig, CompositeMode, CompressionPreset, FeedforwardConfig, LadderConfig,
    NotchGovernorConfig, ProfileRow, RunState, RungFor, SineProfile, SineService, SweepDirection,
    SweepRate, SweepTarget,
};
use holds_output::{Pause, Seen, LOST};
use std::sync::{Arc, Mutex};

const LOOKAHEAD: usize = 512;
const FS: f64 = 16_384.0;
const SEED: u64 = 0x51E5_0001;

fn table_1ctrl() -> ChannelTable {
    let mut t = ChannelTable::new();
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.units = Units::AccelG;
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    t.channels.push(ctrl);
    t.channels.push(drv);
    t
}

fn cfg() -> SineTestConfig {
    let mut profile = SineProfile::new("flat");
    profile.push(ProfileRow::accel(60.0, 1.0));
    profile.push(ProfileRow::accel(500.0, 1.0));
    let band = (60.0, 500.0);
    SineTestConfig {
        profile,
        mode: SineMode::Sweep(BidirSweepConfig {
            band,
            rate: SweepRate::LogOctPerMin(8.0),
            start_hz: band.0,
            initial_direction: SweepDirection::Up,
            target: SweepTarget::Sweeps(1),
        }),
        control: ControlSet {
            channels: vec![ControlChannel {
                index: 1,
                weight: 1.0,
            }],
            mode: CompositeMode::WeightedAvg,
        },
        limit_profiles: Vec::new(),
        blend_w: 1.0,
        compression: CompressionPreset::Fast,
        tracking_bw: BandwidthMode::Proportional {
            pct: 10.0,
            max_hz: 100.0,
        },
        feedforward: FeedforwardConfig::default(),
        notch: NotchGovernorConfig::default(),
        ladder: LadderConfig {
            sysid_level_db: -20.0,
            start_db: 0.0,
            table_db: vec![0.0],
            per_rung: RungFor::Sweeps(1),
            full_for: RungFor::Sweeps(1),
        },
        sysid_level_db: -20.0,
        coherence_floor: 0.5,
        drive_vpk_ceiling: 5.0,
        drive_vpk_abort: 10.0,
        fault_debounce_ticks: 0,
        kinematic_monitor: false,
        capture: CaptureConfig::default(),
        cola: ColaConfig::default(),
        shaker: None,
        moving_mass: Default::default(),
        review_hold: true,
        control_tick_frames: 64,
        fs_hz: None,
        metadata: Vec::new(),
        law_guards: None,
        control_tick_s: None,
        schedule: Default::default(),
    }
}

fn run(reserve: usize, came_to: Pause) -> (SineService, Arc<Mutex<Seen>>) {
    let sim = SimConfig::new()
        .sample_rate_hz(FS)
        .resonance(250.0, 20.0)
        .noise_level(1e-4)
        .feedthrough(0.35)
        .shared_clock(true)
        .max_output_channels(2)
        .seed(SEED);
    let (station, seen) =
        holds_output::station(Box::new(sim.build()), LOOKAHEAD, reserve, &[came_to]);
    let class = hertzforge_module_abi::StationClass::HertzforgeSim;
    let mut s = SineService::new(cfg(), table_1ctrl(), station, class, SEED, None).unwrap();
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    (s, seen)
}

/// RED-MUTATION: only log what `pause` answered in `park_after_sysid`, as it was.
#[test]
fn a_sine_run_does_not_play_on_after_a_pause_that_lost_the_output() {
    for (came_to, why) in [(Pause::Stopped, "it was stopped"), (Pause::Lost, LOST)] {
        let (mut s, seen) = run(LOOKAHEAD / 4, came_to);
        let said = s
            .run_sysid(4096)
            .and_then(|()| s.coherence_gate().map(|_| ()))
            .and_then(|()| s.proceed_after_review())
            .map_err(|e| e.to_string());
        let seen = seen.lock().unwrap();
        assert_eq!(
            (seen.starts, seen.starts_after_a_loss),
            (1, 0),
            "{came_to:?}"
        );
        let said = said.unwrap_err();
        assert!(said.contains("not held in a pause"), "{came_to:?}: {said}");
        assert!(said.contains(why), "{came_to:?}: {said}");
    }
}

/// Held, or on a station that does not hold its output, the sweep starts.
#[test]
fn a_sine_run_plays_on_where_no_delay_was_lost() {
    for (reserve, came_to) in [
        (LOOKAHEAD / 4, Pause::Held),
        (LOOKAHEAD, Pause::Stopped),
        (LOOKAHEAD, Pause::Lost),
    ] {
        let (mut s, seen) = run(reserve, came_to);
        s.run_sysid(4096).unwrap();
        s.coherence_gate().unwrap();
        s.proceed_after_review().unwrap();
        assert_eq!(s.state(), RunState::Engaged, "{came_to:?}");
        assert!(s.run_chunk().unwrap(), "{came_to:?}");
        // The level steps and the burst each end in a pause; the sweep's start is the last.
        let seen = seen.lock().unwrap();
        assert!(seen.paused >= 2, "{came_to:?}: {}", seen.paused);
        assert_eq!(seen.starts, seen.paused + 1, "{came_to:?}");
    }
}
