//! Measuring where the drive comes back in the input stream.
//!
//! The two scans are started by separate calls, so the input frame at which a
//! drive frame shows up is not known in advance: it is the converter's 29
//! samples plus however far apart the two starts landed. The module reads its
//! own output back as an input column, so each start measures it: wait for the
//! first drive frame that is not silence (the onset), collect the drive and the
//! readback around it, and find the shift that best lines them up, allowing
//! the readback its own constant offset (its zero error is +/-15 mV). The onset
//! is inside the window at every shift tried, so a periodic drive cannot line
//! up a period off.

/// Shifts tried either side of zero, frames.
pub const SEARCH_FRAMES: usize = 1024;
/// The same for a run on an output already playing: the driver's lead, which places the
/// run, is counted in whole transfers and is the library's most, not what it holds.
pub const KEPT_SEARCH_FRAMES: usize = 4096;
/// Frames compared at each shift (after the onset).
pub const WINDOW_FRAMES: usize = 2048;
/// A drive frame above this is the onset, volts.
pub const ONSET_V: f32 = 1.0e-3;
/// The window's drive must reach this rms to be measured from, volts: the
/// readback is 16 bits over +/-10 V.
pub const MIN_RMS_V: f64 = 5.0e-3;

/// The mark a kept output opens with, volts: what a card's own opening puts on the pin is ten
/// times this.
pub const MARK_V: f64 = 3.0e-3;
/// Silence before the mark, frames, so that opening is over.
pub const MARK_FROM: usize = 256;
/// The mark's length, frames.
pub const MARK_FRAMES: usize = 1024;

/// Frames the mark keeps each value for. A card filters its output above 10 kHz: a value a
/// frame came back from one at half its size.
const MARK_HOLD: usize = 4;

/// The mark: noise of two values, which lines up with itself at one place only.
pub fn mark() -> Vec<f64> {
    let mut x = 0x9E37_79B9u32;
    (0..MARK_FRAMES / MARK_HOLD)
        .flat_map(|_| {
            x ^= x << 13;
            x ^= x >> 17;
            x ^= x << 5;
            let v = if x & 0x8000 == 0 { -MARK_V } else { MARK_V };
            [v; MARK_HOLD]
        })
        .collect()
}

/// Where in `rb`, a stretch of readback, the mark begins; `None` unless one place stands out
/// at about the mark's own size.
pub fn find_mark(rb: &[f64]) -> Option<usize> {
    let m = mark();
    let mean = rb.iter().sum::<f64>() / rb.len().max(1) as f64;
    let whole = MARK_V * MARK_V * m.len() as f64;
    let like: Vec<f64> = rb
        .windows(m.len())
        .map(|w| w.iter().zip(&m).map(|(a, b)| (a - mean) * b).sum::<f64>() / whole)
        .collect();
    let (at, best) = like
        .iter()
        .copied()
        .enumerate()
        .max_by(|a, b| a.1.total_cmp(&b.1))?;
    let alone = like
        .iter()
        .enumerate()
        .all(|(k, v)| k.abs_diff(at) <= MARK_HOLD || *v < 0.5 * best);
    ((0.5..2.0).contains(&best) && alone).then_some(at)
}

/// One start's measurement, fed the drive as written and the readback as read.
///
/// Drive is indexed by its frame in the output stream, readback by its frame in
/// the input stream; the result `L` says readback frame `j` carries drive frame
/// `j - L`.
#[derive(Debug)]
pub(crate) struct OffsetMeter {
    /// Shifts tried either side of zero.
    search: usize,
    onset: Option<u64>,
    /// Drive frames from the onset.
    drive: Vec<f32>,
    /// Readback frames from `rb_start`.
    rb: Vec<f32>,
    rb_start: u64,
    /// The last `search` readback frames before the onset was found.
    rb_hist: std::collections::VecDeque<f32>,
    rb_next: u64,
    result: Option<Result<i64, String>>,
    /// The search, running on its own thread so the loop never waits on it.
    solving: Option<std::sync::mpsc::Receiver<Result<i64, String>>>,
}

impl OffsetMeter {
    pub fn new(search: usize) -> Self {
        OffsetMeter {
            search,
            onset: None,
            drive: Vec::new(),
            rb: Vec::new(),
            rb_start: 0,
            rb_hist: std::collections::VecDeque::new(),
            rb_next: 0,
            result: None,
            solving: None,
        }
    }

    /// The measurement, once made: `Ok(L)`, or why it could not be. Never
    /// waits: the search runs on its own thread.
    pub fn result(&mut self) -> Option<&Result<i64, String>> {
        if self.result.is_none() {
            if let Some(rx) = &self.solving {
                match rx.try_recv() {
                    Ok(r) => self.result = Some(r),
                    Err(std::sync::mpsc::TryRecvError::Empty) => {}
                    Err(std::sync::mpsc::TryRecvError::Disconnected) => {
                        self.result = Some(Err("the offset search ended without an answer".into()))
                    }
                }
            }
        }
        self.result.as_ref()
    }

