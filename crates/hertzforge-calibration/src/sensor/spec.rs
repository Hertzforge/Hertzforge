//! A sensor model's published specification, as data.
//!
//! A sensor specification file describes one accelerometer model: its nominal
//! sensitivity and the tolerance on it, the band it is used over, the limits on
//! its frequency response, its largest transverse sensitivity and its range.
//! The calibration code knows no model; it reads these files.
//!
//! ```json
//! {"format": "hertzforge-sensor-spec/1", "model": "Example 100 mV/g IEPE",
//!  "source": "the maker's published specification sheet",
//!  "nominal_mv_per_g": 100, "sensitivity_tolerance_pct": 10,
//!  "f_lo_hz": 0.5, "f_hi_hz": 10000,
//!  "response": [{"f_lo_hz": 1, "f_hi_hz": 4000, "pct": 5},
//!               {"f_lo_hz": 0.5, "f_hi_hz": 10000, "db": 3}],
//!  "transverse_max_pct": 5, "range_g": 50}
//! ```
//!
//! Frequency-response bands are written as the maker publishes them, nested: a
//! tighter limit over a narrow band, looser ones over wider bands. At a
//! frequency the tightest band that holds it applies; a band holds both its
//! edges. A limit in ± dB is read as the ratio it states, so ±3 dB is +41.3 %
//! and −29.2 %.

use crate::uncertainty::Tolerance;
use serde::{Deserialize, Serialize};

/// The file format this module reads and writes.
pub const SENSOR_SPEC_FORMAT: &str = "hertzforge-sensor-spec/1";

/// One frequency-response limit: the deviation from the sensitivity at the
/// reference frequency stays within ± `pct` percent, or ± `db` decibels, from
/// `f_lo_hz` to `f_hi_hz`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ResponseLimit {
    pub f_lo_hz: f64,
    pub f_hi_hz: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pct: Option<f64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub db: Option<f64>,
}

impl ResponseLimit {
    /// The limit as percent below and above.
    pub fn bounds_pct(&self) -> (f64, f64) {
        match (self.pct, self.db) {
            (Some(p), _) => (-p, p),
            (None, Some(db)) => (
                (10f64.powf(-db / 20.0) - 1.0) * 100.0,
                (10f64.powf(db / 20.0) - 1.0) * 100.0,
            ),
            (None, None) => (0.0, 0.0),
        }
    }

    /// The larger side, percent.
    pub fn half_width_pct(&self) -> f64 {
        let (lo, hi) = self.bounds_pct();
        hi.max(-lo)
    }

    fn holds(&self, hz: f64) -> bool {
        hz >= self.f_lo_hz && hz <= self.f_hi_hz
    }

    fn words(&self) -> String {
        match (self.pct, self.db) {
            (Some(p), _) => format!("±{p} % from {} to {} Hz", self.f_lo_hz, self.f_hi_hz),
            _ => format!(
                "±{} dB from {} to {} Hz",
                self.db.unwrap_or(0.0),
                self.f_lo_hz,
                self.f_hi_hz
            ),
        }
    }
}

/// An accelerometer model's specification.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SensorSpec {
    pub format: String,
    pub model: String,
    /// Where the figures come from: the document and its table.
    pub source: String,
    pub nominal_mv_per_g: f64,
    /// The tolerance on the sensitivity at the reference frequency, ± percent
    /// of the nominal.
    pub sensitivity_tolerance_pct: f64,
    /// The band the model is used over.
    pub f_lo_hz: f64,
    pub f_hi_hz: f64,
    #[serde(default)]
    pub response: Vec<ResponseLimit>,
    /// The largest transverse sensitivity, percent of the axial.
    pub transverse_max_pct: f64,
    /// The measurement range, ± g peak.
    pub range_g: f64,
}

impl SensorSpec {
    /// Reads and checks a sensor specification file's text.
    pub fn from_json(text: &str) -> Result<SensorSpec, String> {
        let s: SensorSpec =
            serde_json::from_str(text).map_err(|e| format!("sensor specification: {e}"))?;
        s.check()?;
        Ok(s)
    }

    /// Refuses a specification that cannot be read one way.
    pub fn check(&self) -> Result<(), String> {
        let who = &self.model;
        if self.format != SENSOR_SPEC_FORMAT {
            return Err(format!(
                "sensor specification {who:?}: format {:?}, expected {SENSOR_SPEC_FORMAT:?}",
                self.format
            ));
        }
        if self.model.trim().is_empty() {
            return Err("sensor specification: the model is blank".into());
        }
        let pos = |v: f64| v.is_finite() && v > 0.0;
        for (name, v) in [
            ("nominal_mv_per_g", self.nominal_mv_per_g),
            ("sensitivity_tolerance_pct", self.sensitivity_tolerance_pct),
            ("f_hi_hz", self.f_hi_hz),
            ("range_g", self.range_g),
        ] {
            if !pos(v) {
                return Err(format!(
                    "sensor specification {who:?}: {name} must be a positive number"
                ));
            }
        }
        if !(self.transverse_max_pct.is_finite() && self.transverse_max_pct >= 0.0) {
            return Err(format!(
                "sensor specification {who:?}: transverse_max_pct must be zero or more"
            ));
        }
        if !(self.f_lo_hz.is_finite() && self.f_lo_hz >= 0.0 && self.f_lo_hz < self.f_hi_hz) {
            return Err(format!(
                "sensor specification {who:?}: the band must have f_lo_hz < f_hi_hz"
            ));
        }
        for (i, r) in self.response.iter().enumerate() {
            let at = format!("sensor specification {who:?}, response limit {}", i + 1);
            if !(r.f_lo_hz.is_finite() && r.f_hi_hz.is_finite() && r.f_lo_hz < r.f_hi_hz) {
                return Err(format!("{at}: the band must have f_lo_hz < f_hi_hz"));
            }
            if r.f_lo_hz < self.f_lo_hz || r.f_hi_hz > self.f_hi_hz {
                return Err(format!(
                    "{at}: {} to {} Hz is outside the model's band, {} to {} Hz",
                    r.f_lo_hz, r.f_hi_hz, self.f_lo_hz, self.f_hi_hz
                ));
            }
            match (r.pct, r.db) {
                (Some(v), None) | (None, Some(v)) if pos(v) => {}
                (Some(_), Some(_)) => {
                    return Err(format!("{at}: give pct or db, not both"));
                }
                _ => return Err(format!("{at}: give a positive pct or db")),
            }
        }
        Ok(())
    }

