//! What a Model Finder run is set up with, and its checks.
//!
//! Nothing here is read from a file. [`FinderConfig::validate`] returns the first
//! problem in words that say what to change.

use crate::within::WithinBounds;
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_mimo_random::{ConfigError, DriveSpec, LimitSpec, ReferenceSpec};
use hertzforge_random::LoopConfig;
use hertzforge_random_laws::{default_mimo_choice, LawChoice};
use hertzforge_sdm::HermitianStack;

/// The ladder, dB under the ceiling.
pub const DEFAULT_LADDER_DB: [f64; 6] = [-18.0, -12.0, -9.0, -6.0, -3.0, 0.0];
/// The ceiling as a share of the highest response asked for, in amplitude.
pub const DEFAULT_CEILING_SHARE: f64 = 0.75;
/// How far a control or a limit gauge may read under its prediction, dB, and the bounds of it.
pub const DEFAULT_GAUGE_DROP_DB: f64 = 10.0;
pub const GAUGE_DROP_DB: std::ops::RangeInclusive<f64> = 3.0..=20.0;

/// One test of the series: its name in words and its reference at full level.
#[derive(Debug, Clone)]
pub struct SeriesReference {
    pub name: String,
    pub spec: ReferenceSpec,
    /// The content hash of the file it came from, `sha256:<hex>`.
    pub sha256: Option<String>,
}

/// What turns the model in hand into a burst's drive.
#[derive(Debug, Clone, PartialEq)]
pub enum BurstLaw {
    /// A control law, the series' own by default. Its first solve gives the drive.
    Series(LawChoice),
    /// The pseudo-inverse of the response on each line, dropping singular values
    /// under `rcond` times the line's largest.
    PerLinePseudoInverse { rcond: f64 },
}

/// How a burst is played.
#[derive(Debug, Clone, PartialEq)]
pub struct BurstSettings {
    pub law: BurstLaw,
    /// Welch frames averaged at level, at half overlap.
    pub frames: usize,
    /// The levels a burst passes on its way up, dB under its own level, rising.
    /// Used only while the measured-response limit is on.
    pub entry_db: Vec<f64>,
    /// The fewest frames measured at each entry level. Several drives take more: at
    /// least twice their number and four.
    pub entry_frames: usize,
    /// The time a stop asked for by a person takes to bring the drives to zero, seconds.
    pub stop_ramp_s: f64,
    /// The fewest frames a burst that was cut must hold at one level to be kept.
    pub least_frames: usize,
    /// The share of a line's strongest drive direction under which a direction
    /// counts as not measured.
    pub direction_floor: f64,
}

/// How the surveys are played: the same uncorrelated drive each time.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SurveySettings {
    /// The response's overall level under the ceiling, dB.
    pub below_ceiling_db: f64,
    /// No line of a survey is meant to come nearer to its full-level limit, dB.
    pub line_margin_db: f64,
    pub frames: usize,
    /// Frames measured with the drives at zero, before anything is driven.
    pub noise_frames: usize,
    /// Where the search for the survey's level starts, V rms on every drive.
    pub start_vrms: f64,
    pub tolerance_db: f64,
    pub max_steps: usize,
    /// The most one step of the search raises the drives, and all of them together, dB.
    pub most_step_db: f64,
    pub most_rise_db: f64,
    /// A gauge near its limit may keep the survey this far under its level, dB. Further
    /// under, a control reads low or a limit is wrong, and the search stops.
    pub most_short_db: f64,
    /// The levels a survey after the climb passes on its way up, dB under its own, rising.
    /// The climb may have changed the article, and the survey's level was found before it.
    /// The first survey passes them too when the search for its level ended near a limit.
    /// Used only while the measured-response limit is on.
    pub entry_db: [f64; 2],
    /// How long the closing survey is taken again while it does not match, in seconds of
    /// drive with the first one counted. Three are taken at least.
    pub closing_allowance_s: f64,
}

