//! The calibration record: what was calibrated, against what, how, every point
//! as found and as left, the corrections it sets, and when it is due.
//!
//! One record is one JSON file (`schema/calibration.schema.json`). A record is
//! never edited: a later calibration or verification is a new record, so a
//! station's history is the set of its records.

use crate::correction::Correction;
use crate::date::Date;
use crate::spec::{Coupling, Function};
use crate::uncertainty::{DecisionRule, Term, Tolerance, Verdict};
use serde::{Deserialize, Serialize};

/// The file format this module reads and writes.
pub const RECORD_FORMAT: &str = "hertzforge-calibration/1";

/// What a record is.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    /// As found, corrections where accepted, and as left. Sets the station's
    /// corrections and due date.
    Calibration,
    /// As found only. Changes nothing on the station.
    Verification,
}

/// One device of the station, as its backend reported it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Device {
    /// The backend's name for the device.
    pub device_id: String,
    /// The model, as the backend reports it (the key a specification file is
    /// found by).
    pub product: String,
    /// The serial number; blank when the backend gives none.
    #[serde(default)]
    pub serial: String,
}

/// The station as it was when calibrated.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Station {
    /// The backend kind.
    pub backend: String,
    pub devices: Vec<Device>,
    /// The sample rate the points were measured at, Hz.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rate_hz: Option<f64>,
    /// Driver or firmware versions the backend reported, as text.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub driver: String,
}

/// A reference instrument the points were measured against.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reference {
    /// What the instrument answered when asked who it is, or what the
    /// operator entered for a meter with no interface.
    pub identity: String,
    /// The model, which names its specification file.
    pub model: String,
    #[serde(default)]
    pub serial: String,
    /// Its own calibration, as entered for the instrument. Absent when it was
    /// not entered: the record is then not traceable, and says so.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub calibrated_on: Option<Date>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub due_on: Option<Date>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub certificate: String,
}

impl Reference {
    /// Why the reference does not make this record traceable on `date`, or
    /// `None` when it does.
    pub fn traceability_gap(&self, date: Date) -> Option<String> {
        match (self.calibrated_on, self.due_on) {
            (None, _) | (_, None) => Some(format!(
                "the calibration date and due date of the reference {} were not entered",
                self.model
            )),
            (Some(_), Some(due)) if due < date => Some(format!(
                "the reference {} was due for calibration on {due}",
                self.model
            )),
            _ => None,
        }
    }
}

/// The confirmation a person gave before anything was driven.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Acknowledgment {
    /// Who confirmed, as entered at the station.
    pub by: String,
    /// When, as an RFC 3339 time.
    pub at: String,
    /// The statements, word for word.
    pub statements: Vec<String>,
}

/// Whether a channel drives or reads.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Direction {
    Output,
    Input,
}

/// A physical channel, by its device and its name on that device.
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChannelRef {
    pub device_id: String,
    pub channel: String,
    pub direction: Direction,
}

/// What a point measures.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Quantity {
    /// DC volts.
    DcVoltage,
    /// AC volts, true RMS.
    AcVoltage,
    /// Frequency, hertz.
    Frequency,
    /// DC amperes (an input's excitation current).
    DcCurrent,
    /// Gain relative to the group's mean, in dB.
    GainMatch,
    /// Phase relative to the group's first channel, in degrees.
    PhaseMatch,
    /// RMS noise with the input terminated, in volts.
    Noise,
}

impl Quantity {
    /// The specification function a level is judged by, or `None` for a
    /// relative quantity.
    pub fn function(self) -> Option<Function> {
        match self {
            Quantity::DcVoltage => Some(Function::DcVoltage),
            Quantity::AcVoltage => Some(Function::AcVoltage),
            Quantity::Frequency => Some(Function::Frequency),
            Quantity::DcCurrent => Some(Function::DcCurrent),
            Quantity::GainMatch | Quantity::PhaseMatch | Quantity::Noise => None,
        }
    }
}

