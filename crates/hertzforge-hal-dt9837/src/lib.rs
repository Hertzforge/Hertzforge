//! `hertzforge-hal-dt9837` - the DT9837A backend (Layer 3).
//!
//! A `HostClosesLoop` backend for the DT9837A USB module: four simultaneous
//! 24-bit inputs with IEPE and AC/DC coupling per channel, one 24-bit output, and
//! the output read back inside the input stream. The module measures and
//! generates; Hertzforge runs the control math.
//!
//! Work in progress: this commit fixes the public surface; the bodies follow.

#![allow(dead_code)]

pub mod backend;
pub mod config;
pub(crate) mod driver;
pub mod enumerate;
pub mod error;

pub use backend::{DeviceIdentity, Dt9837Backend};
pub use config::{plan_from_table, DtConfig, DtInput, DtInterface, DtOutput};
pub use driver::{Coupling, InputRange, PRODUCT};
pub use enumerate::enumerate;
pub use error::DtError;

/// The rate a station is built at before a module configures it, Hz.
pub const DT_BUILD_RATE_HZ: f64 = 51_200.0;

/// Which driver a backend or a scan uses.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DriverChoice {
    /// The host's native driver: `uldaq` on macOS and Linux. On Windows the native
    /// driver is DT-Open Layers, whose binding is not built yet, and this choice
    /// answers `DriverNotAvailable`.
    Native,
    /// The emulator: a model of the module written from its manual's numbers.
    /// Every device it shows is marked simulated.
    Emulator,
}
