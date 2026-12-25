//! The signal each output plays, and what is measured of it in a recording.

use super::Take;
use serde_json::{json, Value};
use std::f64::consts::TAU;

/// The signal: silence, a pattern that comes once and says where it is and which way up,
/// silence, and a tone. All in samples.
const PATTERN_AT: usize = 2048;
const CHIP: usize = 4;
const CHIPS: usize = 255;
pub(super) const TONE_AT: usize = 4096;
const FADE: usize = 256;
/// A window of the tone, which holds whole periods of every voice's.
const WINDOW: usize = 1024;
/// About the longest of the tones' periods.
const PERIOD: usize = WINDOW / 13;
/// How much of the pattern has to be in what is read for it to be the pattern.
const LIKENESS: f64 = 0.8;

/// A number with its sign, and "+" on one that rounds to zero: which side of zero the last
/// digits fall on differs from one computer to the next, and "-0.000" reads as a finding.
pub(super) fn signed(v: f64, places: usize) -> String {
    let said = format!("{v:+.places$}");
    if !v.is_finite() || said.contains(|c: char| ('1'..='9').contains(&c)) {
        said
    } else {
        said.replacen('-', "+", 1)
    }
}

/// What tells one output from another: the step its pattern is taken at from one sequence,
/// and its tone's periods in a [`WINDOW`]. No two patterns are more than a third alike
/// wherever one is laid on the other, and no tone is a multiple of another.
const VOICES: [(usize, usize); 4] = [(1, 16), (7, 13), (11, 19), (13, 23)];
pub(super) const VOICES_MOST: usize = VOICES.len();

/// The tone of a voice, Hz.
pub(super) fn tone_hz(voice: usize, rate: f64) -> f64 {
    rate * VOICES[voice].1 as f64 / WINDOW as f64
}

/// The signal of a voice, over -1 to 1.
pub(super) fn signal(voice: usize, k: usize) -> f64 {
    let (step, periods) = VOICES[voice];
    if (PATTERN_AT..PATTERN_AT + CHIP * CHIPS).contains(&k) {
        return chip((k - PATTERN_AT) / CHIP * step % CHIPS);
    }
    if k < TONE_AT {
        return 0.0;
    }
    let fade = ((k - TONE_AT) as f64 / FADE as f64).min(1.0);
    fade * turn(periods, k).sin()
}

/// The angle of a tone at its sample `k`.
fn turn(periods: usize, k: usize) -> f64 {
    TAU * (periods * (k % WINDOW) % WINDOW) as f64 / WINDOW as f64
}

/// A maximal-length sequence: it is like itself in one place only.
fn chip(n: usize) -> f64 {
    let mut s = 1u8;
    for _ in 0..n {
        let bit = (s >> 7 ^ s >> 5 ^ s >> 4 ^ s >> 3) & 1;
        s = s << 1 | bit;
    }
    if s & 1 == 1 {
        1.0
    } else {
        -1.0
    }
}

/// Where the signal is in a recording.
#[derive(Debug, Clone, Copy)]
pub(super) struct Found {
    /// The signal's sample 0.
    pub zero: usize,
    /// 1, or -1 when it came back upside down.
    pub sign: f64,
}

