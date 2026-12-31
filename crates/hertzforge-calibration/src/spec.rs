//! Published accuracy specifications, as data.
//!
//! A specification file describes one hardware model: a station's drive or
//! input device, or the reference meter it is calibrated against. Each line
//! gives the accuracy of one function on one range (and, for AC, one frequency
//! band) in the form manufacturers publish it: a percentage of the reading plus
//! a percentage of the range. The calibration code knows no model; it reads
//! these files. A device with no file is calibrated against limits the
//! operator enters, and the record says so.
//!
//! ```json
//! {"format": "hertzforge-spec/1", "model": "Example 4-channel output", "role": "output",
//!  "source": "the maker's published 1-year accuracy table", "interval_days": 365,
//!  "conditions": "23 °C ± 5 °C",
//!  "lines": [{"function": "dc_voltage", "range_v": 10, "range_basis_v": 10.7,
//!             "pct_reading": 0.08, "pct_range": 0.09}]}
//! ```
//!
//! `range_v` is the range as it is configured (±10 V); `range_basis_v` is the
//! value the percentage of range is taken of, when the maker states a different
//! one (some state the range as its full measurable span, 10.7 V for a ±10 V
//! range). Lines may not overlap: two lines that both answer one function,
//! range, coupling and frequency make the file ambiguous, and it is refused.

use serde::{Deserialize, Serialize};

/// The file format this module reads and writes.
pub const SPEC_FORMAT: &str = "hertzforge-spec/1";

/// What a specification describes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    /// A station's drive outputs.
    Output,
    /// A station's inputs.
    Input,
    /// A reference instrument a station is calibrated against.
    Reference,
}

/// A measured or generated quantity.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Function {
    /// DC volts.
    DcVoltage,
    /// AC volts, true RMS.
    AcVoltage,
    /// Frequency, in hertz; the accuracy is a percentage of reading only.
    Frequency,
    /// DC amperes.
    DcCurrent,
}

impl Function {
    pub fn unit(self) -> &'static str {
        match self {
            Function::DcVoltage => "V",
            Function::AcVoltage => "V rms",
            Function::Frequency => "Hz",
            Function::DcCurrent => "A",
        }
    }
}

/// An input's coupling, where a specification depends on it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Coupling {
    Dc,
    Ac,
}

/// One line of a specification table.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SpecLine {
    pub function: Function,
    /// The configured range, as a positive full scale (10 for ±10 V).
    pub range_v: f64,
    /// The value `pct_range` is a percentage of, when not `range_v`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub range_basis_v: Option<f64>,
    /// The coupling this line applies to; absent means any.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub coupling: Option<Coupling>,
    /// The band this line applies to, for AC and frequency lines:
    /// `f_lo_hz <= f < f_hi_hz`. Absent on DC lines.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub f_lo_hz: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub f_hi_hz: Option<f64>,
    /// Accuracy, ± percent of the reading.
    pub pct_reading: f64,
    /// Accuracy, ± percent of the range basis.
    #[serde(default)]
    pub pct_range: f64,
}

impl SpecLine {
    fn basis(&self) -> f64 {
        self.range_basis_v.unwrap_or(self.range_v)
    }

    /// The ± accuracy at `reading`, in the function's unit.
    pub fn half_width(&self, reading: f64) -> f64 {
        self.pct_reading / 100.0 * reading.abs() + self.pct_range / 100.0 * self.basis()
    }

    fn band_contains(&self, f: Option<f64>) -> bool {
        match (self.f_lo_hz, self.f_hi_hz, f) {
            (None, None, _) => true,
            (_, _, None) => false,
            (lo, hi, Some(f)) => lo.is_none_or(|lo| f >= lo) && hi.is_none_or(|hi| f < hi),
        }
    }
}

/// A per-channel figure that is not an accuracy line: how closely channels
/// match one another.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Matching {
    /// Channel-to-channel gain difference, ± dB.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gain_db: Option<f64>,
    /// Channel-to-channel phase difference, ± degrees, at stated frequencies.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub phase_deg: Vec<PhaseLimit>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PhaseLimit {
    pub hz: f64,
    pub deg: f64,
}

