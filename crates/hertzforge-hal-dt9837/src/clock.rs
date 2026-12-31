//! Whether the input and output clocks are one clock.
//!
//! The DT9837A's manual says the internal clock is shared between input and
//! output. Under `uldaq` the two scans are still programmed and started by
//! separate calls, each setting its own PLL, so "same oscillator" is not "same
//! clock, sample-aligned": that needs a loopback capture on the bench for the
//! exact product, firmware, driver binding and start method. A real module with
//! no entry in [`PROVEN_SHARED_CLOCK`] is [`ClockDomain::Unknown`] and the
//! closed-loop modes refuse to arm on it.
//!
//! The emulator is `Shared` by construction: its two scans run off one
//! simulated counter. Its devices are marked emulated by the driver that made
//! them, never by a name a real device could carry.

use hertzforge_hal::ClockDomain;

/// The driver binding a module is reached through.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DriverBinding {
    /// `uldaq` on macOS and Linux.
    Uldaq,
    /// DT-Open Layers on Windows.
    OpenLayers,
}

impl DriverBinding {
    pub fn name(self) -> &'static str {
        match self {
            DriverBinding::Uldaq => "uldaq",
            DriverBinding::OpenLayers => "open-layers",
        }
    }
}

/// How this backend starts the two scans under `uldaq`: two separate software
/// starts, the input first (at arm, so the IEPE current never breaks), then
/// the output, which keeps running between runs.
pub const START_SEPARATE_INPUT_FIRST: &str =
    "separate software starts, input then output, the output kept running";

/// How the DT-Open Layers binding starts a drive: the input scan runs alone
/// from arm (for the IEPE settle); at start it is stopped and restarted with
/// the output from one simultaneous-start list.
pub const START_SIMULTANEOUS_LIST: &str =
    "simultaneous-start list, input restarted with the output";

/// One bench-proven configuration.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProvenClockConfig {
    pub product: &'static str,
    pub firmware: &'static str,
    pub binding: DriverBinding,
    pub start_method: &'static str,
    /// The capture that proved it.
    pub evidence: &'static str,
}

/// Configurations proven on the bench to share one clock. A row goes here only
/// with the loopback capture that proves it, and a capture that shows the same
/// measurement can see two clocks apart.
pub const PROVEN_SHARED_CLOCK: &[ProvenClockConfig] = &[
    ProvenClockConfig {
        product: "DT9837A",
        firmware: "0.01",
        binding: DriverBinding::Uldaq,
        start_method: START_SEPARATE_INPUT_FIRST,
        // `examples/dt9837_loopback.rs clock`, output cabled to input 0, 51.2 kHz on macOS.
        evidence: "bench capture 2026-12-28: 1 kHz tone +0.00000 ppm over 300 s, 0.0013 us end \
                   to end; negative control (tone played 1 ppm off) +1.00000 ppm",
    },
    // The SDK gives its driver's version where the other library gives the module's firmware.
    ProvenClockConfig {
        product: "DT9837A",
        firmware: "V7.0.0.9",
        binding: DriverBinding::OpenLayers,
        start_method: START_SIMULTANEOUS_LIST,
        // The output read back by the module's own A/D (channel 7), 51.2 kHz on Windows 11.
        evidence: "bench capture 2026-12-30: 1 kHz tone -0.0002 ppm over 300 s, 0.07 us end to \
                   end; negative control (tone played 1 ppm off) +0.996 ppm",
    },
];

/// What a module is, for the lookup.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClockKey {
    pub product: String,
    pub firmware: String,
    pub binding: DriverBinding,
    pub start_method: String,
}

impl ClockKey {
    fn matches(&self, e: &ProvenClockConfig) -> bool {
        self.product == e.product
            && self.firmware == e.firmware
            && self.binding == e.binding
            && self.start_method == e.start_method
    }

    fn describe(&self) -> String {
        format!(
            "product={:?} firmware={:?} binding={} start={:?}",
            self.product,
            self.firmware,
            self.binding.name(),
            self.start_method
        )
    }
}

/// The clock domain for a module, with the reason.
pub fn resolve_clock(emulated: bool, key: &ClockKey) -> (ClockDomain, String) {
    resolve_clock_in(PROVEN_SHARED_CLOCK, emulated, key)
}

/// As [`resolve_clock`] against a stated table, so the rule is testable with a
/// non-empty one.
pub fn resolve_clock_in(
    proven: &[ProvenClockConfig],
    emulated: bool,
    key: &ClockKey,
) -> (ClockDomain, String) {
    if emulated {
        return (
            ClockDomain::Shared,
            format!(
                "emulated module ({}): both scans run off one simulated counter, and no \
                 hardware can be attached",
                key.describe()
            ),
        );
    }
    match proven.iter().find(|e| key.matches(e)) {
        Some(e) => (
            ClockDomain::Shared,
            format!("real module, proven configuration: {}", e.evidence),
        ),
        None => (
            ClockDomain::Unknown,
            format!(
                "real module with no bench evidence for this configuration ({}). Shared needs a \
                 loopback capture for this exact product, firmware, driver binding and start \
                 method; until then closed-loop modes refuse to arm",
                key.describe()
            ),
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn key() -> ClockKey {
        ClockKey {
            product: "DT9837A".into(),
            firmware: "1.0".into(),
            binding: DriverBinding::Uldaq,
            start_method: START_SEPARATE_INPUT_FIRST.into(),
        }
    }

    #[test]
    fn a_real_module_is_shared_only_as_it_was_measured() {
        let measured = ClockKey {
            firmware: "0.01".into(),
            ..key()
        };
        let (d, why) = resolve_clock(false, &measured);
        assert_eq!(d, ClockDomain::Shared);
        assert!(why.contains("bench capture"), "{why}");
        for other in [
            key(),
            ClockKey {
                product: "DT9837B".into(),
                ..measured.clone()
            },
            ClockKey {
                binding: DriverBinding::OpenLayers,
                ..measured.clone()
            },
            ClockKey {
                start_method: START_SIMULTANEOUS_LIST.into(),
                ..measured.clone()
            },
        ] {
            let (d, why) = resolve_clock(false, &other);
            assert_eq!(d, ClockDomain::Unknown, "{other:?}");
            assert!(why.contains("no bench evidence"), "{why}");
        }
    }

    #[test]
    fn only_an_exact_match_is_shared() {
        let row = ProvenClockConfig {
            product: "DT9837A",
            firmware: "1.0",
            binding: DriverBinding::Uldaq,
            start_method: START_SEPARATE_INPUT_FIRST,
            evidence: "test row",
        };
        let table = [row];
        assert_eq!(
            resolve_clock_in(&table, false, &key()).0,
            ClockDomain::Shared
        );
        let mut k = key();
        k.firmware = "1.1".into();
        assert_eq!(resolve_clock_in(&table, false, &k).0, ClockDomain::Unknown);
        let mut k = key();
        k.binding = DriverBinding::OpenLayers;
        assert_eq!(resolve_clock_in(&table, false, &k).0, ClockDomain::Unknown);
        let mut k = key();
        k.start_method = "one trigger".into();
        assert_eq!(resolve_clock_in(&table, false, &k).0, ClockDomain::Unknown);
    }

    #[test]
    fn the_emulator_is_shared_by_construction() {
        assert_eq!(resolve_clock(true, &key()).0, ClockDomain::Shared);
    }
}
