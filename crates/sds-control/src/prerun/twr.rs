//! Time waveform replication's pre-run checks: whether the error can reach the gate
//! at all, and the full-level drive the identification predicts against its ceiling.

use super::random::headroom_check;
use super::{rnd, words, Check, Severity};
use serde_json::json;

/// What the checks read. `coverage` is the share of the reference's energy on the
/// lines the run corrects; `predicted_vpk` the peak of the full-level drive, where
/// the identification predicts one.
#[derive(Debug, Clone, Copy)]
pub struct TwrFacts {
    pub coverage: Option<f64>,
    pub band_hz: (f64, f64),
    pub gate_pct: f64,
    pub predicted_vpk: Option<f64>,
    pub ceiling_vpk: f64,
    /// The run steps its levels by itself, and so checks the full level before it plays.
    pub auto: bool,
}

pub fn checks(f: &TwrFacts) -> Vec<Check> {
    let mut out = Vec::new();
    if let Some(coverage) = f.coverage {
        out.push(error_floor(coverage, f.band_hz, f.gate_pct));
    }
    if let Some(predicted) = f.predicted_vpk {
        out.push(headroom(predicted, f.ceiling_vpk, f.auto));
    }
    if out.is_empty() {
        out.push(super::none_apply("time waveform replication"));
    }
    out
}

/// The rms error no play can go under, percent: the energy the run never corrects.
pub fn error_floor_pct(coverage: f64) -> f64 {
    100.0 * (1.0 - coverage).max(0.0).sqrt()
}

/// The words for an error floor over the gate, at the setup and at the review alike.
pub fn floor_over_gate(coverage: f64, band_hz: (f64, f64), gate_pct: f64) -> String {
    format!(
        "{} % of the reference's energy is not on lines the run corrects ({} to {} Hz), so the \
         error cannot go under {} % and the gate is {} %: no play can pass. A correction band that \
         takes in more of the reference lowers it, inside an identification band as wide.",
        words(100.0 * (1.0 - coverage), 1),
        crate::protocol::num(band_hz.0),
        crate::protocol::num(band_hz.1),
        words(error_floor_pct(coverage), 1),
        words(gate_pct, 1),
    )
}

fn error_floor(coverage: f64, band_hz: (f64, f64), gate_pct: f64) -> Check {
    let floor = error_floor_pct(coverage);
    let over = floor > gate_pct;
    Check::new(
        "error_floor",
        if over {
            Severity::Warning
        } else {
            Severity::Info
        },
        if over {
            floor_over_gate(coverage, band_hz, gate_pct)
        } else {
            format!(
                "The run corrects {} % of the reference's energy, so the error can go down to \
                 {} %, under the gate of {} %.",
                words(100.0 * coverage, 1),
                words(floor, 1),
                words(gate_pct, 1),
            )
        },
        json!({
            "error_floor_pct": rnd(floor, 2),
            "gate_pct": rnd(gate_pct, 2),
            "coverage": rnd(coverage, 4),
            "band_hz": [rnd(band_hz.0, 3), rnd(band_hz.1, 3)],
        }),
    )
}

/// Random's finding, but a replication's ceiling holds nothing back: what is over it
/// is never played.
fn headroom(predicted: f64, ceiling: f64, auto: bool) -> Check {
    let mut check = headroom_check(predicted, ceiling, "V pk");
    if predicted > ceiling {
        check.message = format!(
            "The identification predicts a full-level drive of {} V pk, over the drive ceiling \
             of {} V pk. {} The ceiling is the one typed under Limits: raise it only if the \
             amplifier and the shaker take that drive. A lower reference scale needs less.",
            words(predicted, 2),
            words(ceiling, 2),
            if auto {
                "If you proceed, the run ends before it plays anything."
            } else {
                "The move to full level will be refused."
            }
        );
    }
    check
}

#[cfg(test)]
mod tests {
    use super::*;

    fn facts() -> TwrFacts {
        TwrFacts {
            coverage: Some(0.978),
            band_hz: (20.0, 500.0),
            gate_pct: 10.0,
            predicted_vpk: Some(8.884),
            ceiling_vpk: 5.0,
            auto: true,
        }
    }

    #[test]
    fn a_run_that_cannot_pass_or_cannot_play_is_a_warning_with_both_numbers() {
        let found = checks(&facts());
        assert!(found.iter().all(Check::is_warning));
        assert!(found[0].message.contains("14.8 %") && found[0].message.contains("10.0 %"));
        assert!(found[1].message.contains("8.88 V pk") && found[1].message.contains("5.00 V pk"));
        assert!(found[1].message.contains("before it plays anything"));
        let by_hand = checks(&TwrFacts {
            auto: false,
            ..facts()
        });
        assert!(by_hand[1].message.contains("will be refused"));
    }

    #[test]
    fn a_floor_under_the_gate_and_a_drive_under_the_ceiling_warn_of_nothing() {
        let found = checks(&TwrFacts {
            coverage: Some(0.995),
            predicted_vpk: Some(2.0),
            ..facts()
        });
        assert_eq!(found.len(), 2);
        assert!(!found.iter().any(Check::is_warning));
    }
}
