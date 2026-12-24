//! A stored model in place of the identification: the check burst that is played
//! before the model is used, the model's frequency response adopted and held for the
//! whole run, and the shortened start-up.
//!
//! The burst is the identification's own excitation, never above the
//! identification's level or its drive limit, and every segment of it is an
//! identification segment ([`RandomService::sysid_segment`]) with every protection
//! that has. A held model is never updated by the loop, and it changes no limit: the
//! drive ceiling and abort, the envelope, the coherence gate, the change cap and the
//! channel limits read the test's setup.

use super::*;
use hertzforge_dsp::fft::fft_in_place;
use hertzforge_dsp::frf::CrossSpectra;

/// How long the check burst records, seconds.
pub const CHECK_BURST_S: f64 = 40.0;
/// The fewest Welch frames the burst records.
pub const CHECK_BURST_MIN_FRAMES: usize = 16;
/// The burst rises to its level in these steps, dB below it. The response is looked
/// at after each step before the next one.
pub const CHECK_BURST_STEPS_DB: [f64; 3] = [-20.0, -10.0, 0.0];
/// A response this many dB over what the model predicts at a step ends the burst.
pub const CHECK_BURST_MARGIN_DB: f64 = 10.0;

/// The level a start at level begins at, dB.
pub const START_AT_LEVEL_DB: f64 = -6.0;
/// A line is out when the response is this many dB from what the model predicts for
/// the drive that was played.
pub const START_LINE_DB: f64 = 3.0;
/// The share of its lines that any one control may have out.
pub const START_LINES_OUT: f64 = 0.03;
/// The Welch blocks each comparison on the way to full level rests on.
pub const START_BLOCKS: usize = 16;

/// The overlap of the frames behind [`Spectra`].
pub const SPECTRA_OVERLAP: f64 = 0.5;

/// Welch spectral densities of the drive and the responses to it, one-sided,
/// `G = E[X X^H]` per line: what a stored model is written from.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Spectra {
    /// The responses: the controls in order, then each limit channel that is not one.
    pub channels: Vec<u32>,
    pub controls: usize,
    pub lines: usize,
    pub df_hz: f64,
    /// Hann frames at half overlap.
    pub frames: usize,
    /// The drive's own, V^2/Hz.
    pub g_dd: Vec<f64>,
    /// Response by drive, line-major over `channels`.
    pub g_rd: Vec<(f64, f64)>,
    /// Each response's own, line-major over `channels`.
    pub auto: Vec<f64>,
    /// The controls with one another, line-major, the upper triangle by rows.
    pub g_cc: Vec<(f64, f64)>,
}

