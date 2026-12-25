//! A stored model in place of the identification: the check burst that is played
//! before the model is used, the model's frequency response taken and held for the
//! whole run, and the shortened start-up.
//!
//! The model stands in for the random part's identification and for nothing else. The
//! burst is the identification's own noise, never above the identification's level or
//! its drive limit, on a station started for it and parked after it, under every
//! protection the identification has. The tones and narrow bands start as they do
//! after an identification.

use super::live::Ladder;
use super::run::{lag_of, Ident, LimitCtl, Played, Runtime, MAX_LAG_S};
use super::status::{MixedEventKind, MixedOutcome, MixedPhase, MixedState, MixedTripKind};
use super::{MixedError, MixedService};
use crate::{line_grid, MixedConfig};
use hertzforge_dsp::check_burst::*;
use hertzforge_dsp::frf::CrossSpectra;
use hertzforge_random::service::config::PRETEST_STEP_MIN_BLOCKS;
use hertzforge_random::RunMode;
use std::sync::Arc;

/// A burst in progress.
pub(super) struct BurstRun {
    vrms: f64,
    /// Each channel's rms over the band at the burst's level, by the model.
    predicted: Vec<f64>,
    step: usize,
    /// Each channel's response the drive did not explain at the first step.
    noise: Vec<f64>,
    seconds: f64,
    /// Each channel's rms at the last step.
    latest: Vec<f64>,
}

/// A start at level: the comparisons made, and whether the run is still on it.
#[derive(Debug)]
pub(super) struct StartAtLevel {
    /// The level the floor engages at, and the schedule goes on from.
    from_db: f64,
    /// Both comparisons passed, one failed, or a person took the level over.
    settled: bool,
    /// The comparison at the present level passed, so the run may go on.
    passed_here: bool,
    /// The own schedule is back.
    given_up: bool,
    checks: Vec<StartCheck>,
}

/// The responses of a burst against the test's limits while it plays.
pub(super) struct LimitWatch {
    watch: BurstWatch,
    /// Each limited channel's own ceiling.
    ceilings: Vec<(u32, Vec<f64>)>,
    /// The floor's abort line at full level, the weight of each control in it and the
    /// lines that may be over it.
    abort: Option<(Vec<f64>, Vec<f64>, usize)>,
    band: (usize, usize),
    df: f64,
    pub(super) reached: Option<BurstLimit>,
    /// What had been read when it was.
    pub(super) read: Option<CutAt>,
}

/// The records of a burst up to where a limit was reached: the drive, then the model's
/// channels.
pub(super) struct CutAt {
    drive_rms: f64,
    drive_peak: f64,
    response_rms: Vec<f64>,
    response_peak: Vec<f64>,
}

impl Runtime {
    pub(super) fn cut_at(
        &self,
        drive: &[f64],
        controls: &[Vec<f64>],
        limits: &[Vec<f64>],
        monitors: &[Vec<f64>],
    ) -> CutAt {
        let channels = self.model_channels();
        let first_monitor = channels.len() - monitors.len();
        let of = |(k, c): (usize, &u32)| match self.controls.iter().position(|k| k == c) {
            Some(i) => &controls[i][..],
            None if k >= first_monitor => &monitors[k - first_monitor][..],
            None => {
                let i = self.limits.iter().position(|l| l.channel_index == *c);
                i.map_or(&[][..], |i| &limits[i][..])
            }
        };
        let records: Vec<&[f64]> = channels.iter().enumerate().map(of).collect();
        CutAt {
            drive_rms: record_rms(drive),
            drive_peak: peak_of(drive),
            response_rms: records.iter().map(|r| record_rms(r)).collect(),
            response_peak: records.iter().map(|r| peak_of(r)).collect(),
        }
    }
}

