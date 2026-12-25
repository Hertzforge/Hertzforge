//! The streaming protocol: bytes from the module's socket in, checked messages out.
//!
//! A module sends an Interpretation message for each enabled channel, then SignalData
//! for as long as it records, and a DataQuality message when a signal's quality changes
//! (page 76). Everything is little-endian (page 78).
//!
//! A stream that does not read as the guide says stops the decoder for good. The
//! message boundaries come from the lengths inside the messages, so after one that
//! cannot be trusted there is no place to start again, and what followed would be read
//! as samples. The run ends instead.

use crate::time::TimeStamp;
use std::collections::BTreeMap;
use std::fmt;

/// Header fields counted by `HeaderLength` today (page 77). A later version may only
/// append to them, so a longer header is read and its extra bytes are skipped.
const HEADER_LEN: usize = 20;
/// The longest header accepted. Not from the guide: room to grow, and an end to how
/// far a damaged length can make the decoder wait.
const MAX_HEADER_LEN: usize = 1024;
/// The longest content accepted, in bytes. Not from the guide, which states no limit.
/// Twelve inputs with the most samples a count can say come to under 1.2 MB.
pub const MAX_CONTENT_LEN: usize = 4 * 1024 * 1024;
/// The magic and `HeaderLength`, which come before what `HeaderLength` counts.
const PREFIX_LEN: usize = 4;

/// The type of a signal's samples (page 87).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DataType {
    /// The type the module's analog inputs use (page 97).
    Int24,
    /// Any other code. Its samples are refused rather than read as something else.
    Other(i16),
}

/// One thing the module says about a signal (pages 85 and 86).
#[derive(Debug, Clone, PartialEq)]
pub enum Descriptor {
    DataType(DataType),
    ScaleFactor(f64),
    Offset(f64),
    /// The time between two samples.
    PeriodTime(TimeStamp),
    /// The unit after the scale factor and offset are applied.
    Unit(String),
    /// Values to a sample. 0 is a scalar.
    VectorLength(i16),
    ChannelType(i16),
    /// A descriptor type this crate does not know, skipped.
    Other(i16),
}

/// All the module has said about one signal so far. `None` is "not said".
#[derive(Debug, Clone, Default, PartialEq)]
pub struct SignalInfo {
    pub data_type: Option<DataType>,
    pub scale_factor: Option<f64>,
    pub offset: Option<f64>,
    pub period: Option<TimeStamp>,
    pub unit: Option<String>,
    pub vector_length: Option<i16>,
    pub channel_type: Option<i16>,
}

impl SignalInfo {
    fn apply(&mut self, d: &Descriptor) {
        match d {
            Descriptor::DataType(v) => self.data_type = Some(*v),
            Descriptor::ScaleFactor(v) => self.scale_factor = Some(*v),
            Descriptor::Offset(v) => self.offset = Some(*v),
            Descriptor::PeriodTime(v) => self.period = Some(*v),
            Descriptor::Unit(v) => self.unit = Some(v.clone()),
            Descriptor::VectorLength(v) => self.vector_length = Some(*v),
            Descriptor::ChannelType(v) => self.channel_type = Some(*v),
            Descriptor::Other(_) => {}
        }
    }
}

/// The quality flags of a signal (page 80). More than one may be set.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Quality(pub i16);

impl Quality {
    const CLIPPED: i16 = 2;
    const INVALID: i16 = 8;
    const OVERRUN: i16 = 16;

    /// No flag at all, a flag the guide does not name included.
    pub fn is_valid(self) -> bool {
        self.0 == 0
    }

    pub fn clipped(self) -> bool {
        self.0 & Self::CLIPPED != 0
    }

    /// A cable fault, a CCLD overload, a common-mode overload or an analog overload.
    pub fn invalid(self) -> bool {
        self.0 & Self::INVALID != 0
    }

    /// Samples were lost just before this point. The module reports every loss this
    /// way (page 76).
    pub fn overrun(self) -> bool {
        self.0 & Self::OVERRUN != 0
    }
}

/// The quality of one signal. Signal 0 is one the module could not name (page 76);
/// it is passed on, since a loss without a name is still a loss.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SignalQuality {
    pub signal: i16,
    pub quality: Quality,
}