impl Spectra {
    /// Of records aligned sample for sample.
    pub fn of(
        drive: &[f64],
        responses: &[Vec<f64>],
        channels: &[u32],
        controls: usize,
        fs_hz: f64,
        nfft: usize,
    ) -> Spectra {
        let (n, lines) = (channels.len(), nfft / 2 + 1);
        let pairs = controls * (controls + 1) / 2;
        let mut out = Spectra {
            channels: channels.to_vec(),
            controls,
            lines,
            df_hz: fs_hz / nfft as f64,
            frames: 0,
            g_dd: vec![0.0; lines],
            g_rd: vec![(0.0, 0.0); lines * n],
            auto: vec![0.0; lines * n],
            g_cc: vec![(0.0, 0.0); lines * pairs],
        };
        let w = hertzforge_dsp::window::hann(nfft);
        let length = responses.iter().map(Vec::len).fold(drive.len(), usize::min);
        let frame = |x: &[f64], at: usize| -> Vec<(f64, f64)> {
            let x = &x[at..at + nfft];
            let mean = x.iter().sum::<f64>() / nfft as f64;
            let mut f: Vec<_> = x
                .iter()
                .zip(&w)
                .map(|(x, w)| ((x - mean) * w, 0.0))
                .collect();
            fft_in_place(&mut f);
            f
        };
        // The transform's sign makes its spectra the conjugates of the textbook ones, so
        // `A B^H` is `conj(a) b` of them.
        let cross = |a: (f64, f64), b: (f64, f64)| (a.0 * b.0 + a.1 * b.1, a.0 * b.1 - a.1 * b.0);
        let mut at = 0;
        while at + nfft <= length {
            let x = frame(drive, at);
            let y: Vec<_> = responses.iter().map(|r| frame(r, at)).collect();
            for l in 0..lines {
                out.g_dd[l] += cross(x[l], x[l]).0;
                for (i, y) in y.iter().enumerate() {
                    let g = cross(y[l], x[l]);
                    let to = &mut out.g_rd[l * n + i];
                    *to = (to.0 + g.0, to.1 + g.1);
                    out.auto[l * n + i] += cross(y[l], y[l]).0;
                }
                let mut p = l * pairs;
                for r in 0..controls {
                    for c in r..controls {
                        let g = cross(y[r][l], y[c][l]);
                        out.g_cc[p] = (out.g_cc[p].0 + g.0, out.g_cc[p].1 + g.1);
                        p += 1;
                    }
                }
            }
            out.frames += 1;
            at += nfft / 2;
        }
        let power: f64 = w.iter().map(|w| w * w).sum();
        let scale = 1.0 / (fs_hz * power * out.frames.max(1) as f64);
        for l in 0..lines {
            // One-sided: the lines between zero and the highest stand for two.
            let k = scale * if l == 0 || l + 1 == lines { 1.0 } else { 2.0 };
            out.g_dd[l] *= k;
            out.auto[l * n..(l + 1) * n]
                .iter_mut()
                .for_each(|g| *g *= k);
            let both = [
                &mut out.g_rd[l * n..(l + 1) * n],
                &mut out.g_cc[l * pairs..(l + 1) * pairs],
            ];
            for g in both.into_iter().flatten() {
                *g = (g.0 * k, g.1 * k);
            }
        }
        out
    }

    /// The H1 response of channel `i` of [`Self::channels`] and its coherence with the
    /// drive, per line; zero where the drive or the response is.
    pub fn response(&self, i: usize) -> ChannelEstimate {
        let n = self.channels.len();
        (0..self.lines)
            .map(|l| {
                let (d, r, g) = (self.g_dd[l], self.auto[l * n + i], self.g_rd[l * n + i]);
                if d <= 0.0 || r <= 0.0 {
                    return ((0.0, 0.0), 0.0);
                }
                let coherence = (g.0 * g.0 + g.1 * g.1) / (d * r);
                ((g.0 / d, g.1 / d), coherence.clamp(0.0, 1.0))
            })
            .unzip()
    }

    /// The rms over the lines of `band` of a density, one value per line.
    fn rms(&self, band: (usize, usize), of: impl Fn(usize) -> f64) -> f64 {
        ((band.0..band.1).map(|l| of(l).max(0.0)).sum::<f64>() * self.df_hz).sqrt()
    }

    /// The drive's rms over `band`, volts.
    pub fn drive_rms(&self, band: (usize, usize)) -> f64 {
        self.rms(band, |l| self.g_dd[l])
    }

    /// Each channel's rms over `band`, its own units.
    pub fn response_rms(&self, band: (usize, usize)) -> Vec<f64> {
        let n = self.channels.len();
        (0..n)
            .map(|i| self.rms(band, |l| self.auto[l * n + i]))
            .collect()
    }
}

/// What an identification measured, kept for a model to be stored from.
#[derive(Debug, Clone)]
pub struct Identified {
    pub spectra: Spectra,
    /// The delay taken out before the spectra were formed, frames.
    pub lag_frames: usize,
}

/// A stored model's response on this run's lines, for [`RandomService::identified_channels`]
/// in that order.
#[derive(Debug, Clone, PartialEq)]
pub struct StoredResponse {
    pub channels: Vec<u32>,
    /// Per channel, per line of the whole grid; a number on every line of the band.
    pub h: Vec<Vec<(f64, f64)>>,
    /// Per channel, per line; `None` where the model stores none for the channel.
    pub coherence: Vec<Option<Vec<f64>>>,
    /// What the drive played over the band when the model was measured, V rms.
    pub drive_vrms: f64,
}

