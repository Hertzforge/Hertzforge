//! Playing one frame length of drive at a time and pairing it with the response.
//!
//! Follows the multiple-output Random service: the same plant loop, synthesizer,
//! station-buffer feed and lag search, and the same absolute protections on every
//! chunk: a fault, the engine's watchdog, the kinematic monitor, each drive's rms
//! abort and the inputs' overloads.

use crate::config::FinderConfig;
use crate::live::StoppedAt;
use crate::words;
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::Backend;
use hertzforge_mimo_random::config::EstimationWindow;
use hertzforge_mimo_random::estimate::{whitened_lag, Estimate, SdmEstimator};
use hertzforge_mimo_random::pool;
use hertzforge_module_abi::StationClass;
use hertzforge_random::service::engine::{
    crossfade_head, DriveFactor, DriveSynth, KinematicMonitor, LoopConfig, PlantLoop, SegmentResult,
};
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_sdm::HermitianStack;
use std::sync::Arc;

/// The most frames the lag search looks back.
const MAX_LAG_FRAMES: usize = 4096;
/// The record it is found on: a delay is told from a lead up to half of it, so it is
/// this long however short the run's frames are.
const LAG_WINDOW: usize = 2 * MAX_LAG_FRAMES;
/// The depth of a controlled stop's ramp, dB.
const STOP_DEPTH_DB: f64 = 40.0;

/// Why the drives were stopped at once.
#[derive(Debug, Clone, PartialEq)]
pub enum Trip {
    Station(String),
    Kinematic {
        channel: u32,
        axis: String,
        value: f64,
        limit: f64,
    },
    DriveRms {
        channel: u32,
        rms_v: f64,
        limit_v: f64,
    },
    /// The host asked for it.
    Host(String),
}

/// One frame length, played and measured.
pub(crate) struct Chunk {
    /// Every gauge in the run's order.
    responses: Vec<Vec<f64>>,
    /// Every drive, aligned to the responses.
    drives: Vec<Vec<f64>>,
    /// Each gauge's mean square, its mean taken out.
    pub mean_square: Vec<f64>,
    /// Seconds of drive, with what fed the output before it.
    pub seconds: f64,
    /// Channels whose input was overloaded.
    pub overloads: Vec<u32>,
}

/// What a trip left of the frame length it met.
pub(crate) struct CutShort {
    /// Seconds of drive up to the trip, with what fed the output before it.
    pub seconds: f64,
    /// Each gauge's mean square over them.
    pub mean_square: Vec<f64>,
}

pub(crate) struct Player {
    plant: PlantLoop,
    synth: DriveSynth,
    lc: LoopConfig,
    band: (usize, usize),
    estimator: SdmEstimator,
    kinematic: Option<KinematicMonitor>,
    ramp: Arc<DriveRamp>,
    /// The slot of each gauge in the station's interleave.
    slots: Vec<usize>,
    /// Channel and range of each slot.
    inputs: Vec<(u32, f64)>,
    overload_fraction: f64,
    peaks: Vec<f64>,
    aborts: Vec<(u32, f64)>,
    drive_tail: Vec<Vec<f64>>,
    lag: usize,
    need_lag: bool,
    /// The end of what the first controls read since the drives came on, to find it on.
    heard: Signals,
    stopped: Option<StoppedAt>,
    cut_short: Option<CutShort>,
    /// The end of the last steady chunk, for the frame that straddles two.
    overlap: Option<(Signals, Signals)>,
}

/// One record per channel.
type Signals = Vec<Vec<f64>>;

/// The mean square of `x` about its mean.
fn mean_square(x: &[f64]) -> f64 {
    let n = x.len().max(1) as f64;
    let mean = x.iter().sum::<f64>() / n;
    x.iter().map(|v| (v - mean) * (v - mean)).sum::<f64>() / n
}

