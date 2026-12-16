//! The accelerometer in the reference seat.
//!
//! Any accelerometer can be the reference; the comparison's arithmetic is the
//! same for all of them. What the module needs about it is its sensitivity
//! (one value, or a table across frequency), the uncertainty of that
//! sensitivity (one figure, or one per table point), and its calibration and
//! due dates, entered from the gauge's own certificate or card, or taken from a
//! record this module made earlier.
//!
//! A table is read between its points by linear interpolation on a logarithmic
//! frequency axis, the way a calibration table across third-octave points is
//! plotted, and is never extended past its first or last point: a sensitivity
//! there is not known. One value is the sensitivity at its stated frequency and
//! applies across the band; away from that frequency the budget adds the
//! gauge's frequency-response tolerance ([`crate::sensor::budget`]).

use crate::date::Date;
use crate::record::check_record_id;
use crate::uncertainty::{Distribution, Term};
use serde::{Deserialize, Serialize};

/// What the reference's own calibration is, which names the result.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ReferenceClass {
    /// A comparison standard with an accredited calibration across the band.
    ReferenceStandard,
    /// An ordinary accelerometer with a current calibration certificate or
    /// card, usually one sensitivity at one frequency with a tolerance.
    CalibratedGauge,
    /// A gauge whose sensitivity was set by an earlier Hertzforge comparison.
    Working,
}

impl ReferenceClass {
    /// What a comparison against this class of reference is called.
    pub fn kind(self) -> super::record::Kind {
        match self {
            ReferenceClass::ReferenceStandard => super::record::Kind::Calibration,
            ReferenceClass::CalibratedGauge | ReferenceClass::Working => super::record::Kind::Check,
        }
    }
}

/// An uncertainty as a certificate or card states it, in percent of the
/// sensitivity, with how it becomes a standard uncertainty: a tolerance with no
/// confidence level is a rectangular half-width, and an expanded uncertainty is
/// given with its coverage factor.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StatedUncertainty {
    pub pct: f64,
    pub distribution: Distribution,
}

impl StatedUncertainty {
    /// The figure as a budget term named `name`.
    pub fn term(&self, name: &str) -> Term {
        Term {
            name: name.into(),
            value: self.pct,
            distribution: self.distribution,
        }
    }

    fn check(&self) -> Result<(), String> {
        if !(self.pct.is_finite() && self.pct > 0.0) {
            return Err(format!(
                "an uncertainty of {} % is not a statement; enter the figure the certificate gives",
                self.pct
            ));
        }
        if let Distribution::Normal { k } = self.distribution {
            if !(k.is_finite() && k > 0.0) {
                return Err(format!("a coverage factor of {k} is not a number"));
            }
        }
        Ok(())
    }
}

/// One point of the reference's sensitivity.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SensitivityPoint {
    pub hz: f64,
    pub mv_per_g: f64,
    /// The phase of the reference's output relative to its motion, degrees,
    /// where the certificate states it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub phase_deg: Option<f64>,
    /// This point's own uncertainty, where the certificate gives one per point.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub uncertainty: Option<StatedUncertainty>,
}

/// The reference as the comparison uses it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReferenceGauge {
    #[serde(default)]
    pub make: String,
    pub model: String,
    #[serde(default)]
    pub serial: String,
    pub reference_class: ReferenceClass,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub certificate: String,
    /// Its own calibration, as entered. Absent when it was not entered: the
    /// record is then not traceable, and says so.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub calibrated_on: Option<Date>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub due_on: Option<Date>,
    /// One point is one value, applied across the band. More points are a
    /// table, in rising frequency.
    pub sensitivity: Vec<SensitivityPoint>,
    /// The uncertainty of every point that does not state its own.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub uncertainty: Option<StatedUncertainty>,
    /// The model specification file its frequency response is taken from,
    /// where there is one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub spec: Option<String>,
    /// Its frequency-response tolerance away from its one calibration
    /// frequency, ± percent, as entered by the operator, for a gauge with no
    /// specification file.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub response_pct: Option<f64>,
    /// For a working reference: the id of the sensor calibration record its
    /// sensitivity came from.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_record: Option<String>,
}

/// The reference's sensitivity at one frequency.
#[derive(Debug, Clone, PartialEq)]
pub struct ReferenceAt {
    pub hz: f64,
    pub mv_per_g: f64,
    /// Present when the certificate states the phase at the points around
    /// `hz`.
    pub phase_deg: Option<f64>,
    pub uncertainty: StatedUncertainty,
    /// The one calibration frequency of a reference with one value, when `hz`
    /// is not it: the sensitivity there is an assumption the budget must cover.
    pub away_from_hz: Option<f64>,
}

/// Two frequencies this close are one.
fn same_hz(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-9 * a.abs().max(b.abs())
}

