//! The check of a stored article model: does the response a short low-level random burst
//! measured still match the stored one?
//!
//! The calculation is pure: slices in, a [`Check`] out. In order:
//!
//! 1. One delay common to every gauge and drive is fitted between the two responses and taken
//!    out ([`crate::delay`]), so a change of the station's timing is not read as a change of the article.
//! 2. On each line the **change** is the size of the difference over the size of the stored
//!    response, both Frobenius norms over the gauges and the drive directions the burst measured:
//!    `r(f) = |H_m e^(+j 2 pi f d) - H_s| / |H_s|`.
//! 3. Those changes, and a pole fitted around each stored resonance, make the [`Reading`].
//! 4. Each gauge is read by itself too, on its own lines, so a gauge that answers with little is
//!    not lost among those that answer with much ([`GaugeReading`]).
//! 5. The worst third-octave band of the whole and of each gauge are judged against the
//!    [`Gates`], the worse of them is the [`Verdict`], and what changed is sorted into
//!    [`Finding`]s.
//!
//! **Noise.** Gauge `i` has the multiple coherence `g2` with the `D` drives over `n` averages.
//! With uncorrelated drives of equal level, which a survey plays, the random error of its row of
//! the H1 estimate is
//!
//! ```text
//! E |dH_i|^2 / |H_i|^2 = m (1 - g2) / ((n - D) g2)
//! ```
//!
//! over the `m` directions measured. With one drive and many averages this is the usual
//! `sqrt((1 - g2) / (2 n g2))` for the magnitude, and as much again for the phase. `n - D` in
//! place of `n` allows for the coherence itself being an estimate that `D` drives were fitted to.
//! Both responses are estimates, so their errors add.
//!
//! The change is a ratio of sums over gauges, so the caller first scales gauges in different units
//! to comparable size, with [`unit_scales`] and [`scaled`], or the largest numbers decide the
//! reading.

use crate::delay;
use crate::ledger::{self, Gauge, Judgment};
use crate::ModelError;
use num_complex::Complex64;
use serde::Serialize;
use std::cmp::Ordering;
use std::convert::Infallible;
use std::f64::consts::PI;
use std::fmt;

pub use crate::delay::DelayFit;
pub use crate::header::{
    BandNotJudged, ChannelRow, GateBasis, Gates, Reading, ResonanceAppeared, ResonanceGone,
    ResonanceShift, ThirdOctave, WorstGauge,
};
pub use crate::ledger::{Pattern, SetupState, Verdict};

/// The name and version of the definition a [`Reading`] is worked out by. Readings are compared
/// only when theirs are the same, so a change to a formula or a threshold of the reading changes
/// the version.
pub const METHOD: &str = "response_change/1";

/// The lower and upper gate multiply the repeat's worst-band value by these.
const LOWER_MULTIPLE: f64 = 3.0;
const UPPER_MULTIPLE: f64 = 7.0;
/// The range each gate is held to.
const LOWER_RANGE: (f64, f64) = (0.05, 0.10);
const UPPER_RANGE: (f64, f64) = (0.10, 0.20);

/// The fewest averages a burst is judged on, and the fewest for each drive.
const MIN_AVERAGES: f64 = 8.0;
const MIN_AVERAGES_PER_DRIVE: f64 = 2.0;
/// A gauge whose median coherence is under this has lost it.
const COHERENCE_FLOOR: f64 = 0.5;
/// The least strength of a delay that explains the lines.
const ONE_DELAY: f64 = 0.9;
/// A value this many times what noise alone would read, or more, is a change.
const NOISE_MARGIN: f64 = 1.5;
/// The standard normal deviate exceeded one time in a hundred: the significance of a line.
const SIGNIFICANCE_Z: f64 = 2.326_347_9;
/// A gauge judged on a smaller share of the lines than this is not judged.
pub const MIN_JUDGED: f64 = 0.5;
/// A check with a larger share of its third-octave bands set aside than this is not judged as a
/// whole: more than one in five that noise alone could make says that the burst was too noisy,
/// not that one part of the range was.
pub const MOST_SET_ASIDE: f64 = 0.2;
/// A gauge with a larger share of its bands set aside than this is not judged.
const MOST_OF_A_GAUGE: f64 = 0.5;
/// A gauge sees a resonance when it answers there with at least this share of what the gauge that
/// answers the most does.
const SEES: f64 = 0.1;
/// A third-octave band with fewer lines than this joins the next one up.
const MIN_BAND_LINES: usize = 5;

/// A delay is a finding when it turns the phase of the highest line by this much, radians.
const DELAY_PHASE_RAD: f64 = 0.25;
/// And when one delay explains the lines at least this well.
const DELAY_STRENGTH: f64 = 0.8;
/// And when it is more than one sample of the slower record by this many standard errors of the fit:
/// two runs line drive and response up to a whole sample each, so a sample is not told from none.
const DELAY_SIGMAS: f64 = 4.0;

/// A resonance has moved when the shift is at least this fraction of its frequency, this many
/// half-power bandwidths and this many standard errors of the fit, and a gauge changed beside it by
/// more than noise alone would read.
const MOVED_FRACTION: f64 = 0.001;
const MOVED_BANDWIDTHS: f64 = 0.05;
const MOVED_SIGMAS: f64 = 4.0;
/// How far from its stored frequency a resonance is looked for, as a fraction of it.
const SEARCH_FRACTION: f64 = 0.10;
/// A damping change needs the damping ratio to change by this factor and the peak by this much.
const DAMPING_FACTOR: f64 = 1.25;
const DAMPING_PEAK_DB: f64 = 1.0;
/// The share of the variation a smooth curve leaves that a pole may leave and still be found.
const FOUND: f64 = 0.5;
/// The same, for a pole clear enough that its coming or going changes the verdict.
const CLEAR: f64 = 0.1;

/// Why two responses could not be compared.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CheckError {
    /// No lines, no gauges or no drives.
    Empty,
    /// A slice is not the length its shape asks for.
    Shape {
        what: &'static str,
        expected: usize,
        found: usize,
    },
    /// The frequencies are not finite, above zero and rising at this line.
    Grid { line: usize },
    /// A value that must be a finite number in range is not, at this index of its slice.
    Value { what: &'static str, index: usize },
    /// No line has a stored response in a direction the burst measured.
    NothingToCompare,
}

impl fmt::Display for CheckError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Empty => write!(f, "the check has no lines, gauges or drives"),
            Self::Shape {
                what,
                expected,
                found,
            } => write!(f, "{what} has {found} values where {expected} are needed"),
            Self::Grid { line } => write!(
                f,
                "the frequencies must be above zero and rising, and are not at line {line}"
            ),
            Self::Value { what, index } => write!(f, "{what} is out of range at index {index}"),
            Self::NothingToCompare => {
                write!(f, "the burst measured nothing the stored response covers")
            }
        }
    }
}

impl std::error::Error for CheckError {}

/// How sure an estimated response is.
#[derive(Debug, Clone, Copy)]
pub struct Uncertainty<'a> {
    /// Multiple coherence of each gauge with all the drives, `[line, gauge]`.
    pub coherence: &'a [f64],
    /// The number of independent averages the estimate is worth. Frames that overlap by half
    /// under a Hann window are worth about 0.95 of their count.
    pub averages: f64,
}

/// The drive directions the burst measured. Only these are compared.
#[derive(Debug, Clone, Copy)]
pub struct Directions<'a> {
    /// Whether direction `j` was measured on a line, `[line, drive]`.
    pub measured: &'a [bool],
    /// The directions, orthonormal columns over the drives, `[line, drive, direction]`. Without
    /// them direction `j` is drive `j` alone.
    pub vectors: Option<&'a [Complex64]>,
}

/// What the caller knows of a gauge before the responses are compared.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GaugeCondition {
    /// Compare it.
    Ok,
    /// It is in the model and gave no signal: a setup fault.
    Missing,
    /// It clipped during the burst: a setup fault.
    Saturated,
    /// It is known not to match the model's gauge and is left out of the comparison.
    LeftOut,
}

/// One entry of the stored resonance table.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Resonance {
    pub mode: u32,
    pub f_hz: f64,
    pub damping_ratio: f64,
    /// One standard error of `f_hz` as the model states it; none when it states none.
    pub error_hz: Option<f64>,
}

impl From<&crate::header::Resonance> for Resonance {
    fn from(r: &crate::header::Resonance) -> Self {
        Self {
            mode: r.mode,
            f_hz: r.f_hz,
            damping_ratio: r.damping_ratio,
            error_hz: r.f_error_hz,
        }
    }
}

/// Everything the check compares. Matrices are flat, line-major: element `(line, gauge, drive)`
/// is at `(line * gauges + gauge) * drives + drive`.
#[derive(Debug, Clone, Copy)]
pub struct CheckInput<'a> {
    pub gauges: usize,
    pub drives: usize,
    /// The frequency of each line, above zero and rising.
    pub freqs_hz: &'a [f64],
    /// The stored response, `[line, gauge, drive]`.
    pub stored: &'a [Complex64],
    /// The response the burst measured, the same shape.
    pub measured: &'a [Complex64],
    /// The burst's coherence and averages.
    pub burst: Uncertainty<'a>,
    /// The stored response's. Without it the stored response is taken to be as uncertain as the
    /// burst, which holds when the burst is the survey replayed.
    pub stored_uncertainty: Option<Uncertainty<'a>>,
    /// The directions measured; without them, all.
    pub directions: Option<Directions<'a>>,
    /// Each gauge's condition; without them, all `Ok`.
    pub conditions: Option<&'a [GaugeCondition]>,
    /// The stored resonance table.
    pub resonances: &'a [Resonance],
    pub gates: Gates,
    /// The setup against the model's. Only `Same` is judged.
    pub setup: SetupState,
    /// The time from one sample to the next, seconds, of the slower of the two measurements. A
    /// change of the common delay is told only from here up.
    pub sample_s: f64,
}

/// How one resonance found in both responses changed.
///
/// Both responses are fitted alike, on the lines around the resonance and over all gauges and
/// drives at once, with `H_e(f) = N_e(f) / (k - f^2 + j c f)`: one pole shared by every element
/// and a quadratic `N_e` for each. `f = sqrt(k)`, and the damping ratio is `c / (2 sqrt(k))`.
#[derive(Clone, Copy)]
struct Shift {
    mode: u32,
    f_before_hz: f64,
    f_after_hz: f64,
    /// `2 * damping_ratio * f_before_hz`, with the stored table's damping.
    bandwidth_hz: f64,
    /// Change of the fitted response's size at its own resonance.
    peak_change_db: f64,
    damping_before: f64,
    damping_after: f64,
    /// Whether the shift is more than the fit's own scatter.
    moved: bool,
}

impl Shift {
    fn reading(&self) -> ResonanceShift {
        let shift = self.f_after_hz - self.f_before_hz;
        ResonanceShift {
            mode: self.mode,
            f_before_hz: self.f_before_hz,
            f_after_hz: self.f_after_hz,
            shift_percent: 100.0 * shift / self.f_before_hz,
            shift_bandwidths: shift / self.bandwidth_hz,
            peak_change_db: Some(self.peak_change_db),
            damping_before: Some(self.damping_before),
            damping_after: Some(self.damping_after),
            moved: Some(self.moved),
        }
    }
}

impl Default for Gates {
    /// The gates when no repeat was taken: the lowest a repeat could give.
    fn default() -> Self {
        Self {
            current_below: LOWER_RANGE.0,
            changed_above: UPPER_RANGE.0,
            basis: GateBasis::Floor,
        }
    }
}

impl Gates {
    /// The verdict these gates give a reading of the model's own setup. A resonance that appeared
    /// or went is `Changed` at any value; otherwise the worst third-octave band, of the whole or
    /// of one gauge, is `Current` below the lower gate, `Changed` above the upper one, and
    /// `Drifted` between them. With a gauge that was not judged, `Current` is `Drifted`.
    pub fn judge(&self, reading: &Reading) -> Verdict {
        let same_table =
            reading.resonances_appeared.is_empty() && reading.resonances_gone.is_empty();
        let all_judged = reading.gauges_not_judged.as_ref().is_none_or(Vec::is_empty);
        if !same_table || self.is_over(reading) {
            Verdict::Changed
        } else if worst_value(reading) < self.current_below && all_judged {
            Verdict::Current
        } else {
            Verdict::Drifted
        }
    }