/// What a burst recorded.
#[derive(Debug, Clone)]
pub struct CheckBurst {
    pub spectra: Spectra,
    pub lag_frames: usize,
    /// The drive's rms over the band, volts.
    pub drive_rms: f64,
    /// Each channel's rms over the band, its own units.
    pub response_rms: Vec<f64>,
    /// How long the drive played, the steps included, seconds.
    pub seconds: f64,
    /// The channels that clipped during the burst.
    pub overloaded: Vec<u32>,
}

/// How a burst ended.
#[derive(Debug, Clone)]
pub enum BurstEnd {
    Recorded(Box<CheckBurst>),
    /// A response read far over the model's prediction at a step, so the burst did
    /// not go on.
    OverPrediction {
        channel_index: u32,
        measured_rms: f64,
        predicted_rms: f64,
        step_db: f64,
        drive_rms: f64,
        response_rms: Vec<f64>,
        seconds: f64,
    },
}

/// A burst in progress.
pub(super) struct BurstRun {
    /// The excitation at 1 V rms.
    shape: Vec<f64>,
    vrms: f64,
    /// Each channel's rms over the band at the burst's level, by the model.
    predicted: Vec<f64>,
    step: usize,
    /// Each channel's response the drive did not explain at the first step.
    noise: Vec<f64>,
    drive: Vec<f64>,
    responses: Vec<Vec<f64>>,
    segments: usize,
    seconds: f64,
}

/// One comparison of the response with the model's prediction on the way to full level.
#[derive(Debug, Clone, PartialEq)]
pub struct StartCheck {
    pub level_db: f64,
    /// The largest share of any control's lines out, 0 to 1.
    pub lines_out: f64,
    pub passed: bool,
}

/// A start at level: the test's own schedule, kept to fall back on, and the
/// comparisons made.
pub(super) struct StartAtLevel {
    own: config::LevelSchedule,
    /// Both comparisons passed, one failed, or a person took the schedule over.
    settled: bool,
    /// The comparison at the present level passed, so the schedule may go on.
    passed_here: bool,
    /// The own schedule is back.
    given_up: bool,
    window: Vec<CrossSpectra>,
    checks: Vec<StartCheck>,
}

fn blocked(text: impl Into<String>) -> ServiceError {
    ServiceError::Config(ConfigError::BadConfig(text.into()))
}

impl RandomService {
    /// Whether the run holds a stored model instead of an identification.
    pub fn model_held(&self) -> bool {
        self.held
    }

    /// What this run's own identification measured; `None` before one and in a run on a
    /// held model.
    pub fn identified(&self) -> Option<&Arc<Identified>> {
        self.identified.as_ref()
    }

    /// The run's band on its line grid, the end left out.
    pub fn band(&self) -> (usize, usize) {
        self.band
    }

    /// The comparisons a start at level made, oldest first.
    pub fn start_checks(&self) -> &[StartCheck] {
        self.start.as_ref().map_or(&[], |s| &s.checks[..])
    }

    /// Whether the run is on the shortened start-up: `false` when it never was, and
    /// from the moment the test's own schedule was put back.
    pub fn starts_at_level(&self) -> bool {
        self.start.as_ref().is_some_and(|s| !s.given_up)
    }

    /// Whether a burst is being played.
    pub fn check_burst_running(&self) -> bool {
        self.burst.is_some()
    }

    fn fits(&self, m: &StoredResponse) -> Result<(), ServiceError> {
        let (lo, hi) = self.band;
        let whole = |h: &Vec<(f64, f64)>| {
            h.len() == self.loop_cfg.nbins()
                && h[lo..hi].iter().all(|h| h.0.is_finite() && h.1.is_finite())
        };
        let lines = m
            .coherence
            .iter()
            .flatten()
            .all(|c| c.len() == self.loop_cfg.nbins());
        if m.channels != self.identified_channels()
            || m.h.len() != m.channels.len()
            || m.coherence.len() != m.channels.len()
            || !m.h.iter().all(whole)
            || !lines
        {
            return Err(blocked(
                "the model does not fit this test's lines or channels",
            ));
        }
        Ok(())
    }