/// Where a voice's pattern is at an input, in the two seconds after the start command.
pub(super) fn find(take: &Take, input: usize, voice: usize) -> Result<Found, String> {
    let v = &take.heard[input];
    let from = take.start_sent;
    let long = CHIP * CHIPS;
    let chips: Vec<f64> = (0..CHIPS)
        .map(|n| chip(n * VOICES[voice].0 % CHIPS))
        .collect();
    // The sum over each chip is one up to its end less one up to its start, so only where the
    // pattern changes is there anything left of them. Nothing is read from the module while
    // this looks, and it loses samples that wait for too long.
    let at_chip = |n: usize| n.checked_sub(1).and_then(|n| chips.get(n)).unwrap_or(&0.0);
    let turns: Vec<(usize, f64)> = (0..=CHIPS)
        .map(|n| (CHIP * n, at_chip(n) - at_chip(n + 1)))
        .filter(|(_, by)| *by != 0.0)
        .collect();
    // Sums up to each sample, so that a stretch of any length is one subtraction.
    let to = v.len().min(from + 2 * 65_536 + long);
    let up_to = |of: &dyn Fn(f64) -> f64| -> Vec<f64> {
        let mut sum = 0.0;
        let all = v[from..to].iter().map(|x| {
            sum += of(*x);
            sum
        });
        std::iter::once(0.0)
            .chain(all.collect::<Vec<_>>())
            .collect()
    };
    let (sum, power) = (up_to(&|x| x), up_to(&|x| x * x));
    // Less than this is what rounding leaves of the sums.
    let least = 1e-9 * power[power.len() - 1];
    let mut best = (0.0f64, 0);
    for at in 0..power.len().saturating_sub(long) {
        let own = power[at + long] - power[at];
        if own <= least {
            continue;
        }
        let both: f64 = turns.iter().map(|(k, by)| by * sum[at + k]).sum();
        let likeness = both / (own * long as f64).sqrt();
        if likeness.abs() > best.0.abs() {
            best = (likeness, from + at);
        }
    }
    if best.0.abs() < LIKENESS || best.1 < PATTERN_AT {
        let q = Quiet::of(&v[from..]);
        let up = v[from..]
            .windows(2)
            .filter(|w| w[0] < q.mean && w[1] >= q.mean);
        return Err(format!(
            "what came back is not the signal that was sent: {:.6} V RMS, crossing its mean \
             upward {} times in {} samples, and {:.0} % like the pattern at best",
            q.rms,
            up.count(),
            v.len() - from,
            100.0 * best.0.abs()
        ));
    }
    Ok(Found {
        zero: best.1 - PATTERN_AT,
        sign: best.0.signum(),
    })
}

/// An input with nothing sent to it.
pub(super) struct Quiet {
    pub mean: f64,
    pub rms: f64,
    pub peak: f64,
}

impl Quiet {
    pub fn of(v: &[f64]) -> Self {
        let n = v.len().max(1) as f64;
        let mean = v.iter().sum::<f64>() / n;
        Quiet {
            mean,
            rms: (v.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / n).sqrt(),
            peak: v.iter().fold(0.0, |m, x| m.max(x.abs())),
        }
    }
}

/// The windows of the tone in a recording: where they start and how many there are.
#[derive(Debug, Clone, Copy)]
pub(super) struct Windows {
    from: usize,
    count: usize,
}

impl Windows {
    /// Those from where every one of these signals is at its level, up to `to`.
    pub fn of(found: &[Found], to: usize) -> Result<Self, String> {
        let zero = found.iter().map(|f| f.zero).max().unwrap_or(0);
        let from = zero + TONE_AT + 2 * FADE;
        let count = to.saturating_sub(from) / WINDOW;
        if count < 3 {
            return Err("the tone was too short to measure".into());
        }
        Ok(Windows { from, count })
    }

    /// The level and the angle of a voice's tone in each, against a signal found there.
    /// Whole periods, so neither the mean nor another voice's tone is in it.
    fn read(self, v: &[f64], voice: usize, found: Found) -> Vec<(f64, f64)> {
        let periods = VOICES[voice].1;
        let half = found.sign * WINDOW as f64 / 2.0;
        (0..self.count)
            .map(|w| {
                let at = self.from + w * WINDOW;
                let (mut s, mut c) = (0.0, 0.0);
                for (k, x) in v[at..at + WINDOW].iter().enumerate() {
                    let (sin, cos) = turn(periods, at - found.zero + k).sin_cos();
                    s += x * sin;
                    c += x * cos;
                }
                ((s / half).hypot(c / half), (c / half).atan2(s / half))
            })
            .collect()
    }

