//! How loud a check burst is, said before it is played and weighed against the test.

use super::{Loaded, Measured};
use hertzforge_dsp::check_burst::{self, BurstCap, BurstNow, Loudness, CHECK_BURST_STEPS_DB};
use serde_json::{json, Value};
use std::sync::Arc;

/// A check burst before it is played, on any number of drives.
#[derive(Debug, Clone, PartialEq)]
pub struct BurstPlan {
    /// Each drive of the test, V rms, and the peak it is expected to reach.
    pub drives: Vec<Loudness>,
    /// Each gauge of the test at the burst's level, by the model; zero where the model has
    /// none of it.
    pub burst: Vec<Loudness>,
    /// The same gauges in the test at full level.
    pub test: Vec<Loudness>,
    pub capped_by: BurstCap,
}

impl BurstPlan {
    /// The loudest drive.
    fn loudest(&self) -> Loudness {
        let most = |of: fn(&Loudness) -> f64| self.drives.iter().map(of).fold(0.0, f64::max);
        Loudness {
            rms: most(|d| d.rms),
            peak: most(|d| d.peak),
        }
    }
}

impl From<check_burst::BurstPlan> for BurstPlan {
    fn from(p: check_burst::BurstPlan) -> BurstPlan {
        BurstPlan {
            drives: vec![p.drive],
            burst: p.burst,
            test: p.test,
            capped_by: p.capped_by,
        }
    }
}

impl From<hertzforge_mimo_random::BurstPlan> for BurstPlan {
    fn from(p: hertzforge_mimo_random::BurstPlan) -> BurstPlan {
        BurstPlan {
            drives: p.drives,
            burst: p.burst,
            test: p.test,
            capped_by: p.capped_by,
        }
    }
}

type Plan = dyn Fn(&Loaded) -> Result<BurstPlan, String> + Send + Sync;

/// How loud a module plays a check burst made from a model's response.
#[derive(Clone)]
pub struct Bursts {
    plan: Arc<Plan>,
    /// How long one play of the test is, seconds, when the test is played and not dwelt at.
    play_s: Option<f64>,
    /// The drive of the test's own identification, volts, where its level is set for itself
    /// and not against the test.
    own: Option<Loudness>,
}

impl std::fmt::Debug for Bursts {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Bursts")
            .field("play_s", &self.play_s)
            .finish_non_exhaustive()
    }
}

impl Bursts {
    /// `plan` is asked with the model the run starts from ([`Loaded::newest`]).
    pub fn new<P: Into<BurstPlan>, E: std::fmt::Display>(
        plan: impl Fn(&Loaded) -> Result<P, E> + Send + Sync + 'static,
        play_s: Option<f64>,
    ) -> Bursts {
        Bursts {
            plan: Arc::new(move |m| plan(m).map(Into::into).map_err(|e| e.to_string())),
            play_s,
            own: None,
        }
    }

    pub fn beside_own(self, drive: Loudness) -> Bursts {
        Bursts {
            own: Some(drive),
            ..self
        }
    }
}

fn db(a: f64, b: f64) -> Option<f64> {
    let db = 20.0 * (a / b).log10();
    db.is_finite().then_some(db)
}

fn loudness(l: &Loudness) -> Value {
    json!({"rms": l.rms, "peak": l.peak})
}

/// `+3.4 dB`; a zero has no sign.
fn signed(db: f64) -> String {
    let near = (db * 10.0).round() / 10.0;
    if near == 0.0 {
        "0.0 dB".into()
    } else {
        format!("{near:+.1} dB")
    }
}

/// Three figures.
pub(super) fn figures(x: f64) -> String {
    if x == 0.0 || !x.is_finite() {
        return format!("{x}");
    }
    let places = (2 - x.abs().log10().floor() as i32).max(0) as usize;
    format!("{x:.places$}")
}

/// Why a burst this quiet could not be judged.
pub(super) const TOO_QUIET: &str = "the check burst had to stay under the test's level and the \
                                    response was too near the noise";

