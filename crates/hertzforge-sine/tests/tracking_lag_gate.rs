//! The sweep-rate-vs-tracking-bandwidth gate.
//!
//! A tracking filter whose reference is not delay-compensated under-reads a fast
//! sweep by `1/(1 + (df/bw)^2)`, where `df` is how far the sweep moves the
//! commanded frequency inside one drive-to-response transport lag. The servo
//! closes on the under-read and overdrives the true response by the same factor,
//! and every protection on the demodulated path is looking at the same wrong
//! number. There is no in-run detection, so the honest place to catch it is
//! before the run starts, from two numbers the config already fixes.
//!
//! The two rows that matter are the two configurations the chassis actually ran:
//! the wire probe's (60-500 Hz, `FixedHz(10)`, 60 oct/min) must REFUSE, and the
//! gate sections' (proportional corner, 1-4 oct/min) must pass untouched.
//!
//! Before that gate the service widens the filter to suit the sweep (`suit_tracking`), so it
//! only ever warns or refuses of a sweep the widest filter there is cannot follow.

use hertzforge_dsp::sweep::SweepRate;
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_sine::service::config::{
    assess_tracking_lag, suit_tracking, TrackingLagVerdict, TRACKING_LAG_ADVISORY_RATIO,
    TRACKING_LAG_REFUSE_RATIO,
};

/// The chassis rate and the lag the sysID cross-correlation measured there.
const FS: f64 = 51_200.0;
const MEASURED_LAG: usize = 2089;
const PROBE_BAND: (f64, f64) = (60.0, 500.0);

/// THE RED ROW. The wire probe's exact configuration must be refused, and the
/// refusal must name BOTH numbers - the beat and the tracking corner - because
/// which of the two knobs to turn is the operator's actual question.
#[test]
fn the_probe_configuration_is_refused_naming_both_numbers() {
    let v = assess_tracking_lag(
        PROBE_BAND,
        SweepRate::LogOctPerMin(60.0),
        BandwidthMode::FixedHz(10.0),
        MEASURED_LAG,
        FS,
    );
    println!("  verdict: {v:#?}");
    assert!(
        v.is_refusal(),
        "the probe's config must be refused; got ratio {:.3}",
        v.ratio()
    );
    let msg = v.message().expect("a refusal carries a message");
    // BOTH numbers, by value, in the sentence.
    assert!(
        msg.contains("13.9") || msg.contains("14.0"),
        "the message must state the BEAT in Hz (~13.95 Hz at 500 Hz): {msg}"
    );
    assert!(
        msg.contains("10.00 Hz"),
        "the message must state the effective TRACKING CORNER (10 Hz): {msg}"
    );
    // ...and the thresholds it was judged against.
    assert!(
        msg.contains(&format!("{TRACKING_LAG_ADVISORY_RATIO}"))
            && msg.contains(&format!("{TRACKING_LAG_REFUSE_RATIO}")),
        "the message must state both thresholds: {msg}"
    );
    // The worst point is the band top, which is where the closed form puts it.
    match v {
        TrackingLagVerdict::Refuse { at_hz, ratio, .. } => {
            assert!(
                (at_hz - 500.0).abs() < 1.0,
                "worst case should be the band top, got {at_hz:.1} Hz"
            );
            assert!(
                (ratio - 1.395).abs() < 0.02,
                "closed form: df 13.95 Hz / bw 10 Hz = 1.395; got {ratio:.3}"
            );
        }
        _ => unreachable!(),
    }
}

/// THE UNTOUCHED ROW. The gate sections sweep at 1-4 oct/min on a PROPORTIONAL
/// corner, which is the pairing that has no frequency anchor - the beat and the
/// bandwidth both scale with `f`, so the ratio is flat and small. These configs
/// must not be disturbed by the gate at all.
#[test]
fn the_gate_configurations_pass_untouched() {
    for rate in [1.0, 2.0, 4.0] {
        let v = assess_tracking_lag(
            PROBE_BAND,
            SweepRate::LogOctPerMin(rate),
            BandwidthMode::Proportional {
                pct: 10.0,
                max_hz: 100.0,
            },
            MEASURED_LAG,
            FS,
        );
        println!("  {rate} oct/min proportional: ratio {:.4}", v.ratio());
        assert!(
            matches!(v, TrackingLagVerdict::Ok { .. }),
            "{rate} oct/min on a proportional corner must pass: {v:#?}"
        );
    }
}

