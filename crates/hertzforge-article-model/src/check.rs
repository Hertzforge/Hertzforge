//! The check of a stored article model: does the response a short low-level random burst
//! measured still match the stored one?
//!
//! The calculation is pure: slices in, a [`Check`] out. In order:
//!
//! 1. One delay common to every gauge and drive is fitted between the two responses and taken
//!    out ([`Delay`]), so a change of the station's timing is not read as a change of the article.
//! 2. On each line the **change** is the size of the difference over the size of the stored
//!    response, both Frobenius norms over the gauges and the drive directions the burst measured:
//!    `r(f) = |H_m e^(+j 2 pi f d) - H_s| / |H_s|`.
//! 3. Those changes, and a pole fitted around each stored resonance, make the [`Reading`].
//! 4. The reading's worst third-octave band is judged against the [`Gates`] for a [`Verdict`],
//!    and what changed is sorted into [`Finding`]s.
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
//! The change is a ratio of sums over gauges, so gauges in different units must be scaled to
//! comparable size by the caller, or the largest numbers decide the reading.

use num_complex::Complex64;
use std::f64::consts::PI;
use std::fmt;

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
/// A value this many times what noise alone would read, or more, is a change.
const NOISE_MARGIN: f64 = 1.5;
/// The standard normal deviate exceeded one time in a hundred: the significance of a line.
const SIGNIFICANCE_Z: f64 = 2.326_347_9;
/// A third-octave band with fewer lines than this joins the next one up.
const MIN_BAND_LINES: usize = 5;

/// The longest delay looked for, seconds.
const MAX_DELAY_S: f64 = 0.05;
/// A better fit by less than this is rounding.
const ROUNDING: f64 = 1e-12;
/// A delay is a finding when it turns the phase of the highest line by this much, radians.
const DELAY_PHASE_RAD: f64 = 0.25;
/// And when one delay explains the lines at least this well.
const DELAY_STRENGTH: f64 = 0.8;

/// A resonance has moved when the shift is at least this fraction of its frequency, this many
/// half-power bandwidths and this many standard errors of the fit.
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

/// The setup against the model's. Only `Same` is judged.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Setup {
    Same,
    Remounted,
    OtherUnit,
    Partial,
}

/// One entry of the stored resonance table.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Resonance {
    pub mode: u32,
    pub f_hz: f64,
    pub damping_ratio: f64,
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
    pub setup: Setup,
}

/// The delay common to every gauge and drive between the two responses.
///
/// With `c(f) = sum conj(H_s) H_m` and `w = |c| / (|H_s| |H_m|)`, `fitted_s` is the `d` that
/// maximizes `|sum w (c / |c|) e^(+j 2 pi f d)| / sum w`, and `strength` is that maximum.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Delay {
    /// Seconds, positive when the measured response is the later.
    pub fitted_s: f64,
    /// How well one delay explains the lines, 0 to 1.
    pub strength: f64,
}

/// The third-octave band whose median change is the largest.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WorstThirdOctave {
    /// The band's nominal center.
    pub center_hz: f64,
    pub value: f64,
}

/// How one resonance found in both responses changed.
///
/// Both responses are fitted alike, on the lines around the resonance and over all gauges and
/// drives at once, with `H_e(f) = N_e(f) / (k - f^2 + j c f)`: one pole shared by every element
/// and a quadratic `N_e` for each. `f = sqrt(k)`, and the damping ratio is `c / (2 sqrt(k))`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ResonanceShift {
    pub mode: u32,
    pub f_before_hz: f64,
    pub f_after_hz: f64,
    /// Percent of the frequency before.
    pub shift_percent: f64,
    /// The shift over `2 * damping_ratio * f_before_hz`, with the stored table's damping.
    pub shift_bandwidths: f64,
    /// Change of the fitted response's size at its own resonance.
    pub peak_change_db: f64,
    pub damping_before: f64,
    pub damping_after: f64,
    /// Whether the shift is more than the fit's own scatter.
    pub moved: bool,
}

/// A resonance the burst shows clearly and the stored response does not have.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ResonanceAppeared {
    pub f_hz: f64,
    pub damping_ratio: f64,
}

/// A resonance of the stored table that the stored response shows clearly and the burst does not.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ResonanceGone {
    pub mode: u32,
    /// The stored table's frequency.
    pub f_hz: f64,
}

