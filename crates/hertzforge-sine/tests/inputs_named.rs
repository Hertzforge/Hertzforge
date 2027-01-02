//! What the run says about its inputs: which limit channel holds the drive when
//! several could, and which inputs the station read at the top of their range.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_hal_sim::SimConfig;
use hertzforge_sine::service::config::{
    CaptureConfig, ColaConfig, ControlChannel, ControlSet, LimitProfile, SineMode, SineTestConfig,
};
use hertzforge_sine::service::report::EventKind;
use hertzforge_sine::{
    CompositeMode, CompressionPreset, DwellFor, DwellPlan, FeedforwardConfig, LadderConfig,
    NotchGovernorConfig, ProfileRow, RunState, RungFor, SineProfile, SineService,
};

const FS: f64 = 16_384.0;

fn flat(g: f64, alarm: f64, abort: f64) -> SineProfile {
    let mut p = SineProfile::new("flat");
    p.push(ProfileRow::accel(60.0, g));
    p.push(ProfileRow::accel(500.0, g));
    p.global_alarm_db = (alarm, alarm);
    p.global_abort_db = (abort, abort);
    p
}

/// A 1 g dwell on the simulator's resonance with control 1 and monitors 3 and 4, which
/// read the same response: `limits` by channel, and the range of channel 4.
fn engaged(limits: &[(u32, f64)], range_4: f64) -> SineService {
    let mut table = ChannelTable::new();
    for (index, role) in [
        (1, ChannelRole::Control),
        (2, ChannelRole::Drive),
        (3, ChannelRole::Monitor),
        (4, ChannelRole::Monitor),
    ] {
        let mut c = Channel::new(index);
        c.units = if role == ChannelRole::Drive {
            Units::VoltageV
        } else {
            Units::AccelG
        };
        c.role = role;
        c.range_max = if index == 4 { range_4 } else { 100.0 };
        table.channels.push(c);
    }
    let cfg = SineTestConfig {
        profile: flat(1.0, 3.0, 20.0),
        mode: SineMode::Dwell(DwellPlan {
            freq_hz: 250.0,
            for_: DwellFor::Seconds(1.5),
        }),
        control: ControlSet {
            channels: vec![ControlChannel {
                index: 1,
                weight: 1.0,
            }],
            mode: CompositeMode::WeightedAvg,
        },
        limit_profiles: limits
            .iter()
            .map(|&(channel_index, g)| LimitProfile {
                channel_index,
                profile: flat(g, 1.0, 2.0),
                shared_name: None,
            })
            .collect(),
        blend_w: 0.5,
        compression: CompressionPreset::Fast,
        tracking_bw: BandwidthMode::Proportional {
            pct: 10.0,
            max_hz: 100.0,
        },
        feedforward: FeedforwardConfig::default(),
        notch: NotchGovernorConfig::default(),
        ladder: LadderConfig {
            sysid_level_db: -60.0,
            start_db: 0.0,
            table_db: vec![0.0],
            per_rung: RungFor::Seconds(600.0),
            full_for: RungFor::Seconds(600.0),
        },
        sysid_level_db: -60.0,
        coherence_floor: 0.0,
        drive_vpk_ceiling: 5.0,
        drive_vpk_abort: 10.0,
        fault_debounce_ticks: 0,
        kinematic_monitor: false,
        capture: CaptureConfig::default(),
        cola: ColaConfig::default(),
        shaker: None,
        moving_mass: Default::default(),
        review_hold: false,
        control_tick_frames: 164,
        fs_hz: None,
        metadata: Vec::new(),
        law_guards: None,
        control_tick_s: None,
        schedule: Default::default(),
    };
    let sim = SimConfig::new()
        .sample_rate_hz(FS)
        .resonance(250.0, 20.0)
        .noise_level(1e-4)
        .feedthrough(0.35)
        .shared_clock(true)
        .max_input_channels(3)
        .max_output_channels(1)
        .seed(0x51E5_0001);
    let mut s = SineService::new(
        cfg,
        table,
        Box::new(sim.build()),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        0x51E5_0001,
        None,
    )
    .unwrap();
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    s.run_sysid(4096).unwrap();
    assert!(s.coherence_gate().unwrap());
    s
}

/// Run to the end, with each chunk's answer from `read`.
fn to_the_end<T>(s: &mut SineService, read: impl Fn(&SineService) -> T) -> Vec<T> {
    let mut seen = Vec::new();
    while matches!(s.state(), RunState::Engaged | RunState::FullLevel) {
        if !s.run_chunk().unwrap() {
            break;
        }
        seen.push(read(s));
    }
    assert!(s.trip().is_none(), "the run ended on {:?}", s.trip());
    seen
}

#[test]
fn the_status_names_the_limit_channel_that_holds_the_drive() {
    for (limits, holds) in [
        ([(3, 0.6), (4, 0.4)], Some(4)),
        ([(3, 0.4), (4, 0.6)], Some(3)),
        ([(3, 50.0), (4, 50.0)], None),
    ] {
        let mut s = engaged(&limits, 100.0);
        let seen = to_the_end(&mut s, |s| {
            let st = s.status();
            (st.notch_binding, st.notch_channel)
        });
        for (binding, channel) in &seen {
            assert_eq!(
                channel.is_some(),
                *binding,
                "named while it holds, and only then"
            );
        }
        let named: Vec<u32> = seen.iter().filter_map(|(_, c)| *c).collect();
        match holds {
            Some(ch) => {
                assert!(named.len() > seen.len() / 2, "{named:?} of {}", seen.len());
                assert!(named.iter().all(|c| *c == ch), "{limits:?}: {named:?}");
            }
            None => assert!(named.is_empty(), "{named:?}"),
        }
    }
}

/// The station checks every input against its configured range in software
/// (`Backend::input_overloads`). A monitor no band and no limit judges is marked, once and to
/// the end of the run, and the run goes on.
#[test]
fn an_input_at_the_top_of_its_range_is_marked_and_the_run_goes_on() {
    let mut s = engaged(&[], 0.5);
    let _ = to_the_end(&mut s, |_| ());
    assert_eq!(s.state(), RunState::Stopped, "a mark, not a stop");
    let marked: Vec<(u32, bool, bool)> = s
        .status()
        .inputs
        .iter()
        .map(|i| (i.channel_index, i.range_overload, i.overload))
        .collect();
    assert_eq!(
        marked,
        [(1, false, false), (3, false, false), (4, true, false)]
    );
    let logged: Vec<u32> = s
        .log()
        .events()
        .iter()
        .filter_map(|e| match e.kind {
            EventKind::RangeOverload { channel_index } => Some(channel_index),
            _ => None,
        })
        .collect();
    assert_eq!(logged, [4], "logged once");
}
