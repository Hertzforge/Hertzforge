//! What the identification predicts of the test at full level, for the operator to
//! read while the run holds for review: the drive the loop will settle on, the
//! control against its alarm and abort bands, and every channel's own response.
//!
//! The article is taken to be linear: each response is the identified gain times
//! the drive, plus the part of the identification's response the drive did not
//! explain (its noise, which does not grow with the level). Where that cannot be
//! said (a line whose coherence is under the trust gate's floor, a channel that did
//! not answer) the prediction says so instead of giving a number.
//!
//! Nothing here changes what the run does.

use super::*;
use hertzforge_dsp::check_burst::noise_crest;

/// One g in in/s².
const G_IN_S2: f64 = 386.0886;
/// The kinematic monitor's integrator corner ([`RandomService::build_kinematic`]).
const HP_HZ: f64 = 5.0;
/// How far, in standard deviations of what pure noise reads, a channel's mean
/// coherence has to stand over the noise's mean to count as an answer to the drive.
const ANSWER_SIGMAS: f64 = 6.0;
/// The full-level time assumed for a peak when the schedule holds none.
pub const PEAK_TIME_S: f64 = 60.0;

/// The highest peak to expect over the rms of Gaussian noise under `top_hz`, in `seconds` of it.
pub fn expected_crest(top_hz: f64, seconds: f64) -> f64 {
    (2.0 * (2.0 * top_hz * seconds).max(2.0).ln()).sqrt()
}

/// The quantities the kinematic monitor judges from acceleration in g: each one's unit, how
/// many times it is integrated, and its scale.
pub const AXES: [(&str, i32, f64); 3] = [
    ("g", 0, 1.0),
    ("in/s", 1, G_IN_S2),
    ("mil", 2, G_IN_S2 * 1000.0),
];

/// The power gain at `hz` of one of [`AXES`], over the monitor's corner.
pub fn axis_gain2(hz: f64, order: i32, scale: f64) -> f64 {
    let pass = hz * hz / (hz * hz + HP_HZ * HP_HZ);
    let k1 = pass / (std::f64::consts::TAU * hz).powi(2);
    k1.powi(order) * scale * scale
}

/// The rms of a density by line from 0 Hz in each of [`AXES`].
pub fn axes_rms(psd: &[f64], df_hz: f64) -> [f64; 3] {
    AXES.map(|(_, order, scale)| {
        (1..psd.len())
            .map(|k| psd[k].max(0.0) * axis_gain2(k as f64 * df_hz, order, scale) * df_hz)
            .sum::<f64>()
            .sqrt()
    })
}

/// The drive the loop is predicted to settle on at the top level.
#[derive(Debug, Clone, PartialEq)]
pub struct DrivePrediction {
    pub vrms: f64,
    /// What the control asks for, before the drive ceiling holds it.
    pub asked_vrms: f64,
    pub ceiling_vrms: f64,
    pub at_ceiling: bool,
    pub abort_vrms: Option<f64>,
}

/// The control composite against its bands, on the lines that can be predicted.
#[derive(Debug, Clone, PartialEq)]
pub struct ControlPrediction {
    /// The control lines, and how many of them have too little coherence to predict.
    pub lines: usize,
    pub unknown_lines: usize,
    /// Lines outside the alarm band (the abort band's included) and the abort band.
    pub alarm_lines: usize,
    pub abort_lines: usize,
    /// How many lines past the abort band end the run.
    pub abort_at: usize,
    /// The line furthest from the reference among those: its frequency and dB.
    pub worst: Option<(f64, f64)>,
}

impl ControlPrediction {
    pub fn aborts(&self) -> bool {
        self.abort_lines >= self.abort_at
    }
}

/// What a channel gave during the identification.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Answer {
    /// It followed the drive.
    Heard,
    /// It read nothing at all, or noise with no trace of the drive.
    Dead,
    /// This run did not measure it, or not for long enough to tell.
    NotMeasured,
}

/// A channel's own abort limit against its predicted peak.
#[derive(Debug, Clone, PartialEq)]
pub struct PeakLimit {
    /// `"g"`, `"in/s"` or `"mil"`.
    pub unit: &'static str,
    pub peak: f64,
    pub limit: f64,
    /// Reached more likely than not; otherwise reached once in a hundred runs.
    pub likely: bool,
}