/// A hardware model's specification.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Spec {
    pub format: String,
    /// The model as the backend or the instrument reports it.
    pub model: String,
    pub role: Role,
    /// Where the figures come from: the document and its table.
    pub source: String,
    /// The calibration interval the figures hold for, in days.
    pub interval_days: u32,
    /// The conditions the figures hold under (temperature, warm-up, setup).
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub conditions: String,
    pub lines: Vec<SpecLine>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub matching: Option<Matching>,
    /// Each input's impedance, for planning how many inputs one drive feeds.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub input_impedance_ohm: Option<f64>,
    /// How each channel's gain changes with the sample rate, per Hz, for a device whose
    /// gain is not the same at every rate.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub gain_per_hz: Option<f64>,
    /// Each output's rated current, for the same.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub output_current_a: Option<f64>,
}

impl Spec {
    /// Reads and checks a specification file's text.
    pub fn from_json(text: &str) -> Result<Spec, String> {
        let spec: Spec = serde_json::from_str(text).map_err(|e| format!("specification: {e}"))?;
        spec.check()?;
        Ok(spec)
    }

    /// Refuses a specification that cannot be read one way.
    pub fn check(&self) -> Result<(), String> {
        let who = &self.model;
        if self.format != SPEC_FORMAT {
            return Err(format!(
                "specification {who:?}: format {:?}, expected {SPEC_FORMAT:?}",
                self.format
            ));
        }
        if self.model.trim().is_empty() {
            return Err("specification: the model is blank".into());
        }
        if self.interval_days == 0 {
            return Err(format!("specification {who:?}: interval_days is 0"));
        }
        if self.lines.is_empty() {
            return Err(format!("specification {who:?}: no lines"));
        }
        for (i, l) in self.lines.iter().enumerate() {
            let at = format!("specification {who:?}, line {}", i + 1);
            let pos = |v: f64| v.is_finite() && v > 0.0;
            let nonneg = |v: f64| v.is_finite() && v >= 0.0;
            if !pos(l.range_v) || l.range_basis_v.is_some_and(|b| !pos(b)) {
                return Err(format!("{at}: a range must be a positive number"));
            }
            if !nonneg(l.pct_reading) || !nonneg(l.pct_range) {
                return Err(format!("{at}: a percentage must be zero or more"));
            }
            if l.pct_reading == 0.0 && l.pct_range == 0.0 {
                return Err(format!("{at}: an accuracy of zero is not a specification"));
            }
            let banded = l.f_lo_hz.is_some() || l.f_hi_hz.is_some();
            match l.function {
                Function::DcVoltage | Function::DcCurrent if banded => {
                    return Err(format!("{at}: a DC line has no frequency band"));
                }
                Function::AcVoltage | Function::Frequency if !banded => {
                    return Err(format!(
                        "{at}: an AC or frequency line needs f_lo_hz and f_hi_hz"
                    ));
                }
                _ => {}
            }
            if let (Some(lo), Some(hi)) = (l.f_lo_hz, l.f_hi_hz) {
                if !(nonneg(lo) && hi.is_finite() && hi > lo) {
                    return Err(format!("{at}: the band must have f_lo_hz < f_hi_hz"));
                }
            }
            for (j, m) in self.lines.iter().enumerate().skip(i + 1) {
                if overlaps(l, m) {
                    return Err(format!(
                        "specification {who:?}: lines {} and {} both cover {:?} on the {} range",
                        i + 1,
                        j + 1,
                        l.function,
                        l.range_v
                    ));
                }
            }
        }
        if self.gain_per_hz.is_some_and(|k| !k.is_finite()) {
            return Err(format!(
                "specification {who:?}: gain_per_hz must be a number"
            ));
        }
        Ok(())
    }

    /// The line for a function on a range, at a coupling and frequency, or
    /// `None` when the specification does not cover it.
    pub fn line(
        &self,
        function: Function,
        range_v: f64,
        coupling: Option<Coupling>,
        hz: Option<f64>,
    ) -> Option<&SpecLine> {
        self.lines.iter().find(|l| {
            l.function == function
                && same_range(l.range_v, range_v)
                && l.coupling.is_none_or(|c| Some(c) == coupling)
                && l.band_contains(hz)
        })
    }

    /// The smallest range of `function` that holds `value` (what a meter on
    /// autorange would choose), or `None` when no range is large enough.
    pub fn smallest_range_for(&self, function: Function, value: f64) -> Option<f64> {
        self.lines
            .iter()
            .filter(|l| l.function == function && l.range_v >= value.abs())
            .map(|l| l.range_v)
            .min_by(|a, b| a.total_cmp(b))
    }
}

fn same_range(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-9 * a.abs().max(b.abs())
}

