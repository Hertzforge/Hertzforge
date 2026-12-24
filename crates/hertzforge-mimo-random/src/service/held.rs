//! A stored model in place of the identification: the check burst that is played
//! before the model is used (and, when asked, after the run), the model's frequency
//! response adopted and held for the whole run, and the shortened start-up.
//!
//! The burst is the identification's own signal: flat uncorrelated random on every
//! drive, never above a drive's identification limit, with every protection the
//! identification has. A held model is never updated by the loop, and it changes no
//! limit: the ceilings, the aborts, the gates and the change caps read the setup.

use super::*;

/// How long the check burst records, seconds.
pub const CHECK_BURST_S: f64 = 40.0;
/// The fewest Welch frames the burst records, and the fewest for each drive.
pub const CHECK_BURST_MIN_FRAMES: usize = 16;
pub const CHECK_BURST_FRAMES_PER_DRIVE: usize = 4;
/// The burst rises to its level in these steps, dB below it, one segment each. The
/// response is looked at after each step before the next one. On a station that holds a
/// segment or more, a step is played until a segment is a response to it.
pub const CHECK_BURST_STEPS_DB: [f64; 3] = [-20.0, -10.0, 0.0];
/// A response this many dB over what the model predicts at a step and its own noise floor
/// together ends the burst, whichever of the two is larger. The floor is what the channel,
/// a control or a limit, read over the band with the drives off, right after the run was
/// armed, so noise by itself does not end one.
pub const CHECK_BURST_MARGIN_DB: f64 = 10.0;

/// The level a start at level begins at, dB.
pub const START_AT_LEVEL_DB: f64 = -6.0;
/// A line is out when the response is this many dB from what the model predicts for
/// the drive that was played.
pub const START_LINE_DB: f64 = 3.0;
/// The share of its lines that any one controlled quantity may have out.
pub const START_LINES_OUT: f64 = 0.03;

/// The largest share of the band's lines that are out at one controlled quantity, and
/// which one that is.
fn worst_share(
    band: (usize, usize),
    controls: usize,
    is_out: impl Fn(usize, usize) -> bool,
) -> (f64, usize) {
    let out = |i: usize| (band.0..band.1).filter(|&line| is_out(line, i)).count();
    let mut worst = (0, 0);
    for i in 0..controls {
        let count = out(i);
        if count > worst.0 {
            worst = (count, i);
        }
    }
    (worst.0 as f64 / (band.1 - band.0).max(1) as f64, worst.1)
}

/// Whether a response ends the burst: see [`CHECK_BURST_MARGIN_DB`]. All three are rms over
/// the band.
fn over_prediction(measured: f64, predicted: f64, noise: f64) -> bool {
    let margin = 10f64.powf(CHECK_BURST_MARGIN_DB / 20.0);
    measured > margin * predicted.hypot(noise)
}

/// What a burst recorded. Responses are the controls, then the limit channels.
#[derive(Debug, Clone)]
pub struct CheckBurst {
    /// The spectral matrices and the frames behind them.
    pub estimate: Estimate,
    /// Physical frequency response, responses by drives.
    pub frf: MatrixStack,
    /// Multiple coherence of each response with the drives, line-major.
    pub coherence: Vec<f64>,
    /// The controls' level relative to the reference, dB.
    pub level_db: f64,
    pub lag_frames: usize,
    /// Each drive's rms as played at the burst's level, volts.
    pub drive_rms: Vec<f64>,
    /// Each response's rms over the band at the burst's level, its own units.
    pub response_rms: Vec<f64>,
    /// How long the drives played, the steps included, seconds.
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
        drive_rms: Vec<f64>,
        response_rms: Vec<f64>,
        seconds: f64,
    },
}

/// A burst in progress.
pub(super) struct BurstRun {
    vrms: Vec<f64>,
    /// Each response's rms over the band at the burst's level, by the model.
    predicted: Vec<f64>,
    step: usize,
    /// Segments left to play before one is a response to this step.
    unheard: usize,
    acc: Option<Estimate>,
    /// How long the drives played, and how long of it is in the record.
    seconds: f64,
    recorded_s: f64,
}

/// One comparison of a loop's response with the model's prediction, on the way to
/// full level.
#[derive(Debug, Clone, PartialEq)]
pub struct StartCheck {
    pub level_db: f64,
    /// The share of lines out, 0 to 1.
    pub lines_out: f64,
    pub passed: bool,
}