    /// The verdict a check gives a reading: [`Gates::judge`]'s, and at least `Drifted` when a
    /// resonance of the table `stored` moved. The gates judge how much of the response
    /// changed, which is little where every gauge sees the mode faintly.
    pub fn judge_against(&self, reading: &Reading, stored: &[Resonance]) -> Verdict {
        match self.judge(reading) {
            Verdict::Current if moved(reading, stored).next().is_some() => Verdict::Drifted,
            verdict => verdict,
        }
    }

    /// Whether `verdict` is one this reading gives. A reading does not hold the errors its
    /// model states, so a resonance in it that moved may have made it `Drifted` or not.
    pub fn gives(&self, reading: &Reading, verdict: Verdict) -> bool {
        let found = self.judge(reading);
        verdict == found
            || (found == Verdict::Current
                && verdict == Verdict::Drifted
                && reading.resonance_shifts.iter().any(has_moved))
    }

    /// Whether the worst band of the whole or of one gauge is over the upper gate.
    fn is_over(&self, reading: &Reading) -> bool {
        worst_value(reading) > self.changed_above
    }
}

fn has_moved(s: &ResonanceShift) -> bool {
    s.moved == Some(true)
}

/// The shifts that moved by what two readings as fine as the model's own can tell
/// ([`TOLD_ERRORS`]). A model that states no error leaves it to the fit's.
fn moved<'a>(
    reading: &'a Reading,
    stored: &'a [Resonance],
) -> impl Iterator<Item = &'a ResonanceShift> {
    reading.resonance_shifts.iter().filter(|s| {
        let held = stored.iter().find(|r| r.mode == s.mode);
        let error = held.and_then(|r| r.error_hz).unwrap_or(0.0);
        let told = TOLD_ERRORS * std::f64::consts::SQRT_2 * error;
        has_moved(s) && (s.f_after_hz - s.f_before_hz).abs() >= told
    })
}

/// The larger of the whole's worst band and the worst gauge's.
fn worst_value(reading: &Reading) -> f64 {
    let gauge = reading.worst_gauge.as_ref().map_or(0.0, |g| g.value);
    reading.worst_third_octave.value.max(gauge)
}

/// What a reading's verdict was decided on: the number that stands beside the verdict wherever
/// one does, and what says so when the number alone does not.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Decided {
    pub by: DecidedBy,
    /// The larger of the whole's worst band and the worst gauge's, which the gates judge.
    pub value: f64,
    /// The center of that band.
    pub center_hz: f64,
    /// The gauge the value is of; none when it is the whole's.
    pub channel: Option<u32>,
    /// The resonance that moved the most of those that did, when that is what decided.
    pub resonance: Option<Moved>,
    /// The bands that were set aside, which the verdict is not of.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bands_not_judged: Option<Vec<BandNotJudged>>,
}

/// A resonance that moved.
#[derive(Debug, Clone, Copy, PartialEq, Serialize)]
pub struct Moved {
    pub mode: u32,
    pub f_before_hz: f64,
    pub f_after_hz: f64,
    pub shift_percent: f64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum DecidedBy {
    /// The value, against the gates.
    Value,
    /// A resonance came or went, which reads `Changed` at any value.
    Resonance,
    /// A gauge was not judged, so a value under the lower gate reads `Drifted`.
    GaugeNotJudged,
    /// A resonance moved, so a value under the lower gate reads `Drifted`.
    ResonanceMoved,
}

/// What a person looks at before a run goes on, whatever the setup and the verdict: a check that
/// is only compared has these too.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Alarms {
    /// The worst third-octave band, of the whole or of one gauge, is over the upper gate.
    pub over_upper_gate: bool,
    /// A gain on the drives explains the whole change ([`Pattern::CommonGain`]).
    pub common_gain: bool,
    /// The change is at one gauge ([`Pattern::OneGauge`]).
    pub one_gauge: bool,
    /// A resonance came or went, however little it changes the bands.
    pub resonance: bool,
}

impl Alarms {
    pub fn any(&self) -> bool {
        self.over_upper_gate || self.common_gain || self.one_gauge || self.resonance
    }
}

impl Judgment {
    /// What the reading was judged on; none when nothing was read.
    pub fn decided(&self) -> Option<Decided> {
        let r = self.reading.as_ref()?;
        let whole = &r.worst_third_octave;
        let gauge = r.worst_gauge.as_ref().filter(|g| g.value > whole.value);
        let (value, center_hz) =
            gauge.map_or((whole.value, whole.center_hz), |g| (g.value, g.center_hz));
        let unjudged = r.gauges_not_judged.as_ref().is_some_and(|g| !g.is_empty());
        let by = if self.gates.is_over(r) {
            DecidedBy::Value
        } else if came_or_went(r) {
            DecidedBy::Resonance
        } else if value < self.gates.current_below && unjudged {
            DecidedBy::GaugeNotJudged
        } else if self.verdict == Verdict::Drifted && value < self.gates.current_below {
            DecidedBy::ResonanceMoved
        } else {
            DecidedBy::Value
        };
        let moved = r.resonance_shifts.iter().filter(|s| has_moved(s));
        let most = moved.max_by(|a, b| a.shift_percent.abs().total_cmp(&b.shift_percent.abs()));
        Some(Decided {
            by,
            value,
            center_hz,
            channel: gauge.map(|g| g.channel),
            bands_not_judged: r.bands_not_judged.clone(),
            resonance: most
                .filter(|_| by == DecidedBy::ResonanceMoved)
                .map(|s| Moved {
                    mode: s.mode,
                    f_before_hz: s.f_before_hz,
                    f_after_hz: s.f_after_hz,
                    shift_percent: s.shift_percent,
                }),
        })
    }

    /// What a person looks at before the run goes on. They follow from what is recorded, so a
    /// stored entry gives the ones its check did.
    pub fn alarms(&self) -> Alarms {
        let found = |pattern| self.sorting.iter().any(|f| f.pattern == pattern);
        Alarms {
            over_upper_gate: self.reading.as_ref().is_some_and(|r| self.gates.is_over(r)),
            common_gain: found(Pattern::CommonGain),
            one_gauge: found(Pattern::OneGauge),
            resonance: self.reading.as_ref().is_some_and(came_or_went),
        }
    }
}

/// Whether a resonance is in the reading that the model has not, or the other way around.
fn came_or_went(r: &Reading) -> bool {
    !r.resonances_appeared.is_empty() || !r.resonances_gone.is_empty()
}

/// The gates from a setup's own repeatability: the reading of the second opening survey against
/// the first. The lower is 3 times its worst band, held to 0.05 to 0.10, and the upper 7 times,
/// held to 0.10 to 0.20, so a noisy setup cannot widen them past a change that matters. A worst
/// band that is not a finite number gives the default gates.
pub fn gates_from_repeat(repeat: &Reading) -> Gates {
    // Noise is a part of how a setup repeats, so the bands it could make count here.
    let noisy = repeat.bands_not_judged.iter().flatten();
    let noisy = noisy.filter(|b| b.whole).map(|b| b.value);
    let worst = noisy.fold(repeat.worst_third_octave.value, f64::max);
    if !worst.is_finite() {
        return Gates::default();
    }
    Gates {
        current_below: (LOWER_MULTIPLE * worst).clamp(LOWER_RANGE.0, LOWER_RANGE.1),
        changed_above: (UPPER_MULTIPLE * worst).clamp(UPPER_RANGE.0, UPPER_RANGE.1),
        basis: GateBasis::Repeat,
    }
}

/// One thing that changed. Gauges are indices into the input, from 0; modes are the stored
/// table's numbers.
#[derive(Debug, Clone, PartialEq)]
pub struct Finding {
    pub pattern: Pattern,
    pub gauges: Vec<usize>,
    pub modes: Vec<u32>,
    /// Of the gauges or the drive, or of the peak of a resonance whose damping changed.
    pub gain_change_db: Option<f64>,
    /// Whether the gain came with a reversal of sign.
    pub reversed: bool,
    pub delay_change_s: Option<f64>,
}

impl Finding {
    fn new(pattern: Pattern) -> Self {
        Self {
            pattern,
            gauges: Vec::new(),
            modes: Vec::new(),
            gain_change_db: None,
            reversed: false,
            delay_change_s: None,
        }
    }
}

/// How far the change reaches: the narrowest of these that holds all of it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Extent {
    /// No gauge, drive or band reads over the lower gate.
    Nowhere,
    OneGauge {
        gauge: usize,
    },
    OneDrive {
        drive: usize,
    },
    /// Neighboring third-octave bands, three at most, from the first one's nominal center to the
    /// last one's. A resonance near a band's edge changes the band beside it too.
    OneBand {
        first_center_hz: f64,
        last_center_hz: f64,
    },
    /// More than one gauge, one drive and one band.
    Everywhere,
}

/// One gauge read by itself, on the lines where it has a stored response.
#[derive(Debug, Clone, PartialEq)]
pub struct GaugeReading {
    /// Its index in the input.
    pub gauge: usize,
    /// Its worst third-octave band, of those that could be judged.
    pub worst: Option<ThirdOctave>,
    /// The share of all the check's lines it was judged on. Not among them are the lines where
    /// it has no stored response, and the bands that read at or over the lower gate and that
    /// noise alone could have made read so.
    pub judged: f64,
    /// Whether its worst band is a change: at or over the lower gate.
    pub is_change: bool,
    /// Its bands at or over the lower gate that noise alone could make read so, which are among
    /// neither.
    pub set_aside: Vec<SetAside>,
    /// How many bands it has.
    pub bands: usize,
}

impl GaugeReading {
    /// Whether enough of it was judged to say anything of it.
    pub fn is_judged(&self) -> bool {
        self.judged >= MIN_JUDGED
            && self.set_aside.len() as f64 <= MOST_OF_A_GAUGE * self.bands as f64
    }
}

/// A band that could not be judged: at or over the lower gate, and noise alone could make it.
#[derive(Debug, Clone, PartialEq)]
pub struct SetAside {
    pub center_hz: f64,
    pub value: f64,
    pub noise: f64,
    /// The stored resonances in it that the gauge, or for all of them any gauge, sees.
    pub modes: Vec<u32>,
}

/// The outcome of a check.
#[derive(Debug, Clone, PartialEq)]
pub struct Check {
    /// The worse of the whole reading's verdict and each gauge's.
    pub verdict: Verdict,
    /// The verdict there would have been on the model's own setup; `verdict` unless that is
    /// [`Verdict::ComparedOnly`].
    pub if_same: Verdict,
    /// Absent only when no gauge was left to compare, or the averages do not exceed the drives.
    /// Its two members that name gauges by channel are filled in by [`Check::judgment`]; here
    /// they are absent and [`Check::gauges`] has what they are made from.
    pub reading: Option<Reading>,
    /// Each gauge compared, by itself. Empty without a reading.
    pub gauges: Vec<GaugeReading>,
    /// What a person looks at before a run goes on, whatever the setup and the verdict.
    pub alarms: Alarms,
    pub gates: Gates,
    /// What changed. Empty when nothing did.
    pub sorting: Vec<Finding>,
    pub extent: Extent,
    /// The common delay taken out, when one could be fitted.
    pub delay: Option<DelayFit>,
    /// What noise alone would make the worst band read.
    pub worst_band_noise: Option<f64>,
}

impl Check {
    /// Whether a band that was judged, of all gauges together or of one by itself, is over the
    /// lower gate, whatever the verdict: a check that was not judged may still show a change.
    pub fn shows_a_change(&self) -> bool {
        let whole = self.reading.as_ref().zip(self.worst_band_noise);
        whole.is_some_and(|(r, n)| over(r.worst_third_octave.value, n, &self.gates))
            || self.gauges.iter().any(|g| g.is_change)
    }

