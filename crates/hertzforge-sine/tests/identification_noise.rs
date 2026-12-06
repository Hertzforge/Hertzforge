//! The drive Sine seeds from its identification lands the response on target
//! where response noise leaves the identification's coherence poor but trusted.
//!
//! The run starts from the feedforward drive `target / |H|`, with `|H|` from the
//! system identification. Estimated as `sqrt(Gyy/Gxx)`, response noise reads it
//! high by about `1/sqrt(coherence)`, so the seeded drive starts that much low on
//! every line the trust gate passes. The H1 estimate `|Gxy|/Gxx` is not biased by
//! it. These tests identify a simulated plant with additive response noise sized
//! so the dwell line identifies at coherence 0.6 to 0.8, above the 0.5 trust
//! floor, and hold the response the seeded drive gives on the exact plant to the
//! target. The seed is read before any feedback acts on it.
//!
//! The run is SIMULATED; nothing here is evidence about hardware.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_hal_sim::SimConfig;
use hertzforge_sine::service::config::{
    CaptureConfig, ColaConfig, ControlChannel, ControlSet, SineMode, SineTestConfig,
};
use hertzforge_sine::{
    CompositeMode, CompressionPreset, DwellFor, DwellPlan, FeedforwardConfig, LadderConfig,
    NotchGovernorConfig, ProfileRow, RungFor, SineProfile, SineService,
};

const FS: f64 = 16_384.0;
const DWELL_HZ: f64 = 180.0;
const PRETEST: usize = 32_768 * 256;

/// The plant: one mode at 250 Hz, Q 5, with feedthrough and additive response
/// noise `sigma`.
fn sim(sigma: f64) -> SimConfig {
    SimConfig::new()
        .sample_rate_hz(FS)
        .resonance(250.0, 5.0)
        .noise_level(sigma)
        .feedthrough(0.35)
        .shared_clock(true)
        .max_output_channels(2)
        .seed(0x51E5_0007)
}

fn service(sigma: f64) -> SineService {
    let mut table = ChannelTable::new();
    let mut c = Channel::new(1);
    c.role = ChannelRole::Control;
    c.units = Units::AccelG;
    table.channels.push(c);
    let mut d = Channel::new(2);
    d.role = ChannelRole::Drive;
    d.units = Units::VoltageV;
    table.channels.push(d);
    let mut profile = SineProfile::new("flat");
    profile.push(ProfileRow::accel(60.0, 1.0));
    profile.push(ProfileRow::accel(500.0, 1.0));
    let cfg = SineTestConfig {
        profile,
        mode: SineMode::Dwell(DwellPlan {
            freq_hz: DWELL_HZ,
            for_: DwellFor::Seconds(600.0),
        }),
        control: ControlSet {
            channels: vec![ControlChannel {
                index: 1,
                weight: 1.0,
            }],
            mode: CompositeMode::WeightedAvg,
        },
        limit_profiles: Vec::new(),
        blend_w: 0.5,
        compression: CompressionPreset::Fast,
        tracking_bw: BandwidthMode::Proportional {
            pct: 10.0,
            max_hz: 100.0,
        },
        feedforward: FeedforwardConfig::default(),
        notch: NotchGovernorConfig::default(),
        ladder: LadderConfig {
            sysid_level_db: -58.0,
            start_db: 0.0,
            table_db: vec![0.0],
            per_rung: RungFor::Seconds(600.0),
            full_for: RungFor::Seconds(600.0),
        },
        // The identification burst is at its level under the drive ceiling
        // (Kevin, 2026-12-05), band-limited to the identification band, so a
        // realistic 5 V ceiling (the seeded drive is about 0.64 V) and the level
        // set for the response noise below: -58 dB puts the dwell's lines at
        // coherence about 0.74.
        sysid_level_db: -58.0,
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
    };
    SineService::new(
        cfg,
        table,
        Box::new(sim(sigma).build()),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        0x51E5_0007,
        None,
    )
    .unwrap()
}

