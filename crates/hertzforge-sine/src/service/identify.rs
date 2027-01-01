//! The identification's level, length and estimate.
//!
//! # The level
//!
//! `level_db` is the control response's in-band rms against the test's own
//! ([`spec_reference_grms`]), as in Random. Nothing is known about the article's gain
//! before the first reading, so the drive is found first, in short steps from far under any
//! drive the test would use ([`hertzforge_dsp::level_search`], Random's walk): each step's
//! measured gain gives the next drive, at most 20 dB up. The drive ceiling bounds every
//! sample of every step and of the burst, whatever the level asks for.
//!
//! # Each step is a whole play, parked at both ends
//!
//! The next drive is not known until a step has been read, and on a station that holds the
//! drive for a second its response is a second behind. So no step waits for the next one with
//! the output running: a step starts the output, plays noise that rises from zero and returns
//! to it, plays silence until the response has arrived, and pauses the station
//! ([`SineService::play_identification`]). The output is never live without samples to play
//! and never stepped; the reading is worked out with it at rest. It is the start and the
//! pause the burst, the review and the engage already go through, with their checks: a pause
//! that lost the station's delay ends the identification.
//!
//! # The estimate
//!
//! The burst starts and ends at rest, so its whole record is transformed at once and the
//! spectra are averaged over a width that grows with frequency, as a resonance's does
//! ([`hertzforge_dsp::frf::h1_over_width`]). Blocks of one length had to be as long as the
//! lowest frequency needs, eight times over.

use super::*;
use hertzforge_dsp::frf::{h1_over_width, H1OverWidth};
use hertzforge_dsp::level_search::{LevelMove, LevelReading, LevelSearch, START_OF_CEILING};

/// The resonance sharpness the identification resolves: its averaging is a third as wide as a
/// resonance this sharp, at every frequency, and its lines are no wider than a quarter of one.
const Q_TARGET: f64 = 50.0;

/// The averaging's width as a fraction of the bandwidth of a resonance of [`Q_TARGET`]. At
/// one third such a peak reads 0.3 dB low.
const WIDTH_OF_BANDWIDTH: f64 = 1.0 / 3.0;

/// The averages the lowest frequency gets, which set the burst's length: a line's width
/// times the seconds played.
const LEAST_AVERAGES: f64 = 4.0;

/// The least seconds the burst plays, for a band that starts high.
const LEAST_S: f64 = 8.0;

/// The widest averaging, Hz. A delay the alignment left in the record turns the phase over
/// the width; at this one 10 ms cost the coherence 0.5 %.
const WIDEST_HZ: f64 = 4.0;

/// The fewest points of the published grid's transform, and the most.
const GRID_POINTS: (usize, usize) = (16_384, 1 << 20);

/// The least seconds a level step plays, and the cycles of the lowest frequency it plays.
const STEP_S: f64 = 3.0;
const STEP_CYCLES: f64 = 60.0;

/// Silence played after the noise, past the delay known so far, s: the response rings out
/// and is recorded whole.
const TAIL_S: f64 = 0.5;

/// The ceiling is held in the samples the output is given, which are single precision.
const UNDER_CEILING: f64 = 1.0 - 1e-6;

/// The identification grid's transform length at `fs`, for a band (or a dwell) that starts
/// at `f_lo`: lines no wider than a quarter of the narrowest resonance resolved there.
fn grid_nfft(f_lo: f64, fs: f64) -> usize {
    let df = (f_lo.max(1.0) / Q_TARGET / 4.0).max(0.05);
    let mut nfft = GRID_POINTS.0;
    while fs / nfft as f64 > df && nfft < GRID_POINTS.1 {
        nfft *= 2;
    }
    nfft
}

/// The averaging's width at `f`, Hz, over a record of `record_s`, for a band starting at
/// `f_lo`. Constant below the band.
fn width_hz(f: f64, f_lo: f64, record_s: f64) -> f64 {
    let bandwidth = f.max(f_lo).max(1.0) / Q_TARGET;
    (WIDTH_OF_BANDWIDTH * bandwidth)
        .min(WIDEST_HZ)
        .max(LEAST_AVERAGES / record_s.max(1e-9))
}