impl Player {
    pub fn open(
        cfg: &FinderConfig,
        table: &ChannelTable,
        lc: &LoopConfig,
        backend: Box<dyn Backend>,
        station: StationClass,
    ) -> Result<Self, String> {
        let mut lc = lc.clone();
        lc.blocks_per_window = 1;
        lc.overlap = 0.5;
        let df = lc.df();
        let plant = PlantLoop::open_outputs(backend, station, &mut lc, table.clone())?;
        if (lc.df() - df).abs() > 1e-9 * df {
            return Err(format!(
                "the station runs at {} Hz and the references are built on another rate; set the \
                 sample rate to one the station runs exactly",
                lc.fs_hz
            ));
        }
        if plant.n_outputs() != cfg.drives.len() {
            return Err(format!(
                "the station drives {} and the run has {}",
                words::count(plant.n_outputs(), "output"),
                words::count(cfg.drives.len(), "drive")
            ));
        }
        let enabled = table.channels.iter().filter(|c| c.enabled);
        let inputs: Vec<(u32, f64)> = enabled
            .filter(|c| c.role != ChannelRole::Drive)
            .map(|c| (c.index, c.range_max))
            .collect();
        let slot = |g: &u32| inputs.iter().position(|(c, _)| c == g);
        let gauges = cfg.gauges();
        let slots = gauges.iter().map(|g| slot(g).expect("validated"));
        let slots = slots.collect();
        let band = cfg.series[0].spec.band;
        let kinematic = KinematicMonitor::new(table, lc.fs_hz, 5.0, 1, 5.0);
        Ok(Player {
            synth: DriveSynth::with_outputs(&lc, cfg.drives.len()),
            estimator: SdmEstimator::with_window(
                lc.nfft,
                lc.fs_hz,
                0.5,
                EstimationWindow::Hann,
                band,
            ),
            kinematic: kinematic.is_active().then_some(kinematic),
            ramp: Arc::new(DriveRamp::new(STOP_DEPTH_DB, cfg.burst.stop_ramp_s)),
            slots,
            inputs,
            overload_fraction: cfg.overload_fraction,
            peaks: cfg.drives.iter().map(|d| d.peak_v).collect(),
            aborts: cfg
                .drives
                .iter()
                .map(|d| (d.channel_index, d.abort_level_vrms()))
                .collect(),
            drive_tail: vec![Vec::new(); cfg.drives.len()],
            lag: 0,
            need_lag: false,
            heard: vec![Vec::new(); cfg.controls.len().min(4)],
            stopped: None,
            cut_short: None,
            overlap: None,
            plant,
            lc,
            band,
        })
    }

    /// The ramp a front end may ask for a controlled stop on, from any thread.
    pub fn ramp(&self) -> Arc<DriveRamp> {
        self.ramp.clone()
    }

    pub fn lag_s(&self) -> f64 {
        self.lag as f64 / self.lc.fs_hz
    }

    /// Find the delay from drive to response on the next chunks, until the record it is
    /// found on is whole.
    pub fn find_lag(&mut self) {
        self.need_lag = true;
    }

    /// Whether the delay is still being found.
    pub fn finding_lag(&self) -> bool {
        self.need_lag
    }

    /// Frame lengths until a change of drive has reached the gauges and settled.
    pub fn settle_chunks(&self) -> usize {
        // Until it is found: the block the station holds, and as much for the article.
        let found = if self.need_lag { 0 } else { self.lag };
        let delay = found.max(2 * self.lc.block_frames);
        (2 * delay).div_ceil(self.lc.nfft).max(1)
    }

    /// Where in its frame a trip or an abort stopped the run.
    pub fn stopped_at(&self) -> Option<StoppedAt> {
        self.stopped
    }

    /// What the frame length a trip ended had driven, once.
    pub fn take_cut_short(&mut self) -> Option<CutShort> {
        self.cut_short.take()
    }

    /// The drives are taken to zero between two frames.
    pub fn stopped_between(&mut self) {
        let of = self.lc.nfft;
        self.stopped.get_or_insert(StoppedAt { samples: of, of });
    }

    /// Bring the drives to zero and stop the station's outputs. The next chunk starts
    /// a new signal, from zero, with its own seed.
    pub fn stop(&mut self, next_seed: u64) {
        self.plant.suspend();
        self.lc.cola_seed = next_seed;
        self.synth = DriveSynth::with_outputs(&self.lc, self.peaks.len());
        self.drive_tail.iter_mut().for_each(Vec::clear);
        self.heard.iter_mut().for_each(Vec::clear);
        self.overlap = None;
    }

    /// The next chunk is at another level: no frame may straddle the change.
    pub fn level_changes(&mut self) {
        self.overlap = None;
    }

    /// The synthesizer's factor of a drive matrix over the whole grid.
    pub fn factor(&self, g: &HermitianStack) -> Result<DriveFactor, String> {
        factor(g, self.band)
    }

