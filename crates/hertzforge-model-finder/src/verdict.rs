//! The verdict each step of the climb ends with.

use crate::config::VerdictBands;
use hertzforge_article_model::check::Resonance;
use hertzforge_article_model::header::Reading;

/// What a step was.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    /// Inside the band of the prediction at every control gauge.
    AsPredicted,
    /// The difference is at the resonances, in the direction the last step went and
    /// under the step's bounds.
    Smooth,
    /// Anything else. The run waits for a person.
    Abrupt,
}

/// Why a step is abrupt.
#[derive(Debug, Clone, PartialEq)]
pub enum Reason {
    /// The response departs away from the resonances at these control gauges.
    BroadChange {
        gauges: Vec<usize>,
    },
    /// The same at one gauge of several.
    OneGauge {
        gauge: usize,
    },
    ResonanceAppeared {
        f_hz: f64,
    },
    ResonanceGone {
        mode: u32,
        f_hz: f64,
    },
    /// A resonance moved further than a step may move it.
    ShiftOverBound {
        mode: u32,
        percent: f64,
    },
    /// A resonance's peak changed more than a step may change it.
    PeakOverBound {
        mode: u32,
        db: f64,
    },
    /// A resonance turned back from the way the last step moved it.
    TurnedBack {
        mode: u32,
        percent: f64,
    },
    CoherenceDropped {
        gauge: usize,
        from: f64,
        to: f64,
    },
}

/// What the verdict is given on.
pub struct Step<'a> {
    pub first: bool,
    pub band: (usize, usize),
    pub df_hz: f64,
    pub controls: usize,
    /// Measured over predicted at each control, `[band line, control]`, dB; NaN on a
    /// line too near the noise floor to say.
    pub error_db: &'a [f64],
    /// The model after the step against the one before it.
    pub reading: &'a Reading,
    /// The resonances before the step.
    pub resonances: &'a [Resonance],
    /// Which way each resonance last moved, by mode: -1, 0 or 1.
    pub last_way: &'a [(u32, i8)],
    /// Each gauge's median coherence before and after.
    pub coherence: (&'a [f64], &'a [f64]),
}

/// The verdict, what it rests on, and whether a half step should come next.
#[derive(Debug, Clone, PartialEq)]
pub struct StepVerdict {
    pub verdict: Verdict,
    pub reasons: Vec<Reason>,
    /// The rms of measured over predicted over the band at each control, dB.
    pub error_rms_db: Vec<f64>,
    /// The same over the lines away from every resonance.
    pub away_rms_db: Vec<f64>,
    /// The largest change as a share of its bound.
    pub share_of_bound: f64,
    pub half_step: bool,
}

/// Fewer lines than this are no ground to judge a gauge on.
const LEAST_LINES: usize = 8;

fn rms(values: impl Iterator<Item = f64>) -> Option<f64> {
    let (mut n, mut sum) = (0usize, 0.0);
    for v in values.filter(|v| v.is_finite()) {
        n += 1;
        sum += v * v;
    }
    (n >= LEAST_LINES).then(|| (sum / n as f64).sqrt())
}