impl LimitWatch {
    /// Look at the records so far, the controls and then the limited channels. Whether one
    /// has reached a limit.
    pub(super) fn look(&mut self, controls: &[Vec<f64>], limits: &[Vec<f64>]) -> bool {
        let records: Vec<&[f64]> = controls.iter().chain(limits).map(Vec::as_slice).collect();
        if self.reached.is_some() || !self.watch.add(&records) {
            return self.reached.is_some();
        }
        let (watch, df) = (&self.watch, self.df);
        let at = |(l, measured, limit): (usize, f64, f64), channel_index| BurstLimit {
            channel_index,
            freq_hz: Some(l as f64 * df),
            measured,
            limit,
        };
        let mut limited = self.ceilings.iter().enumerate();
        let limited = limited.find_map(|(i, (channel, ceiling))| {
            let density = watch.density(controls.len() + i);
            Some(at(
                watch.over(&density, ceiling, self.band, 0)?,
                Some(*channel),
            ))
        });
        self.reached = limited.or_else(|| {
            let (line, weights, allowed) = self.abort.as_ref()?;
            let sum = weights.iter().sum::<f64>().max(1e-300);
            let mut together = vec![0.0; line.len()];
            for (i, w) in weights.iter().enumerate() {
                for (t, d) in together.iter_mut().zip(watch.density(i)) {
                    *t += w / sum * d;
                }
            }
            Some(at(watch.over(&together, line, self.band, *allowed)?, None))
        });
        self.reached.is_some()
    }
}

/// The drive and the responses of a run while a start at level compares them.
pub(super) struct Compared {
    lag: usize,
    nfft: usize,
    drive: Vec<f64>,
    controls: Vec<Vec<f64>>,
    sums: Vec<CrossSpectra>,
    /// Lines a tone or a band stood on.
    left_out: Vec<bool>,
    /// Frames to pass over until the response is all of the present level.
    skip: usize,
}

impl Compared {
    fn new(controls: usize, nfft: usize, lines: usize, lag: usize) -> Self {
        let mut c = Compared {
            lag,
            nfft,
            drive: Vec::new(),
            controls: vec![Vec::new(); controls],
            sums: Vec::new(),
            left_out: vec![false; lines],
            skip: 0,
        };
        c.restart();
        c
    }

    fn restart(&mut self) {
        self.drive.clear();
        self.controls.iter_mut().for_each(Vec::clear);
        self.sums = vec![CrossSpectra::new(self.nfft); self.controls.len()];
        self.left_out.iter_mut().for_each(|l| *l = false);
        self.skip = self.lag + self.nfft / 2;
    }

    pub(super) fn leave_out(&mut self, mask: &[bool]) {
        for (l, m) in self.left_out.iter_mut().zip(mask) {
            *l |= m;
        }
    }

    /// Take a batch's drive and responses, frame for frame, and sum the blocks that
    /// are whole.
    fn add(&mut self, drive: &[f64], controls: &[Vec<f64>], steady: bool) {
        if !steady || controls.iter().any(|c| c.len() != drive.len()) {
            self.restart();
            return;
        }
        let from = self.skip.min(drive.len());
        self.skip -= from;
        self.drive.extend(&drive[from..]);
        for (to, y) in self.controls.iter_mut().zip(controls) {
            to.extend(&y[from..]);
        }
        while self.drive.len() >= self.lag + self.nfft {
            for (sum, y) in self.sums.iter_mut().zip(&self.controls) {
                sum.add(&self.drive[..self.nfft], &y[self.lag..self.lag + self.nfft]);
            }
            self.drive.drain(..self.nfft / 2);
            for y in &mut self.controls {
                y.drain(..self.nfft / 2);
            }
        }
    }

    fn blocks(&self) -> usize {
        self.sums
            .iter()
            .map(CrossSpectra::blocks)
            .min()
            .unwrap_or(0)
    }
}

