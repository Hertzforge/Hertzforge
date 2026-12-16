//! A station's calibration status: which record applies to the hardware bound
//! now, and whether it is in date.
//!
//! A record applies only to the devices it was made on. It matches when the
//! station has the same devices, each found by model and serial number; a
//! device whose backend gives no serial is found by model and the backend's
//! name for it, and the match is reported as by name. A swapped device makes
//! every record for the old set stop matching.
//!
//! Only calibrations set a status. A verification is evidence kept beside them
//! and changes neither the corrections nor the due date.
//!
//! A station is in date through its due date: a station due on the 24th is in
//! date on the 24th and expired on the 25th, the same rule a sensor's
//! calibration date is read by.

use crate::date::Date;
use crate::record::{Device, Kind, Record};
use serde::{Deserialize, Serialize};

/// How a record's devices were found among the station's.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MatchBy {
    /// Every device by model and serial number.
    Serial,
    /// At least one device had no serial and was found by model and name.
    Name,
}

/// Whether `record_devices` are the devices bound now, and how they were found.
pub fn matches(record_devices: &[Device], bound: &[Device]) -> Option<MatchBy> {
    if record_devices.len() != bound.len() {
        return None;
    }
    let mut used = vec![false; record_devices.len()];
    let mut by = MatchBy::Serial;
    for b in bound {
        let found = record_devices.iter().enumerate().find(|(i, r)| {
            !used[*i]
                && r.product == b.product
                && if !r.serial.is_empty() && !b.serial.is_empty() {
                    r.serial == b.serial
                } else {
                    r.serial.is_empty() == b.serial.is_empty() && r.device_id == b.device_id
                }
        });
        let (i, r) = found?;
        used[i] = true;
        if r.serial.is_empty() {
            by = MatchBy::Name;
        }
    }
    Some(by)
}

/// The station's policy for its calibration status.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Policy {
    /// Days before the due date the status reads "due soon".
    pub due_soon_days: u32,
}

impl Default for Policy {
    fn default() -> Self {
        Policy { due_soon_days: 30 }
    }
}

/// Where the station stands.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    /// A matching calibration, in date, every point in tolerance.
    Current,
    /// As current, within the policy's window of the due date.
    DueSoon,
    /// The matching calibration's due date has passed.
    Expired,
    /// The matching calibration left a point out of tolerance.
    OutOfTolerance,
    /// No calibration record at all.
    NotCalibrated,
    /// Calibration records exist, none for the devices bound now.
    DoesNotMatch,
    /// The station is the simulator; calibration does not apply.
    Simulated,
}

impl State {
    /// Whether a station whose policy refuses an out-of-calibration run may
    /// arm.
    pub fn is_in_calibration(self) -> bool {
        matches!(self, State::Current | State::DueSoon)
    }
}

/// The station's calibration status.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Assessment {
    pub state: State,
    /// The record that applies: the matching calibration, or for
    /// [`State::DoesNotMatch`] the newest calibration that does not match.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub record_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub due_on: Option<Date>,
    /// Days from today to the due date; negative once past it.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub days_to_due: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub matched_by: Option<MatchBy>,
    /// Why the applying record is not traceable, if it is not.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub traceability_gap: Option<String>,
}

impl Assessment {
    pub fn simulated() -> Assessment {
        Assessment {
            state: State::Simulated,
            record_id: None,
            due_on: None,
            days_to_due: None,
            matched_by: None,
            traceability_gap: None,
        }
    }

    /// The status in words, as the station shows it.
    pub fn words(&self) -> String {
        let due = self.due_on.map(|d| d.to_string()).unwrap_or_default();
        let mut s = match self.state {
            State::Current => format!("Calibrated, due {due}"),
            State::DueSoon => {
                format!(
                    "Calibration due {due} ({} days)",
                    self.days_to_due.unwrap_or(0)
                )
            }
            State::Expired => format!("Calibration expired {due}"),
            State::OutOfTolerance => "Calibration left a point out of tolerance".to_string(),
            State::NotCalibrated => "Not calibrated".to_string(),
            State::DoesNotMatch => "The calibration on file is for other hardware".to_string(),
            State::Simulated => "Simulated: calibration does not apply".to_string(),
        };
        if self.matched_by == Some(MatchBy::Name) {
            s.push_str("; matched by device name, not serial");
        }
        if let Some(gap) = &self.traceability_gap {
            s.push_str("; not traceable: ");
            s.push_str(gap);
        }
        s
    }
}

/// The newest calibration in `records` for the devices `bound` now.
pub fn applying<'a>(records: &'a [Record], bound: &[Device]) -> Option<(&'a Record, MatchBy)> {
    records
        .iter()
        .filter(|r| r.kind == Kind::Calibration)
        .filter_map(|r| matches(&r.station.devices, bound).map(|by| (r, by)))
        .max_by(|(a, _), (b, _)| newest_first(a, b))
}

fn newest_first(a: &Record, b: &Record) -> std::cmp::Ordering {
    (a.date, &a.written_at, &a.record_id).cmp(&(b.date, &b.written_at, &b.record_id))
}

/// The station's status on `today`.
pub fn assess(records: &[Record], bound: &[Device], today: Date, policy: &Policy) -> Assessment {
    let none = |state, record_id| Assessment {
        state,
        record_id,
        due_on: None,
        days_to_due: None,
        matched_by: None,
        traceability_gap: None,
    };
    let Some((record, by)) = applying(records, bound) else {
        let newest = records
            .iter()
            .filter(|r| r.kind == Kind::Calibration)
            .max_by(|a, b| newest_first(a, b));
        return match newest {
            Some(r) => none(State::DoesNotMatch, Some(r.record_id.clone())),
            None => none(State::NotCalibrated, None),
        };
    };
    let due = record.due_on.expect("a checked calibration has a due date");
    let days = today.days_until(due);
    let state = if !record.passed() {
        State::OutOfTolerance
    } else if days < 0 {
        State::Expired
    } else if days <= i64::from(policy.due_soon_days) {
        State::DueSoon
    } else {
        State::Current
    };
    Assessment {
        state,
        record_id: Some(record.record_id.clone()),
        due_on: Some(due),
        days_to_due: Some(days),
        matched_by: Some(by),
        traceability_gap: record.traceability_gap(),
    }
}
