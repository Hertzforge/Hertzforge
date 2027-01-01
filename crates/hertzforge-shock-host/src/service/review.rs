//! What the identification predicts of the test, for a person to read before a pulse
//! fires: the drive the pulse needs, every input's peak at it, and whether each limit
//! will hold the drive down.
//!
//! The article is taken to respond in proportion to the drive. Each input's own transfer
//! function comes from the identification's one play, and a pulse is run through the lines
//! that followed the drive. The prediction changes nothing in the run.

use super::closed::{peak, rms, PulseGrid};
use super::*;
use crate::law::ClassicalControl;
use hertzforge_shock_law_math::spectrum::{irfft_half, mul, rfft_half};
use hertzforge_shock_law_math::Cplx;
use hertzforge_twr::sysid::SysIdConfig;
use hertzforge_twr::SysIdResult;

/// A line's coherence under which an input that is not the control is not run through it.
const FOLLOWS: f64 = 0.5;
/// The share of the drive's energy on followed lines under which a peak is not predicted.
const ENOUGH_DRIVE: f64 = 0.5;
/// How far over what noise reads by chance an input's coherence must stand, in standard
/// deviations of that chance, to count as an answer.
const SIGMAS: f64 = 6.0;

/// The coherence noise alone reads over `frames` Hann blocks at 50 % overlap.
fn noise_coherence(frames: usize) -> f64 {
    ((1.0 + 2.0 / 36.0) / frames.max(1) as f64).min(0.5)
}

/// The identification's lines inside `band`.
fn lines(sysid: &SysIdResult, (lo, hi): (f64, f64)) -> std::ops::Range<usize> {
    let df = sysid.df();
    let last = ((hi / df).floor() as usize + 1).min(sysid.h.len());
    ((lo / df).ceil() as usize).clamp(1, last.max(1))..last.max(1)
}

/// Whether the input followed the drive or read noise alone: Random's review asks the same.
fn heard(sysid: &SysIdResult, band: (f64, f64), frames: usize) -> bool {
    let c = &sysid.coherence[lines(sysid, band)];
    if c.is_empty() {
        return false;
    }
    let n = c.len() as f64;
    // Neighboring lines of a Hann window share their noise, about two to one.
    c.iter().sum::<f64>() / n > noise_coherence(frames) * (1.0 + SIGMAS * (2.0 / n).sqrt())
}

/// The response the drive explains over the rest, dB. The drive is flat over the band, so a
/// line's response is its squared gain over its coherence.
fn explained_db(sysid: &SysIdResult, band: (f64, f64), frames: usize) -> f64 {
    let bias = noise_coherence(frames);
    let (mut total, mut explained) = (0.0f64, 0.0f64);
    for k in lines(sysid, band) {
        let (h, c) = (sysid.h[k], sysid.coherence[k]);
        if c > 0.0 {
            let response = (h.0 * h.0 + h.1 * h.1) / c;
            total += response;
            explained += response * ((c - bias) / (1.0 - bias)).max(0.0);
        }
    }
    let floor = 1e-6 * total;
    10.0 * (explained.max(floor) / (total - explained).max(floor)).log10()
}

/// What one input gave during the identification.
#[derive(Debug, Clone)]
pub(crate) struct InputAnswer {
    pub channel: u32,
    pub control: bool,
    pub sysid: SysIdResult,
    /// The response the drive explains over the rest, dB; `None` for a dead input.
    pub snr_db: Option<f64>,
}

impl InputAnswer {
    /// Read one input of the identification's play. `None` when it is too short to judge.
    pub fn read(
        channel: u32,
        control: bool,
        est: &SysIdConfig,
        drive: &[f64],
        response: &[f64],
        fs_hz: f64,
    ) -> Option<Self> {
        let frames = (drive.len() / (est.nfft / 2)).saturating_sub(1);
        if frames < 2 {
            return None;
        }
        let sysid = est.estimate(drive, response, fs_hz).ok()?;
        let band = (est.f_lo_hz, est.f_hi_hz);
        let snr_db = heard(&sysid, band, frames).then(|| explained_db(&sysid, band, frames));
        Some(InputAnswer {
            channel,
            control,
            sysid,
            snr_db,
        })
    }