    /// Set up a check burst from the model's response. It plays what the model was
    /// measured at, or less: the level is lowered until the model predicts the control
    /// no higher than the identification level, and the drive is within the
    /// identification's limit. It is never raised.
    pub fn begin_check_burst(&mut self, m: &StoredResponse) -> Result<(), ServiceError> {
        if !matches!(self.state, RunState::SysId) || self.burst.is_some() {
            return Err(ServiceError::BadState(format!(
                "begin_check_burst from {:?}",
                self.state
            )));
        }
        self.fits(m)?;
        let (shape, unit) = self.sysid_shape();
        if unit <= 0.0 {
            return Err(blocked("the identification has no excitation in the band"));
        }
        let density = |v: f64| -> Vec<Vec<f64>> {
            m.h.iter()
                .map(|h| {
                    let lines = h.iter().zip(&shape);
                    // Off the band nothing is played and the model may know nothing.
                    lines
                        .map(|(h, p)| {
                            if *p > 0.0 {
                                (h.0 * h.0 + h.1 * h.1) * p * v * v
                            } else {
                                0.0
                            }
                        })
                        .collect()
                })
                .collect()
        };
        let mut vrms = m.drive_vrms.min(self.cfg.drive_ceiling_vrms);
        if let Some(most) = self.cfg.pretest_max_vrms {
            vrms = vrms.min(most);
        }
        match self.cfg.pretest_reference_db {
            Some(db) => {
                let of = density(1.0);
                let composite = self.composite_of(&of[..self.cfg.control.channels.len()])?;
                let gain = Self::inband_rms(&composite, self.band, self.df_hz);
                let most = self.full_target_grms() * 10f64.powf(db / 20.0);
                vrms = vrms.min(most / gain);
            }
            None => vrms = vrms.min(self.legacy_sysid_drive_vrms(unit)),
        }
        if !(vrms.is_finite() && vrms > 0.0) {
            return Err(blocked(
                "the model predicts no response to its own drive, so no check burst can be made \
                 from it",
            ));
        }
        let predicted = density(vrms)
            .iter()
            .map(|p| Self::inband_rms(p, self.band, self.df_hz))
            .collect();
        self.schedule_level_db = self
            .cfg
            .pretest_reference_db
            .unwrap_or(self.cfg.sysid_level_db);
        // Clipping is judged for this burst alone.
        for o in &mut self.overloads {
            o.latched = false;
        }
        self.log.push(EventKind::Note {
            text: format!(
                "check burst: {} rms for {CHECK_BURST_S:.0} s, after steps up to it",
                vrms_words(vrms)
            ),
        });
        self.burst = Some(BurstRun {
            shape,
            vrms,
            predicted,
            step: 0,
            noise: Vec::new(),
            drive: Vec::new(),
            responses: vec![Vec::new(); m.channels.len()],
            segments: 0,
            seconds: 0.0,
        });
        Ok(())
    }

