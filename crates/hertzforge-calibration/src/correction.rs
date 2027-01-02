//! Gain and offset corrections for one channel, in volts.
//!
//! A channel is modeled as `actual = gain · nominal + offset`. For a drive
//! output, `nominal` is the voltage commanded and `actual` the voltage the
//! reference meter reads at the output. For an input, `nominal` is the true
//! voltage at the input (what the reference meter reads) and `actual` the
//! voltage the input reports. The correction is the same inverse for both:
//!
//! - an output is commanded `(wanted − offset) / gain` so that `wanted` appears;
//! - an input's reading is reported as `(read − offset) / gain`.
//!
//! The correction works on volts, the quantity the whole system carries between
//! the hardware and the conversion to engineering units, so it never depends on
//! a sensor's sensitivity.

use serde::{Deserialize, Serialize};

/// A channel's gain and offset.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Correction {
    pub gain: f64,
    pub offset_v: f64,
}

impl Correction {
    /// No correction.
    pub const IDENTITY: Correction = Correction {
        gain: 1.0,
        offset_v: 0.0,
    };

    /// The voltage to command (output) or to report (input): the model's
    /// inverse.
    #[inline]
    pub fn invert(&self, v: f64) -> f64 {
        (v - self.offset_v) / self.gain
    }

    /// The model itself: what the channel does to `nominal`.
    #[inline]
    pub fn apply_model(&self, nominal: f64) -> f64 {
        self.gain * nominal + self.offset_v
    }

    /// The correction at `rate_hz`, of one measured at `measured_hz` on a channel whose
    /// gain changes by `gain_per_hz`. Unchanged where either is not known.
    pub fn at_rate(
        &self,
        measured_hz: Option<f64>,
        gain_per_hz: Option<f64>,
        rate_hz: f64,
    ) -> Correction {
        let change = match (measured_hz, gain_per_hz) {
            (Some(m), Some(k)) => k * (rate_hz - m),
            _ => 0.0,
        };
        Correction {
            gain: self.gain + change,
            offset_v: self.offset_v,
        }
    }

    /// Whether the numbers can be used: a finite, positive gain and a finite
    /// offset.
    pub fn check(&self) -> Result<(), String> {
        if !(self.gain.is_finite() && self.gain > 0.0) {
            return Err(format!(
                "a correction's gain must be a positive number, not {}",
                self.gain
            ));
        }
        if !self.offset_v.is_finite() {
            return Err(format!(
                "a correction's offset must be a number, not {}",
                self.offset_v
            ));
        }
        Ok(())
    }
}

/// How large a correction may be before the channel is called broken rather
/// than out of adjustment. A correction past either bound is refused: it would
/// hide a fault, not remove an error.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bounds {
    /// Largest |gain − 1|.
    pub max_gain_deviation: f64,
    /// Largest |offset|, in volts.
    pub max_offset_v: f64,
}

impl Default for Bounds {
    /// 2 % and 50 mV: more than twenty times the 1-year gain and offset limits
    /// of instrumentation-grade converters, so an in-tolerance or modestly
    /// drifted channel is corrected and a damaged one is not.
    fn default() -> Self {
        Bounds {
            max_gain_deviation: 0.02,
            max_offset_v: 0.05,
        }
    }
}

/// A fitted correction and how well the line fits.
#[derive(Debug, Clone, PartialEq)]
pub struct Fit {
    pub correction: Correction,
    /// `actual − model(nominal)` at each point, in the order given.
    pub residuals_v: Vec<f64>,
}

/// Fits `actual = gain · nominal + offset` to `(nominal, actual)` pairs by
/// least squares. Refuses fewer than two distinct nominal values, a value that
/// is not a number, and a result outside `bounds`.
pub fn fit(points: &[(f64, f64)], bounds: &Bounds) -> Result<Fit, String> {
    if points.iter().any(|(x, y)| !x.is_finite() || !y.is_finite()) {
        return Err("a calibration point is not a number".into());
    }
    let n = points.len() as f64;
    let mx = points.iter().map(|p| p.0).sum::<f64>() / n;
    let my = points.iter().map(|p| p.1).sum::<f64>() / n;
    let sxx = points.iter().map(|p| (p.0 - mx).powi(2)).sum::<f64>();
    if points.len() < 2 || sxx.is_nan() || sxx <= 0.0 {
        return Err("a gain and an offset need points at two or more different levels".into());
    }
    let sxy = points.iter().map(|p| (p.0 - mx) * (p.1 - my)).sum::<f64>();
    let gain = sxy / sxx;
    let correction = Correction {
        gain,
        offset_v: my - gain * mx,
    };
    correction.check()?;
    if (gain - 1.0).abs() > bounds.max_gain_deviation {
        return Err(format!(
            "the channel's gain is {gain:.6}, more than {:.2} % from 1: it is not corrected; check the \
             channel and the wiring",
            bounds.max_gain_deviation * 100.0
        ));
    }
    if correction.offset_v.abs() > bounds.max_offset_v {
        return Err(format!(
            "the channel's offset is {:.6} V, more than {} V: it is not corrected; check the channel \
             and the wiring",
            correction.offset_v, bounds.max_offset_v
        ));
    }
    let residuals_v = points
        .iter()
        .map(|&(x, y)| y - correction.apply_model(x))
        .collect();
    Ok(Fit {
        correction,
        residuals_v,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn inverting_the_model_returns_the_nominal_value() {
        let c = Correction {
            gain: 1.002,
            offset_v: 0.003,
        };
        for x in [-9.5, -1.0, 0.0, 0.25, 4.0, 9.5] {
            assert!((c.invert(c.apply_model(x)) - x).abs() < 1e-12, "{x}");
        }
        assert_eq!(Correction::IDENTITY.invert(1.234), 1.234);
    }

    #[test]
    fn a_fit_recovers_a_known_gain_and_offset() {
        let truth = Correction {
            gain: 0.9991,
            offset_v: -0.0012,
        };
        let pts: Vec<_> = [-4.0, -2.0, 0.0, 2.0, 4.0]
            .iter()
            .map(|&x| (x, truth.apply_model(x)))
            .collect();
        let f = fit(&pts, &Bounds::default()).unwrap();
        assert!((f.correction.gain - truth.gain).abs() < 1e-12);
        assert!((f.correction.offset_v - truth.offset_v).abs() < 1e-12);
        assert!(f.residuals_v.iter().all(|r| r.abs() < 1e-12));
    }

    #[test]
    fn a_broken_channel_is_not_corrected() {
        let pts = [(-4.0, -3.6), (0.0, 0.0), (4.0, 3.6)];
        assert!(fit(&pts, &Bounds::default())
            .unwrap_err()
            .contains("not corrected"));
        let pts = [(-4.0, -3.9), (0.0, 0.1), (4.0, 4.1)];
        assert!(fit(&pts, &Bounds::default())
            .unwrap_err()
            .contains("offset"));
    }

    #[test]
    fn one_level_cannot_give_a_gain() {
        assert!(fit(&[(1.0, 1.0), (1.0, 1.001)], &Bounds::default()).is_err());
        assert!(fit(&[(1.0, f64::NAN), (2.0, 2.0)], &Bounds::default()).is_err());
        assert!(fit(&[], &Bounds::default()).is_err());
    }
}
