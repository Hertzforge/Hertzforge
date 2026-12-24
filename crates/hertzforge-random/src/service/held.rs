//! A stored model in place of the identification: the check burst that is played
//! before the model is used, the model's frequency response adopted and held for the
//! whole run, and the shortened start-up.
//!
//! The burst is the identification's own excitation, never above the identification's
//! level, its drive limit or the test itself ([`burst_plan`]), and every segment of it is an
//! identification segment ([`RandomService::sysid_segment`]) with every protection
//! that has. A held model is never updated by the loop, and it changes no limit: the
//! drive ceiling and abort, the envelope, the coherence gate, the change cap and the
//! channel limits read the test's setup.

use super::*;
pub use hertzforge_dsp::check_burst::*;
use hertzforge_dsp::frf::CrossSpectra;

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
    /// Each channel's rms over the last segment.
    latest: Vec<f64>,
    segments: usize,
    seconds: f64,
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

/// How long the drive plays in this test's own identification of `segments` segments,
/// `referenced` when it first finds its level, and in a check burst.
pub fn check_times(lc: &LoopConfig, referenced: bool, segments: usize) -> CheckTimes {
    let whole = |frames: f64| {
        let window = lc.window_len().max(1) as f64;
        (frames / window).ceil() * window / lc.fs_hz
    };
    let blocks = |n: usize| (n + 1) as f64 * lc.nfft as f64 / 2.0;
    let step = whole(config::PRETEST_SETTLE_S * lc.fs_hz + blocks(config::PRETEST_STEP_MIN_BLOCKS));
    let found = if referenced {
        USUAL_LEVEL_STEPS as f64 * step
    } else {
        0.0
    };
    let own = segments.max(1) as f64 * lc.segment_seconds();
    let record = whole((CHECK_BURST_S * lc.fs_hz).max(blocks(CHECK_BURST_MIN_FRAMES)));
    CheckTimes {
        identification_s: found + own.max(whole(lc.fs_hz + 8.0 * lc.nfft as f64)),
        burst_s: CHECK_BURST_STEPS_DB.len() as f64 * step + record,
        at_level_s: step + record,
    }
}