/// How many frames the identification burst plays for a band (or a dwell) that starts at
/// `f_lo`, at `fs`: 30 s at 20 Hz. The level steps before it are on top
/// ([`identification_most_s`]).
pub fn sysid_burst_frames(f_lo: f64, fs: f64) -> usize {
    let s = LEAST_AVERAGES * Q_TARGET / WIDTH_OF_BANDWIDTH / f_lo.max(1.0);
    ((s.max(LEAST_S) * fs).ceil() as usize).min(8 * GRID_POINTS.1)
}

fn step_frames(f_lo: f64, fs: f64) -> usize {
    ((STEP_S.max(STEP_CYCLES / f_lo.max(1.0)) * fs).ceil() as usize).min(8 * GRID_POINTS.1)
}

/// The longest an identification plays, seconds: every level step the search may take, and
/// the burst. `held_s` is the longest a station holds the drive.
pub fn identification_most_s(f_lo: f64, fs: f64, held_s: f64) -> f64 {
    let quiet = held_s + TAIL_S;
    let steps = hertzforge_dsp::level_search::MAX_PROBES as f64;
    steps * (step_frames(f_lo, fs) as f64 / fs + quiet)
        + sysid_burst_frames(f_lo, fs) as f64 / fs
        + quiet
}

/// The test's own level the identification is set against, g rms: over a band, the rms of
/// the profile's sine averaged evenly in log frequency, as a sweep spends its time; for a
/// dwell, the target at the tone. `None` when the profile has no target in the band.
pub fn spec_reference_grms(profile: &SineProfile, band: (f64, f64)) -> Option<f64> {
    const POINTS: usize = 4000;
    let (lo, hi) = band;
    let ms = if (hi - lo).abs() < 1e-6 {
        profile.target_accel_g_pk(lo)?.powi(2) / 2.0
    } else {
        let (sum, n) = (0..POINTS)
            .filter_map(|k| {
                let at = (k as f64 + 0.5) / POINTS as f64;
                profile.target_accel_g_pk(lo * (hi / lo).powf(at))
            })
            .fold((0.0, 0usize), |(s, n), g| (s + g * g / 2.0, n + 1));
        if n == 0 {
            return None;
        }
        sum / n as f64
    };
    (ms.is_finite() && ms > 0.0).then(|| ms.sqrt())
}

/// The target for the grid's line at `f`. A line within one step outside the profile takes
/// the profile's value at its edge: the grid seldom has a line on the edge itself, and a
/// prediction there needs the lines both sides of it.
pub(super) fn target_at_line(profile: &SineProfile, f: f64, df: f64) -> Option<f64> {
    let (lo, hi) = (profile.rows.first()?.freq_hz, profile.rows.last()?.freq_hz);
    let at = f.clamp(lo, hi);
    ((f - at).abs() < df).then(|| profile.target_accel_g_pk(at))?
}

/// `s` seconds of rest after the noise.
fn with_quiet(mut drive: Vec<f64>, frames: usize) -> Vec<f64> {
    drive.resize(drive.len() + frames, 0.0);
    drive
}

/// Noise whose largest sample is 1, and its rms while it is at its level (its tapered ends
/// left out).
fn unit_burst(n: usize, seed: u64, band: (f64, f64), fs: f64) -> (Vec<f64>, f64) {
    let unit = sysid_burst(n, seed, band, fs, 1.0);
    let t = ((SYSID_BURST_TAPER_S * fs).round() as usize).min(n / 8);
    let level = &unit[t..n - t];
    let rms = (level.iter().map(|x| x * x).sum::<f64>() / level.len().max(1) as f64).sqrt();
    (unit, rms)
}

/// What a record's response reads in `band` at the drive's level, rms.
fn level_reading(
    est: &H1OverWidth,
    band: (f64, f64),
    at_level_s: f64,
    record_s: f64,
) -> LevelReading {
    let (mut total, mut correlated) = (0.0f64, 0.0f64);
    for k in 1..est.h.len() {
        let f = k as f64 * est.df_hz;
        if f < band.0 || f > band.1 {
            continue;
        }
        total += est.response_esd[k] * est.df_hz;
        // The share noise reads by chance comes off the sum and not off each line: held at 0
        // line by line, the lines that read under it could not cancel those over it.
        correlated += est.response_esd[k] * est.df_hz * est.coherence_less_chance(k);
    }
    let correlated = correlated.clamp(0.0, total);
    // The drive plays for less than the record, the noise all through it.
    let explained = correlated / at_level_s.max(1e-9);
    LevelReading {
        total_rms: (explained + (total - correlated) / record_s.max(1e-9)).sqrt(),
        correlated_rms: explained.sqrt(),
    }
}