/// Consecutive samples of one signal, as the integers the module sent.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SignalBlock {
    pub signal: i16,
    pub counts: Vec<i32>,
}

/// One message.
#[derive(Debug, Clone, PartialEq)]
pub enum Message {
    SignalData {
        time: TimeStamp,
        blocks: Vec<SignalBlock>,
    },
    DataQuality {
        time: TimeStamp,
        signals: Vec<SignalQuality>,
    },
    /// Already applied to [`Decoder::signal`]. Passed on because one that arrives
    /// during a run may change what a sample is worth. Signal 0 is every signal.
    Interpretation {
        time: TimeStamp,
        descriptors: Vec<(i16, Descriptor)>,
    },
    /// A message type this crate does not read, skipped whole. CAN data (type 11) is
    /// one of them.
    Other { message_type: i16 },
}

/// Why a stream was refused.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum StreamError {
    /// A message did not start with `BK`.
    Magic([u8; 2]),
    HeaderLength(usize),
    ContentLength(u32),
    /// A count that has to be positive was not.
    Count {
        what: &'static str,
        value: i16,
    },
    /// The content ended before `what`.
    Short {
        what: &'static str,
    },
    /// The content went on after everything its counts named.
    LeftOver {
        bytes: usize,
    },
    /// Samples for signal 0, which the guide reserves for "unknown".
    UnknownSignal,
    /// Samples of a signal whose type is missing or is not 24-bit.
    SampleType {
        signal: i16,
        data_type: Option<DataType>,
    },
    /// A signal with more than one value to a sample.
    Vector {
        signal: i16,
        length: i16,
    },
    /// A descriptor whose value cannot be what its type says.
    Descriptor {
        what: &'static str,
    },
}

impl fmt::Display for StreamError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "the LAN-XI stream is not readable: ")?;
        match self {
            StreamError::Magic(b) => {
                write!(f, "a message starts with {:02x} {:02x}, not BK", b[0], b[1])
            }
            StreamError::HeaderLength(n) => write!(f, "a header length of {n} bytes"),
            StreamError::ContentLength(n) => write!(
                f,
                "a message of {n} bytes, over the {MAX_CONTENT_LEN} byte limit"
            ),
            StreamError::Count { what, value } => write!(f, "a {what} of {value}"),
            StreamError::Short { what } => write!(f, "a message ends before its {what}"),
            StreamError::LeftOver { bytes } => {
                write!(f, "a message has {bytes} bytes more than its counts say")
            }
            StreamError::UnknownSignal => write!(f, "samples for no signal (id 0)"),
            StreamError::SampleType {
                signal,
                data_type: None,
            } => write!(
                f,
                "samples for signal {signal} before the module said what type they are"
            ),
            StreamError::SampleType {
                signal,
                data_type: Some(t),
            } => write!(f, "signal {signal} has samples of type {t:?}, not 24-bit"),
            StreamError::Vector { signal, length } => {
                write!(f, "signal {signal} has {length} values to a sample")
            }
            StreamError::Descriptor { what } => write!(f, "a signal's {what} is not one"),
        }
    }
}

impl std::error::Error for StreamError {}

/// The stream decoder. Give it bytes as they arrive with [`push`](Self::push), then
/// take messages with [`next_message`](Self::next_message) until there is none.
#[derive(Debug, Default)]
pub struct Decoder {
    buf: Vec<u8>,
    /// Bytes at the front of `buf` already read.
    taken: usize,
    signals: BTreeMap<i16, SignalInfo>,
    /// What was said about every signal (id 0), for signals not yet named.
    every_signal: SignalInfo,
    failed: Option<StreamError>,
}

impl Decoder {
    pub fn new() -> Self {
        Self::default()
    }

    /// Add bytes as they came from the socket, in pieces of any size.
    pub fn push(&mut self, bytes: &[u8]) {
        if self.failed.is_none() {
            self.buf.drain(..self.taken);
            self.taken = 0;
            self.buf.extend_from_slice(bytes);
        }
    }

