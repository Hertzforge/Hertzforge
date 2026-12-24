//! Front-end features shown to work at a bench, by module type and firmware.
//!
//! The module's own list of what it has says what it offers. It does not say that this
//! backend sets it right, which only a measurement does. A feature that is not here is
//! refused by name, so the table starts empty but for the emulator.

/// Something an input can be set to that a wrong setting would spoil silently.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Feature {
    /// The constant-current supply for an IEPE sensor, and the high-pass with it.
    Ccld,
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

    #[test]
    fn no_real_module_has_a_shown_feature() {
        assert!(SHOWN.iter().all(|s| s.type_number == EMULATED_TYPE));
        assert!(!is_shown("3160", "2.11.0.505", Feature::Ccld));
        assert!(!is_shown(EMULATED_TYPE, "other", Feature::Ccld));
        assert!(is_shown(EMULATED_TYPE, "emulated", Feature::Ccld));
    }
}
