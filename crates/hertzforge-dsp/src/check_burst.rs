//! The check burst of a stored model, as every test that starts from one plays it: its
//! length and steps, the spectra it is read by, what a step says before the next one, and
//! how a line is compared on the way to full level. Pure arithmetic; each module plays
//! the burst with its own station, protections and limits.

use crate::fft::fft_in_place;

/// How long the check burst records, seconds.
pub const CHECK_BURST_S: f64 = 40.0;
/// The fewest Welch frames the burst records.
pub const CHECK_BURST_MIN_FRAMES: usize = 16;
/// The burst rises to its level in these steps, dB below it. The response is looked
/// at after each step before the next one.
pub const CHECK_BURST_STEPS_DB: [f64; 3] = [-20.0, -10.0, 0.0];
/// A response this many dB over what the model predicts at a step ends the burst.
pub const CHECK_BURST_MARGIN_DB: f64 = 10.0;

/// How many levels an identification is taken to try before it finds its own, for a
/// time stated ahead of it.
pub const USUAL_LEVEL_STEPS: usize = 4;

/// What a check burst costs a test, stated before either is played: how long the drive
/// plays in the test's own identification, about, and in one check burst, seconds.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct CheckTimes {
    pub identification_s: f64,
    pub burst_s: f64,
}

/// The level a start at level begins at, dB.
pub const START_AT_LEVEL_DB: f64 = -6.0;
/// A line is out when the response is this many dB from what the model predicts for
/// the drive that was played.
pub const START_LINE_DB: f64 = 3.0;
/// The share of its lines that any one control may have out.
pub const START_LINES_OUT: f64 = 0.03;
/// The Welch blocks each comparison on the way to full level rests on.
pub const START_BLOCKS: usize = 16;

/// The overlap of the frames behind [`Spectra`].
pub const SPECTRA_OVERLAP: f64 = 0.5;

/// Welch spectral densities of the drive and the responses to it, one-sided,
/// `G = E[X X^H]` per line: what a stored model is written from.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Spectra {
    /// The responses: the controls in order, then each limit channel that is not one.
    pub channels: Vec<u32>,
    pub controls: usize,
    pub lines: usize,
    pub df_hz: f64,
    /// Hann frames at half overlap.
    pub frames: usize,
    /// The drive's own, V^2/Hz.
    pub g_dd: Vec<f64>,
    /// Response by drive, line-major over `channels`.
    pub g_rd: Vec<(f64, f64)>,
    /// Each response's own, line-major over `channels`.
    pub auto: Vec<f64>,
    /// The controls with one another, line-major, the upper triangle by rows.
    pub g_cc: Vec<(f64, f64)>,
}