    /// Play one segment of the burst. `None` while it goes on, and when a protection
    /// aborted the run (the state then says so). The outputs are stopped when it ends.
    pub fn check_burst_step(&mut self) -> Result<Option<BurstEnd>, ServiceError> {
        let mut run = self
            .burst
            .take()
            .ok_or_else(|| ServiceError::BadState("no check burst is in progress".into()))?;
        let step_db = CHECK_BURST_STEPS_DB.get(run.step).copied();
        let v = run.vrms * 10f64.powf(step_db.unwrap_or(0.0) / 20.0);
        let psd: Vec<f64> = run.shape.iter().map(|p| p * v * v).collect();
        let Some((drive, seg)) = self.sysid_segment(&psd, run.segments)? else {
            return Ok(None);
        };
        run.segments += 1;
        run.seconds += self.loop_cfg.segment_seconds();
        let slots: Vec<usize> = self
            .identified_channels()
            .iter()
            .map(|&i| self.slot_of(i).unwrap_or(0))
            .collect();
        for (rec, &slot) in run.responses.iter_mut().zip(&slots) {
            let y = seg.channel(slot);
            if y.len() != drive.len() {
                return Err(ServiceError::Plant(format!(
                    "a check burst segment returned {} response samples against {} of drive",
                    y.len(),
                    drive.len()
                )));
            }
            rec.extend(y);
        }
        run.drive.extend(drive);
        let nfft = self.loop_cfg.nfft;
        let blocks = |samples: usize| (samples / (nfft / 2).max(1)).saturating_sub(1);
        if step_db.is_some() {
            // The step is read after the drive before it has left the pipeline.
            let settle = self.sysid_settle_frames();
            if blocks(run.drive.len().saturating_sub(settle)) < config::PRETEST_STEP_MIN_BLOCKS {
                self.burst = Some(run);
                return Ok(None);
            }
            return self.judge_burst_step(run, settle);
        }
        let seconds = run.drive.len() as f64 / self.loop_cfg.fs_hz;
        if seconds < CHECK_BURST_S || blocks(run.drive.len()) < CHECK_BURST_MIN_FRAMES {
            self.burst = Some(run);
            return Ok(None);
        }
        self.suspend_plant();
        let (spectra, lag_frames) = self.aligned_spectra(&run.drive, &run.responses, 0);
        let overloaded = self
            .overloads
            .iter()
            .filter(|o| o.latched)
            .map(|o| o.channel_index)
            .collect();
        Ok(Some(BurstEnd::Recorded(Box::new(CheckBurst {
            lag_frames,
            drive_rms: spectra.drive_rms(self.band),
            response_rms: spectra.response_rms(self.band),
            seconds: run.seconds,
            overloaded,
            spectra,
        }))))
    }

    /// Look at a step's response before the next one: what the drive explains of it
    /// against the model's prediction, and what it does not explain against that
    /// prediction and what was there at the first step.
    fn judge_burst_step(
        &mut self,
        mut run: BurstRun,
        settle: usize,
    ) -> Result<Option<BurstEnd>, ServiceError> {
        let step_db = CHECK_BURST_STEPS_DB[run.step];
        let gain = 10f64.powf(step_db / 20.0);
        let (spectra, _) = self.aligned_spectra(&run.drive, &run.responses, settle);
        let (band, n) = (self.band, spectra.channels.len());
        let margin = 10f64.powf(CHECK_BURST_MARGIN_DB / 20.0);
        let total = spectra.response_rms(band);
        let mut rest = Vec::new();
        let mut over = None;
        for (i, &all) in total.iter().enumerate() {
            let (_, coherence) = spectra.response(i);
            let explained = spectra.rms(band, |l| coherence[l] * spectra.auto[l * n + i]);
            let unexplained = (all * all - explained * explained).max(0.0).sqrt();
            let predicted = run.predicted[i] * gain;
            let floor = run.noise.get(i).copied().unwrap_or(unexplained);
            if explained > margin * predicted || unexplained > margin * predicted.hypot(floor) {
                over = over.or(Some((i, all, predicted)));
            }
            rest.push(unexplained);
        }
        if let Some((i, measured_rms, predicted_rms)) = over {
            self.suspend_plant();
            return Ok(Some(BurstEnd::OverPrediction {
                channel_index: spectra.channels[i],
                measured_rms,
                predicted_rms,
                step_db,
                drive_rms: spectra.drive_rms(band),
                response_rms: total,
                seconds: run.seconds,
            }));
        }
        if run.noise.is_empty() {
            run.noise = rest;
        }
        run.step += 1;
        run.drive.clear();
        run.responses.iter_mut().for_each(Vec::clear);
        self.burst = Some(run);
        Ok(None)
    }

