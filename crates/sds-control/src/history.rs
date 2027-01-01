//! A run's recent samples for its plots: a minute of every input for the time histories, and
//! ten minutes of short spectra for the spectrograms. A run thread hands its blocks over and
//! goes on; the transforms are made on a thread of their own, so a plot never holds a control
//! loop up.

use crate::codec::{Array, ArrayData, Arrays};
use crate::protocol::{num, MethodError};
use crate::time_keep::{TimeKeep, Window, MAX_WINDOW_S, MIN_WINDOW_S};
use crate::views::{self, Axis, Role, Scale, Series};
use hertzforge_dsp::{fft, window};
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::sync::mpsc::{sync_channel, SyncSender, TrySendError};
use std::sync::{Arc, Mutex, MutexGuard};

/// The shortest and the longest time a spectrogram shows, and what it shows unasked, seconds.
pub const MIN_SPAN_S: f64 = 5.0;
pub const MAX_SPAN_S: f64 = 600.0;
pub const DEFAULT_SPAN_S: f64 = 30.0;
/// The most spectra one view is sent; a longer time has several to a row.
const MAX_ROWS: u64 = 200;
/// Columns to an octave where the lines are closer together than that.
const PER_OCTAVE: f64 = 96.0;
/// A new spectrum every quarter of its samples.
const HOPS: usize = 4;
/// Blocks waiting for the thread before one is dropped (the plots then show a gap).
const QUEUE: usize = 256;

/// What a spectrogram's levels are.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Level {
    /// A tone's peak amplitude, the largest line of a column.
    Amplitude,
    /// Power spectral density, the mean of a column's lines.
    Density,
}

struct Block {
    first: u64,
    stride: usize,
    samples: Vec<f32>,
}

struct Row {
    /// Which spectrum this is, counted from the station's first frame.
    k: u64,
    levels: Vec<f32>,
}

#[derive(Default)]
struct Input {
    time: TimeKeep,
    /// Samples not yet used by every spectrum they belong to.
    ahead: Vec<f32>,
    rows: VecDeque<Row>,
}

#[derive(Default)]
struct Kept {
    inputs: Vec<Input>,
    end: u64,
}

/// The transform every spectrum is made with, and the columns its lines are gathered in.
struct Plan {
    level: Level,
    nfft: usize,
    window: Vec<f64>,
    scale: f64,
    /// Column `c` is the lines `starts[c] .. starts[c + 1]`.
    starts: Vec<usize>,
}

impl Plan {
    fn new(fs_hz: f64, level: Level) -> Plan {
        // half a second, for 2 Hz lines
        let bits = (0.5 * fs_hz).max(1.0).log2().round() as u32;
        let nfft = 1usize << bits.clamp(9, 16);
        let window = window::hann(nfft);
        let scale = match level {
            Level::Amplitude => 2.0 / window.iter().sum::<f64>(),
            Level::Density => 2.0 / (fs_hz * window.iter().map(|w| w * w).sum::<f64>()),
        };
        let top = nfft / 2;
        let step = 2f64.powf(1.0 / PER_OCTAVE);
        let mut starts = vec![1];
        while let Some(&a) = starts.last().filter(|a| **a < top) {
            starts.push(((a as f64 * step).round() as usize).max(a + 1).min(top));
        }
        Plan {
            level,
            nfft,
            window,
            scale,
            starts,
        }
    }

    fn levels(&self, x: &[f32], buf: &mut Vec<fft::Cplx>) -> Vec<f32> {
        buf.clear();
        buf.extend(
            x.iter()
                .zip(&self.window)
                .map(|(x, w)| (f64::from(*x) * w, 0.0)),
        );
        fft::fft_in_place(buf);
        self.starts
            .windows(2)
            .map(|c| {
                let power = buf[c[0]..c[1]].iter().map(|z| z.0 * z.0 + z.1 * z.1);
                (match self.level {
                    Level::Amplitude => power.fold(0.0, f64::max).sqrt() * self.scale,
                    Level::Density => power.sum::<f64>() / (c[1] - c[0]) as f64 * self.scale,
                }) as f32
            })
            .collect()
    }
}

/// One run's kept samples and spectra.
pub struct History {
    fs_hz: f64,
    channels: Vec<u32>,
    plan: Arc<Plan>,
    kept: Arc<Mutex<Kept>>,
    tx: SyncSender<Block>,
}

impl std::fmt::Debug for History {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "History({} Hz, {:?})", self.fs_hz, self.channels)
    }
}

