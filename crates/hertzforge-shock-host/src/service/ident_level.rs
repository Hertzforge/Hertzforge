//! The identification's level, set against the test.
//!
//! The pulse's peak says how strong an identification the article should see, and nothing
//! is known of the article's gain before the first play. So short noise steps, each a whole
//! play from rest to rest, start far under any drive the test would use and step up on the
//! gain each one measures ([`hertzforge_dsp::level_search`], the walk Random and Sine take).
//! No step passes the drive ceiling.

use super::closed::{fade_ends, peak, rms};
use super::*;
use crate::law::ClassicalControl;
use hertzforge_dsp::check_burst::noise_crest;
use hertzforge_dsp::frf::h1_over_width;
pub(super) use hertzforge_dsp::level_search::sig3;
use hertzforge_dsp::level_search::{LevelMove, LevelReading, LevelSearch, START_OF_CEILING};
use hertzforge_twr::player::measure_lag_xcorr;
use hertzforge_twr::sysid::SysIdConfig;

/// A step's noise, seconds.
const STEP_S: f64 = 1.0;
/// Rest behind each step's noise for the response to die away in, seconds.
const TAIL_S: f64 = 0.25;
/// The steps' readings: how wide a stretch of frequency each line averages over, as a
/// fraction of the line's frequency, and at least this many of the record's own lines.
const WIDTH_OF_F: f64 = 0.25;
const WIDTH_LINES: f64 = 8.0;
/// The grid the steps are read on.
const STEP_NFFT: usize = 4096;

/// What a play of the identification came to: its control response, or nothing when the run
/// ended on it (a stop, or an overloaded input).
pub(super) type Played = Option<Vec<f64>>;

/// The control response an identification at `level_db` is played at, g rms: the pulse's
/// peak `amplitude_g` and the level give the largest peak, and the noise's crest its rms.
pub fn identification_target_rms(
    amplitude_g: f64,
    level_db: f64,
    f_hi_hz: f64,
    seconds: f64,
) -> f64 {
    amplitude_g.abs() * db_scale(level_db) / noise_crest(f_hi_hz, seconds)
}

impl<F: PulseFirer> ClassicalShockService<F> {
    /// Play one part of the identification, from rest to rest.
    pub(super) fn play_identification(&mut self, drive: &[f64]) -> Result<Played, ServiceError> {
        let cancel = Arc::clone(&self.cancel);
        let mut observer = self.block_observer.take();
        let fired = {
            let mut ctl = FireControl {
                cancel: Some(cancel.as_ref()),
                observer: observer.as_deref_mut(),
                hooks: None,
            };
            self.firer.fire(drive, 0.0, &mut ctl)
        };
        self.block_observer = observer;
        self.drain_warnings(None);
        let response = match fired {
            Ok(Some(r)) => r,
            Ok(None) => {
                return Err(ServiceError::Fire(
                    "identification needs the measured response".into(),
                ))
            }
            Err(ServiceError::Cancelled {
                frames_done,
                frames_committed,
                frames_expected,
            }) => {
                self.log.push(EventKind::FireCancelled {
                    pulse: 0,
                    frames_done,
                    frames_committed,
                    frames_expected,
                });
                let _ = self.stop_capture_inner();
                let _ = self.firer.stop();
                self.transition(RunState::Stopped);
                return Ok(None);
            }
            Err(e) => return Err(e),
        };
        if let Some(o) = self.firer.take_input_overload() {
            self.latch_trip(TripKind::InputOverload(o));
            return Ok(None);
        }
        if response.len() != drive.len() {
            return Err(ServiceError::Fire(format!(
                "identification played {} samples and measured {}",
                drive.len(),
                response.len()
            )));
        }
        Ok(Some(response))
    }

