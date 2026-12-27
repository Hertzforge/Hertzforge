//! Identification with a short broadband pulse, on a simulated article whose gain is
//! known; a dense band grid's default wavelets; and the drive the review predicts.

mod common;

use common::*;
use hertzforge_hal_sim::plant::{PlantModel, ResonatorBank};
use hertzforge_hal_sim::SimConfig;
use hertzforge_srs::service::config::{BandFraction, SysIdExcitation, SysIdSpec, TargetSrs};
use hertzforge_srs::service::pacer::VirtualPacer;
use hertzforge_srs::service::report::RunState;
use hertzforge_srs::{FirePath, HalPulsePlant, SrsShockService, SrsTestConfig};

/// Two modes at Q 2.5 on a broadband path, with a little sensor noise, as the simulated
/// station has them, at its default rate for a shock.
const RATE: f64 = 51_200.0;
const FEEDTHROUGH: f64 = 0.35;
const NOISE: f64 = 2e-4;

/// The gain read at each line may differ from the article's own by this much, a fraction.
const GAIN_TOLERANCE: f64 = 0.05;

fn modes() -> Vec<(f64, f64)> {
    vec![(200.0, 2.5), (550.0, 2.5)]
}

fn station(cfg: SrsTestConfig, name: &str) -> SrsShockService {
    let backend = SimConfig::new()
        .sample_rate_hz(RATE)
        .resonances(modes())
        .noise_level(NOISE)
        .feedthrough(FEEDTHROUGH)
        .shared_clock(true)
        .build();
    let class = hertzforge_module_abi::StationClass::HertzforgeSim;
    let plant = HalPulsePlant::new(backend, siso_table(), class).unwrap();
    let dir = std::env::temp_dir().join(format!("hertzforge-srs-{name}-{}", std::process::id()));
    let path = FirePath::Host(Box::new(plant));
    let mut s = SrsShockService::new(cfg, siso_table(), path, Some(dir)).unwrap();
    s.set_pacer(Box::new(VirtualPacer::new(0.010)));
    s
}

/// A half-sine's spectrum at a sixth of an octave from 20 Hz: 35 bands.
fn half_sine_spectrum(excitation: SysIdExcitation, nfft: usize) -> SrsTestConfig {
    let mut c = closed_cfg(1.0);
    c.f_lo_hz = 20.0;
    c.f_hi_hz = 1015.93;
    c.fraction = BandFraction::Sixth;
    c.target = TargetSrs::Breakpoints {
        points: vec![
            (20.0, 1.8286),
            (71.272, 3.7946),
            (226.274, 2.2694),
            (1015.94, 2.0170),
        ],
    };
    c.synthesis.max_iters = 50;
    c.synthesis.max_gain_db_per_iter = 3.0;
    c.sysid = Some(SysIdSpec {
        excitation,
        nfft,
        ..SysIdSpec::default()
    });
    c
}

#[test]
fn a_short_broadband_pulse_reads_the_articles_own_gain() {
    let article = PlantModel::Resonators(ResonatorBank {
        resonances: modes(),
        feedthrough: FEEDTHROUGH,
        transport_delay_samples: 0,
    });
    for nfft in [1024, 8192] {
        let mut s = station(
            half_sine_spectrum(SysIdExcitation::StandardPulse, nfft),
            "pulse-id",
        );
        assert_eq!(identify(&mut s), RunState::AwaitingReview, "{:?}", s.trip());
        let v = s.identification_view().unwrap();
        let known = article.analytic_frf_at(&v.freqs_hz, RATE);
        let mut worst = (0.0f64, 0.0, 0.0, 0.0);
        for (k, &f) in v.freqs_hz.iter().enumerate() {
            if !(v.band_hz.0..=v.band_hz.1).contains(&f) {
                continue;
            }
            let want = known.get(k, 0, 0).norm();
            let off = (v.h_mag[k] / want - 1.0).abs();
            if off > worst.0 {
                worst = (off, f, v.h_mag[k], want);
            }
        }
        let (off, f, got, want) = worst;
        assert!(
            off < GAIN_TOLERANCE,
            "{nfft} points: {got:.3} g/V read at {f:.1} Hz, where the article has {want:.3}"
        );
        let id = s.status().identification.unwrap();
        assert!(id.coherence_mean > 0.95, "{id:?}");
    }
}

#[test]
fn a_dense_grids_spectrum_is_reached_and_the_run_completes() {
    for excitation in [SysIdExcitation::Shaped, SysIdExcitation::StandardPulse] {
        let mut s = station(half_sine_spectrum(excitation, 4096), "dense");
        assert_eq!(identify(&mut s), RunState::AwaitingReview, "{:?}", s.trip());
        let (vpk, level_db) = s.review_drive_vpk().expect("a prediction at the review");
        assert_eq!(level_db, 0.0);
        s.proceed_after_review().unwrap();
        let after = s.predicted_drive_vpk_at(0.0).unwrap();
        assert!(
            (vpk / after - 1.0).abs() < 1e-9,
            "the review says {vpk} V and the armed pulse needs {after} V"
        );
        for _ in 0..RUN_PULSE_BOUND {
            if !matches!(s.state(), RunState::Armed | RunState::Firing) || !s.fire_pulse().unwrap()
            {
                break;
            }
        }
        assert_eq!(s.state(), RunState::Stopped, "trip: {:?}", s.trip());
        let rows = s.report_data().pulses;
        let worst = rows.last().unwrap().worst_err_db.unwrap();
        assert!(worst.abs() < 3.0, "{worst} dB at the last pulse");
    }
}