    /// Play one frame length of the drive `factor` stands for.
    pub fn play(&mut self, factor: &DriveFactor) -> Result<Chunk, Trip> {
        let n = self.peaks.len();
        let lead = self.plant.cold_leadin_frames();
        let fill = self.plant.gap_fill_frames(self.synth.hop());
        let synth = &mut self.synth;
        let mut some = |frames: usize| match frames {
            0 => Ok(Vec::new()),
            _ => synth.frames_factored(frames, factor).map_err(Trip::Station),
        };
        let mut leadin = some(lead)?;
        let mut record = some(self.lc.window_len())?;
        let mut filler = some(fill)?;
        for buf in [&mut leadin, &mut record, &mut filler] {
            for (i, v) in buf.iter_mut().enumerate() {
                *v = v.clamp(-self.peaks[i % n], self.peaks[i % n]);
            }
        }
        let mut fed = Vec::new();
        let mut before = None;
        if let Some(g) = self.plant.take_fed() {
            let fade = self.plant.crossfade_frames();
            crossfade_head(&mut record, &g.remainder, n, 1.0, fade, &self.peaks);
            fed = g.played;
            before = Some(g.interleaved);
            // The output played on between the two chunks, so they do not join.
            self.overlap = None;
        }
        let frames = record.len() / n;
        let mut streams: Vec<Vec<f64>> = Vec::with_capacity(n);
        for k in 0..n {
            let mut s = std::mem::take(&mut self.drive_tail[k]);
            for part in [&fed, &leadin, &record] {
                s.extend(part.iter().skip(k).step_by(n));
            }
            streams.push(s);
        }
        let driven = (fed.len() + leadin.len() + record.len()) / n;
        self.plant.set_drive_ramp(Some((self.ramp.clone(), 0.0)));
        let seg = self.plant.run_segment(leadin, record);
        self.plant.keep_fed(filler);
        let responses: Vec<Vec<f64>> = self.slots.iter().map(|&s| seg.channel(s)).collect();
        let played = (seg.interleaved.len() / seg.n_ch.max(1)).min(frames);
        let fs_hz = self.lc.fs_hz;
        let cut_short = |heard: usize| CutShort {
            seconds: (driven - frames + heard) as f64 / fs_hz,
            mean_square: responses.iter().map(|r| mean_square(r)).collect(),
        };
        if let Err(trip) = self.protect(before.as_deref(), &seg) {
            self.plant.suspend();
            self.stopped = Some(StoppedAt {
                samples: played,
                of: frames,
            });
            self.cut_short = Some(cut_short(played));
            return Err(trip);
        }
        for (k, h) in self.heard.iter_mut().enumerate() {
            let slot = self.slots[k];
            if let Some(x) = &before {
                h.extend(x.iter().skip(slot).step_by(seg.n_ch.max(1)));
            }
            h.extend(&responses[k]);
            h.drain(..h.len().saturating_sub(LAG_WINDOW.max(frames)));
        }
        if self.need_lag {
            let have = self.heard[0].len().min(streams[0].len());
            let few: Vec<&[f64]> = self.heard.iter().map(|h| &h[h.len() - have..]).collect();
            let most = MAX_LAG_FRAMES.min(have / 2);
            self.lag = whitened_lag(&few, &streams[0], self.band, self.lc.nfft, most);
            self.need_lag = have < LAG_WINDOW;
        }
        let drives: Vec<Vec<f64>> = streams
            .iter()
            .map(|s| {
                let start = s.len() - frames;
                (start..s.len())
                    .map(|t| t.checked_sub(self.lag).map_or(0.0, |i| s[i]))
                    .collect()
            })
            .collect();
        for (d, (channel, limit_v)) in drives.iter().zip(&self.aborts) {
            let rms_v = (d.iter().map(|x| x * x).sum::<f64>() / frames as f64).sqrt();
            if rms_v >= *limit_v {
                self.plant.suspend();
                self.stopped = Some(StoppedAt {
                    samples: frames,
                    of: frames,
                });
                self.cut_short = Some(cut_short(frames));
                return Err(Trip::DriveRms {
                    channel: *channel,
                    rms_v,
                    limit_v: *limit_v,
                });
            }
        }
        for s in &mut streams {
            let cut = s.len().saturating_sub(LAG_WINDOW + MAX_LAG_FRAMES);
            s.drain(..cut);
        }
        self.drive_tail = streams;
        Ok(Chunk {
            mean_square: responses.iter().map(|r| mean_square(r)).collect(),
            seconds: driven as f64 / self.lc.fs_hz,
            overloads: self.overloaded(&seg),
            responses,
            drives,
        })
    }

    /// The absolute protections, in stream order.
    fn protect(&mut self, before: Option<&[f64]>, seg: &SegmentResult) -> Result<(), Trip> {
        let of = |channel, axis, value, limit| Trip::Kinematic {
            channel,
            axis,
            value,
            limit,
        };
        let mut feed = |x: &[f64]| -> Result<(), Trip> {
            match self.kinematic.as_mut().and_then(|k| k.feed(x)) {
                Some(t) => Err(of(
                    t.channel_index,
                    format!("{:?}", t.axis),
                    t.value,
                    t.limit,
                )),
                None => Ok(()),
            }
        };
        if let Some(x) = before {
            feed(x)?;
        }
        if let Some(words) = &seg.faulted {
            return Err(Trip::Station(words.clone()));
        }
        if let Some(t) = &seg.watchdog_trip {
            return Err(of(
                t.channel_index,
                format!("{:?}", t.axis),
                t.value,
                t.limit,
            ));
        }
        feed(&seg.interleaved)
    }

