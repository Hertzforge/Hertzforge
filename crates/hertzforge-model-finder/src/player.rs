//! Playing one frame length of drive at a time and pairing it with the response.
//!
//! Follows the multiple-output Random service: the same plant loop, synthesizer,
//! station-buffer feed and lag search, and the same absolute protections on every
//! chunk: a fault, the engine's watchdog, the kinematic monitor, each drive's rms
//! abort and the inputs' overloads.

use crate::config::FinderConfig;
use crate::inside::{Excess, Guard, Inside, Known, Watched, DOWN_DB, DOWN_S};
use crate::live::StoppedAt;
use crate::typed::ROUNDING_DB;
use crate::watch::WorstLine;
use crate::words;
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::Backend;
use hertzforge_mimo_random::config::EstimationWindow;
use hertzforge_mimo_random::estimate::{long_whitened_lag, whitened_lag, Estimate, SdmEstimator};
use hertzforge_mimo_random::pool;
use hertzforge_module_abi::StationClass;
use hertzforge_random::service::engine::{
    crossfade_head, DriveFactor, DriveSynth, KinematicMonitor, LoopConfig, PlantLoop, SegmentResult,
};
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_sdm::HermitianStack;
use std::sync::{Arc, Mutex, MutexGuard};

/// The most frames the lag search looks back, past what the station holds itself.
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
    /// A drive for a level over the ceiling a person typed came as far as the output and was
    /// not played. Both against the highest reference, dB.
    OverCeiling {
        asked_db: f64,
        ceiling_db: f64,
    },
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
    /// Seconds of that which fed the output between the chunk before and this one.
    pub fed_s: f64,
    /// Channels whose input was overloaded.
    pub overloads: Vec<u32>,
    /// What the watch inside the frame length cut the drives on, now or before.
    pub excess: Option<Excess>,
}

/// What a trip left of the frame length it met.
pub(crate) struct CutShort {
    /// Seconds of drive up to the trip, with what fed the output before it and what the
    /// station played as it stopped.
    pub seconds: f64,
    /// Each gauge's mean square over them; none when nothing was heard.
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
    /// The last frame length of steady drive: its end is the start of the frame that
    /// straddles two chunks.
    overlap: Option<(Signals, Signals)>,
    /// The watch inside a frame length, when the run has one.
    inside: Option<Arc<Mutex<Inside>>>,
    /// The ceiling a person typed, against the highest reference, dB; infinite without one.
    top_db: f64,
    /// Frames of drive told in the chunks since the output last started from cold.
    told: u64,
    /// Halted, and nothing played since.
    halted: bool,
    /// Drive a station that holds much of it plays before what is written next, frames. 0 on
    /// every other one.
    held: usize,
    /// Whether the station plays out what it holds when it is stopped: every one but the
    /// simulator.
    plays_out: bool,
}

/// One record per channel.
type Signals = Vec<Vec<f64>>;

fn held(watch: &Mutex<Inside>) -> MutexGuard<'_, Inside> {
    watch.lock().unwrap_or_else(|p| p.into_inner())
}

/// The last `frames` samples of each stream as a response `lag` samples later hears them.
fn aligned(streams: &[Vec<f64>], frames: usize, lag: usize) -> Signals {
    let one = |s: &Vec<f64>| {
        let start = s.len() - frames;
        (start..s.len())
            .map(|t| t.checked_sub(lag).map_or(0.0, |i| s[i]))
            .collect()
    };
    streams.iter().map(one).collect()
}

/// The mean square of `x` about its mean.
fn mean_square(x: &[f64]) -> f64 {
    let n = x.len().max(1) as f64;
    let mean = x.iter().sum::<f64>() / n;
    x.iter().map(|v| (v - mean) * (v - mean)).sum::<f64>() / n
}