impl Runtime {
    /// The spectra of what was played from frame `from` on, the responses taken `lag`
    /// frames later: the controls, then each limit channel that is not one, then the monitors.
    pub(super) fn spectra_of(&self, played: &Played, from: usize, lag: usize) -> Identified {
        let mut channels = self.controls.clone();
        let late = |y: &Vec<f64>| y[from + lag..].to_vec();
        let mut responses: Vec<Vec<f64>> = played.controls.iter().map(late).collect();
        for (l, y) in self.limits.iter().zip(&played.limits) {
            if !channels.contains(&l.channel_index) {
                channels.push(l.channel_index);
                responses.push(late(y));
            }
        }
        channels.extend(self.table.monitors_beyond(&channels));
        responses.extend(played.monitors.iter().map(late));
        Identified {
            spectra: Spectra::of(
                &played.drive[from..played.drive.len() - lag],
                &responses,
                &channels,
                self.controls.len(),
                self.fs,
                self.nfft,
            ),
            lag_frames: lag,
        }
    }

    /// What a burst is watched by: every limited channel's ceiling and the floor's abort line.
    fn burst_watch(&self, cfg: &MixedConfig) -> LimitWatch {
        let of = |l: &LimitCtl| (l.channel_index, l.ceiling.clone());
        let abort = cfg.floor().map(|f| {
            let gain = 10f64.powf(f.abort_db.1 / 10.0);
            let line = |t: &f64| if *t > 0.0 { t * gain } else { f64::INFINITY };
            (
                self.target.iter().map(line).collect(),
                cfg.control.channels.iter().map(|c| c.weight).collect(),
                cfg.limits.max_lines_out,
            )
        });
        LimitWatch {
            watch: BurstWatch::new(self.controls.len() + self.limits.len(), self.fs, self.nfft),
            ceilings: self.limits.iter().map(of).collect(),
            abort,
            band: self.band,
            df: self.df,
            reached: None,
            read: None,
        }
    }

    /// The channels a stored model answers for, in order.
    fn model_channels(&self) -> Vec<u32> {
        let mut all = self.controls.clone();
        for l in &self.limits {
            if !all.contains(&l.channel_index) {
                all.push(l.channel_index);
            }
        }
        all.extend(self.table.monitors_beyond(&all));
        all
    }

    /// Hand the batch's drive and responses to a start at level's comparison.
    pub(super) fn keep_compared(&mut self) {
        let steady = self.step.level.settled() && self.step.random.settled();
        let r = &mut self.step.records;
        if let Some(c) = self.compared.as_mut() {
            c.add(&r.drive, &r.control, steady);
        }
        r.drive.clear();
    }
}

fn blocked(text: impl Into<String>) -> MixedError {
    MixedError::BadState(text.into())
}

/// How long the drive plays in this test's own identification and in a check burst.
pub fn check_times(cfg: &MixedConfig, fs_hz: f64) -> CheckTimes {
    let (nfft, _) = line_grid(cfg, fs_hz);
    let hop = nfft / 2;
    let played = |hops: usize| {
        (hops * hop + nfft) as f64 / fs_hz + MAX_LAG_S + 2.0 * super::run::SYSID_RAMP_S
    };
    let record = ((CHECK_BURST_S * fs_hz / hop as f64).ceil() as usize).max(CHECK_BURST_MIN_FRAMES);
    CheckTimes {
        identification_s: USUAL_LEVEL_STEPS as f64 * played(super::run::PROBE_FRAMES)
            + played(super::run::SYSID_FRAMES),
        burst_s: CHECK_BURST_STEPS_DB.len() as f64 * played(PRETEST_STEP_MIN_BLOCKS)
            + played(record),
        at_level_s: played(PRETEST_STEP_MIN_BLOCKS) + played(record),
    }
}