impl Spectra {
    /// Of records aligned sample for sample.
    pub fn of(
        drive: &[f64],
        responses: &[Vec<f64>],
        channels: &[u32],
        controls: usize,
        fs_hz: f64,
        nfft: usize,
    ) -> Spectra {
        let (n, lines) = (channels.len(), nfft / 2 + 1);
        let pairs = controls * (controls + 1) / 2;
        let mut out = Spectra {
            channels: channels.to_vec(),
            controls,
            lines,
            df_hz: fs_hz / nfft as f64,
            frames: 0,
            g_dd: vec![0.0; lines],
            g_rd: vec![(0.0, 0.0); lines * n],
            auto: vec![0.0; lines * n],
            g_cc: vec![(0.0, 0.0); lines * pairs],
        };
        let w = crate::window::hann(nfft);
        let length = responses.iter().map(Vec::len).fold(drive.len(), usize::min);
        let frame = |x: &[f64], at: usize| -> Vec<(f64, f64)> {
            let x = &x[at..at + nfft];
            let mean = x.iter().sum::<f64>() / nfft as f64;
            let mut f: Vec<_> = x
                .iter()
                .zip(&w)
                .map(|(x, w)| ((x - mean) * w, 0.0))
                .collect();
            fft_in_place(&mut f);
            f
        };
        // The transform's sign makes its spectra the conjugates of the textbook ones, so
        // `A B^H` is `conj(a) b` of them.
        let cross = |a: (f64, f64), b: (f64, f64)| (a.0 * b.0 + a.1 * b.1, a.0 * b.1 - a.1 * b.0);
        let mut at = 0;
        while at + nfft <= length {
            let x = frame(drive, at);
            let y: Vec<_> = responses.iter().map(|r| frame(r, at)).collect();
            for l in 0..lines {
                out.g_dd[l] += cross(x[l], x[l]).0;
                for (i, y) in y.iter().enumerate() {
                    let g = cross(y[l], x[l]);
                    let to = &mut out.g_rd[l * n + i];
                    *to = (to.0 + g.0, to.1 + g.1);
                    out.auto[l * n + i] += cross(y[l], y[l]).0;
                }
                let mut p = l * pairs;
                for r in 0..controls {
                    for c in r..controls {
                        let g = cross(y[r][l], y[c][l]);
                        out.g_cc[p] = (out.g_cc[p].0 + g.0, out.g_cc[p].1 + g.1);
                        p += 1;
                    }
                }
            }
            out.frames += 1;
            at += nfft / 2;
        }
        let power: f64 = w.iter().map(|w| w * w).sum();
        let scale = 1.0 / (fs_hz * power * out.frames.max(1) as f64);
        for l in 0..lines {
            // One-sided: the lines between zero and the highest stand for two.
            let k = scale * if l == 0 || l + 1 == lines { 1.0 } else { 2.0 };
            out.g_dd[l] *= k;
            out.auto[l * n..(l + 1) * n]
                .iter_mut()
                .for_each(|g| *g *= k);
            let both = [
                &mut out.g_rd[l * n..(l + 1) * n],
                &mut out.g_cc[l * pairs..(l + 1) * pairs],
            ];
            for g in both.into_iter().flatten() {
                *g = (g.0 * k, g.1 * k);
            }
        }
        out
    }

    /// The H1 response of channel `i` of [`Self::channels`] and its coherence with the
    /// drive, per line; zero where the drive or the response is.
    pub fn response(&self, i: usize) -> (Vec<(f64, f64)>, Vec<f64>) {
        let n = self.channels.len();
        (0..self.lines)
            .map(|l| {
                let (d, r, g) = (self.g_dd[l], self.auto[l * n + i], self.g_rd[l * n + i]);
                if d <= 0.0 || r <= 0.0 {
                    return ((0.0, 0.0), 0.0);
                }
                let coherence = (g.0 * g.0 + g.1 * g.1) / (d * r);
                ((g.0 / d, g.1 / d), coherence.clamp(0.0, 1.0))
            })
            .unzip()
    }

    /// The rms over the lines of `band` of a density, one value per line.
    fn rms(&self, band: (usize, usize), of: impl Fn(usize) -> f64) -> f64 {
        ((band.0..band.1).map(|l| of(l).max(0.0)).sum::<f64>() * self.df_hz).sqrt()
    }

    /// The drive's rms over `band`, volts.
    pub fn drive_rms(&self, band: (usize, usize)) -> f64 {
        self.rms(band, |l| self.g_dd[l])
    }

    /// Each channel's rms over `band`, its own units.
    pub fn response_rms(&self, band: (usize, usize)) -> Vec<f64> {
        let n = self.channels.len();
        (0..n)
            .map(|i| self.rms(band, |l| self.auto[l * n + i]))
            .collect()
    }
}

/// What an identification measured, kept for a model to be stored from.
#[derive(Debug, Clone)]
pub struct Identified {
    pub spectra: Spectra,
    /// The delay taken out before the spectra were formed, frames.
    pub lag_frames: usize,
}

/// One channel's response and its coherence, per line.
pub type ChannelResponse = (Vec<(f64, f64)>, Vec<f64>);

/// A stored model's response on this run's lines, for the test's controls
/// in order, then each limit channel that is not one.
#[derive(Debug, Clone, PartialEq)]
pub struct StoredResponse {
    pub channels: Vec<u32>,
    /// Per channel, per line of the whole grid; a number on every line of the band.
    pub h: Vec<Vec<(f64, f64)>>,
    /// Per channel, per line; `None` where the model stores none for the channel.
    pub coherence: Vec<Option<Vec<f64>>>,
    /// What the drive played over the band when the model was measured, V rms.
    pub drive_vrms: f64,
    /// Whether the model holds each channel. One it does not has a response of zero here and
    /// ends no burst.
    pub known: Vec<bool>,
}