/// A fixed corner at the DEPLOYED 1 oct/min also passes. This is the row that
/// says the deployed pair is fine, which is the operator-facing half of the
/// tracking-lag finding.
#[test]
fn the_deployed_slow_sweep_passes_on_a_fixed_corner_too() {
    let v = assess_tracking_lag(
        PROBE_BAND,
        SweepRate::LogOctPerMin(1.0),
        BandwidthMode::FixedHz(10.0),
        MEASURED_LAG,
        FS,
    );
    println!("  1 oct/min FixedHz(10): ratio {:.4}", v.ratio());
    assert!(matches!(v, TrackingLagVerdict::Ok { .. }), "{v:#?}");
}

/// The band between the thresholds warns rather than refuses. Found by bisecting
/// the sweep rate, so the test cannot drift out of the band if a threshold moves.
#[test]
fn the_middle_band_advises_instead_of_refusing() {
    let probe = |rate: f64| {
        assess_tracking_lag(
            PROBE_BAND,
            SweepRate::LogOctPerMin(rate),
            BandwidthMode::FixedHz(10.0),
            MEASURED_LAG,
            FS,
        )
    };
    // The ratio is very nearly linear in rate, so aim at the midpoint of the two
    // thresholds and then confirm rather than assume.
    let target = 0.5 * (TRACKING_LAG_ADVISORY_RATIO + TRACKING_LAG_REFUSE_RATIO);
    let mut rate = 60.0 * target / probe(60.0).ratio();
    for _ in 0..40 {
        let r = probe(rate).ratio();
        if (r - target).abs() < 1e-4 {
            break;
        }
        rate *= target / r;
    }
    let v = probe(rate);
    println!("  {rate:.2} oct/min FixedHz(10): {v:#?}");
    assert!(
        matches!(v, TrackingLagVerdict::Advisory { .. }),
        "a ratio of {:.3} between {TRACKING_LAG_ADVISORY_RATIO} and \
         {TRACKING_LAG_REFUSE_RATIO} must ADVISE, not refuse: {v:#?}",
        v.ratio()
    );
    assert!(v.message().is_some(), "an advisory still says why");
}

/// No lag, no beat, no verdict. The check cannot manufacture a refusal out of a
/// configuration with nothing to be late.
#[test]
fn a_zero_lag_can_never_fail_the_check() {
    for rate in [1.0, 60.0, 600.0] {
        let v = assess_tracking_lag(
            PROBE_BAND,
            SweepRate::LogOctPerMin(rate),
            BandwidthMode::FixedHz(1.0),
            0,
            FS,
        );
        assert!(
            matches!(v, TrackingLagVerdict::Ok { ratio } if ratio == 0.0),
            "{v:#?}"
        );
    }
}

/// A DOWNWARD sweep beats just as hard as an upward one: the reference is behind
/// the signal either way. Signs are the classic place for this kind of check to
/// be half-implemented.
#[test]
fn a_downward_sweep_is_judged_the_same_as_an_upward_one() {
    let up = assess_tracking_lag(
        PROBE_BAND,
        SweepRate::LogOctPerMin(60.0),
        BandwidthMode::FixedHz(10.0),
        MEASURED_LAG,
        FS,
    );
    let down = assess_tracking_lag(
        PROBE_BAND,
        SweepRate::LogOctPerMin(-60.0),
        BandwidthMode::FixedHz(10.0),
        MEASURED_LAG,
        FS,
    );
    assert!(
        down.is_refusal(),
        "a downward sweep must refuse too: {down:#?}"
    );
    // Not identical (the log law is asymmetric in the two directions) but the
    // same order, and both well past the refusal line.
    assert!(
        (down.ratio() / up.ratio() - 1.0).abs() < 0.1,
        "up {:.3} vs down {:.3}",
        up.ratio(),
        down.ratio()
    );
}