/// The closing surveys the time allowance covers when each of them is long.
const LEAST_CLOSINGS: usize = 3;

impl SurveySettings {
    /// The most closing surveys that are taken when one takes `survey_s` seconds at its
    /// level and their entry levels `entry_s` in all.
    pub fn most_closings(&self, survey_s: f64, entry_s: f64) -> usize {
        let fit = (self.closing_allowance_s - entry_s) / survey_s.max(f64::MIN_POSITIVE);
        (fit as usize).max(LEAST_CLOSINGS)
    }
}

/// The limit on the measured response at every line.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MeasuredLimit {
    /// The chance that scatter alone cuts a burst whose response is at its limit on
    /// every line. It sets how far over the limit a short average must read.
    pub false_cut: f64,
    /// The running spectrum is cut on as if the limit were this much lower, dB, so that
    /// a short average need not read the whole of its scatter over the limit first. At
    /// the distance of the ceiling under full level the chance above still holds for a
    /// burst whose response is at its own target on every line.
    pub early_db: f64,
    /// How far over the limit the response to the drive's expected spectrum must be
    /// to cut the burst, dB. This reading is nearly free of the drive's scatter.
    pub cut_db: f64,
    /// The same reading, moved up to the next level of the burst, holds the burst
    /// where it is when it is this far over, dB.
    pub hold_db: f64,
    /// Before a burst goes up to its next level, the response just measured is read with
    /// every resonance moved by up to this fraction of its frequency. The burst is held
    /// where it is when that reads this far over the limit, dB: the dips no longer cover the
    /// resonances where they now are.
    pub move_shift: f64,
    pub move_db: f64,
    /// The quick cut: the response to the drive's expected spectrum is read from fewer
    /// frames than an entry level takes, twice the drives and two, and cuts from there when
    /// it is this far over the limit, dB.
    pub quick_db: Option<f64>,
    /// The cut inside a frame length: the running spectrum is looked at there as well, and
    /// cuts on a line past the margin one frame needs, and on one this far over its limit,
    /// dB, that its drive does not explain.
    pub frame_db: Option<f64>,
}

/// The widened dips.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WidenedDips {
    /// How far a resonance may move in a step, as a fraction of its frequency.
    pub shift: f64,
    /// The response to the drive with the resonances moved by up to that much may
    /// be over the burst's own target by this, dB.
    pub slack_db: f64,
}

/// The bound on each line's drive against its neighbors.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct NeighborBound {
    /// The width of the neighborhood, octaves.
    pub octaves: f64,
    /// A line's drive power may stand this far over the neighborhood's median, dB.
    pub over_db: f64,
}

/// The three protections beside the prediction. The measured limit does not use the model;
/// the dips are placed by it and the neighbor bound acts on a drive worked out from it, with
/// room for its being wrong. Each may be left out, so that an experiment can score it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ProtectionSet {
    pub measured_limit: Option<MeasuredLimit>,
    pub widened_dips: Option<WidenedDips>,
    pub neighbor_bound: Option<NeighborBound>,
}

impl Default for ProtectionSet {
    fn default() -> Self {
        ProtectionSet {
            measured_limit: Some(MeasuredLimit {
                false_cut: 0.01,
                early_db: 2.5,
                cut_db: 2.0,
                hold_db: 1.0,
                move_shift: 0.02,
                move_db: 3.0,
                quick_db: Some(3.0),
                frame_db: Some(5.0),
            }),
            widened_dips: Some(WidenedDips {
                shift: 0.04,
                slack_db: 3.0,
            }),
            neighbor_bound: Some(NeighborBound {
                octaves: 1.0 / 3.0,
                over_db: 10.0,
            }),
        }
    }
}

impl ProtectionSet {
    /// All three switched off.
    pub fn none() -> Self {
        ProtectionSet {
            measured_limit: None,
            widened_dips: None,
            neighbor_bound: None,
        }
    }
}

/// Settings of the climb that an experiment has yet to score. All of them are off, and with
/// them off the climb is what it is without them.
#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct Trial {
    pub repeat: Option<RepeatLevel>,
}

