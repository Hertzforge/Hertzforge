//! The uncertainty of a comparison point, and its result.
//!
//! Every term is in percent of the sensitivity and is kept as it was stated,
//! with its distribution, so the record shows the whole budget (see
//! [`crate::uncertainty`]). The terms, in the order a budget lists them:
//!
//! 1. **The reference's sensitivity**, from its certificate, with the
//!    certificate's distribution. A card that gives only a tolerance is
//!    entered as a rectangular half-width.
//! 2. **The reference's frequency response**, for a reference with one value,
//!    at a frequency away from the one it was calibrated at: the gauge's
//!    published response limit there, from its specification file, else a
//!    figure the operator entered, as a rectangular half-width. With neither,
//!    the point is refused: the module does not invent a gauge's flatness.
//! 3. **Ratio noise**: the spread of the ratio over repeated blocks, as the
//!    standard deviation of their mean.
//! 4. **Channel match**: the station record's gain match figure, rectangular,
//!    when the channels were not swapped. When they were, the swap cancels the
//!    mismatch and the term is the swap's residual instead: what changes
//!    between the two connections, rectangular.
//! 5. **Repeatability over remounts**, where the sensor was remounted: the
//!    standard deviation of the sensitivities found at each mount. It is the
//!    spread of one mount, not of their mean, because the points across the
//!    band are measured in one mount.
//! 6. **Transverse motion**: the shaker's side motion as a fraction of its axial
//!    motion, times the larger of the two gauges' transverse sensitivities,
//!    rectangular.
//! 7. **Mounting relative motion**: the motion of one gauge relative to the
//!    other, entered for the stack, rectangular. It is zero only for a test
//!    sensor stacked on the reference's top face, and only with a statement
//!    that says so.
//! 8. **Resolution**: half the step of the ratio's last digit, rectangular.
//!
//! The terms combine root-sum-square and are expanded at the decision rule's
//! coverage factor. The sensitivity at the reference frequency is judged
//! against the model's tolerance on its nominal, and each other frequency's
//! deviation against the model's response limit there, under the same
//! decision rule as a station's points. A deviation carries the whole budget
//! of its point; the terms it shares with the reference-frequency point are
//! not taken out, so its uncertainty is not understated.

use super::record::{Arrangement, Mounting};
use super::reference::ReferenceGauge;
use super::spec::SensorSpec;
use crate::uncertainty::{judge, DecisionRule, Distribution, Term, Tolerance, Verdict};
use serde::{Deserialize, Serialize};

/// What the channel term of a point comes from.
#[derive(Debug, Clone, PartialEq)]
pub enum ChannelMatch {
    /// The two channels' gain match from the station calibration record in
    /// force, ± dB.
    Station { record_id: String, gain_db: f64 },
    /// The channels were swapped: the part of the mismatch the swap leaves,
    /// ± percent.
    Swap { residual_pct: f64 },
}

/// Everything a point's budget needs that does not change from point to point.
#[derive(Debug, Clone)]
pub struct BudgetInputs<'a> {
    pub reference: &'a ReferenceGauge,
    /// The reference model's specification, where there is one.
    pub reference_spec: Option<&'a SensorSpec>,
    pub channel: ChannelMatch,
    /// The shaker's side motion, percent of its axial motion.
    pub side_motion_pct: f64,
    /// The test sensor's and the reference's largest transverse sensitivity,
    /// percent, from their specifications or as entered.
    pub dut_transverse_pct: f64,
    pub reference_transverse_pct: f64,
    pub mounting: &'a Mounting,
    /// The step of the ratio's last digit, percent.
    pub resolution_pct: f64,
}

/// A point's result: its error, the tolerance it was judged against, its
/// budget, the expanded uncertainty, the TUR and the verdict. All in percent.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Judged {
    pub error_pct: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tolerance: Option<Tolerance>,
    pub terms: Vec<Term>,
    pub expanded_pct: f64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tur: Option<f64>,
    pub verdict: Verdict,
}

/// Judges `error_pct` against `tolerance` with the uncertainty of `terms`
/// under `rule`.
pub fn judge_point(
    error_pct: f64,
    tolerance: Option<Tolerance>,
    terms: Vec<Term>,
    rule: &DecisionRule,
) -> Result<Judged, String> {
    let expanded = rule.expanded(&terms);
    let (verdict, tur) = judge(error_pct, tolerance.as_ref(), expanded, rule)?;
    Ok(Judged {
        error_pct,
        tolerance,
        terms,
        expanded_pct: expanded,
        tur,
        verdict,
    })
}

fn pct_of_mean(values: &[f64]) -> Vec<f64> {
    let mean = values.iter().sum::<f64>() / values.len() as f64;
    values.iter().map(|v| (v / mean - 1.0) * 100.0).collect()
}

fn finite_nonneg(name: &str, v: f64) -> Result<(), String> {
    if v.is_finite() && v >= 0.0 {
        Ok(())
    } else {
        Err(format!("{name} of {v} % is not a figure a budget can use"))
    }
}