    /// The tightest frequency-response limit that holds `hz`, or `None` when
    /// none does.
    pub fn response_at(&self, hz: f64) -> Option<&ResponseLimit> {
        self.response
            .iter()
            .filter(|r| r.holds(hz))
            .min_by(|a, b| a.half_width_pct().total_cmp(&b.half_width_pct()))
    }

    /// The tolerance on a deviation from the reference-frequency sensitivity at
    /// `hz`, in percent, or `None` when no limit holds `hz`.
    pub fn response_tolerance(&self, hz: f64) -> Option<Tolerance> {
        self.response_at(hz).map(|r| {
            let (lower, upper) = r.bounds_pct();
            Tolerance {
                lower,
                upper,
                source: format!("sensor specification {}, {}", self.model, r.words()),
            }
        })
    }

    /// The tolerance on the sensitivity at the reference frequency, in percent
    /// of the nominal.
    pub fn sensitivity_tolerance(&self) -> Tolerance {
        Tolerance::symmetric(
            self.sensitivity_tolerance_pct,
            &format!(
                "sensor specification {}, {} mV/g ±{} %",
                self.model, self.nominal_mv_per_g, self.sensitivity_tolerance_pct
            ),
        )
    }
}

/// The example sensor specification files that ship with the crate
/// (`specs/sensors/`): typical figures for generic gauges, not any maker's model.
pub fn built_in() -> Vec<SensorSpec> {
    [
        include_str!("../../specs/sensors/generic-100mv-iepe.json"),
        include_str!("../../specs/sensors/generic-10mv-iepe.json"),
    ]
    .iter()
    .map(|t| SensorSpec::from_json(t).expect("the shipped sensor specifications are valid"))
    .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn spec() -> SensorSpec {
        SensorSpec {
            format: SENSOR_SPEC_FORMAT.into(),
            model: "m".into(),
            source: "s".into(),
            nominal_mv_per_g: 100.0,
            sensitivity_tolerance_pct: 10.0,
            f_lo_hz: 0.5,
            f_hi_hz: 10_000.0,
            response: vec![
                ResponseLimit {
                    f_lo_hz: 0.5,
                    f_hi_hz: 10_000.0,
                    pct: None,
                    db: Some(3.0),
                },
                ResponseLimit {
                    f_lo_hz: 1.0,
                    f_hi_hz: 4000.0,
                    pct: Some(5.0),
                    db: None,
                },
            ],
            transverse_max_pct: 5.0,
            range_g: 50.0,
        }
    }

    #[test]
    fn the_tightest_band_that_holds_a_frequency_applies() {
        let s = spec();
        s.check().unwrap();
        assert_eq!(s.response_at(4000.0).unwrap().pct, Some(5.0));
        assert_eq!(s.response_at(4000.1).unwrap().db, Some(3.0));
        assert_eq!(s.response_at(0.7).unwrap().db, Some(3.0));
        assert!(s.response_at(10_001.0).is_none());
    }

    #[test]
    fn a_limit_in_db_is_the_ratio_it_states() {
        let t = spec().response_tolerance(8000.0).unwrap();
        assert!((t.upper - 41.253_754_462_275_44).abs() < 1e-9);
        assert!((t.lower + 29.205_421_561_586_21).abs() < 1e-9);
        assert!(t.source.contains("±3 dB"));
    }

    #[test]
    fn a_specification_that_cannot_be_read_one_way_is_refused() {
        let mut s = spec();
        s.response[0].pct = Some(5.0);
        assert!(s.check().unwrap_err().contains("not both"));
        let mut s = spec();
        s.response[1].f_hi_hz = 20_000.0;
        assert!(s.check().unwrap_err().contains("outside the model's band"));
        let mut s = spec();
        s.nominal_mv_per_g = 0.0;
        assert!(s.check().unwrap_err().contains("nominal_mv_per_g"));
        let mut s = spec();
        s.format = "hertzforge-spec/1".into();
        assert!(s.check().is_err());
    }

    #[test]
    fn the_built_in_specifications_read_and_check() {
        let models: Vec<String> = built_in().into_iter().map(|s| s.model).collect();
        assert_eq!(models, ["Generic 100 mV/g IEPE", "Generic 10 mV/g IEPE"]);
    }
}
