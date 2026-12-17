//! `hertzforge-hal-dt9837` - the DT9837A backend (Layer 3).
//!
//! A `HostClosesLoop` backend for the DT9837A USB module: four simultaneous
//! 24-bit inputs with IEPE and AC/DC coupling per channel, one 24-bit output, and
//! the output read back inside the input stream. The module measures and
//! generates; Hertzforge runs the control math.
//!
//! Drivers: `uldaq` on macOS and Linux, loaded at run time ([`uldaq`]),
//! DT-Open Layers on Windows, loaded at run time ([`openlayers`]), and an
//! emulator written from the module's manual ([`emulator`]). The output path's
//! safety lives in the output ring and its service thread (`ring.rs`): drive the
//! host stops writing is never replayed, and an underrun or a silent writer
//! stops the output at 0 V.

pub mod backend;
pub mod clock;
pub mod config;
#[cfg(test)]
mod conformance;
pub(crate) mod driver;
pub mod emulator;
pub mod enumerate;
pub mod error;
pub(crate) mod offset;
pub mod openlayers;
pub mod ring;
pub mod uldaq;

pub use backend::{DeviceIdentity, Dt9837Backend};
pub use config::{plan_from_table, DtConfig, DtInput, DtInterface, DtOutput};
pub use driver::{Coupling, InputRange, InputSetup, PRODUCT};
pub use emulator::{Emulator, EmulatorParams, EmulatorProbe};
pub use enumerate::enumerate;
pub use error::DtError;

/// The rate a station is built at before a module configures it, Hz.
pub const DT_BUILD_RATE_HZ: f64 = 51_200.0;

/// Which driver a backend or a scan uses.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DriverChoice {
    /// The host's native driver: `uldaq` on macOS and Linux, DT-Open Layers
    /// (the DataAcq SDK's `oldaapi64.dll` and `olmem64.dll`) on Windows. Where
    /// the library is not installed this answers `DriverNotAvailable`.
    Native,
    /// The emulator: a model of the module written from its manual's numbers.
    /// Every device it shows is marked simulated.
    Emulator,
}
