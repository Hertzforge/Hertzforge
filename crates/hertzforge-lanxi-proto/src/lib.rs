//! `hertzforge-lanxi-proto` - the LAN-XI wire protocol.
//!
//! What a LAN-XI module sends over its streaming socket, decoded and checked:
//! [`time`] is the protocol's time stamp, [`stream`] turns bytes into messages, and
//! [`scale`] turns a sample into volts. The crate opens no socket and starts no
//! thread; the backend owns both.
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
//! - Which input channel a signal id belongs to. The guide does not number them.
//! - Whether 24-bit samples are followed by padding. None is described (page 79), so a
//!   message with bytes left over is refused.

pub mod scale;
pub mod stream;
pub mod time;

pub use scale::{ScaleError, VoltScale};
pub use stream::{
    DataType, Decoder, Descriptor, Message, Quality, SignalBlock, SignalInfo, SignalQuality,
    StreamError,
};
pub use time::TimeStamp;