impl Loaded {
    /// The burst this model makes on this test, when it makes one.
    pub(super) fn burst(&self) -> Option<&BurstPlan> {
        let made = self.burst.get_or_init(|| {
            // A burst is made from every line of the band.
            let whole = self.covered.len() == self.band_lines();
            whole.then(|| (self.test.bursts.plan)(self.newest()).ok())?
        });
        made.as_ref()
    }

    /// Whether the test keeps the burst `m` so quiet that noise is what is left of it: it
    /// has at least twice the share of noise the model was measured with. A burst that is
    /// no noisier than that is lost to chance, and another may well be judged.
    pub(super) fn too_quiet(&self, m: &super::Measured) -> bool {
        if self.burst().is_none_or(|b| b.capped_by != BurstCap::Test) {
            return false;
        }
        let gauges = self.left_out.len();
        let noise = |coherence: &[f64]| {
            let on = (self.covered.iter()).flat_map(|&l| (0..gauges).map(move |g| (l, g)));
            let mut share: Vec<f64> = on
                .filter(|&(_, g)| !self.left_out[g])
                .map(|(l, g)| 1.0 - coherence[l * gauges + g])
                .filter(|v| v.is_finite())
                .collect();
            share.sort_by(f64::total_cmp);
            share.get(share.len() / 2).copied()
        };
        match (noise(&m.coherence), noise(&self.coherence)) {
            (Some(now), Some(then)) => now >= 2.0 * then,
            _ => true,
        }
    }

    /// Where a burst is while it plays: its part and that part's level against the burst's
    /// own, the time left by its plan, and each gauge as last read.
    pub(super) fn playing_json(&self, now: &BurstNow, after: bool) -> Value {
        let gauges = self.test_gauges();
        let read: Vec<Value> = (gauges.iter().zip(&now.response_rms))
            .map(|((channel, label, unit), rms)| {
                json!({"channel": channel, "label": label, "unit": unit, "rms": rms})
            })
            .collect();
        json!({
            "after": after,
            "part": now.part + 1,
            "parts": CHECK_BURST_STEPS_DB.len() + 1,
            "level_db": CHECK_BURST_STEPS_DB.get(now.part).copied().unwrap_or(0.0),
            "seconds": now.seconds,
            "seconds_left": (self.test.times.burst_s - now.seconds).max(0.0),
            "gauges": read,
        })
    }

