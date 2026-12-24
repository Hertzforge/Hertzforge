//! What has been shown at a bench, by module type and firmware: front-end features, and
//! the output.
//!
//! The module's own list of what it has says what it offers. It does not say that this
//! backend sets it right, which only a measurement does. A feature that is not here is
//! refused by name, so the table starts empty but for the emulator.

use std::time::Duration;

/// Something an input can be set to that a wrong setting would spoil silently.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Feature {
    /// The constant-current supply for an IEPE sensor, and the high-pass with it.
    Ccld,
}

/// An output measured on a module, which is what lets a run drive it. `lanxi-loopback`
/// measures these ([`crate::loopback`]), with a meter for what it cannot see.
///
/// A row says three things that have no figure here. The output plays in step with the
/// inputs, by the same count at every start. A positive sample is a positive voltage. And
/// the output goes to zero **by itself** when the network or this computer is lost; a
/// module that goes on playing gets no row, because nothing here could stop it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ShownOutput {
    pub type_number: &'static str,
    pub firmware: &'static str,
    /// How many of its outputs were measured, the first ones, and all of them playing at
    /// once: they start on the same sample.
    pub outputs: u32,
    /// The gain it was measured at. It is the only one used, and never changed in a run.
    pub gain: f64,
    /// Volts at that gain and digital full scale.
    pub full_scale_v: f64,
    /// The longest from sending the start command to the first sample out.
    pub start_within: Duration,
    /// The same with others kept in step by PTP, from the command that starts them all.
    /// `None` when that has not been measured, or their outputs did not start on the same
    /// sample. Such a module drives by itself only.
    pub start_together_within: Option<Duration>,
    /// The longest from sending the stop command to zero.
    pub stop_within: Duration,
    /// The longest it plays on after the last sample it was sent, with the link lost.
    pub lost_within: Duration,
    /// Where the measurement is.
    pub evidence: &'static str,
}

/// The emulator as one that was measured by itself, and at its first output only.
const EMULATED_ALONE: ShownOutput = ShownOutput {
    firmware: "emulated, alone",
    outputs: 1,
    start_together_within: None,
    ..EMULATED
};

/// Empty but for the emulator: no module has been measured. Add a row only with its
/// measurement in the same change.
const OUTPUTS: &[ShownOutput] = &[EMULATED, EMULATED_ALONE];

const EMULATED: ShownOutput = ShownOutput {
    type_number: EMULATED_TYPE,
    firmware: "emulated",
    outputs: 4,
    gain: 0.5,
    full_scale_v: 5.0,
    start_within: Duration::from_millis(500),
    start_together_within: Some(Duration::from_millis(500)),
    stop_within: Duration::from_millis(250),
    lost_within: Duration::ZERO,
    evidence: "the emulator's own settings",
};

pub fn shown_output(type_number: &str, firmware: &str) -> Option<&'static ShownOutput> {
    OUTPUTS
        .iter()
        .find(|s| (s.type_number, s.firmware) == (type_number, firmware))
}

/// The type number the emulator gives itself, which no module has.
pub const EMULATED_TYPE: &str = "EMULATED";

struct Shown {
    type_number: &'static str,
    firmware: &'static str,
    feature: Feature,
}

/// An entry names the exact type and firmware it was measured on. Add one only with the
/// measurement in the same change.
const SHOWN: &[Shown] = &[Shown {
    type_number: EMULATED_TYPE,
    firmware: "emulated",
    feature: Feature::Ccld,
}];

pub fn is_shown(type_number: &str, firmware: &str, feature: Feature) -> bool {
    SHOWN
        .iter()
        .any(|s| (s.type_number, s.firmware, s.feature) == (type_number, firmware, feature))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::GeneratorParams;

    #[test]
    fn no_real_module_has_a_shown_output() {
        assert!(OUTPUTS.iter().all(|s| s.type_number == EMULATED_TYPE));
        for kind in ["3160", "3161", ""] {
            assert_eq!(shown_output(kind, "2.11.0.505"), None);
            assert_eq!(shown_output(kind, "emulated"), None);
        }
        assert_eq!(shown_output(EMULATED_TYPE, "2.11.0.505"), None);
    }

    #[test]
    fn the_emulators_output_is_what_the_emulator_does() {
        let (s, g) = (&OUTPUTS[0], GeneratorParams::default());
        assert_eq!(s.full_scale_v, g.full_scale_v * s.gain);
    }

    #[test]
    fn no_real_module_has_a_shown_feature() {
        assert!(SHOWN.iter().all(|s| s.type_number == EMULATED_TYPE));
        assert!(!is_shown("3160", "2.11.0.505", Feature::Ccld));
        assert!(!is_shown(EMULATED_TYPE, "other", Feature::Ccld));
        assert!(is_shown(EMULATED_TYPE, "emulated", Feature::Ccld));
    }
}
