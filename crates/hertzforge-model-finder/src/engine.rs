//! [`ModelFinder`]: the run, one frame length of drive at a time.
//!
//! In order: the drives' noise floor, the opening survey twice, the climb, the
//! closing survey. A host owns the station and the clock: it builds the engine with
//! a backend, calls [`ModelFinder::step`] until the run is over, and may ask for a
//! controlled stop from another thread through [`ModelFinder::drive_ramp`]. The
//! drives are at zero whenever a matrix is solved or a person is waited for.
//!
//! The later stages, sine detail at the resonances and pulses, belong between the
//! climb and the closing survey: `next_part` is the one place that orders the parts.

use crate::config::{at_level, BurstLaw, FinderConfig};
use crate::inside::{Excess, Guard, Known, DOWN_S};
use crate::level::{
    self, compare, width_lines, InHand, Measured, ResonanceReading, LEAST_WIDTH_LINES,
};
use crate::live::{NowPlaying, Prediction, RatingUse, RunningSpectrum, StoppedAt, Upcoming};
use crate::plan::{burst_s, entry_frames, frames_s, survey_entry_s, Plan};
use crate::player::{merge, Chunk, Player, Trip};
use crate::refusal::{self, BurstRefusal, Ending, Refusal};
use crate::shape::{moved_worst, shape, ShapeInput, Shaper, Shaping};
use crate::typed::{TypedCeiling, ROUNDING_DB};
use crate::verdict::{is_unresolved, judge, Reason, Step, StepVerdict, Verdict};
use crate::watch::{averages, referred, scatter_ratio, worst_line, Dose, DoseSum, WorstLine};
use crate::within::{self, Within};
use crate::words;
use hertzforge_article_model::check::{
    gates_from_repeat, Check, Extent, GaugeCondition, Resonance, Verdict as CheckVerdict,
};
use hertzforge_article_model::delay::{self, DelayFit};
use hertzforge_article_model::header::{ChannelRow, ClimbClosing, ClimbPart, Gates, Law, Reading};
use hertzforge_breakpoints::LineSpectrum;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::Backend;
use hertzforge_mimo_random::estimate::{rows, Estimate};
use hertzforge_mimo_random::law::{builtin_factory, guarded_call};
use hertzforge_mimo_random::{guards, pool, ConfigError, DriveSpec};
use hertzforge_module_abi::StationClass;
use hertzforge_random::service::engine::{DriveFactor, LoopConfig};
use hertzforge_random::service::law::{LawClock, MonotonicClock};
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_random_laws::{LawBudgets, MimoLawFactory};
use hertzforge_sdm::law::{MimoInput, MimoLoopInputs, MimoSetup, MimoShape};
use hertzforge_sdm::linalg::Regularization;
use hertzforge_sdm::{HermitianStack, C64};
use hertzforge_shaker_db::{FeasibilityCalculator, Verdict as Rating};
use std::sync::Arc;

/// A law's first solve runs with the drives at zero and may take this long, seconds.
const LAW_BUDGET_S: f64 = 120.0;
/// The opening surveys differ from this many times the reading their averaging alone
/// makes up, the margin the article model's check takes.
const NOISE_MARGIN: f64 = 1.5;
/// A line this near the noise floor, dB, says nothing about the prediction.
const NOISE_MARGIN_DB: f64 = 10.0;
/// How far the survey is turned down when a short average cuts it, dB.
const SURVEY_BACK_OFF_DB: f64 = 10.0;
/// The chance that scatter alone stops the search for the survey's level.
const SURVEY_FALSE_STOP: f64 = 0.01;
/// A control this far under the others against its reference has a wrong sensitivity, dB.
const LOW_CONTROL_DB: f64 = 30.0;
/// A gauge under this many times its noise floor's power gives no answer to the drives.
const SILENT_UNDER: f64 = 4.0;
/// After a cut the next part waits with the drives at zero until every gauge is this far
/// under its limit, dB, or for this many frame lengths.
const AT_REST_DB: f64 = -20.0;
const MOST_REST: usize = 12;
/// The least median coherence of the first survey, over its gauges, to make a model from.
const LEAST_COHERENCE: f64 = 0.5;
/// How far past the cut's own threshold a reading is that no retry is played after, dB.
const FAR_OVER_DB: f64 = 6.0;

/// Why a call could not do what was asked.
#[derive(Debug, Clone, PartialEq)]
pub enum FinderError {
    Config(ConfigError),
    /// What was measured leaves nothing to climb on.
    Refused(Refusal),
    /// The call does not apply in the run's state.
    BadState(String),
    Station(String),
    Law(String),
    /// A matrix could not be worked out.
    Numbers(String),
}

impl std::fmt::Display for FinderError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            FinderError::Config(e) => f.write_str(&e.0),
            FinderError::Refused(why) => why.fmt(f),
            FinderError::BadState(s)
            | FinderError::Station(s)
            | FinderError::Law(s)
            | FinderError::Numbers(s) => f.write_str(s),
        }
    }
}

impl std::error::Error for FinderError {}

fn numbers(e: impl std::fmt::Display) -> FinderError {
    FinderError::Numbers(e.to_string())
}

/// Where the run is.
#[derive(Debug, Clone, PartialEq)]
pub enum FinderState {
    /// Planned. Nothing has been driven.
    Planned,
    Noise,
    OpeningSurvey(u8),
    Climb,
    ClosingSurvey,
    /// The run was over, and its survey is taken once more ([`ModelFinder::survey_again`]).
    SurveyAgain,
    /// The drives are at zero and the run waits for a person.
    Held(Hold),
    /// Over, with what ended the climb.
    Done(Ending),
    /// Stopped at once by a protection.
    Aborted(Trip),
}

/// Why the run waits for a person.
#[derive(Debug, Clone, PartialEq)]
pub enum Hold {
    /// The last step was abrupt.
    Abrupt(Vec<Reason>),
    /// The averages of the last step scatter too much to give a verdict on.
    NotJudged(Vec<Reason>),
    /// The second opening survey does not match the first.
    NotRepeatable,
    /// A level was tried as often as allowed and each burst was held or cut under it.
    NotReached { asked_db: f64 },
    /// A burst was cut with its response so far over a limit that the article is not the
    /// one the model describes. No higher level is played.
    FarOver(WorstMeasured),
    /// A control or a gauge with a response limit fell far under what it was predicted to
    /// read, so it neither shapes a level nor guards one. No higher level is played.
    GaugeFell(GaugeFell),
    /// An input was overloaded, so what it measured cannot be used.
    Overloaded(Vec<u32>),
    /// A survey ran into a response limit.
    SurveyOverLimit(WorstLine),
    /// A burst was cut on a response limit, and the run ended before it had played on past it.
    BurstOverLimit(WorstLine),
}

/// A hold the run has decided on. It stays decided whatever ends the run, until a person
/// answers it.
#[derive(Debug, Clone, PartialEq)]
pub struct Decided {
    pub hold: Hold,
    /// What the run was doing.
    pub at: FinderState,
}

/// A gauge the climb relies on that reads far under its prediction.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct GaugeFell {
    pub channel: u32,
    /// It has a response limit of its own; else it is a control only.
    pub limited: bool,
    /// How far under it the gauge's power over the band is, dB.
    pub under_db: f64,
    /// It reads no more than its noise floor.
    pub silent: bool,
    /// Far under what the opening survey predicts for the same drive, whatever the level
    /// before it said.
    pub since_survey: bool,
}

/// Why a level is played.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BurstKind {
    Ladder,
    HalfStep,
    /// A level tried again after a burst was held or cut under it.
    Retry,
}

/// How a burst ended.
#[derive(Debug, Clone, PartialEq)]
pub enum BurstOutcome {
    /// Every frame, at the level asked for.
    Completed,
    /// It stayed at a lower level of its own entry, this many dB under the one asked
    /// for, because the next was predicted over the limit from what it measured.
    Held { stage_db: f64, projected: WorstLine },
    /// Stopped during play on what was measured.
    Cut {
        stage_db: f64,
        on: WorstLine,
        from: CutOn,
    },
    /// Not played.
    Refused(Vec<BurstRefusal>),
    /// An input was overloaded.
    Overloaded(Vec<u32>),
    /// A person lowered the ceiling under the level it was at, this many dB under the one it
    /// asked for, and the drives came down. The level is not in the model.
    Lowered { stage_db: f64 },
    /// Stopped by a person or by an absolute protection.
    Stopped,
}

/// Which reading cut a burst.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CutOn {
    /// The running spectrum, over its limit by more than scatter explains.
    RunningSpectrum,
    /// The response to the drive's expected spectrum.
    ExpectedDrive,
}

/// The worst line measured in a burst against the full-level limit.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WorstMeasured {
    pub at: WorstLine,
    /// The frames behind the reading. Few frames read high by scatter alone.
    pub frames: usize,
    /// The level it was read at, dB under the one the burst asked for.
    pub stage_db: f64,
}

/// One burst of the climb, played or refused.
#[derive(Debug, Clone)]
pub struct Burst {
    /// dB under the ceiling.
    pub asked_db: f64,
    pub kind: BurstKind,
    pub outcome: BurstOutcome,
    pub shaping: Shaping,
    /// The drive as shaped, at the level asked for, over the whole grid.
    pub drive: HermitianStack,
    /// The levels it was at in turn, dB under the one asked for. Empty when it was
    /// never played.
    pub stages_db: Vec<f64>,
    /// Seconds the drives were on, and those as seconds at the ceiling by power.
    pub time_s: f64,
    pub ceiling_s: f64,
    /// The largest over the burst's levels of the averaged spectrum's worst line.
    pub worst: Option<WorstMeasured>,
    /// The running reading that came nearest to being cut on, or was: over the latest
    /// frames of a level or all of them, the settling after a change of level included.
    pub highest: Option<WorstMeasured>,
    /// The worst line of the response to the drive's expected spectrum.
    pub worst_expected: Option<WorstLine>,
    /// What it put on the worst line over the full-level limit, as far as it stands clear
    /// of the scatter. None for a burst that was never played.
    pub dose: Option<Dose>,
    pub verdict: Option<StepVerdict>,
    /// The parts of its last level against each other. None without enough frames.
    pub within: Option<Within>,
    /// Its place in [`ModelFinder::levels`], when it left one.
    pub level: Option<usize>,
    /// Signals it was played with, 0 when it was never played.
    pub signals: usize,
}

/// A level of the model as it was measured.
#[derive(Debug, Clone)]
pub struct LevelRecord {
    /// dB against the highest reference of the series; none for the survey.
    pub asked_db: Option<f64>,
    pub started_unix: f64,
    pub time_s: f64,
    pub measured: Measured,
    /// The level's frequency response, measured and carried directions together.
    /// Its resonances are the last figures of each, which the next burst is shaped by.
    pub response: InHand,
    /// The resonances found in this level itself, by `mode`: not the ones that keep the
    /// figures of a level before, nor any followed out of the measured band.
    pub found: Vec<u32>,
    /// Those of them as this level itself reads them, to be held against the other levels'.
    pub read: Vec<ResonanceReading>,
    /// `[band line, direction]`, strongest first: measured here, or carried.
    pub directions: Vec<bool>,
    /// The delay against the first survey, and the one taken out.
    pub fit: Option<DelayFit>,
    pub applied_s: f64,
    pub law: Option<Law>,
    pub shaping: Option<Shaping>,
    pub seed: u64,
}

impl LevelRecord {
    /// The resonances that were read from this level's own measurement.
    pub fn resonances(&self) -> &[ResonanceReading] {
        &self.read
    }
}

/// The most a survey may give a drive, V rms, however low the drive's own ceiling is.
fn survey_most(d: &DriveSpec) -> f64 {
    d.pretest_max_vrms.min(d.ceiling_vrms)
}

/// A silent gauge fell out when it is this much further under its prediction than the
/// others are, dB.
const SILENT_PAST_DB: f64 = 3.0;

/// A gauge whose reading a survey after the climb does not count: against the opening
/// survey it fell far under the others. That is the gauge, its cable or its input, and says
/// nothing of the article.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct GaugeAside {
    pub channel: u32,
    /// How far under what the opening survey predicts its power over the band is, dB.
    pub under_db: f64,
    /// The same of the middle one of the other gauges.
    pub others_db: f64,
    /// It reads no more than its noise floor.
    pub silent: bool,
}

/// The closing surveys the budget is kept for: the one that is planned, and one more to
/// see whether an article that does not match is on its way back.
const KEPT_CLOSINGS: f64 = 2.0;

/// A survey as the run counted it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SurveyRecord {
    pub started_unix: f64,
    pub time_s: f64,
    pub ceiling_s: f64,
    /// Seconds of it at entry levels, after the climb.
    pub entry_s: f64,
    /// The level it was taken at, dB against the opening one's: under 0 when the next level
    /// up would have passed a limit.
    pub stage_db: f64,
}

/// The closing survey, taken again until the article matches what it was or the time or
/// the exposure allowed for it is spent.
#[derive(Debug, Clone)]
pub struct Closing {
    /// Every survey taken, each judged against the first of the run on the opening's
    /// gates. The last one is the result.
    pub taken: Vec<(SurveyRecord, Check)>,
    /// None matched, and the article moved toward what it was, or the exposure budget ended
    /// the wait before the time allowed was over.
    pub coming_back: bool,
    /// The gauges that were not counted.
    pub set_aside: Vec<GaugeAside>,
}

impl SurveyRecord {
    fn of(p: &Playing) -> SurveyRecord {
        SurveyRecord {
            started_unix: p.started_unix,
            time_s: p.time_s,
            ceiling_s: p.ceiling_s,
            entry_s: p.entry_s,
            stage_db: p.db(),
        }
    }
}

impl Closing {
    pub fn last(&self) -> &(SurveyRecord, Check) {
        self.taken.last().expect("there is one survey at least")
    }

    /// How long after the climb the last survey began, in seconds of drive.
    pub fn after_s(&self) -> f64 {
        let before = &self.taken[..self.taken.len() - 1];
        before.iter().fold(0.0, |sum, (s, _)| sum + s.time_s)
    }

    /// Seconds of drive of all the surveys.
    pub fn driven_s(&self) -> f64 {
        self.taken.iter().fold(0.0, |sum, (s, _)| sum + s.time_s)
    }

    /// What was measured. An article that is slow to come back and one that is changed for
    /// good can read alike here, so it names no cause.
    pub fn state(&self) -> ClimbClosing {
        match self.last().1.verdict {
            CheckVerdict::Current => ClimbClosing::Unchanged,
            CheckVerdict::Drifted | CheckVerdict::Changed if self.coming_back => {
                ClimbClosing::NotBack
            }
            CheckVerdict::Drifted | CheckVerdict::Changed => ClimbClosing::Different,
            _ => ClimbClosing::NotJudged,
        }
    }
}

/// A survey taken again on a run that was over.
#[derive(Debug, Clone)]
pub struct SurveyAgain {
    pub survey: SurveyRecord,
    /// Judged against the first survey of the run on the opening's gates, or why it could
    /// not be taken to its end.
    pub outcome: Result<Check, String>,
    /// The gauges that were not counted.
    pub set_aside: Vec<GaugeAside>,
}

/// The survey now being taken again, and what the run goes back to.
#[derive(Debug, Clone)]
struct TakenAgain {
    ending: Ending,
    survey: SurveyRecord,
}

/// What follows a closing survey.
#[derive(Debug, Clone, Copy, PartialEq)]
enum Wait {
    Again,
    /// It matched, or it could not be judged.
    Over,
    OutOfTime,
    OutOfExposure,
}

/// What a level of drive is being played for.
#[derive(Debug, Clone)]
struct Playing {
    /// The drive at the level asked for, over the whole grid.
    drive: HermitianStack,
    /// The level that drive is for, against the highest reference, dB, and the ceiling a
    /// person typed as it stood when the play began.
    asks_db: f64,
    under_db: f64,
    /// Levels under it in turn, dB, the last 0 unless the burst was held.
    stages: Vec<f64>,
    stage: usize,
    factor: DriveFactor,
    settling: bool,
    acc: Option<Estimate>,
    /// The same frame length by frame length.
    parts: Vec<Estimate>,
    held: Option<WorstLine>,
    started_unix: f64,
    time_s: f64,
    ceiling_s: f64,
    /// Those as each control has them.
    by_control: Vec<f64>,
    /// Each gauge's mean square in the last frame length counted.
    last_ms: Vec<f64>,
    /// The time as the drive's own level would take to put the same on the article, s.
    at_level_s: f64,
    /// What the entry level before this one measured, for a burst that is stopped early in
    /// this one.
    entry: Option<Estimate>,
    worst: Option<WorstMeasured>,
    worst_expected: Option<WorstLine>,
    /// The reading nearest to its margin, and how far over the margin it was, dB.
    highest: Option<(WorstMeasured, f64)>,
    dose: DoseSum,
    /// Seconds each of `parts` took, the settling before the first in it.
    part_s: Vec<f64>,
    settle_s: f64,
    /// Seconds at the levels before this one.
    entry_s: f64,
    /// Frame lengths of that settling so far.
    settled: usize,
    /// Frames averaged at the levels before this one.
    earlier: usize,
    seed: u64,
    /// The watch inside a frame length has cut it.
    cut_inside: bool,
    /// Signals played before this one, and what the first of them measured.
    repeats: usize,
    first: Option<FirstSignal>,
}

/// What the first signal of a burst measured, kept while others are played.
#[derive(Debug, Clone)]
struct FirstSignal {
    acc: Option<Estimate>,
    parts: Vec<Estimate>,
    held: Option<WorstLine>,
}

impl Playing {
    fn db(&self) -> f64 {
        self.stages[self.stage]
    }
    /// The level now played, against the highest reference, dB.
    fn level_db(&self) -> f64 {
        self.asks_db + self.db()
    }
    fn reached(&self) -> Vec<f64> {
        self.stages[..=self.stage].to_vec()
    }
    fn target(&self) -> HermitianStack {
        at_level(&self.drive, self.db())
    }
    /// The mean spectrum of the latest `parts` frame lengths and its frames.
    fn latest(&self, parts: usize) -> (Vec<f64>, usize) {
        let of = &self.parts[self.parts.len() - parts..];
        let frames: usize = of.iter().map(|e| e.frames).sum();
        let mut out = vec![0.0; of[0].auto.len()];
        for e in of {
            let share = e.frames as f64 / frames.max(1) as f64;
            out.iter_mut()
                .zip(&e.auto)
                .for_each(|(o, v)| *o += share * v);
        }
        (out, frames)
    }
    fn last(&self) -> bool {
        self.stage + 1 == self.stages.len()
    }
}

/// What a chunk made of the play it belongs to.
enum Heard {
    Going,
    Complete,
    Cut(WorstLine, CutOn),
    Overloaded(Vec<u32>),
    Lowered,
}

#[derive(Debug, Clone, Copy, PartialEq)]
struct Rung {
    asked_db: f64,
    kind: BurstKind,
}

