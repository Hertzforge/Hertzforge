//! The rate the run asks of the station is the configuration's, not the rate the
//! backend reports before it is configured (on an NI 9234 its default of
//! 51200 Hz, which no reference built for another grid can arm on).

mod common;
mod service_common;

use hertzforge_hal_sim::plants::SineStructure;
use hertzforge_mimo_mixed::service::*;
use service_common::*;

/// A run whose reference is on a 2 Hz grid of 4096-sample frames needs 8192 Hz;
/// the simulator reports 16384 Hz before it is configured.
fn half_rate_config() -> hertzforge_mimo_mixed::config::MimoMixedConfig {
    let s = SineStructure::Linear4x4;
    let mut cfg = run_config(s, 0.25, Vec::new(), 2.0);
    let n = s.n_controls();
    cfg.reference = reference(LINES, DF / 2.0, (10, 900), FLOOR_G2HZ, &coherence(n, 0.25));
    cfg
}

#[test]
fn mimo_mixed_arms_at_the_rate_it_is_given_not_the_backends_default() {
    let s = SineStructure::Linear4x4;
    // Without the rate, the run asks for the backend's default and refuses.
    let mut svc = service(s, half_rate_config());
    assert!(svc.arm().is_err(), "armed at the backend's default rate");
    // With it, the station is asked for the grid's rate and adopts it.
    let mut svc = service(s, half_rate_config()).with_sample_rate(FS / 2.0);
    svc.arm().expect("arms at the configuration's rate");
    assert_eq!(svc.sample_rate_hz(), FS / 2.0);
}

/// A station whose response trails its drive by more than a quarter frame (a
/// hardware station's output queue: 1321 frames on the NI loopback at 12800 Hz)
/// is identified at its true lag, and the loopback's coherence passes the gate.
#[test]
fn mimo_mixed_identifies_a_lag_longer_than_a_quarter_frame() {
    use hertzforge_hal_sim::{SimBackend, SimConfig};
    use hertzforge_module_abi::StationClass;
    let s = SineStructure::Linear4x4;
    let delay = 1500;
    let cfg = run_config(s, 0.25, Vec::new(), 2.0);
    assert!(
        delay > 2 * (LINES - 1) / 4,
        "the delay is past a quarter frame"
    );
    let b: SimBackend = SimConfig::new()
        .sample_rate_hz(FS)
        .plant(s.build().model)
        .noise_level(1e-4)
        .seed(7)
        .shared_clock(true)
        .transport_delay_samples(delay)
        .build();
    let laws = MimoMixedLaws::builtin(&cfg).expect("built-in laws");
    let mut svc = MimoMixedService::new(
        cfg,
        table(s),
        Box::new(b),
        StationClass::HertzforgeSim,
        laws,
    )
    .expect("service");
    svc.arm().expect("arm");
    let id = svc.identify().expect("identify");
    assert!(
        // The simulator adds its own few frames on top of the delay.
        (delay..delay + 32).contains(&id.lag_frames),
        "lag {} against the station's {delay}",
        id.lag_frames
    );
    assert!(
        id.band_coherence.iter().all(|c| *c > 0.9),
        "{:?}",
        id.band_coherence
    );
}
