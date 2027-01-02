//! The identification burst's drive, set against the test.
//!
//! The full-level synthesis says how strong a burst the control point should see, and
//! nothing is known of the article's gain before the first play. So the burst itself is
//! played a few times over, far under any drive the test would use, and stepped up on the
//! gain each step measures ([`hertzforge_dsp::level_search`], the walk Random, Sine and
//! Classical Shock take). No step passes the burst's cap or the drive ceiling.

use super::closed::peak;
use super::*;
use crate::control::SrsControl;
use hertzforge_dsp::level_search::{sig3, LevelMove, LevelReading, LevelSearch, START_OF_CEILING};
use plant::FiredResponses;

/// The bursts of a step that are read: what they share is the article's answer, what they
/// do not is noise.
const READ_BURSTS: usize = 4;

impl SrsShockService {
    /// How many short plays looked for the identification's level.
    pub fn identification_steps(&self) -> usize {
        self.ident_steps
    }

    /// Play one part of the identification. `None` when an overloaded input ended the run
    /// on it.
    pub(super) fn play_identification(
        &mut self,
        drive: &[f64],
    ) -> Result<Option<FiredResponses>, ServiceError> {
        // One long fire, not a train, so the cancellation hook inside `play_block_wise` is
        // the only place an operator Stop can land during it.
        let cancel = Arc::clone(&self.cancel);
        let ring = self.ring_out_samples;
        let fired = match &mut self.path {
            FirePath::Host(p) => p.fire(drive, ring, Some(&cancel)),
            FirePath::Delegated(_) => {
                return Err(ServiceError::BadState(
                    "run_sysid on the delegated path (the device owns system ID)".into(),
                ))
            }
        };
        self.drain_warnings(None);
        let responses = match fired {
            Ok(r) => r,
            Err(cancelled @ PlantError::Cancelled { .. }) => {
                // TYPED EARLY-OUT. Nothing was measured, so the drive must NOT be
                // armed: the run stays in `SysId`, which is the honest state (a
                // system ID is owed) and is re-runnable. The plant is parked, so
                // nothing is left reserved-and-running, and the flag is consumed so
                // the retry is not cancelled before it starts. The one state that
                // must never be reachable from here is Armed-without-an-FRF.
                let e = cancelled.to_string();
                self.park_plant();
                self.cancel.store(false, Ordering::Relaxed);
                self.log.push(EventKind::Note {
                    text: format!(
                        "SYSTEM ID CANCELLED at a block boundary: {e}. No FRF was measured, so \
                         the drive was NOT armed; the run stays in SysId and run_sysid() can be \
                         called again."
                    ),
                });
                return Err(ServiceError::Cancelled(e));
            }
            Err(e) => {
                // A failed sysID fire leaves the task running by the plant's
                // contract; park it before reporting.
                self.park_plant();
                return Err(ServiceError::Plant(e.to_string()));
            }
        };
        if let Some(o) = self.take_input_overload() {
            // What an overloaded input read is not the response: no gain from it.
            self.abort(
                TripKind::InputOverload(o),
                self.current_level_db(),
                self.store.len() as u64,
            );
            return Ok(None);
        }
        Ok(Some(responses))
    }

