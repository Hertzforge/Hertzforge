//! A stored model in place of the identification: the check burst that is played before
//! the model is used, and the model's frequency response taken for the run.
//!
//! The burst is the identification's own random excitation, never above its drive or the
//! drive the model was measured with, under the same clip, ceilings and cancel. Each of
//! its plays measures the station's lag afresh; the lag of the last one stays in force for
//! the test's own plays, so the response taken is turned to stand at that lag. The first
//! drive and the corrections follow as they do after an identification.

use super::{Advanced, TwrError, TwrService, TwrState};
use crate::player::{PlayWatch, ReferencePlayer};
use crate::sysid::{Excitation, SysIdConfig, SysIdResult};
use hertzforge_channel_table::ChannelRole;
use hertzforge_dsp::check_burst::*;
use std::sync::Arc;

/// Welch blocks a step up to the burst's level is read over.
const STEP_BLOCKS: usize = 16;

/// A burst in progress.
pub(super) struct BurstRun {
    vrms: f64,
    /// Each channel's rms over the band at the burst's level, by the model.
    predicted: Vec<f64>,
    step: usize,
    /// The response the drive did not explain at the first step.
    noise: Vec<f64>,
    seconds: f64,
}

/// What stands in for the run's own identification.
#[derive(Default)]
pub(super) struct Held {
    burst: Option<BurstRun>,
    /// The drive of the last burst that was recorded, rms and peak, volts.
    played: Option<(f64, f64)>,
    /// The model was taken.
    taken: bool,
}

fn blocked(text: impl Into<String>) -> TwrError {
    TwrError::State(text.into())
}

/// The lines of `cfg`'s band at `fs_hz`, the end left out.
pub fn identification_lines(cfg: &SysIdConfig, fs_hz: f64) -> (usize, usize) {
    let df = fs_hz / cfg.nfft as f64;
    // A band edge on a line is in the band whatever the division rounds to.
    let lo = (cfg.f_lo_hz / df - 1e-9).ceil().max(1.0) as usize;
    let hi = (cfg.f_hi_hz / df + 1e-9).floor() as usize + 1;
    (lo.min(cfg.nfft / 2), hi.min(cfg.nfft / 2 + 1))
}

/// How long the drive plays in this test's own identification and in a check burst.
pub fn check_times(cfg: &SysIdConfig, fs_hz: f64) -> CheckTimes {
    let hop = cfg.nfft / 2;
    let steps = CHECK_BURST_STEPS_DB.len() * (STEP_BLOCKS + 1) + record_hops(fs_hz, hop);
    CheckTimes {
        identification_s: cfg.duration_s,
        burst_s: (steps * hop) as f64 / fs_hz,
    }
}

/// The hops a burst's record takes.
fn record_hops(fs_hz: f64, hop: usize) -> usize {
    ((CHECK_BURST_S * fs_hz / hop as f64).ceil() as usize).max(CHECK_BURST_MIN_FRAMES + 1)
}

impl<P: ReferencePlayer> TwrService<P> {
    /// Whether the run holds a stored model instead of an identification.
    pub fn model_held(&self) -> bool {
        self.held.taken
    }

    /// What this run's own identification measured; `None` before one and in a run on a
    /// held model.
    pub fn identified(&self) -> Option<&Arc<Identified>> {
        self.identified.as_ref()
    }

    /// The identification's band on its own lines, the end left out.
    pub fn identification_band(&self) -> (usize, usize) {
        identification_lines(&self.config.sysid, self.player.fs_hz())
    }

    /// The rms and the peak of the drive a recorded check burst played, volts.
    pub fn burst_drive(&self) -> Option<(f64, f64)> {
        self.held.played
    }

    /// The one control channel.
    fn control_channel(&self) -> Result<u32, TwrError> {
        let rows = self.player.channel_table().map(|t| t.channels.iter());
        rows.into_iter()
            .flatten()
            .find(|c| c.enabled && c.role == ChannelRole::Control)
            .map(|c| c.index)
            .ok_or_else(|| blocked("the station names no control channel"))
    }

    /// The channels a stored model answers for: the control, then the monitors.
    fn model_channels(&self) -> Result<Vec<u32>, TwrError> {
        let mut all = vec![self.control_channel()?];
        if let Some(table) = self.player.channel_table() {
            all.extend(table.monitors_beyond(&all));
        }
        Ok(all)
    }