    /// Names in the reading the bands that single gauges could not be judged in, for one whose
    /// reading is kept without a [`Check::judgment`]. `channels` are the input's gauges.
    pub fn name_bands(&mut self, channels: &[u32]) {
        if let Some(reading) = &mut self.reading {
            let named = name_bands(reading, &self.gauges, |g| Ok::<_, Infallible>(channels[g]));
            let Ok(()) = named;
        }
    }

    /// What a ledger entry keeps of this check. `gauges` and `drives` are the model's rows in the
    /// order of the input the check was given.
    pub fn judgment(
        &self,
        gauges: &[&ChannelRow],
        drives: &[&ChannelRow],
    ) -> Result<Judgment, ModelError> {
        let row = |rows: &[&ChannelRow], at: usize| -> Result<Gauge, ModelError> {
            let row = rows.get(at).ok_or_else(|| {
                ModelError::Unavailable(format!(
                    "the check names row {at}, counted from 0, and {} rows were given",
                    rows.len()
                ))
            })?;
            Ok(Gauge {
                channel: row.channel,
                node: row.node,
                direction: row.direction.clone(),
            })
        };
        let finding = |f: &Finding| -> Result<ledger::Finding, ModelError> {
            let named: Result<Vec<Gauge>, ModelError> =
                f.gauges.iter().map(|&g| row(gauges, g)).collect();
            Ok(ledger::Finding {
                pattern: f.pattern,
                gauges: Some(named?).filter(|g| !g.is_empty()),
                modes: Some(f.modes.clone()).filter(|m| !m.is_empty()),
                gain_change_db: f.gain_change_db,
                delay_change_s: f.delay_change_s,
                note: f.reversed.then(|| "The sign is reversed".into()),
            })
        };
        let extent = match self.extent {
            Extent::Nowhere => ledger::Extent::Nowhere,
            Extent::OneGauge { gauge } => ledger::Extent::OneGauge {
                gauge: row(gauges, gauge)?,
            },
            Extent::OneDrive { drive } => ledger::Extent::OneDrive {
                drive: row(drives, drive)?.channel,
            },
            Extent::OneBand {
                first_center_hz,
                last_center_hz,
            } => ledger::Extent::OneBand {
                first_center_hz,
                last_center_hz,
            },
            Extent::Everywhere => ledger::Extent::Everywhere,
        };
        let mut reading = self.reading.clone();
        if let Some(reading) = &mut reading {
            let channel = |g: usize| row(gauges, g).map(|g| g.channel);
            name_gauges(reading, &self.gauges, channel)?;
        }
        Ok(Judgment {
            reading,
            gates: self.gates,
            verdict: self.verdict,
            sorting: self.sorting.iter().map(finding).collect::<Result<_, _>>()?,
            // Nothing was compared without a reading, so nothing is said of where.
            extent: self.reading.is_some().then_some(extent),
            worst_band_noise: self.worst_band_noise,
        })
    }
}

/// Puts what the gauges read by themselves into the reading, each named by `channel`.
fn name_gauges<E>(
    reading: &mut Reading,
    gauges: &[GaugeReading],
    channel: impl Fn(usize) -> Result<u32, E>,
) -> Result<(), E> {
    let value = |g: &GaugeReading| g.worst.as_ref().map(|w| w.value);
    let worst = gauges
        .iter()
        .filter(|g| g.worst.is_some())
        .max_by(|a, b| value(a).partial_cmp(&value(b)).unwrap_or(Ordering::Equal));
    if let Some((g, worst)) = worst.and_then(|g| Some((g, g.worst.as_ref()?))) {
        reading.worst_gauge = Some(WorstGauge {
            channel: channel(g.gauge)?,
            center_hz: worst.center_hz,
            value: worst.value,
        });
    }
    let not_judged = gauges.iter().filter(|g| !g.is_judged());
    let not_judged: Vec<u32> = not_judged
        .map(|g| channel(g.gauge))
        .collect::<Result<_, _>>()?;
    reading.gauges_not_judged = Some(not_judged).filter(|g| !g.is_empty());
    name_bands(reading, gauges, channel)
}

/// Puts the bands the gauges could not be judged in beside the ones of all of them that are
/// there.
fn name_bands<E>(
    reading: &mut Reading,
    gauges: &[GaugeReading],
    channel: impl Fn(usize) -> Result<u32, E>,
) -> Result<(), E> {
    let mut bands = reading.bands_not_judged.take().unwrap_or_default();
    for g in gauges {
        for b in &g.set_aside {
            let at = bands.iter().position(|x| x.center_hz == b.center_hz);
            let at = at.unwrap_or_else(|| {
                bands.push(BandNotJudged {
                    whole: false,
                    ..b.named()
                });
                bands.len() - 1
            });
            let into = &mut bands[at];
            if !into.whole && b.value > into.value {
                (into.value, into.noise) = (b.value, b.noise);
            }
            into.gauges.get_or_insert_default().push(channel(g.gauge)?);
            for m in &b.modes {
                let modes = into.modes.get_or_insert_default();
                if !modes.contains(m) {
                    modes.push(*m);
                }
            }
        }
    }
    bands.sort_by(|a, b| a.center_hz.total_cmp(&b.center_hz));
    reading.bands_not_judged = Some(bands).filter(|b| !b.is_empty());
    Ok(())
}

impl SetAside {
    /// As a reading names it, of all gauges together.
    fn named(&self) -> BandNotJudged {
        BandNotJudged {
            center_hz: self.center_hz,
            value: self.value,
            noise: self.noise,
            whole: true,
            gauges: None,
            modes: Some(self.modes.clone()).filter(|m| !m.is_empty()),
        }
    }
}

/// What each gauge's response is divided by before a check, so that gauges in different units
/// count alike: 1 for every gauge when the rows have one unit, and otherwise the root mean square
/// of the stored response's elements over the gauges with that gauge's unit, every drive and every
/// line that is a number. `stored` is `[line, gauge, drive]`, `gauges` its rows. The scale comes
/// from the stored response alone, so it is the same for every check of one model.
pub fn unit_scales(
    gauges: &[&ChannelRow],
    drives: usize,
    stored: &[Complex64],
) -> Result<Vec<f64>, CheckError> {
    if gauges.is_empty() || drives == 0 || stored.is_empty() {
        return Err(CheckError::Empty);
    }
    let per_line = gauges.len() * drives;
    if !stored.len().is_multiple_of(per_line) {
        return Err(CheckError::Shape {
            what: "stored",
            expected: stored.len().next_multiple_of(per_line),
            found: stored.len(),
        });
    }
    if gauges.iter().all(|r| r.units == gauges[0].units) {
        return Ok(vec![1.0; gauges.len()]);
    }
    let size = |row: &&ChannelRow| {
        let (mut sum, mut count) = (0.0, 0usize);
        for line in stored.chunks_exact(per_line) {
            for (h, r) in line.chunks_exact(drives).zip(gauges) {
                if r.units == row.units && h.iter().all(|x| x.is_finite()) {
                    sum += h.iter().map(|x| x.norm_sqr()).sum::<f64>();
                    count += drives;
                }
            }
        }
        let rms = (sum / count.max(1) as f64).sqrt();
        if rms > 0.0 {
            rms
        } else {
            1.0
        }
    };
    Ok(gauges.iter().map(size).collect())
}

/// A response, `[line, gauge, drive]`, with each gauge's divided by its scale from
/// [`unit_scales`]. The stored and the measured response take the same scales; coherence has no
/// unit and takes none.
pub fn scaled(response: &[Complex64], drives: usize, scales: &[f64]) -> Vec<Complex64> {
    response
        .iter()
        .enumerate()
        .map(|(at, h)| h / scales[at / drives % scales.len()])
        .collect()
}

/// Compares the burst's response with the stored one.
pub fn check(input: &CheckInput<'_>) -> Result<Check, CheckError> {
    validate(input)?;
    let (gauges, drives) = (input.gauges, input.drives);

    let mut faults = Vec::new();
    let mut used = Vec::with_capacity(gauges);
    let mut lost = Vec::new();
    for g in 0..gauges {
        let condition = input.conditions.map_or(GaugeCondition::Ok, |c| c[g]);
        match condition {
            GaugeCondition::LeftOut => continue,
            GaugeCondition::Missing => {
                faults.push(gauge_fault(Pattern::GaugeMissing, g));
                continue;
            }
            GaugeCondition::Saturated => {
                faults.push(gauge_fault(Pattern::GaugeSaturated, g));
                continue;
            }
            GaugeCondition::Ok => {}
        }
        if is_dead(input, g) {
            faults.push(gauge_fault(Pattern::GaugeMissing, g));
        } else if lost_coherence(input, g) {
            lost.push(g);
        } else {
            used.push(g);
        }
    }
    // Coherence gone on every gauge is a burst too weak to read; on some, those gauges.
    let burst_lost = used.is_empty() && !lost.is_empty();
    if burst_lost {
        used = std::mem::take(&mut lost);
    }
    for &g in &lost {
        faults.push(gauge_fault(Pattern::CoherenceLost, g));
    }

    let averages = input.burst.averages;
    let burst_short = averages < MIN_AVERAGES || averages < MIN_AVERAGES_PER_DRIVE * drives as f64;
    let unread = |sorting: Vec<Finding>| {
        let verdict = if sorting.is_empty() {
            Verdict::NotJudgedBurst
        } else {
            Verdict::NotJudgedSetup
        };
        Check {
            verdict,
            if_same: verdict,
            reading: None,
            gauges: Vec::new(),
            alarms: Alarms::default(),
            gates: input.gates,
            sorting,
            extent: Extent::Nowhere,
            delay: None,
            worst_band_noise: None,
        }
    };
    if used.is_empty() && faults.is_empty() {
        return Err(CheckError::NothingToCompare);
    }
    if used.is_empty() || averages <= drives as f64 {
        return Ok(unread(faults));
    }

    let mut pair = Pair::new(input, used);
    if pair.lines.is_empty() {
        return Err(CheckError::NothingToCompare);
    }
    let (delay, delay_error_s) = pair.align().unzip();
    let bands = third_octaves(input.freqs_hz, &pair.lines);
    let whole = pair.change(&pair.used, None);
    let (worst, noise, set_aside) = pair.judged_bands(&bands, &whole);
    let own = pair.used.iter().map(|&g| pair.gauge_reading(g, None));
    let own: Vec<GaugeReading> = own.collect();
    let changed: Vec<usize> = own
        .iter()
        .filter(|g| g.is_change)
        .map(|g| g.gauge)
        .collect();
    let extent = extent_of(&pair, &bands, &whole, &changed);
    // A resonance is known by its shape over the gauges, so one gauge's gain or sign would hide
    // every one of them. Where that gain explains the change, it is taken out first.
    let gauge_gain = match extent {
        Extent::OneGauge { gauge } => pair.explaining_gain(gauge).map(|gain| (gauge, gain)),
        _ => None,
    };
    let resonances = match gauge_gain {
        Some((gauge, gain)) => Resonances {
            gauge_gain,
            ..compare_resonances(&pair.without_gain(gauge, gain))
        },
        None => compare_resonances(&pair),
    };
    let reading = Reading {
        method: METHOD.into(),
        whole_band_median: median_of(whole.iter().map(|c| c.ratio)),
        worst_third_octave: worst.clone(),
        significant_line_fraction: whole.iter().filter(|c| c.significant).count() as f64
            / whole.len() as f64,
        resonance_shifts: resonances.shifts.iter().map(Shift::reading).collect(),
        resonances_appeared: resonances.appeared.clone(),
        resonances_gone: resonances.gone.clone(),
        worst_gauge: None,
        gauges_not_judged: None,
        bands_not_judged: Some(set_aside.iter().map(SetAside::named).collect())
            .filter(|b: &Vec<BandNotJudged>| !b.is_empty()),
    };

    let is_change = over(worst.value, noise, &input.gates);
    let has_fault = !faults.is_empty();
    let mut sorting = faults;
    sort_change(
        &pair,
        &bands,
        &resonances,
        extent,
        delay.zip(delay_error_s),
        is_change,
        &mut sorting,
    );
    let input_gain = sorting.iter().any(|f| f.pattern == Pattern::CommonGain);
    if sorting.is_empty() && (is_change || !changed.is_empty()) {
        sorting.push(Finding {
            gauges: if is_change {
                Vec::new()
            } else {
                changed.clone()
            },
            ..Finding::new(Pattern::Unsorted)
        });
    }
    // The gates judge the same figures a ledger entry holds; any number tells the gauges apart.
    let mut judged_reading = reading.clone();
    let numbered = name_gauges(&mut judged_reading, &own, |g| Ok::<_, Infallible>(g as u32));
    let Ok(()) = numbered;
    let judged = input.gates.judge_against(&judged_reading, input.resonances);
    let came_or_went = came_or_went(&judged_reading);
    // What was set aside may hide a change: where a resonance would show it, or where too much of
    // the range is gone. A model that names no resonances cannot say that a band holds none. A
    // small change in the bands that are left says nothing of the hidden one, so only a reading of
    // changed stands. With no band left, the worst of all is in the reading and is not judged.
    let is_over = |value: f64| value > input.gates.changed_above;
    let gauge = judged_reading.worst_gauge.as_ref();
    let reads_changed = came_or_went
        || (is_change && is_over(worst.value))
        || gauge.is_some_and(|g| is_over(g.value));
    let mut hidden = set_aside
        .iter()
        .chain(own.iter().flat_map(|g| &g.set_aside));
    let too_many = set_aside.len() as f64 > MOST_SET_ASIDE * bands.len() as f64;
    let no_table = input.resonances.is_empty() && !set_aside.is_empty();
    let in_noise = (too_many || no_table || hidden.any(|b| !b.modes.is_empty())) && !reads_changed;
    if !in_noise {
        let not_judged = own.iter().filter(|g| !g.is_judged());
        sorting.extend(not_judged.map(|g| gauge_fault(Pattern::GaugeNotJudged, g.gauge)));
    }

    let unusable = has_fault || burst_lost || burst_short;
    let if_same = if has_fault {
        Verdict::NotJudgedSetup
    } else if burst_lost || burst_short {
        Verdict::NotJudgedBurst
    } else if input_gain {
        Verdict::NotJudgedSetup
    } else if in_noise {
        Verdict::NotJudgedBurst
    } else {
        judged
    };
    let verdict = if input.setup == SetupState::Same || unusable {
        if_same
    } else {
        Verdict::ComparedOnly
    };
    let alarms = Alarms {
        over_upper_gate: input.gates.is_over(&judged_reading),
        common_gain: input_gain,
        one_gauge: sorting.iter().any(|f| f.pattern == Pattern::OneGauge),
        resonance: came_or_went,
    };
    Ok(Check {
        verdict,
        if_same,
        reading: Some(reading),
        gauges: own,
        alarms,
        gates: input.gates,
        sorting,
        extent,
        delay,
        worst_band_noise: Some(noise),
    })
}