/// What one identification seeded.
struct Seeded {
    /// The coherence of the two grid lines that bracket the dwell.
    coherence: (f64, f64),
    /// Whether the trust gate passed both.
    trusted: bool,
    /// The response the seeded drive gives on the exact plant, dB re the target.
    landed_db: f64,
    /// Over the trusted lines at coherence 0.6 to 0.8: how many, and the mean
    /// response their feedforward drive `target / |H|` gives on the exact plant,
    /// dB re the target.
    band_lines: usize,
    band_landed_db: f64,
}

/// Identify with response noise `sigma` (g rms per sample), engage, and read the
/// seeded drive before any loop runs.
fn seeded(sigma: f64) -> Seeded {
    let mut s = service(sigma);
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    s.run_sysid(PRETEST).unwrap();
    let frf = s.frf().expect("identified").clone();
    assert!(s.coherence_gate().unwrap(), "the gate passes");
    let seed = s.drive_scale();
    let exact = sim(sigma).plant.analytic_frf_at(&frf.freqs, FS);
    let exact_at_dwell = sim(sigma)
        .plant
        .analytic_frf_at(&[DWELL_HZ], FS)
        .get(0, 0, 0)
        .norm();
    let k = frf
        .freqs
        .iter()
        .position(|&f| f >= DWELL_HZ)
        .expect("dwell on the grid");
    let band: Vec<f64> = (0..frf.freqs.len())
        .filter(|&i| frf.trusted[i] && (0.6..=0.8).contains(&frf.coherence[i]))
        .map(|i| 20.0 * (exact.get(i, 0, 0).norm() / frf.h_mag[i]).log10())
        .collect();
    let out = Seeded {
        coherence: (frf.coherence[k - 1], frf.coherence[k]),
        trusted: frf.trusted[k - 1] && frf.trusted[k],
        landed_db: 20.0 * (seed * exact_at_dwell).log10(),
        band_lines: band.len(),
        band_landed_db: band.iter().sum::<f64>() / band.len().max(1) as f64,
    };
    eprintln!(
        "sigma {sigma}: dwell coherence {:.3}/{:.3}, trusted {}, identified |H| {:.4} \
         (exact {exact_at_dwell:.4}), seed {seed:.5}, response {:+.2} dB re target; \
         {} lines at coherence 0.6 to 0.8 land {:+.2} dB",
        out.coherence.0,
        out.coherence.1,
        out.trusted,
        frf.h_mag[k],
        out.landed_db,
        out.band_lines,
        out.band_landed_db
    );
    out
}

#[test]
fn a_clean_identification_seeds_the_response_on_target() {
    let r = seeded(1e-4);
    assert!(
        r.trusted && r.coherence.0 > 0.99 && r.coherence.1 > 0.99,
        "clean dwell line {:?}",
        r.coherence
    );
    assert!(
        r.landed_db.abs() < 0.2,
        "the clean seed lands the response {:+.2} dB from the target",
        r.landed_db
    );
}

#[test]
fn response_noise_does_not_seed_the_drive_low() {
    // 0.003 g rms of response noise against the identification's burst leaves
    // the dwell's two grid lines at coherence about 0.7, where `sqrt(Gyy/Gxx)`
    // seeds the drive about 1.5 dB low.
    let r = seeded(3e-3);
    assert!(
        r.trusted && (0.6..=0.8).contains(&r.coherence.0) && (0.6..=0.8).contains(&r.coherence.1),
        "the dwell must be trusted at coherence 0.6 to 0.8: {:?}, trusted {}",
        r.coherence,
        r.trusted
    );
    assert!(
        r.landed_db.abs() < 0.5,
        "the seeded drive lands the response {:+.2} dB from the target",
        r.landed_db
    );
    assert!(
        r.band_lines >= 50,
        "only {} lines at coherence 0.6 to 0.8",
        r.band_lines
    );
    assert!(
        r.band_landed_db.abs() < 0.2,
        "the feedforward at {} lines of coherence 0.6 to 0.8 lands the response {:+.2} dB \
         from the target",
        r.band_lines,
        r.band_landed_db
    );
}