    /// The next whole message, or `None` until more bytes come. After an error, every
    /// call gives that error.
    pub fn next_message(&mut self) -> Result<Option<Message>, StreamError> {
        if let Some(e) = &self.failed {
            return Err(e.clone());
        }
        self.read_message().inspect_err(|e| {
            self.failed = Some(e.clone());
            self.buf = Vec::new();
            self.taken = 0;
        })
    }

    /// What the module has said about a signal. A signal it never named has what was
    /// said about every signal.
    pub fn signal(&self, id: i16) -> &SignalInfo {
        self.signals.get(&id).unwrap_or(&self.every_signal)
    }

    /// The signals named so far, by id.
    pub fn signals(&self) -> impl Iterator<Item = (i16, &SignalInfo)> {
        self.signals.iter().map(|(id, info)| (*id, info))
    }

    fn read_message(&mut self) -> Result<Option<Message>, StreamError> {
        let b = &self.buf[self.taken..];
        // Each length is judged as soon as it is in, so a damaged one is reported
        // instead of waited for.
        let Some(magic) = b.first_chunk::<2>() else {
            return Ok(None);
        };
        if magic != b"BK" {
            return Err(StreamError::Magic(*magic));
        }
        let Some(prefix) = b.first_chunk::<PREFIX_LEN>() else {
            return Ok(None);
        };
        let header_len = usize::from(u16::from_le_bytes([prefix[2], prefix[3]]));
        if !(HEADER_LEN..=MAX_HEADER_LEN).contains(&header_len) {
            return Err(StreamError::HeaderLength(header_len));
        }
        let content_at = PREFIX_LEN + header_len + 4;
        let Some(head) = b.get(..content_at) else {
            return Ok(None);
        };
        let mut h = Fields(&head[PREFIX_LEN..]);
        let message_type = h.i16("message type")?;
        h.take::<6>("reserved fields")?;
        let time = TimeStamp::from_bytes(&h.take("time stamp")?);
        let content_len = u32::from_le_bytes(Fields(&head[content_at - 4..]).take("length")?);
        if content_len as usize > MAX_CONTENT_LEN {
            return Err(StreamError::ContentLength(content_len));
        }
        let end = content_at + content_len as usize;
        let Some(content) = b.get(content_at..end) else {
            return Ok(None);
        };
        let mut c = Fields(content);
        let message = match message_type {
            1 => Message::SignalData {
                time,
                blocks: self.signal_data(&mut c)?,
            },
            2 => Message::DataQuality {
                time,
                signals: data_quality(&mut c)?,
            },
            8 => Message::Interpretation {
                time,
                descriptors: interpretation(&mut c)?,
            },
            message_type => {
                self.taken += end;
                return Ok(Some(Message::Other { message_type }));
            }
        };
        if !c.0.is_empty() {
            return Err(StreamError::LeftOver { bytes: c.0.len() });
        }
        self.taken += end;
        if let Message::Interpretation { descriptors, .. } = &message {
            for (id, d) in descriptors {
                self.describe(*id, d);
            }
        }
        Ok(Some(message))
    }

    fn describe(&mut self, id: i16, d: &Descriptor) {
        if id == 0 {
            self.every_signal.apply(d);
            self.signals.values_mut().for_each(|s| s.apply(d));
        } else {
            self.signals
                .entry(id)
                .or_insert_with(|| self.every_signal.clone())
                .apply(d);
        }
    }

    /// Page 79.
    fn signal_data(&self, c: &mut Fields) -> Result<Vec<SignalBlock>, StreamError> {
        let signals = c.count("number of signals")?;
        c.i16("reserved field")?;
        let mut blocks = Vec::new();
        for _ in 0..signals {
            let signal = c.i16("signal id")?;
            let values = c.count("number of values")?;
            if signal == 0 {
                return Err(StreamError::UnknownSignal);
            }
            let info = self.signal(signal);
            if info.data_type != Some(DataType::Int24) {
                return Err(StreamError::SampleType {
                    signal,
                    data_type: info.data_type,
                });
            }
            let length = info.vector_length.unwrap_or(0);
            if !(0..=1).contains(&length) {
                return Err(StreamError::Vector { signal, length });
            }
            let counts = c
                .bytes(values * 3, "samples")?
                .as_chunks::<3>()
                .0
                .iter()
                // Into the top three bytes, then down: the sign comes along.
                .map(|s| i32::from_le_bytes([0, s[0], s[1], s[2]]) >> 8)
                .collect();
            blocks.push(SignalBlock { signal, counts });
        }
        Ok(blocks)
    }
}

