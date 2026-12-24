//! `hertzforge-lanxi-proto` - the LAN-XI wire protocol.
//!
//! What a LAN-XI module sends over its streaming socket, decoded and checked:
//! [`time`] is the protocol's time stamp, [`stream`] turns bytes into messages, and
//! [`scale`] turns a sample into volts. [`rest`] is the module's commands for recording
//! its inputs, and [`http`] carries them. A command blocks until its answer or its
//! timeout, so none is called on the loop's thread. The crate starts no thread and
//! does not open the streaming socket; the backend owns both. Nothing here drives an
//! output.
//!
//! Written from the vendor's published LAN-XI Open API User Guide, BE 1872-15 (March
//! 2021), and from nothing else: the vendor's example code states no license and was
//! not read. "Page" in this crate's comments is that guide's printed page number.
//!
//! It is drive path (`docs/drive-path.md`): in closed loop, what the loop and the
//! limits see is what this crate says a sample is worth.
//!
//! # What the guide leaves open
//!
//! Each of these is refused or reported, never guessed, until it is read off a module:
//!
//! - Whether the stream's scale factor applies to the 24-bit integer or to the sample
//!   normalized to full scale (pages 86 and 97). [`scale::VoltScale::resolve`] decides
//!   from the input range that was asked for, and refuses a factor that fits neither.
//! - Whether a message's time stamp is the time of its first sample (page 77).
//! - Which input channel a signal id belongs to. The guide does not number them, so
//!   each input gets a socket of its own, and the guide does give their order
//!   (page 48).
//! - Whether 24-bit samples are followed by padding. None is described (page 79), so a
//!   message with bytes left over is refused.
//! - Which members of an input setup may be left out (pages 26 to 30). None is:
//!   [`rest::input_setup`] fills in the module's own default setup.
//! - What `inputStatus` says on a module that is not synchronized to others.
//! - How long a set of modules takes to lock, settle and synchronize (page 51). The
//!   caller sets how long it waits.
//! - The state after the inputs of a set are set. Page 32 says `RecorderStreaming` for
//!   the command, and the two commands that follow it in a set are for
//!   `RecorderConfiguring` (page 55), so that is what a set is taken to be in.

pub mod generator;
pub mod http;
pub mod rest;
pub mod scale;
pub mod stream;
pub mod time;

pub use http::{Client, HttpError, Refusal, Timeouts};
pub use rest::{
    input_setup, Done, InputChannel, ModuleInfo, ModuleState, PtpMode, PtpSwitch, Recorder,
    SetupError, Status, PTP_DOMAIN_MAX,
};
pub use scale::{ScaleError, VoltScale};
pub use stream::{
    DataType, Decoder, Descriptor, Message, Quality, SignalBlock, SignalInfo, SignalQuality,
    StreamError,
};
pub use time::TimeStamp;