/// How loud a check burst from the model `m` is. It plays what the model was measured at,
/// or less: the model predicts the controls together no higher than the identification
/// level, and no channel over its peak in the test's background at full level (the tones
/// only add to it); and the drive is within the identification's limit.
pub fn burst_plan(
    cfg: &MixedConfig,
    fs_hz: f64,
    m: &StoredResponse,
) -> Result<BurstPlan, MixedError> {
    let (nfft, band) = line_grid(cfg, fs_hz);
    let (lines, df_hz) = (nfft / 2 + 1, fs_hz / nfft as f64);
    let floor = cfg
        .floor()
        .ok_or_else(|| blocked("the test has no background"))?;
    let floor = floor
        .breakpoints
        .interpolate(df_hz, (lines - 1) as f64 * df_hz);
    let floor = floor.map_err(|e| blocked(e.to_string()))?;
    let full = 10f64.powf(cfg.schedule.table_db.last().copied().unwrap_or(0.0) / 10.0);
    let target: Vec<f64> = (0..lines)
        .map(|l| full * floor.psd.get(l).copied().unwrap_or(0.0))
        .collect();
    let crest = noise_crest(band.1 as f64 * df_hz, check_times(cfg, fs_hz).at_level_s);
    let noise = BurstNoise {
        shape: vec![1.0 / ((band.1 - band.0) as f64 * df_hz); lines],
        band,
        df_hz,
        drive_crest: crest,
        response_crest: crest,
    };
    // The controls together, as the identification's level is read.
    let weights: Vec<f64> = cfg.control.channels.iter().map(|c| c.weight).collect();
    let sum = weights.iter().sum::<f64>().max(1e-300);
    let gains = noise.gains(m);
    let square: f64 = weights.iter().zip(&gains).map(|(w, u)| w * u * u).sum();
    let composite: Vec<f64> = (0..lines)
        .map(|l| {
            let of = |(w, h): (&f64, &Vec<(f64, f64)>)| w * (h[l].0 * h[l].0 + h[l].1 * h[l].1);
            weights.iter().zip(&m.h).map(of).sum::<f64>() / sum
        })
        .collect();
    let ceilings: Vec<(u32, Vec<f64>)> = (cfg.limits.limit_profiles.iter())
        .map(|p| (p.channel_index, p.resp_ceiling.clone()))
        .collect();
    let test = at_full_level(m, &composite, &target, &ceilings, band, df_hz, crest);
    let (target_g, _, limit) = super::live::identification_level(cfg);
    let mut caps = vec![
        (m.drive_vrms, BurstCap::Model),
        (target_g / (square / sum).sqrt(), BurstCap::Identification),
        (limit, BurstCap::DriveLimit),
    ];
    // Under what would cut it, too: see [`LimitWatch`].
    for (channel, ceiling) in &ceilings {
        let at = m.channels.iter().position(|c| c == channel);
        let power = at.map(|i| {
            m.h[i]
                .iter()
                .map(|h| h.0 * h.0 + h.1 * h.1)
                .collect::<Vec<_>>()
        });
        caps.extend(power.and_then(|p| noise.under(&p, ceiling, 0)));
    }
    if let Some(f) = cfg.floor() {
        let up = 10f64.powf(f.abort_db.1 / 10.0) / full;
        let line = |t: &f64| if *t > 0.0 { t * up } else { f64::INFINITY };
        let line: Vec<f64> = target.iter().map(line).collect();
        caps.extend(noise.under(&composite, &line, cfg.limits.max_lines_out));
    }
    let held = |c: u32| {
        cfg.control.channels.iter().any(|k| k.channel_index == c)
            || ceilings.iter().any(|(k, _)| *k == c)
    };
    noise.plan(m, &caps, test, held).ok_or_else(|| {
        blocked(
            "the model predicts no response to its own drive, so no check burst can be made \
             from it",
        )
    })
}

impl MixedService {
    /// Whether the run holds a stored model instead of an identification.
    pub fn model_held(&self) -> bool {
        self.held
    }

    /// What this run's own identification measured; `None` before one and in a run on a
    /// held model.
    pub fn identified(&self) -> Option<&Arc<Identified>> {
        self.rt.as_ref()?.identified.as_ref()
    }