/// A start at level: the setup's own schedule, kept to fall back on, and the
/// comparisons made.
pub(super) struct StartAtLevel {
    own: LevelSchedule,
    /// Both comparisons passed, or one failed and the own schedule is back.
    settled: bool,
    /// The comparison at the present level passed, so the schedule may go on.
    passed_here: bool,
    /// A comparison failed this loop: the schedule's next step is the drop.
    drop_due: bool,
    checks: Vec<StartCheck>,
}

impl MimoRandomService {
    /// Whether the run holds a stored model instead of an identification.
    pub fn model_held(&self) -> bool {
        self.held
    }

    /// The comparisons a start at level made, oldest first.
    pub fn start_checks(&self) -> &[StartCheck] {
        self.start.as_ref().map(|s| &s.checks[..]).unwrap_or(&[])
    }

    /// Whether the run is on the shortened start-up: `false` when it never was, and
    /// from the moment a comparison put the setup's own schedule back.
    pub fn starts_at_level(&self) -> bool {
        self.start
            .as_ref()
            .is_some_and(|s| s.checks.iter().all(|c| c.passed))
    }

    /// Whether a burst can be played: once the noise floor is measured, or after a run
    /// that stopped cleanly.
    fn burst_may_play(&self) -> bool {
        match self.state {
            MimoState::SysId => self.ident_run.is_none(),
            MimoState::Stopped => self.trip.is_none() && self.plant_loop.is_some(),
            _ => false,
        }
    }

    /// Set up a check burst. `frf` is the model's response, the controls then the
    /// limit channels by the drives, a number on every line of the band; `vrms` is
    /// what each drive played over the band when the model was measured. The burst
    /// plays that, or less: the level is lowered until the model predicts the controls
    /// no higher than the setup's identification level and each drive is within its
    /// identification limit. It is never raised.
    pub fn begin_check_burst(&mut self, frf: &MatrixStack, vrms: &[f64]) -> Result<(), MimoError> {
        if !self.burst_may_play() {
            return Err(MimoError::BadState(format!(
                "the check burst is played after the noise floor or after a clean stop; the run \
                 is {:?}",
                self.state
            )));
        }
        let n = self.n_c + self.n_l;
        if frf.dims() != (self.lines, n, self.n_d) || vrms.len() != self.n_d {
            return Err(MimoError::Blocked(
                "the model does not fit this test's grid or channels".into(),
            ));
        }
        let mut g_dd = HermitianStack::zeros(self.lines, self.n_d);
        let bw = (self.band.1 - self.band.0) as f64 * self.df_hz;
        for line in self.band.0..self.band.1 {
            for (k, v) in vrms.iter().enumerate() {
                g_dd.set(line, k, k, C64::new(v * v / bw, 0.0));
            }
        }
        let g_rr = la(pool::response_from_drive(frf, &g_dd, self.band))?;
        let mut g_cc = HermitianStack::zeros(self.lines, self.n_c);
        for line in self.band.0..self.band.1 {
            for i in 0..self.n_c {
                for j in i..self.n_c {
                    g_cc.set(line, i, j, g_rr.get(line, i, j));
                }
            }
        }
        let level = self.level_vs_reference(&g_cc)?;
        if !level.is_finite() {
            return Err(MimoError::Blocked(
                "the model predicts no response to its own drive, so no check burst can be made \
                 from it"
                    .into(),
            ));
        }
        let mut gain =
            10f64.powf((-self.cfg.identification.below_reference_db - level).min(0.0) / 20.0);
        for (v, d) in vrms.iter().zip(&self.cfg.drives) {
            if *v > 0.0 {
                gain = gain.min(d.pretest_max_vrms / v);
            }
        }
        let auto = hertzforge_sdm::linalg::diagonals(&g_rr);
        let predicted = self.band_rms(&auto, n).iter().map(|r| r * gain).collect();
        // Clipping is judged for this burst alone.
        for o in &mut self.overloads {
            o.2 = false;
        }
        self.drive_discontinuity();
        self.burst = Some(BurstRun {
            vrms: vrms.iter().map(|v| v * gain).collect(),
            predicted,
            step: 0,
            unheard: self.burst_behind(),
            acc: None,
            seconds: 0.0,
            recorded_s: 0.0,
        });
        Ok(())
    }