impl StoredResponse {
    /// Whether this is of `channels` on `lines` lines, with a number on every line of
    /// `band`.
    /// Whether the model holds channel `i`: one it does not predicts nothing, NaN.
    pub fn predicts(&self, i: usize, rms: f64) -> f64 {
        if self.known.get(i).copied().unwrap_or(false) {
            rms
        } else {
            f64::NAN
        }
    }

    pub fn fits(&self, channels: &[u32], lines: usize, band: (usize, usize)) -> bool {
        let n = channels.len();
        let whole = |h: &Vec<(f64, f64)>| {
            h.len() == lines
                && h[band.0..band.1]
                    .iter()
                    .all(|h| h.0.is_finite() && h.1.is_finite())
        };
        self.channels == channels
            && self.h.len() == n
            && self.known.len() == n
            && self.coherence.len() == n
            && self.h.iter().all(whole)
            && self.coherence.iter().flatten().all(|c| c.len() == lines)
    }

    /// Each channel's response over `band` and the coherence it is trusted by, zero off
    /// the band: the model's, or what `read` measured on this setup where that is lower.
    pub fn held(&self, read: &Spectra, band: (usize, usize)) -> Vec<ChannelResponse> {
        let known = |k: usize| (band.0..band.1).contains(&k);
        (0..self.channels.len())
            .map(|i| {
                let (_, read) = read.response(i);
                let stored = self.coherence[i].as_ref();
                let of = |(k, h): (usize, &(f64, f64))| if known(k) { *h } else { (0.0, 0.0) };
                let trust = |(k, read): (usize, f64)| {
                    let own = stored.map_or(1.0, |c| c[k]);
                    // A model line with no coherence has none to be trusted by.
                    let own = if own.is_finite() { own } else { 0.0 };
                    if known(k) {
                        read.min(own)
                    } else {
                        0.0
                    }
                };
                let h = self.h[i].iter().enumerate().map(of).collect();
                (h, read.into_iter().enumerate().map(trust).collect())
            })
            .collect()
    }
}

/// What a burst recorded.
#[derive(Debug, Clone)]
pub struct CheckBurst {
    pub spectra: Spectra,
    pub lag_frames: usize,
    /// The drive's rms over the band, volts.
    pub drive_rms: f64,
    /// Each channel's rms over the band, its own units.
    pub response_rms: Vec<f64>,
    /// How long the drive played, the steps included, seconds.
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
        drive_rms: f64,
        response_rms: Vec<f64>,
        seconds: f64,
    },
    /// A response reached a limit of the test, so the burst was cut there.
    LimitReached {
        limit: BurstLimit,
        /// What the drive and each response were over the part that was cut, rms.
        drive_rms: f64,
        response_rms: Vec<f64>,
        seconds: f64,
    },
}

/// A limit of the test that a response reached during a burst.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BurstLimit {
    /// The limited channel; `None` is the controls together, against the abort line.
    pub channel_index: Option<u32>,
    /// The line it was reached at; `None` for a limit on the rms.
    pub freq_hz: Option<f64>,
    /// A density at that line, or an rms: the channel's own units.
    pub measured: f64,
    pub limit: f64,
}

/// Each response's own density while a burst plays, over the frames so far. Only new
/// frames are transformed, so a look costs the same however long the burst is.
#[derive(Debug, Clone)]
pub struct BurstWatch {
    window: Vec<f64>,
    scale: f64,
    at: usize,
    frames: usize,
    sums: Vec<Vec<f64>>,
}

/// How far over a ceiling chance alone takes a line, standard deviations.
const LIMIT_CHANCE: f64 = 4.0;

impl BurstWatch {
    pub fn new(channels: usize, fs_hz: f64, nfft: usize) -> BurstWatch {
        let window = crate::window::hann(nfft);
        let power: f64 = window.iter().map(|w| w * w).sum();
        BurstWatch {
            scale: 2.0 / (fs_hz * power),
            window,
            at: 0,
            frames: 0,
            sums: vec![vec![0.0; nfft / 2 + 1]; channels],
        }
    }