impl ReferenceGauge {
    /// Refuses an entry that cannot be used one way.
    pub fn check(&self) -> Result<(), String> {
        let who = format!("reference {} {}", self.model, self.serial);
        let who = who.trim_end();
        if self.model.trim().is_empty() {
            return Err("reference: the model is blank".into());
        }
        if self.sensitivity.is_empty() {
            return Err(format!("{who}: no sensitivity"));
        }
        let mut last = 0.0;
        for (i, p) in self.sensitivity.iter().enumerate() {
            let at = format!("{who}, sensitivity point {}", i + 1);
            if !(p.hz.is_finite() && p.hz > 0.0) {
                return Err(format!("{at}: the frequency {} is not a frequency", p.hz));
            }
            if p.hz <= last || same_hz(p.hz, last) {
                return Err(format!(
                    "{at}: {} Hz does not follow {last} Hz; a table is in rising frequency, once each",
                    p.hz
                ));
            }
            last = p.hz;
            if !(p.mv_per_g.is_finite() && p.mv_per_g > 0.0) {
                return Err(format!(
                    "{at}: a sensitivity of {} mV/g is not a sensitivity",
                    p.mv_per_g
                ));
            }
            if p.phase_deg.is_some_and(|d| !d.is_finite()) {
                return Err(format!("{at}: the phase is not a number"));
            }
            match p.uncertainty.as_ref().or(self.uncertainty.as_ref()) {
                None => {
                    return Err(format!(
                        "{at}: no uncertainty; enter the certificate's figure for the point or for the table"
                    ))
                }
                Some(u) => u.check().map_err(|e| format!("{at}: {e}"))?,
            }
        }
        if let Some(u) = &self.uncertainty {
            u.check().map_err(|e| format!("{who}: {e}"))?;
        }
        if self
            .response_pct
            .is_some_and(|v| !(v.is_finite() && v > 0.0))
        {
            return Err(format!(
                "{who}: a frequency-response tolerance must be a positive percentage"
            ));
        }
        match (self.reference_class, &self.source_record) {
            (ReferenceClass::Working, None) => {
                return Err(format!(
                    "{who}: a working reference names the record its sensitivity came from"
                ))
            }
            (ReferenceClass::Working, Some(id)) => {
                check_record_id(id).map_err(|e| format!("{who}: {e}"))?
            }
            (_, Some(_)) => {
                return Err(format!(
                    "{who}: only a working reference names a source record; this one's sensitivity is from its certificate"
                ))
            }
            (_, None) => {}
        }
        Ok(())
    }

    /// The sensitivity at `hz`, with its phase and uncertainty. A table is
    /// interpolated linearly in log frequency between the points around `hz`;
    /// the uncertainty there is the larger of theirs. A frequency outside the
    /// table is refused. One value answers every frequency, and says when `hz`
    /// is away from the frequency it was calibrated at.
    pub fn at(&self, hz: f64) -> Result<ReferenceAt, String> {
        if !(hz.is_finite() && hz > 0.0) {
            return Err(format!("{hz} Hz is not a frequency"));
        }
        let u_of = |p: &SensitivityPoint| -> Result<StatedUncertainty, String> {
            p.uncertainty
                .or(self.uncertainty)
                .ok_or_else(|| format!("the reference {} states no uncertainty", self.model))
        };
        let first = self
            .sensitivity
            .first()
            .ok_or_else(|| format!("the reference {} has no sensitivity", self.model))?;
        if self.sensitivity.len() == 1 {
            return Ok(ReferenceAt {
                hz,
                mv_per_g: first.mv_per_g,
                phase_deg: first.phase_deg,
                uncertainty: u_of(first)?,
                away_from_hz: (!same_hz(hz, first.hz)).then_some(first.hz),
            });
        }
        let last = self.sensitivity.last().expect("not empty");
        if let Some(p) = self.sensitivity.iter().find(|p| same_hz(p.hz, hz)) {
            return Ok(ReferenceAt {
                hz,
                mv_per_g: p.mv_per_g,
                phase_deg: p.phase_deg,
                uncertainty: u_of(p)?,
                away_from_hz: None,
            });
        }
        if hz < first.hz || hz > last.hz {
            return Err(format!(
                "{hz} Hz is outside the reference {}'s table, {} to {} Hz; a sensitivity there is not known",
                self.model, first.hz, last.hz
            ));
        }
        let i = self
            .sensitivity
            .windows(2)
            .position(|w| w[0].hz < hz && hz < w[1].hz)
            .expect("inside the table and not on a point");
        let (a, b) = (&self.sensitivity[i], &self.sensitivity[i + 1]);
        let t = (hz.ln() - a.hz.ln()) / (b.hz.ln() - a.hz.ln());
        let lerp = |x: f64, y: f64| x + t * (y - x);
        let (ua, ub) = (u_of(a)?, u_of(b)?);
        let larger = |x: StatedUncertainty, y: StatedUncertainty| {
            let s = |u: StatedUncertainty| u.term("").standard();
            if s(y) > s(x) {
                y
            } else {
                x
            }
        };
        Ok(ReferenceAt {
            hz,
            mv_per_g: lerp(a.mv_per_g, b.mv_per_g),
            phase_deg: a.phase_deg.zip(b.phase_deg).map(|(x, y)| lerp(x, y)),
            uncertainty: larger(ua, ub),
            away_from_hz: None,
        })
    }