    /// Stop a burst that was cut short; nothing of it is kept.
    pub fn drop_check_burst(&mut self) {
        if self.burst.take().is_some() {
            self.suspend_plant();
        }
    }

    fn suspend_plant(&mut self) {
        if let Some(p) = self.plant_loop.as_mut() {
            p.suspend();
        }
    }

    /// The spectra of a record from `from` on, the responses paired with the drive by
    /// the pipeline's delay measured on it, and that delay in frames.
    fn aligned_spectra(
        &self,
        drive: &[f64],
        responses: &[Vec<f64>],
        from: usize,
    ) -> (Spectra, usize) {
        let channels = self.identified_channels();
        let controls = self.cfg.control.channels.len();
        let mean: Vec<f64> = (0..drive.len())
            .map(|k| responses[..controls].iter().map(|r| r[k]).sum::<f64>() / controls as f64)
            .collect();
        let (lag, _, _) = measured_pipeline_lag(
            &drive[from..],
            &mean[from..],
            self.loop_cfg.fs_hz,
            self.band.1 as f64 * self.df_hz,
            self.loop_cfg.window_len(),
            true,
        );
        let late: Vec<Vec<f64>> = responses.iter().map(|r| r[from + lag..].to_vec()).collect();
        let spectra = Spectra::of(
            &drive[from..drive.len() - lag],
            &late,
            &channels,
            controls,
            self.loop_cfg.fs_hz,
            self.loop_cfg.nfft,
        );
        (spectra, lag)
    }

    /// Use the stored model's response in place of an identification, and hold it:
    /// `SysId -> CoherenceGate`. The delay, and the coherence wherever it is the lower,
    /// come from `burst`, which was measured on this setup.
    pub fn adopt_model(
        &mut self,
        m: &StoredResponse,
        burst: &CheckBurst,
    ) -> Result<(), ServiceError> {
        if !matches!(self.state, RunState::SysId) || self.burst.is_some() {
            return Err(ServiceError::BadState(format!(
                "a stored model is taken after its check burst; the run is {:?}",
                self.state
            )));
        }
        self.fits(m)?;
        if burst.spectra.channels != m.channels {
            return Err(blocked("the check burst read other channels"));
        }
        let (lo, hi) = self.band;
        let nbins = self.loop_cfg.nbins();
        let per_channel: Vec<ChannelEstimate> = (0..m.channels.len())
            .map(|i| {
                let (_, read) = burst.spectra.response(i);
                let stored = m.coherence[i].as_ref();
                let known = |k: usize| (lo..hi).contains(&k);
                let h = (0..nbins).map(|k| if known(k) { m.h[i][k] } else { (0.0, 0.0) });
                let coherence = (0..nbins).map(|k| {
                    let own = stored.map_or(1.0, |c| c[k]);
                    // A model line with no coherence has none to be trusted by.
                    let own = if own.is_finite() { own } else { 0.0 };
                    if known(k) {
                        read[k].min(own)
                    } else {
                        0.0
                    }
                });
                (h.collect(), coherence.collect())
            })
            .collect();
        self.sysid_lag_frames = burst.lag_frames;
        self.held = true;
        self.log.push(EventKind::Note {
            text: "the stored model is held: the run does not change its frequency response".into(),
        });
        self.install_identification(&m.channels, &per_channel)
    }

    /// Shorten the start-up of a run on a held model: engage at
    /// [`START_AT_LEVEL_DB`], compare the response with the model's prediction, then go
    /// to full level and compare again before the time at full level counts. A
    /// comparison that fails puts the test's own schedule back. The soft start, the
    /// ramps and every protection stay.
    pub fn start_at_level(&mut self) -> Result<(), ServiceError> {
        if !matches!(self.state, RunState::CoherenceGate) || !self.held {
            return Err(ServiceError::BadState(format!(
                "only a run that has just taken a stored model starts at level; the run is {:?}",
                self.state
            )));
        }
        if self.cfg.schedule.mode != RunMode::Auto {
            return Err(blocked("a manual schedule has no start-up to shorten"));
        }
        let full = self.cfg.schedule.full_db();
        if full <= START_AT_LEVEL_DB {
            return Err(blocked(format!(
                "the test's own full level, {full:.1} dB, is no higher than the level a start at \
                 level begins at"
            )));
        }
        let short = config::LevelSchedule {
            mode: RunMode::Auto,
            start_db: START_AT_LEVEL_DB,
            table_db: vec![START_AT_LEVEL_DB, full],
            dwell_s: vec![0.0],
        };
        self.start = Some(StartAtLevel {
            own: std::mem::replace(&mut self.cfg.schedule, short),
            settled: false,
            passed_here: false,
            given_up: false,
            window: Vec::new(),
            checks: Vec::new(),
        });
        Ok(())
    }