/// Give the verdict on a step.
pub fn judge(step: &Step<'_>, bands: &VerdictBands) -> StepVerdict {
    let many = if step.first {
        bands.first_multiple
    } else {
        1.0
    };
    let (shift_bound, peak_bound) = (many * bands.smooth_shift, many * bands.smooth_peak_db);
    let lines = step.band.1 - step.band.0;
    let moved = |mode: u32| {
        step.reading
            .resonance_shifts
            .iter()
            .find(|s| s.mode == mode)
    };
    // The ground a resonance holds before and after: as far as a step may move it, or
    // three half-power widths.
    let near: Vec<bool> = (0..lines)
        .map(|l| {
            let f = (step.band.0 + l) as f64 * step.df_hz;
            step.resonances.iter().any(|r| {
                let after = moved(r.mode).map_or(r.f_hz, |s| s.f_after_hz);
                let zeta = moved(r.mode)
                    .and_then(|s| s.damping_after)
                    .map_or(r.damping_ratio, |z| z.max(r.damping_ratio));
                let reach = r.f_hz * (6.0 * zeta).max(shift_bound);
                f >= r.f_hz.min(after) - reach && f <= r.f_hz.max(after) + reach
            })
        })
        .collect();
    let at = |c: usize, away: bool| {
        let one = (0..lines).filter(|&l| !(away && near[l]));
        rms(one.map(|l| step.error_db[l * step.controls + c]))
    };
    let error_rms_db: Vec<f64> = (0..step.controls)
        .map(|c| at(c, false).unwrap_or(f64::INFINITY))
        .collect();
    let away_rms_db: Vec<f64> = (0..step.controls)
        .map(|c| at(c, true).unwrap_or(0.0))
        .collect();

    let mut reasons = Vec::new();
    for g in 0..step.coherence.0.len() {
        let (from, to) = (step.coherence.0[g], step.coherence.1[g]);
        if from - to > bands.coherence_drop {
            reasons.push(Reason::CoherenceDropped { gauge: g, from, to });
        }
    }
    let share = |s: &hertzforge_article_model::header::ResonanceShift| {
        let shift = s.shift_percent.abs() / 100.0 / shift_bound;
        shift.max(s.peak_change_db.unwrap_or(0.0).abs() / peak_bound)
    };
    let counted = |s: &&hertzforge_article_model::header::ResonanceShift| s.moved == Some(true);
    let shifts = &step.reading.resonance_shifts;
    let share_of_bound = shifts.iter().filter(counted).map(share).fold(0.0, f64::max);

    let inside = error_rms_db.iter().all(|e| *e <= bands.as_predicted_db);
    if !(inside && reasons.is_empty()) {
        for r in &step.reading.resonances_appeared {
            reasons.push(Reason::ResonanceAppeared { f_hz: r.f_hz });
        }
        for r in &step.reading.resonances_gone {
            reasons.push(Reason::ResonanceGone {
                mode: r.mode,
                f_hz: r.f_hz,
            });
        }
        for s in shifts.iter().filter(counted) {
            let percent = s.shift_percent;
            if percent.abs() / 100.0 > shift_bound {
                reasons.push(Reason::ShiftOverBound {
                    mode: s.mode,
                    percent,
                });
            }
            let way = step.last_way.iter().find(|(m, _)| *m == s.mode);
            let back = way.is_some_and(|(_, w)| f64::from(*w) * percent < 0.0);
            if back && !step.first {
                reasons.push(Reason::TurnedBack {
                    mode: s.mode,
                    percent,
                });
            }
        }
        for s in shifts {
            if let Some(db) = s.peak_change_db.filter(|db| db.abs() > peak_bound) {
                reasons.push(Reason::PeakOverBound { mode: s.mode, db });
            }
        }
        let band = many * bands.as_predicted_db;
        let out: Vec<usize> = (0..step.controls)
            .filter(|&c| away_rms_db[c] > band || error_rms_db[c].is_infinite())
            .collect();
        match out[..] {
            [] => {}
            [gauge] if step.controls > 1 => reasons.push(Reason::OneGauge { gauge }),
            _ => reasons.push(Reason::BroadChange { gauges: out }),
        }
    }
    let verdict = match (reasons.is_empty(), inside) {
        (false, _) => Verdict::Abrupt,
        (true, true) => Verdict::AsPredicted,
        (true, false) => Verdict::Smooth,
    };
    StepVerdict {
        verdict,
        reasons,
        error_rms_db,
        away_rms_db,
        share_of_bound,
        half_step: verdict == Verdict::Smooth && share_of_bound > bands.half_step_share,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_article_model::header::{ResonanceAppeared, ResonanceShift, ThirdOctave};

    const LINES: usize = 400;

    fn mode() -> [Resonance; 1] {
        [Resonance {
            mode: 1,
            f_hz: 200.0,
            damping_ratio: 0.01,
        }]
    }

    fn reading(percent: f64) -> Reading {
        Reading {
            method: "test".into(),
            whole_band_median: 0.01,
            worst_third_octave: ThirdOctave {
                center_hz: 200.0,
                value: 0.01,
            },
            resonance_shifts: vec![ResonanceShift {
                mode: 1,
                f_before_hz: 200.0,
                f_after_hz: 200.0 * (1.0 + percent / 100.0),
                shift_percent: percent,
                shift_bandwidths: percent / 2.0,
                peak_change_db: Some(-0.5),
                damping_before: Some(0.01),
                damping_after: Some(0.011),
                moved: Some(percent.abs() > 0.1),
            }],
            resonances_appeared: Vec::new(),
            resonances_gone: Vec::new(),
            significant_line_fraction: 0.1,
        }
    }

    /// Two controls: an error of `at` dB within 10 Hz of the resonance, `away` elsewhere
    /// at the first and `other` at the second.
    fn given(first: bool, percent: f64, at: f64, away: f64, other: f64, way: i8) -> StepVerdict {
        let errors: Vec<f64> = (0..LINES)
            .flat_map(|l| {
                let f = (l + 1) as f64;
                if (f - 200.0).abs() < 10.0 {
                    [at, at]
                } else {
                    [away, other]
                }
            })
            .collect();
        judge(
            &Step {
                first,
                band: (1, LINES + 1),
                df_hz: 1.0,
                controls: 2,
                error_db: &errors,
                reading: &reading(percent),
                resonances: &mode(),
                last_way: &[(1, way)],
                coherence: (&[0.99, 0.99], &[0.98, 0.98]),
            },
            &VerdictBands::default(),
        )
    }

    #[test]
    fn a_step_inside_the_band_is_as_predicted() {
        let v = given(false, 0.05, 0.5, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::AsPredicted, "{v:?}");
    }

    #[test]
    fn a_change_at_the_resonance_the_same_way_is_smooth_and_a_large_one_asks_for_a_half_step() {
        let v = given(false, -0.8, 9.0, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::Smooth, "{v:?}");
        assert!(!v.half_step);
        let v = given(false, -1.5, 9.0, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::Smooth, "{v:?}");
        assert!(v.half_step);
    }

    #[test]
    fn everything_else_is_abrupt() {
        let v = given(false, -2.5, 9.0, 0.5, 0.5, -1);
        assert!(
            matches!(v.reasons[..], [Reason::ShiftOverBound { .. }]),
            "{v:?}"
        );
        let v = given(false, 1.0, 9.0, 0.5, 0.5, -1);
        assert!(
            matches!(v.reasons[..], [Reason::TurnedBack { .. }]),
            "{v:?}"
        );
        let v = given(false, 0.0, 0.5, 3.0, 3.0, 0);
        assert!(
            matches!(v.reasons[..], [Reason::BroadChange { .. }]),
            "{v:?}"
        );
        let v = given(false, 0.0, 0.5, 0.5, 3.0, 0);
        assert_eq!(v.reasons, vec![Reason::OneGauge { gauge: 1 }]);
        for v in [
            given(false, -2.5, 9.0, 0.5, 0.5, -1),
            given(false, 0.0, 0.5, 0.5, 3.0, 0),
        ] {
            assert_eq!(v.verdict, Verdict::Abrupt);
        }
    }

    #[test]
    fn the_first_burst_has_a_wider_bound_and_no_direction() {
        let v = given(true, 3.5, 9.0, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::Smooth, "{v:?}");
        let v = given(true, 4.5, 9.0, 0.5, 0.5, 0);
        assert_eq!(v.verdict, Verdict::Abrupt, "{v:?}");
    }

    #[test]
    fn a_resonance_that_appears_and_a_coherence_that_drops_are_abrupt() {
        let errors = vec![2.0; LINES];
        let mut r = reading(0.0);
        r.resonances_appeared.push(ResonanceAppeared {
            f_hz: 90.0,
            damping_ratio: None,
        });
        let with = |reading: &Reading, errors: &[f64], after: &[f64]| {
            judge(
                &Step {
                    first: true,
                    band: (1, LINES + 1),
                    df_hz: 1.0,
                    controls: 1,
                    error_db: errors,
                    reading,
                    resonances: &mode(),
                    last_way: &[],
                    coherence: (&[0.99], after),
                },
                &VerdictBands::default(),
            )
        };
        let v = with(&r, &errors, &[0.99]);
        assert_eq!(v.reasons, vec![Reason::ResonanceAppeared { f_hz: 90.0 }]);
        // Coherence is judged however good the prediction was.
        let v = with(&reading(0.0), &vec![0.1; LINES], &[0.6]);
        assert!(
            matches!(v.reasons[..], [Reason::CoherenceDropped { .. }]),
            "{v:?}"
        );
        assert_eq!(v.verdict, Verdict::Abrupt);
    }
}