/// A level is played again from rest with other signals before it is accepted: an article
/// that can stand in two states on one drive may answer another signal in the other one.
/// When one of them is cut the level is refused, no model of it is kept and the climb is over.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RepeatLevel {
    /// How many more signals.
    pub signals: usize,
    /// Only at this level under the ceiling and higher, dB.
    pub from_db: f64,
    /// The frames of each at the level itself, after the entry levels.
    pub frames: usize,
}

/// The bands a step's verdict is given by.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct VerdictBands {
    /// As predicted: the rms over the band of measured over predicted, dB, at every
    /// control gauge.
    pub as_predicted_db: f64,
    /// Broad: the change of a control's size over the third-octave bands away from the
    /// resonances, rms over the bands, dB. Over this the step is abrupt.
    pub broad_db: f64,
    /// Smooth: the most a resonance moves in a step, as a fraction of its frequency.
    pub smooth_shift: f64,
    /// Smooth: the most a resonance's peak changes in a step, dB.
    pub smooth_peak_db: f64,
    /// The first burst's bounds are this many times the two above.
    pub first_multiple: f64,
    /// Over this share of a bound, a half step is inserted before the next level.
    pub half_step_share: f64,
    /// A resonance that turns back from the way it went counts from this share of
    /// the bound on its move.
    pub turn_share: f64,
    /// The most a gauge's median coherence may fall in a step.
    pub coherence_drop: f64,
    /// How far the parts of one burst may differ from each other.
    pub within: WithinBounds,
    /// The bands are widened for the scatter of the averages, up to this many times. A
    /// step that would need more is not judged and the climb waits for a person.
    pub most_widening: f64,
}

impl Default for VerdictBands {
    fn default() -> Self {
        VerdictBands {
            as_predicted_db: 1.5,
            broad_db: 2.0,
            smooth_shift: 0.02,
            smooth_peak_db: 3.0,
            first_multiple: 2.0,
            half_step_share: 0.5,
            turn_share: 0.25,
            coherence_drop: 0.2,
            within: WithinBounds {
                share: 0.1,
                false_change: 0.001,
            },
            most_widening: 2.5,
        }
    }
}

/// A Model Finder run.
#[derive(Debug, Clone)]
pub struct FinderConfig {
    pub controls: Vec<u32>,
    /// Response limits. A limit on a control gauge is allowed and acts beside the
    /// reference; any other gauge named here is a limit gauge.
    pub limits: Vec<LimitSpec>,
    /// Gauges recorded and not controlled.
    pub monitors: Vec<u32>,
    pub drives: Vec<DriveSpec>,
    /// The references of the series, all on the same lines.
    pub series: Vec<SeriesReference>,
    /// The ceiling: this share of the highest response of the series, in amplitude.
    pub ceiling_share: f64,
    /// The ceiling a person typed for this article and this run, as the same share: nothing
    /// is planned, asked for or played above it. `None` where no person has to type one.
    pub typed_share: Option<f64>,
    /// The levels, dB under the ceiling, rising, the last 0 or under.
    pub ladder_db: Vec<f64>,
    pub burst: BurstSettings,
    pub survey: SurveySettings,
    /// On any line the drive's power may grow by the step and this much more, dB.
    pub growth_cap_db: f64,
    pub bands: VerdictBands,
    pub protections: ProtectionSet,
    pub trial: Trial,
    /// A control, or a gauge with a response limit, that reads this far under its prediction
    /// after a burst, dB, no longer shapes a level or protects anything, and the climb waits
    /// for a person. The prediction is the last level's and the opening survey's.
    pub gauge_drop_db: f64,
    /// The most the run may put on the article, in seconds at the ceiling. `None` allows
    /// three times what the plan comes to.
    pub exposure_budget_s: Option<f64>,
    /// The most bursts of a climb, half steps and retries among them.
    pub most_bursts: usize,
    /// A half step is left out where it would be under this, dB.
    pub least_step_db: f64,
    /// How often one level may be tried again after a burst was held or cut.
    pub retries: usize,
    /// After a burst was cut, no later one asks for more than the level it was cut at
    /// less this, dB.
    pub retry_drop_db: f64,
    pub article_mass_lb: f64,
    pub crest_factor: f64,
    /// An input at this share of its range is overloaded.
    pub overload_fraction: f64,
    pub seed: u64,
}