    /// The input's largest sample in answer to `drive`, one record of `grid`; `None` where
    /// too little of the drive is on lines the input followed.
    fn peak_for(&self, drive: &[Cplx], grid: &PulseGrid, floor: f64) -> Option<f64> {
        self.snr_db?;
        let df = self.sysid.df();
        let last = self.sysid.h.len() - 1;
        let (mut on, mut all) = (0.0f64, 0.0f64);
        let y: Vec<Cplx> = drive
            .iter()
            .enumerate()
            .map(|(k, &d)| {
                let energy = d.0 * d.0 + d.1 * d.1;
                all += energy;
                let pos = grid.freq(k) / df;
                let i0 = (pos.floor() as usize).min(last);
                let i1 = (i0 + 1).min(last);
                let fr = (pos - i0 as f64).clamp(0.0, 1.0);
                if self.sysid.coherence[if fr < 0.5 { i0 } else { i1 }] < floor {
                    return (0.0, 0.0);
                }
                on += energy;
                let (a, b) = (self.sysid.h[i0], self.sysid.h[i1]);
                mul(
                    d,
                    (a.0 * (1.0 - fr) + b.0 * fr, a.1 * (1.0 - fr) + b.1 * fr),
                )
            })
            .collect();
        if on < ENOUGH_DRIVE * all {
            return None;
        }
        irfft_half(&y, grid.n).ok().map(|t| peak(&t))
    }
}