/// How far the measured response is from the stored one.
#[derive(Debug, Clone, PartialEq)]
pub struct Reading {
    /// The definition the reading was worked out by: [`METHOD`].
    pub method: &'static str,
    /// The median change over the lines compared.
    pub whole_band_median: f64,
    /// The figure the verdict is judged on. One resonance that moved barely changes the whole
    /// band's median, and shows here.
    pub worst_third_octave: WorstThirdOctave,
    /// One entry per stored resonance found in both.
    pub resonance_shifts: Vec<ResonanceShift>,
    pub resonances_appeared: Vec<ResonanceAppeared>,
    pub resonances_gone: Vec<ResonanceGone>,
    /// The fraction of lines whose change noise would reach about one time in a hundred.
    ///
    /// On a line, `|dH|^2` over its expected value (the module's noise formula, summed over the
    /// gauges and both responses) is compared with the 99th percentile of chi-square over its
    /// degrees of freedom, `2 m (sum N_i)^2 / sum N_i^2` for gauge noises `N_i`.
    pub significant_line_fraction: f64,
}

/// Where a pair of gates came from.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GateBasis {
    /// The opening repeat.
    Repeat,
    /// No repeat: the tightest gates.
    Floor,
}

/// The gates on the worst third-octave band.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Gates {
    pub current_below: f64,
    pub changed_above: f64,
    pub basis: GateBasis,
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

/// The gates from a setup's own repeatability: the reading of the second opening survey against
/// the first. The lower is 3 times its worst band, held to 0.05 to 0.10, and the upper 7 times,
/// held to 0.10 to 0.20, so a noisy setup cannot widen them past a change that matters. A worst
/// band that is not a finite number gives the default gates.
pub fn gates_from_repeat(repeat: &Reading) -> Gates {
    let worst = repeat.worst_third_octave.value;
    if !worst.is_finite() {
        return Gates::default();
    }
    Gates {
        current_below: (LOWER_MULTIPLE * worst).clamp(LOWER_RANGE.0, LOWER_RANGE.1),
        changed_above: (UPPER_MULTIPLE * worst).clamp(UPPER_RANGE.0, UPPER_RANGE.1),
        basis: GateBasis::Repeat,
    }
}

/// What the check decided.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    /// Below the lower gate.
    Current,
    /// Between the gates.
    Drifted,
    /// Above the upper gate, or a resonance appeared or went.
    Changed,
    /// A fault of the input or the setup and not the article: a gauge is missing, saturated or
    /// lost its coherence, or the drives' gains explain the whole change.
    NotJudgedSetup,
    /// Too few averages, coherence low on every gauge, or a worst band noise could have made.
    NotJudgedBurst,
    /// The setup is not the model's, so the reading was not judged.
    ComparedOnly,
}

impl Verdict {
    /// The ledger's name.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Current => "current",
            Self::Drifted => "drifted",
            Self::Changed => "changed",
            Self::NotJudgedSetup => "not_judged_setup",
            Self::NotJudgedBurst => "not_judged_burst",
            Self::ComparedOnly => "compared_only",
        }
    }
}

/// What a finding reads as: the ledger's patterns.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pattern {
    /// The article or its fixture.
    ResonanceMoved,
    /// The article or its fixture. One finding for each of the reading's `resonances_appeared`,
    /// in that order.
    ResonanceAppeared,
    /// The article or its fixture.
    ResonanceGone,
    /// The input: a gain on the drives explains the change and no resonance moved.
    CommonGain,
    /// That sensor, its cable or its mounting.
    OneGauge,
    /// Gauges disagree below the first resonance: a sensor or the mounting.
    LowFrequencyDisagreement,
    /// Timing.
    DelayChanged,
    GaugeMissing,
    CoherenceLost,
    /// A change that fits none of these. [`Finding::detail`] may say more.
    Unsorted,
}

impl Pattern {
    /// The ledger's name.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::ResonanceMoved => "resonance_moved",
            Self::ResonanceAppeared => "resonance_appeared",
            Self::ResonanceGone => "resonance_gone",
            Self::CommonGain => "common_gain",
            Self::OneGauge => "one_gauge",
            Self::LowFrequencyDisagreement => "low_frequency_disagreement",
            Self::DelayChanged => "delay_changed",
            Self::GaugeMissing => "gauge_missing",
            Self::CoherenceLost => "coherence_lost",
            Self::Unsorted => "unsorted",
        }
    }
}

/// What a finding is beyond its pattern, where the ledger has no pattern of its own for it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Detail {
    /// The resonance kept its frequency, and its damping and peak changed.
    DampingChanged,
    /// The gauge clipped.
    Saturated,
    /// The gain came with a reversal of sign.
    PolarityReversed,
}