    /// The spectra of an identification's or a burst's record.
    pub(super) fn spectra_of(&self, drive: &[f64], responses: &[Vec<f64>]) -> Option<Identified> {
        // A player that reads the control alone has no record of a monitor.
        let mut channels = self.model_channels().ok()?;
        channels.truncate(responses.len());
        Some(Identified {
            spectra: Spectra::of(
                drive,
                responses,
                &channels,
                1,
                self.player.fs_hz(),
                self.config.sysid.nfft,
            ),
            lag_frames: self.player.lag_frames().unwrap_or(0),
        })
    }

    fn fits(&self, m: &StoredResponse) -> Result<(), TwrError> {
        let channels = self.model_channels()?;
        let lines = self.config.sysid.nfft / 2 + 1;
        if m.fits(&channels, lines, self.identification_band()) {
            Ok(())
        } else {
            Err(blocked(
                "the model does not fit this test's lines or channels",
            ))
        }
    }

    /// Set up a check burst from the model's response: the identification's drive, or
    /// what the model was measured with where that is less. It is never raised. It is
    /// played before the model is used, and may be played again once a test is complete.
    pub fn begin_check_burst(&mut self, m: &StoredResponse) -> Result<(), TwrError> {
        if !matches!(self.state, TwrState::Configured | TwrState::Complete)
            || self.held.burst.is_some()
        {
            return Err(blocked(format!(
                "a check burst does not begin from {:?}",
                self.state
            )));
        }
        self.fits(m)?;
        let (band, sysid) = (self.identification_band(), &self.config.sysid);
        let sysid = sysid.clone();
        let df = self.player.fs_hz() / sysid.nfft as f64;
        let shape = vec![1.0 / ((band.1 - band.0) as f64 * df); sysid.nfft / 2 + 1];
        let vrms = m.drive_vrms.min(sysid.drive_rms);
        let of = |(i, h)| m.predicts(i, predicted_rms(h, &shape, vrms, band, df));
        let predicted: Vec<f64> = m.h.iter().map(Vec::as_slice).enumerate().map(of).collect();
        if !(vrms > 0.0 && predicted[0].is_finite() && predicted[0] > 0.0) {
            return Err(blocked(
                "the model predicts no response to its own drive, so no check burst can be made \
                 from it",
            ));
        }
        self.arm_player()?;
        self.held.burst = Some(BurstRun {
            vrms,
            predicted,
            step: 0,
            noise: Vec::new(),
            seconds: 0.0,
        });
        self.log(&format!(
            "check burst: {vrms:.4} V rms for {CHECK_BURST_S:.0} s, after steps up to it"
        ));
        Ok(())
    }

