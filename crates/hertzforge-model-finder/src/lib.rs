//! `hertzforge-model-finder`: the Model Finder measurement. It learns how a test
//! article answers its drives at rising levels and writes what it learned as an
//! article model (`docs/article-model.md`).
//!
//! A run is a noise floor, a low-level survey twice, a climb of random bursts shaped
//! to the test series, and the survey again. Each burst is predicted from the model
//! in hand, checked, played open loop for a fixed length, measured and compared with
//! its prediction. `docs/model-finder.md` is the guide.
//!
//! - [`config`]: the setup and its checks;
//! - [`plan`]: the table shown before anything is driven;
//! - [`engine`]: [`ModelFinder`], the run;
//! - [`shape`]: what is done to a burst's drive before it is played;
//! - [`watch`]: the limit on the measured response at every line;
//! - [`level`]: what a level measured, and the model it is worked into;
//! - [`live`]: what a host shows of a climb while it runs;
//! - [`verdict`]: the verdict on each step;
//! - [`store`]: the result, written through `hertzforge-article-model`.
//!
//! The control service does not offer this test type yet.
#![forbid(unsafe_code)]
// Index loops mirror the matrix algebra they implement.
#![allow(clippy::needless_range_loop)]

// The simulated runs the tests share name this crate from outside.
#[cfg(test)]
extern crate self as hertzforge_model_finder;

pub mod config;
pub mod engine;
pub mod level;
pub mod live;
pub mod plan;
mod player;
pub mod shape;
pub mod store;
pub mod tracks;
pub mod verdict;
pub mod watch;
pub mod within;

pub use config::{
    BurstLaw, BurstSettings, FinderConfig, MeasuredLimit, NeighborBound, ProtectionSet,
    SeriesReference, SurveySettings, VerdictBands, WidenedDips,
};
pub use engine::{
    Burst, BurstKind, BurstOutcome, CutOn, Ending, FinderError, FinderState, Hold, LevelRecord,
    ModelFinder, WorstMeasured,
};
pub use live::{NowPlaying, Prediction, RatingUse, RunningSpectrum, StoppedAt, Upcoming};
pub use plan::{Plan, PlanPart, PlanRow};
pub use player::Trip;
pub use store::Stated;
pub use tracks::{NarrowDips, Placed};
pub use verdict::{Reason, StepVerdict, Verdict};
pub use watch::{Dose, WorstLine, DOSE_EXPONENTS};
pub use within::{Within, WithinBounds};