/// Pages 79 and 80. Unlike SignalData, no reserved field follows the count.
fn data_quality(c: &mut Fields) -> Result<Vec<SignalQuality>, StreamError> {
    let signals = c.count("number of signals")?;
    let mut out = Vec::new();
    for _ in 0..signals {
        let signal = c.i16("signal id")?;
        let quality = Quality(c.i16("validity flags")?);
        c.i16("reserved field")?;
        out.push(SignalQuality { signal, quality });
    }
    Ok(out)
}

/// Pages 85 and 86. The message has no count: descriptors run to its end.
fn interpretation(c: &mut Fields) -> Result<Vec<(i16, Descriptor)>, StreamError> {
    let mut out = Vec::new();
    while !c.0.is_empty() {
        let signal = c.i16("signal id")?;
        let kind = c.i16("descriptor type")?;
        c.i16("reserved field")?;
        let len = c.i16("value length")?;
        let len = usize::try_from(len).map_err(|_| StreamError::Count {
            what: "value length",
            value: len,
        })?;
        // The length leaves out the padding that fills the last 32-bit word.
        let mut v = Fields(&c.bytes(len.next_multiple_of(4), "descriptor value")?[..len]);
        let d = match kind {
            1 => Descriptor::DataType(match v.i16("data type")? {
                3 => DataType::Int24,
                other => DataType::Other(other),
            }),
            2 => Descriptor::ScaleFactor(v.finite("scale factor")?),
            3 => Descriptor::Offset(v.finite("offset")?),
            4 => Descriptor::PeriodTime(TimeStamp::from_bytes(&v.take("period")?)),
            5 => Descriptor::Unit(v.string("unit")?),
            6 => Descriptor::VectorLength(v.i16("vector length")?),
            7 => Descriptor::ChannelType(v.i16("channel type")?),
            other => {
                v.0 = &[];
                Descriptor::Other(other)
            }
        };
        if !v.0.is_empty() {
            return Err(StreamError::LeftOver { bytes: v.0.len() });
        }
        out.push((signal, d));
    }
    Ok(out)
}

/// The unread part of a message. Every read is bounds-checked and names what it wanted.
struct Fields<'a>(&'a [u8]);

impl<'a> Fields<'a> {
    fn bytes(&mut self, n: usize, what: &'static str) -> Result<&'a [u8], StreamError> {
        let (head, rest) = self
            .0
            .split_at_checked(n)
            .ok_or(StreamError::Short { what })?;
        self.0 = rest;
        Ok(head)
    }

    fn take<const N: usize>(&mut self, what: &'static str) -> Result<[u8; N], StreamError> {
        let (head, rest) = self
            .0
            .split_first_chunk::<N>()
            .ok_or(StreamError::Short { what })?;
        self.0 = rest;
        Ok(*head)
    }

    fn i16(&mut self, what: &'static str) -> Result<i16, StreamError> {
        self.take(what).map(i16::from_le_bytes)
    }

    /// A count, which the guide says is never zero and never negative (pages 76 and 79).
    fn count(&mut self, what: &'static str) -> Result<usize, StreamError> {
        let value = self.i16(what)?;
        usize::try_from(value)
            .ok()
            .filter(|n| *n > 0)
            .ok_or(StreamError::Count { what, value })
    }

    fn finite(&mut self, what: &'static str) -> Result<f64, StreamError> {
        let v = f64::from_le_bytes(self.take(what)?);
        v.is_finite()
            .then_some(v)
            .ok_or(StreamError::Descriptor { what })
    }

    /// A byte count, then that many bytes of UTF-8 (page 77).
    fn string(&mut self, what: &'static str) -> Result<String, StreamError> {
        let len = usize::try_from(self.i16(what)?).map_err(|_| StreamError::Descriptor { what })?;
        String::from_utf8(self.bytes(len, what)?.to_vec())
            .map_err(|_| StreamError::Descriptor { what })
    }
}