pub(super) fn sig3(v: f64) -> String {
    if v == 0.0 || !v.is_finite() {
        return format!("{v}");
    }
    let d = (2 - v.abs().log10().floor() as i32).max(0);
    format!("{:.*}", d as usize, v)
}

/// What the burst brought back, aligned.
pub(super) struct Identified {
    pub est: H1OverWidth,
    pub nfft: usize,
}

impl SineService {
    /// Play one part of the identification from rest to rest: start the station, play
    /// `drive`, which begins and ends at zero, and pause it. The burst's previews go to the
    /// sink when `show` is set.
    fn play_identification(&mut self, drive: &[f64], show: bool) -> Result<Vec<f64>, ServiceError> {
        // Stop and Abort raise the flag; between two plays nothing else would read it.
        if self.sysid_cancel.load(Ordering::Acquire) {
            return Err(ServiceError::BadState(
                "identification CANCELLED between two plays; the output is at rest".into(),
            ));
        }
        if self.device_parked {
            self.arm_for_engage()?;
            self.unpark_for_engage()?;
        } else {
            self.start_device()?;
        }
        let response = self.drive_burst(drive, show)?;
        self.park_after_sysid()?;
        Ok(response)
    }

    /// The burst's drive, V rms: step it until the in-band response correlated with the drive
    /// is the test's level plus `sysid_level_db`. `least_rms` is the burst's own rms at a
    /// largest sample of 1, so that neither a step nor the burst passes the drive ceiling.
    /// Also the delay the steps found, frames.
    fn sysid_drive_for_level(
        &mut self,
        least_rms: f64,
        band: (f64, f64),
    ) -> Result<(f64, Option<usize>), ServiceError> {
        let (fs, f_lo) = (self.sample_rate_hz, self.band.0);
        let level_db = self.cfg.sysid_level_db;
        let target = self
            .identification_reference_grms()
            .map(|g| g * 10f64.powf(level_db / 20.0))
            .ok_or_else(|| {
                ServiceError::BadState("the profile has no target in the run's band".into())
            })?;
        let n = step_frames(f_lo, fs);
        let (unit, unit_rms) = unit_burst(n, self.sysid_seed, self.band, fs);
        let at_level_s = unit.iter().map(|x| x * x).sum::<f64>() / fs / unit_rms.powi(2);
        let ceiling = self.cfg.drive_vpk_ceiling * unit_rms.min(least_rms) * UNDER_CEILING;
        let mut search = LevelSearch::new(target, ceiling * START_OF_CEILING, ceiling);
        let mut lag: Option<usize> = None;
        loop {
            let v = search.drive();
            let lead = self.held_lead();
            let quiet = lag.unwrap_or(lead).max(lead) + (TAIL_S * fs) as usize;
            let drive = with_quiet(unit.iter().map(|x| x * v / unit_rms).collect(), quiet);
            let response = self.play_identification(&drive, false)?;
            if lag.is_none() {
                let (found, _, _, diag) = self.lag_after(lead, &drive, &response);
                lag = diag.applied.then_some(found);
            }
            let (drive, response) = aligned(drive, response, lag.unwrap_or(lead));
            let record_s = drive.len() as f64 / fs;
            let est = h1_over_width(&drive, &response, fs, grid_nfft(f_lo, fs), |f| {
                width_hz(f, f_lo, record_s)
            });
            let reading = level_reading(&est, band, at_level_s, record_s);
            let verdict = search.judge(reading, lag.is_some());
            let step = search.probes();
            if let Some((quietest, noise)) = verdict.grew {
                self.log.push(EventKind::Note {
                    text: format!(
                        "identification level step {step}: the response the drive does not \
                         explain grew with the drive, from {} to {} g rms; the level is judged \
                         on the total response from here",
                        sig3(quietest),
                        sig3(noise)
                    ),
                });
            }
            self.log.push(EventKind::Note {
                text: format!(
                    "identification level step {step}: drive {} rms, control {} g rms ({} g rms \
                     correlated with the drive) against {} g rms ({:+.1} dB)",
                    volts3(v),
                    sig3(reading.total_rms),
                    sig3(reading.correlated_rms),
                    sig3(target),
                    verdict.error_db
                ),
            });
            match verdict.next {
                LevelMove::Reached => return Ok((v, lag)),
                LevelMove::Next => {}
                LevelMove::GaveUp => {
                    return Err(ServiceError::SysIdLevelUnreachable {
                        level_db,
                        target_rms: target,
                        reached_rms: verdict.judged_rms,
                        noise_rms: reading.uncorrelated_rms(),
                        drive_vrms: search.drive(),
                        ceiling_vrms: ceiling,
                        ceiling_vpk: self.cfg.drive_vpk_ceiling,
                        probes: step,
                    })
                }
            }
        }
    }