/// One measurement of one point.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Measurement {
    /// What the reference read, where there is one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reference: Option<f64>,
    /// What the channel read or was commanded to produce.
    pub station: f64,
    /// The channel's error: `station − reference` for an input,
    /// `reference − nominal` for an output.
    pub error: f64,
    /// The uncertainty budget of this measurement.
    pub terms: Vec<Term>,
    /// The expanded uncertainty.
    pub expanded: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tur: Option<f64>,
    pub verdict: Verdict,
}

/// One point of the procedure.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Point {
    pub channel: ChannelRef,
    pub quantity: Quantity,
    /// The channel's configured range, as a positive full scale.
    pub range_v: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub coupling: Option<Coupling>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hz: Option<f64>,
    /// The value set or expected.
    pub nominal: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tolerance: Option<Tolerance>,
    pub as_found: Measurement,
    /// Present when the channel was corrected and measured again.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub as_left: Option<Measurement>,
}

impl Point {
    /// The result that stands: as left where there is one, else as found.
    pub fn verdict(&self) -> Verdict {
        self.as_left.as_ref().unwrap_or(&self.as_found).verdict
    }
}

/// The correction a calibration sets on one channel, on one range and front
/// end.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChannelCorrection {
    pub channel: ChannelRef,
    pub range_v: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub coupling: Option<Coupling>,
    pub correction: Correction,
    /// The sample rate it was measured at, Hz.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rate_hz: Option<f64>,
    /// How the channel's gain changes with the sample rate, per Hz, where the
    /// device's specification states it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gain_per_hz: Option<f64>,
    /// The correction in force before this one, if any.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub replaces: Option<Correction>,
}

/// The procedure and the software that ran it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Procedure {
    pub name: String,
    pub version: String,
    /// The software version and, where known, its commit.
    pub software: String,
}

/// A calibration or verification record.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Record {
    pub format: String,
    /// Unique within the station; also the file's name.
    pub record_id: String,
    pub kind: Kind,
    /// The day the points were measured.
    pub date: Date,
    /// When the record was written, as an RFC 3339 time.
    pub written_at: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub operator: String,
    /// Ambient temperature, °C, as entered.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ambient_c: Option<f64>,
    /// Minutes the station had been on before the first point.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub warm_up_min: Option<f64>,
    pub procedure: Procedure,
    pub station: Station,
    pub references: Vec<Reference>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub acknowledgment: Option<Acknowledgment>,
    pub decision_rule: DecisionRule,
    pub points: Vec<Point>,
    #[serde(default)]
    pub corrections: Vec<ChannelCorrection>,
    /// The interval the station's policy set, in days.
    pub interval_days: u32,
    /// The day the station is next due. Set on a calibration only.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub due_on: Option<Date>,
    /// The statements the certificate prints (traceability, accreditation).
    #[serde(default)]
    pub statements: Vec<String>,
}

impl Record {
    /// Reads and checks a record's text.
    pub fn from_json(text: &str) -> Result<Record, String> {
        let r: Record =
            serde_json::from_str(text).map_err(|e| format!("calibration record: {e}"))?;
        r.check()?;
        Ok(r)
    }

    /// The record as the file holds it.
    pub fn to_json(&self) -> String {
        let mut s = serde_json::to_string_pretty(self).expect("a record serializes");
        s.push('\n');
        s
    }

