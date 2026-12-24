//! A stored model in place of the identification: the check burst that is played before
//! the model is used, and the model's frequency response taken for the run.
//!
//! The burst is the identification's own random excitation, and never louder than the
//! identification or the test ([`burst_plan`]), under the same clip, ceilings and cancel. Each of
//! its plays measures the station's lag afresh; the lag of the last one stays in force for
//! the test's own plays, so the response taken is turned to stand at that lag. The first
//! drive and the corrections follow as they do after an identification.

use super::{Advanced, TwrError, TwrService, TwrState};
use crate::player::ReferencePlayer;
use crate::sysid::{Excitation, SysIdConfig, SysIdResult};
use hertzforge_channel_table::ChannelRole;
use hertzforge_dsp::check_burst::*;
use std::sync::Arc;

/// Welch blocks a step up to the burst's level is read over.
const STEP_BLOCKS: usize = 16;

/// A burst in progress.
pub(super) struct BurstRun {
    vrms: f64,
    /// The control's rms over the band at the burst's level, by the model.
    predicted: f64,
    step: usize,
    /// The response the drive did not explain at the first step.
    noise: Vec<f64>,
    seconds: f64,
    /// Each channel's rms at the last step.
    latest: Vec<f64>,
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
        at_level_s: ((STEP_BLOCKS + 1 + record_hops(fs_hz, hop)) * hop) as f64 / fs_hz,
    }
}

/// The burst's drive at 1 V rms for `hops` half frames.
fn noise_of(cfg: &SysIdConfig, fs_hz: f64, hops: usize) -> SysIdConfig {
    SysIdConfig {
        excitation: Excitation::Random,
        drive_rms: 1.0,
        duration_s: (hops * (cfg.nfft / 2)) as f64 / fs_hz,
        ..cfg.clone()
    }
}

/// How loud the test's own identification is on the drive, volts: the record it plays.
pub fn identification_drive(cfg: &SysIdConfig, fs_hz: f64) -> Loudness {
    Loudness {
        rms: cfg.drive_rms,
        peak: peak_of(&cfg.build_excitation(fs_hz)),
    }
}