    /// The burst as it is said before it is played: its level on each channel beside the
    /// test's at full level, how long it is there, and what that is of the test. `null`
    /// when no burst can be made from the model.
    pub(super) fn burst_json(&self) -> Value {
        let Some(plan) = self.burst() else {
            return Value::Null;
        };
        let times = self.test.times;
        let gauges = self.test_gauges();
        let on: Vec<_> = (gauges.iter().zip(&plan.burst).zip(&plan.test))
            .filter(|((_, b), _)| b.rms > 0.0)
            .map(|((g, b), t)| (g, b, t, db(b.rms, t.rms), db(b.peak, t.peak)))
            .collect();
        let channels: Vec<Value> = (on.iter())
            .map(|((channel, label, unit), b, t, rms_db, peak_db)| {
                json!({"channel": channel, "label": label, "unit": unit, "burst": loudness(b),
                       "test": loudness(t), "rms_db": rms_db, "peak_db": peak_db})
            })
            .collect();
        let Some(&((channel, label, unit), b, t, rms_db, peak_db)) =
            (on.iter()).max_by(|a, b| a.3.unwrap_or(-1e9).total_cmp(&b.3.unwrap_or(-1e9)))
        else {
            return Value::Null;
        };
        let drive = plan.loudest();
        let own = (self.test.bursts.own.as_ref()).filter(|_| drive.rms > 0.0 && drive.peak > 0.0);
        let own = own.map(|o| {
            // By the model, as the burst is; its crest is taken for the identification's.
            let rms_db = db(b.rms * o.rms / drive.rms, t.rms);
            let peak_db = db(b.peak * o.peak / drive.peak, t.peak);
            let above = rms_db.is_some_and(|d| d > 0.05) || peak_db.is_some_and(|d| d > 0.05);
            let said = |d: Option<f64>| d.map_or("not known".into(), signed);
            let words = format!(
                "The test's own identification plays {} V rms for about {:.0} s. By the model \
                 that is about {} in rms and {} in peak against the test at full level{}.",
                figures(o.rms),
                times.identification_s,
                said(rms_db),
                said(peak_db),
                if above {
                    ", so it drives the test article harder than the test does"
                } else {
                    ""
                },
            );
            json!({"drive_v": loudness(o), "rms_db": rms_db, "peak_db": peak_db,
                   "above_test": above, "message": words})
        });
        let drives: Vec<Value> = (self.test.drives.iter().zip(&plan.drives))
            .map(|(channel, d)| json!({"channel": channel, "rms": d.rms, "peak": d.peak}))
            .collect();
        let over = rms_db.is_some_and(|db| db > 0.05);
        // The steps up to the burst's level drive too.
        let below: Vec<f64> = (CHECK_BURST_STEPS_DB.iter())
            .filter(|db| **db < 0.0)
            .map(|db| 10f64.powf(db / 10.0))
            .collect();
        let step_s = (times.burst_s - times.at_level_s) / below.len().max(1) as f64;
        let seconds = times.at_level_s + step_s * below.iter().sum::<f64>();
        let plays = self.test.bursts.play_s.filter(|s| *s > 0.0 && t.rms > 0.0);
        let plays = plays.map(|s| (b.rms / t.rms).powi(2) * seconds / s);
        let mut message =
            format!(
            "The check burst drives the test article with random noise for about {:.0} s, {:.0} s \
             of it at its level. By the model that is {} {unit} rms and a peak of {} {unit} at \
             channel {channel} ({label}){}",
            times.burst_s,
            times.at_level_s,
            figures(b.rms),
            figures(b.peak),
            if on.len() > 1 { ", the most of any channel against the test" } else { "" },
        );
        if let (Some(r), Some(p)) = (rms_db, peak_db) {
            message.push_str(&format!(
                ": {} in rms and {} in peak against the test at full level",
                signed(r),
                signed(p)
            ));
        }
        message.push('.');
        if let Some(n) = plays {
            message.push_str(&format!(
                " In rms squared times seconds it is as much as {} of the test at full level.",
                if n < 1.0 {
                    format!("{} of one play", figures(n))
                } else {
                    format!("{n:.0} play{}", if n < 1.5 { "" } else { "s" })
                }
            ));
        }
        if over {
            message.push_str(
                " Its rms is above the test's own: noise keeps its level for the whole burst, and \
                 the test does not.",
            );
        }
        json!({
            "seconds": times.burst_s,
            "at_level_s": times.at_level_s,
            "drive_v": loudness(&drive),
            "drives": drives,
            "capped_by": plan.capped_by.name(),
            "channels": channels,
            "plays": plays,
            "above_test": over,
            "identification": own,
            "message": message,
        })
    }
}

/// The largest value of each drive, volts, and of each gauge in a burst: put with the rms
/// of a check's exposure, as `drive_peak_v` and each channel's `peak`.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Peaks {
    pub drive: Vec<f64>,
    pub response: Vec<f64>,
}

impl Peaks {
    pub(super) fn beside(&self, shown: &mut Value) {
        shown["exposure"]["drive_peak_v"] = json!(self.drive);
        let channels = shown["exposure"]["response_rms"].as_array_mut();
        for (c, peak) in channels.into_iter().flatten().zip(&self.response) {
            c["peak"] = json!(peak.is_finite().then_some(*peak));
        }
    }
}

impl Measured {
    pub(super) fn with_peaks(self, drive: Vec<f64>, response: &[f64]) -> Measured {
        Measured {
            peaks: Some(Peaks {
                drive,
                response: response.to_vec(),
            }),
            ..self
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_level_is_said_in_three_figures() {
        for (x, words) in [
            (0.0, "0"),
            (0.000512, "0.000512"),
            (0.1234, "0.123"),
            (2.0, "2.00"),
            (1234.5, "1234"),
        ] {
            assert_eq!(figures(x), words);
        }
        assert_eq!([signed(-0.01), signed(3.44)], ["0.0 dB", "+3.4 dB"]);
    }
}
