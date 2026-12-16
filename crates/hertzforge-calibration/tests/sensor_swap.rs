//! The channel swap cancels any gain and phase mismatch between the two
//! channels: whatever the mismatch, the combined ratio is the true one, and the
//! half-difference is the mismatch itself.

use hertzforge_calibration::sensor::math::{swap, wrap_deg, Phasor, Ratio};

/// A small deterministic generator, so a failure names a case that can be run
/// again.
struct Lcg(u64);

impl Lcg {
    fn unit(&mut self) -> f64 {
        self.0 = self
            .0
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        (self.0 >> 11) as f64 / (1u64 << 53) as f64
    }
    fn between(&mut self, lo: f64, hi: f64) -> f64 {
        lo + (hi - lo) * self.unit()
    }
}

fn mul(p: Phasor, q: Phasor) -> Phasor {
    Phasor {
        re: p.re * q.re - p.im * q.im,
        im: p.re * q.im + p.im * q.re,
    }
}

#[test]
fn the_swap_recovers_the_true_ratio_under_any_channel_mismatch() {
    let mut rng = Lcg(0x5eed_cafe);
    let mut uncancelled = 0;
    for case in 0..2000 {
        // The truth: the sensors' ratio, anywhere from 0.01 to 100, at any
        // phase, at any level and motion phase.
        let true_mag = 10f64.powf(rng.between(-2.0, 2.0));
        let true_deg = rng.between(-180.0, 180.0);
        let level = rng.between(0.001, 5.0);
        let motion_deg = rng.between(-180.0, 180.0);
        // Each channel's gain 0.98 to 1.02 and phase ±2°.
        let ch_a = Phasor::from_polar(rng.between(0.98, 1.02), rng.between(-2.0, 2.0));
        let ch_b = Phasor::from_polar(rng.between(0.98, 1.02), rng.between(-2.0, 2.0));

        let x_ref = Phasor::from_polar(level, motion_deg);
        let x_dut = Phasor::from_polar(level * true_mag, motion_deg + true_deg);
        let r1 = Ratio::of(mul(ch_a, x_dut), mul(ch_b, x_ref)).unwrap();
        let r2 = Ratio::of(mul(ch_b, x_dut), mul(ch_a, x_ref)).unwrap();
        let s = swap(r1, r2).unwrap();

        assert!(
            (s.ratio.magnitude / true_mag - 1.0).abs() < 1e-9,
            "case {case}: {} for {true_mag}",
            s.ratio.magnitude
        );
        assert!(
            wrap_deg(s.ratio.phase_deg - true_deg).abs() < 1e-9,
            "case {case}: {}° for {true_deg}°",
            s.ratio.phase_deg
        );
        let gain = ch_a.magnitude() / ch_b.magnitude();
        let phase = wrap_deg(ch_a.phase_deg() - ch_b.phase_deg());
        assert!(
            (s.channel_gain_ratio / gain - 1.0).abs() < 1e-9,
            "case {case}"
        );
        assert!((s.channel_phase_deg - phase).abs() < 1e-9, "case {case}");

        // The mismatch was there to cancel: one connection alone is off.
        if (r1.magnitude / true_mag - 1.0).abs() > 1e-6 {
            uncancelled += 1;
        }
    }
    assert!(
        uncancelled > 1900,
        "only {uncancelled} cases had a mismatch to cancel"
    );
}

#[test]
fn a_ratio_that_is_not_a_number_is_refused() {
    let good = Ratio {
        magnitude: 1.0,
        phase_deg: 0.0,
    };
    let bad = Ratio {
        magnitude: f64::NAN,
        phase_deg: 0.0,
    };
    assert!(swap(good, bad).is_err());
    assert!(swap(
        good,
        Ratio {
            magnitude: 0.0,
            phase_deg: 0.0
        }
    )
    .is_err());
}
