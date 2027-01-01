//! The search for the drive that brings a system identification's response to a level.
//!
//! Nothing is known about an article's gain before its first reading, so the search starts
//! far under any drive a test would use and steps up on the gain each step measures. It is
//! arithmetic only: the module that owns the output plays each step, reads the response, and
//! hands the reading to [`LevelSearch::judge`], which answers with the next drive. Random and
//! Sine walk by the same rules.
//!
//! THE LEVEL IS JUDGED ON THE RESPONSE CORRELATED WITH THE DRIVE, not on the total: a target
//! on the bench's noise floor is read there by the total whatever the drive. A step whose
//! uncorrelated part grows with the drive past [`UNCORRELATED_GROWTH_DB`] while it is the
//! larger part is not noise, and from it on the total is judged.

/// How close the response must come to its target, dB either side.
pub const LEVEL_TOLERANCE_DB: f64 = 1.0;
/// Where the first drive sits against the start drive, dB.
pub const FIRST_PROBE_DB: f64 = -40.0;
/// The start drive where a test names none, as a fraction of the ceiling.
pub const START_OF_CEILING: f64 = 0.01;
/// The most one step may raise the drive, dB.
pub const MAX_STEP_DB: f64 = 20.0;
/// The most steps a search may take.
pub const MAX_PROBES: usize = 16;
/// How far the part of a step's response the drive does not explain may grow over the
/// smallest seen at a lower drive, dB, while it is the larger part of the response, before
/// the search stops trusting the coherence and judges the total. Noise does not grow with the
/// drive; a misaligned record or a strongly nonlinear article does, and judged on the
/// coherence alone the search would step the drive up into a response it cannot see.
pub const UNCORRELATED_GROWTH_DB: f64 = 6.0;
/// How far a step may go, dB, over the drive the TOTAL response predicts, while no step has
/// yet found the pipeline lag. An unaligned record can read the response to its own drive as
/// noise, so until the lag is known the correlated reading is trusted only this far.
pub const UNALIGNED_STEP_DB: f64 = 6.0;

fn ratio(db: f64) -> f64 {
    10f64.powf(db / 20.0)
}

/// One step's reading of the control response in the band, rms.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct LevelReading {
    pub total_rms: f64,
    /// The part of it the drive explains.
    pub correlated_rms: f64,
}

impl LevelReading {
    /// The part of the response the drive does not explain, rms.
    pub fn uncorrelated_rms(&self) -> f64 {
        (self.total_rms * self.total_rms - self.correlated_rms * self.correlated_rms)
            .max(0.0)
            .sqrt()
    }
}

/// Where the search goes after a step.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum LevelMove {
    /// The step's drive brings the response to its level.
    Reached,
    /// Play the next step at [`LevelSearch::drive`].
    Next,
    /// The level cannot be reached: the drive is at its ceiling and the response still short,
    /// or the steps are spent.
    GaveUp,
}

/// What one step came to.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LevelVerdict {
    pub next: LevelMove,
    /// The response the step was judged on, rms, and its distance from the target, dB.
    pub judged_rms: f64,
    pub error_db: f64,
    /// Set on the step from which the total is judged: the smallest uncorrelated response
    /// before it and the one it read, rms.
    pub grew: Option<(f64, f64)>,
}

/// The walk from the first drive to the level.
#[derive(Debug, Clone, PartialEq)]
pub struct LevelSearch {
    target: f64,
    ceiling: f64,
    drive: f64,
    probes: usize,
    quietest: f64,
    on_total: bool,
}

impl LevelSearch {
    /// A search for `target_rms` whose first drive is [`FIRST_PROBE_DB`] under `start_vrms`,
    /// itself held to `ceiling_vrms`, which no step passes.
    pub fn new(target_rms: f64, start_vrms: f64, ceiling_vrms: f64) -> Self {
        LevelSearch {
            target: target_rms,
            ceiling: ceiling_vrms,
            drive: start_vrms.min(ceiling_vrms) * ratio(FIRST_PROBE_DB),
            probes: 0,
            quietest: f64::INFINITY,
            on_total: false,
        }
    }

    /// The drive to play the next step at, V rms.
    pub fn drive(&self) -> f64 {
        self.drive
    }

    /// The steps judged so far.
    pub fn probes(&self) -> usize {
        self.probes
    }

    pub fn target(&self) -> f64 {
        self.target
    }

    pub fn ceiling(&self) -> f64 {
        self.ceiling
    }