impl Player {
    /// `limit` is the full-level limit the watch inside a frame length holds to.
    pub fn open(
        cfg: &FinderConfig,
        limit: &[f64],
        table: &ChannelTable,
        lc: &LoopConfig,
        backend: Box<dyn Backend>,
        station: StationClass,
    ) -> Result<Self, String> {
        let mut lc = lc.clone();
        lc.blocks_per_window = 1;
        lc.overlap = 0.5;
        let df = lc.df();
        let mut plant = PlantLoop::open_outputs(backend, station, &mut lc, table.clone())?;
        let held_ahead = plant.held_ahead();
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
        let slots: Vec<usize> = slots.collect();
        let band = cfg.series[0].spec.band;
        let kinematic = KinematicMonitor::new(table, lc.fs_hz, 5.0, 1, 5.0);
        let ramp = Arc::new(DriveRamp::new(STOP_DEPTH_DB, cfg.burst.stop_ramp_s));
        let guarded = cfg
            .protections
            .measured_limit
            .is_some_and(|m| m.frame_db.is_some());
        let inside = guarded.then(|| {
            let set = Watched {
                slots: slots[..cfg.n_watched()].to_vec(),
                drives: cfg.drives.len(),
                limit: limit.to_vec(),
                band,
                nfft: lc.nfft,
                fs_hz: lc.fs_hz,
            };
            Inside::new(set, ramp.clone())
        });
        if let Some(watch) = inside.clone() {
            plant.set_block_observer(Some(Arc::new(move |block: &[f32], frames: usize| {
                held(&watch).hear(block, frames);
            })));
        }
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
            ramp,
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
            inside,
            top_db: f64::INFINITY,
            told: 0,
            halted: false,
            held: held_ahead,
            plays_out: station.is_hardware(),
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

    /// A station that holds the drive itself starts its outputs apart from its inputs, by
    /// another few milliseconds at each start: there the delay is found again.
    pub fn find_lag_of_start(&mut self) {
        self.need_lag |= self.held > 0;
    }

    /// Whether the delay is still being found.
    pub fn finding_lag(&self) -> bool {
        self.need_lag
    }

    /// Frame lengths until a change of drive has reached the gauges and settled.
    pub fn settle_chunks(&self) -> usize {
        // Until it is found: the block the station holds, and as much for the article.
        let found = if self.need_lag { self.held } else { self.lag };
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

    /// No drive for a level over `top_db` is played from here on.
    pub fn set_top(&mut self, top_db: f64) {
        self.top_db = top_db;
    }

    /// Whether the station plays out what it holds when it is stopped.
    pub fn plays_out(&self) -> bool {
        self.plays_out
    }

    /// Bring the drives to zero now. What was heard stays. Seconds the output played beyond
    /// what the chunks told: a station plays out the drive it holds and ramps down on its own,
    /// and never plays what the loop still held for it, which can make this less than zero.
    /// The simulator does neither, and is counted by what it was given.
    pub fn halt(&mut self) -> f64 {
        self.halted = true;
        let told = std::mem::take(&mut self.told);
        let played = self.plant.suspend_played();
        match self.plays_out {
            true => (played as f64 - told as f64) / self.lc.fs_hz,
            false => 0.0,
        }
    }

    /// Bring the drives to zero and stop the station's outputs. The next chunk starts
    /// a new signal, from zero, with its own seed.
    pub fn stop(&mut self, next_seed: u64) {
        // Once: a station stopped a second time starts its next signal another way.
        if !std::mem::take(&mut self.halted) {
            self.halt();
            self.halted = false;
        }
        self.ramp.set(0.0);
        if let Some(watch) = &self.inside {
            held(watch).clear();
        }
        self.lc.cola_seed = next_seed;
        self.synth = DriveSynth::with_outputs(&self.lc, self.peaks.len());
        self.drive_tail.iter_mut().for_each(Vec::clear);
        self.heard.iter_mut().for_each(Vec::clear);
        self.overlap = None;
    }

    /// One frame length in which the drives go down and the article is heard ringing. The
    /// outputs are still to be stopped after it.
    pub fn fall(&mut self, factor: &DriveFactor) -> Result<Chunk, Trip> {
        self.guard(None, Known::default());
        // Down from where it is: no ceiling keeps the drives from coming down.
        let fell = self.play_chunk(factor, f64::NEG_INFINITY, true);
        if fell.is_err() {
            self.ramp.set(0.0);
        }
        fell
    }

    /// The next chunk is at another level: no frame may straddle the change.
    pub fn level_changes(&mut self) {
        self.overlap = None;
        if let Some(watch) = &self.inside {
            held(watch).level_changes();
        }
    }

    /// Whether a frame length is watched as it is played, how far over a limit one frame
    /// then cuts, and what the article is taken to do.
    pub fn guard(&mut self, guard: Option<Guard>, known: Known) {
        if let Some(watch) = &self.inside {
            let mut watch = held(watch);
            watch.guard(guard);
            watch.know(known);
        }
    }
    /// The excess the watch inside a frame length met since the drives came on.
    pub fn excess(&self) -> Option<Excess> {
        self.inside.as_ref().and_then(|w| held(w).excess())
    }

    /// The drives are at zero before a frame length is over: the watch reads what there is.
    pub fn last_look(&self) {
        if let Some(watch) = &self.inside {
            held(watch).last_look();
        }
    }

    /// The line one frame alone read nearest to its margin at this level, and how far over the
    /// margin it was, dB.
    pub fn highest_inside(&self) -> Option<(WorstLine, f64)> {
        self.inside.as_ref().and_then(|w| held(w).highest())
    }

    /// Whether the run has that watch.
    pub fn watches_inside(&self) -> bool {
        self.inside.is_some()
    }

    /// The synthesizer's factor of a drive matrix over the whole grid.
    pub fn factor(&self, g: &HermitianStack) -> Result<DriveFactor, String> {
        factor(g, self.band)
    }

    /// Play one frame length of the drive `factor` stands for. It drives the article to
    /// `level_db` against the highest reference. This is the last place before the output, so
    /// the ceiling a person typed is looked at here whatever the plan made of it.
    pub fn play(&mut self, factor: &DriveFactor, level_db: f64) -> Result<Chunk, Trip> {
        self.play_chunk(factor, level_db, false)
    }

    /// [`Self::play`], the drives falling from the chunk's first frame when `down`: what fed
    /// the output before it was still at its level.
    fn play_chunk(
        &mut self,
        factor: &DriveFactor,
        level_db: f64,
        down: bool,
    ) -> Result<Chunk, Trip> {
        self.halted = false;
        // One that is not a number is refused as well.
        let under = level_db <= self.top_db + ROUNDING_DB;
        if self.top_db.is_finite() && !under {
            let beyond = self.halt();
            self.cut_short = (beyond != 0.0).then_some(CutShort {
                seconds: beyond,
                mean_square: Vec::new(),
            });
            return Err(Trip::OverCeiling {
                asked_db: level_db,
                ceiling_db: self.top_db,
            });
        }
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
        if down {
            self.ramp.ramp_to(-DOWN_DB, DOWN_DB / DOWN_S);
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
        if let Some(watch) = &self.inside {
            let told = match self.need_lag {
                true => Vec::new(),
                false => aligned(&streams, frames, self.lag),
            };
            held(watch).begin(told, before.is_none());
        }
        let seg = self.plant.run_segment(leadin, record);
        self.plant.keep_fed(filler);
        let responses: Vec<Vec<f64>> = self.slots.iter().map(|&s| seg.channel(s)).collect();
        let played = (seg.interleaved.len() / seg.n_ch.max(1)).min(frames);
        let fs_hz = self.lc.fs_hz;
        self.told += (driven - frames + played) as u64;
        // `beyond` is what the station played on its own after it.
        let cut_short = |heard: usize, beyond: f64| CutShort {
            seconds: (driven - frames + heard) as f64 / fs_hz + beyond,
            mean_square: responses.iter().map(|r| mean_square(r)).collect(),
        };
        if let Err(trip) = self.protect(before.as_deref(), &seg) {
            let beyond = self.halt();
            self.stopped = Some(StoppedAt {
                samples: played,
                of: frames,
            });
            self.cut_short = Some(cut_short(played, beyond));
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
            let (band, nfft) = (self.band, self.lc.nfft);
            self.lag = match self.held {
                0 => whitened_lag(&few, &streams[0], band, nfft, MAX_LAG_FRAMES.min(have / 2)),
                held => long_whitened_lag(&few, &streams[0], band, nfft, held + MAX_LAG_FRAMES),
            };
            // The longest delay is read only with the whole of the drive behind the record.
            let reach = match self.held {
                0 => 0,
                held => LAG_WINDOW + MAX_LAG_FRAMES + held,
            };
            self.need_lag = have < LAG_WINDOW || streams[0].len() < reach;
        }
        let drives = aligned(&streams, frames, self.lag);
        let over = drives
            .iter()
            .zip(&self.aborts)
            .find_map(|(d, &(channel, limit_v))| {
                let rms_v = (d.iter().map(|x| x * x).sum::<f64>() / frames as f64).sqrt();
                (rms_v >= limit_v).then_some(Trip::DriveRms {
                    channel,
                    rms_v,
                    limit_v,
                })
            });
        if let Some(trip) = over {
            let beyond = self.halt();
            self.stopped = Some(StoppedAt {
                samples: frames,
                of: frames,
            });
            self.cut_short = Some(cut_short(frames, beyond));
            return Err(trip);
        }
        for s in &mut streams {
            let cut = s
                .len()
                .saturating_sub(LAG_WINDOW + MAX_LAG_FRAMES + self.held);
            s.drain(..cut);
        }
        self.drive_tail = streams;
        Ok(Chunk {
            mean_square: responses.iter().map(|r| mean_square(r)).collect(),
            seconds: driven as f64 / self.lc.fs_hz,
            fed_s: (fed.len() / n) as f64 / self.lc.fs_hz,
            overloads: self.overloaded(&seg),
            excess: self.excess(),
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
        let (n, half) = (self.lc.nfft, self.lc.nfft / 2);
        let join = |tails: &[Vec<f64>], now: &[Vec<f64>]| -> Signals {
            let both = tails.iter().zip(now);
            both.map(|(t, x)| [&t[t.len() - half..], &x[..]].concat())
                .collect()
        };
        let (r, d) = match self.overlap.take() {
            Some((r, d)) => (join(&r, &chunk.responses), join(&d, &chunk.drives)),
            None => (chunk.responses, chunk.drives),
        };
        // A frame and a half, for [`Self::estimate_to_cut`] when the next chunk is cut early.
        let last = |v: &Vec<f64>| v[v.len().saturating_sub(n + half)..].to_vec();
        let tail = |x: &[Vec<f64>]| x.iter().map(last).collect();
        self.overlap = Some((tail(&r), tail(&d)));
        self.averages(&r, &d)
    }

    /// The averages of the frame and a half that end where the watch cut a chunk, its first
    /// `before` samples; none when the drive had not stood as long at its level.
    pub fn estimate_to_cut(&self, chunk: &Chunk, before: usize) -> Option<Estimate> {
        let n = self.lc.nfft;
        let none = (Vec::new(), Vec::new());
        let (r, d) = self.overlap.as_ref().unwrap_or(&none);
        let end = |held: &[Vec<f64>], now: &[Vec<f64>]| -> Signals {
            let one = |(k, x): (usize, &Vec<f64>)| {
                let held = held.get(k).map_or(&[][..], Vec::as_slice);
                let all = [held, &x[..before.min(x.len())]].concat();
                all[all.len().saturating_sub(n + n / 2)..].to_vec()
            };
            now.iter().enumerate().map(one).collect()
        };
        let (r, d) = (end(r, &chunk.responses), end(d, &chunk.drives));
        (r[0].len() >= n).then(|| self.averages(&r, &d))
    }

    /// Every gauge with every other: the model keeps the whole matrix.
    fn averages(&self, r: &[Vec<f64>], d: &[Vec<f64>]) -> Estimate {
        let r: Vec<&[f64]> = r.iter().map(Vec::as_slice).collect();
        let d: Vec<&[f64]> = d.iter().map(Vec::as_slice).collect();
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