/// One history is another when it is the same one.
impl PartialEq for History {
    fn eq(&self, other: &History) -> bool {
        Arc::ptr_eq(&self.kept, &other.kept)
    }
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

impl History {
    /// Keep `channels`, the acquired frame's order, at `fs_hz`.
    pub fn new(fs_hz: f64, channels: Vec<u32>, level: Level) -> Arc<History> {
        let plan = Arc::new(Plan::new(fs_hz, level));
        let hop = plan.nfft / HOPS;
        let keep_rows = (MAX_SPAN_S * fs_hz / hop as f64).ceil() as usize + 1;
        let kept = Arc::new(Mutex::new(Kept {
            inputs: channels
                .iter()
                .map(|_| {
                    let mut i = Input::default();
                    i.time.arm(fs_hz);
                    i
                })
                .collect(),
            end: 0,
        }));
        let (tx, rx) = sync_channel::<Block>(QUEUE);
        let (p, k) = (plan.clone(), kept.clone());
        let spawned = std::thread::Builder::new()
            .name("plot-history".into())
            .spawn(move || {
                let mut buf = Vec::with_capacity(p.nfft);
                // the thread ends with the history: nothing is left to send
                while let Ok(b) = rx.recv() {
                    take(&k, &p, &b, hop, keep_rows, &mut buf);
                }
            });
        if let Err(e) = spawned {
            eprintln!("sds-control: no time history or spectrogram this run: {e}");
        }
        Arc::new(History {
            fs_hz,
            channels,
            plan,
            kept,
            tx,
        })
    }

    /// A history of nothing, for a plot of a run that has not begun.
    fn empty() -> History {
        History {
            fs_hz: 1024.0,
            channels: Vec::new(),
            plan: Arc::new(Plan::new(1024.0, Level::Amplitude)),
            kept: Arc::default(),
            tx: sync_channel(0).0,
        }
    }

    /// Hand over a block, `stride` samples to a frame, its first the station's frame `first`.
    /// Never waits.
    pub fn push(&self, first: u64, samples: &[f32], stride: usize) {
        let block = Block {
            first,
            stride: stride.max(1),
            samples: samples.to_vec(),
        };
        if let Err(TrySendError::Full(_)) = self.tx.try_send(block) {
            // the next block does not follow on, and the plots start again from it
        }
    }

    /// Hand over a block that follows the last one, `end` frames so far.
    pub fn follow(&self, end: &mut u64, samples: &[f32], stride: usize) {
        self.push(*end, samples, stride);
        *end += (samples.len() / stride.max(1)) as u64;
    }

    fn at(&self, channel: u32) -> Option<usize> {
        self.channels.iter().position(|c| *c == channel)
    }

    /// One input's last `seconds` as a time history of at most `points`, x the station's time.
    pub fn time_view(
        &self,
        channel: u32,
        title: &str,
        unit: &str,
        seconds: f64,
        points: usize,
        arrays: &mut Arrays,
    ) -> Value {
        let frames = (seconds * self.fs_hz).ceil() as u64;
        let kept: Option<Window> = self
            .at(channel)
            .map(|i| lock(&self.kept).inputs[i].time.last(frames));
        let drawn = kept.map(|w| w.drawn(points)).unwrap_or_default();
        let (t, y): (Vec<f64>, Vec<f64>) = drawn
            .into_iter()
            .map(|(f, y)| (f as f64 / self.fs_hz, y))
            .unzip();
        let series = if t.is_empty() {
            Vec::new()
        } else {
            vec![Series::new(
                &format!("Channel {channel}"),
                Role::Measured,
                t,
                y,
            )]
        };
        views::spectrum(
            arrays,
            title,
            &Axis::new("Time", Some("s"), Scale::Linear),
            &Axis::new("Amplitude", Some(unit), Scale::Linear),
            series,
            None,
        )
    }

