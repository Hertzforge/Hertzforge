//! A stored reference set: one record per column at one rate, in engineering
//! units, kept by the control service under its SHA-256.
//!
//! A set is made on the analysis side and imported once. Each column is then
//! assigned by the user to a control, a monitor or nothing (see
//! [`crate::engine::ReferenceSelection`]). The checks here are the typed ones
//! the service makes when it stores a set: its identity, its rate, its
//! length, finite samples and ends at rest.

use crate::limits::MAX_RECORD_LEN;
use serde::{Deserialize, Serialize};
use std::fmt;

/// The largest end sample, as a fraction of the column's largest magnitude,
/// that still counts as at rest.
pub const REST_END_FRACTION: f64 = 1e-3;

/// One column of a set.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ReferenceColumn {
    /// The column's name, unique in the set, not empty.
    pub name: String,
    /// Its engineering unit, not empty.
    pub units: String,
    /// Its samples, `frames` of them, EU.
    pub samples: Vec<f64>,
}

/// A stored reference set.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ReferenceSet {
    /// The set's SHA-256 over its stored bytes: 64 lowercase hex digits.
    pub sha256: String,
    /// The set's one rate, Hz: always stated.
    pub fs_hz: f64,
    /// Frames in every column, 2 to [`MAX_RECORD_LEN`].
    pub frames: usize,
    pub columns: Vec<ReferenceColumn>,
}

/// The rule a [`ReferenceSet`] broke.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ReferenceRule {
    /// The SHA-256 is not 64 lowercase hex digits.
    Sha256Invalid,
    /// The rate is not a number above 0.
    RateInvalid,
    /// The set has fewer than 2 frames or more than [`MAX_RECORD_LEN`].
    LengthInvalid,
    /// The set has no column, a column without a name or unit, or a name
    /// twice.
    ColumnsInvalid,
    /// A column is not `frames` samples.
    WrongLength,
    /// A sample is not finite.
    NonFinite,
    /// A column does not start and end at rest.
    EndsNotAtRest,
}

impl ReferenceRule {
    /// The stable name.
    pub fn as_str(self) -> &'static str {
        match self {
            ReferenceRule::Sha256Invalid => "sha256_invalid",
            ReferenceRule::RateInvalid => "rate_invalid",
            ReferenceRule::LengthInvalid => "length_invalid",
            ReferenceRule::ColumnsInvalid => "columns_invalid",
            ReferenceRule::WrongLength => "wrong_length",
            ReferenceRule::NonFinite => "non_finite",
            ReferenceRule::EndsNotAtRest => "ends_not_at_rest",
        }
    }
}

/// Why a [`ReferenceSet`] was refused; `column` names the column when one is
/// at fault.
#[derive(Debug, Clone, PartialEq)]
pub struct ReferenceError {
    pub rule: ReferenceRule,
    pub column: Option<String>,
    pub message: String,
}

impl fmt::Display for ReferenceError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.rule.as_str(), self.message)
    }
}

impl std::error::Error for ReferenceError {}

fn ref_err(
    rule: ReferenceRule,
    column: Option<&str>,
    message: impl Into<String>,
) -> ReferenceError {
    ReferenceError {
        rule,
        column: column.map(str::to_string),
        message: message.into(),
    }
}

impl ReferenceSet {
    /// The column named `name`.
    pub fn column(&self, name: &str) -> Option<&ReferenceColumn> {
        self.columns.iter().find(|c| c.name == name)
    }

    /// Check the set; the first rule broken is named. The ends are checked on
    /// the samples: the first and last within [`REST_END_FRACTION`] of the
    /// column's largest magnitude (an all-zero column is at rest).
    pub fn validate(&self) -> Result<(), ReferenceError> {
        if self.sha256.len() != 64
            || !self
                .sha256
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        {
            return Err(ref_err(
                ReferenceRule::Sha256Invalid,
                None,
                "the set's SHA-256 is not 64 lowercase hex digits",
            ));
        }
        if !(self.fs_hz.is_finite() && self.fs_hz > 0.0) {
            return Err(ref_err(
                ReferenceRule::RateInvalid,
                None,
                "the set's rate is not a number above 0",
            ));
        }
        if self.frames < 2 || self.frames > MAX_RECORD_LEN {
            return Err(ref_err(
                ReferenceRule::LengthInvalid,
                None,
                format!(
                    "the set has {} frames; 2 to {MAX_RECORD_LEN} are accepted",
                    self.frames
                ),
            ));
        }
        if self.columns.is_empty() {
            return Err(ref_err(
                ReferenceRule::ColumnsInvalid,
                None,
                "the set has no column",
            ));
        }
        for (i, c) in self.columns.iter().enumerate() {
            let name = Some(c.name.as_str());
            if c.name.is_empty() || c.units.is_empty() {
                return Err(ref_err(
                    ReferenceRule::ColumnsInvalid,
                    name,
                    "a column has no name or no unit",
                ));
            }
            if self.columns[..i].iter().any(|d| d.name == c.name) {
                return Err(ref_err(
                    ReferenceRule::ColumnsInvalid,
                    name,
                    format!("the column name {} is used twice", c.name),
                ));
            }
            if c.samples.len() != self.frames {
                return Err(ref_err(
                    ReferenceRule::WrongLength,
                    name,
                    format!(
                        "column {} has {} samples; the set has {} frames",
                        c.name,
                        c.samples.len(),
                        self.frames
                    ),
                ));
            }
            if !c.samples.iter().all(|x| x.is_finite()) {
                return Err(ref_err(
                    ReferenceRule::NonFinite,
                    name,
                    format!("column {} holds a sample that is not finite", c.name),
                ));
            }
            let peak = c.samples.iter().fold(0.0f64, |m, x| m.max(x.abs()));
            let bound = REST_END_FRACTION * peak;
            let (first, last) = (c.samples[0], c.samples[self.frames - 1]);
            if first.abs() > bound || last.abs() > bound {
                return Err(ref_err(
                    ReferenceRule::EndsNotAtRest,
                    name,
                    format!("column {} does not start and end at rest", c.name),
                ));
            }
        }
        Ok(())
    }
}