fn overlaps(a: &SpecLine, b: &SpecLine) -> bool {
    if a.function != b.function || !same_range(a.range_v, b.range_v) {
        return false;
    }
    if let (Some(x), Some(y)) = (a.coupling, b.coupling) {
        if x != y {
            return false;
        }
    }
    let lo = |l: &SpecLine| l.f_lo_hz.unwrap_or(f64::NEG_INFINITY);
    let hi = |l: &SpecLine| l.f_hi_hz.unwrap_or(f64::INFINITY);
    lo(a) < hi(b) && lo(b) < hi(a)
}

/// The specifications that ship with Hertzforge: devices a backend in this
/// tree drives. Every other model's file is the station's own.
pub fn built_in() -> Vec<Spec> {
    [
        include_str!("../specs/ni-9263.json"),
        include_str!("../specs/ni-9234.json"),
        include_str!("../specs/dt9837a-output.json"),
        include_str!("../specs/dt9837a-input.json"),
    ]
    .iter()
    .map(|t| Spec::from_json(t).expect("a built-in specification is valid"))
    .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn line(f: Function, range: f64, band: Option<(f64, f64)>) -> SpecLine {
        SpecLine {
            function: f,
            range_v: range,
            range_basis_v: None,
            coupling: None,
            f_lo_hz: band.map(|b| b.0),
            f_hi_hz: band.map(|b| b.1),
            pct_reading: 0.1,
            pct_range: 0.01,
        }
    }

    fn spec(lines: Vec<SpecLine>) -> Spec {
        Spec {
            format: SPEC_FORMAT.into(),
            model: "m".into(),
            role: Role::Reference,
            source: "s".into(),
            interval_days: 365,
            conditions: String::new(),
            lines,
            matching: None,
            input_impedance_ohm: None,
            gain_per_hz: None,
            output_current_a: None,
        }
    }

    #[test]
    fn overlapping_lines_are_refused() {
        let s = spec(vec![
            line(Function::AcVoltage, 1.0, Some((10.0, 20_000.0))),
            line(Function::AcVoltage, 1.0, Some((5_000.0, 50_000.0))),
        ]);
        assert!(s.check().unwrap_err().contains("lines 1 and 2"));
        let s = spec(vec![
            line(Function::AcVoltage, 1.0, Some((10.0, 20_000.0))),
            line(Function::AcVoltage, 1.0, Some((20_000.0, 50_000.0))),
        ]);
        s.check().unwrap();
    }

    #[test]
    fn a_band_edge_belongs_to_the_upper_line() {
        let s = spec(vec![
            line(Function::AcVoltage, 1.0, Some((10.0, 20_000.0))),
            SpecLine {
                pct_reading: 0.5,
                ..line(Function::AcVoltage, 1.0, Some((20_000.0, 50_000.0)))
            },
        ]);
        assert_eq!(
            s.line(Function::AcVoltage, 1.0, None, Some(20_000.0))
                .unwrap()
                .pct_reading,
            0.5
        );
        assert!(s.line(Function::AcVoltage, 1.0, None, Some(5.0)).is_none());
        assert!(
            s.line(Function::AcVoltage, 1.0, None, None).is_none(),
            "an AC line needs a frequency"
        );
    }

    #[test]
    fn dc_lines_take_no_band_and_ac_lines_need_one() {
        assert!(spec(vec![line(Function::DcVoltage, 1.0, Some((0.0, 1.0)))])
            .check()
            .is_err());
        assert!(spec(vec![line(Function::AcVoltage, 1.0, None)])
            .check()
            .is_err());
    }

    #[test]
    fn autorange_picks_the_smallest_range_that_holds_the_value() {
        let s = spec(vec![
            line(Function::DcVoltage, 1.0, None),
            line(Function::DcVoltage, 10.0, None),
        ]);
        assert_eq!(s.smallest_range_for(Function::DcVoltage, 0.9), Some(1.0));
        assert_eq!(s.smallest_range_for(Function::DcVoltage, -4.0), Some(10.0));
        assert_eq!(s.smallest_range_for(Function::DcVoltage, 11.0), None);
    }

    #[test]
    fn the_built_in_specifications_load() {
        let b = built_in();
        for model in ["NI 9263", "DT9837A"] {
            assert!(b.iter().any(|s| s.model == model && s.role == Role::Output));
        }
        for model in ["NI 9234", "DT9837A"] {
            assert!(b.iter().any(|s| s.model == model && s.role == Role::Input));
        }
    }
}