    /// Readback frames wanted: from the window's start (the onset less the
    /// search, or the stream's first frame) to the onset plus the window and
    /// the search.
    fn span(&self) -> usize {
        match self.onset {
            Some(o) => (o + (WINDOW_FRAMES + self.search) as u64 - self.rb_start) as usize,
            None => WINDOW_FRAMES + 2 * self.search,
        }
    }

    /// Drive frames `first..first + frames.len()` were written.
    pub fn note_drive(&mut self, first: u64, frames: &[f32]) {
        if self.result.is_some() || self.solving.is_some() {
            return;
        }
        let mut frames = frames;
        let mut first = first;
        if self.onset.is_none() {
            let Some(k) = frames.iter().position(|v| v.abs() > ONSET_V) else {
                return;
            };
            first += k as u64;
            frames = &frames[k..];
            self.onset = Some(first);
            // The readback window starts the search before the onset.
            let want = first.saturating_sub(self.search as u64);
            let have_from = self.rb_next - self.rb_hist.len() as u64;
            if want < have_from && self.rb_next > want {
                self.result = Some(Err(format!(
                    "the input had already passed the drive's onset (frame {first}) when it \
                     was written"
                )));
                return;
            }
            self.rb_start = want;
            self.rb = self
                .rb_hist
                .iter()
                .enumerate()
                .filter(|(i, _)| have_from + *i as u64 >= want)
                .map(|(_, v)| *v)
                .collect();
            self.rb_hist.clear();
        }
        let need = WINDOW_FRAMES + 2 * self.search;
        if self.drive.len() < need {
            let take = (need - self.drive.len()).min(frames.len());
            self.drive.extend_from_slice(&frames[..take]);
        }
        let _ = first;
        self.try_finish();
    }

    /// Readback frames `first..` were read (`first` must follow on).
    pub fn note_readback(&mut self, first: u64, values: impl Iterator<Item = f32>) {
        if self.result.is_some() || self.solving.is_some() {
            return;
        }
        let mut idx = first;
        for v in values {
            match self.onset {
                None => {
                    self.rb_hist.push_back(v);
                    if self.rb_hist.len() > self.search {
                        self.rb_hist.pop_front();
                    }
                }
                Some(_) => {
                    if idx >= self.rb_start
                        && self.rb.len() < self.span()
                        && (self.rb_start + self.rb.len() as u64) == idx
                    {
                        self.rb.push(v);
                    }
                }
            }
            idx += 1;
        }
        self.rb_next = idx;
        self.try_finish();
    }

    fn try_finish(&mut self) {
        if self.result.is_some() || self.solving.is_some() || self.onset.is_none() {
            return;
        }
        if self.rb.len() < self.span() || self.drive.len() < WINDOW_FRAMES + 2 * self.search {
            return;
        }
        let job = Job {
            onset: self.onset.expect("checked"),
            drive: std::mem::take(&mut self.drive),
            rb: std::mem::take(&mut self.rb),
            rb_start: self.rb_start,
            n: self.span(),
            search: self.search,
        };
        let (tx, rx) = std::sync::mpsc::channel();
        let spawned = std::thread::Builder::new()
            .name("dt9837-offset".into())
            .spawn(move || {
                let _ = tx.send(job.solve());
            });
        match spawned {
            Ok(_) => self.solving = Some(rx),
            Err(e) => self.result = Some(Err(format!("could not start the offset search: {e}"))),
        }
    }
}

/// The data one search runs on.
struct Job {
    onset: u64,
    drive: Vec<f32>,
    rb: Vec<f32>,
    rb_start: u64,
    n: usize,
    search: usize,
}