    /// The records begin again, at another level.
    pub fn restart(&mut self) {
        (self.at, self.frames) = (0, 0);
        self.sums.iter_mut().flatten().for_each(|s| *s = 0.0);
    }

    /// Take in what the records hold beyond the last look. Whether there was a new frame.
    pub fn add(&mut self, responses: &[&[f64]]) -> bool {
        let nfft = self.window.len();
        let length = responses.iter().map(|r| r.len()).min().unwrap_or(0);
        let before = self.frames;
        while self.at + nfft <= length {
            for (sum, r) in self.sums.iter_mut().zip(responses) {
                let x = &r[self.at..self.at + nfft];
                let mean = x.iter().sum::<f64>() / nfft as f64;
                let of = |(x, w): (&f64, &f64)| ((x - mean) * w, 0.0);
                let mut f: Vec<_> = x.iter().zip(&self.window).map(of).collect();
                fft_in_place(&mut f);
                for (s, f) in sum.iter_mut().zip(&f) {
                    *s += f.0 * f.0 + f.1 * f.1;
                }
            }
            self.frames += 1;
            self.at += (nfft / 2).max(1);
        }
        self.frames > before
    }

    /// The density of response `i` so far, one-sided, per line.
    pub fn density(&self, i: usize) -> Vec<f64> {
        let k = self.scale / self.frames.max(1) as f64;
        self.sums[i].iter().map(|s| s * k).collect()
    }

    /// Whether `density` is over `ceiling` on more than `allowed` lines of `band`, by more
    /// than chance takes a line on the frames so far, or over it by its mean. Answers the
    /// line that is the furthest over, with what was measured and the ceiling. A line whose
    /// ceiling is not finite has none.
    pub fn over(
        &self,
        density: &[f64],
        ceiling: &[f64],
        band: (usize, usize),
        allowed: usize,
    ) -> Option<(usize, f64, f64)> {
        if self.frames == 0 {
            return None;
        }
        // The upper end of a mean of that many squared magnitudes, by the cube root rule.
        let v = 2.0 / (9.0 * 2.0 * self.frames as f64);
        let chance = (1.0 - v + LIMIT_CHANCE * v.sqrt()).powi(3);
        let (mut lines, mut over, mut sum, mut worst) = (0usize, 0usize, 0.0, None);
        for l in band.0..band.1.min(density.len()).min(ceiling.len()) {
            let (m, c) = (density[l], ceiling[l]);
            if !c.is_finite() || c < 0.0 || m <= 0.0 {
                continue;
            }
            let ratio = m / c;
            lines += 1;
            sum += ratio;
            over += usize::from(ratio > chance);
            if worst.is_none_or(|(_, m, c)| ratio > m / c) {
                worst = Some((l, m, c));
            }
        }
        worst.filter(|_| over > allowed || sum >= lines as f64)
    }
}

/// The rms of a record.
pub fn record_rms(x: &[f64]) -> f64 {
    (x.iter().map(|v| v * v).sum::<f64>() / x.len().max(1) as f64).sqrt()
}

/// What one step of a burst says before the next is played.
#[derive(Debug, Clone, PartialEq)]
pub struct StepReading {
    /// The first channel that read too much: its place in [`Spectra::channels`], what it
    /// read and what the model predicts, rms over the band.
    pub over: Option<(usize, f64, f64)>,
    /// Each channel's rms the drive does not explain.
    pub unexplained: Vec<f64>,
    /// Each channel's rms.
    pub response_rms: Vec<f64>,
}