/// Whether a limit is predicted to act at full level: the lines it holds the drive down on,
/// or, holding none, how far under it the channel stays.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LimitPrediction {
    pub lines: usize,
    pub cut_db: f64,
    /// The first and last line it holds, Hz; `None` when it holds none.
    pub band_hz: Option<(f64, f64)>,
    /// The line the channel comes nearest its limit on, Hz, and how far under it is there,
    /// dB; `None` when it holds a line, or no line of the band has a ceiling.
    pub nearest: Option<(f64, f64)>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ChannelPrediction {
    pub channel: u32,
    pub control: bool,
    /// Its response limit, when it has one.
    pub limit: Option<LimitPrediction>,
    pub answer: Answer,
    /// The response the drive explains over the rest, dB, at the identification's level.
    pub snr_db: Option<f64>,
    /// The predicted rms over the band, and the highest peak to expect, in its own unit.
    pub rms: Option<f64>,
    pub peak: Option<f64>,
    /// The abort limits of its own that peak reaches.
    pub limits_reached: Vec<PeakLimit>,
    /// The input range the peak is predicted to overload.
    pub over_range: Option<f64>,
    /// It reached its input range while the identification played.
    pub overloaded: bool,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SysidReview {
    /// The level the prediction is for: the schedule's last.
    pub level_db: f64,
    pub drive: DrivePrediction,
    pub control: ControlPrediction,
    /// Every enabled input the run measures, the controls and limits first.
    pub channels: Vec<ChannelPrediction>,
}

/// One channel as the identification measured it, over the whole grid.
#[derive(Debug, Clone)]
pub struct Measured {
    pub answer: Answer,
    pub snr_db: Option<f64>,
    /// `|H|²` with the part noise adds taken off; may be negative on a noisy line, so
    /// that a band's sum is right. Empty when it did not answer.
    pub gain: Vec<f64>,
    /// The density the drive does not explain.
    pub noise: Vec<f64>,
}

impl Measured {
    /// Channel `i` of the identification's spectra `s`, over the lines `lo..hi` it drove.
    pub fn of(
        s: &hertzforge_dsp::check_burst::Spectra,
        i: usize,
        (lo, hi): (usize, usize),
    ) -> Self {
        let (n, nbins) = (s.channels.len(), s.lines);
        let auto: Vec<f64> = (0..nbins).map(|l| s.auto[l * n + i]).collect();
        let (_, coherence) = s.response(i);
        let bias = noise_coherence(s.frames);
        let total: f64 = auto[lo..hi].iter().sum();
        let answer = if total.is_finite() && total > 1e-24 {
            answer(&coherence[lo..hi], s.frames)
        } else {
            Answer::Dead
        };
        if answer != Answer::Heard {
            return Measured {
                answer,
                snr_db: None,
                gain: Vec::new(),
                noise: auto
                    .iter()
                    .map(|a| if a.is_finite() { *a } else { 0.0 })
                    .collect(),
            };
        }
        let noise: Vec<f64> = auto
            .iter()
            .zip(&coherence)
            .map(|(a, c)| a * (1.0 - c) / (1.0 - bias))
            .collect();
        let gain: Vec<f64> = (0..nbins)
            .map(|l| {
                let d = s.g_dd[l];
                if d > 0.0 && (lo..hi).contains(&l) {
                    (auto[l] - noise[l]) / d
                } else {
                    0.0
                }
            })
            .collect();
        let rest: f64 = noise[lo..hi].iter().sum();
        let snr = (total - rest).max(0.0) / rest.max(total * 1e-12);
        Measured {
            answer,
            snr_db: (snr > 0.0).then(|| 10.0 * snr.log10()),
            gain,
            noise,
        }
    }
}

/// The coherence pure noise reads over `frames` Hann blocks at 50 % overlap (see
/// `level_step_reading`).
fn noise_coherence(frames: usize) -> f64 {
    ((1.0 + 2.0 / 36.0) / frames.max(1) as f64).min(0.5)
}

/// Whether a channel with this `coherence` with the drive over a band, from `frames`
/// blocks, followed the drive or read noise alone.
fn answer(coherence: &[f64], frames: usize) -> Answer {
    if frames < 4 || coherence.is_empty() {
        return Answer::NotMeasured;
    }
    // Neighboring lines of a Hann window share their noise, about two to one.
    let lines = coherence.len() as f64;
    let mean = coherence.iter().sum::<f64>() / lines;
    if mean > noise_coherence(frames) * (1.0 + ANSWER_SIGMAS * (2.0 / lines).sqrt()) {
        Answer::Heard
    } else {
        Answer::Dead
    }
}

impl RandomService {
    /// The review of the identification in hand; `None` before there is one.
    pub fn sysid_review(&self) -> Option<SysidReview> {
        let (lo, hi) = self.band;
        let nbins = self.loop_cfg.nbins();
        if self.law_drive.len() < nbins || self.h_mag2.len() < nbins || lo >= hi || hi > nbins {
            return None;
        }
        let level_db = self.cfg.schedule.table_db.last().copied().unwrap_or(0.0);
        let level2 = 10f64.powf(level_db / 10.0);
        let channels = self.model_channels();
        let measured: Vec<Measured> = channels.iter().map(|&c| self.measured(c)).collect();
        let controls = self.cfg.control.channels.len().min(channels.len());
        let noise: Vec<Vec<f64>> = measured[..controls]
            .iter()
            .map(|m| m.noise.clone())
            .collect();
        let noise = self.composite_of(&noise).ok()?;

        // The seed's drive, and the loop's own correction of every line it trusts: the
        // response and its noise together come to the target.
        let mut trusted = vec![true; nbins];
        for k in self.untrusted_lines() {
            trusted[k] = false;
        }
        let from2 = 10f64.powf(-self.law_drive_level_db / 10.0);
        let mut drive = vec![0.0; nbins];
        for k in lo..hi {
            let seeded = (self.law_drive[k] * from2 * level2).max(0.0);
            let (target, gain) = (self.full_target[k] * level2, self.h_mag2[k]);
            let settled = (target - noise[k]).max(0.0) / gain;
            drive[k] = if trusted[k] && settled.is_finite() {
                settled
            } else {
                seeded
            };
        }

        // Then the limits and the drive ceiling, in the loop's order.
        let per_limit = self.limit_drive_ceilings(level_db);
        let notch = self.build_notch(&per_limit);
        let limits: Vec<(u32, LimitPrediction)> = self
            .cfg
            .limit_profiles
            .iter()
            .zip(&per_limit)
            .map(|(p, one)| {
                let mut held = LimitPrediction {
                    lines: 0,
                    cut_db: 0.0,
                    band_hz: None,
                    nearest: None,
                };
                for (k, (&c, &d)) in one.iter().flat_map(|o| o.ceiling()).zip(&drive).enumerate() {
                    if d <= 0.0 || !c.is_finite() {
                        continue;
                    }
                    let hz = k as f64 * self.df_hz;
                    let under_db = 10.0 * (c.max(1e-300) / d).log10();
                    if d > c {
                        held.lines += 1;
                        held.cut_db = held.cut_db.max(-under_db);
                        held.band_hz = Some((held.band_hz.map_or(hz, |b| b.0), hz));
                    } else if held.nearest.is_none_or(|(_, db)| under_db < db) {
                        held.nearest = Some((hz, under_db));
                    }
                }
                if held.lines > 0 {
                    held.nearest = None;
                }
                (p.channel_index, held)
            })
            .collect();
        // The lines a limit holds down only lower the level: the others stay where they are.
        let mut notched = vec![false; nbins];
        for (k, &c) in notch.ceiling().iter().enumerate() {
            if drive[k] > c {
                drive[k] = c;
                notched[k] = true;
            }
        }
        let asked_vrms = Self::psd_vrms(&drive, self.df_hz);
        let at_ceiling = self.clamp_drive_vrms_at(&mut drive, 1.0);
        let drive_is = DrivePrediction {
            vrms: Self::psd_vrms(&drive, self.df_hz),
            asked_vrms,
            ceiling_vrms: self.cfg.drive_ceiling_vrms,
            at_ceiling,
            abort_vrms: self.cfg.drive_abort_vrms,
        };

        let control =
            self.control_prediction(&drive, &noise, &notched, notch.ceiling(), 1.0 / level2)?;
        let channels = channels
            .iter()
            .zip(&measured)
            .enumerate()
            .map(|(i, (&channel, m))| {
                let limit = limits.iter().find(|(c, _)| *c == channel).map(|(_, l)| *l);
                self.channel_prediction(channel, i < controls, limit, m, &drive)
            })
            .collect();
        Some(SysidReview {
            level_db,
            drive: drive_is,
            control,
            channels,
        })
    }

    /// Channel `c` as the identification measured it; a stored model's own gain, with
    /// nothing known of the noise, on a run that holds one.
    fn measured(&self, c: u32) -> Measured {
        let nbins = self.loop_cfg.nbins();
        let of = self.identified.as_deref().and_then(|own| {
            let s = &own.spectra;
            let i = s.channels.iter().position(|x| *x == c)?;
            (s.lines == nbins).then_some((s, i))
        });
        let Some((s, i)) = of else {
            let gain = self.channel_gain(c).filter(|g| g.len() == nbins);
            return Measured {
                answer: Answer::NotMeasured,
                snr_db: None,
                gain: gain.map_or_else(Vec::new, <[f64]>::to_vec),
                noise: vec![0.0; nbins],
            };
        };
        Measured::of(s, i, self.band)
    }

    /// The composite the drive is predicted to give, against the envelope as the loop
    /// judges it (its low side lowered where a limit holds the drive).
    fn control_prediction(
        &self,
        drive: &[f64],
        noise: &[f64],
        notched: &[bool],
        ceiling: &[f64],
        inv_level2: f64,
    ) -> Option<ControlPrediction> {
        let (lo, hi) = self.band;
        let env = self.envelope.as_ref()?;
        let lowered = self.lowered_envelope(env, notched, ceiling, inv_level2);
        let env = lowered.as_ref().unwrap_or(env);
        let floor = self.cfg.hinv.trust_coherence_floor;
        let mut psd = env.reference.psd.clone();
        let (mut lines, mut unknown_lines) = (0, 0);
        for k in (lo..hi.min(psd.len())).filter(|&k| self.is_control_line(k)) {
            lines += 1;
            let gain = self.h_mag2[k];
            // Written so that a line whose coherence is not a number is not judged.
            if self.coherence[k] >= floor && gain.is_finite() && gain > 0.0 {
                psd[k] = (gain * drive[k] + noise[k]) * inv_level2;
            } else {
                unknown_lines += 1;
            }
        }
        let report = env.check(&LineSpectrum {
            f0_hz: 0.0,
            df_hz: self.df_hz,
            psd,
        });
        let worst = report
            .abort_bins
            .iter()
            .chain(&report.alarm_bins)
            .max_by(|a, b| a.delta_db.abs().total_cmp(&b.delta_db.abs()))
            .map(|b| (b.freq_hz, b.delta_db));
        Some(ControlPrediction {
            lines,
            unknown_lines,
            alarm_lines: report.alarm_bins.len() + report.abort_bins.len(),
            abort_lines: report.abort_bins.len(),
            abort_at: self.cfg.max_lines_out.max(1),
            worst,
        })
    }

    fn channel_prediction(
        &self,
        channel: u32,
        control: bool,
        limit: Option<LimitPrediction>,
        m: &Measured,
        drive: &[f64],
    ) -> ChannelPrediction {
        let df = self.df_hz;
        let mut out = ChannelPrediction {
            channel,
            control,
            limit,
            answer: m.answer,
            snr_db: m.snr_db,
            rms: None,
            peak: None,
            limits_reached: Vec::new(),
            over_range: None,
            overloaded: self
                .overloads
                .iter()
                .any(|o| o.channel_index == channel && o.latched),
        };
        if m.gain.is_empty() {
            return out;
        }
        let psd: Vec<f64> = (0..drive.len())
            .map(|k| m.gain[k] * drive[k] + m.noise[k])
            .collect();
        let rms = Self::inband_rms(&psd, self.band, df);
        if !rms.is_finite() {
            return out;
        }
        let held = self.cfg.full_level_duration_s;
        out.rms = Some(rms);
        Response {
            rms,
            axes_rms: axes_rms(&psd, df),
            tones_pk: [0.0; 3],
            top_hz: self.band.1 as f64 * df,
            seconds: if held > 0.0 { held } else { PEAK_TIME_S },
            clip_sigma: self.cfg.drive_clip_sigma,
        }
        .judge(
            &mut out,
            self.table.channels.iter().find(|c| c.index == channel),
            self.cfg.overload_fraction,
        );
        out
    }
}

/// What a channel is predicted to read at full level: Gaussian noise, and any tones on it.
#[derive(Debug, Clone, Copy)]
pub struct Response {
    /// The noise's rms over the band.
    pub rms: f64,
    /// Its rms in each of [`AXES`], over the whole spectrum: the monitor reads the raw samples.
    pub axes_rms: [f64; 3],
    /// The sum of the tones' peaks, in each of [`AXES`].
    pub tones_pk: [f64; 3],
    pub top_hz: f64,
    /// The time the peaks are taken over.
    pub seconds: f64,
    /// Where the drive's noise is clipped, in its own rms.
    pub clip_sigma: Option<f64>,
}

impl Response {
    /// The highest peak to expect into `out`, with the limits of `row`'s channel it reaches.
    pub fn judge(
        &self,
        out: &mut ChannelPrediction,
        row: Option<&hertzforge_channel_table::Channel>,
        overload_fraction: f64,
    ) {
        let expected = expected_crest(self.top_hz, self.seconds);
        // A clipped drive may give a response no peak past the clip.
        let likely = expected.min(self.clip_sigma.unwrap_or(f64::INFINITY));
        out.peak = Some(self.rms * expected + self.tones_pk[0]);
        let Some(row) = row else { return };
        let limits = [
            row.abort.accel_g,
            row.abort.velocity_ips,
            row.abort.displacement_mil,
        ];
        for (i, limit) in limits.into_iter().enumerate() {
            let Some(limit) = limit else { continue };
            let (unit, rms, tones) = (AXES[i].0, self.axes_rms[i], self.tones_pk[i]);
            if limit <= rms * noise_crest(self.top_hz, self.seconds) + tones {
                out.limits_reached.push(PeakLimit {
                    unit,
                    peak: rms * expected + tones,
                    limit,
                    likely: limit <= rms * likely + tones,
                });
            }
        }
        out.over_range = (self.rms * likely + self.tones_pk[0]
            >= overload_fraction * row.range_max)
            .then_some(row.range_max);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_dsp::check_burst::Spectra;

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

    #[test]
    fn noise_alone_never_reads_as_an_answer_and_a_buried_response_does() {
        let nfft = 256;
        let (mut wrong, mut heard) = (0, 0);
        let trials = 300u64;
        for blocks in [4usize, 16, 40] {
            let n = (blocks + 1) * nfft / 2;
            for t in 0..trials {
                let drive = noise(3 * t + 1, n);
                let alone = noise(3 * t + 2, n);
                // A third of the noise's rms.
                let buried: Vec<f64> = drive.iter().zip(&alone).map(|(d, a)| d / 3.0 + a).collect();
                let s = Spectra::of(&drive, &[alone, buried], &[1, 2], 1, 1000.0, nfft);
                assert_eq!(s.frames, blocks);
                let read = |i: usize| answer(&s.response(i).1[4..120], s.frames);
                wrong += usize::from(read(0) == Answer::Heard);
                heard += usize::from(blocks == 40 && read(1) == Answer::Heard);
            }
        }
        println!(
            "noise alone answered {wrong} of {}; buried {heard} of {trials}",
            3 * trials
        );
        assert_eq!(wrong, 0);
        assert!(
            heard >= 295,
            "a response 9.5 dB under its noise is heard: {heard}"
        );
    }

    #[test]
    fn an_empty_or_short_record_says_nothing() {
        assert_eq!(answer(&[], 40), Answer::NotMeasured);
        assert_eq!(answer(&[1.0; 50], 1), Answer::NotMeasured);
        assert_eq!(answer(&[f64::NAN; 50], 40), Answer::Dead);
    }
}
