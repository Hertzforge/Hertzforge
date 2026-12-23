//! `hertzforge-hal-lanxi` - the LAN-XI backend (Layer 3).
//!
//! So far it holds the [`emulator`]: a module that is not there, answering on this
//! machine as the vendor's published guide (BE 1872-15) says a module does. The
//! backend is written against it, and the tests of everything above the network run on
//! it. It shows that the two agree with the guide. It shows nothing about a module.

pub mod emulator;

pub use emulator::{Emulator, EmulatorParams, Fault};
