//! Accelerometer calibration by comparison: a test sensor mounted back to back
//! with a reference accelerometer on one shaker, both read at once, so the
//! test sensor's sensitivity is the reference's times the ratio of the two
//! channels' voltages (the comparison method of ISO 16063-21).
//!
//! - [`reference`]: the accelerometer in the reference seat, any gauge, with
//!   the class of its calibration, its sensitivity across frequency and the
//!   uncertainty of that sensitivity;
//! - [`spec`]: a sensor model's published specification, as data;
//! - [`math`]: the voltage ratio to a sensitivity and a phase, the channel
//!   swap that cancels the two channels' mismatch, the deviation across
//!   frequency, and linearity;
//! - [`budget`]: a point's uncertainty budget and its result under the decision
//!   rule the station records use;
//! - [`record`]: the sensor calibration record
//!   (`schema/sensor-calibration.schema.json`);
//! - [`procedure`]: the plan of steps and the session that walks it, over a
//!   station that holds a level on the reference and reads both sensors,
//!   through to the record.
//! - [`library`]: the station's sensor library, one entry per serial with the
//!   sensitivity in use, the record it came from and every value before it
//!   (`schema/sensor-library.schema.json`).
//!
//! Sensitivities are in mV/g throughout, with g the standard acceleration of
//! gravity, [`STANDARD_GRAVITY`] m/s², for any conversion to or from SI.
//! Uncertainties and tolerances of a sensitivity are in percent of it.
//!
//! The class of the reference sets what the result is called and nothing else:
//! a comparison against a reference standard is a calibration, and one against
//! any other gauge is a check. A record states that it is traceable through the
//! reference it names. It is not an accredited certificate unless the
//! laboratory that issues it is accredited for the work.

pub mod budget;
pub mod library;
pub mod math;
pub mod procedure;
pub mod record;
pub mod reference;
pub mod spec;

pub use budget::{BudgetInputs, ChannelMatch, Judged};
pub use math::{Phasor, Ratio, Swap};
pub use record::{Arrangement, Kind, SensorRecord};
pub use reference::{ReferenceClass, ReferenceGauge, StatedUncertainty};
pub use spec::SensorSpec;

/// The standard acceleration of gravity, m/s², by which 1 g is defined.
pub const STANDARD_GRAVITY: f64 = 9.806_65;

/// A sensitivity in mV/(m/s²) as mV/g.
pub fn mv_per_g_from_si(mv_per_ms2: f64) -> f64 {
    mv_per_ms2 * STANDARD_GRAVITY
}

/// A sensitivity in mV/g as mV/(m/s²).
pub fn mv_per_g_to_si(mv_per_g: f64) -> f64 {
    mv_per_g / STANDARD_GRAVITY
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sensitivity_converts_through_standard_gravity() {
        // 10.197 mV/(m/s²) is the usual SI statement of a 100 mV/g sensor.
        assert!((mv_per_g_from_si(10.197_16) - 100.0).abs() < 1e-4);
        assert!((mv_per_g_to_si(mv_per_g_from_si(1.234)) - 1.234).abs() < 1e-15);
    }
}