impl BudgetInputs<'_> {
    /// The budget of the point at `hz`. `blocks` are the ratio's magnitudes
    /// over repeated blocks (two or more); `remounts` the sensitivities found
    /// at each mount, empty when the sensor was not remounted.
    pub fn terms(&self, hz: f64, blocks: &[f64], remounts: &[f64]) -> Result<Vec<Term>, String> {
        let r = self.reference;
        let at = r.at(hz)?;
        let mut terms = vec![at.uncertainty.term(&format!(
            "reference sensitivity, {}",
            if r.certificate.is_empty() {
                format!("{} {}", r.model, r.serial)
            } else {
                format!("certificate {}", r.certificate)
            }
        ))];

        if let Some(cal_hz) = at.away_from_hz {
            if let (Some(spec), Some(named)) = (self.reference_spec, &r.spec) {
                if &spec.model != named {
                    return Err(format!(
                        "the reference names the specification {named:?}, and {:?} was given",
                        spec.model
                    ));
                }
            }
            let from_spec = self
                .reference_spec
                .and_then(|s| s.response_at(hz).map(|l| (s, l)));
            let term = match (from_spec, r.response_pct) {
                (Some((s, l)), _) => Term::rectangular(
                    &format!(
                        "reference frequency response away from {cal_hz} Hz, specification {}",
                        s.model
                    ),
                    l.half_width_pct(),
                ),
                (None, Some(pct)) => Term::rectangular(
                    &format!(
                        "reference frequency response away from {cal_hz} Hz, entered by the operator"
                    ),
                    pct,
                ),
                (None, None) => {
                    return Err(format!(
                        "the reference {} has one sensitivity, at {cal_hz} Hz, and nothing states its \
                         frequency response at {hz} Hz; give its specification file or enter its \
                         response tolerance",
                        r.model
                    ))
                }
            };
            terms.push(term);
        }

        if blocks.len() < 2 {
            return Err(format!(
                "the point at {hz} Hz has {} block(s); its noise needs two or more",
                blocks.len()
            ));
        }
        if blocks.iter().any(|b| !(b.is_finite() && *b > 0.0)) {
            return Err(format!(
                "the point at {hz} Hz has a block ratio that is not a positive number"
            ));
        }
        terms.push(
            Term::spread_of_mean(
                "ratio noise, spread of repeated blocks",
                &pct_of_mean(blocks),
            )
            .expect("two or more blocks"),
        );

        terms.push(match &self.channel {
            ChannelMatch::Station { record_id, gain_db } => {
                finite_nonneg("a channel gain match", *gain_db)?;
                Term::rectangular(
                    &format!("channel gain match, station record {record_id}"),
                    (10f64.powf(gain_db / 20.0) - 1.0) * 100.0,
                )
            }
            ChannelMatch::Swap { residual_pct } => {
                finite_nonneg("a channel swap residual", *residual_pct)?;
                Term::rectangular("channel swap residual", *residual_pct)
            }
        });

        if !remounts.is_empty() {
            if remounts.len() < 2 || remounts.iter().any(|s| !(s.is_finite() && *s > 0.0)) {
                return Err(
                    "remount repeatability needs two or more positive sensitivities".into(),
                );
            }
            let dev = pct_of_mean(remounts);
            let n = dev.len() as f64;
            let sd = (dev.iter().map(|d| d * d).sum::<f64>() / (n - 1.0)).sqrt();
            terms.push(Term {
                name: format!("repeatability over {} mounts", remounts.len()),
                value: sd,
                distribution: Distribution::Standard,
            });
        }

        finite_nonneg("a side motion", self.side_motion_pct)?;
        finite_nonneg("a transverse sensitivity", self.dut_transverse_pct)?;
        finite_nonneg("a transverse sensitivity", self.reference_transverse_pct)?;
        let transverse = self.dut_transverse_pct.max(self.reference_transverse_pct);
        terms.push(Term::rectangular(
            &format!(
                "transverse: side motion {} % × transverse sensitivity {} %",
                self.side_motion_pct, transverse
            ),
            self.side_motion_pct / 100.0 * transverse,
        ));

        self.mounting.check()?;
        terms.push(self.mounting.term());

        finite_nonneg("a resolution", self.resolution_pct)?;
        terms.push(Term::resolution("resolution", self.resolution_pct));
        Ok(terms)
    }
}

impl Mounting {
    /// The mounting's relative-motion term.
    pub fn term(&self) -> Term {
        match self.relative_motion_pct {
            Some(v) if v > 0.0 => Term::rectangular("mounting relative motion", v),
            _ => Term::rectangular(
                "mounting relative motion, none: stacked on the reference's top face",
                0.0,
            ),
        }
    }

    /// Refuses a mounting whose relative motion is not stated, or is stated as
    /// none where none cannot be claimed.
    pub fn check(&self) -> Result<(), String> {
        if let Some(v) = self.relative_motion_pct {
            finite_nonneg("a mounting relative motion", v)?;
        }
        if self.torque_nm.is_some_and(|t| !(t.is_finite() && t > 0.0)) {
            return Err("a mounting torque must be a positive number".into());
        }
        let none = self.relative_motion_pct.is_none_or(|v| v == 0.0);
        if none {
            if self.arrangement != Arrangement::StackedOnReference {
                return Err(
                    "a sensor not stacked on the reference's top face moves relative to it; \
                     enter the stack's relative motion"
                        .into(),
                );
            }
            if self.relative_motion_statement.trim().is_empty() {
                return Err(
                    "no relative motion is claimed for the stack; state why, or enter a figure"
                        .into(),
                );
            }
        }
        Ok(())
    }
}