/// A burst made ready: its drive and what was done to it.
struct Ready {
    predicted: Prediction,
    drive: HermitianStack,
    shaping: Shaping,
    law: Option<Law>,
    refused: Vec<BurstRefusal>,
}

/// The measurement engine. See the module's words.
pub struct ModelFinder {
    cfg: FinderConfig,
    table: ChannelTable,
    lc: LoopConfig,
    station: StationClass,
    backend: Option<Box<dyn Backend>>,
    player: Option<Player>,
    factory: Option<Arc<dyn MimoLawFactory>>,
    clock: Arc<dyn LawClock>,
    rows: Vec<ChannelRow>,
    plan: Plan,
    state: FinderState,
    band: (usize, usize),
    df_hz: f64,
    limit: Vec<f64>,
    reference_ms: Vec<f64>,
    noise: Option<Estimate>,
    playing: Option<Playing>,
    pending: Option<(Rung, Shaping, Option<Law>)>,
    /// What the burst in progress was predicted to do.
    predicted: Option<Prediction>,
    /// The next burst, worked out already to be shown.
    made_ready: Option<(Rung, Ready)>,
    /// Frame lengths left to wait at zero drive for an article that was driven too far.
    rest: usize,
    /// The hold decided on and not answered yet.
    decided: Option<Decided>,
    /// A cut the run goes on from by itself, until it has played past it. When the run ends
    /// before that, it is a hold.
    cut: Option<Decided>,
    broken_off: Option<(FinderState, f64)>,
    /// The controls that fell in the climb, by their place. Nothing is counted from them.
    fallen: Vec<usize>,
    /// A person took an abrupt step as the model: the next burst grows by the step alone.
    accepted: bool,
    /// The most drive power of each line after a cut.
    most: Option<Vec<f64>>,
    second_survey: Option<Measured>,
    closing_survey: Option<Measured>,
    plays: u64,
    // The survey.
    survey_vrms: Vec<f64>,
    survey_steps: usize,
    /// How far the search has raised the drives, dB.
    survey_rise_db: f64,
    survey_set: bool,
    /// What the first survey drove before the play that measured it.
    survey_time: (f64, f64),
    opening: Vec<SurveyRecord>,
    /// Every later survey that was cut, overloaded or stopped, by its part.
    unfinished: Vec<(ClimbPart, SurveyRecord)>,
    /// The gauges the surveys after the climb do not count.
    aside: Vec<GaugeAside>,
    repeat: Option<Reading>,
    /// What averaging alone makes of its worst third-octave band.
    repeat_noise: f64,
    gates: Gates,
    /// The closing surveys taken so far, and what they came to.
    closings: Vec<(SurveyRecord, Check)>,
    /// What the first closing survey measured.
    first_closing: Option<InHand>,
    closing: Option<Closing>,
    again: Option<TakenAgain>,
    surveys_again: Vec<SurveyAgain>,
    // The climb.
    rungs: Vec<Rung>,
    /// The ceiling a person typed, and what it was at this step against the highest
    /// reference, dB; infinite without one.
    typed: Option<Arc<TypedCeiling>>,
    top_db: f64,
    tries: usize,
    last: Option<(HermitianStack, f64)>,
    last_way: Vec<(u32, i8)>,
    hand: Option<InHand>,
    resonances: Vec<Resonance>,
    levels: Vec<LevelRecord>,
    bursts: Vec<Burst>,
    ending: Option<Ending>,
    driven_s: f64,
    exposure_s: f64,
    notes: Vec<String>,
}

impl ModelFinder {
    /// Check the setup and plan the run. Nothing is opened or driven.
    pub fn new(
        cfg: FinderConfig,
        table: ChannelTable,
        lc: LoopConfig,
        backend: Box<dyn Backend>,
        station: StationClass,
    ) -> Result<Self, FinderError> {
        cfg.validate(&lc, &table).map_err(FinderError::Config)?;
        let factory = match &cfg.burst.law {
            BurstLaw::Series(choice) => builtin_factory(choice, cfg.controls.len()).ok(),
            BurstLaw::PerLinePseudoInverse { .. } => None,
        };
        let shape = &cfg.shape_reference().spec;
        let (band, df_hz) = (shape.band, shape.df_hz);
        let mean_square = |i: usize| -> f64 {
            (band.0..band.1)
                .map(|l| shape.sdm.get(l, i, i).re)
                .sum::<f64>()
                * df_hz
        };
        let rungs = cfg.ladder_db.iter().map(|db| Rung {
            asked_db: *db,
            kind: BurstKind::Ladder,
        });
        Ok(ModelFinder {
            plan: Plan::new(&cfg, &lc),
            rows: crate::store::rows(&cfg, &table),
            limit: cfg.full_level_limit(),
            reference_ms: (0..cfg.controls.len()).map(mean_square).collect(),
            survey_vrms: cfg
                .drives
                .iter()
                .map(|d| cfg.survey.start_vrms.min(survey_most(d)))
                .collect(),
            rungs: rungs.collect(),
            typed: cfg.typed_share.map(|s| Arc::new(TypedCeiling::new(s))),
            top_db: cfg.typed_share.map_or(f64::INFINITY, |s| 20.0 * s.log10()),
            band,
            df_hz,
            factory,
            clock: Arc::new(MonotonicClock::new()),
            table,
            lc,
            station,
            backend: Some(backend),
            player: None,
            state: FinderState::Planned,
            noise: None,
            playing: None,
            pending: None,
            predicted: None,
            made_ready: None,
            second_survey: None,
            closing_survey: None,
            plays: 0,
            survey_steps: 0,
            survey_rise_db: 0.0,
            rest: 0,
            decided: None,
            cut: None,
            broken_off: None,
            fallen: Vec::new(),
            accepted: false,
            most: None,
            survey_set: false,
            survey_time: (0.0, 0.0),
            opening: Vec::new(),
            unfinished: Vec::new(),
            aside: Vec::new(),
            repeat: None,
            repeat_noise: 0.0,
            gates: Gates::default(),
            closings: Vec::new(),
            first_closing: None,
            closing: None,
            again: None,
            surveys_again: Vec::new(),
            tries: 0,
            last: None,
            last_way: Vec::new(),
            hand: None,
            resonances: Vec::new(),
            levels: Vec::new(),
            bursts: Vec::new(),
            ending: None,
            driven_s: 0.0,
            exposure_s: 0.0,
            notes: Vec::new(),
            cfg,
        })
    }

    /// The factory of a law that is not built in, resolved by the host.
    pub fn with_law_factory(mut self, factory: Arc<dyn MimoLawFactory>) -> Self {
        self.factory = Some(factory);
        self
    }

    pub fn plan(&self) -> &Plan {
        &self.plan
    }
    pub fn config(&self) -> &FinderConfig {
        &self.cfg
    }
    pub fn loop_config(&self) -> &LoopConfig {
        &self.lc
    }
    pub fn state(&self) -> &FinderState {
        &self.state
    }
    pub fn channel_rows(&self) -> &[ChannelRow] {
        &self.rows
    }
    pub fn table(&self) -> &ChannelTable {
        &self.table
    }
    pub fn levels(&self) -> &[LevelRecord] {
        &self.levels
    }
    pub fn bursts(&self) -> &[Burst] {
        &self.bursts
    }
    pub fn opening(&self) -> &[SurveyRecord] {
        &self.opening
    }
    pub fn repeat_reading(&self) -> Option<&Reading> {
        self.repeat.as_ref()
    }

    /// What the averaging of the two opening surveys alone reads in their worst band.
    pub fn repeat_noise(&self) -> f64 {
        self.repeat_noise
    }
    pub fn gates(&self) -> Gates {
        self.gates
    }
    /// The closing survey against the first, judged on the opening's gates. None until it
    /// needs no other.
    pub fn closing(&self) -> Option<&Closing> {
        self.closing.as_ref()
    }
    /// Every closing survey taken so far.
    pub fn closings(&self) -> &[(SurveyRecord, Check)] {
        self.closing.as_ref().map_or(&self.closings, |c| &c.taken)
    }
    pub fn resonances(&self) -> &[Resonance] {
        &self.resonances
    }
    pub fn noise(&self) -> Option<&Estimate> {
        self.noise.as_ref()
    }
    /// The highest limit in force on each line, `[line, watched gauge]`.
    pub fn full_level_limit(&self) -> &[f64] {
        &self.limit
    }
    /// The levels the search for the survey's level has played.
    pub fn survey_steps(&self) -> usize {
        self.survey_steps
    }
    /// The most the run may come to, in seconds at the ceiling.
    pub fn budget_s(&self) -> f64 {
        self.plan.budget_s
    }

    /// The surveys that drove the article and gave no result, by the part they belong to.
    /// What the first survey drove before it was measured is in its own record.
    pub fn unfinished(&self) -> &[(ClimbPart, SurveyRecord)] {
        &self.unfinished
    }

    /// Seconds the drives have been on, whatever came of what they played.
    pub fn driven_s(&self) -> f64 {
        self.driven_s
    }
    /// Those of the burst or the survey in progress.
    pub fn playing_s(&self) -> f64 {
        self.playing.as_ref().map_or(0.0, |p| p.time_s)
    }
    /// Seconds at the ceiling so far, by power, as measured.
    pub fn exposure_s(&self) -> f64 {
        self.exposure_s
    }
    /// The level the climb is playing, dB under the one its burst asked for, and the
    /// frames measured there so far.
    pub fn playing_at(&self) -> Option<(f64, usize)> {
        self.pending.as_ref()?;
        let p = self.playing.as_ref()?;
        Some((p.db(), p.acc.as_ref().map_or(0, |e| e.frames)))
    }
    /// The drives are at zero and the article is read while it rings down after a cut.
    pub fn resting(&self) -> bool {
        self.playing.is_none() && self.rest > 0
    }
    /// The burst in progress; none between bursts and outside the climb.
    pub fn playing(&self) -> Option<NowPlaying> {
        let (rung, ..) = self.pending.as_ref()?;
        let p = self.playing.as_ref()?;
        let (entry, whole) = (entry_frames(&self.cfg), self.cfg.burst.frames);
        let leaves = p.last() || p.held.is_some();
        let frames = p.acc.as_ref().map_or(0, |e| e.frames);
        // A burst that is held where it is goes to no later level.
        let entries = if p.held.is_some() {
            p.stage
        } else {
            p.stages.len() - 1
        };
        Some(NowPlaying {
            asked_db: rung.asked_db,
            kind: rung.kind,
            stages_db: p.stages.clone(),
            stage: p.stage,
            settling: p.settling,
            frames,
            frames_planned: if leaves { whole } else { entry },
            burst_frames: p.earlier + frames,
            burst_frames_planned: entries * entry + whole,
            held: p.held,
            time_s: p.time_s,
            ceiling_s: p.ceiling_s,
            highest: p.highest.map(|(w, _)| w),
            predicted: self.predicted.clone()?,
        })
    }

    /// The bursts still to come as the run stands, in order, without the one in
    /// progress: the ladder's, the half steps put in and the retries. None once the
    /// climb is over.
    pub fn upcoming(&self) -> Vec<Upcoming> {
        if self.ending.is_some() || self.over() {
            return Vec::new();
        }
        let planned = self.planned();
        let rungs = planned.iter().skip(usize::from(self.pending.is_some()));
        rungs
            .map(|r| Upcoming {
                asked_db: r.asked_db,
                kind: r.kind,
            })
            .collect()
    }

    /// The averages of the burst or the survey in progress, over the frames at its
    /// present level; none before the first of them.
    pub fn running_spectrum(&self) -> Option<RunningSpectrum> {
        let p = self.playing.as_ref()?;
        let e = p.acc.as_ref()?;
        let gauges = e.g_rd.rows();
        let watched = self.cfg.n_watched();
        Some(RunningSpectrum {
            worst: worst_line(&e.auto, gauges, &self.limit, watched, self.band),
            power: e.auto.clone(),
            gauges,
            frames: e.frames,
            stage_db: p.db(),
        })
    }

    /// The next burst as the model in hand predicts it. None unless the climb stands
    /// between two bursts: one in progress will change the model, and so may a hold. It
    /// is worked out once and played as it was shown.
    pub fn next_burst(&mut self) -> Result<Option<Prediction>, FinderError> {
        self.look_at_ceiling();
        let between = self.state == FinderState::Climb && self.playing.is_none();
        let Some(&rung) = self.planned().first().filter(|_| between) else {
            return Ok(None);
        };
        let ready = match self.made_ready.take() {
            Some((r, ready)) if r == rung => ready,
            _ => self.ready(rung)?,
        };
        let predicted = ready.predicted.clone();
        self.made_ready = Some((rung, ready));
        Ok(Some(predicted))
    }

    /// Every burst still to come, as the model in hand predicts it: the next one as
    /// [`Self::next_burst`] has it, and each after it as if the one before had played as
    /// predicted. Empty unless the climb stands between two bursts.
    pub fn outlook(&mut self) -> Result<Vec<Prediction>, FinderError> {
        let Some(next) = self.next_burst()? else {
            return Ok(Vec::new());
        };
        let mut last = self
            .made_ready
            .as_ref()
            .map(|(r, ready)| (ready.drive.clone(), r.asked_db));
        let mut all = vec![next];
        for &rung in &self.planned()[1..] {
            let r = self.worked_out(rung, last.as_ref(), false)?;
            all.push(r.predicted);
            last = Some((r.drive, rung.asked_db));
        }
        Ok(all)
    }

    /// The second opening survey as it was measured, and the closing one: the first is
    /// the first of [`Self::levels`].
    pub fn second_survey(&self) -> Option<&Measured> {
        self.second_survey.as_ref()
    }
    pub fn closing_survey(&self) -> Option<&Measured> {
        self.closing_survey.as_ref()
    }

    /// Where in its frame a run that ended [`FinderState::Aborted`] was stopped; none when
    /// nothing was playing.
    pub fn stopped_at(&self) -> Option<StoppedAt> {
        self.player.as_ref()?.stopped_at()
    }

    /// The survey that was playing when the run was stopped, by the state the run was in, and
    /// its seconds of drive. It gave no result.
    pub fn broken_off(&self) -> Option<(&FinderState, f64)> {
        self.broken_off.as_ref().map(|(part, s)| (part, *s))
    }

    /// The hold the run has decided on and no person has answered, from the moment it is
    /// decided. A run that ends before it comes to its hold still has it.
    pub fn decided(&self) -> Option<&Decided> {
        self.decided.as_ref()
    }

    /// What ended the climb, once something has.
    pub fn ending(&self) -> Option<&Ending> {
        self.ending.as_ref()
    }
    /// What happened, in words, in order.
    pub fn notes(&self) -> &[String] {
        &self.notes
    }
    pub(crate) fn lag_s(&self) -> f64 {
        self.player.as_ref().map_or(0.0, Player::lag_s)
    }
    pub(crate) fn band(&self) -> (usize, usize) {
        self.band
    }
    /// The run is over or waits for a person: a step would do nothing.
    pub fn idle(&self) -> bool {
        matches!(
            self.state,
            FinderState::Planned
                | FinderState::Held(_)
                | FinderState::Done(_)
                | FinderState::Aborted(_)
        )
    }

    fn player(&mut self) -> Result<&mut Player, FinderError> {
        let closed = || FinderError::BadState("the run is not armed".into());
        self.player.as_mut().ok_or_else(closed)
    }

    /// Keep `words` with the run, and with the model it stores.
    pub fn note(&mut self, words: impl Into<String>) {
        self.notes.push(words.into());
    }

    // ---- what a person does --------------------------------------------------------

    /// Open the station and arm the run. The drives stay at zero.
    pub fn start(&mut self) -> Result<(), FinderError> {
        if self.station != StationClass::HertzforgeSim && self.typed.is_none() {
            return Err(FinderError::BadState(
                "on hardware a run needs the ceiling a person typed for the article".into(),
            ));
        }
        let Some(backend) = self.backend.take() else {
            return Err(FinderError::BadState("the run was started before".into()));
        };
        if self.factory.is_none() && matches!(self.cfg.burst.law, BurstLaw::Series(_)) {
            return Err(FinderError::Law(
                "the series' control law is not a built-in one and no factory was given for it"
                    .into(),
            ));
        }
        let (cfg, limit) = (&self.cfg, &self.limit);
        let player = Player::open(cfg, limit, &self.table, &self.lc, backend, self.station);
        self.player = Some(player.map_err(FinderError::Station)?);
        self.state = FinderState::Noise;
        Ok(())
    }

    /// The ceiling a person typed, for a host that lowers it while the run goes on. The next
    /// step meets it: a burst over it is taken down, and no later one passes it.
    pub fn typed_ceiling(&self) -> Option<Arc<TypedCeiling>> {
        self.typed.clone()
    }

    /// The highest level the climb has driven the article to, dB under the ceiling: what was
    /// asked of the drive, not what the article made of it.
    pub fn highest_played(&self) -> Option<f64> {
        let played = self.bursts.iter().filter(|b| b.time_s > 0.0);
        let played = played.flat_map(|b| b.stages_db.iter().map(|s| b.asked_db + s));
        let now = self.playing.as_ref().filter(|p| p.time_s > 0.0);
        let now = now.zip(self.pending.as_ref());
        let now = now.map(|(p, (rung, ..))| rung.asked_db + p.db());
        played.chain(now).reduce(f64::max)
    }

    /// The drives' ramp, on which any thread may ask for a controlled stop. The run
    /// ends at the step that meets it.
    pub fn drive_ramp(&self) -> Option<Arc<DriveRamp>> {
        self.player.as_ref().map(Player::ramp)
    }

    /// Bring the drives to zero now and end the run.
    pub fn abort(&mut self, why: &str) {
        if self.again.is_some() {
            self.halt();
            self.last_reading();
            self.keep_cut();
            return self.end_again(Err(format!("It was ended: {why}.")));
        }
        if self.over() {
            // What ended the run stays what ended it.
            return;
        }
        let playing = self.playing.is_some();
        if let Some(p) = self.player.as_mut() {
            if playing {
                p.stopped_between();
            }
        }
        self.halt();
        self.finish_stopped();
        if let Some(p) = self.player.as_mut() {
            p.stop(0);
        }
        self.state = FinderState::Aborted(Trip::Host(why.into()));
    }

    /// Go on after a hold, with the person's reason. An abrupt step is accepted as
    /// the model in hand.
    pub fn continue_with(&mut self, reason: &str) -> Result<(), FinderError> {
        let FinderState::Held(hold) = self.state.clone() else {
            return Err(FinderError::BadState("the run is not held".into()));
        };
        if reason.trim().is_empty() {
            return Err(FinderError::BadState(
                "say why the run may go on; the reason is kept with it".into(),
            ));
        }
        self.note(format!("Continued after a hold: {}", reason.trim()));
        self.decided = None;
        self.tries = 0;
        self.made_ready = None;
        match hold {
            // The level stays out of reach: go to the closing survey.
            Hold::NotReached { asked_db } => {
                self.ending = Some(Ending::NotReached { asked_db });
                self.rungs.clear();
                self.next_part();
            }
            Hold::FarOver(at) => {
                self.ending = Some(Ending::FarOver(at));
                self.rungs.clear();
                self.next_part();
            }
            Hold::GaugeFell(fell) => {
                self.ending = Some(Ending::GaugeFell(fell));
                self.next_part();
            }
            Hold::SurveyOverLimit(_) | Hold::Overloaded(_) => {
                self.state = match (self.opening.len(), self.ending.is_some()) {
                    (0, _) => FinderState::OpeningSurvey(1),
                    (1, _) => FinderState::OpeningSurvey(2),
                    (_, true) => FinderState::ClosingSurvey,
                    _ => FinderState::Climb,
                };
            }
            // Only a run that is over has this one.
            Hold::BurstOverLimit(_) => self.next_part(),
            Hold::Abrupt(_) => {
                self.accepted = true;
                self.next_part();
            }
            Hold::NotJudged(_) | Hold::NotRepeatable => self.next_part(),
        }
        Ok(())
    }