    fn overloaded(&mut self, seg: &SegmentResult) -> Vec<u32> {
        let station = self.plant.input_overloads();
        let over = |slot: usize, range: f64| {
            let one = seg.interleaved.iter().skip(slot).step_by(seg.n_ch.max(1));
            // A reading that is not a number is no more use than one past the range.
            one.into_iter()
                .any(|x| x.is_nan() || x.abs() >= self.overload_fraction * range)
        };
        let rows = self.inputs.iter().enumerate();
        rows.filter(|(slot, (_, range))| {
            station.get(*slot).copied().unwrap_or(false) || over(*slot, *range)
        })
        .map(|(_, (channel, _))| *channel)
        .collect()
    }

    /// The averages of one steady chunk, with the frame that straddles the one before
    /// it where they join.
    pub fn estimate(&mut self, chunk: Chunk) -> Estimate {
        let half = self.lc.nfft / 2;
        let join = |tails: &[Vec<f64>], now: &[Vec<f64>]| -> Vec<Vec<f64>> {
            tails
                .iter()
                .zip(now)
                .map(|(t, x)| [&t[..], &x[..]].concat())
                .collect()
        };
        let (r, d) = match self.overlap.take() {
            Some((r, d)) => (join(&r, &chunk.responses), join(&d, &chunk.drives)),
            None => (chunk.responses, chunk.drives),
        };
        let tail = |x: &[Vec<f64>]| x.iter().map(|v| v[v.len() - half..].to_vec()).collect();
        self.overlap = Some((tail(&r), tail(&d)));
        let r: Vec<&[f64]> = r.iter().map(Vec::as_slice).collect();
        let d: Vec<&[f64]> = d.iter().map(Vec::as_slice).collect();
        // Every gauge with every other: the model keeps the whole matrix.
        self.estimator.estimate(&r, r.len(), &d)
    }
}

/// Two estimates merged by their frames.
pub(crate) fn merge(held: Option<Estimate>, new: Estimate) -> Estimate {
    match held {
        None => new,
        Some(mut e) => {
            let w = new.frames as f64 / (e.frames + new.frames).max(1) as f64;
            e.blend(&new, w);
            e
        }
    }
}

/// The Hermitian square root of a drive matrix, the only factor that moves as little as the
/// matrix does. The eigenvectors alone may turn over with the last bit of the matrix, which
/// makes another signal of it.
fn factor(g: &HermitianStack, band: (usize, usize)) -> Result<DriveFactor, String> {
    let l = pool::sqrt_factor(g, band).map_err(|e| e.to_string())?;
    let n = g.n();
    let mut f = DriveFactor::zeros(g.lines(), n, n);
    for line in band.0..band.1 {
        let to = &mut f.data[line * n * n..(line + 1) * n * n];
        let l = l.line(line);
        for k in 0..n {
            let size = (0..n).map(|r| l[r * n + k].norm_sqr()).sum::<f64>().sqrt();
            if size == 0.0 {
                continue;
            }
            for r in 0..n {
                for c in 0..n {
                    let v = l[r * n + k] * l[c * n + k].conj() / size;
                    let at = &mut to[r * n + c];
                    *at = (at.0 + v.re, at.1 + v.im);
                }
            }
        }
    }
    Ok(f)
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_sdm::C64;

    /// Two drives of equal power: every pair of directions is one of its own, so the least
    /// coupling turns them. The factor stays where it is, and stays a factor.
    #[test]
    fn a_hair_of_coupling_does_not_make_another_signal() {
        let with = |re: f64, im: f64| {
            let mut g = HermitianStack::zeros(1, 2);
            g.set(0, 0, 0, C64::new(4.0, 0.0));
            g.set(0, 1, 1, C64::new(4.0, 0.0));
            g.set(0, 0, 1, C64::new(re, im));
            factor(&g, (0, 1)).unwrap().data
        };
        let whole = [2.0, 0.0, 0.0, 2.0];
        for f in [with(1e-14, 0.0), with(-1e-14, 0.0), with(0.0, 1e-14)] {
            for ((re, im), want) in f.iter().zip(whole) {
                assert!((re - want).abs() < 1e-9 && im.abs() < 1e-9, "{f:?}");
            }
        }
        let f = with(1.0, 2.0);
        let of = |r: usize, c: usize| C64::new(f[r * 2 + c].0, f[r * 2 + c].1);
        let power = |a: usize, b: usize| (0..2).map(|k| of(a, k) * of(b, k).conj()).sum::<C64>();
        assert!((power(0, 0) - C64::new(4.0, 0.0)).norm() < 1e-12);
        assert!((power(0, 1) - C64::new(1.0, 2.0)).norm() < 1e-12);
    }
}
