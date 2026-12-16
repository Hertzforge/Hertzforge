//! The sensor calibration record: the sensor, how it was mounted, the
//! reference it was compared with, what the station's channels were held to,
//! every point with its budget and result, and the sensitivity a person
//! accepted.
//!
//! One record is one JSON file (`schema/sensor-calibration.schema.json`). A
//! record is never edited: a later comparison is a new record. Its kind follows
//! the class of its reference and is never set on its own; a record whose kind
//! disagrees with its reference is refused.

use super::budget::Judged;
use super::reference::ReferenceGauge;
use crate::date::Date;
use crate::record::{check_record_id, Procedure};
use crate::uncertainty::{DecisionRule, Verdict};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// The file format this module reads and writes.
pub const SENSOR_RECORD_FORMAT: &str = "hertzforge-sensor-calibration/1";

/// What a record is called, set by the class of its reference.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    /// Against any gauge other than a reference standard.
    Check,
    /// Against a reference standard.
    Calibration,
}

/// How the sensor is powered and read.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Interface {
    /// A constant-current supply on the signal line.
    Iepe,
    /// A voltage output with its own supply.
    Voltage,
}

/// The sensor compared.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Sensor {
    #[serde(default)]
    pub make: String,
    pub model: String,
    pub serial: String,
    pub interface: Interface,
    /// The model specification file it was judged against, where there is one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub spec: Option<String>,
    /// Its TEDS content as read, each field by name; absent when it has none or
    /// it was not read.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub teds: Option<BTreeMap<String, String>>,
}

/// Where the test sensor sits relative to the reference.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Arrangement {
    /// On the reference's own top face.
    StackedOnReference,
    /// On a block or fixture that the reference is also mounted to.
    StackedOnBlock,
    /// Beside the reference on the shaker's table.
    SideBySide,
}

/// How the sensor was mounted.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Mounting {
    pub arrangement: Arrangement,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub torque_nm: Option<f64>,
    /// The stud, adapter or adhesive, as entered.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub adapter: String,
    /// The relative motion of the two gauges in this stack, ± percent, as
    /// entered.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub relative_motion_pct: Option<f64>,
    /// Why there is none, for a sensor on the reference's top face with no
    /// figure entered.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub relative_motion_statement: String,
}

/// The station calibration record in force when the points were measured.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StationInForce {
    pub record_id: String,
    /// SHA-256 of the record's file.
    pub sha256: String,
}

/// The channel swap, where it was used: the mismatch it observed and the
/// residual the budget carries for it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChannelSwap {
    /// The frequency the mismatch below was observed at.
    pub hz: f64,
    /// Channel A's gain over channel B's.
    pub channel_gain_ratio: f64,
    /// Channel A's phase less channel B's, degrees.
    pub channel_phase_deg: f64,
    /// What the swap leaves, ± percent.
    pub residual_pct: f64,
}

/// One frequency of the comparison.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FrequencyPoint {
    pub hz: f64,
    /// The level on the reference, g peak.
    pub level_g: f64,
    /// `|V_dut / V_ref|`, with the channel swap's combination where it was used.
    pub ratio: f64,
    /// `arg V_dut − arg V_ref`, degrees.
    pub ratio_phase_deg: f64,
    /// The reference's sensitivity at this frequency.
    pub reference_mv_per_g: f64,
    pub sensitivity_mv_per_g: f64,
    /// The test sensor's phase relative to its motion, degrees, where the
    /// reference states its own.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub phase_deg: Option<f64>,
    /// The deviation from the sensitivity at the reference frequency; zero at
    /// that frequency.
    pub deviation_pct: f64,
    pub deviation_db: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub coherence: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub distortion_pct: Option<f64>,
    /// At the reference frequency the error is the sensitivity's from the
    /// nominal; elsewhere it is the deviation.
    pub result: Judged,
}

/// Sensitivity at several levels, at one frequency.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Linearity {
    pub hz: f64,
    pub levels: Vec<Level>,
    pub mean_mv_per_g: f64,
    /// The largest deviation of one level's sensitivity from the mean.
    pub max_deviation_pct: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Level {
    pub level_g: f64,
    pub sensitivity_mv_per_g: f64,
}

/// What the comparison found.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Results {
    /// The model's nominal sensitivity, where a specification gave one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub nominal_mv_per_g: Option<f64>,
    /// The sensitivity at the reference frequency.
    pub reference_point: FrequencyPoint,
    /// The other frequencies, in rising order; empty for a one-point check.
    #[serde(default)]
    pub response: Vec<FrequencyPoint>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub linearity: Option<Linearity>,
}

/// The sensitivity a person accepted for the sensor.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Acceptance {
    /// The sensitivity in use before, as found; absent when it had none.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub as_found_mv_per_g: Option<f64>,
    /// The sensitivity accepted, as left.
    pub as_left_mv_per_g: f64,
    /// Who accepted, as entered at the station.
    pub by: String,
    /// When, as an RFC 3339 time.
    pub at: String,
    /// When the sensor is next due for calibration: the record's date and the
    /// interval in the procedure's settings. It becomes the expiration of the
    /// channel table rows the sensor is bound to. Absent in records written
    /// before it was kept.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub due_on: Option<Date>,
}