    /// Let go of the station of a run that is over: its drives are at zero, and what was
    /// measured is kept.
    pub fn release_station(&mut self) {
        if self.over() {
            self.player = None;
        }
    }

    /// Whether [`Self::survey_again`] has something to look at: a run that ended with a
    /// closing survey that did not match, and has not matched since.
    pub fn may_survey_again(&self) -> bool {
        let matches = |c: &Check| c.verdict == CheckVerdict::Current;
        let closing = self.closing.as_ref();
        let last = self.surveys_again.last().map(|a| a.outcome.as_ref());
        matches!(self.state, FinderState::Done(_))
            && closing.is_some_and(|c| !matches(&c.last().1))
            && !last.is_some_and(|c| c.is_ok_and(matches))
    }

    /// Take the opening survey once more, at its own level, on a run that is over. Its
    /// steps are [`Self::step`]'s, and at its end the station is let go of again. It adds to
    /// the exposure and changes neither the closing result nor the model.
    pub fn survey_again(
        &mut self,
        backend: Box<dyn Backend>,
        unix: f64,
    ) -> Result<(), FinderError> {
        let ending = match &self.state {
            FinderState::Done(ending) if self.may_survey_again() => ending.clone(),
            _ => {
                return Err(FinderError::BadState(
                    "there is nothing to survey again: the run is not over, or its article \
                     matches its opening survey"
                        .into(),
                ))
            }
        };
        // Another stretch of noise than any before it.
        self.plays += 1;
        let mut lc = self.lc.clone();
        lc.cola_seed = self.next_seed();
        let (cfg, limit) = (&self.cfg, &self.limit);
        let player = Player::open(cfg, limit, &self.table, &lc, backend, self.station);
        let mut player = player.map_err(FinderError::Station)?;
        player.find_lag();
        self.player = Some(player);
        self.playing = None;
        self.rest = 0;
        (self.decided, self.cut) = (None, None);
        let survey = SurveyRecord {
            started_unix: unix,
            time_s: 0.0,
            ceiling_s: 0.0,
            entry_s: 0.0,
            stage_db: 0.0,
        };
        self.again = Some(TakenAgain { ending, survey });
        self.state = FinderState::SurveyAgain;
        Ok(())
    }

    /// The surveys taken again so far.
    pub fn surveys_again(&self) -> &[SurveyAgain] {
        &self.surveys_again
    }

    /// The survey now being taken again, as far as it has got.
    pub fn surveying_again(&self) -> Option<SurveyRecord> {
        self.again.as_ref().map(|a| a.survey)
    }

    fn again_step(&mut self, unix: f64) -> Result<(), FinderError> {
        let ramp = self.drive_ramp();
        if let Some(ramp) = ramp.filter(|r| r.stop_requested().is_some()) {
            // The drives come down before the station is let go of.
            let down = match self.playing.is_some() && ramp.moving() {
                true => self.play_out(),
                false => Ok(()),
            };
            self.halt();
            self.keep_cut();
            self.end_again(Err("It was stopped.".into()));
            return down;
        }
        let did = match self.resting() {
            true => self.rest_step(),
            false => self.survey_step(None, unix),
        };
        let why = match (&did, &self.state) {
            (Err(e), _) => e.to_string(),
            (_, FinderState::Held(Hold::SurveyOverLimit(at))) => format!(
                "Gauge {} read {:.1} dB over its limit at {:.1} Hz.",
                self.cfg.gauges()[at.gauge],
                at.over_db,
                at.line as f64 * self.df_hz
            ),
            (_, FinderState::Held(_)) => "An input was overloaded.".into(),
            (_, FinderState::Aborted(_)) => "The station or a protection stopped it.".into(),
            _ => return Ok(()),
        };
        self.end_again(Err(why));
        Ok(())
    }

    /// The survey taken again is over: the station is let go of and the run is as it was.
    fn end_again(&mut self, outcome: Result<Check, String>) {
        let Some(again) = self.again.take() else {
            return;
        };
        if let Some(mut p) = self.player.take() {
            p.stop(0);
        }
        self.playing = None;
        self.surveys_again.push(SurveyAgain {
            survey: again.survey,
            outcome,
            set_aside: std::mem::take(&mut self.aside),
        });
        self.state = FinderState::Done(again.ending);
    }

    /// End the climb at a hold. The closing survey still runs, unless it is what was held.
    pub fn end_climb(&mut self) -> Result<(), FinderError> {
        if !self.may_end_climb() {
            return Err(FinderError::BadState(
                "the climb can be ended here only while the run is held".into(),
            ));
        }
        self.decided = None;
        if let Some(ending) = &self.ending {
            // The climb was over and its closing survey was held: end without one.
            self.state = FinderState::Done(ending.clone());
            return Ok(());
        }
        self.ending = Some(match self.state {
            // What stopped the climb is the gauge, whichever way the person goes on.
            FinderState::Held(Hold::GaugeFell(fell)) => Ending::GaugeFell(fell),
            _ => Ending::EndedAtHold,
        });
        self.state = FinderState::ClosingSurvey;
        Ok(())
    }

    fn may_end_climb(&self) -> bool {
        matches!(self.state, FinderState::Held(_)) && !self.levels.is_empty()
    }

    /// [`Self::end_climb`] with the person's reason, which is kept in the record.
    pub fn end_climb_because(&mut self, reason: &str) -> Result<(), FinderError> {
        let reason = reason.trim();
        if reason.is_empty() {
            return Err(FinderError::BadState(
                "say why the climb ends; the reason is kept with it".into(),
            ));
        }
        self.end_climb()?;
        self.note(format!("The climb was ended at a hold: {reason}"));
        Ok(())
    }

    /// The climb while levels are left, then the closing survey. Later stages go
    /// between the two.
    fn next_part(&mut self) {
        self.made_ready = None;
        if self.rungs.is_empty() || self.ending.is_some() {
            self.ending.get_or_insert(Ending::Completed);
            self.state = FinderState::ClosingSurvey;
        } else {
            self.state = FinderState::Climb;
        }
    }

    fn hold(&mut self, why: Hold) {
        self.decide(why.clone());
        self.state = FinderState::Held(why);
    }

    /// The run is to be held for `why`, whatever comes between now and its hold.
    fn decide(&mut self, why: Hold) {
        self.cut = None;
        self.decided = Some(Decided {
            hold: why,
            at: self.state.clone(),
        });
    }

    /// The drives were cut on a limit, and it is not worked out yet what follows.
    fn was_cut(&mut self, at: WorstLine) {
        let hold = match self.pending {
            Some(_) => Hold::BurstOverLimit(at),
            None => Hold::SurveyOverLimit(at),
        };
        self.cut = Some(Decided {
            hold,
            at: self.state.clone(),
        });
    }

    /// The run ends here: a cut it has not played past is a hold.
    fn keep_cut(&mut self) {
        if let Some(cut) = self.cut.take() {
            self.decided.get_or_insert(cut);
        }
    }

    // ---- one step --------------------------------------------------------------------

    /// One frame length of drive, or the work between two bursts. `unix` is the host's
    /// clock, kept as the time of what starts now.
    pub fn step(&mut self, unix: f64) -> Result<&FinderState, FinderError> {
        self.look_at_ceiling();
        if self.again.is_some() {
            return self.again_step(unix).map(|()| &self.state);
        }
        let ramp = self.drive_ramp();
        if let Some(ramp) = ramp.filter(|r| r.stop_requested().is_some() && !self.idle()) {
            // A burst that has not played its first frame has its drives at zero.
            if self.playing_s() > 0.0 && ramp.moving() {
                // Play on while the drives come down; what is heard is only counted.
                self.play_out()?;
                if self.idle() {
                    return Ok(&self.state);
                }
            }
            self.halt();
            self.finish_stopped();
            self.stop_drives()?;
            self.state = FinderState::Done(Ending::Stopped);
            return Ok(&self.state);
        }
        let was_idle = self.idle();
        let resting = self.resting();
        let did = match self.state.clone() {
            _ if resting && !was_idle => self.rest_step(),
            FinderState::Noise => self.noise_step(),
            FinderState::OpeningSurvey(n) => self.survey_step(Some(n), unix),
            FinderState::ClosingSurvey => self.survey_step(None, unix),
            FinderState::Climb => self.climb_step(unix),
            _ => Err(FinderError::BadState(
                "there is no step to take: the run is planned, held or over".into(),
            )),
        };
        if let (Err(e), false) = (&did, was_idle || self.over()) {
            // Whatever could not be worked out, the drives do not stay on and the run
            // does not go on from half a step.
            let (words, why) = (format!("The run ended: {e}"), Ending::Failed(e.clone()));
            self.halt();
            self.finish_stopped();
            self.stop_drives()?;
            self.note(words);
            self.ending = Some(why.clone());
            self.state = FinderState::Done(why);
        }
        did.map(|()| &self.state)
    }

    /// Step until the run is over or held. `clock` gives the time in Unix seconds.
    pub fn run(&mut self, mut clock: impl FnMut() -> f64) -> Result<&FinderState, FinderError> {
        while !self.idle() {
            self.step(clock())?;
        }
        Ok(&self.state)
    }

    /// The signal's seed for the play now starting, all different.
    fn next_seed(&self) -> u64 {
        self.cfg
            .seed
            .wrapping_add((self.plays + 1).wrapping_mul(0x9E37_79B9))
    }

    /// Stop the station's outputs under what is playing, and count what the station played
    /// as it stopped at the level it came down from: the drive it held and its own ramp. The
    /// simulator holds none and has no ramp.
    fn halt(&mut self) {
        let beyond = self.player.as_mut().map_or(0.0, Player::halt);
        if beyond == 0.0 {
            return;
        }
        if let Some(mut p) = self.playing.take() {
            let last = p.last_ms.clone();
            self.count(&mut p, beyond, &last);
            self.playing = Some(p);
        }
    }

    fn stop_drives(&mut self) -> Result<(), FinderError> {
        self.plays += 1;
        let seed = self.next_seed();
        self.player()?.stop(seed);
        self.playing = None;
        Ok(())
    }

    /// Take the drives of `p` down and stop them, in this one step so that nothing is left
    /// playing. `false` when a protection ended the run on the way.
    fn end_play(&mut self, p: &mut Playing) -> Result<bool, FinderError> {
        // What the output plays of the end in which the drives are down already.
        let mut quiet = 0.0;
        if !p.cut_inside {
            match self.player()?.fall(&p.factor) {
                Ok(c) => {
                    // What is driven is the fall; the rest of the frame length is silence.
                    let share = c
                        .mean_square
                        .iter()
                        .map(|m| m * c.seconds / (c.fed_s + DOWN_S));
                    self.count(p, c.fed_s + DOWN_S, &share.collect::<Vec<_>>());
                    quiet = c.seconds - (c.fed_s + DOWN_S);
                }
                Err(trip) => {
                    self.tripped(p.clone(), trip);
                    return Ok(false);
                }
            }
        }
        let player = self.player()?;
        let beyond = player.halt();
        if player.plays_out() {
            // It is played, so it is told; it puts nothing on the article.
            p.time_s += quiet + beyond;
            self.driven_s += quiet + beyond;
        }
        self.stop_drives()?;
        Ok(true)
    }

    /// Whether a controlled stop was asked for.
    fn stopping(&self) -> bool {
        let ramp = self.player.as_ref().map(Player::ramp);
        ramp.is_some_and(|r| r.stop_requested().is_some())
    }

    /// What the watch inside a frame length read of a play that ends early, up to the last
    /// sample there is of it.
    fn last_reading(&mut self) {
        let Some(mut p) = self.playing.take() else {
            return;
        };
        if let Some(player) = &self.player {
            player.last_look();
            if let Some((at, past)) = player.highest_inside() {
                if p.highest.is_none_or(|(_, was)| past > was) {
                    let reading = WorstMeasured {
                        at,
                        frames: 1,
                        stage_db: p.db(),
                    };
                    p.highest = Some((reading, past));
                }
            }
        }
        let met = self.player.as_ref().and_then(Player::excess);
        self.met(&mut p, met);
        self.playing = Some(p);
    }

    /// Keep what a stopped burst was, so that its exposure is not lost.
    fn finish_stopped(&mut self) {
        self.last_reading();
        let cut = self.cut.as_ref().map(|c| c.hold.clone());
        self.keep_cut();
        if self.again.is_some() {
            return;
        }
        self.look_at_stopped();
        self.ending = Some(Ending::Stopped);
        let Some((rung, shaping, _)) = self.pending.take() else {
            let part = self.state.clone();
            self.broken_off = self.playing.as_ref().map(|p| (part, p.time_s));
            return self.set_aside();
        };
        if let Some(p) = self.playing.take() {
            let outcome = match cut {
                Some(Hold::BurstOverLimit(on)) if p.cut_inside => BurstOutcome::Cut {
                    stage_db: p.db(),
                    on,
                    from: CutOn::RunningSpectrum,
                },
                _ => BurstOutcome::Stopped,
            };
            self.bursts.push(Burst {
                asked_db: rung.asked_db,
                kind: rung.kind,
                outcome,
                shaping,
                stages_db: p.reached(),
                drive: p.drive,
                time_s: p.time_s,
                ceiling_s: p.ceiling_s,
                worst: p.worst,
                highest: p.highest.map(|(w, _)| w),
                worst_expected: p.worst_expected,
                dose: Some(p.dose.worst()),
                verdict: None,
                within: None,
                level: None,
                signals: p.repeats + 1,
            });
        }
    }

    /// A burst stopped with enough measured to show that a gauge had fallen holds for it: the
    /// next run would take the gauge as it is now for sound.
    fn look_at_stopped(&mut self) {
        let Some(mut p) = self.playing.take() else {
            return;
        };
        let whole = |e: &&Estimate| e.frames >= entry_frames(&self.cfg);
        let read = p.acc.as_ref().filter(whole).or(p.entry.as_ref());
        let read = read.filter(|_| self.pending.is_some() && !p.cut_inside);
        let fell = read.map(|e| self.gauges_fell(e)).unwrap_or_default();
        if let Some(worst) = self.take_fallen(&mut p, &fell) {
            if self.decided.is_none() {
                self.decide(Hold::GaugeFell(worst));
            }
        }
        self.playing = Some(p);
    }

    /// Keep what a survey that gives no result drove.
    fn set_aside(&mut self) {
        let Some(p) = self.playing.take() else {
            return;
        };
        if self.again.is_some() {
            // It has a record of its own.
            return;
        }
        let part = match self.opening.len() {
            0 => {
                self.survey_time.0 += p.time_s;
                self.survey_time.1 += p.ceiling_s;
                return;
            }
            1 => ClimbPart::OpeningSurvey,
            _ => ClimbPart::ClosingSurvey,
        };
        let record = SurveyRecord::of(&p);
        self.unfinished.push((part, record));
    }

    /// Play a chunk; a trip ends the run and gives `None`.
    fn play(&mut self, factor: &DriveFactor) -> Result<Option<Chunk>, FinderError> {
        self.player()?.guard(None, Known::default());
        // Only silence is played here.
        match self.player()?.play(factor, f64::NEG_INFINITY) {
            Ok(c) => Ok(Some(c)),
            Err(trip) => {
                self.finish_stopped();
                self.state = FinderState::Aborted(trip);
                Ok(None)
            }
        }
    }

    fn over(&self) -> bool {
        matches!(self.state, FinderState::Aborted(_) | FinderState::Done(_))
    }

    /// One frame length with the drives at zero, while the article rings down.
    fn rest_step(&mut self) -> Result<(), FinderError> {
        let n = self.cfg.drives.len();
        let zero = DriveFactor::zeros(self.lc.nbins(), n, n);
        let Some(chunk) = self.play(&zero)? else {
            return Ok(());
        };
        let e = self.player()?.estimate(chunk);
        let w = worst_line(
            &e.auto,
            e.g_rd.rows(),
            &self.limit,
            self.cfg.n_watched(),
            self.band,
        );
        self.rest -= 1;
        if w.over_db < AT_REST_DB {
            self.rest = 0;
        }
        if self.rest == 0 {
            let decided = self.decided.clone();
            self.stop_drives()?;
            if let Some(why) = decided {
                self.state = FinderState::Held(why.hold);
            }
        }
        Ok(())
    }

    fn noise_step(&mut self) -> Result<(), FinderError> {
        let n = self.cfg.drives.len();
        let zero = DriveFactor::zeros(self.lc.nbins(), n, n);
        let Some(chunk) = self.play(&zero)? else {
            return Ok(());
        };
        let e = self.player()?.estimate(chunk);
        let acc = merge(self.noise.take(), e);
        let done = acc.frames >= self.cfg.survey.noise_frames;
        // A limit under the gauge's own noise can not be watched, and no drive meets it.
        let at = worst_line(
            &acc.auto,
            acc.g_rd.rows(),
            &self.limit,
            self.cfg.n_watched(),
            self.band,
        );
        self.noise = Some(acc);
        if done && at.over_db > -self.cfg.survey.line_margin_db {
            return Err(FinderError::Refused(Refusal::LimitInNoise {
                channel: self.cfg.gauges()[at.gauge],
                over_db: at.over_db,
                hz: at.line as f64 * self.df_hz,
                margin_db: self.cfg.survey.line_margin_db,
            }));
        }
        if done {
            self.stop_drives()?;
            self.state = FinderState::OpeningSurvey(1);
        }
        Ok(())
    }

    // ---- the ceiling a person typed ------------------------------------------------------

    /// Take the typed ceiling as it stands now, once for each step, for the plan and for the
    /// output alike.
    fn look_at_ceiling(&mut self) {
        let Some(typed) = &self.typed else {
            return;
        };
        let db = typed.db();
        if db != self.top_db {
            self.top_db = db;
            self.made_ready = None;
        }
        if let Some(p) = self.player.as_mut() {
            p.set_top(db);
        }
    }

    /// The levels still to come. None is over the ceiling a person typed: the first that is
    /// comes down to it, when that is a step worth playing, and the rest are left out.
    fn planned(&self) -> Vec<Rung> {
        let top = self.top_db - self.cfg.ceiling_db();
        let mut last = self.last.as_ref().map(|(_, db)| *db);
        let mut out = Vec::with_capacity(self.rungs.len());
        for &rung in &self.rungs {
            if rung.asked_db > top {
                if last.is_none_or(|db| top - db >= self.cfg.least_step_db) {
                    out.push(Rung {
                        asked_db: top,
                        ..rung
                    });
                }
                break;
            }
            last = Some(rung.asked_db);
            out.push(rung);
        }
        out
    }