fn validate(input: &CheckInput<'_>) -> Result<(), CheckError> {
    let (gauges, drives, lines) = (input.gauges, input.drives, input.freqs_hz.len());
    if gauges == 0 || drives == 0 || lines == 0 {
        return Err(CheckError::Empty);
    }
    let shape = |what, found: usize, factors: &[usize]| {
        let expected = factors
            .iter()
            .try_fold(lines, |n, k| n.checked_mul(*k))
            .unwrap_or(usize::MAX);
        if found == expected {
            Ok(())
        } else {
            Err(CheckError::Shape {
                what,
                expected,
                found,
            })
        }
    };
    shape("stored", input.stored.len(), &[gauges, drives])?;
    shape("measured", input.measured.len(), &[gauges, drives])?;
    shape("coherence", input.burst.coherence.len(), &[gauges])?;
    if let Some(u) = input.stored_uncertainty {
        shape("stored coherence", u.coherence.len(), &[gauges])?;
        if !(u.averages.is_finite() && u.averages > drives as f64) {
            return Err(CheckError::Value {
                what: "stored averages",
                index: 0,
            });
        }
    }
    if let Some(d) = input.directions {
        shape("measured directions", d.measured.len(), &[drives])?;
        if let Some(v) = d.vectors {
            shape("direction vectors", v.len(), &[drives, drives])?;
            for (line, v) in v.chunks_exact(drives * drives).enumerate() {
                if !is_orthonormal(v, drives) {
                    return Err(CheckError::Value {
                        what: "direction vectors",
                        index: line * drives * drives,
                    });
                }
            }
        }
    }
    if let Some(c) = input.conditions {
        if c.len() != gauges {
            return Err(CheckError::Shape {
                what: "gauge conditions",
                expected: gauges,
                found: c.len(),
            });
        }
    }
    let mut last = 0.0;
    for (line, &f) in input.freqs_hz.iter().enumerate() {
        if !(f.is_finite() && f > last) {
            return Err(CheckError::Grid { line });
        }
        last = f;
    }
    let value = |what, index| Err(CheckError::Value { what, index });
    if let Some(index) = input.stored.iter().position(|h| !h.is_finite()) {
        return value("stored", index);
    }
    if !(input.burst.averages.is_finite() && input.burst.averages > 0.0) {
        return value("averages", 0);
    }
    if !(input.sample_s.is_finite() && input.sample_s > 0.0) {
        return value("sample time", 0);
    }
    let bad = |r: &Resonance| {
        let ok = r.f_hz.is_finite()
            && r.f_hz > 0.0
            && r.damping_ratio.is_finite()
            && r.damping_ratio > 0.0;
        !ok
    };
    if let Some(index) = input.resonances.iter().position(bad) {
        return value("resonances", index);
    }
    let g = &input.gates;
    let gates_ok =
        g.current_below > 0.0 && g.changed_above.is_finite() && g.changed_above >= g.current_below;
    if !gates_ok {
        return value("gates", 0);
    }
    Ok(())
}

fn is_orthonormal(v: &[Complex64], drives: usize) -> bool {
    (0..drives).all(|a| {
        (a..drives).all(|b| {
            let dot: Complex64 = (0..drives)
                .map(|k| v[k * drives + a].conj() * v[k * drives + b])
                .sum();
            let want = if a == b { 1.0 } else { 0.0 };
            (dot - want).norm() < 1e-6
        })
    })
}

fn gauge_fault(pattern: Pattern, gauge: usize) -> Finding {
    Finding {
        gauges: vec![gauge],
        ..Finding::new(pattern)
    }
}

/// A row that is not all numbers, or is zero throughout where the stored one is not.
fn is_dead(input: &CheckInput<'_>, gauge: usize) -> bool {
    let row = |h: &'_ [Complex64], line: usize, d: usize| {
        h[(line * input.gauges + gauge) * input.drives + d]
    };
    let mut zero = true;
    let mut stored_zero = true;
    for line in 0..input.freqs_hz.len() {
        for d in 0..input.drives {
            let m = row(input.measured, line, d);
            if !m.is_finite() {
                return true;
            }
            zero &= m.norm_sqr() == 0.0;
            stored_zero &= row(input.stored, line, d).norm_sqr() == 0.0;
        }
    }
    zero && !stored_zero
}

/// Whether a gauge's median coherence is under the floor and was not already when it was stored.
fn lost_coherence(input: &CheckInput<'_>, gauge: usize) -> bool {
    let low = |u: &Uncertainty<'_>| {
        let column = u.coherence.iter().skip(gauge).step_by(input.gauges);
        median_of(column.map(|&c| if c.is_finite() { c } else { 0.0 })) < COHERENCE_FLOOR
    };
    low(&input.burst) && !input.stored_uncertainty.as_ref().is_some_and(low)
}

/// Whether a value is a change: at or over the lower gate, and more than noise makes.
fn over(value: f64, noise: f64, gates: &Gates) -> bool {
    value >= gates.current_below && value >= NOISE_MARGIN * noise
}

/// One line's change, with what noise alone would read there.
#[derive(Clone, Copy)]
struct Change {
    ratio: f64,
    noise: f64,
    significant: bool,
}

/// The two responses, the measured one with the common delay taken out.
#[derive(Clone)]
struct Pair<'a> {
    input: &'a CheckInput<'a>,
    /// The gauges compared.
    used: Vec<usize>,
    /// The lines compared.
    lines: Vec<usize>,
    /// Directions measured on each line of the grid.
    counts: Vec<usize>,
    measured: Vec<Complex64>,
    /// Both responses in the measured directions, zero in the others.
    stored_seen: Vec<Complex64>,
    measured_seen: Vec<Complex64>,
}

impl<'a> Pair<'a> {
    fn new(input: &'a CheckInput<'a>, used: Vec<usize>) -> Self {
        let lines = input.freqs_hz.len();
        let counts: Vec<usize> = (0..lines)
            .map(|b| {
                (0..input.drives)
                    .filter(|&j| is_measured(input, b, j))
                    .count()
            })
            .collect();
        // A gauge that is not compared may hold values that are not numbers.
        let mut measured = input.measured.to_vec();
        for (at, h) in measured.iter_mut().enumerate() {
            if !used.contains(&(at / input.drives % input.gauges)) {
                *h = Complex64::default();
            }
        }
        let mut pair = Self {
            stored_seen: in_directions(input, input.stored),
            measured_seen: in_directions(input, &measured),
            input,
            used,
            lines: Vec::new(),
            counts,
            measured,
        };
        pair.lines = (0..lines)
            .filter(|&b| {
                pair.used
                    .iter()
                    .any(|&g| pair.power(&pair.stored_seen, b, g) > 0.0)
            })
            .collect();
        pair
    }