impl Job {
    fn solve(&self) -> Result<i64, String> {
        let onset = self.onset;
        let s = self.search as i64;
        let drive_at = |p: i64| -> f64 {
            // Drive before the onset is silence by definition.
            if p < onset as i64 {
                0.0
            } else {
                self.drive
                    .get((p - onset as i64) as usize)
                    .copied()
                    .map(f64::from)
                    .unwrap_or(0.0)
            }
        };
        let window: Vec<f64> = (0..WINDOW_FRAMES as i64)
            .map(|k| drive_at(onset as i64 + k))
            .collect();
        let rms = (window.iter().map(|v| v * v).sum::<f64>() / window.len() as f64).sqrt();
        if rms < MIN_RMS_V {
            return Err(format!(
                "the drive after its onset was {:.4} V rms, under the {MIN_RMS_V} V the 16-bit \
                 readback measures from",
                rms
            ));
        }
        // Readback frames j in [onset - S, onset + W + S), or from the
        // stream's first frame when the onset is nearer it than S; drive
        // frame j - L. A shift that would put the onset before the window is
        // not tried.
        let j0 = self.rb_start as i64;
        let n = self.n as i64;
        let rb_at = |j: i64| f64::from(self.rb[(j - j0) as usize]);
        let mut best = (f64::INFINITY, 0i64);
        for lag in (-s).max(j0 - onset as i64)..=s {
            let (mut sum, mut sum2) = (0.0, 0.0);
            for j in j0..j0 + n {
                let e = rb_at(j) - drive_at(j - lag);
                sum += e;
                sum2 += e * e;
            }
            // Squared error after the best constant offset.
            let cost = sum2 - sum * sum / n as f64;
            if cost < best.0 {
                best = (cost, lag);
            }
        }
        // The best at the search's edge is only the nearest it was allowed to go,
        // and a best that leaves half the drive unexplained is no match. The drive
        // is the part compared at that shift: it may still be rising.
        let power: f64 = (j0..j0 + n).map(|j| drive_at(j - best.1).powi(2)).sum();
        if best.1.abs() == s || best.0 > 0.5 * power {
            return Err(format!(
                "the drive was not found within {s} frames of where it was looked for"
            ));
        }
        Ok(best.1)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn drive(p: u64, onset: u64) -> f32 {
        if p < onset {
            0.0
        } else {
            // A pure tone: periodic, so only the onset pins the answer.
            0.5 * ((p - onset) as f32 * 0.2).sin()
        }
    }

    fn run(lag: i64, onset: u64, chunk: usize) -> Option<Result<i64, String>> {
        run_on(drive, lag, onset, chunk)
    }

    fn run_on(
        drive: fn(u64, u64) -> f32,
        lag: i64,
        onset: u64,
        chunk: usize,
    ) -> Option<Result<i64, String>> {
        let mut m = OffsetMeter::new(SEARCH_FRAMES);
        let total = onset + 8000;
        let mut written = 0u64;
        let mut read = 0u64;
        // The writer runs ahead of the reader, as it does on the card.
        while read < total {
            let upto = (written + chunk as u64).min(total + 3000);
            let d: Vec<f32> = (written..upto).map(|p| drive(p, onset)).collect();
            m.note_drive(written, &d);
            written = upto;
            let rupto = (read + chunk as u64).min(written.saturating_sub(500));
            let rb = (read..rupto).map(|j| {
                let p = j as i64 - lag;
                let v = if p < 0 { 0.0 } else { drive(p as u64, onset) };
                // 16-bit quantisation and a zero error.
                (v / (20.0 / 65536.0)).round() * (20.0 / 65536.0) + 0.012
            });
            m.note_readback(read, rb);
            read = rupto.max(read);
        }
        wait(&mut m)
    }

    fn wait(m: &mut OffsetMeter) -> Option<Result<i64, String>> {
        for _ in 0..20_000 {
            if let Some(r) = m.result() {
                return Some(r.clone());
            }
            std::thread::sleep(std::time::Duration::from_millis(1));
        }
        None
    }

    #[test]
    fn the_offset_is_found_on_either_side_of_zero_despite_a_periodic_drive() {
        for lag in [29i64, 0, -40, 300, -700, 1000] {
            assert_eq!(run(lag, 4000, 256), Some(Ok(lag)), "lag {lag}");
        }
        // An onset nearer the stream's start than the search.
        for lag in [29i64, 300] {
            assert_eq!(run(lag, 300, 256), Some(Ok(lag)), "lag {lag}");
        }
    }

    #[test]
    fn a_drive_past_the_search_is_reported_not_given_the_edge() {
        fn slow(p: u64, onset: u64) -> f32 {
            if p < onset {
                0.0
            } else {
                0.5 * ((p - onset) as f32 * 0.0025).sin()
            }
        }
        fn noise(p: u64, onset: u64) -> f32 {
            if p < onset {
                return 0.0;
            }
            let h = (p ^ 0x9E37).wrapping_mul(0x9E37_79B9_7F4A_7C15);
            ((h ^ (h >> 29)).wrapping_mul(0xBF58_476D_1CE4_E5B9) >> 40) as f32 / 16_777_216.0 - 0.5
        }
        // A tone still rising, with a gain a little off, is found.
        fn rising(p: u64, onset: u64) -> f32 {
            let k = p.saturating_sub(onset) as f32;
            0.5 * (k / 5120.0).min(1.0) * (k * 0.6).sin()
        }
        assert_eq!(run_on(rising, 500, 4000, 256), Some(Ok(500)));
        assert_eq!(run_on(slow, 500, 4000, 256), Some(Ok(500)));
        assert_eq!(run_on(noise, 500, 4000, 256), Some(Ok(500)));
        for (what, drive) in [("slow", slow as fn(u64, u64) -> f32), ("noise", noise)] {
            for lag in [1024i64, 1200] {
                let r = run_on(drive, lag, 4000, 256);
                assert!(matches!(r, Some(Err(_))), "{what}, lag {lag}: {r:?}");
            }
        }
    }

    #[test]
    fn a_drive_too_small_to_read_back_is_reported_not_guessed() {
        let mut m = OffsetMeter::new(SEARCH_FRAMES);
        let d: Vec<f32> = (0..6000)
            .map(|k| if k < 100 { 0.0 } else { 0.002 })
            .collect();
        m.note_drive(0, &d);
        m.note_readback(0, std::iter::repeat_n(0.0, 6000));
        let r = wait(&mut m);
        assert!(matches!(r, Some(Err(_))), "{r:?}");
    }
}