impl FinderConfig {
    pub fn new(controls: Vec<u32>, drives: Vec<DriveSpec>, series: Vec<SeriesReference>) -> Self {
        FinderConfig {
            controls,
            limits: Vec::new(),
            monitors: Vec::new(),
            drives,
            series,
            ceiling_share: DEFAULT_CEILING_SHARE,
            typed_share: None,
            ladder_db: DEFAULT_LADDER_DB.to_vec(),
            burst: BurstSettings {
                law: BurstLaw::Series(default_mimo_choice()),
                frames: 32,
                entry_db: vec![-12.0, -6.0, -3.0, -1.5],
                entry_frames: 8,
                stop_ramp_s: 1.0,
                least_frames: 16,
                direction_floor: 1e-3,
            },
            survey: SurveySettings {
                below_ceiling_db: 20.0,
                line_margin_db: 6.0,
                frames: 39,
                noise_frames: 8,
                start_vrms: 0.01,
                tolerance_db: 1.0,
                max_steps: 12,
                most_step_db: 10.0,
                most_rise_db: 40.0,
                most_short_db: 12.0,
                entry_db: [-12.0, -6.0],
                closing_allowance_s: 300.0,
            },
            growth_cap_db: 3.0,
            gauge_drop_db: DEFAULT_GAUGE_DROP_DB,
            bands: VerdictBands::default(),
            protections: ProtectionSet::default(),
            trial: Trial::default(),
            exposure_budget_s: None,
            most_bursts: 24,
            least_step_db: 0.75,
            retries: 3,
            retry_drop_db: 1.5,
            article_mass_lb: 0.0,
            crest_factor: 3.0,
            overload_fraction: 0.98,
            seed: 0x4D46_0001,
        }
    }

    /// The ceiling against the highest reference of the series, dB.
    pub fn ceiling_db(&self) -> f64 {
        20.0 * self.ceiling_share.log10()
    }

    /// Every gauge in the order of the engine's matrices: the controls, the limit
    /// gauges that are not controls, the monitors.
    pub fn gauges(&self) -> Vec<u32> {
        let limits = self.limits.iter().map(|l| l.channel_index);
        let limits = limits.filter(|c| !self.controls.contains(c));
        let watched: Vec<u32> = self.controls.iter().copied().chain(limits).collect();
        let monitors = self.monitors.iter().filter(|c| !watched.contains(c));
        let monitors: Vec<u32> = monitors.copied().collect();
        watched.into_iter().chain(monitors).collect()
    }

    /// The controls and the limit gauges, the first of [`Self::gauges`].
    pub fn n_watched(&self) -> usize {
        let extra = self.limits.iter().map(|l| l.channel_index);
        self.controls.len() + extra.filter(|c| !self.controls.contains(c)).count()
    }

    /// The reference the bursts are shaped to: the one of the highest overall
    /// response, the mean over the controls of each one's power over the first
    /// reference's.
    pub fn shape_reference(&self) -> &SeriesReference {
        let power = |s: &SeriesReference| -> Vec<f64> {
            let (lo, hi) = s.spec.band;
            (0..s.spec.sdm.n())
                .map(|i| (lo..hi).map(|l| s.spec.sdm.get(l, i, i).re).sum())
                .collect()
        };
        let first = power(&self.series[0]);
        let overall =
            |s: &SeriesReference| -> f64 { power(s).iter().zip(&first).map(|(p, f)| p / f).sum() };
        self.series.iter().fold(&self.series[0], |best, s| {
            if overall(s) > overall(best) {
                s
            } else {
                best
            }
        })
    }