    fn row<'h>(&self, h: &'h [Complex64], line: usize, gauge: usize) -> &'h [Complex64] {
        let at = (line * self.input.gauges + gauge) * self.input.drives;
        &h[at..at + self.input.drives]
    }

    fn power(&self, h: &[Complex64], line: usize, gauge: usize) -> f64 {
        self.row(h, line, gauge).iter().map(|x| x.norm_sqr()).sum()
    }

    /// Fits the common delay, with its standard error, and takes it out of the measured response.
    fn align(&mut self) -> Option<(DelayFit, f64)> {
        let freqs = self.input.freqs_hz;
        let spacing = freqs
            .windows(2)
            .map(|w| w[1] - w[0])
            .fold(f64::INFINITY, f64::min);
        let fit_without = |out: Option<usize>| {
            let line = |&b: &usize| {
                let gauges = self.used.iter().filter(|g| Some(**g) != out);
                let both = gauges.flat_map(|&g| {
                    let s = self.row(&self.stored_seen, b, g);
                    s.iter().zip(self.row(&self.measured_seen, b, g))
                });
                Some((freqs[b], delay::term(both)?))
            };
            let lines: Vec<(f64, Complex64)> = self.lines.iter().filter_map(line).collect();
            let fit = delay::search(&lines, delay::limit_s(spacing))?;
            Some((fit, delay::error_s(&lines, fit.fitted_s)))
        };
        let mut fit = fit_without(None)?;
        // One gauge turned round can cancel the rest, and a delay is then found that is no
        // gauge's and shows every one of them as changed.
        if fit.0.strength < ONE_DELAY && self.used.len() > 1 {
            let rest = self.used.iter().filter_map(|&g| fit_without(Some(g)));
            let best = rest.max_by(|a, b| a.0.strength.total_cmp(&b.0.strength));
            if let Some(best) = best.filter(|b| b.0.strength >= ONE_DELAY) {
                fit = best;
            }
        }
        let per_line = self.input.gauges * self.input.drives;
        for h in [&mut self.measured, &mut self.measured_seen] {
            for (row, f) in h.chunks_exact_mut(per_line).zip(freqs) {
                let turn = Complex64::from_polar(1.0, 2.0 * PI * f * fit.0.fitted_s);
                row.iter_mut().for_each(|x| *x *= turn);
            }
        }
        Some(fit)
    }

    /// The expected `|dH_i|^2` of a gauge's row over the measured directions, from both
    /// responses' errors (the module's noise formula).
    fn noise_power(&self, line: usize, gauge: usize) -> f64 {
        self.noise_of(Side::Measured, line, gauge) + self.noise_of(Side::Stored, line, gauge)
    }

    /// One response's share of [`Self::noise_power`].
    fn noise_of(&self, side: Side, line: usize, gauge: usize) -> f64 {
        let burst = &self.input.burst;
        let (u, h) = match side {
            Side::Stored => (
                self.input.stored_uncertainty.as_ref().unwrap_or(burst),
                &self.stored_seen,
            ),
            Side::Measured => (burst, &self.measured_seen),
        };
        let c = u.coherence[line * self.input.gauges + gauge];
        // A coherence of zero has no bound on its error; this one is far past any gate.
        let c = if c.is_finite() {
            c.clamp(1e-6, 1.0)
        } else {
            1e-6
        };
        let drives = self.input.drives as f64;
        let relative = self.counts[line] as f64 * (1.0 - c) / ((u.averages - drives) * c);
        relative * self.power(h, line, gauge)
    }

    /// Each compared line's change over some of the gauges, with `gains` (one per drive, or one
    /// for all) divided out of the measured response first.
    fn change(&self, gauges: &[usize], gains: Option<&[f64]>) -> Vec<Change> {
        let one = |&b: &usize| self.change_at(b, gauges, gains);
        self.lines.iter().map(one).collect()
    }

    fn change_at(&self, b: usize, gauges: &[usize], gains: Option<&[f64]>) -> Change {
        let (mut d2, mut s2, mut n1, mut n2) = (0.0, 0.0, 0.0, 0.0);
        for &g in gauges {
            let s = self.row(&self.stored_seen, b, g);
            let m = self.row(&self.measured_seen, b, g);
            for (j, (s, m)) in s.iter().zip(m).enumerate() {
                let gain = gains.map_or(1.0, |k| k[j]);
                d2 += (m / gain - s).norm_sqr();
                s2 += s.norm_sqr();
            }
            let n = self.noise_power(b, g);
            n1 += n;
            n2 += n * n;
        }
        if s2 == 0.0 {
            return Change {
                ratio: 0.0,
                noise: 0.0,
                significant: false,
            };
        }
        let limit = if n2 > 0.0 {
            n1 * chi_square_limit(2.0 * self.counts[b] as f64 * n1 * n1 / n2)
        } else {
            // Rounding in the delay's removal is not a change.
            1e-12 * s2
        };
        Change {
            ratio: (d2 / s2).sqrt(),
            noise: (n1 / s2).sqrt(),
            significant: d2 > limit,
        }
    }

    /// One gauge by itself, on its own lines and in third-octave bands of those, with `gains`
    /// divided out of the measured response first.
    fn gauge_reading(&self, gauge: usize, gains: Option<&[f64]>) -> GaugeReading {
        let own = |b: &usize| self.power(&self.stored_seen, *b, gauge) > 0.0;
        let lines: Vec<usize> = self.lines.iter().copied().filter(own).collect();
        let change: Vec<Change> = lines
            .iter()
            .map(|&b| self.change_at(b, &[gauge], gains))
            .collect();
        let gates = &self.input.gates;
        let mut read = GaugeReading {
            gauge,
            worst: None,
            judged: 0.0,
            is_change: false,
            set_aside: Vec::new(),
            bands: 0,
        };
        let mut judged = 0;
        for band in third_octaves(self.input.freqs_hz, &lines) {
            let Some((value, noise)) = band_median(&band, |at| Some(change[at])) else {
                continue;
            };
            read.bands += 1;
            let is_change = over(value, noise, gates);
            if value >= gates.current_below && !is_change {
                read.set_aside.push(SetAside {
                    center_hz: band.center_hz,
                    value,
                    noise,
                    modes: self.seen_in(&band, gauge),
                });
                continue;
            }
            judged += band.lines.len();
            read.is_change |= is_change;
            if read.worst.as_ref().is_none_or(|w| value > w.value) {
                read.worst = Some(ThirdOctave {
                    center_hz: band.center_hz,
                    value,
                });
            }
        }
        read.judged = judged as f64 / self.input.freqs_hz.len() as f64;
        read
    }

    /// The worst band of those that can be judged, what noise reads in it, and the ones that
    /// cannot. With none left, the worst of all.
    fn judged_bands(&self, bands: &[Band], change: &[Change]) -> (ThirdOctave, f64, Vec<SetAside>) {
        let gates = &self.input.gates;
        let (mut left, mut aside) = (Vec::new(), Vec::new());
        for band in bands {
            let read = band_median(band, |at| Some(change[at]));
            let (value, noise) = read.unwrap_or((0.0, 0.0));
            if value < gates.current_below || over(value, noise, gates) {
                left.push(band.clone());
                continue;
            }
            let near = self.modes_near(band).map(|r| r.mode);
            aside.push(SetAside {
                center_hz: band.center_hz,
                value,
                noise,
                modes: near.collect(),
            });
        }
        let judged = if left.is_empty() { bands } else { &left };
        let (worst, noise) = worst_band(judged, change);
        (worst, noise, aside)
    }

    /// The stored resonances in this band, or within a half-power bandwidth of its edges.
    fn modes_near(&self, band: &Band) -> impl Iterator<Item = &Resonance> {
        let (low, high) = band.edges_hz;
        self.input.resonances.iter().filter(move |r| {
            let reach = 2.0 * r.damping_ratio * r.f_hz;
            r.f_hz >= low - reach && r.f_hz <= high + reach
        })
    }

    /// Those of them that a gauge sees.
    fn seen_in(&self, band: &Band, gauge: usize) -> Vec<u32> {
        let freqs = self.input.freqs_hz;
        let sees = |r: &&Resonance| {
            let half = r.damping_ratio * r.f_hz;
            let off = |&&b: &&usize| (freqs[b] - r.f_hz).abs();
            let mut at: Vec<usize> = (self.lines.iter())
                .filter(|b| off(b) <= half)
                .copied()
                .collect();
            if at.is_empty() {
                at.extend(self.lines.iter().min_by(|a, b| off(a).total_cmp(&off(b))));
            }
            let size = |g: usize| -> f64 {
                at.iter()
                    .map(|&b| self.power(&self.stored_seen, b, g))
                    .sum()
            };
            let most = self.used.iter().map(|&g| size(g)).fold(0.0, f64::max);
            size(gauge) >= SEES * SEES * most
        };
        let near = self.modes_near(band).filter(sees);
        near.map(|r| r.mode).collect()
    }

    /// Whether the burst measured a drive's own column on a line.
    fn drive_seen(&self, line: usize, drive: usize) -> bool {
        match self.input.directions {
            Some(Directions {
                vectors: Some(_), ..
            }) => self.counts[line] == self.input.drives,
            _ => is_measured(self.input, line, drive),
        }
    }

    /// Each compared line's change in one drive's column. A line that did not measure the drive
    /// is `None`.
    fn drive_change(&self, drive: usize) -> Vec<Option<Change>> {
        let one = |&b: &usize| {
            if !self.drive_seen(b, drive) {
                return None;
            }
            let (mut d2, mut s2, mut n) = (0.0, 0.0, 0.0);
            for &g in &self.used {
                let s = self.row(self.input.stored, b, g)[drive];
                d2 += (self.row(&self.measured, b, g)[drive] - s).norm_sqr();
                s2 += s.norm_sqr();
                n += self.noise_power(b, g) / self.counts[b] as f64;
            }
            (s2 > 0.0).then(|| Change {
                ratio: (d2 / s2).sqrt(),
                noise: (n / s2).sqrt(),
                significant: false,
            })
        };
        self.lines.iter().map(one).collect()
    }

    /// The median over the lines of the real gain that best carries the stored values `pick`
    /// gives to the measured ones. `None` when no line has any.
    fn gain(&self, pick: impl Fn(usize) -> Option<(Complex64, f64)>) -> Option<f64> {
        let gains: Vec<f64> = self
            .lines
            .iter()
            .filter_map(|&b| pick(b))
            .filter(|(_, s2)| *s2 > 0.0)
            .map(|(c, s2)| c.re / s2)
            .collect();
        (!gains.is_empty()).then(|| median_of(gains.into_iter()))
    }

    fn gauge_gain(&self, gauge: usize) -> Option<f64> {
        self.gain(|b| {
            let s = self.row(&self.stored_seen, b, gauge);
            let m = self.row(&self.measured_seen, b, gauge);
            Some((dot(s, m), self.power(&self.stored_seen, b, gauge)))
        })
    }

    /// One gauge's gain, when it explains that gauge's whole change.
    fn explaining_gain(&self, gauge: usize) -> Option<f64> {
        let gain = self.gauge_gain(gauge).filter(|g| g.abs() > 1e-6)?;
        let gains = vec![gain; self.input.drives];
        (!self.gauge_reading(gauge, Some(&gains)).is_change).then_some(gain)
    }

    /// The same two responses with one gauge's gain taken out of the measured one.
    fn without_gain(&self, gauge: usize, gain: f64) -> Self {
        let mut pair = self.clone();
        let (gauges, drives) = (self.input.gauges, self.input.drives);
        for h in [&mut pair.measured, &mut pair.measured_seen] {
            let rows = h.chunks_exact_mut(drives).skip(gauge).step_by(gauges);
            rows.flatten().for_each(|x| *x /= gain);
        }
        pair
    }

    /// One gain for each drive. Directions that mix drives and were not all measured cannot
    /// tell the drives apart, and give one gain for all.
    fn drive_gains(&self) -> Option<Vec<f64>> {
        let drives = self.input.drives;
        let mixed = self.input.directions.is_some_and(|d| d.vectors.is_some());
        if mixed && self.lines.iter().any(|&b| self.counts[b] < drives) {
            let all = self.gain(|b| {
                let pairs = self.used.iter().map(|&g| {
                    let s = self.row(&self.stored_seen, b, g);
                    let c = dot(s, self.row(&self.measured_seen, b, g));
                    (c, self.power(&self.stored_seen, b, g))
                });
                Some(pairs.fold((Complex64::default(), 0.0), |a, x| (a.0 + x.0, a.1 + x.1)))
            })?;
            return Some(vec![all; drives]);
        }
        let one = |j: usize| {
            // A drive the burst did not measure has no gain to take out.
            if !self.lines.iter().any(|&b| self.drive_seen(b, j)) {
                return Some(1.0);
            }
            self.gain(|b| {
                self.drive_seen(b, j).then(|| {
                    self.used.iter().fold((Complex64::default(), 0.0), |a, &g| {
                        let s = self.row(self.input.stored, b, g)[j];
                        let m = self.row(&self.measured, b, g)[j];
                        (a.0 + s.conj() * m, a.1 + s.norm_sqr())
                    })
                })
            })
        };
        (0..drives).map(one).collect()
    }
}

fn is_measured(input: &CheckInput<'_>, line: usize, direction: usize) -> bool {
    input
        .directions
        .is_none_or(|d| d.measured[line * input.drives + direction])
}

/// A response in the measured directions, `H v_j` in column `j`, and zero in the others.
fn in_directions(input: &CheckInput<'_>, h: &[Complex64]) -> Vec<Complex64> {
    let drives = input.drives;
    let vectors = input.directions.and_then(|d| d.vectors);
    let mut out = vec![Complex64::default(); h.len()];
    for (r, (row, out)) in h
        .chunks_exact(drives)
        .zip(out.chunks_exact_mut(drives))
        .enumerate()
    {
        let line = r / input.gauges;
        for (j, out) in out.iter_mut().enumerate() {
            if !is_measured(input, line, j) {
                continue;
            }
            *out = match vectors {
                None => row[j],
                Some(v) => (0..drives)
                    .map(|k| row[k] * v[(line * drives + k) * drives + j])
                    .sum(),
            };
        }
    }
    out
}