    /// Play the next part of the burst: a step up, or the record. `None` while it goes on,
    /// and when a protection ended the run (the state then says so). Nothing is playing
    /// when this returns.
    pub fn check_burst_step(&mut self) -> Result<Option<BurstEnd>, TwrError> {
        let mut run =
            (self.held.burst.take()).ok_or_else(|| blocked("no check burst is in progress"))?;
        let fs = self.player.fs_hz();
        let hop = self.config.sysid.nfft / 2;
        let step_db = CHECK_BURST_STEPS_DB.get(run.step).copied();
        let hops = match step_db {
            Some(_) => STEP_BLOCKS + 1,
            None => record_hops(fs, hop),
        };
        let gain = 10f64.powf(step_db.unwrap_or(0.0) / 20.0);
        let mut drive = SysIdConfig {
            excitation: Excitation::Random,
            drive_rms: run.vrms * gain,
            duration_s: (hops * hop) as f64 / fs,
            ..self.config.sysid.clone()
        }
        .build_excitation(fs);
        self.player.measure_lag_afresh();
        let limit = self.config.limits.response_rms_limit;
        let watch = PlayWatch {
            target: &[],
            band: f64::INFINITY,
            debounce: usize::MAX,
            peak: 0.0,
            rms_limit: limit,
        };
        let from = self.station_frames;
        let played = self.play_excitation(&mut drive, Some(&watch));
        let cut = match &played {
            Err(TwrError::Aborted(_)) => self.player.take_watch_trip().and_then(|t| t.rms),
            // A station that does not watch its plays is read once they are over.
            Ok(Some(y)) => Some(record_rms(&y[0])).filter(|rms| limit.is_some_and(|l| *rms > l)),
            _ => None,
        };
        if let Some((measured, limit)) = cut.zip(limit) {
            let frames = (self.station_frames - from) as usize;
            let of_drive = &drive[..frames.clamp(1, drive.len())];
            let (drive_rms, channel) = (record_rms(of_drive), self.control_channel()?);
            run.seconds += frames as f64 / fs;
            let _ = self.player.stop();
            self.player_armed = false;
            return Ok(Some(BurstEnd::LimitReached {
                limit: BurstLimit {
                    channel_index: Some(channel),
                    freq_hz: None,
                    measured,
                    limit,
                },
                drive_rms,
                // The gauges beside it were not read to the end of a play that was cut.
                response_rms: std::iter::once(measured)
                    .chain(std::iter::repeat_n(f64::NAN, run.predicted.len() - 1))
                    .collect(),
                seconds: run.seconds,
            }));
        }
        let Some(responses) = played? else {
            return Ok(None);
        };
        run.seconds += drive.len() as f64 / fs;
        // A quiet step may have no peak to find; the record the model is taken by must.
        if step_db.is_none() {
            self.lag_is_known()?;
        }
        let Some(found) = self.spectra_of(&drive, &responses) else {
            return Err(blocked("the station names no control channel"));
        };
        if found.spectra.channels.len() != run.predicted.len() {
            return Err(blocked(
                "the station did not record every gauge the model is read on",
            ));
        }
        let (band, spectra) = (self.identification_band(), found.spectra);
        let Some(step_db) = step_db else {
            let drive_rms = spectra.drive_rms(band);
            let peak = drive.iter().fold(0.0f64, |m, v| m.max(v.abs()));
            self.held.played = Some((drive_rms, peak));
            return Ok(Some(BurstEnd::Recorded(Box::new(CheckBurst {
                lag_frames: found.lag_frames,
                drive_rms,
                response_rms: spectra.response_rms(band),
                seconds: run.seconds,
                // An overloaded input ends the run, so a recorded burst has none.
                overloaded: Vec::new(),
                spectra,
            }))));
        };
        let predicted: Vec<f64> = run.predicted.iter().map(|p| p * gain).collect();
        let read = read_step(&spectra, band, &predicted, &run.noise);
        if let Some((i, measured_rms, predicted_rms)) = read.over {
            return Ok(Some(BurstEnd::OverPrediction {
                channel_index: spectra.channels[i],
                measured_rms,
                predicted_rms,
                step_db,
                drive_rms: spectra.drive_rms(band),
                response_rms: read.response_rms,
                seconds: run.seconds,
            }));
        }
        if run.step == 0 {
            run.noise = read.unexplained;
        }
        run.step += 1;
        self.held.burst = Some(run);
        Ok(None)
    }

    /// Take the model's response in place of an identification, trusted on each line by the
    /// lower of its own coherence and what `burst` measured, and go on as an
    /// identification does. `delay_s` is how much later the setup answered the burst than
    /// the model says.
    pub fn adopt_model(
        &mut self,
        m: &StoredResponse,
        burst: &CheckBurst,
        delay_s: f64,
    ) -> Result<Advanced, TwrError> {
        if self.state != TwrState::Configured {
            return Err(blocked(format!(
                "a model is not taken from {:?}",
                self.state
            )));
        }
        self.fits(m)?;
        let (fs, nfft) = (self.player.fs_hz(), self.config.sysid.nfft);
        let (lo, hi) = self.identification_band();
        let (mut h, mut coherence) = m.held(&burst.spectra, (lo, hi)).swap_remove(0);
        let w = std::f64::consts::TAU * fs / nfft as f64 * delay_s;
        for (k, h) in h.iter_mut().enumerate() {
            let (s, c) = (-w * k as f64).sin_cos();
            *h = (h.0 * c - h.1 * s, h.0 * s + h.1 * c);
        }
        let mean = coherence[lo..hi].iter().sum::<f64>() / (hi - lo).max(1) as f64;
        // The record's lines fall between these. A band edge between two lines reads the
        // line past it, which the model does not hold: it stands as the edge line.
        for (past, edge) in [(lo - 1, lo), (hi, hi - 1)] {
            if past < h.len() {
                (h[past], coherence[past]) = (h[edge], coherence[edge]);
            }
        }
        let floor = self.config.sysid.min_mean_coherence;
        if mean < floor {
            return Err(self.hold_for_coherence(TwrError::SysId(format!(
                "in-band mean coherence {mean:.3} below floor {floor:.3} with the stored model \
                 and its check burst"
            ))));
        }
        // The plays that follow stand at the burst's lag. With the burst of a check made
        // before this run, this run's player has measured none.
        self.arm_player()?;
        self.player.hold_lag(burst.lag_frames);
        self.held.taken = true;
        self.take_response(
            SysIdResult {
                h,
                coherence,
                nfft,
                fs_hz: fs,
                in_band_mean_coherence: mean,
            },
            "stored model taken",
        )
    }
}