    /// The level of a voice's tone at an input it is not wired to, volts.
    pub fn level_of(self, v: &[f64], voice: usize, found: Found) -> f64 {
        middle(self.read(v, voice, found).into_iter().map(|w| w.0))
    }
}

/// The middle one, which a break does not move.
fn middle(of: impl Iterator<Item = f64>) -> f64 {
    let mut v: Vec<f64> = of.collect();
    v.sort_by(f64::total_cmp);
    v[v.len() / 2]
}

/// The tone over a take, a window at a time.
pub(super) struct Steady {
    pub level_v: f64,
    /// How much faster the output's clock is than the input's.
    pub ppm: f64,
    /// Windows where the tone was not what the ones around it say.
    pub breaks: usize,
    /// When the signal's sample 0 was at the input, by each window, in samples of the
    /// recording. The pattern gives the whole samples and the tone's angle the rest.
    pub zero_at: Vec<f64>,
}

impl Steady {
    pub fn of(v: &[f64], voice: usize, found: Found, in_: Windows) -> Self {
        let windows = in_.read(v, voice, found);
        let steps: Vec<f64> = windows
            .windows(2)
            .map(|w| (w[1].1 - w[0].1 + TAU / 2.0).rem_euclid(TAU) - TAU / 2.0)
            .collect();
        let step = middle(steps.iter().copied());
        let level_v = middle(windows.iter().map(|w| w.0));
        let broken = |k: &usize| {
            (steps[*k] - step).abs() > 0.02 || (windows[*k].0 / level_v - 1.0).abs() > 0.01
        };
        let breaks = (0..steps.len()).filter(broken).count();
        // With no break the whole length gives the rate, and far better than one step.
        let mean = steps.iter().sum::<f64>() / steps.len() as f64;
        let turned = if breaks == 0 { mean } else { step };
        let a_window = TAU * VOICES[voice].1 as f64;
        let mut angle = windows[0].1;
        let mut zero_at = vec![angle];
        for s in &steps {
            angle += s;
            zero_at.push(angle);
        }
        for at in &mut zero_at {
            // An angle that is ahead is a signal that came sooner.
            *at = found.zero as f64 - *at / a_window * WINDOW as f64;
        }
        Steady {
            level_v,
            ppm: 1e6 * turned / a_window,
            breaks,
            zero_at,
        }
    }

    pub fn seconds(&self, rate: f64) -> f64 {
        (self.zero_at.len() * WINDOW) as f64 / rate
    }
}

/// What the output did from a place on.
#[derive(Debug, Clone, Copy)]
pub(super) struct Ending {
    /// Samples until it was at zero and stayed there. `None`: it did not.
    pub quiet_after: Option<usize>,
    /// The largest change from one sample to the next as it ended, volts.
    pub step_v: f64,
    /// The last quarter second.
    pub rest_mean: f64,
    pub rest_rms: f64,
}

impl Ending {
    pub fn of(v: &[f64], from: usize, quiet: &Quiet, level_v: f64) -> Self {
        let over = (3.0 * (quiet.peak - quiet.mean.abs())).max(0.02 * level_v);
        let loud = v[from..]
            .iter()
            .rposition(|x| (x - quiet.mean).abs() > over)
            .map_or(0, |k| k + 1);
        let last = from + loud;
        // It has to have been quiet for longer than a tone takes to pass through zero.
        let ended = v.len() - last > 4 * PERIOD;
        let near = &v[last.saturating_sub(PERIOD)..(last + PERIOD).min(v.len())];
        let rest = &v[v.len().saturating_sub(16_384.min(v.len() - from).max(1))..];
        let n = rest.len() as f64;
        Ending {
            quiet_after: ended.then_some(loud),
            step_v: near.windows(2).fold(0.0, |m, w| m.max((w[1] - w[0]).abs())),
            rest_mean: rest.iter().sum::<f64>() / n,
            rest_rms: (rest.iter().map(|x| x * x).sum::<f64>() / n).sqrt(),
        }
    }