/// One thing that changed. Gauges are indices into the input, from 0; modes are the stored
/// table's numbers.
#[derive(Debug, Clone, PartialEq)]
pub struct Finding {
    pub pattern: Pattern,
    pub detail: Option<Detail>,
    pub gauges: Vec<usize>,
    pub modes: Vec<u32>,
    pub gain_change_db: Option<f64>,
    pub delay_change_s: Option<f64>,
}

impl Finding {
    fn new(pattern: Pattern) -> Self {
        Self {
            pattern,
            detail: None,
            gauges: Vec::new(),
            modes: Vec::new(),
            gain_change_db: None,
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

/// The outcome of a check.
#[derive(Debug, Clone, PartialEq)]
pub struct Check {
    pub verdict: Verdict,
    /// Absent only when no gauge was left to compare, or the averages do not exceed the drives.
    pub reading: Option<Reading>,
    pub gates: Gates,
    /// What changed. Empty when nothing did.
    pub sorting: Vec<Finding>,
    pub extent: Extent,
    pub delay: Option<Delay>,
    /// What noise alone would make the worst band read.
    pub worst_band_noise: Option<f64>,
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
                faults.push(gauge_fault(Pattern::GaugeMissing, g, None));
                continue;
            }
            GaugeCondition::Saturated => {
                let detail = Some(Detail::Saturated);
                faults.push(gauge_fault(Pattern::CoherenceLost, g, detail));
                continue;
            }
            GaugeCondition::Ok => {}
        }
        if is_dead(input, g) {
            faults.push(gauge_fault(Pattern::GaugeMissing, g, None));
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
        faults.push(gauge_fault(Pattern::CoherenceLost, g, None));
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
            reading: None,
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
    let delay = pair.align();
    let bands = third_octaves(input.freqs_hz, &pair.lines);
    let whole = pair.change(&pair.used, None);
    let (worst, noise) = worst_band(&bands, &whole);
    let resonances = compare_resonances(&pair);
    let reading = Reading {
        method: METHOD,
        whole_band_median: median_of(whole.iter().map(|c| c.ratio)),
        worst_third_octave: worst,
        significant_line_fraction: whole.iter().filter(|c| c.significant).count() as f64
            / whole.len() as f64,
        resonance_shifts: resonances.shifts.clone(),
        resonances_appeared: resonances.appeared.clone(),
        resonances_gone: resonances.gone.clone(),
    };

    let is_change = over(worst.value, noise, &input.gates);
    let has_fault = !faults.is_empty();
    let extent = extent_of(&pair, &bands, &whole);
    let mut sorting = faults;
    sort_change(
        &pair,
        &bands,
        &resonances,
        extent,
        delay,
        is_change,
        &mut sorting,
    );
    let input_gain = sorting.iter().any(|f| f.pattern == Pattern::CommonGain);
    if sorting.is_empty() && is_change {
        sorting.push(Finding::new(Pattern::Unsorted));
    }

    let verdict = if has_fault {
        Verdict::NotJudgedSetup
    } else if burst_lost || burst_short {
        Verdict::NotJudgedBurst
    } else if input.setup != Setup::Same {
        Verdict::ComparedOnly
    } else if input_gain {
        Verdict::NotJudgedSetup
    } else if !resonances.appeared.is_empty() || !resonances.gone.is_empty() {
        Verdict::Changed
    } else if worst.value < input.gates.current_below {
        Verdict::Current
    } else if worst.value < NOISE_MARGIN * noise {
        Verdict::NotJudgedBurst
    } else if worst.value > input.gates.changed_above {
        Verdict::Changed
    } else {
        Verdict::Drifted
    };
    Ok(Check {
        verdict,
        reading: Some(reading),
        gates: input.gates,
        sorting,
        extent,
        delay: Some(delay),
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

fn gauge_fault(pattern: Pattern, gauge: usize, detail: Option<Detail>) -> Finding {
    Finding {
        detail,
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

    /// Fits the common delay and takes it out of the measured response.
    fn align(&mut self) -> Delay {
        let mut lines = Vec::with_capacity(self.lines.len());
        for &b in &self.lines {
            let (mut c, mut s2, mut m2) = (Complex64::default(), 0.0, 0.0);
            for &g in &self.used {
                let s = self.row(&self.stored_seen, b, g);
                let m = self.row(&self.measured_seen, b, g);
                c += dot(s, m);
                s2 += self.power(&self.stored_seen, b, g);
                m2 += self.power(&self.measured_seen, b, g);
            }
            let size = (s2 * m2).sqrt();
            if size > 0.0 {
                lines.push((self.input.freqs_hz[b], c / size));
            }
        }
        let delay = fit_delay(&lines);
        let per_line = self.input.gauges * self.input.drives;
        for h in [&mut self.measured, &mut self.measured_seen] {
            for (row, f) in h.chunks_exact_mut(per_line).zip(self.input.freqs_hz) {
                let turn = Complex64::from_polar(1.0, 2.0 * PI * f * delay.fitted_s);
                row.iter_mut().for_each(|x| *x *= turn);
            }
        }
        delay
    }

    /// The expected `|dH_i|^2` of a gauge's row over the measured directions, from both
    /// responses' errors (the module's noise formula).
    fn noise_power(&self, line: usize, gauge: usize) -> f64 {
        let drives = self.input.drives as f64;
        let relative = |u: &Uncertainty<'_>| {
            let c = u.coherence[line * self.input.gauges + gauge];
            // A coherence of zero has no bound on its error; this one is far past any gate.
            let c = if c.is_finite() {
                c.clamp(1e-6, 1.0)
            } else {
                1e-6
            };
            self.counts[line] as f64 * (1.0 - c) / ((u.averages - drives) * c)
        };
        let stored = self.input.stored_uncertainty.as_ref();
        relative(&self.input.burst) * self.power(&self.measured_seen, line, gauge)
            + relative(stored.unwrap_or(&self.input.burst))
                * self.power(&self.stored_seen, line, gauge)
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

/// Each line is its frequency and `w c / |c|` ([`Delay`]).
fn fit_delay(lines: &[(f64, Complex64)]) -> Delay {
    let total: f64 = lines.iter().map(|(_, c)| c.norm()).sum();
    let none = Delay {
        fitted_s: 0.0,
        strength: 0.0,
    };
    if total <= 0.0 {
        return none;
    }
    let score = |d: f64| {
        let turned = |(f, c): &(f64, Complex64)| c * Complex64::from_polar(1.0, 2.0 * PI * f * d);
        lines.iter().map(turned).sum::<Complex64>().norm() / total
    };
    let zero = Delay {
        fitted_s: 0.0,
        strength: score(0.0),
    };
    if lines.len() < 2 {
        return zero;
    }
    let span = lines[lines.len() - 1].0 - lines[0].0;
    let spacing = lines
        .windows(2)
        .map(|w| w[1].0 - w[0].0)
        .fold(f64::INFINITY, f64::min);
    // Lines this far apart cannot tell a delay from one a whole turn a line longer. The peak in
    // delay is 2 / span wide, so eight steps to 1 / span cannot step over it.
    let step = 1.0 / (8.0 * span);
    let steps = ((0.5 / spacing).min(MAX_DELAY_S) / step).floor() as i64;
    // One turn a step for each line: the scan is most of a check's time.
    let turns: Vec<Complex64> = lines
        .iter()
        .map(|(f, _)| Complex64::from_polar(1.0, 2.0 * PI * f * step))
        .collect();
    let mut best = (0.0, zero.strength);
    for side in [1.0, -1.0] {
        let mut now: Vec<Complex64> = lines.iter().map(|(_, c)| *c).collect();
        for k in 1..=steps {
            let mut sum = Complex64::default();
            for (x, turn) in now.iter_mut().zip(&turns) {
                *x *= Complex64::new(turn.re, side * turn.im);
                sum += *x;
            }
            let s = sum.norm() / total;
            if s > best.1 + ROUNDING {
                best = (side * k as f64 * step, s);
            }
        }
    }
    // Golden section inside the step on each side.
    let shrink = (5f64.sqrt() - 1.0) / 2.0;
    let (mut lo, mut hi) = (best.0 - step, best.0 + step);
    let (mut a, mut b) = (hi - shrink * (hi - lo), lo + shrink * (hi - lo));
    let (mut sa, mut sb) = (score(a), score(b));
    for _ in 0..40 {
        if sa >= sb {
            (hi, b, sb) = (b, a, sa);
            a = hi - shrink * (hi - lo);
            sa = score(a);
        } else {
            (lo, a, sa) = (a, b, sb);
            b = lo + shrink * (hi - lo);
            sb = score(b);
        }
    }
    let d = 0.5 * (lo + hi);
    let s = score(d);
    // Two equal responses have no delay, and rounding must not give them one.
    let (fitted_s, strength) = if s > best.1 + ROUNDING { (d, s) } else { best };
    Delay {
        fitted_s,
        strength: strength.min(1.0),
    }
}

/// A third-octave band: its nominal center and its places in the list of compared lines.
struct Band {
    center_hz: f64,
    lines: std::ops::Range<usize>,
}

/// The base-ten third-octave bands over the compared lines: exact centers `10^(k/10)`, edges
/// `10^((k -+ 1/2)/10)`. A band short of lines joins the next one up, and the last the one below,
/// so every line is in a band and no band's median rests on one or two.
fn third_octaves(freqs: &[f64], lines: &[usize]) -> Vec<Band> {
    let number = |f: f64| (10.0 * f.log10() + 0.5 + 1e-9).floor() as i32;
    let mut bands: Vec<Band> = Vec::new();
    let mut start = 0;
    for at in 0..lines.len() {
        let k = number(freqs[lines[at]]);
        let ends = at + 1 == lines.len() || number(freqs[lines[at + 1]]) != k;
        if !ends {
            continue;
        }
        if at + 1 - start >= MIN_BAND_LINES || (at + 1 == lines.len() && bands.is_empty()) {
            bands.push(Band {
                center_hz: nominal_center(k),
                lines: start..at + 1,
            });
            start = at + 1;
        }
    }
    if let Some(last) = bands.last_mut() {
        last.lines.end = lines.len();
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
fn worst_band(bands: &[Band], change: &[Change]) -> (WorstThirdOctave, f64) {
    let mut worst = WorstThirdOctave {
        center_hz: bands.first().map_or(0.0, |b| b.center_hz),
        value: -1.0,
    };
    let mut noise = 0.0;
    for band in bands {
        let (value, n) = band_median(band, |at| Some(change[at])).unwrap_or((0.0, 0.0));
        if value > worst.value {
            worst = WorstThirdOctave {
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

fn extent_of(pair: &Pair<'_>, bands: &[Band], whole: &[Change]) -> Extent {
    let gates = &pair.input.gates;
    let any_band = |change: &dyn Fn(usize) -> Option<Change>| {
        bands
            .iter()
            .filter_map(|b| band_median(b, change))
            .any(|(v, n)| over(v, n, gates))
    };
    let gauges: Vec<usize> = pair
        .used
        .iter()
        .copied()
        .filter(|&g| {
            let c = pair.change(&[g], None);
            any_band(&|at| Some(c[at]))
        })
        .collect();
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
    delay: Delay,
    is_change: bool,
    out: &mut Vec<Finding>,
) {
    let gates = &pair.input.gates;
    let highest = pair.input.freqs_hz[pair.lines[pair.lines.len() - 1]];
    if 2.0 * PI * highest * delay.fitted_s.abs() >= DELAY_PHASE_RAD
        && delay.strength >= DELAY_STRENGTH
    {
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
        let (pattern, detail) = if shift.moved {
            (Pattern::ResonanceMoved, None)
        } else if damped {
            (Pattern::Unsorted, Some(Detail::DampingChanged))
        } else {
            continue;
        };
        article = true;
        out.push(Finding {
            detail,
            gauges: gauges_changed_near(pair, shift),
            modes: vec![shift.mode],
            gain_change_db: detail.map(|_| shift.peak_change_db),
            ..Finding::new(pattern)
        });
    }
    for gone in &resonances.gone {
        article = true;
        out.push(Finding {
            modes: vec![gone.mode],
            ..Finding::new(Pattern::ResonanceGone)
        });
    }
    for _ in &resonances.appeared {
        article = true;
        out.push(Finding::new(Pattern::ResonanceAppeared));
    }
    if article {
        return;
    }

    let gain_finding = |pattern, gauges, gain: Option<f64>| Finding {
        detail: gain.filter(|g| *g < 0.0).map(|_| Detail::PolarityReversed),
        gauges,
        gain_change_db: gain
            .map(|g| 20.0 * g.abs().log10())
            .filter(|g| g.is_finite()),
        ..Finding::new(pattern)
    };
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
            let (after, noise) = worst_band(bands, &pair.change(&pair.used, Some(&gains)));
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
fn gauges_changed_near(pair: &Pair<'_>, shift: &ResonanceShift) -> Vec<usize> {
    let reach = |f: f64, z: f64| f * (2.0 * z).max(MOVED_FRACTION);
    let low = (shift.f_before_hz - reach(shift.f_before_hz, shift.damping_before))
        .min(shift.f_after_hz - reach(shift.f_after_hz, shift.damping_after));
    let high = (shift.f_before_hz + reach(shift.f_before_hz, shift.damping_before))
        .max(shift.f_after_hz + reach(shift.f_after_hz, shift.damping_after));
    gauges_over(pair, |f| f >= low && f <= high)
}

fn gauges_over(pair: &Pair<'_>, within: impl Fn(f64) -> bool) -> Vec<usize> {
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
        over(value, noise, &pair.input.gates)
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
    shifts: Vec<ResonanceShift>,
    gone: Vec<ResonanceGone>,
    appeared: Vec<ResonanceAppeared>,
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
                    mode: r.mode,
                    f_hz: r.f_hz,
                });
            }
            continue;
        };
        let shift = after.f_hz - before.f_hz;
        let error = before.error.hypot(after.error) * before.f_hz;
        let bandwidth = 2.0 * r.damping_ratio * before.f_hz;
        out.shifts.push(ResonanceShift {
            mode: r.mode,
            f_before_hz: before.f_hz,
            f_after_hz: after.f_hz,
            shift_percent: 100.0 * shift / before.f_hz,
            shift_bandwidths: shift / bandwidth,
            peak_change_db: 10.0 * (after.peak_power / before.peak_power).log10(),
            damping_before: before.damping,
            damping_after: after.damping,
            moved: shift.abs() >= MOVED_FRACTION * before.f_hz
                && shift.abs() >= MOVED_BANDWIDTHS * bandwidth
                && shift.abs() >= MOVED_SIGMAS * error,
        });
    }
    out.appeared = appeared(pair, &found)
        .iter()
        .map(|p| ResonanceAppeared {
            f_hz: p.f_hz,
            damping_ratio: p.damping,
        })
        .collect();
    out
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

/// Poles at peaks of the measured response where the change is half the stored response or more,
/// the stored response has no pole, and no stored resonance has moved to.
fn appeared(pair: &Pair<'_>, found: &[Match]) -> Vec<Pole> {
    const REACH: usize = 3;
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
    let measured: Vec<f64> = pair
        .lines
        .iter()
        .map(|&b| level(&pair.measured_seen, b))
        .collect();
    let mut out: Vec<Pole> = Vec::new();
    for at in 0..pair.lines.len() {
        let around = at.saturating_sub(REACH)..(at + REACH + 1).min(measured.len());
        let is_peak = around
            .clone()
            .all(|k| k == at || measured[k] < measured[at]);
        let b = pair.lines[at];
        if !is_peak
            || change[at].ratio < 0.5
            || !change[at].significant
            || measured[at] < 2.0 * level(&pair.stored_seen, b)
        {
            continue;
        }
        let f = pair.input.freqs_hz[b];
        let window = Window {
            center: f,
            half: (0.04 * f).max(5.0 * spacing_at(pair, f)),
        };
        let Some(pole) = settle(pair, &pair.measured, window, 0.01) else {
            continue;
        };
        let known = found
            .iter()
            .filter_map(|(_, _, after)| after.as_ref())
            .any(|(p, _)| is_near(p, pole.f_hz, 1.0) || is_near(&pole, p.f_hz, 1.0));
        let stored = settle(pair, pair.input.stored, window, pole.damping)
            .is_some_and(|p| is_near(&p, pole.f_hz, 1.0) || is_near(&pole, p.f_hz, 1.0));
        let again = out.iter().any(|p| is_near(p, pole.f_hz, 1.0));
        if pole.left <= CLEAR && is_near(&pole, f, 1.0) && !known && !stored && !again {
            out.push(pole);
        }
    }
    out
}

/// Fits one pole over a window ([`ResonanceShift`]).
///
/// With `u = f / center`, each element obeys `(k - u^2 + j c u) H_e = N_e`. That is linear in the
/// real `k` and `c` and in `N_e`'s coefficients, which are eliminated element by element, leaving
/// two equations. Dividing each line by the last pass's `|k - u^2 + j c u|` makes what is
/// minimized the misfit of the response itself. Gauges are weighted by their noise. `None` when
/// the window has too few lines or shows no pole inside it.
fn fit_pole(pair: &Pair<'_>, h: &[Complex64], window: Window, damping: f64) -> Option<Pole> {
    let Window { center, half } = window;
    let freqs = pair.input.freqs_hz;
    let first = pair.lines.partition_point(|&b| freqs[b] < center - half);
    let end = pair.lines.partition_point(|&b| freqs[b] <= center + half);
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
            let noise: f64 = lines.iter().map(|&b| pair.noise_power(b, g)).sum();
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