    /// Whether the schedule must wait for a comparison at this level.
    pub(super) fn start_waits(&self) -> bool {
        self.start
            .as_ref()
            .is_some_and(|s| !s.settled && !s.passed_here)
    }

    /// The schedule went on to its next level: that one is compared too.
    pub(super) fn start_level_left(&mut self) {
        if let Some(s) = self.start.as_mut() {
            s.passed_here = false;
            s.window.clear();
        }
    }

    /// Forget the blocks of a segment that is not judged.
    pub(super) fn start_window_cleared(&mut self) {
        if let Some(s) = self.start.as_mut() {
            s.window.clear();
        }
    }

    /// Add this judged loop to the comparison, and once it rests on enough blocks,
    /// judge it. The response is compared with the model's prediction for the drive that
    /// was played, line by line, at each control by itself.
    pub(super) fn check_start(&mut self, seg: &engine::SegmentResult, drive: &[f64]) {
        if !self.start_waits() || self.soft_start_floor_db.is_some() {
            return;
        }
        let controls = self.cfg.control.indices();
        let slots: Vec<usize> = controls.iter().filter_map(|&i| self.slot_of(i)).collect();
        let (lag, nfft) = (self.sysid_lag_frames, self.loop_cfg.nfft);
        let Some(s) = self.start.as_mut() else {
            return;
        };
        if s.window.len() != slots.len() {
            s.window = vec![CrossSpectra::new(nfft); slots.len()];
        }
        for (acc, &slot) in s.window.iter_mut().zip(&slots) {
            let y = seg.channel(slot);
            acc.add(drive, y.get(lag..).unwrap_or(&[]));
        }
        if s.window.iter().any(|w| w.blocks() < START_BLOCKS) {
            return;
        }
        let window = std::mem::take(&mut s.window);
        let lines: Vec<usize> = (self.band.0..self.band.1)
            .filter(|&k| self.is_control_line(k))
            .collect();
        let mut worst = (0.0f64, 0u32);
        for (acc, &channel) in window.iter().zip(&controls) {
            let (h, coherence) = acc.h1_with_coherence();
            let model = self.channel_gain(channel).unwrap_or(&[]);
            let out = lines.iter().filter(|&&k| {
                let power = (h[k].0 * h[k].0 + h[k].1 * h[k].1) / coherence[k];
                let db = 10.0 * (power / model.get(k).copied().unwrap_or(0.0)).log10();
                // Not a number (nothing predicted, nothing measured) is out.
                !db.is_finite() || db.abs() > START_LINE_DB
            });
            let share = out.count() as f64 / lines.len().max(1) as f64;
            if share > worst.0 || worst.1 == 0 {
                worst = (share, channel);
            }
        }
        let level_db = self.schedule_level_db;
        let full = self.cfg.schedule.full_db();
        let passed = worst.0 <= START_LINES_OUT;
        let said = format!(
            "at {level_db:.1} dB, {:.1} percent of the lines of control channel {} are more than \
             {START_LINE_DB:.0} dB from the model's prediction, the most of any control ({:.0} \
             percent allowed)",
            100.0 * worst.0,
            worst.1,
            100.0 * START_LINES_OUT
        );
        if let Some(s) = self.start.as_mut() {
            s.checks.push(StartCheck {
                level_db,
                lines_out: worst.0,
                passed,
            });
            s.passed_here = passed;
            s.settled = passed && level_db >= full - 1e-9;
        }
        if passed {
            self.log.push(EventKind::Note {
                text: format!("start at level: {said}"),
            });
            return;
        }
        self.log.push(EventKind::Note {
            text: format!("start at level given up: {said}"),
        });
        self.start_gives_up();
    }