/// How loud a check burst from the model `m` is. It plays what the model was measured at,
/// or less: the model predicts the controls together no higher than the identification
/// level, and no channel over its peak in the test at full level; and the drive is within
/// the identification's limit.
pub fn burst_plan(
    cfg: &config::RandomTestConfig,
    lc: &LoopConfig,
    m: &StoredResponse,
) -> Result<BurstPlan, ServiceError> {
    let grid = Grid::derive(cfg, lc)?;
    let (band, df_hz) = (grid.band, grid.df_hz);
    let (shape, unit) = RandomService::sysid_shape_of(cfg, &grid.full_target, band, df_hz);
    if unit <= 0.0 {
        return Err(blocked("the identification has no excitation in the band"));
    }
    // The controls together for 1 V^2/Hz on every line; off the band the model may know
    // nothing.
    let gains: Vec<Vec<f64>> = (m.h.iter().take(cfg.control.channels.len()))
        .map(|h| {
            let lines = h.iter().enumerate();
            lines
                .map(|(l, h)| {
                    if (band.0..band.1).contains(&l) {
                        h.0 * h.0 + h.1 * h.1
                    } else {
                        0.0
                    }
                })
                .collect()
        })
        .collect();
    let composite = composite_psd(&gains, &cfg.control.weights(), cfg.control.mode)
        .map_err(|e| ServiceError::Config(ConfigError::BadControl(e.to_string())))?;
    let mut limit = cfg.drive_ceiling_vrms;
    if let Some(most) = cfg.pretest_max_vrms {
        limit = limit.min(most);
    }
    let own = match cfg.pretest_reference_db {
        Some(db) => {
            let on: Vec<f64> = composite.iter().zip(&shape).map(|(c, p)| c * p).collect();
            let gain = RandomService::inband_rms(&on, band, df_hz);
            RandomService::inband_rms(&grid.full_target, band, df_hz) * 10f64.powf(db / 20.0) / gain
        }
        None => RandomService::legacy_sysid_drive_of(cfg, unit).1,
    };
    let crest = noise_crest(band.1 as f64 * df_hz, check_times(lc, true, 1).at_level_s);
    let full = 10f64.powf(cfg.schedule.table_db.last().copied().unwrap_or(0.0) / 10.0);
    let target: Vec<f64> = grid.full_target.iter().map(|t| t * full).collect();
    let ceilings: Vec<(u32, Vec<f64>)> = (cfg.limit_profiles.iter())
        .map(|p| (p.channel_index, p.resp_ceiling.clone()))
        .collect();
    let test = at_full_level(m, &composite, &target, &ceilings, band, df_hz, crest);
    let noise = BurstNoise {
        shape,
        band,
        df_hz,
        drive_crest: crest,
        response_crest: crest,
    };
    let caps = [
        (m.drive_vrms, BurstCap::Model),
        (own, BurstCap::Identification),
        (limit, BurstCap::DriveLimit),
    ];
    noise.plan(m, &caps, test).ok_or_else(|| {
        blocked(
            "the model predicts no response to its own drive, so no check burst can be made \
             from it",
        )
    })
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
        let channels = self.identified_channels();
        if !m.fits(&channels, self.loop_cfg.nbins(), self.band) {
            return Err(blocked(
                "the model does not fit this test's lines or channels",
            ));
        }
        Ok(())
    }

    /// Where the burst that is playing has come to, by its last segment.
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
    pub fn begin_check_burst(&mut self, m: &StoredResponse) -> Result<(), ServiceError> {
        let ended = self.state == RunState::Stopped && self.trip.is_none();
        if !(self.state == RunState::SysId || ended) || self.burst.is_some() {
            return Err(ServiceError::BadState(format!(
                "begin_check_burst from {:?}",
                self.state
            )));
        }
        self.fits(m)?;
        let plan = burst_plan(&self.cfg, &self.loop_cfg, m)?;
        let (shape, _) = self.sysid_shape();
        let vrms = plan.drive.rms;
        let predicted = plan.burst.iter().map(|b| b.rms).collect();
        self.schedule_level_db = self
            .cfg
            .pretest_reference_db
            .unwrap_or(self.cfg.sysid_level_db);
        // The drive a run that is over still had to come is none of this burst's.
        if ended {
            self.suspend_plant();
            if let Some(synth) = self.synth.as_mut() {
                synth.scale_carry(0.0);
            }
        }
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
            latest: Vec::new(),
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
        run.latest.clear();
        for (rec, &slot) in run.responses.iter_mut().zip(&slots) {
            let y = seg.channel(slot);
            if y.len() != drive.len() {
                return Err(ServiceError::Plant(format!(
                    "a check burst segment returned {} response samples against {} of drive",
                    y.len(),
                    drive.len()
                )));
            }
            let power = y.iter().map(|v| v * v).sum::<f64>() / y.len().max(1) as f64;
            run.latest.push(power.sqrt());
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
            drive_peak: peak_of(&run.drive),
            response_peak: run.responses.iter().map(|r| peak_of(r)).collect(),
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
        let predicted: Vec<f64> = run.predicted.iter().map(|p| p * gain).collect();
        let read = read_step(&spectra, self.band, &predicted, &run.noise);
        if let Some((i, measured_rms, predicted_rms)) = read.over {
            self.suspend_plant();
            return Ok(Some(BurstEnd::OverPrediction {
                channel_index: spectra.channels[i],
                measured_rms,
                predicted_rms,
                step_db,
                drive_rms: spectra.drive_rms(self.band),
                response_rms: read.response_rms,
                drive_peak: peak_of(&run.drive),
                response_peak: run.responses.iter().map(|r| peak_of(r)).collect(),
                seconds: run.seconds,
            }));
        }
        if run.noise.is_empty() {
            run.noise = read.unexplained;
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
        let per_channel: Vec<ChannelEstimate> = m.held(&burst.spectra, self.band);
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
            let share = lines_out(&h, &coherence, model, &lines);
            if share > worst.0 || worst.1 == 0 {
                worst = (share, channel);
            }
        }
        let level_db = self.schedule_level_db;
        let full = self.cfg.schedule.full_db();
        let passed = worst.0 <= START_LINES_OUT;
        let said = start_words(level_db, worst);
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