/// A limit on one input's peak against what the test asks of it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LimitPrediction {
    /// The peak the limit allows, the input's unit.
    pub ceiling: f64,
    /// How far the limit holds the drive down, dB: 0 where it does not act.
    pub cut_db: f64,
    /// How far under the limit the input stays, dB, where it does not act.
    pub under_db: f64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct InputPrediction {
    pub channel: u32,
    pub control: bool,
    /// It answered the drive.
    pub heard: bool,
    pub snr_db: Option<f64>,
    /// Its peak at the review's level, the limits acting, in its unit.
    pub peak: Option<f64>,
    /// The input has a limit on its peak.
    pub limited: bool,
    /// What its tightest limit will do; `None` where the peak is not known.
    pub limit: Option<LimitPrediction>,
    /// The input range the peak is predicted to pass, its unit.
    pub over_range: Option<f64>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ShockReview {
    /// The level the prediction is for: the largest the schedule reaches, dB.
    pub level_db: f64,
    /// `None` when the identification gave nothing to build a drive on.
    pub drive: Option<DriveReview>,
    /// Every input the identification measured, in table order.
    pub inputs: Vec<InputPrediction>,
    /// The control peak that aborts the run, its unit, with the one predicted over it.
    pub overshoot: Option<(f64, f64)>,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DriveReview {
    /// The drive predicted to play, V peak and V rms over the pulse's record.
    pub vpk: f64,
    pub vrms: f64,
    /// What the pulse asks for before any limit, V peak.
    pub asked_vpk: f64,
    pub ceiling_vpk: f64,
    pub abort_vpk: f64,
}

impl<F: PulseFirer> ClassicalShockService<F> {
    /// Keep what every input gave in the identification's play of `drive`, heard `late`
    /// frames after it. `response` is the control's, aligned with the drive.
    pub(super) fn read_inputs(
        &mut self,
        control: &ClassicalControl,
        drive: &[f64],
        response: &[f64],
        late: usize,
    ) -> Vec<InputAnswer> {
        let fs = self.fs_hz();
        let heard = drive.len() - late;
        // The coherence gate is judged on the control alone: a cut cable reads 0 here.
        let est = SysIdConfig {
            min_mean_coherence: 0.0,
            ..control.sysid.clone()
        };
        let shot = self.firer.take_rows();
        let rows: Vec<(u32, bool, &[f64])> = match shot.as_ref() {
            Some(s) => s
                .channels
                .iter()
                .zip(&s.rows)
                .filter_map(|(&c, row)| {
                    let own = format!("ch{c}") == self.control_channel_name;
                    let y = row.get(s.quiet_frames..s.quiet_frames + drive.len())?;
                    Some((c, own, y))
                })
                .collect(),
            // A path that hears only its control gives that one alone.
            None => {
                let own = self.control_channel_name.strip_prefix("ch");
                own.and_then(|n| n.parse().ok())
                    .map(|c| (c, true, response))
                    .into_iter()
                    .collect()
            }
        };
        rows.into_iter()
            .filter_map(|(c, own, y)| {
                InputAnswer::read(c, own, &est, &drive[..heard], &y[late..], fs)
            })
            .collect()
    }

    /// The review of the identification in hand; `None` before there is one.
    pub fn review(&self) -> Option<ShockReview> {
        let control = self.cfg.control.as_ref()?;
        let closed = self.closed.as_ref()?;
        closed.sysid.as_ref()?;
        let limit = &self.cfg.drive_limit;
        let ceiling_of = |a: &InputAnswer| {
            let own = limit
                .monitors
                .iter()
                .filter(|m| m.channel == format!("ch{}", a.channel))
                .map(|m| m.peak_ceiling);
            let accel = limit.peak_accel_g.filter(|_| a.control);
            own.chain(accel).reduce(f64::min)
        };
        let first = self.review_drive();
        // The schedule's highest, whoever steps to it.
        let level_db = self.cfg.schedule.full_db();
        let spectrum = first.as_ref().and_then(|(d, _)| {
            let s = db_scale(level_db);
            let at_level: Vec<f64> = d.iter().map(|v| v * s).collect();
            let asked = peak(&at_level);
            // The drive ceiling acts on whatever is asked for, then the limits.
            let held = (control.drive_vpk_ceiling / asked).min(1.0);
            let half = rfft_half(&at_level).ok()?;
            Some((half, rms(&at_level), asked, held))
        });
        let peaks: Vec<Option<f64>> = closed
            .inputs
            .iter()
            .map(|a| {
                let (half, _, _, held) = spectrum.as_ref()?;
                let floor = if a.control {
                    control.inverse.coherence_floor
                } else {
                    FOLLOWS
                };
                a.peak_for(half, &closed.grid, floor).map(|p| p * held)
            })
            .collect();
        let scale = closed
            .inputs
            .iter()
            .zip(&peaks)
            .filter_map(|(a, p)| Some(ceiling_of(a)? / (*p)?))
            .fold(1.0f64, f64::min);
        let inputs: Vec<InputPrediction> = closed
            .inputs
            .iter()
            .zip(&peaks)
            .map(|(a, &full)| {
                let played = full.map(|p| p * scale);
                let ceiling = ceiling_of(a);
                let range = self
                    .table
                    .channels
                    .iter()
                    .find(|c| c.index == a.channel)
                    .map(|c| c.range_max)
                    .filter(|r| *r > 0.0);
                InputPrediction {
                    channel: a.channel,
                    control: a.control,
                    heard: a.snr_db.is_some(),
                    snr_db: a.snr_db,
                    peak: played,
                    limited: ceiling.is_some(),
                    limit: ceiling.zip(full).zip(played).map(|((c, full), played)| {
                        LimitPrediction {
                            ceiling: c,
                            cut_db: (20.0 * (full / c).log10()).max(0.0),
                            under_db: (20.0 * (c / played.max(f64::MIN_POSITIVE)).log10()).max(0.0),
                        }
                    }),
                    over_range: range.filter(|r| played.is_some_and(|p| p >= *r)),
                }
            })
            .collect();
        // The run aborts on a measured peak this far over the one it commanded, and a pulse
        // held under its level is judged at the level it fired.
        let held = spectrum
            .as_ref()
            .map_or(1.0, |(_, _, _, held)| held * scale);
        let aborts_at = (1.0 + control.overshoot_abort_frac(self.cfg.standard))
            * self.cfg.spec.amplitude_g.abs()
            * db_scale(level_db)
            * held;
        let overshoot = inputs
            .iter()
            .find(|i| i.control)
            .and_then(|i| i.peak)
            .filter(|p| *p > aborts_at)
            .map(|p| (aborts_at, p));
        Some(ShockReview {
            level_db,
            drive: spectrum.map(|(_, vrms, asked, held)| DriveReview {
                vpk: asked * held * scale,
                vrms: vrms * held * scale,
                asked_vpk: asked,
                ceiling_vpk: control.drive_vpk_ceiling,
                abort_vpk: control.drive_vpk_abort,
            }),
            inputs,
            overshoot,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn noise(seed: u64, n: usize) -> Vec<f64> {
        let mut s = seed;
        (0..n)
            .map(|_| {
                s = s.wrapping_mul(6364136223846793005).wrapping_add(1);
                2.0 * ((s >> 33) as f64 / (1u64 << 31) as f64) - 1.0
            })
            .collect()
    }

    #[test]
    fn the_signal_to_noise_is_the_noise_added_and_an_input_that_hears_nothing_is_dead() {
        let fs = 8192.0;
        let est = SysIdConfig {
            duration_s: 8.0,
            nfft: 1024,
            min_mean_coherence: 0.0,
            ..SysIdConfig::default()
        };
        let drive = est.build_excitation(fs);
        // Noise spread over the whole rate: the share inside the band counts.
        let share = (2.0 * (est.f_hi_hz - est.f_lo_hz) / fs).sqrt();
        for want in [20.0f64, 6.0] {
            let n = noise(7, drive.len());
            let k = 2.0 * rms(&drive) / 10f64.powf(want / 20.0) / rms(&n) / share;
            let y: Vec<f64> = drive.iter().zip(&n).map(|(d, n)| 2.0 * d + k * n).collect();
            let a = InputAnswer::read(3, false, &est, &drive, &y, fs).unwrap();
            let got = a.snr_db.unwrap();
            assert!((got - want).abs() < 1.5, "{got} dB for {want} dB");
        }
        for dead in [noise(11, drive.len()), vec![0.0; drive.len()]] {
            let a = InputAnswer::read(3, false, &est, &drive, &dead, fs).unwrap();
            assert_eq!(a.snr_db, None);
        }
    }
}