/// Look at a step: what the drive explains of each response against `predicted`, the
/// model's rms at this step, and what it does not explain against that prediction and
/// `noise`, what was there at the first step (empty at the first). A channel the model
/// predicts under its own noise is held to that noise: it does not end a burst below it. One
/// whose prediction is NaN, which the model does not hold, ends none.
pub fn read_step(
    spectra: &Spectra,
    band: (usize, usize),
    predicted: &[f64],
    noise: &[f64],
) -> StepReading {
    let n = spectra.channels.len();
    let margin = 10f64.powf(CHECK_BURST_MARGIN_DB / 20.0);
    let response_rms = spectra.response_rms(band);
    let mut unexplained = Vec::with_capacity(n);
    let mut over = None;
    for (i, &all) in response_rms.iter().enumerate() {
        let (_, coherence) = spectra.response(i);
        let explained = spectra.rms(band, |l| coherence[l] * spectra.auto[l * n + i]);
        let rest = (all * all - explained * explained).max(0.0).sqrt();
        let floor = noise.get(i).copied().unwrap_or(rest);
        let both = predicted[i].hypot(floor);
        let most = if predicted[i] > floor {
            predicted[i]
        } else {
            both
        };
        if explained > margin * most || rest > margin * both {
            over = over.or(Some((i, all, predicted[i])));
        }
        unexplained.push(rest);
    }
    StepReading {
        over,
        unexplained,
        response_rms,
    }
}

/// One comparison of the response with the model's prediction on the way to full level.
#[derive(Debug, Clone, PartialEq)]
pub struct StartCheck {
    pub level_db: f64,
    /// The largest share of any control's lines out, 0 to 1.
    pub lines_out: f64,
    pub passed: bool,
}

/// What a comparison at `level_db` found: `worst` is the largest share of any control's
/// lines out, and that control's channel.
pub fn start_words(level_db: f64, worst: (f64, u32)) -> String {
    format!(
        "at {level_db:.1} dB, {:.1} percent of the lines of control channel {} are more than \
         {START_LINE_DB:.0} dB from the model's prediction, the most of any control ({:.0} \
         percent allowed)",
        100.0 * worst.0,
        worst.1,
        100.0 * START_LINES_OUT
    )
}

/// The share of `lines` on which a response is more than [`START_LINE_DB`] from what the
/// model predicts for the drive that was played. `h` and `coherence` are the H1 response
/// and its coherence with the drive, `model` the model's `|H|^2`.
pub fn lines_out(h: &[(f64, f64)], coherence: &[f64], model: &[f64], lines: &[usize]) -> f64 {
    let out = lines.iter().filter(|&&k| {
        let power = (h[k].0 * h[k].0 + h[k].1 * h[k].1) / coherence[k];
        let db = 10.0 * (power / model.get(k).copied().unwrap_or(0.0)).log10();
        // Not a number (nothing predicted, nothing measured) is out.
        !db.is_finite() || db.abs() > START_LINE_DB
    });
    out.count() as f64 / lines.len().max(1) as f64
}