fn dot(a: &[Complex64], b: &[Complex64]) -> Complex64 {
    a.iter().zip(b).map(|(a, b)| a.conj() * b).sum()
}

/// The median; the mean of the middle two of an even count, and 0 of none.
fn median_of(values: impl Iterator<Item = f64>) -> f64 {
    let mut v: Vec<f64> = values.collect();
    if v.is_empty() {
        return 0.0;
    }
    v.sort_unstable_by(f64::total_cmp);
    let mid = v.len() / 2;
    if v.len() % 2 == 1 {
        v[mid]
    } else {
        0.5 * (v[mid - 1] + v[mid])
    }
}

/// The 99th percentile of chi-square over its degrees of freedom, by Wilson and Hilferty's cube
/// root.
fn chi_square_limit(degrees: f64) -> f64 {
    let v = 2.0 / (9.0 * degrees);
    (1.0 - v + SIGNIFICANCE_Z * v.sqrt()).powi(3)
}

/// A third-octave band: its nominal center, its edges and its places in the list of compared
/// lines.
#[derive(Clone)]
struct Band {
    center_hz: f64,
    edges_hz: (f64, f64),
    lines: std::ops::Range<usize>,
}

/// The base-ten third-octave bands over the compared lines: exact centers `10^(k/10)`, edges
/// `10^((k -+ 1/2)/10)`. A band short of lines joins the next one up, and the last the one below,
/// so every line is in a band and no band's median rests on one or two. A band's lower edge is the
/// upper one of the band below, so every frequency between the lines is in a band too.
fn third_octaves(freqs: &[f64], lines: &[usize]) -> Vec<Band> {
    let number = |f: f64| (10.0 * f.log10() + 0.5 + 1e-9).floor() as i32;
    let edge = |k: i32| 10f64.powf((f64::from(k) - 0.5) / 10.0);
    let mut bands: Vec<Band> = Vec::new();
    let mut start = 0;
    for at in 0..lines.len() {
        let k = number(freqs[lines[at]]);
        let ends = at + 1 == lines.len() || number(freqs[lines[at + 1]]) != k;
        if !ends {
            continue;
        }
        if at + 1 - start >= MIN_BAND_LINES || (at + 1 == lines.len() && bands.is_empty()) {
            let below = bands.last().map(|b| b.edges_hz.1);
            let low = below.unwrap_or_else(|| edge(number(freqs[lines[start]])));
            bands.push(Band {
                center_hz: nominal_center(k),
                edges_hz: (low, edge(k + 1)),
                lines: start..at + 1,
            });
            start = at + 1;
        }
    }
    if let Some(last) = bands.last_mut() {
        last.lines.end = lines.len();
        last.edges_hz.1 = edge(number(freqs[lines[lines.len() - 1]]) + 1);
    }
    bands
}

/// The nominal center of third-octave band `k`, whose exact center is `10^(k/10)` Hz.
fn nominal_center(k: i32) -> f64 {
    const NOMINAL: [f64; 10] = [1.0, 1.25, 1.6, 2.0, 2.5, 3.15, 4.0, 5.0, 6.3, 8.0];
    let decade = k.div_euclid(10);
    let n = NOMINAL[k.rem_euclid(10) as usize];
    // Dividing by a whole power keeps 0.8 and 31.5 the nearest doubles to themselves.
    if decade >= 0 {
        (n * 100.0).round() * 10f64.powi(decade) / 100.0
    } else {
        n / 10f64.powi(-decade)
    }
}

/// The band with the largest median change, and the median of what noise reads in it.
fn worst_band(bands: &[Band], change: &[Change]) -> (ThirdOctave, f64) {
    let mut worst = ThirdOctave {
        center_hz: bands.first().map_or(0.0, |b| b.center_hz),
        value: -1.0,
    };
    let mut noise = 0.0;
    for band in bands {
        let (value, n) = band_median(band, |at| Some(change[at])).unwrap_or((0.0, 0.0));
        if value > worst.value {
            worst = ThirdOctave {
                center_hz: band.center_hz,
                value,
            };
            noise = n;
        }
    }
    worst.value = worst.value.max(0.0);
    (worst, noise)
}

fn band_median(band: &Band, at: impl Fn(usize) -> Option<Change>) -> Option<(f64, f64)> {
    let lines: Vec<Change> = band.lines.clone().filter_map(at).collect();
    (!lines.is_empty()).then(|| {
        (
            median_of(lines.iter().map(|c| c.ratio)),
            median_of(lines.iter().map(|c| c.noise)),
        )
    })
}

/// `gauges` are those that changed by themselves.
fn extent_of(pair: &Pair<'_>, bands: &[Band], whole: &[Change], gauges: &[usize]) -> Extent {
    let gates = &pair.input.gates;
    let any_band = |change: &dyn Fn(usize) -> Option<Change>| {
        bands
            .iter()
            .filter_map(|b| band_median(b, change))
            .any(|(v, n)| over(v, n, gates))
    };
    let drives: Vec<usize> = (0..pair.input.drives)
        .filter(|&j| {
            let c = pair.drive_change(j);
            any_band(&|at| c[at])
        })
        .collect();
    let changed: Vec<usize> = (0..bands.len())
        .filter(|&k| {
            band_median(&bands[k], |at| Some(whole[at])).is_some_and(|(v, n)| over(v, n, gates))
        })
        .collect();
    if gauges.is_empty() && drives.is_empty() && changed.is_empty() {
        return Extent::Nowhere;
    }
    if pair.used.len() > 1 && gauges.len() == 1 {
        return Extent::OneGauge { gauge: gauges[0] };
    }
    if pair.input.drives > 1 && drives.len() == 1 {
        return Extent::OneDrive { drive: drives[0] };
    }
    match (changed.first(), changed.last()) {
        (Some(&a), Some(&b)) if b - a < 3 && b - a + 1 < bands.len() => Extent::OneBand {
            first_center_hz: bands[a].center_hz,
            last_center_hz: bands[b].center_hz,
        },
        _ => Extent::Everywhere,
    }
}

/// Adds what the change looks like to `out`. `is_change` is whether the worst band reads one.
fn sort_change(
    pair: &Pair<'_>,
    bands: &[Band],
    resonances: &Resonances,
    extent: Extent,
    delay: Option<(DelayFit, f64)>,
    is_change: bool,
    out: &mut Vec<Finding>,
) {
    let gates = &pair.input.gates;
    let highest = pair.input.freqs_hz[pair.lines[pair.lines.len() - 1]];
    if let Some((delay, _)) = delay.filter(|(d, error_s)| {
        2.0 * PI * highest * d.fitted_s.abs() >= DELAY_PHASE_RAD
            && d.strength >= DELAY_STRENGTH
            && d.fitted_s.abs() > pair.input.sample_s + DELAY_SIGMAS * error_s
    }) {
        out.push(Finding {
            delay_change_s: Some(delay.fitted_s),
            ..Finding::new(Pattern::DelayChanged)
        });
    }

    let mut article = false;
    for shift in &resonances.shifts {
        let factor = shift.damping_after / shift.damping_before;
        let damped = shift.peak_change_db.abs() >= DAMPING_PEAK_DB
            && (factor >= DAMPING_FACTOR || factor <= 1.0 / DAMPING_FACTOR)
            && (factor > 1.0) == (shift.peak_change_db < 0.0);
        let (pattern, peak) = if shift.moved {
            (Pattern::ResonanceMoved, None)
        } else if damped {
            (Pattern::DampingChanged, Some(shift.peak_change_db))
        } else {
            continue;
        };
        article = true;
        out.push(Finding {
            gauges: gauges_changed_near(pair, shift),
            modes: vec![shift.mode],
            gain_change_db: peak,
            ..Finding::new(pattern)
        });
    }
    for gone in &resonances.gone {
        article = true;
        out.push(Finding {
            modes: gone.mode.into_iter().collect(),
            ..Finding::new(Pattern::ResonanceGone)
        });
    }
    for _ in &resonances.appeared {
        article = true;
        out.push(Finding::new(Pattern::ResonanceAppeared));
    }
    let gain_finding = |pattern, gauges, gain: Option<f64>| Finding {
        reversed: gain.is_some_and(|g| g < 0.0),
        gauges,
        gain_change_db: gain
            .map(|g| 20.0 * g.abs().log10())
            .filter(|g| g.is_finite()),
        ..Finding::new(pattern)
    };
    if article {
        // That one gauge's gain explains the change is said beside them.
        if let Some((gauge, gain)) = resonances.gauge_gain {
            out.push(gain_finding(Pattern::OneGauge, vec![gauge], Some(gain)));
        }
        return;
    }
    if let Extent::OneGauge { gauge } = extent {
        let gain = pair.gauge_gain(gauge);
        out.push(gain_finding(Pattern::OneGauge, vec![gauge], gain));
        return;
    }
    if extent == Extent::Nowhere {
        return;
    }
    if is_change {
        let gains = pair
            .drive_gains()
            .filter(|g| g.iter().all(|g| g.abs() > 1e-6));
        if let Some(gains) = gains {
            // A band set aside may read the most, and is not what says that nothing is left.
            let without = pair.change(&pair.used, Some(&gains));
            let (after, noise, _) = pair.judged_bands(bands, &without);
            if !over(after.value, noise, gates) {
                let same = gains
                    .iter()
                    .all(|g| (g / gains[0] - 1.0).abs() < gates.current_below);
                let gain = match extent {
                    Extent::OneDrive { drive } => Some(gains[drive]),
                    _ => same.then_some(gains[0]),
                };
                out.push(gain_finding(Pattern::CommonGain, pair.used.clone(), gain));
                return;
            }
        }
    }
    let low = gauges_disagreeing_low(pair);
    if !low.is_empty() {
        out.push(Finding {
            gauges: low,
            ..Finding::new(Pattern::LowFrequencyDisagreement)
        });
    }
}

/// The gauges whose own change is over the gate on the lines within a bandwidth or so of a
/// resonance, before or after.
fn gauges_changed_near(pair: &Pair<'_>, shift: &Shift) -> Vec<usize> {
    gauges_near(pair, shift, |value, noise| {
        over(value, noise, &pair.input.gates)
    })
}

/// The gauges whose change on those lines, and what noise alone reads there, are as `is`.
fn gauges_near(pair: &Pair<'_>, shift: &Shift, is: impl Fn(f64, f64) -> bool) -> Vec<usize> {
    let reach = |f: f64, z: f64| f * (2.0 * z).max(MOVED_FRACTION);
    let low = (shift.f_before_hz - reach(shift.f_before_hz, shift.damping_before))
        .min(shift.f_after_hz - reach(shift.f_after_hz, shift.damping_after));
    let high = (shift.f_before_hz + reach(shift.f_before_hz, shift.damping_before))
        .max(shift.f_after_hz + reach(shift.f_after_hz, shift.damping_after));
    gauges_where(pair, |f| f >= low && f <= high, is)
}

fn gauges_over(pair: &Pair<'_>, within: impl Fn(f64) -> bool) -> Vec<usize> {
    gauges_where(pair, within, |value, noise| {
        over(value, noise, &pair.input.gates)
    })
}

fn gauges_where(
    pair: &Pair<'_>,
    within: impl Fn(f64) -> bool,
    is: impl Fn(f64, f64) -> bool,
) -> Vec<usize> {
    let lines: Vec<usize> = pair
        .lines
        .iter()
        .copied()
        .filter(|&b| within(pair.input.freqs_hz[b]))
        .collect();
    let changed = |&g: &usize| {
        let c: Vec<Change> = lines
            .iter()
            .map(|&b| pair.change_at(b, &[g], None))
            .collect();
        let value = median_of(c.iter().map(|c| c.ratio));
        let noise = median_of(c.iter().map(|c| c.noise));
        is(value, noise)
    };
    pair.used.iter().copied().filter(|g| changed(g)).collect()
}

