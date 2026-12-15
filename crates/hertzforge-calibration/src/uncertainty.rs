//! The uncertainty of one calibration point, and the decision it supports.
//!
//! Each contribution is kept as it was stated (a maker's ± accuracy, a
//! resolution step, a spread of repeated readings) together with how it is
//! turned into a standard uncertainty, so the record shows the whole budget and
//! a reader can redo it. The terms combine root-sum-square and are expanded by
//! the coverage factor k (2, about 95 %).
//!
//! A maker's accuracy figure is read as the half-width of a rectangular
//! distribution (a/√3), the usual reading of a specification that states no
//! confidence level. A figure stated at a confidence level is given with its own
//! k and divided by it.
//!
//! The decision rule follows the common practice for statements of conformance:
//! where the test uncertainty ratio (TUR, the tolerance half-width over the
//! expanded uncertainty) is at least the rule's threshold (4), a point passes
//! when its error is inside the tolerance. Below the threshold the acceptance
//! limits are pulled in by the expanded uncertainty (a guard band), and a point
//! whose error lies within U of a limit is a conditional pass or a conditional
//! fail, never a plain one.

use serde::{Deserialize, Serialize};

/// How a stated figure becomes a standard uncertainty.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case", tag = "kind")]
pub enum Distribution {
    /// A ± half-width with no stated confidence: divided by √3.
    Rectangular,
    /// A figure stated at coverage factor `k`: divided by k.
    Normal { k: f64 },
    /// Already a standard uncertainty (a standard deviation of the mean).
    Standard,
}

/// One contribution to a point's uncertainty.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Term {
    /// What it is, in words ("reference meter, 1-year specification").
    pub name: String,
    /// The figure as stated, in the point's unit.
    pub value: f64,
    pub distribution: Distribution,
}

impl Term {
    pub fn rectangular(name: &str, half_width: f64) -> Term {
        Term {
            name: name.into(),
            value: half_width.abs(),
            distribution: Distribution::Rectangular,
        }
    }

    /// The standard deviation of the mean of `samples` (a Type A term), or
    /// `None` with fewer than two samples.
    pub fn spread_of_mean(name: &str, samples: &[f64]) -> Option<Term> {
        let n = samples.len();
        if n < 2 {
            return None;
        }
        let mean = samples.iter().sum::<f64>() / n as f64;
        let var = samples.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / (n - 1) as f64;
        Some(Term {
            name: name.into(),
            value: (var / n as f64).sqrt(),
            distribution: Distribution::Standard,
        })
    }

    /// A digital step of `step`: a rectangular term of half the step.
    pub fn resolution(name: &str, step: f64) -> Term {
        Term::rectangular(name, step.abs() / 2.0)
    }

    pub fn standard(&self) -> f64 {
        match self.distribution {
            Distribution::Rectangular => self.value / 3f64.sqrt(),
            Distribution::Normal { k } => self.value / k,
            Distribution::Standard => self.value,
        }
    }
}

/// The combined standard uncertainty of `terms`.
pub fn combined(terms: &[Term]) -> f64 {
    terms
        .iter()
        .map(|t| t.standard().powi(2))
        .sum::<f64>()
        .sqrt()
}

/// How a point is judged.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecisionRule {
    /// The coverage factor the expanded uncertainty is taken at.
    pub coverage_k: f64,
    /// Below this TUR the acceptance limits are guard-banded by U.
    pub guard_band_below_tur: f64,
}

impl Default for DecisionRule {
    fn default() -> Self {
        DecisionRule {
            coverage_k: 2.0,
            guard_band_below_tur: 4.0,
        }
    }
}

impl DecisionRule {
    pub fn expanded(&self, terms: &[Term]) -> f64 {
        self.coverage_k * combined(terms)
    }

    /// The rule in words, as the record states it.
    pub fn words(&self) -> String {
        format!(
            "Expanded uncertainty at k = {}. A point with a test uncertainty ratio of {}:1 or more \
             passes when its error is inside the tolerance. Below that, the acceptance limits are \
             pulled in by the expanded uncertainty, and an error within it of a limit is reported \
             as a conditional pass or a conditional fail.",
            self.coverage_k, self.guard_band_below_tur
        )
    }
}

/// The limits on a point's error.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Tolerance {
    pub lower: f64,
    pub upper: f64,
    /// Where the limits come from (the specification line, or "entered by the
    /// operator").
    pub source: String,
}

impl Tolerance {
    pub fn symmetric(half_width: f64, source: &str) -> Tolerance {
        Tolerance {
            lower: -half_width.abs(),
            upper: half_width.abs(),
            source: source.into(),
        }
    }
}

/// A point's result.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Verdict {
    Pass,
    Fail,
    /// Inside the tolerance but within the guard band of a limit.
    ConditionalPass,
    /// Outside the tolerance but within the guard band of a limit.
    ConditionalFail,
    /// Measured and reported, with no tolerance to judge it against.
    Indication,
}

