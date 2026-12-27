//! Time waveform replication's pre-run checks: whether the error can reach the gate
//! at all, the full-level drive the identification predicts against its ceiling, and
//! what the module's own high-pass does to the waveform it was given.

use super::random::headroom_check;
use super::{rnd, words, Check, Severity};
use crate::twr::reference::HighpassFacts;
use serde_json::{json, Value};

/// What the checks read. `coverage` is the share of the reference's energy on the
/// lines the run corrects; `predicted_vpk` the peak of the full-level drive, where
/// the identification predicts one.
#[derive(Debug, Clone)]
pub struct TwrFacts {
    pub coverage: Option<f64>,
    pub band_hz: (f64, f64),
    pub gate_pct: f64,
    pub predicted_vpk: Option<f64>,
    pub ceiling_vpk: f64,
    /// The run steps its levels by itself, and so checks the full level before it plays.
    pub auto: bool,
    /// The high-pass as the run applies it; `None` where the engine does not say.
    pub highpass: Option<HighpassFacts>,
}

pub fn checks(f: &TwrFacts) -> Vec<Check> {
    let mut out = Vec::new();
    if let Some(coverage) = f.coverage {
        out.push(error_floor(coverage, f.band_hz, f.gate_pct));
    }
    if let Some(predicted) = f.predicted_vpk {
        out.push(headroom(predicted, f.ceiling_vpk, f.auto));
    }
    if let Some(facts) = &f.highpass {
        out.push(highpass(facts));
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

/// The high-pass is not in the error a play is judged by, which is against the
/// filtered waveform, so what it took out is said here.
fn highpass(f: &HighpassFacts) -> Check {
    let mut values = f.to_json();
    if let Value::Object(m) = &mut values {
        m.remove("message");
    }
    Check::new(
        "reference_highpass",
        if f.is_large() {
            Severity::Warning
        } else {
            Severity::Info
        },
        f.message(),
        values,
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
            highpass: None,
        }
    }

    #[test]
    fn what_the_high_pass_changes_is_said_with_its_numbers() {
        use crate::twr::reference::already_highpassed;
        use hertzforge_twr::ReferenceWaveform;
        let sine = |hz: f64| -> Vec<f64> {
            (0..4096)
                .map(|i| (std::f64::consts::TAU * hz * i as f64 / 1024.0).sin())
                .collect()
        };
        let stated = |samples: Vec<f64>, corner: f64, already_hz: Option<f64>| {
            let w = ReferenceWaveform::from_samples("w", 1024.0, samples).unwrap();
            let (played, effect) = w.highpass_measured(corner).unwrap();
            assert_eq!(played, w.highpass(corner).unwrap());
            highpass(&HighpassFacts {
                effect: Some(effect),
                units: "g".into(),
                besides: vec![],
                already_hz,
            })
        };
        // half of it under the corner
        let low: Vec<f64> = (sine(1.0).iter().zip(sine(100.0)))
            .map(|(a, b)| a + b)
            .collect();
        let found = stated(low, 5.0, None);
        assert!(found.is_warning());
        assert!(found.message.contains("high-pass at 5 Hz"));
        assert!(found.message.contains("its rms from 1 g to 0.7"));
        assert!(found.message.contains("Clearing the drift high-pass"));
        assert!(found.values["peak"][1].as_f64() < found.values["peak"][0].as_f64());
        // none of it, easing in and out as an issued waveform does (one that starts at once
        // gains peak from the filter's own start)
        let eased = (sine(200.0).iter().enumerate())
            .map(|(i, v)| v * (std::f64::consts::PI * i as f64 / 4096.0).sin().powi(2))
            .collect();
        let found = stated(eased, 5.0, None);
        assert!(!found.is_warning());
        assert!(found.message.contains("changes neither its peak"));
        // filtered by its own derivation, TWR's off
        let name = "Road, Rev A";
        let notes =
            "mine\nThe waveform \"Road, Rev A\" was high-pass filtered at 10 Hz by Specify.";
        assert_eq!(already_highpassed(notes, name), Some(10.0));
        assert_eq!(already_highpassed(notes, "Another"), None);
        let found = highpass(&HighpassFacts {
            effect: None,
            units: "g".into(),
            besides: vec![],
            already_hz: Some(10.0),
        });
        assert!(!found.is_warning());
        assert!(
            found.message.contains("filtered at 10 Hz before")
                && found.message.contains("changes nothing")
        );
        assert!(found.values["peak"].is_null());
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
