//! What the identification predicts of the test, for a person to read before a pulse
//! fires: the drive the pulse needs, every input's peak at it, and whether each limit
//! will hold the drive down.
//!
//! The article is taken to respond in proportion to the drive. Each input's own gain comes
//! from the identification's burst, and the drive is the fitted table over the control's
//! gain, with the notch the limit channels will plan. Where a limit acts on the
//! controller's own prediction, that prediction is the one read here. Nothing in the run
//! changes.

use super::closed::{db_scale, peak};
use super::*;
use crate::limit::predict_response_srs;
use hertzforge_channel_table::ChannelRole;
use hertzforge_dsp::fft;

/// A line's coherence under which an input was not identified on it.
const FOLLOWS: f64 = 0.5;
/// The share of the drive's energy on followed lines under which a peak is not predicted.
const ENOUGH_DRIVE: f64 = 0.5;
/// How far over what noise reads by chance an input's repeated part must stand, in standard
/// deviations of that chance, to count as an answer.
const SIGMAS: f64 = 6.0;

/// What one input gave during the identification.
#[derive(Debug, Clone)]
pub(super) struct InputAnswer {
    pub channel: u32,
    pub control: bool,
    /// The response the burst explains over the rest, dB; `None` for a dead input.
    pub snr_db: Option<f64>,
    pub(super) frf: MeasuredFrf,
}

/// The part of `bursts` they share over the rest, in the band, dB. `None` when what they
/// share is no more than noise leaves by chance.
pub(super) fn repeated_db(bursts: &[&[f64]], fs_hz: f64, (lo, hi): (f64, f64)) -> Option<f64> {
    let (n, period) = (bursts.len() as f64, bursts.first()?.len());
    if bursts.len() < 2 {
        return None;
    }
    let spectra: Vec<Vec<(f64, f64)>> = bursts.iter().map(|b| fft::rfft(b)).collect();
    let df = fs_hz / fft::next_pow2(period) as f64;
    let (mut shared, mut rest) = (0.0f64, 0.0f64);
    for k in (lo / df).ceil() as usize..=((hi / df) as usize).min(fft::next_pow2(period) / 2) {
        let sum = spectra
            .iter()
            .fold((0.0, 0.0), |a, s| (a.0 + s[k].0, a.1 + s[k].1));
        let mean = (sum.0 / n, sum.1 / n);
        shared += mean.0 * mean.0 + mean.1 * mean.1;
        rest += spectra
            .iter()
            .map(|s| (s[k].0 - mean.0).powi(2) + (s[k].1 - mean.1).powi(2))
            .sum::<f64>()
            / (n - 1.0);
    }
    // What is left of the noise in the mean, and how far that scatters: one line of the
    // period is one independent reading.
    let chance = rest / n;
    let lines = ((hi - lo) * period as f64 / fs_hz).max(1.0);
    if shared <= chance * (1.0 + SIGMAS / lines.sqrt()) {
        return None;
    }
    let floor = 1e-6 * shared;
    Some(10.0 * ((shared - chance) / rest.max(floor)).log10())
}

impl InputAnswer {
    /// The input's largest sample in answer to `drive`; `None` where too little of the
    /// drive is on lines the input followed.
    fn peak_for(&self, drive: &[f64], fs_hz: f64) -> Option<f64> {
        self.snr_db?;
        let n = fft::next_pow2(drive.len());
        let mut buf = fft::rfft(drive);
        buf.resize(n, (0.0, 0.0));
        let df = fs_hz / n as f64;
        let f = &self.frf;
        let step = f.freqs_hz.get(1).copied().filter(|d| *d > 0.0)?;
        let last = f.h.len() - 1;
        let (mut on, mut all) = (0.0f64, 0.0f64);
        for k in 0..=n / 2 {
            let (re, im) = buf[k];
            let energy = re * re + im * im;
            all += energy;
            let at = k as f64 * df / step;
            let i0 = (at.floor() as usize).min(last);
            let i1 = (i0 + 1).min(last);
            let fr = (at - i0 as f64).clamp(0.0, 1.0);
            if f.coherence[if fr < 0.5 { i0 } else { i1 }] >= FOLLOWS {
                on += energy;
            }
            let (a, b) = (f.h[i0], f.h[i1]);
            // The estimate is of the drive by the response's conjugate: its phase is
            // turned back here.
            let h = (a.0 * (1.0 - fr) + b.0 * fr, -(a.1 * (1.0 - fr) + b.1 * fr));
            buf[k] = (re * h.0 - im * h.1, re * h.1 + im * h.0);
            if k > 0 && k < n / 2 {
                buf[n - k] = (buf[k].0, -buf[k].1);
            }
        }
        if on < ENOUGH_DRIVE * all {
            return None;
        }
        let back: Vec<f64> = fft::ifft(&buf).iter().map(|c| c.0).collect();
        Some(peak(&back))
    }
}