    /// Put the test's own schedule back and go to its rung at or under the start level.
    /// The level is never raised by it.
    fn start_gives_up(&mut self) {
        self.own_schedule_back(RunMode::Auto);
        let table = &self.cfg.schedule.table_db;
        self.level_index = table
            .iter()
            .rposition(|&l| l <= START_AT_LEVEL_DB + 1e-9)
            .unwrap_or(0);
        let rung = table[self.level_index]
            .min(START_AT_LEVEL_DB)
            .min(self.schedule_level_db);
        // Under that rung (a schedule that begins above the start level), the run dwells
        // here and then goes to it.
        self.auto_resume_at_rung = rung < table[self.level_index] - 1e-9;
        self.log.push(EventKind::Note {
            text: format!("the run goes on up the test's own schedule from {rung:.1} dB"),
        });
        self.set_schedule_level(rung, true);
    }

    /// The test's own schedule in place of the short one: after a comparison that
    /// failed, or when a person takes the level over, at any time.
    pub(super) fn own_schedule_back(&mut self, mode: RunMode) {
        if let Some(s) = self.start.as_mut().filter(|s| !s.given_up) {
            s.given_up = !s.settled;
            s.settled = true;
            self.cfg.schedule = config::LevelSchedule {
                mode,
                ..s.own.clone()
            };
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Two responses, the second of them the drive four frames late and turned over.
    #[test]
    fn the_spectra_are_densities_in_the_stated_convention() {
        let (fs, nfft, n) = (1024.0, 256, 256 * 40);
        let mut state = 1u64;
        let mut noise = || {
            state = state
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (state >> 33) as f64 / (1u64 << 31) as f64 * 2.0 - 1.0
        };
        let x: Vec<f64> = (0..n).map(|_| noise()).collect();
        let half: Vec<f64> = x.iter().map(|v| 0.5 * v).collect();
        let late: Vec<f64> = (0..n)
            .map(|k| if k < 4 { 0.0 } else { -2.0 * x[k - 4] })
            .collect();
        let s = Spectra::of(&x, &[half, late], &[3, 7], 2, fs, nfft);
        assert_eq!((s.lines, s.frames, s.df_hz), (129, 79, 4.0));
        // The rms over every line is the signal's.
        let rms = (x.iter().map(|v| v * v).sum::<f64>() / n as f64).sqrt();
        assert!((s.drive_rms((0, 129)) / rms - 1.0).abs() < 0.03);
        let (h, coherence) = s.response(0);
        assert!((h[20].0 - 0.5).abs() < 1e-9 && h[20].1.abs() < 1e-9);
        assert!(coherence[20] > 1.0 - 1e-9);
        // Late by 4 frames at line 20, 80 Hz: the phase falls by 2 pi 80 4 / 1024.
        let (h, _) = s.response(1);
        let turn = -2.0 * std::f64::consts::PI * 80.0 * 4.0 / 1024.0;
        let want = (-2.0 * turn.cos(), -2.0 * turn.sin());
        assert!(
            (h[20].0 - want.0).abs() < 0.1 && (h[20].1 - want.1).abs() < 0.1,
            "{h:?}"
        );
        // The first with the second: E[y1 y2*] = 0.5 G_dd conj(H2).
        let (g, d) = (s.g_cc[20 * 3 + 1], s.g_dd[20]);
        assert!((g.0 / d - 0.5 * h[20].0).abs() < 1e-3);
        assert!((g.1 / d + 0.5 * h[20].1).abs() < 1e-3);
        assert!((s.g_cc[20 * 3].0 / s.auto[20 * 2] - 1.0).abs() < 1e-12);
    }
}
