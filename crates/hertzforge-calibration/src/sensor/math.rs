//! The comparison's arithmetic.
//!
//! Each channel's tone at one frequency is a complex amplitude in volts. The
//! test sensor's sensitivity is the reference's times the magnitude of the
//! ratio of the two, and its phase relative to the motion is the ratio's phase
//! plus the reference's own (the reference's output leads its motion by
//! `φ_ref(f)`, so the ratio's phase is `φ_dut − φ_ref(f)`):
//!
//! `S_dut = S_ref(f) × |V_dut| / |V_ref|`, `φ_dut = arg V_dut − arg V_ref + φ_ref(f)`.
//!
//! The ratio also carries the two channels' gain and phase mismatch. Measured
//! once with the test sensor on channel A and the reference on B, and again
//! with the cables swapped, the mismatch enters the two ratios inversely: the
//! geometric mean of their magnitudes and the mean of their phases are free of
//! it, and half their difference is the mismatch itself.
//!
//! Phases are in degrees and wrapped to (−180, 180].

use serde::{Deserialize, Serialize};

/// Wraps an angle in degrees to (−180, 180].
pub fn wrap_deg(deg: f64) -> f64 {
    let r = deg.rem_euclid(360.0);
    if r > 180.0 {
        r - 360.0
    } else {
        r
    }
}

/// A tone's complex amplitude.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Phasor {
    pub re: f64,
    pub im: f64,
}

impl Phasor {
    pub fn from_polar(magnitude: f64, deg: f64) -> Phasor {
        let r = deg.to_radians();
        Phasor {
            re: magnitude * r.cos(),
            im: magnitude * r.sin(),
        }
    }

    pub fn magnitude(self) -> f64 {
        self.re.hypot(self.im)
    }

    pub fn phase_deg(self) -> f64 {
        wrap_deg(self.im.atan2(self.re).to_degrees())
    }
}

/// The ratio of the test sensor's channel to the reference's, `V_dut / V_ref`.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Ratio {
    pub magnitude: f64,
    pub phase_deg: f64,
}

impl Ratio {
    /// The ratio of two tones. Refuses a channel that read no tone, or a value
    /// that is not a number, naming which.
    pub fn of(dut: Phasor, reference: Phasor) -> Result<Ratio, String> {
        for (who, p) in [("test sensor", dut), ("reference", reference)] {
            if !(p.re.is_finite() && p.im.is_finite()) {
                return Err(format!("the {who}'s amplitude is not a number"));
            }
            if p.magnitude() == 0.0 {
                return Err(format!(
                    "the {who}'s channel read no tone; check the sensor, its cable and its supply"
                ));
            }
        }
        Ok(Ratio {
            magnitude: dut.magnitude() / reference.magnitude(),
            phase_deg: wrap_deg(dut.phase_deg() - reference.phase_deg()),
        })
    }
}

/// The two ratios of a channel swap combined.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Swap {
    /// The ratio with the channels' mismatch cancelled.
    pub ratio: Ratio,
    /// Channel A's gain over channel B's, as observed.
    pub channel_gain_ratio: f64,
    /// Channel A's phase less channel B's, degrees, as observed.
    pub channel_phase_deg: f64,
}

/// Combines `r1`, measured with the test sensor on channel A and the reference
/// on B, and `r2`, measured after the cables were swapped. The magnitude is
/// `√(|r1|·|r2|)` and the phase the mean of the two, taken across the wrap; the
/// half-differences are the channels' gain ratio and phase difference. A phase
/// mismatch is taken to lie within ±90°.
pub fn swap(r1: Ratio, r2: Ratio) -> Result<Swap, String> {
    for r in [r1, r2] {
        if !(r.magnitude.is_finite() && r.magnitude > 0.0 && r.phase_deg.is_finite()) {
            return Err(format!(
                "a ratio of {} at {}° cannot be combined",
                r.magnitude, r.phase_deg
            ));
        }
    }
    let half = wrap_deg(r1.phase_deg - r2.phase_deg) / 2.0;
    Ok(Swap {
        ratio: Ratio {
            magnitude: (r1.magnitude * r2.magnitude).sqrt(),
            phase_deg: wrap_deg(r2.phase_deg + half),
        },
        channel_gain_ratio: (r1.magnitude / r2.magnitude).sqrt(),
        channel_phase_deg: half,
    })
}