    /// The overall response `drive` is predicted to give, against the highest reference, dB.
    fn predicted_db(&self, hand: &InHand, drive: &HermitianStack) -> f64 {
        let response = guards::predict_limits(&hand.response, drive, self.band);
        self.overall_db(&response, hand.response.rows())
    }

    /// Whether a person lowered the ceiling under the level of the burst that is playing.
    fn lowered(&self) -> bool {
        let p = self.playing.as_ref();
        p.is_some_and(|p| self.top_db < p.under_db && p.level_db() > self.top_db + ROUNDING_DB)
    }

    // ---- a play, whatever it is for ------------------------------------------------------

    fn begin(
        &mut self,
        drive: HermitianStack,
        stages: Vec<f64>,
        unix: f64,
    ) -> Result<(), FinderError> {
        let mut asks_db = self.cfg.ceiling_db()
            + match &self.pending {
                Some((rung, ..)) => rung.asked_db,
                None => -self.cfg.survey.below_ceiling_db,
            };
        if let (Some(_), Some(hand)) = (&self.typed, &self.hand) {
            // Whichever is higher: what was asked for, or what the drive is predicted to do.
            asks_db = asks_db.max(self.predicted_db(hand, &drive));
        }
        let first = at_level(&drive, stages[0]);
        self.player()?.find_lag_of_start();
        let factor = self.player()?.factor(&first).map_err(numbers)?;
        self.playing = Some(Playing {
            factor,
            drive,
            asks_db,
            under_db: self.top_db,
            stages,
            stage: 0,
            settling: true,
            acc: None,
            parts: Vec::new(),
            held: None,
            started_unix: unix,
            time_s: 0.0,
            ceiling_s: 0.0,
            worst: None,
            worst_expected: None,
            highest: None,
            dose: DoseSum::default(),
            by_control: vec![0.0; self.reference_ms.len()],
            last_ms: Vec::new(),
            at_level_s: 0.0,
            entry: None,
            part_s: Vec::new(),
            settle_s: 0.0,
            entry_s: 0.0,
            settled: 0,
            earlier: 0,
            seed: if self.plays == 0 {
                self.cfg.seed
            } else {
                self.next_seed()
            },
            cut_inside: false,
            repeats: 0,
            first: None,
        });
        Ok(())
    }

    /// One more chunk of what is playing, for the ramp of a stop, which is no longer
    /// than a chunk.
    fn play_out(&mut self) -> Result<(), FinderError> {
        let Some(p) = self.playing.take() else {
            return Ok(());
        };
        match self.player()?.play(&p.factor, f64::NEG_INFINITY) {
            Ok(chunk) => self.only_count(p, chunk),
            Err(trip) => self.tripped(p, trip),
        }
        Ok(())
    }

    /// A frame length that a stop took the drives down in. It is not what the article gives at
    /// its level, so nothing is measured on it.
    fn only_count(&mut self, mut p: Playing, chunk: Chunk) {
        self.count(&mut p, chunk.seconds, &chunk.mean_square);
        self.met(&mut p, chunk.excess);
        // An input past its range is that beside a stop as well.
        let first = self.decided.is_none() && self.cut.is_none();
        if first && !chunk.overloads.is_empty() {
            self.decide(Hold::Overloaded(chunk.overloads));
        }
        self.playing = Some(p);
    }

    /// A trip while `p` played: what the frame had driven by then counts, and the run ends.
    fn tripped(&mut self, mut p: Playing, trip: Trip) {
        if let Some(c) = self.player.as_mut().and_then(Player::take_cut_short) {
            let ms = match c.mean_square.is_empty() {
                true => p.last_ms.clone(),
                false => c.mean_square,
            };
            self.count(&mut p, c.seconds, &ms);
        }
        self.playing = Some(p);
        self.finish_stopped();
        self.state = FinderState::Aborted(trip);
    }

    /// The watch inside a frame length met an excess in one that nothing else is read of.
    fn met(&mut self, p: &mut Playing, met: Option<Excess>) {
        let Some(met) = met else { return };
        p.cut_inside = true;
        let reading = WorstMeasured {
            at: met.at,
            frames: 1,
            stage_db: p.db(),
        };
        if p.worst.is_none_or(|w| met.at.over_db > w.at.over_db) {
            p.worst = Some(reading);
        }
        self.was_cut(met.at);
    }

    /// Add `seconds` of drive to the exposure of its play and of the run.
    fn count(&mut self, p: &mut Playing, seconds: f64, mean_square: &[f64]) {
        let at_ceiling = self.cfg.ceiling_share.powi(2);
        let share = mean_square
            .iter()
            .zip(&self.reference_ms)
            .map(|(m, r)| m / r);
        // What a control that gives no number took is not known: it is counted at the
        // ceiling, so that the run's exposure and its budget still hold.
        let share = share.map(|s| if s.is_finite() { s } else { at_ceiling });
        let share: Vec<f64> = share.collect();
        for (sum, s) in p.by_control.iter_mut().zip(&share) {
            *sum += seconds * s / at_ceiling;
        }
        p.at_level_s += seconds * 10f64.powf(p.db() / 10.0);
        p.last_ms = mean_square.to_vec();
        let share = match self.fallen.is_empty() {
            true => share.iter().sum::<f64>() / self.reference_ms.len() as f64,
            false => self.sound_share(&share, p),
        };
        let ceiling_s = seconds * share / at_ceiling;
        p.time_s += seconds;
        p.ceiling_s += ceiling_s;
        self.driven_s += seconds;
        self.exposure_s += ceiling_s;
        if let Some(again) = &mut self.again {
            again.survey.time_s += seconds;
            again.survey.ceiling_s += ceiling_s;
        }
    }

    /// The mean of the controls' shares without those that fell; when none is left, what the
    /// opening survey predicts of the drive.
    fn sound_share(&self, share: &[f64], p: &Playing) -> f64 {
        let sound: Vec<f64> = (0..share.len())
            .filter(|i| !self.fallen.contains(i))
            .map(|i| share[i])
            .collect();
        if !sound.is_empty() {
            return sound.iter().sum::<f64>() / sound.len() as f64;
        }
        self.predicted_share(&p.target())
    }

    /// The mean share of the controls that the opening survey predicts of a drive.
    fn predicted_share(&self, drive: &HermitianStack) -> f64 {
        let Some(first) = self.levels.first() else {
            return self.cfg.ceiling_share.powi(2);
        };
        let of = &first.response.response;
        let said = guards::predict_limits(of, drive, self.band);
        let rms = level::rms(&said, of.rows(), self.band, self.df_hz);
        let each = rms.iter().zip(&self.reference_ms).map(|(r, m)| r * r / m);
        each.sum::<f64>() / self.reference_ms.len() as f64
    }

    /// The controls among the gauges that `fell` are counted no more, and what `p` put on the
    /// article is counted again without them: from the controls that are left, or, when none
    /// is, from what they read raised by as much as they fell. One that reads its noise says
    /// nothing to raise: what the opening survey predicts of the drive stands for it. Answers
    /// the one that fell furthest.
    fn take_fallen(&mut self, p: &mut Playing, fell: &[GaugeFell]) -> Option<GaugeFell> {
        let n = self.reference_ms.len();
        let place = |g: &GaugeFell| (0..n).find(|i| self.cfg.gauges()[*i] == g.channel);
        let controls: Vec<(usize, &GaugeFell)> =
            fell.iter().filter_map(|g| Some((place(g)?, g))).collect();
        if !controls.is_empty() {
            self.fallen.extend(controls.iter().map(|(i, _)| *i));
            self.fallen.sort_unstable();
            self.fallen.dedup();
            let sound: Vec<f64> = (0..n)
                .filter(|i| !self.fallen.contains(i))
                .map(|i| p.by_control[i])
                .collect();
            let again = match sound.is_empty() {
                false => sound.iter().sum::<f64>() / sound.len() as f64,
                true => {
                    let at_ceiling = self.cfg.ceiling_share.powi(2);
                    let predicted = self.predicted_share(&p.drive) * p.at_level_s / at_ceiling;
                    let raised = controls.iter().map(|(i, g)| match g.silent {
                        true => predicted,
                        false => p.by_control[*i] * 10f64.powf(g.under_db / 10.0),
                    });
                    raised.sum::<f64>() / controls.len() as f64
                }
            };
            let names: Vec<String> = controls
                .iter()
                .map(|(i, _)| self.cfg.gauges()[*i].to_string())
                .collect();
            let from = match sound.is_empty() {
                false => "the controls that are left",
                true => "what the opening survey predicts of the drive",
            };
            self.note(format!(
                "The exposure is not counted from control gauge {} from here on, but from {from}, \
                 and what was just played is counted again.",
                names.join(" and ")
            ));
            // What was counted from a gauge that reads low is never the more careful number.
            let more = (again - p.ceiling_s).max(0.0);
            p.ceiling_s += more;
            self.exposure_s += more;
            if let Some(again) = &mut self.again {
                again.survey.ceiling_s += more;
            }
        }
        let worst = fell.iter().max_by(|a, b| a.under_db.total_cmp(&b.under_db));
        worst.copied()
    }

    /// How many times a burst's running spectrum is looked at.
    fn looks(&self, frames: usize, stages: usize) -> f64 {
        let chunks = |f: usize| f.div_ceil(2) + 2;
        (chunks(frames) + (stages - 1) * chunks(entry_frames(&self.cfg))) as f64
    }

    /// Play one chunk of what is playing and read it. `None` when a protection ended
    /// the run.
    fn listen(&mut self, frames: usize) -> Result<Option<Heard>, FinderError> {
        let mut p = self.playing.take().expect("something is playing");
        if self.player()?.watches_inside() {
            // As far over as one frame alone must read, with the looks inside it counted.
            let looks = 8.0 * self.looks(frames, p.stages.len());
            let lines = ((self.band.1 - self.band.0) * self.cfg.n_watched()) as f64;
            let set = self.cfg.protections.measured_limit;
            let guard = set.zip(set.and_then(|m| m.frame_db)).map(|(m, db)| Guard {
                alone: scatter_ratio(1, m.false_cut / (lines * looks))
                    * 10f64.powf(-m.early_db / 10.0),
                changed: 10f64.powf(db / 10.0),
            });
            let known = self.known_at(&p.target());
            self.player()?.guard(guard, known);
        }
        let chunk = match self.player()?.play(&p.factor, p.level_db()) {
            Ok(chunk) => chunk,
            Err(trip) => {
                self.tripped(p, trip);
                return Ok(None);
            }
        };
        if self.stopping() {
            self.only_count(p, chunk);
            return Ok(None);
        }
        self.count(&mut p, chunk.seconds, &chunk.mean_square);
        // Known to the run before anything is worked out of it.
        if let Some(met) = chunk.excess {
            self.was_cut(met.at);
        }
        let heard = self.read(&mut p, chunk, frames);
        if let Ok(Heard::Cut(at, _)) = &heard {
            self.was_cut(*at);
        }
        self.playing = Some(p);
        heard.map(Some)
    }

    /// What the article is taken to do under `drive`: in a burst what it did at the level
    /// before, in a survey what it did in the first one, which set the survey's level.
    fn known_at(&self, drive: &HermitianStack) -> Known {
        let held = match self.pending {
            Some(_) => self.hand.as_ref(),
            None => self.levels.first().map(|l| &l.response),
        };
        let Some(held) = held else {
            return Known::default();
        };
        let (watched, drives) = (self.cfg.n_watched(), self.cfg.drives.len());
        let gauges = held.response.rows();
        let said = guards::predict_limits(&held.response, drive, self.band);
        let mut known = Known::default();
        for line in self.band.0..self.band.1 {
            for gauge in 0..watched {
                known
                    .response
                    .extend((0..drives).map(|d| held.response.get(line, gauge, d)));
                let limit = self.limit[line * watched + gauge];
                known.expected.push(said[line * gauges + gauge] / limit);
            }
        }
        known
    }

    /// The watch inside a frame length cut the drives. The frame length is over by now, and
    /// one that was cut near its end is followed by another, so that the reading shows the
    /// excess and not only that there is one.
    fn read_cut(
        &mut self,
        p: &mut Playing,
        chunk: Chunk,
        met: Excess,
    ) -> Result<Heard, FinderError> {
        let (watched, band) = (self.cfg.n_watched(), self.band);
        let lines = (band.1 - band.0) * watched;
        let chance = 0.01 / lines as f64;
        let stage_db = p.db();
        let first = !std::mem::replace(&mut p.cut_inside, true);
        let last = first.then(|| self.player.as_ref()?.estimate_to_cut(&chunk, met.before));
        let seconds = chunk.seconds + std::mem::take(&mut p.settle_s);
        let e = self.player()?.estimate(chunk);
        let gauges = e.g_rd.rows();
        let limit = &self.limit;
        let ratio = |power: &[f64], k: usize| {
            let (line, gauge) = (band.0 + k / watched, k % watched);
            power[line * gauges + gauge] / limit[line * watched + gauge]
        };
        // What the frame length held after the cut is in it: that is what the article took.
        let whole = Some((e.frames, chance));
        p.dose.add(lines, |k| ratio(&e.auto, k), seconds, whole);
        if first {
            if !p.parts.is_empty() {
                let (power, n) = p.latest(p.parts.len());
                let took: f64 = p.part_s.iter().sum();
                let before = Some((n, chance));
                p.dose.add(lines, |k| ratio(&power, k), took, before);
                let at = worst_line(&power, gauges, limit, watched, band);
                if p.worst.is_none_or(|w| at.over_db > w.at.over_db) {
                    p.worst = Some(WorstMeasured {
                        at,
                        frames: n,
                        stage_db,
                    });
                }
            }
            // The frames that cut are where a change shows.
            if let (Some(Some(last)), false) = (last, p.settling) {
                p.parts.push(last);
                p.part_s.push(0.0);
            }
            if met.after < self.lc.nfft / 2 {
                return Ok(Heard::Going);
            }
        }
        let reading = WorstMeasured {
            at: met.at,
            frames: 1,
            stage_db,
        };
        let past = met.at.over_db - met.margin_db;
        if p.highest.is_none_or(|(_, was)| past > was) {
            p.highest = Some((reading, past));
        }
        if p.worst.is_none_or(|w| met.at.over_db > w.at.over_db) {
            p.worst = Some(reading);
        }
        Ok(Heard::Cut(met.at, CutOn::RunningSpectrum))
    }

    fn read(&mut self, p: &mut Playing, chunk: Chunk, frames: usize) -> Result<Heard, FinderError> {
        if !chunk.overloads.is_empty() {
            return Ok(Heard::Overloaded(chunk.overloads));
        }
        if let Some(met) = chunk.excess {
            return self.read_cut(p, chunk, met);
        }
        let (watched, band) = (self.cfg.n_watched(), self.band);
        let seconds = chunk.seconds;
        let now = self.player()?.estimate(chunk);
        let gauges = now.g_rd.rows();
        let limit = &self.limit;
        let worst_of = |power: &[f64]| worst_line(power, gauges, limit, watched, band);
        let protect = self.cfg.protections.measured_limit;
        let lines = (band.1 - band.0) * watched;
        // Every look is over the latest frames in a few lengths as well as over all.
        let looks = self.looks(frames, p.stages.len());
        let looks = lines as f64 * looks * (1.0 + looks.log2());
        let false_cut = protect.map_or(0.01, |m| m.false_cut);
        let early_db = protect.map_or(0.0, |m| m.early_db);
        // How far a reading is over what scatter makes of a line at its limit, dB.
        let past = |over_db: f64, n: usize| {
            over_db + early_db - 10.0 * scatter_ratio(n, false_cut / looks).log10()
        };
        // What a stretch of the burst puts on each line over its limit.
        let dose_chance = 0.01 / lines as f64;
        let ratio = |power: &[f64], k: usize| {
            let (line, gauge) = (band.0 + k / watched, k % watched);
            power[line * gauges + gauge] / limit[line * watched + gauge]
        };
        let stage_db = p.db();
        let note = |p: &mut Playing, at: WorstLine, n: usize| {
            let over = past(at.over_db, n);
            if p.highest.is_none_or(|(_, was)| over > was) {
                let reading = WorstMeasured {
                    at,
                    frames: n,
                    stage_db,
                };
                p.highest = Some((reading, over));
            }
            protect.is_some() && over > 0.0
        };
        if p.settling {
            // The level is moving, or the article has not settled at it. Nothing here is
            // averaged into the model; an excess still cuts.
            let w = worst_of(&now.auto);
            if note(p, w, now.frames) {
                p.worst.get_or_insert(WorstMeasured {
                    at: w,
                    frames: now.frames,
                    stage_db,
                });
                let frames = Some((now.frames, dose_chance));
                p.dose.add(lines, |k| ratio(&now.auto, k), seconds, frames);
                return Ok(Heard::Cut(w, CutOn::RunningSpectrum));
            }
            p.settle_s += seconds;
            p.settled += 1;
            let finding = self.survey_set && self.player()?.finding_lag();
            if finding || p.settled < self.player()?.settle_chunks() {
                return Ok(Heard::Going);
            }
            p.settling = false;
            p.settled = 0;
            // The next frame starts at level: this chunk's end is not joined to it.
            self.player()?.level_changes();
            return Ok(Heard::Going);
        }
        p.parts.push(now.clone());
        p.part_s.push(seconds + std::mem::take(&mut p.settle_s));
        let acc = merge(p.acc.take(), now);
        let raw = worst_of(&acc.auto);
        let n = acc.frames;
        let enough = n >= entry_frames(&self.cfg);
        let mut heard = Heard::Going;
        let mut expected = None;
        // The whole of the level, then its latest one, two, four and so on frame lengths:
        // the one furthest past its margin cuts.
        let mut cut_parts = p.parts.len();
        let mut most = past(raw.over_db, n);
        if note(p, raw, n) {
            heard = Heard::Cut(raw, CutOn::RunningSpectrum);
        }
        let mut latest = 1;
        while latest < p.parts.len() {
            let (power, n) = p.latest(latest);
            let w = worst_of(&power);
            let over = past(w.over_db, n);
            if note(p, w, n) && over > most {
                heard = Heard::Cut(w, CutOn::RunningSpectrum);
                (most, cut_parts) = (over, latest);
            }
            latest *= 2;
        }
        if matches!(heard, Heard::Going) && enough && (protect.is_some() || n >= frames) {
            let m = Measured::new(acc.clone(), band).map_err(numbers)?;
            let w = worst_of(&referred(&m, &p.target()));
            expected = Some(w);
            if let Some(set) = protect {
                // The latest frames alone, once there are twice as many as they need.
                let mut newest = w;
                if n >= 2 * entry_frames(&self.cfg) {
                    let (mut from, mut have) = (p.parts.len(), 0);
                    while have < entry_frames(&self.cfg) {
                        from -= 1;
                        have += p.parts[from].frames;
                    }
                    let tail = p.parts[from..].iter().cloned();
                    let tail = tail.fold(None, |a, e| Some(merge(a, e)));
                    let tail = Measured::new(tail.expect("a part"), band).map_err(numbers)?;
                    newest = worst_of(&referred(&tail, &p.target()));
                    if newest.over_db > set.cut_db {
                        cut_parts = p.parts.len() - from;
                    }
                }
                if w.over_db.max(newest.over_db) > set.cut_db {
                    let on = if newest.over_db > w.over_db {
                        newest
                    } else {
                        w
                    };
                    heard = Heard::Cut(on, CutOn::ExpectedDrive);
                } else if !p.last() && p.held.is_none() && p.repeats == 0 {
                    let next_db = p.stages[p.stage + 1];
                    let up = next_db - p.db();
                    if w.over_db + up > set.hold_db {
                        p.held = Some(WorstLine {
                            over_db: w.over_db + up,
                            ..w
                        });
                    } else if self.cfg.protections.widened_dips.is_some() && self.pending.is_some()
                    {
                        let next = at_level(&p.drive, next_db);
                        let shift = set.move_shift;
                        let w = moved_worst(&m, &next, limit, watched, band, shift);
                        if w.over_db > set.move_db {
                            p.held = Some(w);
                        }
                    }
                }
            }
        }
        let quick = protect.and_then(|m| m.quick_db);
        if let (Heard::Going, Some(quick_db)) = (&heard, quick) {
            // The fewest latest frames that measure every direction, with one part to spare.
            let least = 2 * self.cfg.drives.len() + 2;
            let (mut from, mut have) = (p.parts.len(), 0);
            while have < least && from > 0 {
                from -= 1;
                have += p.parts[from].frames;
            }
            if have >= least {
                let tail = p.parts[from..].iter().cloned();
                let tail = tail.fold(None, |a, e| Some(merge(a, e)));
                let tail = Measured::new(tail.expect("a part"), band).map_err(numbers)?;
                let w = worst_of(&referred(&tail, &p.target()));
                if w.over_db > quick_db {
                    cut_parts = p.parts.len() - from;
                    expected.get_or_insert(w);
                    heard = Heard::Cut(w, CutOn::ExpectedDrive);
                }
            }
        }
        let cut = matches!(heard, Heard::Cut(..));
        let leaves = p.last() || p.held.is_some();
        let done = !cut && if leaves { n >= frames } else { enough };
        if cut || done {
            // The reading a level ends with: the most frames it had.
            if p.worst.is_none_or(|w| raw.over_db > w.at.over_db) {
                p.worst = Some(WorstMeasured {
                    at: raw,
                    frames: n,
                    stage_db,
                });
            }
            if let Some(w) = expected {
                if p.worst_expected.is_none_or(|e| w.over_db > e.over_db) {
                    p.worst_expected = Some(w);
                }
            }
            // The dose of the level: of the frames that cut it, and of those before.
            let before = p.parts.len() - cut_parts;
            let (after, n) = p.latest(cut_parts);
            let took: f64 = p.part_s[before..].iter().sum();
            p.dose
                .add(lines, |k| ratio(&after, k), took, Some((n, dose_chance)));
            if before > 0 {
                let last = p.parts.split_off(before);
                let (power, n) = p.latest(before);
                // The frames that cut are where a change shows: they stay to be compared.
                p.parts.extend(last);
                let took: f64 = p.part_s[..before].iter().sum();
                p.dose
                    .add(lines, |k| ratio(&power, k), took, Some((n, dose_chance)));
            }
        }
        p.acc = Some(acc);
        if done && !leaves {
            p.stage += 1;
            p.entry_s = p.time_s;
            p.earlier += n;
            p.entry = p.acc.take();
            p.parts.clear();
            p.part_s.clear();
            p.settling = true;
            let target = p.target();
            let player = self.player()?;
            p.factor = player.factor(&target).map_err(numbers)?;
            player.level_changes();
            return Ok(Heard::Going);
        }
        Ok(if done { Heard::Complete } else { heard })
    }