    /// The level the identification is set against, g rms ([`spec_reference_grms`] on the
    /// adopted band).
    pub fn identification_reference_grms(&self) -> Option<f64> {
        spec_reference_grms(&self.cfg.profile, self.band)
    }

    /// The delay of `response` behind `drive`, searched after the `lead` the station holds.
    fn lag_after(
        &self,
        lead: usize,
        drive: &[f64],
        response: &[f64],
    ) -> (usize, f64, usize, LagDiag) {
        let lead = lead.min(response.len());
        let (lag, peak, searched, diag) =
            measured_pipeline_lag(drive, &response[lead..], self.sample_rate_hz);
        let lag = if diag.applied { lead + lag } else { lag };
        (lag, peak, searched, diag)
    }

    /// Find the level, play the burst at it, and estimate the plant from it. Leaves the
    /// station parked with the drive at zero.
    pub(super) fn identify(&mut self, pretest_frames: usize) -> Result<Identified, ServiceError> {
        let (fs, f_lo) = (self.sample_rate_hz, self.band.0);
        let nfft = grid_nfft(f_lo, fs);
        let n = pretest_frames.max(sysid_burst_frames(f_lo, fs));
        let band = identification_band(self.band, fs / nfft as f64);
        let (unit, unit_rms) = unit_burst(n, self.sysid_seed, self.band, fs);
        let at_level_s = unit.iter().map(|x| x * x).sum::<f64>() / fs / unit_rms.powi(2);
        let (v, found) = self.sysid_drive_for_level(unit_rms, band)?;

        let (burst_lo, burst_hi) = sysid_burst_band(self.band, fs);
        self.log.push(EventKind::Note {
            text: format!(
                "identification burst: noise band-limited to {burst_lo:.1} to {burst_hi:.1} Hz, \
                 {} s, {} rms, peak {} pk (drive ceiling {} V)",
                (n as f64 / fs * 10.0).round() / 10.0,
                volts3(v),
                volts3(v / unit_rms),
                self.cfg.drive_vpk_ceiling
            ),
        });
        let lead = self.held_lead();
        let quiet = found.unwrap_or(lead).max(lead) + (TAIL_S * fs) as usize;
        let drive = with_quiet(unit.iter().map(|x| x * v / unit_rms).collect(), quiet);
        let response = self.play_identification(&drive, true)?;

        // ALIGN drive and response by the pipeline lag - MEASURED, not derived.
        //
        // On a hardware station the response trails the drive by the output lookahead, the
        // device group delay, AND device/USB FIFO depths no caps field reports. H and
        // coherence correlate the two SIGNALS, so without the shift every line pairs the
        // drive with a DIFFERENT stretch of the response, and in-band coherence on a
        // perfectly coherent jumpered wire reads far below 1.
        //
        // A peak that is not decisively above the correlation floor leaves the alignment OFF:
        // a wrong confident shift would MANUFACTURE coherence where there is none, and
        // refusing exactly that run is the gate's whole job.
        let (lag, peak, searched, diag) = self.lag_after(lead, &drive, &response);
        self.sysid_lag_frames = lag;
        self.log.push(EventKind::Note {
            text: format!(
                "sysID align: record {} samples, nfft {nfft}, lag {lag} frames, peak {peak:.3}, \
                 searched {searched} lags; {diag}",
                drive.len()
            ),
        });
        let (drive, response) = aligned(drive, response, lag);
        let record_s = drive.len() as f64 / fs;
        let est = h1_over_width(&drive, &response, fs, nfft, |f| width_hz(f, f_lo, record_s));
        self.identify_inputs(&drive, lag, nfft, band);
        let read = level_reading(&est, band, at_level_s, record_s);
        let against = self
            .identification_reference_grms()
            .map_or(f64::NAN, |g| 20.0 * (read.correlated_rms / g).log10());
        self.log.push(EventKind::Note {
            text: format!(
                "identification: the control response was {} g rms, {} g rms of it correlated \
                 with the drive, {against:+.1} dB against the test's level ({:+} dB asked)",
                sig3(read.total_rms),
                sig3(read.correlated_rms),
                self.cfg.sysid_level_db
            ),
        });
        Ok(Identified { est, nfft })
    }

