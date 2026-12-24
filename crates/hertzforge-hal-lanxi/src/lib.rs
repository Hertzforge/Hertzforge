//! `hertzforge-hal-lanxi` - the LAN-XI backend (Layer 3), for the inputs of one
//! module, or of several kept in step.
//!
//! Written from the vendor's published guide (BE 1872-15) and run only against the
//! [`emulator`], a module that is not there. **No module has been tried.** What the
//! tests show is that the backend and the emulator agree with the guide.
//!
//! - [`backend`]: the [`hertzforge_hal::Backend`]. It has no outputs, and it claims no
//!   shared clock and no abort latency.
//! - [`set`]: several modules sampling as one, by PTP.
//! - [`plan`]: which channel-table row is on which input, and how it is set.
//! - [`shown`]: which front-end features have been shown to work, on which module. On a
//!   real one, none.
//! - [`look`]: what answers at an address, for the station's list.
//! - [`loopback`]: a test of the generator with an output wired to an input. No run uses it.
//! - `link`: the thread that owns the sockets.
//! - `ring`: where that thread leaves the samples for the loop.
//!
//! `hertzforge-station` builds it, and nothing else may (deny.toml).

pub mod backend;
pub mod emulator;
mod link;
pub mod look;
pub mod loopback;
pub mod plan;
mod ring;
pub mod set;
pub mod shown;

pub use backend::{device_id, LanXiBackend, Limits};
pub use emulator::{Dry, Emulator, EmulatorParams, Fault, GeneratorParams, Wire};
pub use hertzforge_lanxi_proto::{PtpSwitch, PTP_DOMAIN_MAX};
pub use look::{look, parse_address, LanXiModule, LOOK_TIMEOUTS};
pub use plan::{plan_from_table, LanXiInput};
pub use set::{Sync, PTP_DOMAIN};
