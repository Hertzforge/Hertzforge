//! What a host shows of a climb while it runs. Reading any of it changes nothing.

use crate::engine::{BurstKind, WorstMeasured};
use crate::refusal::BurstRefusal;
use crate::shape::Notch;
use crate::watch::WorstLine;

/// A burst that is still to come.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Upcoming {
    /// dB under the ceiling.
    pub asked_db: f64,
    pub kind: BurstKind,
}

/// How much of one rating a burst is predicted to use.
#[derive(Debug, Clone, PartialEq)]
pub struct RatingUse {
    /// The drive's channel.
    pub channel: u32,
    /// What is rated, in words.
    pub label: String,
    /// The unit of `predicted` and `rating`.
    pub unit: &'static str,
    pub predicted: f64,
    pub rating: f64,
    /// The prediction over the rating, as amplitudes: 1 is all of it.
    pub share: f64,
}

/// A burst as the model it is shaped from predicts it, at the level it asks for. At an
/// entry level `s` dB under that one, power is lower by `s` dB.
#[derive(Debug, Clone, PartialEq)]
pub struct Prediction {
    pub asked_db: f64,
    pub kind: BurstKind,
    /// The autospectrum of every gauge, `[line, gauge]` over the whole grid.
    pub response: Vec<f64>,
    pub gauges: usize,
    /// Of each drive, V rms, and as a share of its ceiling.
    pub drive_vrms: Vec<f64>,
    pub ceiling_share: Vec<f64>,
    /// The ratings of the shakers that were given with one.
    pub ratings: Vec<RatingUse>,
    /// The lines each shaper lowers, in the order of [`crate::shape::Shaper::ALL`].
    pub lowered: [usize; 4],
    /// Where the drive is lowered the most.
    pub notches: Vec<Notch>,
    /// Why it would not be played, each in words.
    pub refused: Vec<BurstRefusal>,
}

/// The burst in progress.
#[derive(Debug, Clone, PartialEq)]
pub struct NowPlaying {
    /// dB under the ceiling.
    pub asked_db: f64,
    pub kind: BurstKind,
    /// The levels it goes through, dB under the one asked for, and which it is at.
    pub stages_db: Vec<f64>,
    pub stage: usize,
    /// Whether the article is settling at that level: nothing is averaged yet.
    pub settling: bool,
    /// Frames averaged at that level, and the frames it is to have.
    pub frames: usize,
    pub frames_planned: usize,
    /// The same over all its levels.
    pub burst_frames: usize,
    pub burst_frames_planned: usize,
    /// It stays at the level it is at, for the line that would pass its limit above it.
    pub held: Option<WorstLine>,
    /// Seconds of drive so far, and those as seconds at the ceiling.
    pub time_s: f64,
    pub ceiling_s: f64,
    /// The running reading that came nearest to being cut on.
    pub highest: Option<WorstMeasured>,
    pub predicted: Prediction,
}

/// The averages of what is playing, over the frames at its present level.
#[derive(Debug, Clone, PartialEq)]
pub struct RunningSpectrum {
    /// The autospectrum of every gauge, `[line, gauge]` over the whole grid.
    pub power: Vec<f64>,
    pub gauges: usize,
    pub frames: usize,
    /// The level they were taken at, dB under the one asked for.
    pub stage_db: f64,
    /// The line nearest to its limit, or furthest over it.
    pub worst: WorstLine,
}

/// Where in the frame it was playing a run was stopped at once.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StoppedAt {
    /// Samples of that frame the station had returned when the drives were taken to zero.
    pub samples: usize,
    /// The samples of a whole frame. Equal to `samples` when the stop came after the
    /// frame, between it and the next.
    pub of: usize,
}

impl StoppedAt {
    /// Whether the stop cut the frame short.
    pub fn inside_a_frame(&self) -> bool {
        self.samples < self.of
    }
}