    /// Each column's rms over the band, from line-major spectral densities.
    pub(super) fn band_rms(&self, auto: &[f64], n: usize) -> Vec<f64> {
        (0..n)
            .map(|i| {
                let p: f64 = (self.band.0..self.band.1)
                    .map(|l| auto[l * n + i].max(0.0))
                    .sum();
                (p * self.df_hz).sqrt()
            })
            .collect()
    }

    /// The segments of a step that play before one is a response to it: by the lag, and by
    /// what the station says it holds, since the lag is not measured yet at the first step.
    fn burst_behind(&self) -> usize {
        let held = self.plant_loop.as_ref().map_or(0, |p| p.held_frames());
        self.segments_behind(held.max(self.lag_frames))
    }

    /// The Welch frames a burst records.
    fn burst_frames(&self) -> usize {
        CHECK_BURST_MIN_FRAMES.max(CHECK_BURST_FRAMES_PER_DRIVE * self.n_d)
    }

    /// Play one segment of the burst: a rising step, or a segment of the record.
    /// `None` while it goes on, and when a protection aborted the run (the state then
    /// says so). The outputs are at zero and stopped when it ends.
    pub fn check_burst_step(&mut self) -> Result<Option<BurstEnd>, MimoError> {
        let mut run = self
            .burst
            .take()
            .ok_or_else(|| MimoError::BadState("no check burst is in progress".into()))?;
        let step_db = CHECK_BURST_STEPS_DB.get(run.step).copied();
        let gain = 10f64.powf(step_db.unwrap_or(0.0) / 20.0);
        let vrms: Vec<f64> = run.vrms.iter().map(|v| v * gain).collect();
        // The station starts anew for a burst, and its first segment reaches the
        // responses sooner than the ones that follow without a gap. The lag is
        // measured on every rising step, so the record is read by the last one's.
        if step_db.is_some() && run.unheard == 0 {
            self.need_lag = true;
        }
        let factor = self.ident_factor(&vrms);
        let (seg, drives) = self.play(&factor, None)?;
        run.seconds += self.loop_cfg.segment_seconds();
        let rms = Self::record_rms(&drives);
        if !self.segment_protections(&seg, &rms) {
            return Ok(None);
        }
        let e = self.estimate(&seg, &drives);
        if !self.limit_aborts(&e, 0.0) {
            return Ok(None);
        }
        let n = self.n_c + self.n_l;
        if let Some(step_db) = step_db {
            let measured = self.band_rms(&e.auto, n);
            let over = (0..n).find(|&i| {
                let noise = self.noise_rms.get(i).copied().unwrap_or(0.0);
                over_prediction(measured[i], run.predicted[i] * gain, noise)
            });
            // A step's response still holds the step before it, so the record starts
            // with the segment after the last one.
            if let Some(i) = over {
                self.drive_discontinuity();
                let channel_index = match i.checked_sub(self.n_c) {
                    None => self.cfg.controls[i],
                    Some(l) => self.cfg.limits[l].channel_index,
                };
                return Ok(Some(BurstEnd::OverPrediction {
                    channel_index,
                    measured_rms: measured[i],
                    predicted_rms: run.predicted[i] * gain,
                    step_db,
                    drive_rms: rms,
                    response_rms: measured,
                    seconds: run.seconds,
                }));
            }
            if run.unheard > 0 {
                run.unheard -= 1;
            } else {
                run.step += 1;
                if run.step < CHECK_BURST_STEPS_DB.len() {
                    run.unheard = self.burst_behind();
                }
            }
            self.burst = Some(run);
            return Ok(None);
        }
        let acc = merge(run.acc.take(), e);
        run.recorded_s += self.loop_cfg.segment_seconds();
        if acc.frames < self.burst_frames() || run.recorded_s < CHECK_BURST_S {
            run.acc = Some(acc);
            self.burst = Some(run);
            return Ok(None);
        }
        self.drive_discontinuity();
        let frf = la(pool::h1_frf(
            &acc.g_rd,
            &acc.g_dd,
            Regularization::None,
            self.band,
        ))?;
        let explained = la(pool::response_from_drive(&frf, &acc.g_dd, self.band))?;
        let coherence = hertzforge_sdm::linalg::diagonals(&explained)
            .iter()
            .zip(&acc.auto)
            .map(|(c, a)| {
                if *a > 0.0 {
                    (c / a).clamp(0.0, 1.0)
                } else {
                    0.0
                }
            })
            .collect();
        let overloaded = self
            .overloads
            .iter()
            .filter(|(_, _, latched)| *latched)
            .map(|(idx, _, _)| *idx)
            .collect();
        Ok(Some(BurstEnd::Recorded(Box::new(CheckBurst {
            level_db: self.level_vs_reference(&acc.g_cc)?,
            frf,
            coherence,
            lag_frames: self.lag_frames,
            drive_rms: rms,
            response_rms: self.band_rms(&acc.auto, n),
            seconds: run.seconds,
            overloaded,
            estimate: acc,
        }))))
    }