/// The test sensor's sensitivity, mV/g, and, where the reference's phase is
/// known, its phase relative to the motion, degrees.
pub fn sensitivity(
    reference_mv_per_g: f64,
    reference_phase_deg: Option<f64>,
    ratio: Ratio,
) -> (f64, Option<f64>) {
    (
        reference_mv_per_g * ratio.magnitude,
        reference_phase_deg.map(|p| wrap_deg(ratio.phase_deg + p)),
    )
}

/// The deviation of a sensitivity from the one at the reference frequency, in
/// percent and in dB.
pub fn deviation(mv_per_g: f64, at_reference_mv_per_g: f64) -> (f64, f64) {
    let q = mv_per_g / at_reference_mv_per_g;
    ((q - 1.0) * 100.0, 20.0 * q.log10())
}

/// Sensitivities measured at several levels: their mean and the largest
/// deviation of one from it, percent. Refuses fewer than two levels, or a
/// sensitivity that is not a positive number.
pub fn linearity(mv_per_g: &[f64]) -> Result<(f64, f64), String> {
    if mv_per_g.len() < 2 {
        return Err("linearity needs sensitivities at two levels or more".into());
    }
    if let Some(bad) = mv_per_g.iter().find(|s| !(s.is_finite() && **s > 0.0)) {
        return Err(format!("a sensitivity of {bad} mV/g is not a sensitivity"));
    }
    let mean = mv_per_g.iter().sum::<f64>() / mv_per_g.len() as f64;
    let worst = mv_per_g
        .iter()
        .map(|s| ((s / mean - 1.0) * 100.0).abs())
        .fold(0.0, f64::max);
    Ok((mean, worst))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wrapping_lands_in_the_half_open_interval() {
        assert_eq!(wrap_deg(180.0), 180.0);
        assert_eq!(wrap_deg(-180.0), 180.0);
        assert_eq!(wrap_deg(190.0), -170.0);
        assert_eq!(wrap_deg(-541.0), 179.0);
        assert_eq!(wrap_deg(0.0), 0.0);
    }

    #[test]
    fn the_ratio_gives_the_sensitivity_and_phase() {
        let r = Ratio::of(
            Phasor::from_polar(0.5, 170.0),
            Phasor::from_polar(1.0, -175.0),
        )
        .unwrap();
        assert!((r.magnitude - 0.5).abs() < 1e-15);
        assert!((r.phase_deg + 15.0).abs() < 1e-9, "{}", r.phase_deg);
        // The reference lags its motion by 1°, so the test sensor lags its
        // motion by 1° more than the ratio says.
        let (s, p) = sensitivity(100.0, Some(-1.0), r);
        assert!((s - 50.0).abs() < 1e-12);
        assert!((p.unwrap() + 16.0).abs() < 1e-9);
        assert_eq!(sensitivity(100.0, None, r).1, None);
    }

    #[test]
    fn a_dead_channel_is_named() {
        let zero = Phasor { re: 0.0, im: 0.0 };
        let one = Phasor { re: 1.0, im: 0.0 };
        assert!(Ratio::of(zero, one).unwrap_err().contains("test sensor"));
        assert!(Ratio::of(one, zero).unwrap_err().contains("reference"));
        let nan = Phasor {
            re: f64::NAN,
            im: 0.0,
        };
        assert!(Ratio::of(one, nan).unwrap_err().contains("not a number"));
    }

    #[test]
    fn the_swap_takes_the_mean_phase_across_the_wrap() {
        // The true phase is 180°; the channels differ by 2°, so the two
        // readings straddle the wrap.
        let s = swap(
            Ratio {
                magnitude: 1.0,
                phase_deg: -178.0,
            },
            Ratio {
                magnitude: 1.0,
                phase_deg: 178.0,
            },
        )
        .unwrap();
        assert!((s.ratio.phase_deg - 180.0).abs() < 1e-12);
        assert!((s.channel_phase_deg - 2.0).abs() < 1e-12);
    }

    #[test]
    fn deviation_is_in_percent_and_db() {
        let (pct, db) = deviation(110.0, 100.0);
        assert!((pct - 10.0).abs() < 1e-12);
        assert!((db - 0.827_853_703_164_5).abs() < 1e-9);
    }

    #[test]
    fn linearity_is_the_largest_deviation_from_the_mean() {
        let (mean, worst) = linearity(&[10.04, 10.03, 10.05]).unwrap();
        assert!((mean - 10.04).abs() < 1e-12);
        assert!((worst - 0.01 / 10.04 * 100.0).abs() < 1e-9);
        assert!(linearity(&[10.0]).is_err());
        assert!(linearity(&[10.0, 0.0]).is_err());
    }
}