    /// Each input read against the burst as the control is, for the review. The station is
    /// at rest meanwhile; a stop leaves the inputs not yet read out of the list.
    fn identify_inputs(&mut self, drive: &[f64], lag: usize, nfft: usize, band: (f64, f64)) {
        let (fs, f_lo) = (self.sample_rate_hz, self.band.0);
        let record_s = drive.len() as f64 / fs;
        let inputs = std::mem::take(&mut self.burst_inputs);
        let indices = self.input_channel_indices(inputs.len());
        self.identified.clear();
        for (samples, channel_index) in inputs.into_iter().zip(indices) {
            if self.sysid_cancel.load(Ordering::Acquire) {
                return;
            }
            let largest = samples.iter().fold(0.0f32, |m, x| m.max(x.abs())) as f64;
            let response: Vec<f64> = samples
                .iter()
                .skip(if lag < samples.len() { lag } else { 0 })
                .map(|x| f64::from(*x))
                .collect();
            drop(samples);
            let est = h1_over_width(drive, &response, fs, nfft, |f| width_hz(f, f_lo, record_s));
            self.identified.push(IdentifiedChannel::read(
                channel_index,
                largest,
                &est,
                band,
                record_s,
            ));
        }
    }
}

/// How far, in standard deviations of what noise alone reads, an input's mean coherence has
/// to stand over the noise's mean to count as an answer to the drive.
const ANSWER_SIGMAS: f64 = 6.0;

/// What one input gave through the burst.
#[derive(Debug, Clone, PartialEq)]
pub struct IdentifiedChannel {
    pub channel_index: u32,
    /// It followed the drive; otherwise it read nothing, or noise with no trace of the drive.
    pub heard: bool,
    /// The response the drive explains over the rest in the band, dB.
    pub snr_db: Option<f64>,
    /// `|H|` on the lines of [`FrfDisplay::freqs`], in the input's unit per volt, with the
    /// part noise adds taken off. Empty when it was not heard.
    pub gain: Vec<f64>,
    /// The largest sample it read.
    pub largest: f64,
}

impl IdentifiedChannel {
    fn read(
        channel_index: u32,
        largest: f64,
        est: &H1OverWidth,
        band: (f64, f64),
        record_s: f64,
    ) -> IdentifiedChannel {
        let (mut n, mut mean, mut chance, mut total, mut explained) = (0.0, 0.0, 0.0, 0.0, 0.0);
        for k in 1..est.h.len() {
            let f = k as f64 * est.df_hz;
            if f < band.0 || f > band.1 {
                continue;
            }
            n += 1.0;
            mean += est.raw_coherence[k];
            chance += 1.0 / est.averages[k].max(1.0);
            total += est.response_esd[k];
            explained += est.response_esd[k] * est.coherence_less_chance(k);
        }
        (mean, chance) = (mean / n, chance / n);
        // Lines share their noise over the averaging's width, which over the record is as many
        // averages: that leaves the mean of the band this spread.
        let spread = (chance / (n * est.df_hz * record_s)).sqrt();
        // Written so that an input that read something other than a number is not heard.
        let heard = mean > chance + ANSWER_SIGMAS * spread;
        let snr = explained / (total - explained).max(total * 1e-12);
        IdentifiedChannel {
            channel_index,
            heard,
            snr_db: (heard && snr > 0.0).then(|| 10.0 * snr.log10()),
            gain: if heard {
                (1..est.h.len())
                    .map(|k| {
                        let (re, im) = est.h[k];
                        let raw = est.raw_coherence[k];
                        let share = if raw > 0.0 {
                            (est.coherence_less_chance(k) / raw).max(0.0)
                        } else {
                            0.0
                        };
                        re.hypot(im) * share.sqrt()
                    })
                    .collect()
            } else {
                Vec::new()
            },
            largest,
        }
    }
}