/// A LINEAR sweep law is worst at the BAND BOTTOM, not the top: the beat is
/// constant in Hz while a proportional corner shrinks with frequency. The scan
/// has to find that on its own.
#[test]
fn a_linear_law_is_judged_at_the_band_bottom() {
    let v = assess_tracking_lag(
        PROBE_BAND,
        SweepRate::LinearHzPerSec(200.0),
        BandwidthMode::Proportional {
            pct: 10.0,
            max_hz: 100.0,
        },
        MEASURED_LAG,
        FS,
    );
    println!("  linear 200 Hz/s, proportional corner: {v:#?}");
    match v {
        TrackingLagVerdict::Refuse { at_hz, .. } | TrackingLagVerdict::Advisory { at_hz, .. } => {
            assert!(
                (at_hz - PROBE_BAND.0).abs() < 1.0,
                "a linear law's worst point is the band bottom, got {at_hz:.1} Hz"
            );
        }
        TrackingLagVerdict::Ok { ratio } => {
            panic!("200 Hz/s against a 6 Hz corner at 60 Hz should not pass (ratio {ratio:.3})")
        }
    }
}

// ---------------------------------------------------------------------------
// The gate is WIRED, not merely present.
// ---------------------------------------------------------------------------

/// The widening and the check both reach an actual `arm()`, on the SimBackend's own
/// 4-frame lookahead as the estimate: a narrow corner that even 4 frames of lag beats is
/// widened, said in the log, and armed; a sweep past the widest filter is still refused.
#[test]
fn arm_suits_the_filter_to_the_sweep_and_refuses_only_what_none_can_follow() {
    use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
    use hertzforge_hal_sim::SimConfig;
    use hertzforge_sine::profile::{ProfileRow, SineProfile};
    use hertzforge_sine::service::{ServiceError, SineService};
    use hertzforge_sine::{
        BidirSweepConfig, CaptureConfig, ColaConfig, CompositeMode, CompressionPreset,
        ControlChannel, ControlSet, FeedforwardConfig, LadderConfig, NotchGovernorConfig, RungFor,
        SineMode, SineTestConfig, SweepDirection, SweepTarget,
    };

    let fs = 16_384.0;
    let mut profile = SineProfile::new("flat");
    profile.push(ProfileRow::accel(60.0, 1.0));
    profile.push(ProfileRow::accel(500.0, 1.0));

    let mut table = ChannelTable::new();
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.units = Units::AccelG;
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    table.channels.push(ctrl);
    table.channels.push(drv);

    // 4 frames at 16384 Hz is 0.244 ms. To beat a corner by more than half at
    // 500 Hz that needs a very fast sweep and a very narrow corner - 3000
    // oct/min against a 0.02 Hz corner. Absurd as a test, which is fine: the
    // question here is whether arm() suits the filter at all.
    let cfg = |oct_per_min: f64| SineTestConfig {
        profile: profile.clone(),
        mode: SineMode::Sweep(BidirSweepConfig {
            band: (60.0, 500.0),
            rate: hertzforge_dsp::sweep::SweepRate::LogOctPerMin(oct_per_min),
            start_hz: 60.0,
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
        tracking_bw: BandwidthMode::FixedHz(0.02),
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
        drive_vpk_ceiling: 1e4,
        drive_vpk_abort: 1e5,
        fault_debounce_ticks: 0,
        kinematic_monitor: false,
        capture: CaptureConfig::default(),
        cola: ColaConfig::default(),
        shaker: None,
        moving_mass: Default::default(),
        review_hold: false,
        control_tick_frames: 64,
        fs_hz: None,
        metadata: Vec::new(),
        law_guards: None,
        control_tick_s: None,
        schedule: Default::default(),
    };

    let sim = SimConfig::new()
        .sample_rate_hz(fs)
        .resonance(250.0, 20.0)
        .noise_level(1e-4)
        .feedthrough(0.35)
        .shared_clock(true)
        .max_output_channels(2)
        .seed(1);
    let service = |oct_per_min: f64| {
        let mut svc = SineService::new(
            cfg(oct_per_min),
            table.clone(),
            Box::new(sim.clone().build()),
            hertzforge_module_abi::StationClass::HertzforgeSim,
            1,
            None,
        )
        .expect("the config is otherwise valid - the gate lives at arm, not at new");
        svc.assess_feasibility()
            .expect("no shaker record, so feasibility is not evaluated");
        svc
    };
    let mut svc = service(3000.0);
    svc.arm().expect("the filter suits itself to the sweep");
    let BandwidthMode::FixedHz(set) = svc.tracking_bw() else {
        panic!("a fixed filter stays fixed: {:?}", svc.tracking_bw());
    };
    assert!(set > 0.02, "the filter was widened: {set} Hz");
    let said =
        svc.log().events().iter().any(|e| {
            format!("{e:?}").contains(&format!("the tracking filter set itself to {set} Hz"))
        });
    assert!(said, "{:?}", svc.log().events());

    let mut svc = service(3.0e5);
    let err = svc.arm().expect_err("arm must refuse");
    let text = format!("{err}");
    println!("  arm refused with: {text}");
    assert!(
        matches!(err, ServiceError::Config(_)),
        "a tracking-lag refusal is a CONFIG refusal, not a plant fault: {err:?}"
    );
    assert!(
        text.contains("tracking bandwidth") && text.contains("lag"),
        "the arm refusal must carry the check's own sentence: {text}"
    );
}

/// A linear sweep so fast that, one transport lag ago, its frequency would have
/// been below 0 Hz is the worst case of all, not a case to skip. At 1e6 Hz/s
/// over 100 to 800 Hz every scan point was skipped and the gate passed it.
#[test]
fn a_linear_sweep_that_crosses_zero_inside_one_lag_is_refused() {
    let v = assess_tracking_lag(
        (100.0, 800.0),
        SweepRate::LinearHzPerSec(1.0e6),
        BandwidthMode::FixedHz(0.5),
        64,
        4096.0,
    );
    assert!(v.is_refusal(), "got ratio {:.3}: {v:?}", v.ratio());
    // Downward too: one lag ago it was above the band, never skipped.
    let slow = assess_tracking_lag(
        (100.0, 800.0),
        SweepRate::LinearHzPerSec(1.0e-4),
        BandwidthMode::FixedHz(0.5),
        64,
        4096.0,
    );
    assert!(!slow.is_refusal() && slow.ratio() < TRACKING_LAG_ADVISORY_RATIO);
}

/// A filter the sweep outruns is widened until the sweep passes, no further than it needs
/// and never narrowed; one that follows already is left alone.
#[test]
fn the_filter_widens_to_suit_the_sweep() {
    let suit = |rate, bw| suit_tracking(PROBE_BAND, rate, bw, MEASURED_LAG, FS);
    let verdict = |rate, bw| assess_tracking_lag(PROBE_BAND, rate, bw, MEASURED_LAG, FS);
    for rate in [
        SweepRate::LogOctPerMin(60.0),
        SweepRate::LogOctPerMin(-60.0),
        SweepRate::LinearHzPerSec(100.0),
    ] {
        for bw in [
            BandwidthMode::FixedHz(10.0),
            BandwidthMode::FixedHz(0.01),
            BandwidthMode::Proportional {
                pct: 1.0,
                max_hz: 2.0,
            },
        ] {
            let set = suit(rate, bw);
            let v = verdict(rate, set);
            println!("  {rate:?} {bw:?} -> {set:?} ratio {:.3}", v.ratio());
            assert!(matches!(v, TrackingLagVerdict::Ok { .. }), "{set:?}: {v:?}");
            assert!(
                v.ratio() > 0.9 * TRACKING_LAG_ADVISORY_RATIO,
                "no wider than it needs: {set:?}, ratio {:.3}",
                v.ratio()
            );
        }
    }
    let usual = BandwidthMode::Proportional {
        pct: 10.0,
        max_hz: 100.0,
    };
    assert_eq!(suit(SweepRate::LogOctPerMin(1.0), usual), usual);

    // Too fast for any filter: half the frequency is the widest there is, and the check still
    // refuses, asking for a slower sweep and not for a wider filter.
    let v = verdict(
        SweepRate::LogOctPerMin(1000.0),
        suit(SweepRate::LogOctPerMin(1000.0), usual),
    );
    assert!(v.is_refusal(), "{v:?}");
    let text = v.message().unwrap();
    assert!(
        text.contains("slow the sweep") && !text.contains("widen"),
        "{text}"
    );
    // No delay, no band, nothing to suit.
    assert_eq!(
        suit_tracking(PROBE_BAND, SweepRate::LogOctPerMin(60.0), usual, 0, FS),
        usual
    );
    assert_eq!(
        suit_tracking(
            (f64::NAN, 500.0),
            SweepRate::LogOctPerMin(60.0),
            usual,
            9,
            FS
        ),
        usual
    );
}