/// `h` as the rms it gives over `band` for a drive of `vrms` spread as `shape` (a density
/// of 1 V rms).
pub fn predicted_rms(
    h: &[(f64, f64)],
    shape: &[f64],
    vrms: f64,
    band: (usize, usize),
    df_hz: f64,
) -> f64 {
    let on = |l: usize| (h[l].0 * h[l].0 + h[l].1 * h[l].1) * shape[l];
    vrms * ((band.0..band.1).map(on).sum::<f64>() * df_hz).sqrt()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// One line of one channel: what the drive explains of it and what it does not, rms.
    fn step(explained: f64, rest: f64, predicted: f64, noise: &[f64]) -> bool {
        let (e, r) = (explained * explained, rest * rest);
        let s = Spectra {
            channels: vec![1],
            controls: 1,
            lines: 1,
            df_hz: 1.0,
            frames: 16,
            g_dd: vec![1.0],
            g_rd: vec![(explained, 0.0)],
            auto: vec![e + r],
            g_cc: vec![(e + r, 0.0)],
        };
        read_step(&s, (0, 1), &[predicted], noise).over.is_some()
    }

    #[test]
    fn a_limit_is_met_as_soon_as_the_response_is_over_it_and_not_by_chance() {
        let (fs, nfft) = (1024.0, 256);
        let mut state = 7u64;
        let mut noise = || {
            state = state
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (state >> 33) as f64 / (1u64 << 31) as f64 * 2.0 - 1.0
        };
        let x: Vec<f64> = (0..nfft * 40).map(|_| noise()).collect();
        // White, a third in square, over 512 Hz.
        let (true_density, band) = (1.0 / 3.0 / 512.0, (10, 120));
        let looks = |ceiling: f64, allowed: usize| {
            let mut w = BurstWatch::new(1, fs, nfft);
            let ceiling = vec![ceiling; 129];
            (1..=40).find(|k| {
                w.add(&[&x[..k * nfft]]);
                w.over(&w.density(0), &ceiling, band, allowed).is_some()
            })
        };
        assert_eq!(looks(true_density / 20.0, 0), Some(1), "in the first block");
        assert_eq!(looks(true_density * 2.0, 0), None, "never by chance");
        assert_eq!(looks(f64::INFINITY, 0), None);
        assert!(looks(true_density / 1.3, 0).is_some(), "by its mean");
        // The same density as the spectra a model is read by.
        let mut w = BurstWatch::new(1, fs, nfft);
        w.add(&[&x[..1000]]);
        w.add(&[&x]);
        let s = Spectra::of(&x, std::slice::from_ref(&x), &[1], 1, fs, nfft);
        assert!((w.density(0)[20] / s.auto[20] - 1.0).abs() < 1e-12);
    }

    #[test]
    fn a_channel_predicted_under_its_noise_ends_no_burst_below_it() {
        // Chance alone lets a drive explain some of a noise: 30 times what is predicted
        // here, and a third of the noise.
        assert!(!step(0.03, 0.1, 0.001, &[]));
        assert!(!step(0.03, 0.1, 0.001, &[0.1]));
        // Ten decibels over its noise it does, explained or not.
        assert!(step(0.4, 0.1, 0.001, &[0.1]));
        assert!(step(0.0, 0.4, 0.001, &[0.1]));
        // Over its noise a channel is held to the prediction.
        assert!(step(0.4, 0.05, 0.1, &[0.05]));
        assert!(!step(0.3, 0.05, 0.1, &[0.05]));
    }

    /// Two responses, the second of them the drive four frames late and turned over.
    #[test]
    fn the_spectra_are_densities_in_the_stated_convention() {
        let (fs, nfft, n) = (1024.0, 256, 256 * 40);
        let mut state = 1u64;
        let mut noise = || {
            state = state
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (state >> 33) as f64 / (1u64 << 31) as f64 * 2.0 - 1.0
        };
        let x: Vec<f64> = (0..n).map(|_| noise()).collect();
        let half: Vec<f64> = x.iter().map(|v| 0.5 * v).collect();
        let late: Vec<f64> = (0..n)
            .map(|k| if k < 4 { 0.0 } else { -2.0 * x[k - 4] })
            .collect();
        let s = Spectra::of(&x, &[half, late], &[3, 7], 2, fs, nfft);
        assert_eq!((s.lines, s.frames, s.df_hz), (129, 79, 4.0));
        // The rms over every line is the signal's.
        let rms = (x.iter().map(|v| v * v).sum::<f64>() / n as f64).sqrt();
        assert!((s.drive_rms((0, 129)) / rms - 1.0).abs() < 0.03);
        let (h, coherence) = s.response(0);
        assert!((h[20].0 - 0.5).abs() < 1e-9 && h[20].1.abs() < 1e-9);
        assert!(coherence[20] > 1.0 - 1e-9);
        // Late by 4 frames at line 20, 80 Hz: the phase falls by 2 pi 80 4 / 1024.
        let (h, _) = s.response(1);
        let turn = -2.0 * std::f64::consts::PI * 80.0 * 4.0 / 1024.0;
        let want = (-2.0 * turn.cos(), -2.0 * turn.sin());
        assert!(
            (h[20].0 - want.0).abs() < 0.1 && (h[20].1 - want.1).abs() < 0.1,
            "{h:?}"
        );
        // The first with the second: E[y1 y2*] = 0.5 G_dd conj(H2).
        let (g, d) = (s.g_cc[20 * 3 + 1], s.g_dd[20]);
        assert!((g.0 / d - 0.5 * h[20].0).abs() < 1e-3);
        assert!((g.1 / d + 0.5 * h[20].1).abs() < 1e-3);
        assert!((s.g_cc[20 * 3].0 / s.auto[20 * 2] - 1.0).abs() < 1e-12);
    }
}