/// The record with the response moved up by `lag` frames onto the drive that made it.
fn aligned(mut drive: Vec<f64>, mut response: Vec<f64>, lag: usize) -> (Vec<f64>, Vec<f64>) {
    if lag > 0 && lag < response.len() {
        response.drain(..lag);
        drive.truncate(response.len());
    }
    (drive, response)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Gaussian noise from a small generator of its own.
    fn noise(seed: u64, n: usize) -> Vec<f64> {
        let mut s = seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1;
        let mut uniform = || {
            s ^= s << 13;
            s ^= s >> 7;
            s ^= s << 17;
            (s >> 11) as f64 / (1u64 << 53) as f64
        };
        (0..n)
            .map(|_| {
                let r = (-2.0 * uniform().max(1e-300).ln()).sqrt();
                r * (std::f64::consts::TAU * uniform()).cos()
            })
            .collect()
    }

    /// The input `of` the burst on a band, read as the identification reads it.
    fn read(
        band: (f64, f64),
        of: impl Fn(&[f64], u64) -> Vec<f64>,
        seed: u64,
    ) -> IdentifiedChannel {
        let fs = 2048.0;
        let n = sysid_burst_frames(band.0, fs);
        let drive = with_quiet(sysid_burst(n, seed, band, fs, 1.0), (TAIL_S * fs) as usize);
        let record_s = drive.len() as f64 / fs;
        let response = of(&drive, seed + 1000);
        let largest = response.iter().fold(0.0f64, |m, x| m.max(x.abs()));
        let nfft = grid_nfft(band.0, fs);
        let est = h1_over_width(&drive, &response, fs, nfft, |f| {
            width_hz(f, band.0, record_s)
        });
        IdentifiedChannel::read(3, largest, &est, band, record_s)
    }

    #[test]
    fn noise_alone_never_reads_as_an_answer_and_a_buried_response_does() {
        for band in [(50.0, 500.0), (5.0, 20.0), (80.0, 320.0)] {
            let alone = |d: &[f64], seed| noise(seed, d.len());
            let buried = |d: &[f64], seed| -> Vec<f64> {
                let rms = (d.iter().map(|x| x * x).sum::<f64>() / d.len() as f64).sqrt();
                let n = noise(seed, d.len());
                d.iter().zip(&n).map(|(d, n)| d / rms / 3.0 + n).collect()
            };
            for seed in 1..=20 {
                assert!(!read(band, alone, seed).heard, "{band:?} {seed}");
                let b = read(band, buried, seed);
                assert!(b.heard, "{band:?} {seed}");
            }
        }
    }

    #[test]
    fn a_dead_input_says_nothing_and_a_live_one_gives_its_gain() {
        let band = (50.0, 500.0);
        for of in [0.0, 0.25, f64::NAN] {
            let r = read(band, |d, _| vec![of; d.len()], 7);
            assert!(!r.heard && r.gain.is_empty() && r.snr_db.is_none(), "{of}");
        }
        let r = read(
            band,
            |d, seed| {
                let n = noise(seed, d.len());
                d.iter().zip(&n).map(|(d, n)| 4.0 * d + 1e-3 * n).collect()
            },
            7,
        );
        let df = 2048.0 / grid_nfft(band.0, 2048.0) as f64;
        let at = (200.0 / df).round() as usize - 1;
        assert!((r.gain[at] - 4.0).abs() < 0.01, "{}", r.gain[at]);
        assert!(r.snr_db.unwrap() > 30.0, "{:?}", r.snr_db);
    }
}