    /// Whether a burst is being played.
    pub fn check_burst_running(&self) -> bool {
        self.burst.is_some()
    }

    /// Use the stored model's response `frf` (as for [`Self::begin_check_burst`]) in
    /// place of an identification, and hold it: `SysId -> Gate`. Everything else an
    /// identification gives comes from `burst`, which was measured on this setup.
    /// `coherence` is the model's own for each control, line-major, when control is
    /// physical; the gate then reads the lower of the two on every line.
    pub fn adopt_model(
        &mut self,
        frf: MatrixStack,
        coherence: Option<&[f64]>,
        burst: &CheckBurst,
    ) -> Result<(), MimoError> {
        if self.state != MimoState::SysId || self.burst.is_some() {
            return Err(MimoError::BadState(format!(
                "a stored model is taken after its check burst; the run is {:?}",
                self.state
            )));
        }
        if frf.dims() != (self.lines, self.n_c + self.n_l, self.n_d) {
            return Err(MimoError::Blocked(
                "the model does not fit this test's grid or channels".into(),
            ));
        }
        let mut read = self.plant_estimate(&burst.estimate)?.coherence;
        if let (Some(model), None) = (coherence, &self.t_resp) {
            for (c, m) in read.iter_mut().zip(model) {
                // A model line with no coherence has none to lower it by.
                *c = c.min(if m.is_finite() { *m } else { 0.0 });
            }
        }
        let h_c = crate::estimate::rows(&frf, 0..self.n_c);
        let condition = la(pool::condition_numbers(&self.frf_to_law(&h_c)?, self.band))?;
        let e = &burst.estimate;
        let set = IdentificationSet {
            setup_hash: self.setup_hash(),
            frf,
            g_cc: e.g_cc.clone(),
            g_rd: e.g_rd.clone(),
            g_dd: e.g_dd.clone(),
            noise: self
                .noise
                .clone()
                .unwrap_or_else(|| HermitianStack::zeros(self.lines, self.n_c)),
            coherence: read,
            condition,
            drive_vrms: burst.drive_rms.clone(),
            level_db: burst.level_db,
            frames: e.frames,
            steps: CHECK_BURST_STEPS_DB.len(),
            lag_frames: burst.lag_frames,
        };
        self.held = true;
        self.note("The stored model is held: the loop does not update its frequency response.");
        self.adopt_identification(set, true)
    }