    /// Judge the step played at [`Self::drive`] and set the next one. `aligned` says whether
    /// a step has found the pipeline lag.
    pub fn judge(&mut self, reading: LevelReading, aligned: bool) -> LevelVerdict {
        self.probes += 1;
        let noise = reading.uncorrelated_rms();
        let mut grew = None;
        if !self.on_total
            && noise > reading.correlated_rms
            && noise > self.quietest * ratio(UNCORRELATED_GROWTH_DB)
        {
            self.on_total = true;
            grew = Some((self.quietest, noise));
        }
        self.quietest = self.quietest.min(noise);
        let judged_rms = if self.on_total {
            reading.total_rms
        } else {
            reading.correlated_rms
        };
        let error_db = if judged_rms > 0.0 && self.target > 0.0 {
            20.0 * (judged_rms / self.target).log10()
        } else {
            f64::NEG_INFINITY
        };
        let next = if error_db.abs() <= LEVEL_TOLERANCE_DB {
            LevelMove::Reached
        } else if error_db < 0.0 && self.drive >= self.ceiling * (1.0 - 1e-9) {
            LevelMove::GaveUp
        } else {
            self.drive = self.next_drive(reading, judged_rms, aligned);
            if self.probes < MAX_PROBES {
                LevelMove::Next
            } else {
                LevelMove::GaveUp
            }
        };
        LevelVerdict {
            next,
            judged_rms,
            error_db,
            grew,
        }
    }

    /// The drive the measured gain predicts for the target, at most [`MAX_STEP_DB`] from the
    /// last one and never over the ceiling.
    fn next_drive(&self, reading: LevelReading, judged: f64, aligned: bool) -> f64 {
        let (v, step) = (self.drive, ratio(MAX_STEP_DB));
        let mut want = if judged > 0.0 {
            v * self.target / judged
        } else {
            v * step
        };
        if !aligned && reading.total_rms > 0.0 {
            let by_total = v * self.target / reading.total_rms;
            want = want.min(by_total.max(v * ratio(UNALIGNED_STEP_DB)));
        }
        want.clamp(v / step, v * step).min(self.ceiling)
    }
}

/// `v` to three figures, as a search's steps are logged.
pub fn sig3(v: f64) -> String {
    if v == 0.0 || !v.is_finite() {
        return format!("{v}");
    }
    let d = (2 - v.abs().log10().floor() as i32).max(0);
    format!("{:.*}", d as usize, v)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A plant of `gain` with `noise` rms of its own, read with its true coherence.
    fn walk(gain: f64, noise: f64, target: f64, ceiling: f64) -> (LevelMove, Vec<f64>) {
        let mut s = LevelSearch::new(target, ceiling * START_OF_CEILING, ceiling);
        let mut drives = Vec::new();
        loop {
            let v = s.drive();
            drives.push(v);
            let c = gain * v;
            let r = LevelReading {
                total_rms: c.hypot(noise),
                correlated_rms: c,
            };
            match s.judge(r, true).next {
                LevelMove::Next => {}
                end => return (end, drives),
            }
        }
    }

    #[test]
    fn it_reaches_the_level_from_far_under_without_passing_it() {
        for (gain, noise) in [(30.0, 0.0), (30.0, 0.2), (0.5, 0.01), (7.0, 0.5)] {
            let (end, drives) = walk(gain, noise, 0.07, 2.0);
            assert_eq!(end, LevelMove::Reached, "{gain} g/V: {drives:?}");
            for w in drives.windows(2) {
                assert!(w[1] <= w[0] * 10.0 * (1.0 + 1e-9), "{drives:?}");
            }
            let most = drives.iter().fold(0.0f64, |m, v| m.max(*v));
            assert!(most * gain <= 0.07 * 1.13, "{gain} g/V: {drives:?}");
            assert!(drives[0] <= 2.0 * 1.0001e-4);
        }
    }

    #[test]
    fn a_ceiling_too_low_for_the_level_ends_the_search_at_the_ceiling() {
        let (end, drives) = walk(0.01, 0.0, 0.07, 2.0);
        assert_eq!(end, LevelMove::GaveUp);
        assert_eq!(*drives.last().unwrap(), 2.0);
        assert!(drives.iter().all(|v| *v <= 2.0));
    }

    /// A response that grows with the drive and never correlates is judged on its total.
    #[test]
    fn a_response_the_drive_does_not_explain_does_not_run_the_drive_away() {
        let mut s = LevelSearch::new(0.07, 0.02, 2.0);
        let mut most = 0.0f64;
        for _ in 0..MAX_PROBES {
            let v = s.drive();
            most = most.max(v);
            let r = LevelReading {
                total_rms: 30.0 * v,
                correlated_rms: 0.0,
            };
            if s.judge(r, false).next != LevelMove::Next {
                break;
            }
        }
        assert!(most * 30.0 <= 0.07 * 2.0, "{most} V rms");
    }
}