    // ---- the surveys --------------------------------------------------------------------

    /// The survey's drive: flat over the band and independent on every output.
    fn survey_drive(&self) -> HermitianStack {
        let bandwidth = (self.band.1 - self.band.0) as f64 * self.df_hz;
        let mut g = HermitianStack::zeros(self.lc.nbins(), self.cfg.drives.len());
        for line in self.band.0..self.band.1 {
            for (k, v) in self.survey_vrms.iter().enumerate() {
                g.set(line, k, k, C64::new(v * v / bandwidth, 0.0));
            }
        }
        g
    }

    /// The overall response over the band against the highest reference, dB.
    fn overall_db(&self, auto: &[f64], gauges: usize) -> f64 {
        let rms = level::rms(auto, gauges, self.band, self.df_hz);
        let share = rms.iter().zip(&self.reference_ms).map(|(r, m)| r * r / m);
        10.0 * (share.sum::<f64>() / self.reference_ms.len() as f64).log10()
    }

    /// Scale the survey's drive; false when every drive is already at its limit.
    fn turn_survey(&mut self, db: f64) -> bool {
        let gain = 10f64.powf(db / 20.0);
        let mut moved = false;
        for (v, d) in self.survey_vrms.iter_mut().zip(&self.cfg.drives) {
            let to = (*v * gain).min(survey_most(d));
            moved |= (to / *v - 1.0).abs() > 1e-9;
            *v = to;
        }
        moved
    }

    /// `Some(1)` and `Some(2)` are the opening surveys, `None` the closing one.
    fn survey_step(&mut self, opening: Option<u8>, unix: f64) -> Result<(), FinderError> {
        let first = opening == Some(1);
        let s = self.cfg.survey;
        if self.playing.is_none() {
            if first && self.survey_steps == 0 {
                self.player()?.find_lag();
            }
            let drive = self.survey_drive();
            let mut stages = Vec::new();
            // One taken at its own level just before says that this one may go there.
            let there = self.closings.last().is_some_and(|(s, _)| s.stage_db == 0.0);
            let limited = self.cfg.protections.measured_limit.is_some();
            if opening.is_none() && limited && !there {
                stages.extend(s.entry_db);
            }
            stages.push(0.0);
            self.begin(drive, stages, unix)?;
        }
        if first && !self.survey_set {
            return self.survey_level_step();
        }
        let Some(heard) = self.listen(s.frames)? else {
            return Ok(());
        };
        let p = self.playing.as_ref().expect("playing");
        // A line of the first survey too near its limit: turn it down, start again.
        let near = match (&heard, first) {
            (Heard::Cut(..), true) => Some(-SURVEY_BACK_OFF_DB),
            (Heard::Complete, true) => p
                .worst_expected
                .map(|w| p.db() - (w.over_db + s.line_margin_db))
                .filter(|db| *db < 0.0),
            _ => None,
        };
        if let Some(db) = near {
            self.survey_steps += 1;
            if self.survey_steps <= s.max_steps + 4 {
                self.halt();
                self.set_aside();
                self.turn_survey(db - 0.5);
                self.note(format!(
                    "The survey came within {:.0} dB of a response limit on a line and was turned \
                     down by {:.1} dB.",
                    s.line_margin_db,
                    0.5 - db
                ));
                return self.stop_drives();
            }
        }
        match heard {
            Heard::Going => return Ok(()),
            Heard::Cut(at, _) => {
                self.decide(Hold::SurveyOverLimit(at));
                let mut p = self.playing.take().expect("playing");
                if !self.end_play(&mut p)? {
                    return Ok(());
                }
                self.playing = Some(p);
                self.set_aside();
                self.rest = MOST_REST;
                return Ok(());
            }
            Heard::Overloaded(channels) => {
                self.decide(Hold::Overloaded(channels.clone()));
                self.halt();
                self.set_aside();
                self.stop_drives()?;
                self.hold(Hold::Overloaded(channels));
                return Ok(());
            }
            // A survey is not lowered: the run ends in place of it.
            Heard::Complete | Heard::Lowered => {}
        }
        self.halt();
        let mut p = self.playing.take().expect("playing");
        self.cut = None;
        self.stop_drives()?;
        if opening.is_none() {
            if let Some(e) = p.acc.take() {
                let fell = self.fall_out(&e);
                self.take_fallen(&mut p, &fell);
                p.acc = Some(e);
            }
        }
        if first {
            p.time_s += self.survey_time.0;
            p.ceiling_s += self.survey_time.1;
        }
        let record = SurveyRecord::of(&p);
        if let Some(at) = p.held {
            self.note(format!(
                "A survey after the climb was taken {:.0} dB under the opening one's level: at the \
                 next level up gauge {} would have read {:.1} dB over its limit at {:.1} Hz.",
                -record.stage_db,
                self.cfg.gauges()[at.gauge],
                at.over_db,
                at.line as f64 * self.df_hz
            ));
        }
        let acc = p.acc.take().expect("a complete play has averages");
        let measured = Measured::new(acc, self.band).map_err(numbers)?;
        if opening.is_some() {
            self.limit_gauges_answer(&measured.est.auto, measured.gauges())?;
        }
        if first {
            let mut coherence = measured.median_coherence();
            coherence.sort_by(f64::total_cmp);
            let middle = coherence[coherence.len() / 2];
            if middle.is_nan() || middle < LEAST_COHERENCE {
                return Err(FinderError::Refused(Refusal::PoorCoherence {
                    median: middle,
                }));
            }
            let (hand, directions) = InHand::with(
                None,
                &measured,
                self.cfg.burst.direction_floor,
                0.0,
                self.df_hz,
            )
            .map_err(numbers)?;
            self.levels.push(LevelRecord {
                asked_db: None,
                started_unix: p.started_unix,
                time_s: p.time_s,
                measured,
                found: Vec::new(),
                read: Vec::new(),
                response: hand.clone(),
                directions,
                fit: None,
                applied_s: 0.0,
                law: None,
                shaping: None,
                seed: p.seed,
            });
            self.hand = Some(hand);
            self.opening.push(record);
            self.state = FinderState::OpeningSurvey(2);
            return Ok(());
        }
        let fit = self.fit_delay(&measured);
        let mut closing = None;
        match opening {
            Some(_) => self.second_survey = Some(measured.clone()),
            None => closing = Some(measured.clone()),
        }
        let floor = self.cfg.burst.direction_floor;
        let late = fit.map_or(0.0, |f| f.fitted_s);
        let (again, _) = InHand::with(None, &measured, floor, late, self.df_hz).map_err(numbers)?;
        let mut stored = self.levels[0].response.clone();
        if opening.is_some() {
            stored.resonances = level::peaks(&stored, self.band, self.df_hz);
            let c = self.against(&stored, &again, Gates::default())?;
            let reading = c
                .reading
                .ok_or_else(|| numbers("the surveys gave no reading"))?;
            self.gates = gates_from_repeat(&reading);
            self.resonances = level::refined(&stored.resonances, &reading);
            let hand = self.hand.as_mut().expect("the first survey");
            hand.resonances = self.resonances.clone();
            self.levels[0].response.resonances = self.resonances.clone();
            self.levels[0].found = self.resonances.iter().map(|r| r.mode).collect();
            let survey = &self.levels[0].response;
            // The second survey's frames say how far the first one's carry: they are as many,
            // at the same drive.
            self.levels[0].read = self.own_reading(survey, &self.levels[0].found, &p.parts, late);
            // A closing survey is held against these, each as finely as it was read.
            let survey = &mut self.levels[0];
            for r in &mut survey.response.resonances {
                r.error_hz = (survey.read.iter())
                    .find(|x| x.mode == r.mode)
                    .map(|x| x.error_hz);
            }
            self.note_narrow();
            self.opening.push(record);
            // What the averaging of two short surveys alone reads is no change.
            let worst = reading.worst_third_octave.value;
            let noise = c.worst_band_noise.unwrap_or(0.0);
            let whole = worst > self.gates.changed_above && worst > NOISE_MARGIN * noise;
            // One gauge of many hardly moves the worst band of them all.
            let one = matches!(c.extent, Extent::OneGauge { .. });
            let changed = whole || one;
            self.repeat_noise = noise;
            self.repeat = Some(reading);
            if changed {
                self.hold(Hold::NotRepeatable);
            } else {
                self.next_part();
            }
        } else {
            let c = self.against_uncounted(&stored, &again)?;
            if let Some(again) = &mut self.again {
                (again.survey.entry_s, again.survey.stage_db) = (record.entry_s, record.stage_db);
                self.end_again(Ok(c));
                return Ok(());
            }
            self.closings.push((record, c));
            let wait = self.wait_for_article();
            if wait == Wait::Again {
                if self.closings.len() == 1 {
                    self.note(
                        "The closing survey does not match the opening one yet. It is taken \
                         again, since the article may still be coming back from the climb.",
                    );
                    self.first_closing = Some(again);
                }
                return Ok(());
            }
            let last = self.closings.last().map(|(_, c)| c.verdict);
            let coming_back = match wait {
                // It is not said of a survey that was not judged.
                _ if last == Some(CheckVerdict::NotJudgedBurst) => false,
                Wait::OutOfExposure => true,
                Wait::OutOfTime => self.came_nearer(&again)?,
                _ => false,
            };
            self.closing_survey = closing;
            let taken = std::mem::take(&mut self.closings);
            let set_aside = std::mem::take(&mut self.aside);
            for g in &set_aside {
                self.note(format!(
                    "Gauge {} is not counted in the closing survey: it read {:.0} dB under what the \
                     opening one predicts, and the others did not.",
                    g.channel, g.under_db
                ));
            }
            let c = Closing {
                coming_back,
                taken,
                set_aside,
            };
            match c.last().1.verdict {
                _ if c.coming_back => self.note(format!(
                    "The article was not back within the time allowed: no closing survey up to \
                     {:.0} s after the climb matched the opening one. That does not say whether \
                     it will come back.",
                    c.after_s()
                )),
                CheckVerdict::Current if c.taken.len() > 1 => self.note(format!(
                    "The article came back from the climb: the closing survey taken {:.0} s after \
                     it matched the opening one.",
                    c.after_s()
                )),
                CheckVerdict::Current => {}
                CheckVerdict::NotJudgedBurst
                | CheckVerdict::NotJudgedSetup
                | CheckVerdict::ComparedOnly => self.note(
                    "The closing survey could not be judged against the opening one: see its \
                     reading.",
                ),
                _ => self.note(format!(
                    "The article is different at the end of the run. The closing surveys ran for \
                     {:.0} s and did not see it coming back; a low-level survey later will show \
                     whether it recovers.",
                    c.driven_s()
                )),
            }
            let last = c.last().1.reading.as_ref();
            if let Some(bands) = last.and_then(Reading::bands_words) {
                self.note(format!("In the last closing survey, {bands}."));
            }
            self.closing = Some(c);
            let ending = self.ending.clone().unwrap_or(Ending::Completed);
            self.state = FinderState::Done(ending);
        }
        Ok(())
    }

    /// One chunk of the search for the survey's level.
    fn survey_level_step(&mut self) -> Result<(), FinderError> {
        let s = self.cfg.survey;
        let target = self.cfg.ceiling_db() - s.below_ceiling_db;
        let mut p = self.playing.take().expect("playing");
        let chunk = match self.player()?.play(&p.factor, p.level_db()) {
            Ok(chunk) => chunk,
            Err(trip) => {
                self.tripped(p, trip);
                return Ok(());
            }
        };
        if self.stopping() {
            self.only_count(p, chunk);
            return Ok(());
        }
        self.count(&mut p, chunk.seconds, &chunk.mean_square);
        if !chunk.overloads.is_empty() {
            let channels = chunk.overloads;
            self.playing = Some(p);
            self.decide(Hold::Overloaded(channels.clone()));
            self.halt();
            self.set_aside();
            self.stop_drives()?;
            self.hold(Hold::Overloaded(channels));
            return Ok(());
        }
        let e = self.player()?.estimate(chunk);
        self.player()?.level_changes();
        // A frame shorter than the delay still shows the drive before the step.
        p.settled += 1;
        let settled = p.settled >= self.player()?.settle_chunks();
        let gauges = e.g_rd.rows();
        let level = self.overall_db(&e.auto, gauges);
        self.survey_steps += usize::from(settled);
        // Every gauge with a limit, line by line, on every step. Few frames scatter, so a
        // reading counts as over only past what scatter makes of a line at its limit.
        let watched = self.cfg.n_watched();
        let at = worst_line(&e.auto, gauges, &self.limit, watched, self.band);
        let looks = ((self.band.1 - self.band.0) * watched * s.max_steps) as f64;
        let scatter = 10.0 * scatter_ratio(e.frames, SURVEY_FALSE_STOP / looks).log10();
        if at.over_db > scatter {
            return Err(self.over_limit(&at, &e.auto, gauges, level));
        }
        if !settled {
            self.playing = Some(p);
            return Ok(());
        }
        p.settled = 0;
        self.controls_answer(&e.auto, gauges, false)?;
        let short = target - level;
        let room = scatter - s.line_margin_db - at.over_db;
        let up = short.min(s.most_step_db).min(room);
        let near = short > s.tolerance_db && up < s.tolerance_db;
        if near && short > s.most_short_db {
            return Err(self.over_limit(&at, &e.auto, gauges, level));
        }
        if short.abs() <= s.tolerance_db || near {
            self.controls_answer(&e.auto, gauges, true)?;
            if near {
                self.note(format!(
                    "The survey stays {short:.1} dB under its level: gauge {} is near its limit at \
                     {:.1} Hz.",
                    self.cfg.gauges()[at.gauge],
                    at.line as f64 * self.df_hz
                ));
            }
            self.limit_gauges_answer(&e.auto, gauges)?;
            self.survey_set = true;
            // The delay again, now that the response is well over the noise.
            self.player()?.find_lag();
            p.settling = true;
            // Few frames do not tell a line near its limit from one well over it.
            if at.over_db > -s.line_margin_db && self.cfg.protections.measured_limit.is_some() {
                p.stages = [&s.entry_db[..], &[0.0]].concat();
                let lower = p.target();
                p.factor = self.player()?.factor(&lower).map_err(numbers)?;
            }
            self.playing = Some(p);
            return Ok(());
        }
        let up = up.max(-20.0);
        let over = self.survey_rise_db + up > s.most_rise_db;
        let moved = up.is_finite() && !over && self.turn_survey(up);
        if !moved || self.survey_steps >= s.max_steps {
            self.controls_answer(&e.auto, gauges, true)?;
            return Err(FinderError::Refused(Refusal::SurveyTooLow {
                level_db: level,
                target_db: target,
                tolerance_db: s.tolerance_db,
                steps: self.survey_steps,
                rise_db: self.survey_rise_db,
            }));
        }
        self.survey_rise_db += up;
        let drive = self.survey_drive();
        p.factor = self.player()?.factor(&drive).map_err(numbers)?;
        p.drive = drive;
        self.playing = Some(p);
        Ok(())
    }