    /// One input's spectra over the last `seconds`, oldest first; `home` is the band the view
    /// opens on.
    pub fn spectrogram_view(
        &self,
        channel: u32,
        title: &str,
        unit: &str,
        seconds: f64,
        home: Option<(f64, f64)>,
        arrays: &mut Arrays,
    ) -> Value {
        let df = self.fs_hz / self.plan.nfft as f64;
        let hop_s = (self.plan.nfft / HOPS) as f64 / self.fs_hz;
        let cols = self.plan.starts.len() - 1;
        // a row takes a fixed set of spectra, so that it is the same row from frame to frame
        let per_row = ((seconds / hop_s).ceil() as u64).div_ceil(MAX_ROWS).max(1);
        let mut times: Vec<f64> = Vec::new();
        let mut values: Vec<f32> = Vec::new();
        let mut end_s = 0.0;
        if let Some(i) = self.at(channel) {
            let kept = lock(&self.kept);
            end_s = kept.end as f64 / self.fs_hz;
            let rows = &kept.inputs[i].rows;
            let oldest = ((end_s - seconds) / hop_s).floor().max(0.0) as u64;
            let mut last: Option<(u64, u32)> = None;
            for r in rows.iter().skip(rows.partition_point(|r| r.k < oldest)) {
                let g = r.k / per_row;
                match last.as_mut().filter(|(at, _)| *at == g) {
                    None => {
                        settle(&mut values, cols, self.plan.level, last);
                        last = Some((g, 1));
                        // a spectrum stands at the middle of its samples
                        times.push(
                            (g as f64 + 0.5) * per_row as f64 * hop_s
                                + (HOPS as f64 - 1.0) / 2.0 * hop_s,
                        );
                        values.extend_from_slice(&r.levels);
                    }
                    Some((_, n)) => {
                        *n += 1;
                        let from = values.len() - cols;
                        for (v, x) in values[from..].iter_mut().zip(&r.levels) {
                            *v = match self.plan.level {
                                Level::Amplitude => v.max(*x),
                                Level::Density => *v + *x,
                            };
                        }
                    }
                }
            }
            settle(&mut values, cols, self.plan.level, last);
        }
        let edges = self
            .plan
            .starts
            .iter()
            .map(|k| (*k as f64 - 0.5) * df)
            .collect();
        let value = match self.plan.level {
            Level::Amplitude => json!({"label": "Amplitude", "unit": unit}),
            Level::Density => {
                json!({"label": "PSD", "unit": format!("{unit}\u{b2}/Hz")})
            }
        };
        let values = ArrayData::F32(values);
        let values =
            Array::new(vec![times.len(), cols], values).expect("a row is one of each column");
        let mut v = json!({
            "view": "spectrogram",
            "title": title,
            "x": Axis::new("Frequency", Some("Hz"), Scale::Log).to_json(),
            "edges": arrays.push_f64(edges),
            "times": arrays.push_f64(times),
            "row_s": num(per_row as f64 * hop_s),
            "span_s": num(seconds),
            "end_s": num(end_s),
            "values": arrays.push(values),
            "value": value,
        });
        if let Some((lo, hi)) = home.filter(|(lo, hi)| *lo > 0.0 && hi > lo) {
            v["x_home"] = json!([num(lo), num(hi)]);
        }
        v
    }
}

/// A finished row of summed densities becomes their mean.
fn settle(values: &mut [f32], cols: usize, level: Level, last: Option<(u64, u32)>) {
    if let (Level::Density, Some((_, n))) = (level, last) {
        let from = values.len() - cols;
        values[from..].iter_mut().for_each(|v| *v /= n as f32);
    }
}

fn take(
    kept: &Mutex<Kept>,
    plan: &Plan,
    b: &Block,
    hop: usize,
    keep_rows: usize,
    buf: &mut Vec<fft::Cplx>,
) {
    let frames = (b.samples.len() / b.stride) as u64;
    let n = lock(kept).inputs.len();
    for i in 0..n.min(b.stride) {
        let column = || b.samples.iter().skip(i).step_by(b.stride).copied();
        let mut ahead = {
            let mut k = lock(kept);
            let follows = k.end == b.first;
            let input = &mut k.inputs[i];
            input.time.push(b.first, column());
            let mut ahead = std::mem::take(&mut input.ahead);
            if !follows {
                ahead.clear();
                if input
                    .rows
                    .back()
                    .is_some_and(|r| r.k * hop as u64 >= b.first)
                {
                    input.rows.clear();
                }
            }
            ahead
        };
        // spectra start on whole hops of the station's frames
        let mut from = b.first - ahead.len() as u64;
        ahead.extend(column());
        let lead = (hop as u64 - from % hop as u64) % hop as u64;
        // until the blocks reach the next whole hop, however short they are, they are only kept
        let mut at = (lead as usize).min(ahead.len());
        if ahead.len() as u64 > lead {
            from += lead;
        } else {
            at = 0;
        }
        let mut rows = Vec::new();
        while from.is_multiple_of(hop as u64) && ahead.len() >= at + plan.nfft {
            rows.push(Row {
                k: from / hop as u64,
                levels: plan.levels(&ahead[at..at + plan.nfft], buf),
            });
            at += hop;
            from += hop as u64;
        }
        ahead.drain(..at);
        let mut k = lock(kept);
        let input = &mut k.inputs[i];
        input.ahead = ahead;
        input.rows.extend(rows);
        let excess = input.rows.len().saturating_sub(keep_rows);
        input.rows.drain(..excess);
    }
    lock(kept).end = b.first + frames;
}

/// One input's last `window_s` seconds (a second unasked), empty until the run has a history.
pub fn time(
    history: Option<&History>,
    channel: u32,
    title: &str,
    unit: &str,
    window_s: Option<f64>,
    points: usize,
    arrays: &mut Arrays,
) -> Value {
    let none = History::empty();
    let seconds = window_s.unwrap_or(1.0);
    history
        .unwrap_or(&none)
        .time_view(channel, title, unit, seconds, points, arrays)
}

/// One input's spectrogram, empty until the run has a history.
pub fn plot(
    history: Option<&History>,
    channel: u32,
    title: &str,
    unit: &str,
    window_s: Option<f64>,
    home: Option<(f64, f64)>,
    arrays: &mut Arrays,
) -> Value {
    let seconds = window_s.unwrap_or(DEFAULT_SPAN_S);
    let none = History::empty();
    history
        .unwrap_or(&none)
        .spectrogram_view(channel, title, unit, seconds, home, arrays)
}

/// A plot's `window_s`: up to a minute for a `time` plot, five seconds to ten minutes for a
/// `spectrogram`, and refused on any other.
pub fn parse_window(
    quantity: &str,
    v: Option<&Value>,
    param: &str,
) -> Result<Option<f64>, MethodError> {
    let bad = |m: String| MethodError::bad_params(param, m);
    let (least, most) = match quantity {
        "time" => (MIN_WINDOW_S, MAX_WINDOW_S),
        "spectrogram" => (MIN_SPAN_S, MAX_SPAN_S),
        _ => {
            return match v {
                None | Some(Value::Null) => Ok(None),
                Some(_) => Err(bad(
                    "\"window_s\" applies to time and spectrogram plots only".into(),
                )),
            }
        }
    };
    match v {
        None | Some(Value::Null) => Ok((quantity == "spectrogram").then_some(DEFAULT_SPAN_S)),
        Some(v) => match v.as_f64() {
            Some(s) if (least..=most).contains(&s) => Ok(Some(s)),
            _ => Err(bad(format!(
                "a {quantity} plot's \"window_s\" is a number of seconds from {} to {}",
                num(least),
                num(most)
            ))),
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, Instant};

    const FS: f64 = 8192.0;

    /// The history of `f` over `n` frames, taken in blocks, once the thread has them all.
    fn history(level: Level, n: u64, f: impl Fn(u64) -> f32) -> Arc<History> {
        let h = History::new(FS, vec![3, 5], level);
        let mut end = 0;
        while end < n {
            let m = 1000.min(n - end);
            let block: Vec<f32> = (end..end + m).flat_map(|i| [0.0, f(i)]).collect();
            h.follow(&mut end, &block, 2);
            wait(&h, end);
        }
        h
    }

    fn wait(h: &History, end: u64) {
        let t = Instant::now();
        while lock(&h.kept).end != end {
            assert!(t.elapsed() < Duration::from_secs(60), "the thread took it");
            std::thread::sleep(Duration::from_micros(200));
        }
    }

    fn view(h: &History, seconds: f64) -> (Vec<f64>, Vec<f64>, Vec<f32>) {
        let mut a = Arrays::new();
        let v = h.spectrogram_view(5, "t", "g", seconds, None, &mut a);
        let get = |k: &str| {
            let id = v[k]["$array"].as_str().unwrap().to_owned();
            a.iter().find(|(i, _)| *i == id).unwrap().1.clone()
        };
        (
            get("edges").to_f64(),
            get("times").to_f64(),
            get("values").to_f64().iter().map(|x| *x as f32).collect(),
        )
    }

    fn column(edges: &[f64], hz: f64) -> usize {
        edges.partition_point(|e| *e <= hz) - 1
    }

    #[test]
    fn a_tone_reads_its_peak_at_its_own_frequency_and_time() {
        // 2 g at 100 Hz, then 1 g at 1000 Hz from 6 s on
        let h = history(Level::Amplitude, (12.0 * FS) as u64, |i| {
            let t = i as f64 / FS;
            let (a, f) = if t < 6.0 { (2.0, 100.0) } else { (1.0, 1000.0) };
            (a * (std::f64::consts::TAU * f * t).sin()) as f32
        });
        let (edges, times, values) = view(&h, 12.0);
        let cols = edges.len() - 1;
        assert_eq!(values.len(), times.len() * cols);
        assert!(times.windows(2).all(|w| w[1] > w[0]));
        let read = |t: f64, hz: f64| {
            let r = times.partition_point(|x| *x < t);
            values[r * cols + column(&edges, hz)]
        };
        assert!(
            (read(3.0, 100.0) - 2.0).abs() < 0.02,
            "{}",
            read(3.0, 100.0)
        );
        assert!((read(9.0, 1000.0) - 1.0).abs() < 0.02);
        assert!(read(3.0, 1000.0) < 0.001 && read(9.0, 100.0) < 0.001);
        // the change stands where it was made
        let change = times
            .iter()
            .enumerate()
            .find(|(r, _)| {
                values[r * cols + column(&edges, 1000.0)] > values[r * cols + column(&edges, 100.0)]
            })
            .unwrap();
        assert!((change.1 - 6.0).abs() < 0.3, "{}", change.1);
    }

    #[test]
    fn a_density_reads_the_noises_level_at_any_length_of_time() {
        let mut seed = 7u64;
        let noise: Vec<f32> = (0..(90.0 * FS) as usize)
            .map(|_| {
                seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
                ((seed >> 40) as f64 / (1u64 << 24) as f64 - 0.5) as f32
            })
            .collect();
        let h = history(Level::Density, noise.len() as u64, |i| noise[i as usize]);
        // a uniform variable's variance is a twelfth, spread to half the rate
        let want = 1.0 / 12.0 / (FS / 2.0);
        for seconds in [10.0, 80.0] {
            let (edges, times, values) = view(&h, seconds);
            let cols = edges.len() - 1;
            let c = column(&edges, 2000.0);
            let mean = (0..times.len())
                .map(|r| f64::from(values[r * cols + c]))
                .sum::<f64>()
                / times.len() as f64;
            assert!(
                (mean / want - 1.0).abs() < 0.1,
                "{seconds} s: {mean} for {want}"
            );
            let span = times[times.len() - 1] - times[0];
            assert!(
                (span - seconds).abs() < 1.0,
                "{seconds} s asked, {span} drawn"
            );
            assert!(times.len() as u64 <= MAX_ROWS + 2);
        }
    }

    #[test]
    fn a_gap_leaves_no_spectrum_across_it() {
        let h = history(Level::Amplitude, (4.0 * FS) as u64, |_| 1.0);
        let mut end = (10.0 * FS) as u64 + 77;
        h.follow(&mut end, &vec![0.5; 2 * (3.0 * FS) as usize], 2);
        wait(&h, end);
        let (_, times, _) = view(&h, 30.0);
        assert!(times.iter().any(|t| *t < 4.0) && times.iter().any(|t| *t > 10.0));
        assert!(!times.iter().any(|t| *t > 4.0 && *t < 10.0), "{times:?}");
        let mut a = Arrays::new();
        let v = h.time_view(5, "t", "g", 1.0, 1024, &mut a);
        assert_eq!(v["series"].as_array().unwrap().len(), 1);
        assert!(h.time_view(9, "t", "g", 1.0, 1024, &mut a)["series"]
            .as_array()
            .unwrap()
            .is_empty());
    }

    #[test]
    fn a_window_is_refused_out_of_range_and_on_other_plots() {
        let p = |q: &str, v: Value| parse_window(q, Some(&v), "w").ok().flatten();
        assert_eq!(p("time", json!(0.05)), Some(0.05));
        assert_eq!(p("spectrogram", json!(600)), Some(600.0));
        assert_eq!(p("spectrogram", Value::Null), Some(DEFAULT_SPAN_S));
        for (q, v) in [("time", 61.0), ("spectrogram", 1.0), ("control", 5.0)] {
            assert!(parse_window(q, Some(&json!(v)), "w").is_err(), "{q} {v}");
        }
    }

    #[test]
    fn short_blocks_go_on_after_one_is_missed() {
        let h = History::new(FS, vec![5], Level::Amplitude);
        let tone = |i: u64| (std::f64::consts::TAU * 100.0 * i as f64 / FS).sin() as f32;
        // ten milliseconds at a time, as a Sine tick has them, and one never handed over
        let mut end = 0;
        while end < (6.0 * FS) as u64 {
            let next = end + 82;
            if end != 82 * 100 {
                h.push(end, &(end..next).map(tone).collect::<Vec<_>>(), 1);
                wait(&h, next);
            }
            end = next;
        }
        let (edges, times, values) = view(&h, 6.0);
        assert!(times[0] < 0.6 && *times.last().unwrap() > 5.4, "{times:?}");
        let last = values[(times.len() - 1) * (edges.len() - 1) + column(&edges, 100.0)];
        assert!((last - 1.0).abs() < 0.02, "{last}");
    }
}