    /// The response limit in force at full level, one row per line and one value per
    /// watched gauge: at a control, the highest reference of the series on that line,
    /// or its own limit where that is lower; at a limit gauge, its own limit.
    pub fn full_level_limit(&self) -> Vec<f64> {
        let lines = self.series[0].spec.sdm.lines();
        let gauges = self.gauges();
        let mut out = Vec::with_capacity(lines * self.n_watched());
        for line in 0..lines {
            for (i, channel) in gauges.iter().take(self.n_watched()).enumerate() {
                let reference = if i < self.controls.len() {
                    let at = |s: &SeriesReference| s.spec.sdm.get(line, i, i).re;
                    self.series.iter().map(at).fold(0.0, f64::max)
                } else {
                    f64::INFINITY
                };
                let own = self.limits.iter().filter(|l| l.channel_index == *channel);
                out.push(own.map(|l| l.ceiling(line)).fold(reference, f64::min));
            }
        }
        out
    }

    /// The first thing wrong with the setup, for the loop's lines and the table.
    pub fn validate(&self, lc: &LoopConfig, table: &ChannelTable) -> Result<(), ConfigError> {
        let need = |ok: bool, words: &str| {
            if ok {
                Ok(())
            } else {
                Err(ConfigError(words.to_owned()))
            }
        };
        let finite = |x: f64| x.is_finite() && x > 0.0;
        need(!self.controls.is_empty(), "name at least one control gauge")?;
        need(!self.drives.is_empty(), "name at least one drive")?;
        need(
            !self.series.is_empty(),
            "give at least one reference of the series; Model Finder shapes its bursts to it",
        )?;
        let gauges = self.gauges();
        need(
            gauges.len()
                == self.controls.len() + self.limits.len() + self.monitors.len()
                    - self
                        .limits
                        .iter()
                        .filter(|l| self.controls.contains(&l.channel_index))
                        .count(),
            "a gauge is named twice; a gauge is a control, a limit gauge or a monitor, once",
        )?;
        let (inputs, outputs): (Vec<_>, Vec<_>) = table
            .channels
            .iter()
            .filter(|c| c.enabled)
            .partition(|c| c.role != ChannelRole::Drive);
        let outputs: Vec<u32> = outputs.iter().map(|c| c.index).collect();
        let drives: Vec<u32> = self.drives.iter().map(|d| d.channel_index).collect();
        need(
            outputs == drives,
            &format!(
                "the channel table's enabled drive rows are {outputs:?} and the run lists drives \
                 {drives:?}; list the drives in the order of the table's drive rows"
            ),
        )?;
        for g in &gauges {
            need(
                inputs.iter().any(|c| c.index == *g),
                &format!("channel {g} is not an enabled input in the channel table"),
            )?;
        }
        let (lines, df) = (lc.nbins(), lc.df());
        let band = self.series[0].spec.band;
        need(
            band.0 >= 1 && band.0 + 8 <= band.1 && band.1 < lines,
            "the band must hold at least eight lines, above 0 Hz and under half the sample rate",
        )?;
        for s in &self.series {
            let at = |words: &str| format!("reference \"{}\": {words}", s.name);
            need(!s.name.trim().is_empty(), "a reference has no name")?;
            need(
                s.spec.sdm.lines() == lines
                    && s.spec.band == band
                    && (s.spec.df_hz - df).abs() <= 1e-9 * df,
                &at("it is not on the run's lines, or not in the first one's band"),
            )?;
            need(
                s.spec.sdm.n() == self.controls.len(),
                &at("it does not have one row for each control gauge"),
            )?;
            let above =
                |l: usize| (0..self.controls.len()).all(|i| finite(s.spec.sdm.get(l, i, i).re));
            need(
                (band.0..band.1).all(above),
                &at("it must be above zero at every control gauge on every line of the band"),
            )?;
        }
        for l in &self.limits {
            need(
                (band.0..band.1).all(|k| l.ceiling(k) > 0.0),
                &format!(
                    "the limit on channel {} must be above zero on every line of the band",
                    l.channel_index
                ),
            )?;
        }
        for d in &self.drives {
            need(
                finite(d.ceiling_vrms) && finite(d.peak_v) && finite(d.pretest_max_vrms),
                &format!(
                    "drive {}: the ceiling, the peak and the survey limit must be above zero",
                    d.channel_index
                ),
            )?;
        }
        need(
            self.ceiling_share > 0.0 && self.ceiling_share <= 1.0,
            "the ceiling is a share of the highest response asked for, above 0 and at most 1",
        )?;
        need(
            self.typed_share
                .is_none_or(|t| finite(t) && self.ceiling_share <= t),
            "the ceiling of the plan is over the one a person typed for the article",
        )?;
        // Exposure is a power over the ceiling's; so near zero it can not be worked out, and
        // a budget that is not a number holds nothing back.
        need(
            self.ceiling_share.powi(4).is_normal(),
            "the ceiling is too low to plan a run at it; raise it",
        )?;
        need(
            !self.ladder_db.is_empty()
                && self.ladder_db.iter().all(|x| x.is_finite() && *x <= 0.0)
                && self.ladder_db.windows(2).all(|w| w[0] < w[1]),
            "the ladder must rise, in dB under the ceiling, to 0 or less",
        )?;
        let (b, s) = (&self.burst, &self.survey);
        need(
            b.entry_db.iter().all(|x| x.is_finite() && *x < 0.0)
                && b.entry_db.windows(2).all(|w| w[0] < w[1]),
            "a burst's entry levels must rise and stay under 0 dB",
        )?;
        let frame_s = lc.nfft as f64 / lc.fs_hz;
        need(
            finite(b.stop_ramp_s) && b.stop_ramp_s <= frame_s,
            "the stop ramp must be above zero and no longer than one frame",
        )?;
        let fewest = 2 * self.drives.len() + 4;
        need(
            b.frames >= fewest,
            &format!(
                "a burst of {} frames can not tell {} drives apart; it averages at least {fewest}",
                b.frames,
                self.drives.len()
            ),
        )?;
        need(
            b.least_frames >= fewest && b.frames >= b.least_frames,
            "a level needs at least twice as many frames as drives and four more, and a burst at \
             least as many as the fewest a cut burst is kept with",
        )?;
        need(
            b.direction_floor > 0.0 && b.direction_floor < 1.0,
            "the direction floor is between 0 and 1",
        )?;
        need(
            s.frames as f64 * 0.94 >= 8.0f64.max(2.0 * self.drives.len() as f64),
            "a survey needs at least nine frames and more than two for each drive",
        )?;
        need(
            finite(s.start_vrms)
                && finite(s.tolerance_db)
                && s.max_steps >= 1
                && finite(s.closing_allowance_s),
            "the survey's start level, tolerance, number of steps and closing time must be above zero",
        )?;
        need(
            finite(s.most_step_db)
                && s.most_step_db <= 20.0
                && finite(s.most_rise_db)
                && s.most_rise_db <= 60.0
                && (0.0..=20.0).contains(&s.most_short_db),
            "the survey's search may rise by at most 20 dB in a step and 60 dB in all, and stay at \
             most 20 dB under its level",
        )?;
        need(
            (10.0..=60.0).contains(&s.below_ceiling_db) && (3.0..=40.0).contains(&s.line_margin_db),
            "a survey stays 10 to 60 dB under the ceiling and 3 to 40 dB under every limit",
        )?;
        need(
            s.entry_db[0] <= -6.0 && s.entry_db[0] < s.entry_db[1] && s.entry_db[1] < 0.0,
            "a closing survey enters at least 6 dB under its level, and its entry levels rise and \
             stay under 0 dB",
        )?;
        if let Some(m) = self.protections.measured_limit {
            need(
                m.frame_db.is_none_or(|x| (3.0..=10.0).contains(&x)),
                "inside a frame length a line is cut at 3 to 10 dB over what its drive explains",
            )?;
            need(
                m.quick_db.is_none_or(|x| (1.0..=10.0).contains(&x)),
                "the quick cut is at 1 to 10 dB over the limit",
            )?;
        }
        need(
            self.growth_cap_db.is_finite() && self.growth_cap_db >= 0.0,
            "the growth cap is a number of dB, 0 or more",
        )?;
        need(
            GAUGE_DROP_DB.contains(&self.gauge_drop_db),
            "a gauge may read 3 to 20 dB under its prediction before the climb waits",
        )?;
        need(
            (0.5..=12.0).contains(&self.retry_drop_db) && self.retries <= 10,
            "after a cut the climb comes down by 0.5 to 12 dB, and a level is tried again at most \
             ten times",
        )?;
        need(
            (1..=60).contains(&self.most_bursts) && (0.25..=6.0).contains(&self.least_step_db),
            "a climb has 1 to 60 bursts and its least half step is 0.25 to 6 dB",
        )?;
        need(
            self.exposure_budget_s.is_none_or(finite),
            "an exposure budget is above zero",
        )?;
        if let Some(m) = self.protections.measured_limit {
            need(
                m.false_cut >= 1e-6
                    && m.false_cut < 1.0
                    && (0.0..=6.0).contains(&m.early_db)
                    && (0.0..=6.0).contains(&m.cut_db)
                    && (0.0..=6.0).contains(&m.hold_db)
                    && (0.0..=0.1).contains(&m.move_shift)
                    && (0.0..=12.0).contains(&m.move_db),
                "the measured limit's chance of a false cut is between 0.000001 and 1, its margins \
                 are 0 to 6 dB, and it looks 0 to 10 percent beside a resonance for 0 to 12 dB",
            )?;
            need(
                b.entry_db.first().is_some_and(|x| *x <= -6.0),
                "with the measured limit on, a burst starts at least 6 dB under its level; give it \
                 entry levels",
            )?;
        }
        if let Some(w) = self.protections.widened_dips {
            need(
                w.shift >= 0.005 && w.shift < 0.5 && (0.0..=12.0).contains(&w.slack_db),
                "the dips are widened by a fraction between 0.005 and 0.5, with a slack of 0 to \
                 12 dB",
            )?;
        }
        if let Some(n) = self.protections.neighbor_bound {
            need(
                n.octaves >= 0.1 && n.octaves <= 2.0 && (0.0..=30.0).contains(&n.over_db),
                "the neighbor bound needs a width of 0.1 to 2 octaves and 0 to 30 dB",
            )?;
        }
        let v = &self.bands;
        need(
            [
                v.as_predicted_db,
                v.broad_db,
                v.smooth_shift,
                v.smooth_peak_db,
                v.half_step_share,
                v.turn_share,
                v.coherence_drop,
                v.within.share,
                v.within.false_change,
            ]
            .into_iter()
            .all(finite)
                && (1.0..=4.0).contains(&v.first_multiple)
                && (1.0..=4.0).contains(&v.most_widening)
                && v.as_predicted_db <= 6.0
                && v.broad_db <= 10.0
                && v.smooth_shift <= 0.1
                && v.smooth_peak_db <= 12.0
                && v.half_step_share <= 1.0
                && v.turn_share <= 1.0
                && v.coherence_drop < 1.0
                && v.within.share <= 1.0
                && v.within.false_change < 1.0,
            "a verdict band is outside its range: up to 6 dB as predicted, 10 dB broad, 10 percent \
             of shift, 12 dB of peak, shares up to 1, and the first burst's multiple and the most \
             widening 1 to 4",
        )
    }
}

/// `g` with every line's power scaled by `db`.
pub fn at_level(g: &HermitianStack, db: f64) -> HermitianStack {
    let mut out = g.clone();
    let factors = vec![10f64.powf(db / 10.0); g.lines()];
    out.scale_lines(&factors).expect("one factor per line");
    out
}