    /// Each control's power over the band against its reference, dB.
    fn control_shares(&self, auto: &[f64], gauges: usize) -> Vec<f64> {
        let rms = level::rms(auto, gauges, self.band, self.df_hz);
        let share = rms.iter().zip(&self.reference_ms);
        share.map(|(r, m)| 10.0 * (r * r / m).log10()).collect()
    }

    /// Why the search stops for a gauge at its limit, with the controls at `level` overall: a
    /// control is suspected when they are under the survey's level or it is far under the others.
    fn over_limit(&self, at: &WorstLine, auto: &[f64], gauges: usize, level: f64) -> FinderError {
        let target = self.cfg.ceiling_db() - self.cfg.survey.below_ceiling_db;
        let shares = self.control_shares(auto, gauges);
        let low = (0..shares.len()).min_by(|a, b| shares[*a].total_cmp(&shares[*b]));
        let low = low.expect("a control");
        let names = self.cfg.gauges();
        if level >= target && shares[low] >= middle_of(&shares) - LOW_CONTROL_DB {
            return FinderError::Refused(Refusal::SurveyLineOver {
                channel: names[at.gauge],
                hz: at.line as f64 * self.df_hz,
                over_db: at.over_db,
                level_db: level,
                target_db: target,
                ceiling_db: self.cfg.ceiling_db(),
            });
        }
        FinderError::Refused(Refusal::ControlUnderLimit {
            control: names[low],
            share_db: shares[low],
            channel: names[at.gauge],
            hz: at.line as f64 * self.df_hz,
        })
    }

    /// Gauge `g`'s power over the band against its noise floor.
    fn over_noise(&self, auto: &[f64], gauges: usize, g: usize) -> f64 {
        let noise = self.noise.as_ref().expect("measured before any drive");
        let power =
            |of: &[f64]| -> f64 { (self.band.0..self.band.1).map(|l| of[l * gauges + g]).sum() };
        power(auto) / power(&noise.auto).max(f64::MIN_POSITIVE)
    }