    /// The identification's drive, V rms, for `control.sysid_level_db`. `burst_peak` is the
    /// burst's largest sample at 1 V rms, so neither a step nor the burst passes the drive
    /// ceiling. `None` when the run ended on a step.
    pub(super) fn identification_drive(
        &mut self,
        control: &ClassicalControl,
        level_db: f64,
        burst_peak: f64,
    ) -> Result<Option<f64>, ServiceError> {
        let fs = self.fs_hz();
        let sysid = &control.sysid;
        let target = identification_target_rms(
            self.cfg.spec.amplitude_g,
            level_db,
            sysid.f_hi_hz,
            sysid.duration_s,
        );
        let step = SysIdConfig {
            drive_rms: 1.0,
            duration_s: STEP_S.max(2.0 * sysid.nfft as f64 / fs),
            ..sysid.clone()
        };
        let mut unit = step.build_excitation(fs);
        fade_ends(&mut unit, fs);
        let (unit_rms, unit_peak) = (rms(&unit), peak(&unit));
        if !(unit_rms > 0.0 && burst_peak > 0.0) {
            return Err(ServiceError::Internal(
                "the identification's noise is silent".into(),
            ));
        }
        let at_level_s = unit.len() as f64 / fs;
        unit.resize(unit.len() + (TAIL_S * fs) as usize, 0.0);
        let ceiling = control.drive_vpk_ceiling / burst_peak.max(unit_peak / unit_rms);
        let mut search = LevelSearch::new(target, ceiling * START_OF_CEILING, ceiling);
        loop {
            let v = search.drive();
            let drive: Vec<f64> = unit.iter().map(|x| x * v / unit_rms).collect();
            self.ident_steps += 1;
            let Some(response) = self.play_identification(&drive)? else {
                return Ok(None);
            };
            // The lag is looked for where the station holds the drive ahead; anywhere else
            // the record is the response as it is read.
            let (late, aligned) = match self.firer.delay_search_frames() {
                0 => (0, true),
                most => measure_lag_xcorr(&drive, &response, most.min(drive.len() / 2))
                    .map_or((0, false), |(l, _)| (l, true)),
            };
            let heard = drive.len() - late;
            let reading = reading(
                &drive[..heard],
                &response[late..],
                fs,
                (sysid.f_lo_hz, sysid.f_hi_hz),
                at_level_s,
            );
            let verdict = search.judge(reading, aligned);
            let n = search.probes();
            if let Some((quietest, noise)) = verdict.grew {
                self.log.push(EventKind::Note {
                    text: format!(
                        "identification level step {n}: the response the drive does not explain \
                         grew with the drive, from {} to {} g rms; the level is judged on the \
                         total response from here",
                        sig3(quietest),
                        sig3(noise)
                    ),
                });
            }
            self.log.push(EventKind::Note {
                text: format!(
                    "identification level step {n}: drive {} V rms, control {} g rms ({} g rms \
                     correlated with the drive) against {} g rms ({:+.1} dB)",
                    sig3(v),
                    sig3(reading.total_rms),
                    sig3(reading.correlated_rms),
                    sig3(target),
                    verdict.error_db
                ),
            });
            match verdict.next {
                LevelMove::Reached => return Ok(Some(v)),
                LevelMove::Next => {}
                LevelMove::GaveUp => {
                    return Err(ServiceError::IdentificationLevel {
                        level_db,
                        target_rms: target,
                        reached_rms: verdict.judged_rms,
                        drive_vrms: search.drive(),
                        at_ceiling: v >= ceiling * (1.0 - 1e-9),
                        ceiling_vpk: control.drive_vpk_ceiling,
                        steps: n,
                    })
                }
            }
        }
    }
}

/// What a step's response reads in `band` while the drive is at its level, rms.
fn reading(
    drive: &[f64],
    response: &[f64],
    fs_hz: f64,
    band: (f64, f64),
    at_level_s: f64,
) -> LevelReading {
    let record_s = drive.len() as f64 / fs_hz;
    let est = h1_over_width(drive, response, fs_hz, STEP_NFFT, |f| {
        (WIDTH_OF_F * f).max(WIDTH_LINES / record_s)
    });
    let (mut total, mut correlated) = (0.0f64, 0.0f64);
    for k in 1..est.h.len() {
        let f = k as f64 * est.df_hz;
        if f < band.0 || f > band.1 {
            continue;
        }
        let energy = est.response_esd[k] * est.df_hz;
        total += energy;
        // The share noise reads by chance comes off the sum and not off each line: held at 0
        // line by line, the lines that read under it could not cancel those over it.
        correlated += energy * est.coherence_less_chance(k);
    }
    let correlated = correlated.clamp(0.0, total);
    // The drive plays for less than the record, the noise all through it.
    let explained = correlated / at_level_s.max(1e-9);
    LevelReading {
        total_rms: (explained + (total - correlated) / record_s.max(1e-9)).sqrt(),
        correlated_rms: explained.sqrt(),
    }
}