/// A sensor check or calibration record.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SensorRecord {
    pub format: String,
    /// Unique within the station; also the file's name.
    pub record_id: String,
    pub kind: Kind,
    pub procedure: Procedure,
    /// The day the points were measured.
    pub date: Date,
    /// When the record was written, as an RFC 3339 time.
    pub written_at: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub operator: String,
    /// Ambient temperature, °C, as entered.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ambient_c: Option<f64>,
    pub sensor: Sensor,
    pub mounting: Mounting,
    pub reference: ReferenceGauge,
    /// The station calibration in force, where there was one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub station_record: Option<StationInForce>,
    /// The channel swap, where it was used.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub channel_swap: Option<ChannelSwap>,
    /// The shaker and its amplifier, as entered.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub shaker: String,
    pub decision_rule: DecisionRule,
    pub results: Results,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub acceptance: Option<Acceptance>,
    /// The statements the certificate prints (traceability, accreditation).
    #[serde(default)]
    pub statements: Vec<String>,
}

fn positive(v: f64) -> bool {
    v.is_finite() && v > 0.0
}

impl FrequencyPoint {
    fn check(&self) -> Result<(), String> {
        let at = format!("the point at {} Hz", self.hz);
        if !positive(self.hz) {
            return Err(format!("{at}: not a frequency"));
        }
        for (name, v) in [
            ("level_g", self.level_g),
            ("ratio", self.ratio),
            ("reference_mv_per_g", self.reference_mv_per_g),
            ("sensitivity_mv_per_g", self.sensitivity_mv_per_g),
        ] {
            if !positive(v) {
                return Err(format!("{at}: {name} is not a positive number"));
            }
        }
        for v in [
            self.ratio_phase_deg,
            self.deviation_pct,
            self.deviation_db,
            self.result.error_pct,
            self.result.expanded_pct,
        ] {
            if !v.is_finite() {
                return Err(format!("{at}: a value is not a number"));
            }
        }
        Ok(())
    }
}

impl SensorRecord {
    /// Reads and checks a record's text.
    pub fn from_json(text: &str) -> Result<SensorRecord, String> {
        let r: SensorRecord =
            serde_json::from_str(text).map_err(|e| format!("sensor calibration record: {e}"))?;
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
        let err = |e: String| format!("sensor calibration record {id:?}: {e}");
        if self.format != SENSOR_RECORD_FORMAT {
            return Err(err(format!(
                "format {:?}, expected {SENSOR_RECORD_FORMAT:?}",
                self.format
            )));
        }
        check_record_id(id)?;
        if self.sensor.model.trim().is_empty() || self.sensor.serial.trim().is_empty() {
            return Err(err("the sensor's model and serial are both needed".into()));
        }
        self.reference.check().map_err(err)?;
        let expected = self.reference.reference_class.kind();
        if self.kind != expected {
            return Err(err(format!(
                "the kind is {:?}, and a comparison against a {:?} reference is a {:?}; the kind \
                 follows the reference and is not set on its own",
                self.kind, self.reference.reference_class, expected
            )));
        }
        self.mounting.check().map_err(err)?;
        if self.station_record.is_none() && self.channel_swap.is_none() {
            return Err(err(
                "neither a station calibration in force nor the channel swap; the channels' \
                 mismatch is not accounted for"
                    .into(),
            ));
        }
        if let Some(s) = &self.station_record {
            check_record_id(&s.record_id).map_err(err)?;
            if s.sha256.len() != 64 || !s.sha256.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Err(err(
                    "the station record's SHA-256 is not 64 hexadecimal digits".into(),
                ));
            }
        }
        if let Some(s) = &self.channel_swap {
            if !(positive(s.hz)
                && positive(s.channel_gain_ratio)
                && s.channel_phase_deg.is_finite()
                && s.residual_pct.is_finite()
                && s.residual_pct >= 0.0)
            {
                return Err(err("the channel swap's figures are not all numbers".into()));
            }
        }
        let res = &self.results;
        res.reference_point.check().map_err(err)?;
        let mut last = 0.0;
        for p in &res.response {
            p.check().map_err(err)?;
            if p.hz <= last {
                return Err(err(format!(
                    "the response points are not in rising frequency at {} Hz",
                    p.hz
                )));
            }
            last = p.hz;
        }
        if res.nominal_mv_per_g.is_some_and(|v| !positive(v)) {
            return Err(err(
                "the nominal sensitivity is not a positive number".into()
            ));
        }
        if let Some(l) = &res.linearity {
            if l.levels.len() < 2
                || l.levels
                    .iter()
                    .any(|v| !positive(v.level_g) || !positive(v.sensitivity_mv_per_g))
            {
                return Err(err(
                    "linearity needs two or more levels, each a positive level and sensitivity"
                        .into(),
                ));
            }
        }
        if let Some(a) = &self.acceptance {
            if !positive(a.as_left_mv_per_g) || a.as_found_mv_per_g.is_some_and(|v| !positive(v)) {
                return Err(err(
                    "an accepted sensitivity is not a positive number".into()
                ));
            }
            if a.by.trim().is_empty() {
                return Err(err("an acceptance names who accepted".into()));
            }
            if a.due_on.is_some_and(|d| d <= self.date) {
                return Err(err(format!(
                    "the due date {} is not after the record's date {}",
                    a.due_on.map(|d| d.to_string()).unwrap_or_default(),
                    self.date
                )));
            }
        }
        Ok(())
    }

    /// Every point, the reference frequency first.
    pub fn points(&self) -> impl Iterator<Item = &FrequencyPoint> {
        std::iter::once(&self.results.reference_point).chain(self.results.response.iter())
    }

    /// Whether every judged point stands in tolerance.
    pub fn passed(&self) -> bool {
        self.points().all(|p| {
            let v = p.result.verdict;
            v.is_pass() || v == Verdict::Indication
        })
    }

    /// Why the record is not traceable, or `None` when its reference was in
    /// date on the record's date.
    pub fn traceability_gap(&self) -> Option<String> {
        self.reference.traceability_gap(self.date)
    }
}