    /// The places of the gauges with a response limit, controls among them.
    fn limited(&self) -> impl Iterator<Item = usize> + '_ {
        let limits = self.cfg.limits.iter().map(|l| l.channel_index);
        (0..self.cfg.n_watched()).filter(move |g| {
            let channel = self.cfg.gauges()[*g];
            limits.clone().any(|c| c == channel)
        })
    }

    /// Refused when a gauge with a response limit does not rise out of its noise floor at
    /// the survey's level, where the controls do: its limit could never cut a burst.
    fn limit_gauges_answer(&self, auto: &[f64], gauges: usize) -> Result<(), FinderError> {
        let over = |g: usize| self.over_noise(auto, gauges, g);
        let silent = |g: &usize| over(*g).is_nan() || over(*g) < SILENT_UNDER;
        match self.limited().find(silent) {
            Some(g) => Err(FinderError::Refused(Refusal::LimitGaugeSilent {
                channel: self.cfg.gauges()[g],
            })),
            None => Ok(()),
        }
    }

    /// The controls and the gauges with a response limit that fell under their prediction in a
    /// burst that measured `e` by more than the margin. A check on the gauge: its power over
    /// the band against what a response gives for the drive as played.
    ///
    /// - Against the response in hand, which is the step, and against the opening survey's,
    ///   which is everything since: a gauge that falls a little at every burst takes the
    ///   response in hand down with it.
    /// - It fell itself, and it departs from the others: when every gauge falls it is the
    ///   article. A gauge with a response limit is held for the step alone as well, whatever
    ///   the others did.
    /// - A gauge that has no other beside it is judged at its middle line as well. A fault in
    ///   the gauge takes every line down. A resonance that moves off a peak of the drive takes
    ///   the power down, which a few lines carry, and leaves most lines where they were.
    /// - One that reads its noise floor alone is held against the opening survey whatever the
    ///   margin, since a response measured on a dead gauge predicts nothing of it.
    fn gauges_fell(&self, e: &Estimate) -> Vec<GaugeFell> {
        let (Some(hand), Some(first), Some(noise)) = (&self.hand, self.levels.first(), &self.noise)
        else {
            return Vec::new();
        };
        let n = e.g_rd.rows();
        let sum = |of: &[f64], g: usize| -> f64 {
            (self.band.0..self.band.1).map(|l| of[l * n + g]).sum()
        };
        let floor = |g: usize| SILENT_UNDER * sum(&noise.auto, g);
        // How far each gauge is under a prediction, dB. One whose prediction is in its noise
        // says nothing.
        let said = |by: &InHand| guards::predict_limits(&by.response, &e.g_dd, self.band);
        let (at_hand, at_survey) = (said(hand), said(&first.response));
        let under = |said: &[f64]| -> Vec<Option<f64>> {
            let under = |g: usize| {
                let (found, said) = (sum(&e.auto, g), sum(said, g));
                let clear = said > floor(g) && said > 0.0;
                clear.then(|| -10.0 * (found / said).max(1e-20).log10())
            };
            (0..n).map(under).collect()
        };
        let (step, since) = (under(&at_hand), under(&at_survey));
        // The same at the middle one of the lines that its prediction has well out of the noise.
        let at_middle = |said: &[f64], g: usize| -> Option<f64> {
            let at = |l: usize| l * n + g;
            let mut lines: Vec<f64> = (self.band.0..self.band.1)
                .map(at)
                .filter(|i| said[*i] > 10.0 * noise.auto[*i])
                .map(|i| -10.0 * (e.auto[i] / said[i]).max(1e-20).log10())
                .collect();
            lines.sort_by(f64::total_cmp);
            lines.get(lines.len() / 2).copied()
        };
        let limited: Vec<usize> = self.limited().collect();
        let drop_db = self.cfg.gauge_drop_db;
        let fell = |g: usize| {
            let silent = sum(&e.auto, g) < floor(g);
            let limited = limited.contains(&g);
            // How far it fell by itself, against the lower middle of the others.
            let by_itself = |under: &[Option<f64>], said: &[f64]| -> Option<f64> {
                let mut others: Vec<f64> = (0..n)
                    .filter(|o| *o != g)
                    .filter_map(|o| under[o])
                    .collect();
                others.sort_by(f64::total_cmp);
                let own = under[g]?;
                match others.is_empty() {
                    true => Some(at_middle(said, g).map_or(own, |middle| own.min(middle))),
                    false => Some(own.min(own - others[(others.len() - 1) / 2])),
                }
            };
            let past = |db: Option<f64>| db.is_some_and(|db| db > drop_db);
            // Its prediction is twice its floor and more, so noise alone does not make this.
            let gone = |under: &[Option<f64>], said: &[f64]| {
                let clear = under[g].is_some_and(|db| db > SILENT_PAST_DB);
                silent && clear && by_itself(under, said).is_some_and(|db| db > SILENT_PAST_DB)
            };
            let dead =
                limited && silent && since[g].is_some() && sum(&at_survey, g) > 2.0 * floor(g);
            let at_step = (limited && past(step[g]))
                || past(by_itself(&step, &at_hand))
                || gone(&step, &at_hand);
            let in_all = past(by_itself(&since, &at_survey)) || gone(&since, &at_survey) || dead;
            (at_step || in_all).then(|| GaugeFell {
                channel: self.cfg.gauges()[g],
                limited,
                under_db: [step[g], since[g]]
                    .into_iter()
                    .flatten()
                    .fold(0.0, f64::max),
                silent,
                since_survey: !at_step,
            })
        };
        (0..self.cfg.n_watched()).filter_map(fell).collect()
    }

    /// Refused when a control does not rise out of its noise floor while the drives rise,
    /// or reads far under the others. `at_end` is the last look, when the drives go no
    /// higher.
    fn controls_answer(
        &self,
        auto: &[f64],
        gauges: usize,
        at_end: bool,
    ) -> Result<(), FinderError> {
        let names = self.cfg.gauges();
        let over = |g: usize| self.over_noise(auto, gauges, g);
        // Another gauge well out of its noise shows that the drives do drive the article.
        let answered = (0..self.cfg.n_watched()).any(|g| over(g) > 100.0);
        let mut controls = 0..self.cfg.controls.len();
        if at_end || (answered && self.survey_rise_db >= 2.0 * self.cfg.survey.most_step_db) {
            let silent = |g: &usize| over(*g).is_nan() || over(*g) < SILENT_UNDER;
            if let Some(g) = controls.clone().find(silent) {
                return Err(FinderError::Refused(Refusal::ControlSilent {
                    control: names[g],
                    rise_db: self.survey_rise_db,
                }));
            }
        }
        let shares = self.control_shares(auto, gauges);
        let middle = middle_of(&shares);
        let low = controls.find(|g| shares[*g] < middle - LOW_CONTROL_DB);
        match low.filter(|_| at_end) {
            Some(g) => Err(FinderError::Refused(Refusal::ControlLow {
                control: names[g],
                under_db: middle - shares[g],
            })),
            None => Ok(()),
        }
    }

    /// The delay of a measurement against the first survey's response, as the article
    /// model's rules fit it.
    fn fit_delay(&self, m: &Measured) -> Option<DelayFit> {
        let first = &self.levels.first()?.response;
        let (_, gauges, d) = first.response.dims();
        let (mut predicted, mut found, mut freqs) = (Vec::new(), Vec::new(), Vec::new());
        for line in self.band.0..self.band.1 {
            freqs.push(line as f64 * self.df_hz);
            for g in 0..gauges {
                for j in 0..d {
                    let of = |k: usize| first.response.get(line, g, k) * m.est.g_dd.get(line, k, j);
                    predicted.push((0..d).map(of).sum::<C64>());
                    found.push(m.est.g_rd.get(line, g, j));
                }
            }
        }
        delay::fit(&freqs, self.df_hz, &predicted, &found, gauges * d)
    }

    /// Say so when the lines are too far apart for the sharpest resonance. The frame then
    /// ends before the resonance has rung down, the model reads its peak too low, and a
    /// burst shaped on it comes out higher than predicted.
    fn note_narrow(&mut self) {
        let lines = |r: &Resonance| width_lines(r.f_hz, r.damping_ratio, self.df_hz);
        let sharpest = self
            .resonances
            .iter()
            .min_by(|a, b| lines(a).total_cmp(&lines(b)));
        let Some(r) = sharpest.filter(|r| lines(r) < LEAST_WIDTH_LINES) else {
            return;
        };
        let mut frame = 2 * self.lc.nfft;
        while lines(r) * ((frame / self.lc.nfft) as f64) < LEAST_WIDTH_LINES {
            frame *= 2;
        }
        self.note(format!(
            "The resonance at {:.1} Hz is {:.1} lines wide at half power. Under {LEAST_WIDTH_LINES} \
             lines its peak reads too low, the climb may be held or cut under its ceiling, and \
             whether it moves with level may not be judged. A frame of {frame} samples or more \
             measures it.",
            r.f_hz,
            lines(r)
        ));
    }

    fn against(&self, old: &InHand, new: &InHand, gates: Gates) -> Result<Check, FinderError> {
        let mut c =
            compare(&self.rows, self.band, self.df_hz, old, new, gates, None).map_err(numbers)?;
        c.name_bands(&self.cfg.gauges());
        Ok(c)
    }

    /// The resonances `found` in a level as it reads them itself, without any that reads out
    /// of the band. `parts` are the level's frame lengths, and `applied_s` the delay that was
    /// taken out of it. A level that cannot be read has none: a reading only tells what was
    /// measured, and never ends a run.
    fn own_reading(
        &self,
        level: &InHand,
        found: &[u32],
        parts: &[Estimate],
        applied_s: f64,
    ) -> Vec<ResonanceReading> {
        let survey = &self.levels[0].response;
        let held = self.hand.as_ref();
        let floor = self.cfg.burst.direction_floor;
        let df_hz = self.df_hz;
        let again = |m: &Measured| InHand::with(held, m, floor, applied_s, df_hz).map(|(h, _)| h);
        let grid = (&self.rows[..], self.band, df_hz);
        let mut read = level::read(grid, survey, level, parts, again).unwrap_or_default();
        let (first, last) = (self.band.0 as f64, (self.band.1 - 1) as f64);
        read.retain(|r| found.contains(&r.mode) && (first..=last).contains(&(r.f_hz / self.df_hz)));
        read
    }

    /// A survey after the climb against another, on the run's gates, without the gauges set
    /// aside. When the others match, the article is not said to: a part of it was not
    /// looked at.
    fn against_uncounted(&self, old: &InHand, new: &InHand) -> Result<Check, FinderError> {
        if self.aside.is_empty() {
            return self.against(old, new, self.gates);
        }
        let gauges = self.cfg.gauges();
        let but = |of: GaugeCondition| -> Result<Check, FinderError> {
            let aside = |c: &u32| self.aside.iter().any(|g| g.channel == *c);
            let conditions: Vec<_> = gauges
                .iter()
                .map(|c| if aside(c) { of } else { GaugeCondition::Ok })
                .collect();
            let (rows, gates) = (&self.rows, self.gates);
            compare(
                rows,
                self.band,
                self.df_hz,
                old,
                new,
                gates,
                Some(&conditions),
            )
            .map_err(numbers)
        };
        let mut c = but(GaugeCondition::LeftOut)?;
        if c.verdict == CheckVerdict::Current {
            c = but(GaugeCondition::Missing)?;
        }
        c.name_bands(&gauges);
        if let Some(r) = &mut c.reading {
            let not_judged = r.gauges_not_judged.get_or_insert_default();
            not_judged.extend(self.aside.iter().map(|g| g.channel));
            not_judged.sort_unstable();
            not_judged.dedup();
        }
        Ok(c)
    }

    /// Set aside each gauge that fell out from under the others in a survey after the
    /// climb. One that did stays out of the surveys that follow.
    fn fall_out(&mut self, e: &Estimate) -> Vec<GaugeFell> {
        let n = e.g_rd.rows();
        let Some(noise) = self.noise.as_ref().filter(|_| n > 1) else {
            return Vec::new();
        };
        let sum = |of: &[f64], g: usize| -> f64 {
            (self.band.0..self.band.1).map(|l| of[l * n + g]).sum()
        };
        let first = &self.levels[0].response.response;
        let said = guards::predict_limits(first, &e.g_dd, self.band);
        let under: Vec<f64> = (0..n)
            .map(|g| -10.0 * (sum(&e.auto, g) / sum(&said, g)).max(1e-20).log10())
            .collect();
        let fell = |g: usize| {
            let mut others = under.clone();
            others.remove(g);
            others.sort_by(f64::total_cmp);
            let others_db = others[(others.len() - 1) / 2];
            let floor = SILENT_UNDER * sum(&noise.auto, g);
            let silent = sum(&e.auto, g) < floor && sum(&said, g) > 2.0 * floor;
            // It fell itself, and is not only under others that rose.
            let past = under[g].min(under[g] - others_db);
            let out = past > self.cfg.gauge_drop_db || (silent && past > SILENT_PAST_DB);
            out.then_some(GaugeAside {
                channel: self.cfg.gauges()[g],
                under_db: under[g],
                others_db,
                silent,
            })
        };
        let new: Vec<GaugeAside> = (0..n).filter_map(fell).collect();
        let fell = new.iter().map(|g| GaugeFell {
            channel: g.channel,
            limited: false,
            under_db: g.under_db,
            silent: g.silent,
            since_survey: true,
        });
        let fell = fell.collect();
        self.aside
            .retain(|was| new.iter().all(|g| g.channel != was.channel));
        self.aside.extend(new);
        self.aside.sort_by_key(|g| g.channel);
        fell
    }

    // ---- the climb ----------------------------------------------------------------------

    /// Whether to take the closing survey again. How fast an article comes back is not
    /// known, and one that softened far reads the same for a while before it moves, so one
    /// that does not match is given all the time allowed. So is one that was not judged for
    /// bands set aside, when the bands that are left do not match: it is taken again, and it
    /// stays not judged if it is the last.
    fn wait_for_article(&self) -> Wait {
        let away = |(_, c): &(SurveyRecord, Check)| {
            let aside = |r: &Reading| r.bands_not_judged.is_some();
            matches!(c.verdict, CheckVerdict::Drifted | CheckVerdict::Changed)
                || (c.verdict == CheckVerdict::NotJudgedBurst
                    && c.reading.as_ref().is_some_and(aside)
                    && c.shows_a_change())
        };
        if !self.closings.last().is_some_and(away) {
            return Wait::Over;
        }
        let longest = self.closings.iter().map(|(s, _)| s.time_s - s.entry_s);
        let longest = longest.fold(0.0, f64::max);
        let entry: f64 = self.closings.iter().map(|(s, _)| s.entry_s).sum();
        if self.closings.len() >= self.cfg.survey.most_closings(longest, entry) {
            Wait::OutOfTime
        } else if self.exposure_s + self.closing_s() > self.budget_s() {
            Wait::OutOfExposure
        } else {
            Wait::Again
        }
    }

    /// Whether the article moved toward what it was from the first closing survey to the
    /// last: the two differ by more than the gates and the last reads less. An article that
    /// was changed for good reads the same in both.
    fn came_nearer(&self, last: &InHand) -> Result<bool, FinderError> {
        let Some(first) = &self.first_closing else {
            return Ok(false);
        };
        let moved = self.against_uncounted(first, last)?.verdict;
        let read = |at: Option<&(SurveyRecord, Check)>| {
            let r = at.and_then(|(_, c)| c.reading.as_ref());
            r.map_or(0.0, |r| r.worst_third_octave.value)
        };
        let nearer = read(self.closings.last()) < read(self.closings.first());
        Ok(nearer && matches!(moved, CheckVerdict::Drifted | CheckVerdict::Changed))
    }

    /// Seconds at the ceiling the closing survey is expected to take.
    fn closing_s(&self) -> f64 {
        let frame_s = self.lc.nfft as f64 / self.lc.fs_hz;
        let measured = self.opening.iter().map(|s| s.ceiling_s).fold(0.0, f64::max);
        let survey_s = frames_s(self.cfg.survey.frames, frame_s) + 2.0 * frame_s;
        let planned = survey_s * 10f64.powf(-self.cfg.survey.below_ceiling_db / 10.0);
        measured.max(planned) * (1.0 + survey_entry_s(&self.cfg, frame_s).1 / survey_s)
    }

    fn climb_step(&mut self, unix: f64) -> Result<(), FinderError> {
        if self.playing.is_none() {
            return self.start_burst(unix);
        }
        let repeats = self.playing.as_ref().map_or(0, |p| p.repeats);
        let frames = match self.cfg.trial.repeat {
            Some(r) if repeats > 0 => r.frames,
            _ => self.cfg.burst.frames,
        };
        let heard = match self.lowered() {
            true => Some(Heard::Lowered),
            false => self.listen(frames)?,
        };
        let Some(heard) = heard else {
            return Ok(());
        };
        if matches!(heard, Heard::Going) {
            return Ok(());
        }
        if matches!(heard, Heard::Overloaded(_)) {
            self.halt();
        }
        let mut p = self.playing.take().expect("playing");
        if let Heard::Overloaded(channels) = &heard {
            self.decide(Hold::Overloaded(channels.clone()));
            self.stop_drives()?;
        } else if p.time_s == 0.0 {
            // Lowered before its first frame: the drives are at zero.
            self.stop_drives()?;
        } else if !self.end_play(&mut p)? {
            return Ok(());
        }
        if matches!(heard, Heard::Complete) {
            if self.repeats_left(&p) {
                return self.repeat_from_rest(p);
            }
            if let Some(first) = p.first.take() {
                (p.acc, p.parts, p.held) = (first.acc, first.parts, first.held);
            }
        }
        self.end_burst(p, heard)
    }

    fn repeats_left(&self, p: &Playing) -> bool {
        let at = self.pending.as_ref().map_or(0.0, |(r, _, _)| r.asked_db) + p.db();
        let repeat = self.cfg.trial.repeat;
        repeat.is_some_and(|r| p.repeats < r.signals && at >= r.from_db - 1e-9)
    }

    /// The burst once more through the levels it was at, with another signal.
    fn repeat_from_rest(&mut self, mut p: Playing) -> Result<(), FinderError> {
        let (acc, parts) = (p.acc.take(), std::mem::take(&mut p.parts));
        let held = p.held.take();
        p.first.get_or_insert(FirstSignal { acc, parts, held });
        p.stages = p.reached();
        p.stage = 0;
        p.repeats += 1;
        p.settling = true;
        p.settled = 0;
        p.settle_s = 0.0;
        p.earlier = 0;
        p.entry_s = p.time_s;
        p.part_s.clear();
        p.factor = self.player()?.factor(&p.target()).map_err(numbers)?;
        self.playing = Some(p);
        Ok(())
    }

    fn start_burst(&mut self, unix: f64) -> Result<(), FinderError> {
        let Some(&rung) = self.planned().first() else {
            if !self.rungs.is_empty() {
                self.note(
                    "The climb ended at the ceiling: a person lowered it, and the levels over it \
                     are not played.",
                );
                self.ending = Some(Ending::CeilingLowered);
            }
            self.next_part();
            return Ok(());
        };
        let frame_s = self.lc.nfft as f64 / self.lc.fs_hz;
        let next = burst_s(&self.cfg, frame_s).1 * 10f64.powf(rung.asked_db / 10.0);
        let would = self.exposure_s + next + KEPT_CLOSINGS * self.closing_s();
        let budget = self.budget_s();
        if self.bursts.len() >= self.cfg.most_bursts {
            self.note(format!(
                "The climb ended before its level of {:.1} dB: it has played {}, the most it may.",
                rung.asked_db,
                words::count(self.cfg.most_bursts, "burst")
            ));
            self.ending = Some(Ending::MostBursts {
                asked_db: rung.asked_db,
                bursts: self.bursts.len(),
            });
            self.next_part();
            return Ok(());
        }
        if would > budget {
            self.note(format!(
                "The climb ended before its level of {:.1} dB: with it and the closing survey the \
                 run would reach {} at the ceiling.",
                rung.asked_db,
                words::seconds(would)
            ));
            self.ending = Some(Ending::Budget {
                asked_db: rung.asked_db,
                would_s: would,
            });
            self.next_part();
            return Ok(());
        }
        let ready = match self.made_ready.take() {
            Some((r, ready)) if r == rung => ready,
            _ => self.ready(rung)?,
        };
        if !ready.refused.is_empty() {
            self.bursts.push(Burst {
                asked_db: rung.asked_db,
                kind: rung.kind,
                outcome: BurstOutcome::Refused(ready.refused.clone()),
                shaping: ready.shaping,
                drive: ready.drive,
                stages_db: Vec::new(),
                time_s: 0.0,
                ceiling_s: 0.0,
                worst: None,
                highest: None,
                worst_expected: None,
                dose: None,
                verdict: None,
                within: None,
                level: None,
                signals: 0,
            });
            self.note(format!("Not played: {}", refusal::words(&ready.refused)));
            self.ending = Some(Ending::Refused(ready.refused));
            self.next_part();
            return Ok(());
        }
        let mut stages = Vec::new();
        if self.cfg.protections.measured_limit.is_some() {
            stages.extend(&self.cfg.burst.entry_db);
        }
        stages.push(0.0);
        self.pending = Some((rung, ready.shaping, ready.law));
        self.predicted = Some(ready.predicted);
        self.begin(ready.drive, stages, unix)
    }

    /// The burst's drive at its level: the law's, then what the protections and the
    /// limits make of it, then what would refuse it.
    fn ready(&self, rung: Rung) -> Result<Ready, FinderError> {
        self.worked_out(rung, self.last.as_ref(), self.accepted)
    }

    /// The same after a burst with the drive `last`, at its level. Once a person has
    /// `accepted` an abrupt step a line grows by the step alone.
    fn worked_out(
        &self,
        rung: Rung,
        last: Option<&(HermitianStack, f64)>,
        accepted: bool,
    ) -> Result<Ready, FinderError> {
        let step = at_level(
            &self.cfg.shape_reference().spec.sdm,
            self.cfg.ceiling_db() + rung.asked_db,
        );
        let hand = self.hand.as_ref().expect("the opening survey");
        let (mut drive, law) = self.solve(hand, &step)?;
        let (lines, n) = (self.lc.nbins(), self.cfg.drives.len());
        guards::check_output(&mut drive, lines, n, self.band)
            .map_err(|(f, detail)| FinderError::Law(format!("{} ({detail})", f.words())))?;
        let controls = self.cfg.controls.len();
        let mut target = Vec::with_capacity(lines * controls);
        for line in 0..lines {
            target.extend((0..controls).map(|i| step.get(line, i, i).re));
        }
        let growth = if accepted {
            0.0
        } else {
            self.cfg.growth_cap_db
        };
        let shaping = shape(
            &mut drive,
            &ShapeInput {
                response: &hand.response,
                target: &target,
                controls,
                limit: &self.limit,
                watched: self.cfg.n_watched(),
                band: self.band,
                neighbor_bound: self.cfg.protections.neighbor_bound,
                widened_dips: self.cfg.protections.widened_dips,
                most: self.most.as_deref(),
                last: last.map(|(g, db)| (g, (rung.asked_db - db).max(0.0) + growth)),
            },
        );
        if self.typed.is_some() {
            // A drive may be predicted to give more than was asked of it, though never more
            // than the ceiling.
            let over = self.predicted_db(hand, &drive) - self.top_db;
            if over > 0.0 {
                drive = at_level(&drive, -over);
            }
        }
        let predicted = self.prediction(hand, &drive, &shaping, rung);
        let refused = predicted.refused.clone();
        Ok(Ready {
            predicted,
            drive,
            shaping,
            law,
            refused,
        })
    }

    fn solve(
        &self,
        hand: &InHand,
        step: &HermitianStack,
    ) -> Result<(HermitianStack, Option<Law>), FinderError> {
        let controls = self.cfg.controls.len();
        let frf = rows(&hand.response, 0..controls);
        let BurstLaw::PerLinePseudoInverse { rcond } = self.cfg.burst.law else {
            return self.solve_law(&frf, step);
        };
        let z = pool::pinv(&frf, Regularization::Truncated { rcond }, self.band);
        let z = z.map_err(numbers)?;
        let g = pool::congruence(&z, step, self.band).map_err(numbers)?;
        Ok((g, None))
    }

    fn solve_law(
        &self,
        frf: &hertzforge_sdm::MatrixStack,
        step: &HermitianStack,
    ) -> Result<(HermitianStack, Option<Law>), FinderError> {
        let law_error = |s: String| FinderError::Law(s);
        let factory = self.factory.as_ref().expect("checked when the run started");
        let (n_c, n_d) = (self.cfg.controls.len(), self.cfg.drives.len());
        let spec = &self.cfg.shape_reference().spec;
        let setup = MimoSetup {
            controls: n_c,
            drives: n_d,
            lines: self.lc.nbins(),
            df_hz: self.df_hz,
            band: self.band,
            reference: step.clone(),
            tolerances: spec.tolerances.clone(),
        };
        let budget = std::time::Duration::from_secs_f64(LAW_BUDGET_S);
        let mut law = factory
            .build(&setup, LawBudgets::same(budget))
            .map_err(|e| law_error(e.to_string()))?;
        if !law.shapes().contains(&MimoShape::of(n_c, n_d)) {
            return Err(law_error(format!(
                "the series' law does not support {} and {}; choose another law or the per-line \
                 pseudo-inverse for the bursts",
                words::count(n_c, "control"),
                words::count(n_d, "drive")
            )));
        }
        let needs = law.needs().to_vec();
        let of = |g: &HermitianStack| leading(g, n_c);
        let (newest, survey) = (
            self.levels.last().expect("the survey"),
            self.levels.first().expect("the survey"),
        );
        // The newest response, moved to the level of the step.
        let reached = self.overall_db(&newest.measured.est.auto, newest.measured.gauges());
        let up = {
            let asked: f64 = (0..n_c)
                .map(|i| {
                    let p = (self.band.0..self.band.1).map(|l| step.get(l, i, i).re);
                    p.sum::<f64>() * self.df_hz / self.reference_ms[i]
                })
                .sum();
            10.0 * (asked / n_c as f64).log10() - reached
        };
        let response = at_level(&of(&newest.measured.est.g_cc), up);
        let last_drive = at_level(&newest.measured.est.g_dd, up);
        let sysid_response = of(&survey.measured.est.g_cc);
        let noise = self.noise.as_ref().map(|e| of(&e.g_cc));
        let mut csd = rows(&newest.measured.est.g_rd, 0..n_c);
        let power = 10f64.powf(up / 10.0);
        csd.data_mut().iter_mut().for_each(|v| *v *= power);
        let mut coherence = vec![0.0; self.lc.nbins() * n_c];
        for line in self.band.0..self.band.1 {
            for i in 0..n_c {
                coherence[line * n_c + i] = newest.measured.coherence(line, i);
            }
        }
        let want = |n: MimoInput| needs.contains(&n);
        let inputs = MimoLoopInputs {
            reference: step,
            tolerances: &spec.tolerances,
            response: &response,
            response_dof: 2.0 * newest.measured.frames() as f64,
            frf,
            multiple_coherence: &coherence,
            df_hz: self.df_hz,
            band: self.band,
            loop_index: 0,
            last_drive: want(MimoInput::LastDrive).then_some(&last_drive),
            response_drive_csd: want(MimoInput::ResponseDriveCsd).then_some(&csd),
            sysid_response: want(MimoInput::SysidResponse).then_some(&sysid_response),
            sysid_drive: want(MimoInput::SysidDrive).then_some(&survey.measured.est.g_dd),
            sysid_noise: noise.as_ref().filter(|_| want(MimoInput::SysidNoise)),
            // a first drive: no loop has run for the law to update its FRF from
            loop_spectra: None,
        };
        let out = guarded_call(law.as_mut(), self.clock.as_ref(), LAW_BUDGET_S, |l| {
            l.seed(&inputs)
        });
        let out = out.map_err(|m| law_error(format!("the law gave no drive: {}", m.words())))?;
        let id = factory.identity();
        let params: serde_json::Map<String, serde_json::Value> = factory
            .params()
            .iter()
            .map(hertzforge_mimo_random::records::param_json)
            .filter_map(|p| {
                let v = &p["value"];
                let plain = v.is_number() || v.is_string() || v.is_boolean();
                plain.then(|| (p["key"].as_str().unwrap_or("").to_owned(), v.clone()))
            })
            .collect();
        let BurstLaw::Series(choice) = &self.cfg.burst.law else {
            unreachable!("the caller chose a law");
        };
        let law = Law {
            id: choice.id.clone(),
            name: id.name,
            version: id.version,
            sha256: Some(id.sha256)
                .filter(|s| !s.is_empty())
                .map(|s| format!("sha256:{}", s.trim_start_matches("sha256:"))),
            params: (!params.is_empty()).then_some(params),
        };
        Ok((out.drive, Some(law)))
    }

    /// What a drive is predicted to do, and what of it would refuse it.
    fn prediction(
        &self,
        hand: &InHand,
        drive: &HermitianStack,
        shaping: &Shaping,
        rung: Rung,
    ) -> Prediction {
        let response = guards::predict_limits(&hand.response, drive, self.band);
        let drive_vrms = guards::drive_rms(drive, self.band, self.df_hz);
        let drives = self.cfg.drives.iter().zip(&drive_vrms);
        let ratings = self.ratings(hand, &response);
        Prediction {
            asked_db: rung.asked_db,
            kind: rung.kind,
            gauges: hand.response.rows(),
            ceiling_share: drives.map(|(d, v)| v / d.ceiling_vrms).collect(),
            refused: self.refusals(&drive_vrms, &response, &ratings),
            ratings: ratings.into_iter().map(|(r, _)| r).collect(),
            response,
            drive_vrms,
            lowered: Shaper::ALL.map(|s| shaping.lines(s).len()),
            notches: shaping.notches(self.band),
        }
    }

    /// What the predicted drive and response pass, none when it may be played.
    fn refusals(
        &self,
        rms: &[f64],
        gauges: &[f64],
        ratings: &[(RatingUse, bool)],
    ) -> Vec<BurstRefusal> {
        let mut out = Vec::new();
        for (d, v) in self.cfg.drives.iter().zip(rms) {
            // Written so that a value that is not a number is refused.
            if v.is_nan() || *v > d.ceiling_vrms {
                out.push(BurstRefusal::DriveCeiling {
                    channel: d.channel_index,
                    vrms: *v,
                    ceiling_vrms: d.ceiling_vrms,
                });
            }
        }
        let n = self.cfg.gauges().len();
        let w = worst_line(gauges, n, &self.limit, self.cfg.n_watched(), self.band);
        if w.over_db > 0.01 {
            out.push(BurstRefusal::ResponseLimit {
                channel: self.cfg.gauges()[w.gauge],
                over_db: w.over_db,
                hz: w.line as f64 * self.df_hz,
            });
        }
        let passed = ratings.iter().filter(|(_, passed)| *passed);
        out.extend(passed.map(|(r, _)| BurstRefusal::ShakerRating {
            channel: r.channel,
            label: r.label.clone(),
        }));
        out
    }

    /// Each shaker's force, velocity and stroke against the acceleration predicted at
    /// the control its drive moves most, and whether it is past the rating.
    fn ratings(&self, hand: &InHand, predicted: &[f64]) -> Vec<(RatingUse, bool)> {
        let n = hand.response.rows();
        let mut shakers = Vec::new();
        let (mut pairs, mut profiles) = (Vec::new(), Vec::new());
        for (k, d) in self.cfg.drives.iter().enumerate() {
            let Some(shaker) = &d.shaker else { continue };
            let moves = |i: &usize| -> f64 {
                let lines = self.band.0..self.band.1;
                lines.map(|l| hand.response.get(l, *i, k).norm_sqr()).sum()
            };
            let at = (0..self.cfg.controls.len())
                .max_by(|a, b| moves(a).total_cmp(&moves(b)))
                .unwrap_or(0);
            let mut psd = vec![0.0; self.lc.nbins()];
            for l in self.band.0..self.band.1 {
                psd[l] = predicted[l * n + at];
            }
            shakers.push(d.channel_index);
            pairs.push((shaker.clone(), d.moving_mass));
            profiles.push(LineSpectrum {
                f0_hz: 0.0,
                df_hz: self.df_hz,
                psd,
            });
        }
        let report = FeasibilityCalculator::assess_shared(
            &pairs,
            self.cfg.article_mass_lb,
            &profiles,
            self.cfg.crest_factor,
        );
        let mut out = Vec::new();
        for (channel, r) in shakers.iter().zip(&report.drives) {
            for i in &r.items {
                let passed = i.verdict == Rating::Exceeded;
                if passed || i.rating_value.is_some() {
                    let rating = i.rating_value.unwrap_or(f64::NAN);
                    let one = RatingUse {
                        channel: *channel,
                        label: i.label.clone(),
                        unit: i.quantity.unit(),
                        predicted: i.computed_value,
                        rating,
                        share: i.computed_value / rating,
                    };
                    out.push((one, passed));
                }
            }
        }
        out
    }

    fn end_burst(&mut self, mut p: Playing, heard: Heard) -> Result<(), FinderError> {
        let (rung, shaping, law) = self.pending.take().expect("a burst was playing");
        // Against the response in hand, before this burst is worked into it.
        let fell = p.acc.as_ref().map(|e| self.gauges_fell(e));
        let fell = fell.filter(|_| !matches!(heard, Heard::Overloaded(_) | Heard::Lowered));
        let fell = self.take_fallen(&mut p, &fell.unwrap_or_default());
        if let Some(fell) = fell {
            self.decide(Hold::GaugeFell(fell));
        }
        let stage_db = p.db();
        // A level taken from a control that fell would have the next test drive the article as
        // much harder as the control reads low.
        let sound = self.fallen.is_empty();
        let kept = p.acc.take().filter(|_| sound).filter(|e| match heard {
            Heard::Complete => true,
            Heard::Cut(..) => p.repeats == 0 && e.frames >= self.cfg.burst.least_frames,
            _ => false,
        });
        let outcome = match (heard, p.held) {
            (Heard::Cut(on, from), _) => BurstOutcome::Cut { stage_db, on, from },
            (Heard::Overloaded(channels), _) => BurstOutcome::Overloaded(channels),
            (Heard::Lowered, _) => BurstOutcome::Lowered { stage_db },
            (_, Some(projected)) => BurstOutcome::Held {
                stage_db,
                projected,
            },
            _ => BurstOutcome::Completed,
        };
        let mut burst = Burst {
            asked_db: rung.asked_db,
            kind: rung.kind,
            outcome,
            shaping: shaping.clone(),
            drive: p.drive.clone(),
            stages_db: p.reached(),
            time_s: p.time_s,
            ceiling_s: p.ceiling_s,
            worst: p.worst,
            highest: p.highest.map(|(w, _)| w),
            worst_expected: p.worst_expected,
            dose: Some(p.dose.worst()),
            verdict: None,
            within: None,
            level: None,
            signals: p.repeats + 1,
        };
        // A burst that cannot be worked out was played all the same, and is in the record.
        match within::compare(&p.parts, self.band, self.df_hz, self.cfg.bands.within) {
            Ok(within) => burst.within = within,
            Err(e) => {
                self.bursts.push(burst);
                return Err(numbers(e));
            }
        }
        if let Some(acc) = kept {
            let at_db = rung.asked_db + stage_db;
            let v = match self.adopt(&p, acc, at_db, shaping, law, burst.within) {
                Ok(v) => v,
                Err(e) => {
                    self.bursts.push(burst);
                    return Err(e);
                }
            };
            burst.level = Some(self.levels.len() - 1);
            burst.verdict = Some(v);
            self.last = Some((p.target(), rung.asked_db + stage_db));
            self.accepted = false;
        }
        if matches!(burst.outcome, BurstOutcome::Cut { .. }) {
            self.rest = MOST_REST;
            let drive = at_level(&p.drive, stage_db - self.cfg.retry_drop_db);
            let most = self
                .most
                .get_or_insert_with(|| vec![f64::INFINITY; drive.lines()]);
            for (line, m) in most.iter_mut().enumerate() {
                *m = m.min(drive.trace(line));
            }
        }
        let verdict = burst.verdict.clone();
        let outcome = burst.outcome.clone();
        let far = p.highest.filter(|(_, over)| *over > FAR_OVER_DB);
        self.bursts.push(burst);
        let reached = self.last.as_ref().map(|(_, db)| *db);
        if let Some(fell) = fell {
            self.rungs.clear();
            self.hold(Hold::GaugeFell(fell));
            return Ok(());
        }
        if matches!(outcome, BurstOutcome::Completed | BurstOutcome::Held { .. }) {
            // The run has played on past an earlier cut.
            self.cut = None;
        }
        match outcome {
            BurstOutcome::Completed => {
                self.rungs.remove(0);
                self.tries = 0;
                let half = verdict.as_ref().is_some_and(|v| v.half_step);
                let next = self.rungs.first();
                let wide = |r: &&Rung| r.asked_db - rung.asked_db >= 2.0 * self.cfg.least_step_db;
                if let (true, Some(next)) = (half, next.filter(wide)) {
                    let asked_db = 0.5 * (rung.asked_db + next.asked_db);
                    self.rungs.insert(
                        0,
                        Rung {
                            asked_db,
                            kind: BurstKind::HalfStep,
                        },
                    );
                }
            }
            BurstOutcome::Overloaded(channels) => {
                self.hold(Hold::Overloaded(channels));
                return Ok(());
            }
            BurstOutcome::Cut { .. } if p.repeats > 0 => {
                self.rungs.clear();
                self.note(format!(
                    "The level of {:.1} dB read well with one signal and was cut with another. It \
                     is not in the model. The climb is over.",
                    rung.asked_db
                ));
                let at = p.worst.expect("the reading of a cut");
                self.hold(Hold::FarOver(far.map_or(at, |(at, _)| at)));
                return Ok(());
            }
            BurstOutcome::Held { .. } | BurstOutcome::Cut { .. } => {
                self.tries += 1;
                if self.tries > self.cfg.retries {
                    self.hold(Hold::NotReached {
                        asked_db: self.rungs[0].asked_db,
                    });
                    return Ok(());
                }
                if let (BurstOutcome::Cut { .. }, Some((at, _))) = (&outcome, far) {
                    self.rungs.clear();
                    self.note(format!(
                        "A burst was cut with a line {:.0} dB over its limit on {}. The model \
                         does not describe the article as it is. The climb is over.",
                        at.at.over_db,
                        words::count(at.frames, "frame")
                    ));
                    self.hold(Hold::FarOver(at));
                    return Ok(());
                }
                if matches!(outcome, BurstOutcome::Cut { .. }) {
                    self.come_down(rung.asked_db + stage_db, reached);
                } else {
                    self.rungs[0].kind = BurstKind::Retry;
                }
            }
            BurstOutcome::Refused(_) | BurstOutcome::Stopped | BurstOutcome::Lowered { .. } => {}
        }
        match verdict {
            Some(v) if v.verdict == Verdict::Abrupt => self.hold(Hold::Abrupt(v.reasons)),
            Some(v) if v.verdict == Verdict::NotJudged => self.hold(Hold::NotJudged(v.reasons)),
            _ => self.next_part(),
        }
        Ok(())
    }

    /// After a burst was cut at `at_db`: no later burst asks for as much, and the next
    /// one stands half way between the last level reached and the new top.
    fn come_down(&mut self, at_db: f64, reached: Option<f64>) {
        let top = at_db - self.cfg.retry_drop_db;
        self.rungs.retain(|r| r.asked_db < top);
        let retry = |asked_db| Rung {
            asked_db,
            kind: BurstKind::Retry,
        };
        let from = reached.unwrap_or(top - 12.0).min(top);
        if top - from > 2.0 * self.cfg.retry_drop_db {
            self.rungs.insert(0, retry(0.5 * (from + top)));
        }
        self.rungs.push(retry(top));
        self.note(format!(
            "A burst was cut at {at_db:.1} dB under the ceiling. The climb goes no higher than \
             {top:.1} dB."
        ));
    }

    /// Work a burst's averages into the model and give the verdict on the step.
    fn adopt(
        &mut self,
        p: &Playing,
        acc: Estimate,
        reached_rung_db: f64,
        shaping: Shaping,
        law: Option<Law>,
        within: Option<Within>,
    ) -> Result<StepVerdict, FinderError> {
        let m = Measured::new(acc, self.band).map_err(numbers)?;
        let fit = self.fit_delay(&m);
        // The strongest fit so far, the earlier one on a tie, as the format has it.
        let mut best: Option<DelayFit> = None;
        for f in self.levels.iter().map(|l| l.fit).chain([fit]).flatten() {
            if best.is_none_or(|b| f.strength > b.strength) {
                best = Some(f);
            }
        }
        let applied_s = best.map_or(0.0, |f| f.fitted_s);
        let held = self.hand.clone().expect("the opening survey");
        let floor = self.cfg.burst.direction_floor;
        let (mut hand, directions) =
            InHand::with(Some(&held), &m, floor, applied_s, self.df_hz).map_err(numbers)?;
        let check = self.against(&held, &hand, self.gates)?;
        let reading = check
            .reading
            .ok_or_else(|| numbers("the step gave no reading"))?;
        let controls = self.cfg.controls.len();
        let (error_db, said, found) = self.errors(&held, &m, controls);
        let scatter_db = self.scatter_db(&held, &m, controls);
        // Which way a resonance goes means something only from one burst to a higher
        // one: the survey's even drive loads each mode differently, and a retry may
        // stand under the burst before it.
        let rises = self
            .last
            .as_ref()
            .is_some_and(|(_, db)| reached_rung_db > *db);
        let before = self.levels.last().expect("the survey");
        let coherence = (before.measured.median_coherence(), m.median_coherence());
        let narrowest = level::narrowest(&held.resonances, &self.levels[0].response.resonances);
        let verdict = judge(
            &Step {
                first: self.levels.len() == 1,
                band: self.band,
                df_hz: self.df_hz,
                frame: self.lc.nfft,
                controls,
                error_db: &error_db,
                scatter_db: &scatter_db,
                size: (&said, &found),
                reading: &reading,
                resonances: &held.resonances,
                narrowest: &narrowest,
                last_way: if rises { &self.last_way } else { &[] },
                coherence: (&coherence.0, &coherence.1),
                within: within.as_ref(),
            },
            &self.cfg.bands,
        );
        for s in &reading.resonance_shifts {
            let told = !is_unresolved(&narrowest, s, self.df_hz);
            if rises && s.moved == Some(true) && told {
                let way = if s.shift_percent < 0.0 { -1 } else { 1 };
                self.last_way.retain(|(mode, _)| *mode != s.mode);
                self.last_way.push((s.mode, way));
            }
        }
        hand.resonances = level::followed(&held.resonances, &reading);
        let (first, last) = (self.band.0 as f64, (self.band.1 - 1) as f64);
        let inside = |hz: f64| (first..=last).contains(&(hz / self.df_hz));
        let fitted = reading.resonance_shifts.iter();
        let found = fitted.filter(|s| inside(s.f_after_hz)).map(|s| s.mode);
        let found: Vec<u32> = found.collect();
        // One that the survey gave no reading of has nothing to be held against.
        let mut read = self.own_reading(&hand, &found, &p.parts, applied_s);
        read.retain(|r| self.levels[0].read.iter().any(|s| s.mode == r.mode));
        self.levels.push(LevelRecord {
            found,
            read,
            asked_db: Some(self.cfg.ceiling_db() + reached_rung_db),
            started_unix: p.started_unix,
            time_s: p.time_s,
            measured: m,
            response: hand.clone(),
            directions,
            fit,
            applied_s,
            law,
            shaping: Some(shaping),
            seed: p.seed,
        });
        self.hand = Some(hand);
        Ok(verdict)
    }

    /// Measured over predicted at each control for the drive as it was played, dB, and
    /// both of them per unit of drive power.
    fn errors(
        &self,
        held: &InHand,
        m: &Measured,
        controls: usize,
    ) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
        let predicted = guards::predict_limits(&held.response, &m.est.g_dd, self.band);
        let g = m.gauges();
        let clear = 10f64.powf(NOISE_MARGIN_DB / 10.0);
        let mut out = Vec::with_capacity((self.band.1 - self.band.0) * controls);
        let (mut before, mut after) = (out.clone(), out.clone());
        for line in self.band.0..self.band.1 {
            let drive = m.est.g_dd.trace(line).max(f64::MIN_POSITIVE);
            for i in 0..controls {
                let at = line * g + i;
                let noise = self.noise.as_ref().map_or(0.0, |e| e.auto[at]);
                let (found, said) = (m.est.auto[at], predicted[at]);
                before.push(said / drive);
                after.push(found / drive);
                out.push(if found > clear * noise && said > 0.0 {
                    10.0 * (found / said).log10()
                } else {
                    f64::NAN
                });
            }
        }
        (out, before, after)
    }

    /// One standard deviation of [`Self::errors`] from the averaging of both
    /// measurements alone, by the article model check's noise formula, dB.
    fn scatter_db(&self, held: &InHand, m: &Measured, controls: usize) -> Vec<f64> {
        let (gauges, drives) = (m.gauges(), self.cfg.drives.len() as f64);
        let relative = |coherence: f64, averages: f64| {
            let c = coherence.clamp(1e-6, 1.0);
            drives * (1.0 - c) / ((averages - drives).max(1.0) * c)
        };
        let new = averages(m.frames());
        (0..self.band.1 - self.band.0)
            .flat_map(|l| (0..controls).map(move |i| l * gauges + i))
            .map(|at| {
                let both =
                    relative(m.coherences()[at], new) + relative(held.coherence[at], held.averages);
                // Half of the relative error is along the response; 8.69 dB to a neper.
                8.69 * (0.5 * both).sqrt()
            })
            .collect()
    }
}