    pub fn figures(&self) -> Value {
        json!({"quiet_after_samples": self.quiet_after, "largest_step_v": self.step_v,
            "rest_mean_v": self.rest_mean, "rest_rms_v": self.rest_rms})
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The tone is cut at each sample of its period, and faded out over 2000 samples.
    /// RED-MUTATION: look for the step only after the last loud sample, and this reds.
    #[test]
    fn the_step_at_a_stop_is_what_the_output_was_cut_from() {
        let quiet = Quiet {
            mean: 0.0,
            rms: 0.0,
            peak: 0.0,
        };
        let tone = |k: usize| 0.5 * (TAU * k as f64 / PERIOD as f64).sin();
        let steepest = 0.5 * TAU / PERIOD as f64;
        let (from, len) = (10 * PERIOD, 60_000);
        for cut in from + PERIOD..from + 2 * PERIOD {
            let v: Vec<f64> = (0..len)
                .map(|k| if k < cut { tone(k) } else { 0.0 })
                .collect();
            let step = Ending::of(&v, from, &quiet, 0.5).step_v;
            let wanted = tone(cut - 1).abs().max(steepest);
            assert!((step - wanted).abs() < 1e-3, "{cut}: {step}, not {wanted}");
        }
        let v: Vec<f64> = (0..len)
            .map(|k| tone(k) * (1.0 - k.saturating_sub(from) as f64 / 2000.0).max(0.0))
            .collect();
        assert!(Ending::of(&v, from, &quiet, 0.5).step_v < 0.01);
    }

    /// RED-MUTATION: print the number as it comes, and this reds.
    #[test]
    fn a_number_that_rounds_to_zero_has_one_sign() {
        for (v, said) in [
            (-4e-4, "+0.000"),
            (-0.0, "+0.000"),
            (4e-4, "+0.000"),
            (-6e-4, "-0.001"),
            (-10.0, "-10.000"),
            (2.5, "+2.500"),
            (f64::NEG_INFINITY, "-inf"),
        ] {
            assert_eq!(signed(v, 3), said);
        }
    }

    /// RED-MUTATION: give two voices one step, and this reds.
    #[test]
    fn no_voice_is_taken_for_another() {
        for (heard, other) in (0..VOICES_MOST).flat_map(|a| (0..VOICES_MOST).map(move |b| (a, b))) {
            let take = Take {
                heard: vec![(0..TONE_AT).map(|k| -0.3 * signal(heard, k)).collect()],
                start_sent: 0,
                start_answered: 0,
                stop_sent: 0,
                sent: 0,
            };
            match find(&take, 0, other) {
                Ok(f) => assert_eq!((heard, f.zero, f.sign), (other, 0, -1.0)),
                Err(why) => {
                    assert_ne!(heard, other);
                    let at = why.find(" % like").unwrap();
                    let alike = why[..at].rsplit(' ').next().unwrap();
                    assert!(alike.parse::<f64>().unwrap() < 34.0, "{why}");
                }
            }
        }
    }

    /// A tone that is a part of a sample late is timed to a hundredth, and one that is not
    /// there reads as nothing beside it.
    #[test]
    fn a_part_of_a_sample_is_timed_and_the_tones_do_not_mix() {
        for voice in 0..VOICES_MOST {
            let v: Vec<f64> = (0..20_000)
                .map(|k| 0.3 * signal(voice, k + 1) + 0.7 * signal(voice, k))
                .collect();
            let found = Found { zero: 0, sign: 1.0 };
            let windows = Windows::of(&[found], v.len()).unwrap();
            let steady = Steady::of(&v, voice, found, windows);
            assert!(
                (steady.zero_at[0] + 0.3).abs() < 0.01,
                "{:?}",
                steady.zero_at
            );
            for other in (0..VOICES_MOST).filter(|o| *o != voice) {
                let level = windows.level_of(&v, other, found);
                assert!(level < 1e-9, "{voice} {other}: {level}");
            }
        }
    }
}