impl Verdict {
    /// The result in words, as a certificate prints it.
    pub fn words(self) -> &'static str {
        match self {
            Verdict::Pass => "pass",
            Verdict::Fail => "fail",
            Verdict::ConditionalPass => "conditional pass",
            Verdict::ConditionalFail => "conditional fail",
            Verdict::Indication => "indication only",
        }
    }

    /// Whether a station may count this point as in tolerance.
    pub fn is_pass(self) -> bool {
        matches!(self, Verdict::Pass | Verdict::ConditionalPass)
    }
}

/// The test uncertainty ratio: the tolerance half-width over the expanded
/// uncertainty. Infinite when the uncertainty is zero.
pub fn tur(tol: &Tolerance, expanded: f64) -> f64 {
    let half = (tol.upper - tol.lower) / 2.0;
    if expanded == 0.0 {
        f64::INFINITY
    } else {
        half / expanded
    }
}

/// Judges an error against its tolerance under `rule`. Returns the verdict and
/// the TUR (`None` when there is no tolerance). Refuses a non-finite error or
/// uncertainty, or limits the wrong way round, rather than judging them.
pub fn judge(
    error: f64,
    tol: Option<&Tolerance>,
    expanded: f64,
    rule: &DecisionRule,
) -> Result<(Verdict, Option<f64>), String> {
    if !error.is_finite() {
        return Err(format!(
            "the error {error} is not a number that can be judged"
        ));
    }
    if !(expanded.is_finite() && expanded >= 0.0) {
        return Err(format!(
            "the expanded uncertainty {expanded} is not a number that can be judged"
        ));
    }
    let Some(tol) = tol else {
        return Ok((Verdict::Indication, None));
    };
    if !(tol.lower.is_finite() && tol.upper.is_finite() && tol.lower < tol.upper) {
        return Err(format!(
            "the tolerance [{}, {}] is not a range",
            tol.lower, tol.upper
        ));
    }
    let ratio = tur(tol, expanded);
    let inside = error >= tol.lower && error <= tol.upper;
    let verdict = if ratio >= rule.guard_band_below_tur {
        if inside {
            Verdict::Pass
        } else {
            Verdict::Fail
        }
    } else if error >= tol.lower + expanded && error <= tol.upper - expanded {
        Verdict::Pass
    } else if error < tol.lower - expanded || error > tol.upper + expanded {
        Verdict::Fail
    } else if inside {
        Verdict::ConditionalPass
    } else {
        Verdict::ConditionalFail
    };
    Ok((verdict, Some(ratio)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_rectangular_half_width_is_divided_by_root_three() {
        let t = Term::rectangular("spec", 3f64.sqrt());
        assert!((t.standard() - 1.0).abs() < 1e-15);
        assert!((combined(&[t.clone(), t]) - 2f64.sqrt()).abs() < 1e-15);
    }

    #[test]
    fn the_spread_of_the_mean_shrinks_with_the_count() {
        let a = Term::spread_of_mean("a", &[1.0, 3.0]).unwrap();
        assert!((a.standard() - 1.0).abs() < 1e-15, "s = √2, n = 2");
        assert!(Term::spread_of_mean("a", &[1.0]).is_none());
    }

    #[test]
    fn at_a_high_ratio_the_tolerance_is_the_acceptance_limit() {
        let tol = Tolerance::symmetric(1.0, "t");
        let rule = DecisionRule::default();
        assert_eq!(
            judge(0.99, Some(&tol), 0.1, &rule).unwrap(),
            (Verdict::Pass, Some(10.0))
        );
        assert_eq!(
            judge(1.01, Some(&tol), 0.1, &rule).unwrap().0,
            Verdict::Fail
        );
    }

    #[test]
    fn below_four_to_one_an_error_near_a_limit_is_conditional() {
        let tol = Tolerance::symmetric(1.0, "t");
        let rule = DecisionRule::default();
        // TUR 2: U = 0.5. Acceptance limits ±0.5; rejection beyond ±1.5.
        assert_eq!(
            judge(0.4, Some(&tol), 0.5, &rule).unwrap(),
            (Verdict::Pass, Some(2.0))
        );
        assert_eq!(
            judge(0.9, Some(&tol), 0.5, &rule).unwrap().0,
            Verdict::ConditionalPass
        );
        assert_eq!(
            judge(-1.2, Some(&tol), 0.5, &rule).unwrap().0,
            Verdict::ConditionalFail
        );
        assert_eq!(judge(1.6, Some(&tol), 0.5, &rule).unwrap().0, Verdict::Fail);
    }

    #[test]
    fn with_no_tolerance_a_point_is_an_indication_and_never_a_pass() {
        let (v, ratio) = judge(0.0, None, 0.1, &DecisionRule::default()).unwrap();
        assert_eq!(v, Verdict::Indication);
        assert!(!v.is_pass());
        assert_eq!(ratio, None);
    }

    #[test]
    fn what_cannot_be_judged_is_refused() {
        let tol = Tolerance::symmetric(1.0, "t");
        let rule = DecisionRule::default();
        assert!(judge(f64::NAN, Some(&tol), 0.1, &rule).is_err());
        assert!(judge(0.0, Some(&tol), f64::INFINITY, &rule).is_err());
        let backwards = Tolerance {
            lower: 1.0,
            upper: -1.0,
            source: "t".into(),
        };
        assert!(judge(0.0, Some(&backwards), 0.1, &rule).is_err());
    }
}
