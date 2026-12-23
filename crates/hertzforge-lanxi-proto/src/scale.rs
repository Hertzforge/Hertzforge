//! From a 24-bit sample to volts.
//!
//! The guide gives a scale factor and an offset, applied in that order (page 86), and
//! says samples are normalized so that 1.0 is full scale (page 97). It does not say
//! whether the factor in the stream expects the integer or the normalized sample. The
//! two differ by 2^23, so a wrong choice is not a small error: it is a loop that sees
//! nothing, or one that sees a constant overload.
//!
//! The range the channel was set to settles it. Full scale is the range times a fixed
//! headroom (page 97), so only one reading of the factor puts full scale there. A
//! factor that fits neither is refused.

use crate::stream::SignalInfo;
use std::fmt;

/// Counts at full scale: the samples are signed 24-bit (page 97).
pub const FULL_SCALE_COUNTS: f64 = 8_388_608.0;

/// Full scale over the nominal input range, in dB (page 97, "normally 1.5 dB").
pub const HEADROOM_DB: f64 = 1.5;

/// How far a factor's full scale may be from the one the range gives, as a fraction.
/// Room for a headroom that is not exactly 1.5 dB, and far less than the step from one
/// input range to another, so a factor for a different range is never accepted.
pub const FULL_SCALE_TOLERANCE: f64 = 0.02;

/// Why a stream's scaling was not accepted. `signal` is the stream's own id.
#[derive(Debug, Clone, PartialEq)]
pub enum ScaleError {
    /// The range asked for is not a positive number of volts.
    Range { range_volts: f64 },
    /// The stream never said what a sample is worth. The guide's default for a missing
    /// factor is 1.0, which would be taken for a measurement, so it is not used.
    NoScaleFactor,
    /// The stream is not in volts.
    NotVolts { unit: String },
    /// Neither reading of the factor puts full scale where the range does.
    FullScale {
        scale_factor: f64,
        expected_volts: f64,
    },
}

impl fmt::Display for ScaleError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ScaleError::Range { range_volts } => {
                write!(f, "an input range of {range_volts} V is not a range")
            }
            ScaleError::NoScaleFactor => {
                write!(f, "the module sent no scale factor for this signal")
            }
            ScaleError::NotVolts { unit } => write!(
                f,
                "the module sends this signal in {unit:?}; Hertzforge asks for volts"
            ),
            ScaleError::FullScale {
                scale_factor,
                expected_volts,
            } => write!(
                f,
                "the module's scale factor {scale_factor:e} does not put full scale at the \
                 {expected_volts:.4} V its input range gives, read either way"
            ),
        }
    }
}

impl std::error::Error for ScaleError {}

/// What one count of one signal is worth.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct VoltScale {
    volts_per_count: f64,
    offset_volts: f64,
}

impl VoltScale {
    /// The scaling of a signal whose channel was set to a range of `range_volts` peak
    /// with a sensitivity of 1 V/V.
    pub fn resolve(info: &SignalInfo, range_volts: f64) -> Result<Self, ScaleError> {
        if !(range_volts.is_finite() && range_volts > 0.0) {
            return Err(ScaleError::Range { range_volts });
        }
        let unit = info.unit.as_deref().unwrap_or("");
        if unit != "V" {
            return Err(ScaleError::NotVolts { unit: unit.into() });
        }
        let scale_factor = info.scale_factor.ok_or(ScaleError::NoScaleFactor)?;
        let expected_volts = range_volts * 10f64.powf(HEADROOM_DB / 20.0);
        let volts_per_count = [scale_factor / FULL_SCALE_COUNTS, scale_factor]
            .into_iter()
            .find(|per_count| {
                (per_count * FULL_SCALE_COUNTS / expected_volts - 1.0).abs() <= FULL_SCALE_TOLERANCE
            })
            .ok_or(ScaleError::FullScale {
                scale_factor,
                expected_volts,
            })?;
        Ok(VoltScale {
            volts_per_count,
            offset_volts: info.offset.unwrap_or(0.0),
        })
    }

    /// A sample in volts: scale first, then offset (page 86).
    pub fn volts(&self, count: i32) -> f64 {
        f64::from(count) * self.volts_per_count + self.offset_volts
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The 10 V range at 1 V/V (page 97): full scale 10 V x 10^(1.5/20).
    const TEN_VOLT_FULL_SCALE: f64 = 11.885022274370185;

    fn info(scale_factor: f64, offset: Option<f64>) -> SignalInfo {
        SignalInfo {
            scale_factor: Some(scale_factor),
            offset,
            unit: Some("V".into()),
            ..SignalInfo::default()
        }
    }

    #[test]
    fn a_sample_is_worth_its_share_of_the_range_and_headroom() {
        // Half of full scale, for a factor on the normalized sample and for the same
        // factor on the integer: one voltage, whichever the module sends.
        for factor in [TEN_VOLT_FULL_SCALE, TEN_VOLT_FULL_SCALE / 8_388_608.0] {
            let s = VoltScale::resolve(&info(factor, None), 10.0).unwrap();
            assert!((s.volts(4_194_304) - 5.942511137185093).abs() < 1e-12);
            assert!((s.volts(-8_388_608) + TEN_VOLT_FULL_SCALE).abs() < 1e-12);
            assert_eq!(s.volts(0), 0.0);
        }
    }

    #[test]
    fn the_offset_is_added_after_the_scale() {
        let s = VoltScale::resolve(&info(TEN_VOLT_FULL_SCALE, Some(0.25)), 10.0).unwrap();
        assert_eq!(s.volts(0), 0.25);
        assert!((s.volts(4_194_304) - 6.192511137185093).abs() < 1e-12);
    }

    #[test]
    fn a_factor_for_another_range_is_refused() {
        // The factor of the 1 V and 31.6 V ranges, a sign error, and the default 1.0.
        for factor in [
            TEN_VOLT_FULL_SCALE / 10.0,
            TEN_VOLT_FULL_SCALE * 3.16,
            -TEN_VOLT_FULL_SCALE,
            1.0,
            TEN_VOLT_FULL_SCALE * 1.03,
            TEN_VOLT_FULL_SCALE * 0.97,
        ] {
            let e = VoltScale::resolve(&info(factor, None), 10.0).unwrap_err();
            assert!(matches!(e, ScaleError::FullScale { .. }), "{factor}: {e}");
            assert!(e.to_string().contains("11.8850 V"), "{e}");
        }
    }

    #[test]
    fn a_stream_that_is_not_in_volts_or_has_no_factor_is_refused() {
        let mut i = info(TEN_VOLT_FULL_SCALE, None);
        i.unit = Some("m/s²".into());
        assert_eq!(
            VoltScale::resolve(&i, 10.0),
            Err(ScaleError::NotVolts {
                unit: "m/s²".into()
            })
        );
        i.unit = None;
        assert!(matches!(
            VoltScale::resolve(&i, 10.0),
            Err(ScaleError::NotVolts { .. })
        ));
        i.unit = Some("V".into());
        i.scale_factor = None;
        assert_eq!(VoltScale::resolve(&i, 10.0), Err(ScaleError::NoScaleFactor));
    }

    #[test]
    fn a_range_that_is_no_range_is_refused() {
        for range in [0.0, -10.0, f64::NAN, f64::INFINITY] {
            assert!(matches!(
                VoltScale::resolve(&info(TEN_VOLT_FULL_SCALE, None), range),
                Err(ScaleError::Range { .. })
            ));
        }
    }
}