    /// Why the reference does not make a record traceable on `date`, or `None`
    /// when it does.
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

#[cfg(test)]
mod tests {
    use super::*;

    fn point(hz: f64, mv: f64) -> SensitivityPoint {
        SensitivityPoint {
            hz,
            mv_per_g: mv,
            phase_deg: None,
            uncertainty: None,
        }
    }

    fn gauge(points: Vec<SensitivityPoint>) -> ReferenceGauge {
        ReferenceGauge {
            make: String::new(),
            model: "m".into(),
            serial: "s".into(),
            reference_class: ReferenceClass::ReferenceStandard,
            certificate: String::new(),
            calibrated_on: None,
            due_on: None,
            sensitivity: points,
            uncertainty: Some(StatedUncertainty {
                pct: 1.0,
                distribution: Distribution::Normal { k: 2.0 },
            }),
            spec: None,
            response_pct: None,
            source_record: None,
        }
    }

    #[test]
    fn a_table_is_interpolated_on_log_frequency() {
        let g = gauge(vec![point(10.0, 100.0), point(1000.0, 110.0)]);
        g.check().unwrap();
        // 100 Hz is halfway between 10 and 1000 Hz on a log axis.
        assert!((g.at(100.0).unwrap().mv_per_g - 105.0).abs() < 1e-12);
        // 31.6 Hz is a quarter of the way.
        assert!((g.at(10f64.powf(1.5)).unwrap().mv_per_g - 102.5).abs() < 1e-12);
        assert_eq!(g.at(1000.0).unwrap().mv_per_g, 110.0);
        assert_eq!(g.at(10.0).unwrap().away_from_hz, None);
    }

    #[test]
    fn a_table_is_not_extended_past_its_ends() {
        let g = gauge(vec![point(10.0, 100.0), point(1000.0, 110.0)]);
        assert!(g.at(9.99).unwrap_err().contains("outside"));
        assert!(g.at(1000.01).unwrap_err().contains("outside"));
    }

    #[test]
    fn one_value_answers_every_frequency_and_says_when_it_is_away() {
        let g = gauge(vec![point(100.0, 101.3)]);
        let at = g.at(5000.0).unwrap();
        assert_eq!(at.mv_per_g, 101.3);
        assert_eq!(at.away_from_hz, Some(100.0));
        assert_eq!(g.at(100.0).unwrap().away_from_hz, None);
    }

    #[test]
    fn phase_is_interpolated_only_where_both_points_state_it() {
        let mut g = gauge(vec![point(10.0, 100.0), point(1000.0, 100.0)]);
        g.sensitivity[0].phase_deg = Some(-1.0);
        assert_eq!(g.at(100.0).unwrap().phase_deg, None);
        g.sensitivity[1].phase_deg = Some(-3.0);
        assert!((g.at(100.0).unwrap().phase_deg.unwrap() + 2.0).abs() < 1e-12);
    }

    #[test]
    fn between_points_the_larger_uncertainty_stands() {
        let mut g = gauge(vec![point(10.0, 100.0), point(1000.0, 100.0)]);
        g.sensitivity[1].uncertainty = Some(StatedUncertainty {
            pct: 3.0,
            distribution: Distribution::Normal { k: 2.0 },
        });
        assert_eq!(g.at(100.0).unwrap().uncertainty.pct, 3.0);
        assert_eq!(g.at(10.0).unwrap().uncertainty.pct, 1.0);
    }

    #[test]
    fn a_table_that_cannot_be_read_one_way_is_refused() {
        let g = gauge(vec![point(1000.0, 100.0), point(10.0, 100.0)]);
        assert!(g.check().unwrap_err().contains("rising frequency"));
        let g = gauge(vec![point(10.0, 100.0), point(10.0, 101.0)]);
        assert!(g.check().is_err());
        let g = gauge(vec![point(10.0, 0.0)]);
        assert!(g.check().unwrap_err().contains("not a sensitivity"));
        let mut g = gauge(vec![point(10.0, 100.0)]);
        g.uncertainty = None;
        assert!(g.check().unwrap_err().contains("no uncertainty"));
    }

    #[test]
    fn a_working_reference_names_its_source_and_only_it_does() {
        let mut g = gauge(vec![point(100.0, 100.0)]);
        g.reference_class = ReferenceClass::Working;
        assert!(g.check().unwrap_err().contains("names the record"));
        g.source_record = Some("2026-12-01_sensor_R1".into());
        g.check().unwrap();
        g.reference_class = ReferenceClass::CalibratedGauge;
        assert!(g.check().unwrap_err().contains("only a working reference"));
    }

    #[test]
    fn an_out_of_date_reference_leaves_a_gap() {
        let mut g = gauge(vec![point(100.0, 100.0)]);
        let d = |s| Date::parse(s).unwrap();
        assert!(g.traceability_gap(d("2026-12-15")).is_some());
        g.calibrated_on = Some(d("2026-01-10"));
        g.due_on = Some(d("2026-12-14"));
        assert!(g
            .traceability_gap(d("2026-12-15"))
            .unwrap()
            .contains("was due"));
        assert_eq!(g.traceability_gap(d("2026-12-14")), None);
    }
}