/// How loud a check burst from the model `m` is. Its drive is never above the one the
/// model was measured with, nor above the identification's in rms or in peak; and by the
/// model it brings the control to no higher peak than `test`, the test at full level.
pub fn burst_plan(
    cfg: &SysIdConfig,
    fs_hz: f64,
    test: Loudness,
    m: &StoredResponse,
) -> Result<BurstPlan, TwrError> {
    let (band, hop) = (identification_lines(cfg, fs_hz), cfg.nfft / 2);
    let df_hz = fs_hz / cfg.nfft as f64;
    let played = noise_of(cfg, fs_hz, record_hops(fs_hz, hop)).build_excitation(fs_hz);
    let noise = BurstNoise {
        shape: vec![1.0 / ((band.1 - band.0) as f64 * df_hz); cfg.nfft / 2 + 1],
        band,
        df_hz,
        drive_crest: peak_of(&played),
        response_crest: noise_crest(cfg.f_hi_hz, check_times(cfg, fs_hz).at_level_s),
    };
    let own = identification_drive(cfg, fs_hz);
    let caps = [
        (m.drive_vrms, BurstCap::Model),
        (
            own.rms.min(own.peak / noise.drive_crest),
            BurstCap::Identification,
        ),
    ];
    noise.plan(m, &caps, vec![test]).ok_or_else(|| {
        blocked(
            "the model predicts no response to its own drive, so no check burst can be made \
             from it",
        )
    })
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

    /// The spectra of an identification's or a burst's record.
    pub(super) fn spectra_of(&self, drive: &[f64], response: Vec<f64>) -> Option<Identified> {
        Some(Identified {
            spectra: Spectra::of(
                drive,
                &[response],
                &[self.control_channel().ok()?],
                1,
                self.player.fs_hz(),
                self.config.sysid.nfft,
            ),
            lag_frames: self.player.lag_frames().unwrap_or(0),
        })
    }

    fn fits(&self, m: &StoredResponse) -> Result<(), TwrError> {
        let channel = self.control_channel()?;
        let lines = self.config.sysid.nfft / 2 + 1;
        if m.fits(&[channel], lines, self.identification_band()) {
            Ok(())
        } else {
            Err(blocked(
                "the model does not fit this test's lines or channels",
            ))
        }
    }

    /// The control in the test at full level: the section's rms and largest value.
    fn full_level(&self) -> Loudness {
        let target = &self.prepared.target_full;
        let samples = (self.prepared.section_s * self.player.fs_hz()).max(1.0);
        let last = self.config.schedule.table_db.last().copied();
        let gain = 10f64.powf(last.unwrap_or(0.0) / 20.0);
        Loudness {
            rms: gain * (target.iter().map(|v| v * v).sum::<f64>() / samples).sqrt(),
            peak: gain * peak_of(target),
        }
    }

    /// Where the burst that is playing has come to, by the last step up to its level.
    pub fn burst_now(&self) -> Option<BurstNow> {
        let run = self.held.burst.as_ref()?;
        Some(BurstNow {
            part: run.step,
            seconds: run.seconds,
            response_rms: run.latest.clone(),
        })
    }

    /// Set up a check burst from the model's response, as loud as [`burst_plan`] says. It
    /// is played before the model is used, and may be played again once a test is
    /// complete.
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
        let (sysid, fs) = (&self.config.sysid, self.player.fs_hz());
        let plan = burst_plan(sysid, fs, self.full_level(), m)?;
        let (vrms, predicted) = (plan.drive.rms, plan.burst[0].rms);
        self.arm_player()?;
        self.held.burst = Some(BurstRun {
            vrms,
            predicted,
            step: 0,
            noise: Vec::new(),
            seconds: 0.0,
            latest: Vec::new(),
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
            drive_rms: run.vrms * gain,
            ..noise_of(&self.config.sysid, fs, hops)
        }
        .build_excitation(fs);
        self.player.measure_lag_afresh();
        let Some(response) = self.play_excitation(&mut drive)? else {
            return Ok(None);
        };
        run.seconds += drive.len() as f64 / fs;
        // A quiet step may have no peak to find; the record the model is taken by must.
        if step_db.is_none() {
            self.lag_is_known()?;
        }
        let response_peak = peak_of(&response);
        let Some(found) = self.spectra_of(&drive, response) else {
            return Err(blocked("the station names no control channel"));
        };
        let (band, spectra) = (self.identification_band(), found.spectra);
        let Some(step_db) = step_db else {
            let drive_rms = spectra.drive_rms(band);
            let drive_peak = peak_of(&drive);
            self.held.played = Some((drive_rms, drive_peak));
            return Ok(Some(BurstEnd::Recorded(Box::new(CheckBurst {
                lag_frames: found.lag_frames,
                drive_rms,
                response_rms: spectra.response_rms(band),
                drive_peak,
                response_peak: vec![response_peak],
                seconds: run.seconds,
                // An overloaded input ends the run, so a recorded burst has none.
                overloaded: Vec::new(),
                spectra,
            }))));
        };
        let read = read_step(&spectra, band, &[run.predicted * gain], &run.noise);
        if let Some((i, measured_rms, predicted_rms)) = read.over {
            return Ok(Some(BurstEnd::OverPrediction {
                channel_index: spectra.channels[i],
                measured_rms,
                predicted_rms,
                step_db,
                drive_rms: spectra.drive_rms(band),
                response_rms: read.response_rms,
                drive_peak: peak_of(&drive),
                response_peak: vec![response_peak],
                seconds: run.seconds,
            }));
        }
        if run.step == 0 {
            run.noise = read.unexplained;
        }
        run.latest = read.response_rms;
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