    /// The floor's band on the run's line grid, the end left out, once it is armed.
    pub fn band(&self) -> (usize, usize) {
        self.rt.as_ref().map_or((0, 0), |r| r.band)
    }

    /// The run's frame length, once it is armed.
    pub fn frame_length(&self) -> usize {
        self.rt.as_ref().map_or(0, |r| r.nfft)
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

    /// What the last check burst begun has driven so far, seconds, also when it was cut short.
    pub fn check_burst_seconds(&self) -> f64 {
        self.burst_s
    }

    fn fits(&self, m: &StoredResponse) -> Result<&Runtime, MixedError> {
        let rt = self.rt.as_deref().ok_or_else(|| blocked("not armed"))?;
        if !m.fits(&rt.model_channels(), rt.lines, rt.band) {
            return Err(blocked(
                "the model does not fit this test's lines or channels",
            ));
        }
        Ok(rt)
    }

    /// Where the burst that is playing has come to, by the last step up to its level.
    pub fn burst_now(&self) -> Option<BurstNow> {
        let run = self.burst.as_ref()?;
        Some(BurstNow {
            part: run.step,
            seconds: run.seconds,
            response_rms: run.latest.clone(),
        })
    }

    /// Set up a check burst from the model's response, as loud as [`burst_plan`] says. It
    /// is played before the model is used, and may be played again once a test has ended by
    /// itself.
    pub fn begin_check_burst(&mut self, m: &StoredResponse) -> Result<(), MixedError> {
        let ended = self.state == MixedState::Stopped
            && self.outcome == Some(MixedOutcome::Completed)
            && self.trip.is_none();
        let before = matches!(self.state, MixedState::Idle | MixedState::SysId);
        if !(before || ended) || self.burst.is_some() {
            return Err(blocked(format!(
                "a check burst does not begin from {}",
                self.state.name()
            )));
        }
        let fs = self.fits(m)?.fs;
        let plan = burst_plan(&self.cfg, fs, m)?;
        let vrms = plan.drive.rms;
        self.burst_s = 0.0;
        self.burst = Some(BurstRun {
            vrms,
            predicted: (plan.burst.iter().enumerate())
                .map(|(i, b)| m.predicts(i, b.rms))
                .collect(),
            step: 0,
            noise: Vec::new(),
            seconds: 0.0,
            latest: Vec::new(),
        });
        // Clipping is judged for this burst alone.
        if let Some(rt) = self.rt.as_mut() {
            if ended {
                rt.forget_drive();
            }
            rt.step.overloads.clear();
        }
        self.set_state(MixedState::SysId);
        self.log.push(
            0.0,
            MixedEventKind::Note {
                text: format!(
                    "check burst: {vrms:.4} V rms for {CHECK_BURST_S:.0} s, after steps up to it"
                ),
            },
        );
        Ok(())
    }

    /// Play the next part of the burst: a step up, or the record. `None` while it goes
    /// on, and when a protection aborted the run (the state then says so). Nothing is
    /// playing when this returns.
    pub fn check_burst_step(&mut self) -> Result<Option<BurstEnd>, MixedError> {
        let mut run = self
            .burst
            .take()
            .ok_or_else(|| blocked("no check burst is in progress"))?;
        let cancel = self.sysid_cancel.clone();
        let rt = self.rt.as_mut().ok_or_else(|| blocked("not armed"))?;
        let step_db = CHECK_BURST_STEPS_DB.get(run.step).copied();
        let hops = match step_db {
            Some(_) => PRETEST_STEP_MIN_BLOCKS,
            None => ((CHECK_BURST_S * rt.fs / rt.hop as f64).ceil() as usize)
                .max(CHECK_BURST_MIN_FRAMES),
        };
        let gain = 10f64.powf(step_db.unwrap_or(0.0) / 20.0);
        let from = rt.step.frames;
        let mut watch = rt.burst_watch(&self.cfg);
        let played = rt.play_noise(run.vrms * gain, hops, &cancel, None, Some(&mut watch));
        run.seconds += (rt.step.frames - from) as f64 / rt.fs;
        self.burst_s = run.seconds;
        let seconds = run.seconds;
        let limited = watch.reached.zip(watch.read);
        let limited = limited.map(|(limit, read)| BurstEnd::LimitReached {
            limit,
            drive_rms: read.drive_rms,
            response_rms: read.response_rms,
            drive_peak: read.drive_peak,
            response_peak: read.response_peak,
            seconds,
        });
        if let Some(t) = rt.take_step_trip() {
            // The station came down by an abort, or a fault, after a limit was reached.
            let limited = limited.filter(|_| matches!(t.kind, MixedTripKind::Station { .. }));
            let part = t.part.map(|i| self.cfg.parts[i].id.clone());
            self.latch_trip(t.kind, part);
            if let Some(rt) = self.rt.as_mut() {
                rt.emergency();
            }
            self.outcome = Some(MixedOutcome::Aborted);
            self.set_state(MixedState::Aborted);
            return Ok(limited);
        }
        let played = match played {
            Ok(p) => p,
            Err(e) => {
                self.outcome = Some(MixedOutcome::Aborted);
                self.set_state(MixedState::Aborted);
                return Err(e);
            }
        };
        let rt = self.rt.as_mut().ok_or_else(|| blocked("not armed"))?;
        if limited.is_some() {
            return Ok(limited);
        }
        let lag = lag_of(
            &played.drive,
            &played.controls,
            rt.fs,
            (MAX_LAG_S * rt.fs) as usize,
        );
        let found = rt.spectra_of(&played, 0, lag);
        let (band, spectra) = (rt.band, found.spectra);
        let response_peak = || {
            let all = played.controls.iter().chain(&played.limits);
            all.map(|r| peak_of(r)).collect()
        };
        let Some(step_db) = step_db else {
            return Ok(Some(BurstEnd::Recorded(Box::new(CheckBurst {
                lag_frames: lag,
                drive_rms: spectra.drive_rms(band),
                response_rms: spectra.response_rms(band),
                drive_peak: peak_of(&played.drive),
                response_peak: response_peak(),
                seconds: run.seconds,
                overloaded: rt.step.overloads.clone(),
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
                drive_peak: peak_of(&played.drive),
                response_peak: response_peak(),
                seconds: run.seconds,
            }));
        }
        if run.noise.is_empty() {
            run.noise = read.unexplained;
        }
        run.latest = read.response_rms;
        run.step += 1;
        self.burst = Some(run);
        Ok(None)
    }

    /// Use the stored model's response in place of an identification, and hold it:
    /// the run goes to its coherence gate. The delay, and the coherence wherever it is
    /// the lower, come from `burst`, which was measured on this setup.
    pub fn adopt_model(
        &mut self,
        m: &StoredResponse,
        burst: &CheckBurst,
    ) -> Result<(), MixedError> {
        // From idle, by the burst of a check made a moment before this run.
        if !matches!(self.state, MixedState::Idle | MixedState::SysId) || self.burst.is_some() {
            return Err(blocked(format!(
                "a stored model is taken after its check burst; the run is {}",
                self.state.name()
            )));
        }
        let band = self.fits(m)?.band;
        if burst.spectra.channels != m.channels {
            return Err(blocked("the check burst read other channels"));
        }
        let id = &self.cfg.identification;
        let trust = (id.trust_coherence, id.trust_h_floor_frac);
        let weights: Vec<f64> = self.cfg.control.channels.iter().map(|c| c.weight).collect();
        let (h, coherence): (Vec<_>, Vec<_>) = m.held(&burst.spectra, band).into_iter().unzip();
        let square = |h: &Vec<(f64, f64)>| h.iter().map(|h| h.0 * h.0 + h.1 * h.1).collect();
        let power: Vec<Vec<f64>> = h.iter().map(square).collect();
        let nc = weights.len();
        let Some(rt) = self.rt.as_mut() else {
            return Err(blocked("not armed"));
        };
        for l in &mut rt.limits {
            if let Some(i) = m.channels.iter().position(|c| *c == l.channel_index) {
                l.h_mag2.clone_from(&power[i]);
            }
        }
        let (controls, power) = (h[..nc].to_vec(), power[..nc].to_vec());
        let coherence = coherence[..nc].to_vec();
        rt.ident = Ident::of(
            controls,
            power,
            coherence,
            &weights,
            band,
            trust,
            burst.lag_frames,
        );
        self.held = true;
        self.log.push(
            0.0,
            MixedEventKind::Note {
                text: "the stored model is held: the run does not change its frequency response"
                    .into(),
            },
        );
        self.set_state(MixedState::CoherenceGate);
        Ok(())
    }

    /// Shorten the start-up of a run on a held model: the floor engages at
    /// [`START_AT_LEVEL_DB`] and its response is compared with the model's prediction
    /// before the other parts come in; then every part goes to full level together and
    /// the response is compared again before the time at full level counts. A
    /// comparison that fails puts the test's own schedule back. The soft start, the
    /// ramps and every protection stay.
    pub fn start_at_level(&mut self) -> Result<(), MixedError> {
        if self.state != MixedState::CoherenceGate || !self.held {
            return Err(blocked(format!(
                "only a run that has just taken a stored model starts at level; the run is {}",
                self.state.name()
            )));
        }
        if self.run_mode != RunMode::Auto {
            return Err(blocked("a manual schedule has no start-up to shorten"));
        }
        let full = self.full_level_db();
        if full <= START_AT_LEVEL_DB {
            return Err(blocked(format!(
                "the test's own full level, {full:.1} dB, is no higher than the level a start at \
                 level begins at"
            )));
        }
        if let Some(rt) = self.rt.as_mut() {
            let n = rt.controls.len();
            rt.compared = Some(Compared::new(n, rt.nfft, rt.lines, rt.ident.lag));
            rt.step.keep_drive = true;
        }
        self.start = Some(StartAtLevel {
            from_db: START_AT_LEVEL_DB,
            settled: false,
            passed_here: false,
            given_up: false,
            checks: Vec::new(),
        });
        Ok(())
    }

    fn full_level_db(&self) -> f64 {
        self.cfg.schedule.table_db.last().copied().unwrap_or(0.0)
    }

    /// Whether the shortened start-up is under way.
    pub(super) fn starting_short(&self) -> bool {
        self.start.as_ref().is_some_and(|s| !s.settled)
    }

    /// The level the floor engages at.
    pub(super) fn start_level_db(&self) -> f64 {
        let own = self.cfg.schedule.start_db;
        self.start.as_ref().map_or(own, |s| s.from_db)
    }

    /// Whether the run must wait for a comparison at this level.
    pub(super) fn start_waits(&self) -> bool {
        self.start
            .as_ref()
            .is_some_and(|s| !s.settled && !s.passed_here)
    }

    /// The run went on to its next level: that one is compared too.
    pub(super) fn start_level_left(&mut self) {
        if let Some(s) = self.start.as_mut() {
            s.passed_here = false;
        }
        if let Some(c) = self.rt.as_mut().and_then(|r| r.compared.as_mut()) {
            c.restart();
        }
    }

    /// Once the comparison at this level rests on enough blocks, judge it: the response
    /// against the model's prediction for the drive that was played, line by line, at
    /// each control by itself, the lines of the tones and the bands left out.
    pub(super) fn check_start(&mut self) {
        if !self.start_waits() || self.ending.is_some() {
            return;
        }
        let begin = 10f64.powf(START_AT_LEVEL_DB / 20.0);
        let at_full = self.at_full();
        let phase = self.phase;
        let Some(rt) = self.rt.as_mut() else { return };
        let at_level = match phase {
            MixedPhase::FloorOnly => rt.step.level.target() >= 0.999 * begin,
            MixedPhase::Running => at_full,
            _ => false,
        };
        let Some(c) = rt.compared.as_mut() else {
            return;
        };
        if !at_level {
            c.restart();
            return;
        }
        if c.blocks() < START_BLOCKS {
            return;
        }
        let band = rt.band;
        let lines: Vec<usize> = (band.0..band.1).filter(|&k| !c.left_out[k]).collect();
        let mut worst = (0.0f64, 0u32);
        for ((sum, h), &channel) in c.sums.iter().zip(&rt.ident.h).zip(&rt.controls) {
            let model: Vec<f64> = h.iter().map(|h| h.0 * h.0 + h.1 * h.1).collect();
            let (h, coherence) = sum.h1_with_coherence();
            let share = lines_out(&h, &coherence, &model, &lines);
            if share > worst.0 || worst.1 == 0 {
                worst = (share, channel);
            }
        }
        let level_db = if at_full {
            self.full_level_db()
        } else {
            START_AT_LEVEL_DB
        };
        let enough = 2 * lines.len() >= band.1 - band.0;
        let passed = enough && worst.0 <= START_LINES_OUT;
        let mut said = start_words(level_db, worst);
        if !enough {
            said = format!(
                "at {level_db:.1} dB, only {} of the band's {} lines are clear of the tones and \
                 the bands, and a comparison needs half of them",
                lines.len(),
                band.1 - band.0
            );
        }
        if let Some(s) = self.start.as_mut() {
            s.checks.push(StartCheck {
                level_db,
                lines_out: worst.0,
                passed,
            });
            s.passed_here = passed;
            s.settled = passed && at_full;
        }
        let word = if passed { "" } else { " given up" };
        self.note(format!("start at level{word}: {said}"));
        if !passed {
            self.start_gives_up();
        }
        self.stop_comparing();
    }

    fn note(&mut self, text: String) {
        let t = self.t_s();
        self.log.push(t, MixedEventKind::Note { text });
    }

    /// Once nothing is left to compare, the drive is no longer kept.
    fn stop_comparing(&mut self) {
        if self.starting_short() {
            return;
        }
        if let Some(rt) = self.rt.as_mut() {
            rt.compared = None;
            rt.step.keep_drive = false;
        }
    }

    /// Go on by the test's own schedule. The level is never raised by it.
    fn start_gives_up(&mut self) {
        self.own_schedule_back();
        let sch = &self.cfg.schedule;
        let db = if self.phase == MixedPhase::FloorOnly {
            sch.start_db.min(START_AT_LEVEL_DB)
        } else {
            let under = |l: &&f64| **l <= START_AT_LEVEL_DB + 1e-9;
            let rung = sch.table_db.iter().rev().find(under);
            rung.copied().unwrap_or(START_AT_LEVEL_DB)
        };
        let ramp_s = self.cfg.level_ramp_s.max(self.cfg.part_ramp_s);
        let started = self.ladder.started;
        self.ladder = Ladder::at(&sch.table_db, db);
        self.ladder.started = started;
        self.at_start_at = None;
        if let Some(s) = self.start.as_mut() {
            s.from_db = db;
        }
        if let Some(rt) = self.rt.as_mut() {
            let frames = (ramp_s * rt.fs).max(1.0);
            rt.step.level.go(10f64.powf(db / 20.0), frames);
        }
        self.note(format!(
            "the run goes on up the test's own schedule from {db:.1} dB"
        ));
    }

    /// The test's own schedule in place of the short one: after a comparison that
    /// failed, or when a person takes the level over.
    pub(super) fn own_schedule_back(&mut self) {
        if let Some(s) = self.start.as_mut().filter(|s| !s.settled) {
            s.given_up = true;
            s.settled = true;
        }
        self.stop_comparing();
    }
}