    /// The burst's peak, volts, that brings the control response's peak to `target_g`.
    /// `unit` is the burst at 1 V peak. Where the operator's own cap is under what the level
    /// needs, the burst is played at the cap; short of it at the drive ceiling, nothing is
    /// identified. `None` when the run ended on a step.
    pub(super) fn identification_vpk(
        &mut self,
        control: &SrsControl,
        level_db: f64,
        unit: &[f64],
        target_g: f64,
    ) -> Result<Option<f64>, ServiceError> {
        let cap = control
            .identification_vpk_cap()
            .min(control.drive_vpk_ceiling);
        let period = unit.len() + self.ring_out_samples;
        let mut search = LevelSearch::new(target_g, cap * START_OF_CEILING, cap);
        loop {
            let v = search.drive();
            // The first burst brings the article to the state every later one starts from.
            let mut drive = vec![0.0; (READ_BURSTS + 1) * period];
            for one in drive.chunks_exact_mut(period) {
                for (d, u) in one.iter_mut().zip(unit) {
                    *d = u * v;
                }
            }
            self.ident_steps += 1;
            let Some(heard) = self.play_identification(&drive)? else {
                return Ok(None);
            };
            let band = (self.cfg.f_lo_hz, self.cfg.f_hi_hz);
            self.ident_snr = std::iter::once(&heard.control_g)
                .chain(heard.monitors.iter().map(|(_, x)| x))
                .map(|x| review::repeated_db(&bursts(x, period), self.fs_hz, band))
                .collect();
            let reading = reading(&heard.control_g, period);
            // The bursts are read against each other, so no lag has to be found.
            let verdict = search.judge(reading, true);
            let n = search.probes();
            if let Some((quietest, noise)) = verdict.grew {
                self.log.push(EventKind::Note {
                    text: format!(
                        "identification level step {n}: the response that differs from burst to \
                         burst grew with the drive, from {} to {} g; the level is judged on the \
                         total response from here",
                        sig3(quietest),
                        sig3(noise)
                    ),
                });
            }
            self.log.push(EventKind::Note {
                text: format!(
                    "identification level step {n}: drive {} V pk, control {} g pk against {} g \
                     pk ({:+.1} dB)",
                    sig3(v),
                    sig3(verdict.judged_rms),
                    sig3(target_g),
                    verdict.error_db
                ),
            });
            match verdict.next {
                LevelMove::Reached => return Ok(Some(v)),
                LevelMove::Next => {}
                LevelMove::GaveUp => {
                    let at_cap = v >= cap * (1.0 - 1e-9);
                    if at_cap && cap < control.drive_vpk_ceiling {
                        self.log.push(EventKind::Note {
                            text: format!(
                                "the identification burst is held at its {} V pk cap, short of \
                                 its level",
                                sig3(cap)
                            ),
                        });
                        return Ok(Some(cap));
                    }
                    self.park_plant();
                    return Err(ServiceError::IdentificationLevel {
                        level_db,
                        target_g,
                        reached_g: verdict.judged_rms,
                        drive_vpk: v,
                        at_ceiling: at_cap,
                        steps: n,
                    });
                }
            }
        }
    }
}

/// The read bursts of a step: the first brings the article to the state every later one
/// starts from.
fn bursts(response: &[f64], period: usize) -> Vec<&[f64]> {
    response
        .chunks_exact(period.max(1))
        .skip(1)
        .take(READ_BURSTS)
        .collect()
}

/// The peak of the response to a burst repeated every `period` samples, past the first: what
/// the bursts share, and the noise about it at the same crest.
fn reading(response: &[f64], period: usize) -> LevelReading {
    let bursts = bursts(response, period);
    let n = bursts.len() as f64;
    if bursts.len() < 2 {
        return LevelReading::default();
    }
    let rest = bursts.iter().flat_map(|b| b.iter()).sum::<f64>() / (n * period as f64);
    let mean: Vec<f64> = (0..period)
        .map(|i| bursts.iter().map(|b| b[i]).sum::<f64>() / n - rest)
        .collect();
    let noise_ms = bursts
        .iter()
        .flat_map(|b| b.iter().zip(&mean).map(|(x, m)| (x - rest - m).powi(2)))
        .sum::<f64>()
        / ((n - 1.0) * period as f64);
    let mean_ms = mean.iter().map(|m| m * m).sum::<f64>() / period as f64;
    if mean_ms <= 0.0 {
        return LevelReading::default();
    }
    // The mean of the bursts still holds its share of the noise.
    let shared_ms = (mean_ms - noise_ms / n).max(0.0);
    let crest = peak(&mean) / mean_ms.sqrt();
    LevelReading {
        total_rms: crest * (shared_ms + noise_ms).sqrt(),
        correlated_rms: crest * shared_ms.sqrt(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn response(period: usize, peak_g: f64, noise_g: f64) -> Vec<f64> {
        let mut seed = 1u64;
        (0..period * (READ_BURSTS + 1))
            .map(|i| {
                seed = seed
                    .wrapping_mul(6364136223846793005)
                    .wrapping_add(1442695040888963407);
                let u = (seed >> 33) as f64 / (1u64 << 31) as f64 - 0.5;
                let t = (i % period) as f64;
                let on = if t < 200.0 {
                    (t / 200.0 * 20.0).sin()
                } else {
                    0.0
                };
                // A bias on the gauge is not a response.
                0.3 + peak_g * on + noise_g * u * 12f64.sqrt()
            })
            .collect()
    }

    #[test]
    fn a_bursts_peak_is_read_out_of_the_noise_and_the_gauges_bias() {
        for (peak_g, noise_g) in [(1.0, 0.0), (1.0, 0.1), (0.2, 0.1)] {
            let r = reading(&response(1000, peak_g, noise_g), 1000);
            let off = (r.correlated_rms / peak_g - 1.0).abs();
            assert!(off < 0.25, "{peak_g} g in {noise_g} g rms: {r:?}");
        }
    }

    #[test]
    fn noise_alone_reads_as_noise() {
        let r = reading(&response(1000, 0.0, 0.1), 1000);
        assert!(r.correlated_rms < 0.5 * r.uncorrelated_rms(), "{r:?}");
    }
}
