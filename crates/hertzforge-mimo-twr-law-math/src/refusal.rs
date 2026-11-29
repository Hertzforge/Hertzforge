//! Every refusal by name. A refusal is an input the law math will not work
//! on; it never returns a partial result.

use std::fmt;

/// Why the law math refused its inputs. [`Refusal::name`] is stable and is
/// what a caller records and a test matches.
#[derive(Clone, Debug, PartialEq)]
pub enum Refusal {
    /// A declared parameter outside its range.
    Parameter {
        /// The parameter's name.
        name: &'static str,
        /// The value given.
        value: f64,
        /// The inclusive range it must lie in.
        range: (f64, f64),
    },
    /// Control weights of the wrong count, negative, not finite, or all zero.
    Weights(String),
    /// A channel count of zero or a count that does not match.
    Channels {
        /// What was counted.
        what: &'static str,
        /// The count expected.
        expected: usize,
        /// The count given.
        got: usize,
    },
    /// A record length that is not a power of two of at least 4, or a record
    /// buffer whose length is not channels times the record length.
    RecordLength {
        /// What was measured.
        what: &'static str,
        /// The length given.
        len: usize,
    },
    /// A non-finite value in an input.
    NonFinite {
        /// The input that held it.
        what: &'static str,
    },
    /// A model whose grid, size or values cannot be used.
    Model(String),
    /// A band that is empty, negative or above the Nyquist frequency.
    Band {
        /// Low edge, Hz.
        lo_hz: f64,
        /// High edge, Hz.
        hi_hz: f64,
    },
    /// A rate that is not finite and positive.
    Rate(f64),
    /// A law that does not accept a setup with more drives than controls.
    WideSetup {
        /// The law's id.
        law: &'static str,
    },
    /// A pairing that does not give each drive one distinct control.
    Pairing(String),
    /// A segment length or segment set that does not fit the record.
    Segment(String),
}

impl Refusal {
    /// The refusal's stable name.
    pub fn name(&self) -> &'static str {
        match self {
            Refusal::Parameter { .. } => "parameter",
            Refusal::Weights(_) => "weights",
            Refusal::Channels { .. } => "channels",
            Refusal::RecordLength { .. } => "record_length",
            Refusal::NonFinite { .. } => "non_finite",
            Refusal::Model(_) => "model",
            Refusal::Band { .. } => "band",
            Refusal::Rate(_) => "rate",
            Refusal::WideSetup { .. } => "wide_setup",
            Refusal::Pairing(_) => "pairing",
            Refusal::Segment(_) => "segment",
        }
    }
}

impl fmt::Display for Refusal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Refusal::Parameter { name, value, range } => write!(
                f,
                "parameter {name} = {value} is outside {} to {}",
                range.0, range.1
            ),
            Refusal::Weights(why) => write!(f, "control weights: {why}"),
            Refusal::Channels {
                what,
                expected,
                got,
            } => write!(f, "{what}: expected {expected} channels, got {got}"),
            Refusal::RecordLength { what, len } => write!(
                f,
                "{what}: a length of {len} is not a power-of-two record of at least 4 samples \
                 on every channel"
            ),
            Refusal::NonFinite { what } => write!(f, "{what} holds a value that is not finite"),
            Refusal::Model(why) => write!(f, "model: {why}"),
            Refusal::Band { lo_hz, hi_hz } => write!(
                f,
                "band {lo_hz} to {hi_hz} Hz is empty, negative or above the Nyquist frequency"
            ),
            Refusal::Rate(fs) => write!(f, "rate {fs} Hz is not finite and positive"),
            Refusal::WideSetup { law } => write!(
                f,
                "{law} does not accept a setup with more drives than controls: two drives \
                 would share one control and work against each other"
            ),
            Refusal::Pairing(why) => write!(f, "pairing: {why}"),
            Refusal::Segment(why) => write!(f, "segments: {why}"),
        }
    }
}

impl std::error::Error for Refusal {}

/// Refuse a parameter outside `lo..=hi` (or not finite).
pub(crate) fn in_range(name: &'static str, value: f64, lo: f64, hi: f64) -> Result<(), Refusal> {
    if value.is_finite() && value >= lo && value <= hi {
        Ok(())
    } else {
        Err(Refusal::Parameter {
            name,
            value,
            range: (lo, hi),
        })
    }
}

/// Refuse a non-finite sample.
pub(crate) fn finite(what: &'static str, x: &[f64]) -> Result<(), Refusal> {
    if x.iter().all(|v| v.is_finite()) {
        Ok(())
    } else {
        Err(Refusal::NonFinite { what })
    }
}