/// The leading `n` rows and columns of every line.
fn leading(g: &HermitianStack, n: usize) -> HermitianStack {
    let mut out = HermitianStack::zeros(g.lines(), n);
    for l in 0..g.lines() {
        for r in 0..n {
            for c in r..n {
                out.set(l, r, c, g.get(l, r, c));
            }
        }
    }
    out
}

/// The middle of the controls' shares, the upper one of an even number.
fn middle_of(shares: &[f64]) -> f64 {
    let mut sorted = shares.to_vec();
    sorted.sort_by(f64::total_cmp);
    sorted[sorted.len() / 2]
}

#[cfg(test)]
#[path = "../tests/common/mod.rs"]
mod common;

#[cfg(test)]
mod tests {
    use super::common::{run, Case, Family, Grid, Recipe, Target};
    use super::*;

    /// The response limits lower every drive they are given, so no run reaches this check
    /// with an excess. It is the last look before a burst is played.
    #[test]
    fn a_burst_predicted_over_a_response_limit_is_refused() {
        let recipe = Recipe {
            family: Family::Unchanged,
            target: Target::Own,
            controls: 1,
            drives: 1,
            limit_gauge: false,
            modes: 4,
            seed: 21,
        };
        let c = Case::new(recipe, Grid::quick());
        let mut f = c.finder(c.config());
        run(&mut f);
        let rung = Rung {
            asked_db: 0.0,
            kind: BurstKind::Ladder,
        };
        let Ready { drive, shaping, .. } = f.ready(rung).unwrap();
        let hand = f.hand.as_ref().unwrap();
        let refused = |g: &HermitianStack| f.prediction(hand, g, &shaping, rung).refused;
        assert!(refused(&drive).is_empty());
        let said = refused(&at_level(&drive, 6.0));
        assert!(
            matches!(said[..], [BurstRefusal::ResponseLimit { channel: 1, .. }]),
            "{said:?}"
        );
    }

    // ---- the ceiling a person typed ----

    fn typed_case() -> Case {
        let recipe = Recipe {
            family: Family::PowerLaw,
            target: Target::Own,
            controls: 2,
            drives: 2,
            limit_gauge: false,
            modes: 6,
            seed: 22,
        };
        Case::new(recipe, Grid::quick())
    }

    /// A finder whose ceiling a person typed, and the configuration it was given.
    fn typed(c: &Case) -> ModelFinder {
        let mut cfg = c.config();
        cfg.typed_share = Some(cfg.ceiling_share);
        c.finder(cfg)
    }

    fn share_at(f: &ModelFinder, db: f64) -> f64 {
        f.cfg.ceiling_share * 10f64.powf(db / 20.0)
    }

    /// Run until a burst is playing at the level it asked for.
    fn into_burst(f: &mut ModelFinder, burst: usize) {
        while !(f.bursts.len() == burst
            && f.pending.is_some()
            && f.playing
                .as_ref()
                .is_some_and(|p| p.db() == 0.0 && p.time_s > 0.0))
        {
            assert!(!f.idle(), "{:?}", f.state);
            f.step(1.7e9).unwrap();
        }
    }

    /// Run on, and give the highest level any step had on the drives.
    fn highest_from_here(f: &mut ModelFinder) -> f64 {
        let mut most = f64::NEG_INFINITY;
        while !f.idle() {
            f.step(1.7e9).unwrap();
            if let Some(p) = f.playing.as_ref() {
                most = most.max(p.level_db());
            }
        }
        most
    }

    /// The output's own check, with a plan that has gone wrong: a burst over the ceiling is
    /// begun behind the planner's back.
    #[test]
    fn the_output_refuses_a_level_over_the_typed_ceiling_whatever_was_planned() {
        let c = typed_case();
        let mut f = typed(&c);
        run(&mut f);
        let driven = f.driven_s;
        let rung = Rung {
            asked_db: 3.0,
            kind: BurstKind::Ladder,
        };
        f.top_db = f64::INFINITY;
        let Ready {
            drive,
            shaping,
            law,
            ..
        } = f.ready(rung).unwrap();
        let top = f.cfg.ceiling_db();
        f.player().unwrap().set_top(top);
        f.pending = Some((rung, shaping, law));
        f.begin(drive, vec![0.0], 1.7e9).unwrap();
        let p = f.playing.take().unwrap();
        let said = f.player().unwrap().play(&p.factor, p.level_db());
        let Err(Trip::OverCeiling {
            asked_db,
            ceiling_db,
        }) = said
        else {
            panic!("a level over the ceiling was played");
        };
        assert!(asked_db >= ceiling_db + 3.0 - 1e-9);
        assert_eq!(f.driven_s, driven);
        // One that is not a number is no level.
        let said = f.player().unwrap().play(&p.factor, f64::NAN);
        assert!(matches!(said, Err(Trip::OverCeiling { .. })));
    }

    /// The plan's own check, with an output that would let anything by: what is planned and
    /// what is begun are looked at before the output is.
    #[test]
    fn the_plan_has_no_level_over_the_typed_ceiling_whatever_the_ladder_asks() {
        let c = typed_case();
        let mut f = typed(&c);
        while !(f.state == FinderState::Climb && f.playing.is_none()) {
            f.step(1.7e9).unwrap();
        }
        // A protection, a repeat and a half step all ask through the ladder.
        for kind in [BurstKind::Ladder, BurstKind::HalfStep, BurstKind::Retry] {
            let rung = |asked_db| Rung { asked_db, kind };
            f.rungs = vec![rung(4.0), rung(6.0)];
            f.made_ready = None;
            assert_eq!(f.planned().len(), 1);
            assert_eq!(f.planned()[0].asked_db, 0.0);
            assert!(f.upcoming().iter().all(|u| u.asked_db <= 0.0));
            assert_eq!(f.next_burst().unwrap().unwrap().asked_db, 0.0);
            f.start_burst(1.7e9).unwrap();
            let p = f.playing.take().unwrap();
            assert!(p.asks_db <= f.top_db + ROUNDING_DB, "{}", p.asks_db);
            f.pending = None;
        }
    }

    /// The drive itself, when it is asked for more than the ceiling: what it is predicted to
    /// give is brought down to it.
    #[test]
    fn a_drive_predicted_over_the_typed_ceiling_is_brought_down_to_it() {
        let c = typed_case();
        let mut f = typed(&c);
        run(&mut f);
        f.typed_ceiling().unwrap().lower(share_at(&f, -6.0));
        f.look_at_ceiling();
        let rung = Rung {
            asked_db: 0.0,
            kind: BurstKind::Ladder,
        };
        let over = |f: &ModelFinder| {
            let ready = f.ready(rung).unwrap();
            f.predicted_db(f.hand.as_ref().unwrap(), &ready.drive) - f.top_db
        };
        assert!(over(&f) < 1e-6, "{}", over(&f));
        f.typed = None;
        assert!(over(&f) > 1.0, "{}", over(&f));
    }

    #[test]
    fn lowering_the_typed_ceiling_takes_a_louder_burst_down_and_ends_the_climb_under_it() {
        let c = typed_case();
        let mut f = typed(&c);
        into_burst(&mut f, 2);
        let asked = f.pending.as_ref().unwrap().0.asked_db;
        f.typed_ceiling().unwrap().lower(share_at(&f, asked - 2.0));
        let top = f.cfg.ceiling_db() + asked - 2.0;
        assert!(highest_from_here(&mut f) <= top + ROUNDING_DB);
        assert!(
            matches!(f.bursts[2].outcome, BurstOutcome::Lowered { .. }),
            "{:?}",
            f.bursts[2].outcome
        );
        assert_eq!(f.bursts[2].level, None);
        assert_eq!(f.state, FinderState::Done(Ending::CeilingLowered));
        assert!(f.bursts[3..]
            .iter()
            .all(|b| b.asked_db <= asked - 2.0 + 1e-9));
        assert!(
            !f.closings().is_empty(),
            "the closing survey is still taken"
        );
    }

    #[test]
    fn a_survey_again_is_held_to_the_typed_ceiling() {
        let c = typed_case();
        let mut f = typed(&c);
        run(&mut f);
        f.typed_ceiling().unwrap().lower(share_at(&f, -40.0));
        f.look_at_ceiling();
        let drive = f.bursts[0].drive.clone();
        f.begin(drive, vec![0.0], 1.7e9).unwrap();
        let p = f.playing.take().unwrap();
        let said = f.player().unwrap().play(&p.factor, p.level_db());
        assert!(matches!(said, Err(Trip::OverCeiling { .. })));
    }

    /// The engine's own look at the rule, behind the service's.
    #[test]
    fn on_hardware_no_run_starts_without_a_typed_ceiling() {
        let c = typed_case();
        for share in [None, Some(1.0)] {
            let mut cfg = c.config();
            cfg.typed_share = share;
            let lc = c.grid.loop_config();
            let station = StationClass::NiReal;
            let f = ModelFinder::new(cfg, c.table(), lc, c.backend(), station);
            let mut f = f.unwrap();
            // The simulator is no such station, so with a ceiling something else may refuse it.
            let said = f.start();
            let rule = matches!(&said, Err(FinderError::BadState(w)) if w.contains("ceiling"));
            assert_eq!(rule, share.is_none(), "{said:?}");
        }
    }
}