    /// Refuses a record that cannot be used one way.
    pub fn check(&self) -> Result<(), String> {
        let id = &self.record_id;
        if self.format != RECORD_FORMAT {
            return Err(format!(
                "calibration record {id:?}: format {:?}, expected {RECORD_FORMAT:?}",
                self.format
            ));
        }
        check_record_id(id)?;
        if self.station.devices.is_empty() {
            return Err(format!("calibration record {id:?}: no devices"));
        }
        if self.interval_days == 0 {
            return Err(format!("calibration record {id:?}: interval_days is 0"));
        }
        match (self.kind, self.due_on) {
            (Kind::Calibration, None) => {
                return Err(format!(
                    "calibration record {id:?}: a calibration has a due date"
                ))
            }
            (Kind::Calibration, Some(due)) if due <= self.date => {
                return Err(format!(
                    "calibration record {id:?}: due on {due}, not after its date {}",
                    self.date
                ))
            }
            (Kind::Verification, _) if !self.corrections.is_empty() => {
                return Err(format!(
                    "calibration record {id:?}: a verification sets no corrections"
                ))
            }
            _ => {}
        }
        let mut seen = std::collections::HashSet::new();
        for c in &self.corrections {
            c.correction
                .check()
                .and_then(|()| check_rate(c.rate_hz, c.gain_per_hz))
                .map_err(|e| format!("calibration record {id:?}, {}: {e}", c.channel.channel))?;
            if !self
                .station
                .devices
                .iter()
                .any(|d| d.device_id == c.channel.device_id)
            {
                return Err(format!(
                    "calibration record {id:?}: a correction names device {:?}, which the station does not have",
                    c.channel.device_id
                ));
            }
            let key = (c.channel.clone(), c.range_v.to_bits(), c.coupling);
            if !seen.insert(key) {
                return Err(format!(
                    "calibration record {id:?}: two corrections for {} {} on the {} V range",
                    c.channel.device_id, c.channel.channel, c.range_v
                ));
            }
        }
        Ok(())
    }

    /// The correction for a channel on a range and front end, if this record
    /// sets one. A record that sets a channel's correction on one range says
    /// nothing about another.
    pub fn correction_for(
        &self,
        channel: &ChannelRef,
        range_v: f64,
        coupling: Option<Coupling>,
    ) -> Option<Correction> {
        self.corrections
            .iter()
            .find(|c| {
                &c.channel == channel
                    && (c.range_v - range_v).abs() <= 1e-9 * range_v.abs().max(1.0)
                    && (c.coupling.is_none() || c.coupling == coupling)
            })
            .map(|c| c.correction)
    }

    /// Whether every judged point stands in tolerance.
    pub fn passed(&self) -> bool {
        self.points
            .iter()
            .all(|p| p.verdict().is_pass() || p.verdict() == Verdict::Indication)
    }

    /// Why the record is not traceable, or `None` when every reference was in
    /// date.
    pub fn traceability_gap(&self) -> Option<String> {
        if self.references.is_empty() {
            return Some("no reference instrument is named".into());
        }
        self.references
            .iter()
            .find_map(|r| r.traceability_gap(self.date))
    }
}

/// A gain that changes with the rate is no use without the rate it was measured at.
fn check_rate(rate_hz: Option<f64>, gain_per_hz: Option<f64>) -> Result<(), String> {
    if rate_hz.is_some_and(|r| !(r.is_finite() && r > 0.0)) {
        return Err("the sample rate is not a number above zero".into());
    }
    match gain_per_hz {
        Some(k) if !k.is_finite() => Err("the gain's change with rate is not a number".into()),
        Some(_) if rate_hz.is_none() => {
            Err("the gain's change with rate is given without the sample rate".into())
        }
        _ => Ok(()),
    }
}

/// A record id names its file, so it is letters, digits, `-`, `_` and `.`,
/// does not start with a dot, and is not a name Windows reserves.
pub fn check_record_id(id: &str) -> Result<(), String> {
    let ok = !id.is_empty()
        && id.len() <= 120
        && !id.starts_with('.')
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'));
    if !ok {
        return Err(format!(
            "record id {id:?}: use letters, digits, '-', '_' and '.', not starting with '.', at most 120"
        ));
    }
    let stem = id.split('.').next().unwrap_or("").to_ascii_uppercase();
    const RESERVED: [&str; 4] = ["CON", "PRN", "AUX", "NUL"];
    let numbered = (stem.starts_with("COM") || stem.starts_with("LPT"))
        && stem.len() == 4
        && stem.as_bytes()[3].is_ascii_digit();
    if RESERVED.contains(&stem.as_str()) || numbered {
        return Err(format!("record id {id:?} is a name Windows reserves"));
    }
    Ok(())
}
