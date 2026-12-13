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