/// The gauges that changed below half the first resonance, where the article moves as one body,
/// when others did not.
fn gauges_disagreeing_low(pair: &Pair<'_>) -> Vec<usize> {
    let first = pair
        .input
        .resonances
        .iter()
        .map(|r| r.f_hz)
        .fold(f64::INFINITY, f64::min);
    let below = |f: f64| f < 0.5 * first;
    let lines = pair
        .lines
        .iter()
        .filter(|&&b| below(pair.input.freqs_hz[b]))
        .count();
    if first.is_infinite() || lines < MIN_BAND_LINES {
        return Vec::new();
    }
    let changed = gauges_over(pair, below);
    if changed.len() == pair.used.len() {
        Vec::new()
    } else {
        changed
    }
}

/// How the stored resonances compare.
struct Resonances {
    shifts: Vec<Shift>,
    gone: Vec<ResonanceGone>,
    appeared: Vec<ResonanceAppeared>,
    /// The gauge whose gain was taken out before they were compared, and that gain.
    gauge_gain: Option<(usize, f64)>,
}

/// A pole fitted over all elements on a window of lines.
#[derive(Clone)]
struct Pole {
    f_hz: f64,
    damping: f64,
    /// Standard error of the frequency, as a fraction of it.
    error: f64,
    /// The square of the fitted response's size at the resonance.
    peak_power: f64,
    /// The elements' numerators at the resonance, noise-weighted: the mode's shape.
    shape: Vec<Complex64>,
    /// What the pole leaves of the variation a quadratic leaves, squared: 0 is a clear pole, 1
    /// is none.
    left: f64,
}

/// The lines around a resonance, as a frequency range.
#[derive(Clone, Copy)]
struct Window {
    center: f64,
    half: f64,
}

/// A stored resonance, its pole in the stored response, and the measured one it was matched to
/// with the likeness of their shapes.
type Match = (Resonance, Pole, Option<(Pole, f64)>);

fn compare_resonances(pair: &Pair<'_>) -> Resonances {
    let stored = pair.input.stored;
    let mut out = Resonances {
        shifts: Vec::new(),
        gone: Vec::new(),
        appeared: Vec::new(),
        gauge_gain: None,
    };
    let mut found: Vec<Match> = Vec::new();
    for r in pair.input.resonances {
        let window = window_of(pair, r);
        let Some(before) = settle(pair, stored, window, r.damping_ratio) else {
            continue;
        };
        let window = Window {
            center: before.f_hz,
            half: window.half,
        };
        let after = track(pair, window, &before);
        found.push((*r, before, after));
    }
    // One measured pole answers to one stored resonance: the one it is most like.
    for a in 0..found.len() {
        for b in 0..found.len() {
            let (Some(x), Some(y)) = (&found[a].2, &found[b].2) else {
                continue;
            };
            if a != b && is_near(&x.0, y.0.f_hz, 0.25) && (y.1, a) > (x.1, b) {
                found[a].2 = None;
            }
        }
    }
    for (r, before, after) in &found {
        let Some((after, _)) = after else {
            if before.left <= CLEAR {
                out.gone.push(ResonanceGone {
                    mode: Some(r.mode),
                    f_hz: r.f_hz,
                });
            }
            continue;
        };
        let shift = after.f_hz - before.f_hz;
        let error = before.error.hypot(after.error) * before.f_hz;
        let bandwidth = 2.0 * r.damping_ratio * before.f_hz;
        let mut shift_read = Shift {
            mode: r.mode,
            f_before_hz: before.f_hz,
            f_after_hz: after.f_hz,
            bandwidth_hz: bandwidth,
            peak_change_db: 10.0 * (after.peak_power / before.peak_power).log10(),
            damping_before: before.damping,
            damping_after: after.damping,
            moved: shift.abs() >= MOVED_FRACTION * before.f_hz
                && shift.abs() >= MOVED_BANDWIDTHS * bandwidth
                && shift.abs() >= MOVED_SIGMAS * error,
        };
        // The fit's own error does not know how far the averages scatter: a shift that no gauge
        // shows over its noise is one that noise alone could make.
        shift_read.moved &= !gauges_near(pair, &shift_read, |value, noise| {
            value >= NOISE_MARGIN * noise
        })
        .is_empty();
        out.shifts.push(shift_read);
    }
    // One the table does not name, or a model with no table: the same search the other way.
    let named: Vec<&Pole> = found.iter().map(|(_, before, _)| before).collect();
    let gone = came(pair, Side::Measured, Side::Stored, &named);
    out.gone.extend(gone.iter().map(|p| ResonanceGone {
        mode: None,
        f_hz: p.f_hz,
    }));
    let matched = found.iter().filter_map(|(_, _, after)| after.as_ref());
    let matched: Vec<&Pole> = matched.map(|(p, _)| p).collect();
    out.appeared = came(pair, Side::Stored, Side::Measured, &matched)
        .iter()
        .map(|p| ResonanceAppeared {
            f_hz: p.f_hz,
            damping_ratio: Some(p.damping),
        })
        .collect();
    out
}

/// A change of a resonance between two levels is told when it is at least this many times the
/// root sum square of their two standard errors.
///
/// An error drawn from eight parts of a level's own frames is itself known only to about a
/// quarter, so the usual two or three errors would tell changes that are not there. Over 1258
/// readings of simulated structures that do not change with level (one to six gauges and
/// drives, one to twelve resonances with half-power bandwidths of 1 to 330 Hz, frames of 1024
/// to 4096 samples) the change read was 0.85 errors rms. It passed 3 errors four times and
/// 4 errors once.
pub const TOLD_ERRORS: f64 = 4.0;

/// A resonance as one response reads it, to be held against another response's reading.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PoleReading {
    pub f_hz: f64,
    pub damping_ratio: f64,
    /// What the fit leaves unexplained, as one standard error of the frequency. It says nothing
    /// of errors that lines beside each other share, so it is no more than a floor.
    pub fit_error_hz: f64,
}

/// The passes in which a window comes to stand on its resonance.
const CENTERING_PASSES: usize = 40;

/// Reads each resonance of the table in the measured response, so that a response like the stored
/// one gives the figure the stored one gives. The search starts at `from`, and a resonance is
/// taken only within its half-power bandwidth of where it was last seen, `last`; both have one
/// value for each entry of the table.
///
/// A fit's figure depends on its window where the peak is broad: one pole and a quadratic do not
/// hold all of a response over several hundred hertz. Here nothing of the window comes from the
/// measured response but its place: its width is the table's, the gauges are weighted by the
/// stored response's noise, and it is moved until it stands on the resonance it finds.
///
/// `None` for a resonance that is not found near where it was last seen.
pub fn read_poles(
    input: &CheckInput<'_>,
    from: &[f64],
    last: &[f64],
) -> Result<Vec<Option<PoleReading>>, CheckError> {
    validate(input)?;
    let used = (0..input.gauges).filter(|&g| !is_dead(input, g)).collect();
    let mut pair = Pair::new(input, used);
    pair.align();
    let read = |(r, (&from, &last)): (&Resonance, (&f64, &f64))| {
        let window = window_of(&pair, r);
        let start = |center| centered(&pair, Window { center, ..window }, r.damping_ratio);
        let near = |p: &PoleReading| (p.f_hz - last).abs() <= 2.0 * p.damping_ratio * p.f_hz;
        start(from)
            .filter(near)
            .or_else(|| start(last).filter(near))
    };
    let places = from.iter().zip(last);
    Ok(input.resonances.iter().zip(places).map(read).collect())
}

/// The pole of the measured response in a window that stands on it.
fn centered(pair: &Pair<'_>, mut window: Window, damping: f64) -> Option<PoleReading> {
    let stored = |b: usize, g: usize| pair.noise_of(Side::Stored, b, g);
    // The figure depends on the lines in the window and on nothing else of its place.
    let mut seen: Vec<((usize, usize), Pole)> = Vec::new();
    for _ in 0..CENTERING_PASSES {
        let lines = lines_in(pair, window);
        if let Some(at) = seen.iter().position(|(l, _)| *l == lines) {
            // It rests on one set of lines, or goes round between a few beside each other.
            let round = &seen[at..];
            let n = round.len() as f64;
            let mean = |of: fn(&Pole) -> f64| round.iter().map(|(_, p)| of(p)).sum::<f64>() / n;
            let f_hz = mean(|p| p.f_hz);
            let apart = round.iter().map(|(_, p)| (p.f_hz - f_hz).abs());
            return Some(PoleReading {
                f_hz,
                damping_ratio: mean(|p| p.damping),
                fit_error_hz: apart.fold(mean(|p| p.error * p.f_hz), f64::max),
            });
        }
        let pole = fit_weighted(pair, &pair.measured, window, damping, stored)?;
        window.center = pole.f_hz;
        seen.push((lines, pole));
    }
    None
}

/// The compared lines a window holds, first and one past the last.
fn lines_in(pair: &Pair<'_>, window: Window) -> (usize, usize) {
    let freqs = pair.input.freqs_hz;
    let Window { center, half } = window;
    let first = pair.lines.partition_point(|&b| freqs[b] < center - half);
    let end = pair.lines.partition_point(|&b| freqs[b] <= center + half);
    (first, end)
}

/// Three half-power bandwidths each side, held short of half way to the next resonance, but
/// never under one bandwidth or five lines.
fn window_of(pair: &Pair<'_>, r: &Resonance) -> Window {
    let bandwidth = 2.0 * r.damping_ratio.min(0.2) * r.f_hz;
    let next = pair
        .input
        .resonances
        .iter()
        .map(|o| (o.f_hz - r.f_hz).abs())
        .filter(|d| *d > 0.0)
        .fold(f64::INFINITY, f64::min);
    let least = bandwidth.max(5.0 * spacing_at(pair, r.f_hz));
    Window {
        center: r.f_hz,
        half: (3.0 * bandwidth).min(0.5 * next).max(least),
    }
}

fn spacing_at(pair: &Pair<'_>, f: f64) -> f64 {
    let freqs = pair.input.freqs_hz;
    if freqs.len() < 2 {
        return f;
    }
    let at = freqs.partition_point(|x| *x < f).clamp(1, freqs.len() - 1);
    freqs[at] - freqs[at - 1]
}

/// Whether a frequency is within `bandwidths` of a pole's, or a line or so of it.
fn is_near(pole: &Pole, f: f64, bandwidths: f64) -> bool {
    let reach = (bandwidths * 2.0 * pole.damping).max(MOVED_FRACTION);
    (pole.f_hz - f).abs() <= reach * pole.f_hz
}

/// Fits the pole in a window, then again with the window moved onto it.
fn settle(pair: &Pair<'_>, h: &[Complex64], window: Window, damping: f64) -> Option<Pole> {
    let first = fit_pole(pair, h, window, damping)?;
    let onto = Window {
        center: first.f_hz,
        half: window.half,
    };
    Some(fit_pole(pair, h, onto, first.damping).unwrap_or(first))
}

/// Finds a stored resonance in the measured response: where it was, and failing that in windows
/// stepped outward from there. The pole whose shape is most like the stored one is it.
fn track(pair: &Pair<'_>, window: Window, before: &Pole) -> Option<(Pole, f64)> {
    let at = |center: f64| {
        let w = Window {
            center,
            half: window.half,
        };
        let pole = settle(pair, &pair.measured, w, before.damping)?;
        let like = likeness(&before.shape, &pole.shape);
        ((pole.f_hz - window.center).abs() <= SEARCH_FRACTION * window.center)
            .then_some((pole, like))
    };
    let mut best = at(window.center);
    if best.as_ref().is_some_and(|b| b.1 >= 0.8) {
        return best;
    }
    let step = 0.5 * window.half;
    let steps = (SEARCH_FRACTION * window.center / step).ceil() as usize;
    for k in 1..=steps {
        for side in [1.0, -1.0] {
            let found = at(window.center + side * k as f64 * step);
            if found
                .as_ref()
                .is_some_and(|f| best.as_ref().is_none_or(|b| f.1 > b.1))
            {
                best = found;
            }
        }
    }
    best.filter(|b| b.1 >= 0.5)
}