    /// Shorten the start-up of a run on a held model: engage at
    /// [`START_AT_LEVEL_DB`], compare a loop's response with the model's prediction,
    /// then go to full level and compare again before the time at full level counts. A
    /// comparison that fails puts the setup's own schedule back. The soft start, the
    /// ramps and every protection stay.
    pub fn start_at_level(&mut self) -> Result<(), MimoError> {
        if !matches!(self.state, MimoState::Gate | MimoState::Predict) {
            return Err(MimoError::BadState(format!(
                "the start-up is chosen before the loop engages; the run is {:?}",
                self.state
            )));
        }
        if !self.held {
            return Err(MimoError::Blocked(
                "only a run on a held model starts at level".into(),
            ));
        }
        if self.cfg.schedule.mode != RunMode::Auto {
            return Err(MimoError::Blocked(
                "a manual schedule has no start-up to shorten".into(),
            ));
        }
        let short = LevelSchedule {
            mode: RunMode::Auto,
            start_db: START_AT_LEVEL_DB,
            table_db: vec![START_AT_LEVEL_DB, 0.0],
            dwell_s: vec![0.0],
        };
        self.start = Some(StartAtLevel {
            own: std::mem::replace(&mut self.cfg.schedule, short),
            settled: false,
            passed_here: false,
            drop_due: false,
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
        }
    }

    /// Compare this loop's response with what the held model predicts for the drive it
    /// played. Called on a loop judged at a held level.
    pub(super) fn check_start(&mut self, raw: &Estimate) -> Result<(), MimoError> {
        if !self.start_waits() || self.soft_start_floor_db.is_some() {
            return Ok(());
        }
        let Some(h) = self.frf_c.as_ref() else {
            return Ok(());
        };
        let predicted = la(pool::response_from_drive(h, &raw.g_dd, self.band))?;
        let (p, m) = (self.to_control(&predicted)?, self.to_control(&raw.g_cc)?);
        let (lines_out, control) = worst_share(self.band, self.n_r, |line, i| {
            let db = 10.0 * (m.get(line, i, i).re / p.get(line, i, i).re).log10();
            // Not a number (nothing predicted, nothing measured) is out.
            !db.is_finite() || db.abs() > START_LINE_DB
        });
        let level_db = self.schedule_level_db;
        let passed = lines_out <= START_LINES_OUT;
        let said = format!(
            "at {level_db:.1} dB, {:.1} percent of the lines of control {} are more than \
             {START_LINE_DB:.0} dB from the model's prediction, the most of any control ({:.0} \
             percent allowed)",
            100.0 * lines_out,
            control + 1,
            100.0 * START_LINES_OUT
        );
        let Some(s) = self.start.as_mut() else {
            return Ok(());
        };
        s.checks.push(StartCheck {
            level_db,
            lines_out,
            passed,
        });
        if passed {
            s.passed_here = true;
            s.settled = level_db >= -1e-9;
            self.note(format!("Start at level: {said}."));
            return Ok(());
        }
        s.settled = true;
        s.drop_due = true;
        self.note(format!("Start at level given up: {said}."));
        Ok(())
    }

    /// Put the setup's own schedule back when a comparison failed this loop. Returns
    /// whether it did, so the schedule does not move twice in one loop.
    pub(super) fn start_gives_up(&mut self) -> bool {
        let Some(s) = self.start.as_mut().filter(|s| s.drop_due) else {
            return false;
        };
        s.drop_due = false;
        self.cfg.schedule = s.own.clone();
        // The setup's own rung at or under the start level, or its lowest when every
        // rung is above; the drop itself never raises the level.
        let table = &self.cfg.schedule.table_db;
        self.level_index = table
            .iter()
            .rposition(|&l| l <= START_AT_LEVEL_DB + 1e-9)
            .unwrap_or(0);
        let rung = table[self.level_index].min(START_AT_LEVEL_DB);
        self.note(format!(
            "The run goes on up the setup's own schedule from {rung:.1} dB."
        ));
        self.set_level(rung, true);
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_response_far_over_its_prediction_and_its_noise_ends_the_burst() {
        // Ten dB is a factor of 3.16.
        assert!(over_prediction(3.2, 1.0, 0.0));
        assert!(!over_prediction(3.1, 1.0, 0.0));
        // Noise by itself does not end one, however little the model predicts.
        assert!(!over_prediction(1.0, 0.01, 1.0));
        assert!(!over_prediction(3.1, 0.01, 1.0));
        // A prediction under the floor turns nothing off.
        assert!(over_prediction(3.2, 0.01, 1.0));
        assert!(over_prediction(100.0, 0.99, 1.0));
        // The two count together.
        assert!(over_prediction(4.6, 1.01, 1.0));
        assert!(!over_prediction(4.4, 1.01, 1.0));
    }

    #[test]
    fn one_control_wrong_among_twelve_is_not_averaged_away() {
        // Control 8 has 36 of its 100 lines out: 3 percent of all the lines there are.
        let (share, control) = worst_share((10, 110), 12, |line, i| i == 7 && line < 46);
        assert_eq!((share, control), (0.36, 7));
        assert!(share > START_LINES_OUT);
        // The same count spread over all twelve is 3 percent of each.
        let (share, _) = worst_share((10, 110), 12, |line, _| line < 13);
        assert_eq!(share, 0.03);
        assert!(share <= START_LINES_OUT);
    }
}