/// What a limit does at the review's level.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LimitPrediction {
    /// How far the limit holds the drive down, dB: 0 where it does not act.
    pub cut_db: f64,
    /// How far under the limit the input stays, dB, where it does not act.
    pub under_db: f64,
}

/// What a limit on an input's SRS does: the bands it cuts, or the nearest to it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BandLimitPrediction {
    pub limit: LimitPrediction,
    /// The bands over the limit, and the lowest and highest of their centers, Hz.
    pub bands: usize,
    pub from_hz: f64,
    pub to_hz: f64,
    /// The center of the band nearest the limit, Hz.
    pub nearest_hz: f64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct InputPrediction {
    pub channel: u32,
    pub control: bool,
    /// It answered the burst.
    pub heard: bool,
    pub snr_db: Option<f64>,
    /// Its peak at the review's level, the limits acting, in its unit.
    pub peak: Option<f64>,
    /// It has a limit on its peak, and what the tightest will do: `None` where its peak is
    /// not known.
    pub peak_limited: bool,
    pub peak_limit: Option<LimitPrediction>,
    /// It has a limit on its SRS, and what that will do.
    pub srs_limited: bool,
    pub srs_limit: Option<BandLimitPrediction>,
    /// The input range the peak is predicted to pass, its unit.
    pub over_range: Option<f64>,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DriveReview {
    /// The drive predicted to play, V peak and V rms over the pulse's record.
    pub vpk: f64,
    pub vrms: f64,
    /// What the pulse asks for under the limit channels' notch, V peak.
    pub asked_vpk: f64,
    pub ceiling_vpk: f64,
    pub abort_vpk: f64,
}

/// A prediction the run aborts on.
#[derive(Debug, Clone, PartialEq)]
pub struct AbortPrediction {
    /// `accel`, `velocity` or `displacement`, in g, in/s and in peak to peak.
    pub axis: String,
    pub value: f64,
    pub limit: f64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SrsReview {
    /// The level the prediction is for: the schedule's highest, dB.
    pub level_db: f64,
    pub drive: DriveReview,
    /// Every input the identification measured, in table order.
    pub inputs: Vec<InputPrediction>,
    /// The control's predicted figure that stops the run before the pulse plays.
    pub abort: Option<AbortPrediction>,
}

/// A limit that allows `limit` against `asked`, the larger of them deciding.
fn against(asked: f64, limit: f64) -> LimitPrediction {
    let over = 20.0 * (asked.max(f64::MIN_POSITIVE) / limit).log10();
    LimitPrediction {
        cut_db: over.max(0.0),
        under_db: (-over).max(0.0),
    }
}

impl SrsShockService {
    /// The inputs of the channel table in the order a fire gives them, the control first.
    pub(super) fn input_channels(&self) -> Vec<(u32, bool)> {
        let heard =
            |c: &&hertzforge_channel_table::Channel| c.enabled && c.role != ChannelRole::Drive;
        let rows: Vec<_> = self.table.channels.iter().filter(heard).collect();
        let Some(own) = rows.iter().position(|c| c.role == ChannelRole::Control) else {
            return Vec::new();
        };
        let others = rows.iter().enumerate().filter(|(i, _)| *i != own);
        std::iter::once((rows[own].index, true))
            .chain(others.map(|(_, c)| (c.index, false)))
            .collect()
    }

    /// The level the limit channels' notch is planned at: full level, or the schedule's
    /// highest where that is above it.
    pub(super) fn notch_scale(&self) -> f64 {
        db_scale(self.cfg.schedule.full_db().max(0.0))
    }

    /// The review of the identification in hand; `None` before there is one.
    pub fn review(&self) -> Option<SrsReview> {
        let control = self.cfg.control.as_ref()?;
        let own = self.control_frf.as_ref()?;
        if self.answers.is_empty() {
            return None;
        }
        let mut engine = self.model_engine.clone()?;
        let gains = self.component_gains(&engine.component_freqs())?;
        for (j, g) in gains.into_iter().enumerate() {
            engine.scale_amplitude(j, 1.0 / g);
        }
        let limits = self.resolve_limit_channels().ok()?;
        let srs_of = |engine: &SynthesisEngine, c: &LimitChannel| {
            let s = self.notch_scale();
            let drive: Vec<f64> = engine
                .synthesize(self.fs_hz)
                .iter()
                .map(|v| v * s)
                .collect();
            predict_response_srs(
                &drive,
                self.fs_hz,
                &c.frf_freqs,
                &c.frf_mag,
                &self.band_freqs,
                self.cfg.q,
            )
        };
        let open: Vec<Vec<f64>> = limits.iter().map(|c| srs_of(&engine, c)).collect();
        if let Some(plan) = self.plan_notch(&engine, &limits).ok()? {
            for (j, &g) in plan.component_gains.iter().enumerate() {
                engine.scale_amplitude(j, g);
            }
        }
        let headroom = db_scale(-self.cfg.limits.as_ref().map_or(0.0, |l| l.headroom_db));
        let band_limits: Vec<(String, Option<BandLimitPrediction>)> = limits
            .iter()
            .zip(&open)
            .map(|(c, open)| {
                let bound = |b: usize| c.limit_srs[b] * headroom;
                let over = |srs: &[f64], b: usize| against(srs[b], bound(b));
                let bands: Vec<usize> = (0..self.band_freqs.len())
                    .filter(|&b| bound(b).is_finite() && open[b] > 0.0)
                    .collect();
                let cut: Vec<usize> = bands
                    .iter()
                    .copied()
                    .filter(|&b| over(open, b).cut_db > 0.0)
                    .collect();
                let held = srs_of(&engine, c);
                let nearest = bands
                    .iter()
                    .copied()
                    .min_by(|&a, &b| over(&held, a).under_db.total_cmp(&over(&held, b).under_db));
                let found = nearest.map(|near| BandLimitPrediction {
                    limit: LimitPrediction {
                        cut_db: cut
                            .iter()
                            .map(|&b| over(open, b).cut_db)
                            .fold(0.0, f64::max),
                        under_db: over(&held, near).under_db,
                    },
                    bands: cut.len(),
                    from_hz: cut.first().map_or(0.0, |&b| self.band_freqs[b]),
                    to_hz: cut.last().map_or(0.0, |&b| self.band_freqs[b]),
                    nearest_hz: self.band_freqs[near],
                });
                (c.name.clone(), found)
            })
            .collect();

        let level_db = self.cfg.schedule.full_db();
        let asked: Vec<f64> = engine
            .synthesize(self.fs_hz)
            .iter()
            .map(|v| v * db_scale(level_db))
            .collect();
        let asked_vpk = peak(&asked);
        let held = (control.drive_vpk_ceiling / asked_vpk).min(1.0);
        let accel = self.cfg.drive_limit.peak_accel_g;
        // The limiter before each pulse reads the gain with no phase.
        let limiter_g = predict_peak_accel_g(&asked, self.fs_hz, &own.freqs_hz, &own.mag);
        let names: Vec<String> = self
            .table
            .channels
            .iter()
            .map(|c| plant::channel_display_name(c.index, &c.description))
            .collect();
        let name_of = |channel: u32| {
            let at = self.table.channels.iter().position(|c| c.index == channel);
            at.map(|i| names[i].as_str()).unwrap_or_default()
        };
        // Each limit on an input's peak, and the peak it is judged on at the drive ceiling.
        let peak_limits = |a: &InputAnswer, full: Option<f64>| -> Vec<(Option<f64>, f64)> {
            let monitors = self.cfg.drive_limit.monitors.iter();
            let mut out: Vec<(Option<f64>, f64)> = monitors
                .filter(|m| m.channel == name_of(a.channel))
                .map(|m| (full, m.peak_ceiling))
                .collect();
            if let Some(c) = accel.filter(|_| a.control) {
                out.push((Some(limiter_g * held), c));
            }
            out
        };
        let peaks: Vec<Option<f64>> = self
            .answers
            .iter()
            .map(|a| a.peak_for(&asked, self.fs_hz).map(|p| p * held))
            .collect();
        let scale = self
            .answers
            .iter()
            .zip(&peaks)
            .flat_map(|(a, p)| peak_limits(a, *p))
            .filter_map(|(p, c)| p.map(|p| c / p))
            .fold(1.0f64, f64::min);
        let inputs = self
            .answers
            .iter()
            .zip(&peaks)
            .map(|(a, &full)| {
                let played = full.map(|p| p * scale);
                let own = peak_limits(a, full);
                let peak_limit = own
                    .iter()
                    .map(|&(p, c)| {
                        let open = against(p?, c);
                        Some(LimitPrediction {
                            cut_db: open.cut_db,
                            under_db: against(p? * scale, c).under_db,
                        })
                    })
                    .collect::<Option<Vec<_>>>()
                    .and_then(|l| {
                        l.into_iter().reduce(|a, b| {
                            let worse = (b.cut_db, -b.under_db) > (a.cut_db, -a.under_db);
                            if worse {
                                b
                            } else {
                                a
                            }
                        })
                    });
                let band = band_limits.iter().find(|(n, _)| n == name_of(a.channel));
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
                    peak_limited: !own.is_empty(),
                    peak_limit,
                    srs_limited: band.is_some(),
                    srs_limit: band.and_then(|(_, p)| *p),
                    over_range: range.filter(|r| played.is_some_and(|p| p >= *r)),
                }
            })
            .collect();
        let played: Vec<f64> = asked.iter().map(|v| v * held * scale).collect();
        // The limiter before a pulse aborts where its prediction is this far over its limit.
        let past = accel
            .map(|c| self.cfg.drive_abort_factor * c)
            .filter(|at| limiter_g >= *at)
            .map(|limit| ("accel".to_owned(), limiter_g, limit));
        let abort = past
            .or_else(|| self.predicted_kinematic_breach(&played))
            .map(|(axis, value, limit)| AbortPrediction { axis, value, limit });
        let vrms = (played.iter().map(|v| v * v).sum::<f64>() / played.len().max(1) as f64).sqrt();
        Some(SrsReview {
            level_db,
            drive: DriveReview {
                vpk: peak(&played),
                vrms,
                asked_vpk,
                ceiling_vpk: control.drive_vpk_ceiling,
                abort_vpk: control.drive_vpk_abort,
            },
            inputs,
            abort,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bursts(signal: f64, noise: f64) -> Vec<f64> {
        let mut seed = 3u64;
        (0..4 * 2000)
            .map(|i| {
                seed = seed
                    .wrapping_mul(6364136223846793005)
                    .wrapping_add(1442695040888963407);
                let u = (seed >> 33) as f64 / (1u64 << 31) as f64 - 0.5;
                let t = (i % 2000) as f64 / 10_000.0;
                signal * (2.0 * std::f64::consts::PI * 500.0 * t).sin() + noise * u * 12f64.sqrt()
            })
            .collect()
    }

    #[test]
    fn the_signal_to_noise_is_the_noise_added_and_an_input_that_hears_nothing_is_dead() {
        let read = |signal: f64, noise: f64| {
            let x = bursts(signal, noise);
            let b: Vec<&[f64]> = x.chunks(2000).collect();
            repeated_db(&b, 10_000.0, (100.0, 2000.0))
        };
        for (signal, noise) in [(1.0, 0.1), (1.0, 1.0)] {
            // The sine's power over the noise's share inside the band.
            let share = noise * noise * 1900.0 / 5000.0;
            let want = 10.0 * f64::log10(signal * signal / 2.0 / share);
            let got = read(signal, noise).unwrap();
            assert!((got - want).abs() < 1.0, "{got} dB for {want} dB");
        }
        assert_eq!(read(0.0, 1.0), None);
        assert_eq!(read(0.0, 0.0), None);
    }
}