/// The squared cosine between two shapes, 0 to 1.
fn likeness(a: &[Complex64], b: &[Complex64]) -> f64 {
    if a.len() != b.len() {
        return 0.0;
    }
    let size = |x: &[Complex64]| x.iter().map(|x| x.norm_sqr()).sum::<f64>();
    let both = size(a) * size(b);
    if both > 0.0 {
        dot(a, b).norm_sqr() / both
    } else {
        0.0
    }
}

/// One of the two responses.
#[derive(Clone, Copy)]
enum Side {
    Stored,
    Measured,
}

/// Poles that are in the response `to` and not in `from`: at a peak of `to` where the change is
/// half the stored response or more and its power twice that of `from`, with no pole of `from`
/// there and none of `known`, which are already accounted for.
fn came(pair: &Pair<'_>, from: Side, to: Side, known: &[&Pole]) -> Vec<Pole> {
    const REACH: usize = 3;
    let seen = |side: Side| match side {
        Side::Stored => &pair.stored_seen[..],
        Side::Measured => &pair.measured_seen[..],
    };
    let whole = |side: Side| match side {
        Side::Stored => pair.input.stored,
        Side::Measured => &pair.measured[..],
    };
    let change = pair.change(&pair.used, None);
    // Each gauge counts by its own typical size, so a quiet gauge's new peak is seen too.
    let sizes: Vec<(usize, f64)> = pair
        .used
        .iter()
        .map(|&g| {
            let powers = pair
                .lines
                .iter()
                .map(|&b| pair.power(&pair.stored_seen, b, g));
            (g, median_of(powers))
        })
        .filter(|(_, size)| *size > 0.0)
        .collect();
    let level = |h: &[Complex64], b: usize| -> f64 {
        sizes
            .iter()
            .map(|&(g, size)| pair.power(h, b, g) / size)
            .sum()
    };
    let here: Vec<f64> = pair.lines.iter().map(|&b| level(seen(to), b)).collect();
    let mut out: Vec<Pole> = Vec::new();
    for at in 0..pair.lines.len() {
        let around = at.saturating_sub(REACH)..(at + REACH + 1).min(here.len());
        let is_peak = around.clone().all(|k| k == at || here[k] < here[at]);
        let b = pair.lines[at];
        if !is_peak
            || change[at].ratio < 0.5
            || !change[at].significant
            || here[at] < 2.0 * level(seen(from), b)
        {
            continue;
        }
        let f = pair.input.freqs_hz[b];
        let window = Window {
            center: f,
            half: (0.04 * f).max(5.0 * spacing_at(pair, f)),
        };
        let Some(pole) = settle(pair, whole(to), window, 0.01) else {
            continue;
        };
        let same = |p: &Pole| is_near(p, pole.f_hz, 1.0) || is_near(&pole, p.f_hz, 1.0);
        let known = known.iter().any(|p| same(p));
        let there = settle(pair, whole(from), window, pole.damping).is_some_and(|p| same(&p));
        let again = out.iter().any(|p| is_near(p, pole.f_hz, 1.0));
        if pole.left <= CLEAR && is_near(&pole, f, 1.0) && !known && !there && !again {
            out.push(pole);
        }
    }
    out
}

/// Fits one pole over a window ([`Shift`]).
///
/// With `u = f / center`, each element obeys `(k - u^2 + j c u) H_e = N_e`. That is linear in the
/// real `k` and `c` and in `N_e`'s coefficients, which are eliminated element by element, leaving
/// two equations. Dividing each line by the last pass's `|k - u^2 + j c u|` makes what is
/// minimized the misfit of the response itself. Gauges are weighted by their noise. `None` when
/// the window has too few lines or shows no pole inside it.
fn fit_pole(pair: &Pair<'_>, h: &[Complex64], window: Window, damping: f64) -> Option<Pole> {
    fit_weighted(pair, h, window, damping, |b, g| pair.noise_power(b, g))
}

/// [`fit_pole`] with the noise the gauges are weighted by, by line and gauge.
fn fit_weighted(
    pair: &Pair<'_>,
    h: &[Complex64],
    window: Window,
    damping: f64,
    noise_power: impl Fn(usize, usize) -> f64,
) -> Option<Pole> {
    let Window { center, half } = window;
    let freqs = pair.input.freqs_hz;
    let (first, end) = lines_in(pair, window);
    if end < first + 8 {
        return None;
    }
    let lines = &pair.lines[first..end];
    let drives: Vec<usize> = (0..pair.input.drives)
        .filter(|&j| lines.iter().all(|&b| pair.drive_seen(b, j)))
        .collect();
    // The weight of a gauge is one over its noise; a floor of a thousandth of its own size
    // keeps a noiseless one finite.
    let elements: Vec<(usize, usize, f64)> = pair
        .used
        .iter()
        .flat_map(|&g| {
            let size: f64 = lines
                .iter()
                .map(|&b| pair.power(&pair.stored_seen, b, g))
                .sum();
            let noise: f64 = lines.iter().map(|&b| noise_power(b, g)).sum();
            let weight = 1.0 / (noise + 1e-6 * size);
            drives.iter().map(move |&j| (g, j, weight))
        })
        .filter(|e| e.2.is_finite())
        .collect();
    if elements.is_empty() {
        return None;
    }
    let value = |b: usize, g: usize, j: usize| pair.row(h, b, g)[j];
    let powers = |f: f64| {
        let x = (f - center) / half;
        [1.0, x, x * x]
    };

    // What a quadratic alone leaves.
    let flat = Quadratic::new(lines.iter().map(|&b| (powers(freqs[b]), 1.0)))?;
    let mut smooth = 0.0;
    for &(g, j, weight) in &elements {
        let mut m = Moments::<1>::default();
        for &b in lines {
            m.add(powers(freqs[b]), 1.0, [value(b, g, j)]);
        }
        smooth += weight * m.left(&flat, 0, 0);
    }

    let (mut k, mut c) = (1.0, 2.0 * damping);
    let mut fit = None;
    for _ in 0..12 {
        let line_weight = |u: f64| 1.0 / ((k - u * u).powi(2) + (c * u).powi(2)).max(1e-12);
        let quadratic = Quadratic::new(
            lines
                .iter()
                .map(|&b| (powers(freqs[b]), line_weight(freqs[b] / center))),
        )?;
        // Normal equations of k H + c (j u H) = u^2 H over the elements.
        let (mut aa, mut ab, mut bb, mut ay, mut by, mut yy) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
        for &(g, j, weight) in &elements {
            let mut m = Moments::<3>::default();
            for &b in lines {
                let u = freqs[b] / center;
                let v = value(b, g, j);
                let turned = Complex64::new(-u * v.im, u * v.re);
                m.add(powers(freqs[b]), line_weight(u), [v, turned, v * (u * u)]);
            }
            aa += weight * m.left(&quadratic, 0, 0);
            ab += weight * m.left(&quadratic, 0, 1);
            bb += weight * m.left(&quadratic, 1, 1);
            ay += weight * m.left(&quadratic, 0, 2);
            by += weight * m.left(&quadratic, 1, 2);
            yy += weight * m.left(&quadratic, 2, 2);
        }
        let det = aa * bb - ab * ab;
        if det.is_nan() || det <= 1e-12 * aa * bb {
            return None;
        }
        let new = ((ay * bb - by * ab) / det, (by * aa - ay * ab) / det);
        let left = (yy - new.0 * ay - new.1 * by).max(0.0);
        let settled = (new.0 - k).abs() < 1e-10 && (new.1 - c).abs() < 1e-10;
        (k, c) = new;
        if !(k > 0.0 && c > 0.0) {
            return None;
        }
        fit = Some((quadratic, left, bb / det));
        if settled {
            break;
        }
    }
    let (_, left, k_variance) = fit?;
    let root = k.sqrt();
    let f_hz = center * root;
    let damping = c / (2.0 * root);
    let share = if smooth > 0.0 { left / smooth } else { 1.0 };
    if (f_hz - center).abs() > half || damping > 0.3 || share > FOUND {
        return None;
    }
    let free = (2 * elements.len() * (lines.len() - 3))
        .saturating_sub(2)
        .max(1) as f64;
    let error = 0.5 * (left / free * k_variance).max(0.0).sqrt() / k;

    // The numerators at the resonance, with the last pass's pole.
    let line_weight = |u: f64| 1.0 / ((k - u * u).powi(2) + (c * u).powi(2)).max(1e-12);
    let quadratic = Quadratic::new(
        lines
            .iter()
            .map(|&b| (powers(freqs[b]), line_weight(freqs[b] / center))),
    )?;
    let at = powers(f_hz);
    let mut peak_power = 0.0;
    let mut shape = Vec::with_capacity(elements.len());
    for &(g, j, weight) in &elements {
        let mut m = Moments::<1>::default();
        for &b in lines {
            let u = freqs[b] / center;
            let numerator = value(b, g, j) * Complex64::new(k - u * u, c * u);
            m.add(powers(freqs[b]), line_weight(u), [numerator]);
        }
        let n = m.value(&quadratic, 0, at);
        peak_power += n.norm_sqr() / (c * root).powi(2);
        shape.push(n * weight.sqrt());
    }
    (peak_power > 0.0).then_some(Pole {
        f_hz,
        damping,
        error,
        peak_power,
        shape,
        left: share,
    })
}

/// The inverse of a weighted least-squares quadratic's normal matrix.
struct Quadratic([[f64; 3]; 3]);

impl Quadratic {
    fn new(lines: impl Iterator<Item = ([f64; 3], f64)>) -> Option<Self> {
        let mut a = [[0.0; 3]; 3];
        for (p, w) in lines {
            for (row, pr) in a.iter_mut().zip(p) {
                for (x, pc) in row.iter_mut().zip(p) {
                    *x += w * pr * pc;
                }
            }
        }
        let minor = |r: usize, c: usize| {
            let (r1, r2, c1, c2) = ((r + 1) % 3, (r + 2) % 3, (c + 1) % 3, (c + 2) % 3);
            a[r1][c1] * a[r2][c2] - a[r1][c2] * a[r2][c1]
        };
        let det: f64 = (0..3).map(|c| a[0][c] * minor(0, c)).sum();
        if det.is_nan() || det <= 1e-14 * a[0][0] * a[1][1] * a[2][2] {
            return None;
        }
        let mut inverse = [[0.0; 3]; 3];
        for (r, row) in inverse.iter_mut().enumerate() {
            for (c, x) in row.iter_mut().enumerate() {
                *x = minor(c, r) / det;
            }
        }
        Some(Self(inverse))
    }
}

/// Weighted sums over a window of `N` complex series, with themselves and with the powers.
struct Moments<const N: usize> {
    products: [[f64; N]; N],
    powers: [[Complex64; 3]; N],
}

impl<const N: usize> Default for Moments<N> {
    fn default() -> Self {
        Self {
            products: [[0.0; N]; N],
            powers: [[Complex64::default(); 3]; N],
        }
    }
}

impl<const N: usize> Moments<N> {
    fn add(&mut self, p: [f64; 3], weight: f64, v: [Complex64; N]) {
        for r in 0..N {
            for c in 0..N {
                self.products[r][c] += weight * (v[r].conj() * v[c]).re;
            }
            for (sum, p) in self.powers[r].iter_mut().zip(p) {
                *sum += v[r] * (weight * p);
            }
        }
    }

    /// The product of two series after the best quadratic is taken out of each.
    fn left(&self, q: &Quadratic, r: usize, c: usize) -> f64 {
        let mut out = self.products[r][c];
        for (a, row) in self.powers[r].iter().zip(&q.0) {
            for (b, x) in self.powers[c].iter().zip(row) {
                out -= x * (a.conj() * b).re;
            }
        }
        out
    }

    /// A series' best quadratic where the powers are `at`.
    fn value(&self, q: &Quadratic, r: usize, at: [f64; 3]) -> Complex64 {
        let mut out = Complex64::default();
        for (p, row) in at.iter().zip(&q.0) {
            for (b, x) in self.powers[r].iter().zip(row) {
                out += b * (p * x);
            }
        }
        out
    }
}
