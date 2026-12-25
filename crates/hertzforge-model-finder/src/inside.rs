//! The limit on the measured response inside a frame length.
//!
//! The drive goes out a frame length at a time, and what is read of it is only there when
//! it is over. An article that jumps just after the start of one is then driven on until
//! its end, and at a long frame that is seconds. This watch looks at each block of samples
//! as it comes in: every eighth of a frame it takes the spectrum of each watched gauge's
//! latest frame length and holds it against the limit. On the first line that is past it
//! the drives' ramp goes down at once. The rest of the frame length plays at no level and
//! hears the article ring down.
//!
//! A line of one frame scatters far, so there are two readings of it:
//!
//! - **Alone**, it must be past the limit by the margin that one frame needs, about 10 dB.
//! - **Against the drive.** The drive is known, and so is the response at the level before.
//!   What this very frame of drive should have given is worked out line by line. The line's
//!   reading over that, times what the level as a whole should give, is what the article
//!   makes of the level now, with nearly all the scatter of the drive taken out. When both
//!   this and the plain reading are past a smaller margin, the article has changed.
//!
//! It runs on the station's thread, so its transforms are spread over the blocks, and it
//! allocates nothing.

use crate::watch::WorstLine;
use hertzforge_dsp::{fft, window};
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_sdm::C64;
use std::sync::{Arc, Mutex};

/// How far down the drives go when they are taken off, dB, and in how many seconds. A
/// drive that ends in one step leaves an article ringing: all that it held away from a
/// lightly damped resonance comes out at the resonance, 10 dB and more over what the
/// steady drive gave there. A fall that is slow beside the distance to the resonance leaves
/// nothing of it, and the response is still down by 20 dB in a tenth of a second.
pub(crate) const DOWN_DB: f64 = 80.0;
pub(crate) const DOWN_S: f64 = 0.4;
/// Looks in a frame length.
pub(crate) const LOOKS: usize = 8;

/// An excess the watch met.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct Excess {
    /// The furthest any line read over the limit, from the one that cut to the end of what
    /// was read after it, dB. A frame that has just met an excess does not show it whole.
    pub at: WorstLine,
    /// The margin that was passed, dB.
    pub margin_db: f64,
    /// Samples of the frame length played before the cut, and those after it.
    pub before: usize,
    pub after: usize,
}

/// What one watch is set to.
pub(crate) struct Watched {
    /// The slot of each watched gauge in the station's interleave.
    pub slots: Vec<usize>,
    pub drives: usize,
    /// The limit, one value for each watched gauge on each line of the whole grid.
    pub limit: Vec<f64>,
    pub band: (usize, usize),
    pub nfft: usize,
    pub fs_hz: f64,
}

/// How far a line may read, as ratios of power.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct Guard {
    /// To the limit, whatever the drive was.
    pub alone: f64,
    /// To the limit, read plainly and against the drive.
    pub changed: f64,
}

/// What the article is taken to do.
#[derive(Default)]
pub(crate) struct Known {
    /// Its response, `[band line, watched gauge, drive]`; empty when it is not known.
    pub response: Vec<C64>,
    /// What it gives at the level being played, over the limit, `[band line, gauge]`.
    pub expected: Vec<f64>,
}

pub(crate) struct Inside {
    set: Watched,
    ramp: Arc<DriveRamp>,
    guard: Option<Guard>,
    known: Known,
    hann: Vec<f64>,
    scale: f64,
    /// The latest two frame lengths of each drive, then of each gauge, and where the next
    /// sample goes.
    heard: Vec<Vec<f64>>,
    at: usize,
    /// The drives of the frame length in progress, as its response hears them.
    playing: Vec<Vec<f64>>,
    /// Samples of it so far, and samples in a row whose drive is known.
    played: usize,
    sure: usize,
    /// The spectra of the drives in the present look, `[drive][band line]`.
    spectra: Vec<Vec<C64>>,
    scratch: Vec<fft::Cplx>,
    /// Samples since the last look began, where its frame ends, whether its drives are
    /// known, and what it has done of the drives and the gauges.
    since: usize,
    end: usize,
    explains: bool,
    done: usize,
    excess: Option<Excess>,
    /// The line that read nearest to the margin for one frame alone, and how far over it, dB.
    highest: Option<(WorstLine, f64)>,
}

impl Inside {
    pub fn new(set: Watched, ramp: Arc<DriveRamp>) -> Arc<Mutex<Inside>> {
        let hann = window::hann(set.nfft);
        let power: f64 = hann.iter().map(|w| w * w).sum();
        let of = set.drives + set.slots.len();
        let zero = C64::new(0.0, 0.0);
        Arc::new(Mutex::new(Inside {
            scale: 2.0 / (set.fs_hz * power),
            hann,
            heard: vec![vec![0.0; 2 * set.nfft]; of],
            scratch: vec![(0.0, 0.0); set.nfft],
            spectra: vec![vec![zero; set.band.1 - set.band.0]; set.drives],
            playing: Vec::new(),
            known: Known::default(),
            ramp,
            guard: None,
            at: 0,
            played: 0,
            sure: 0,
            since: 0,
            end: 0,
            explains: false,
            done: of,
            excess: None,
            highest: None,
            set,
        }))
    }

    /// Cut from now on by `guard`; nothing is watched without one.
    pub fn guard(&mut self, guard: Option<Guard>) {
        self.guard = guard;
    }

    pub fn know(&mut self, known: Known) {
        self.known = known;
    }

    /// The drives are at zero: nothing that was heard counts any more.
    pub fn clear(&mut self) {
        self.heard.iter_mut().for_each(|h| h.fill(0.0));
        (self.at, self.since, self.played, self.sure) = (0, 0, 0, 0);
        self.done = self.heard.len();
        self.known = Known::default();
        self.excess = None;
        self.highest = None;
    }

    /// The drives go to another level: what was read is of the one before.
    pub fn level_changes(&mut self) {
        self.highest = None;
    }

    pub fn highest(&self) -> Option<(WorstLine, f64)> {
        self.highest
    }

    /// Finish the look there is and take one more, of all that was heard since it began.
    pub fn last_look(&mut self) {
        if self.guard.is_none() {
            return;
        }
        self.look(self.heard.len());
        if self.since > 0 {
            self.begin_look();
            self.look(self.heard.len());
        }
    }

    fn begin_look(&mut self) {
        (self.since, self.end) = (0, self.at);
        self.explains = !self.known.response.is_empty() && self.sure >= self.set.nfft;
        self.done = if self.explains { 0 } else { self.set.drives };
    }

    /// A new frame length begins, with these drives. When the output was fed between the
    /// last one and this, what it was fed is not known here.
    pub fn begin(&mut self, drives: Vec<Vec<f64>>, joined: bool) {
        self.playing = drives;
        self.played = 0;
        if !joined {
            self.sure = 0;
        }
    }

    /// The excess met since the drives came on.
    pub fn excess(&self) -> Option<Excess> {
        self.excess
    }

    /// Take a block of `frames` samples of every input.
    pub fn hear(&mut self, block: &[f32], frames: usize) {
        let (n, inputs) = (self.set.nfft, block.len() / frames.max(1));
        if self.guard.is_none() {
            return;
        }
        let (drives, ring) = (self.set.drives, 2 * n);
        for f in 0..frames {
            let (at, played) = (self.at, self.played);
            for (h, x) in self.heard.iter_mut().zip(&self.playing) {
                h[at] = x.get(played).copied().unwrap_or(0.0);
            }
            for (h, slot) in self.heard[drives..].iter_mut().zip(&self.set.slots) {
                h[at] = block.get(f * inputs + slot).map_or(0.0, |v| f64::from(*v));
            }
            let told = self.playing.first().is_some_and(|x| played < x.len());
            self.sure = if told { self.sure + 1 } else { 0 };
            self.at = (at + 1) % ring;
            self.played += 1;
        }
        self.since += frames;
        if let Some(e) = &mut self.excess {
            e.after += frames;
        }
        let of = self.heard.len();
        if self.since * LOOKS >= n && self.done >= of {
            self.begin_look();
        }
        // A look is over by half the time to the next one.
        let blocks = (n / LOOKS / 2).div_ceil(frames.max(1)).max(1);
        self.look(of.div_ceil(blocks));
    }

    /// The next `transforms` of the present look, or as many as it has left.
    fn look(&mut self, transforms: usize) {
        let (of, drives) = (self.heard.len(), self.set.drives);
        for _ in 0..transforms {
            if self.done >= of {
                break;
            }
            let k = self.done;
            self.done += 1;
            self.transform(k);
            if k < drives {
                for (i, to) in self.spectra[k].iter_mut().enumerate() {
                    let (re, im) = self.scratch[self.set.band.0 + i];
                    *to = C64::new(re, -im);
                }
            } else {
                self.hold(k - drives);
            }
        }
    }

    /// The spectrum of the present look's frame of one drive or gauge.
    fn transform(&mut self, k: usize) {
        let (n, h) = (self.set.nfft, &self.heard[k]);
        let from = self.end + n;
        let of = |i: usize| h[(from + i) % (2 * n)];
        let mean = (0..n).map(of).sum::<f64>() / n as f64;
        for (i, z) in self.scratch.iter_mut().enumerate() {
            *z = ((of(i) - mean) * self.hann[i], 0.0);
        }
        fft::fft_in_place(&mut self.scratch);
    }

    /// Hold the spectrum of a gauge against its limit.
    fn hold(&mut self, gauge: usize) {
        let Some(guard) = self.guard else { return };
        let (gauges, drives) = (self.set.slots.len(), self.set.drives);
        let (mut most, mut cuts) = ((0.0, self.set.band.0), None);
        for line in self.set.band.0..self.set.band.1 {
            let (re, im) = self.scratch[line];
            let power = re * re + im * im;
            let ratio = self.scale * power / self.set.limit[line * gauges + gauge];
            if ratio > most.0 {
                most = (ratio, line);
            }
            let over = ratio > guard.alone
                || (self.explains && ratio > guard.changed && {
                    let at = line - self.set.band.0;
                    let row = at * gauges + gauge;
                    let of = &self.known.response[row * drives..][..drives];
                    let said: C64 = of.iter().zip(&self.spectra).map(|(h, d)| *h * d[at]).sum();
                    power * self.known.expected[row] > guard.changed * said.norm_sqr()
                });
            if over && cuts.is_none_or(|(r, _)| ratio > r) {
                cuts = Some((ratio, line));
            }
        }
        let worst = |(ratio, line): (f64, usize)| WorstLine {
            over_db: 10.0 * ratio.log10(),
            gauge,
            line,
        };
        let past = 10.0 * (most.0 / guard.alone).log10();
        if most.0 > 0.0 && self.highest.is_none_or(|(_, was)| past > was) {
            self.highest = Some((worst(most), past));
        }
        match (&mut self.excess, cuts) {
            (Some(e), _) => {
                let now = worst(most);
                if now.over_db > e.at.over_db {
                    e.at = now;
                }
            }
            (None, Some(cut)) => {
                self.ramp.ramp_to(-DOWN_DB, DOWN_DB / DOWN_S);
                let margin = if cut.0 > guard.alone {
                    guard.alone
                } else {
                    guard.changed
                };
                self.excess = Some(Excess {
                    at: worst(cut),
                    margin_db: 10.0 * margin.log10(),
                    before: self.played,
                    after: 0,
                });
            }
            (None, None) => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const N: usize = 256;
    const BLOCK: usize = 16;

    /// A record with nothing on it that a line of `line` cycles in a frame length stands
    /// out of, `over` times its limit.
    fn tone(line: usize, over: f64, samples: usize) -> Vec<f64> {
        let w = std::f64::consts::TAU * line as f64 / N as f64;
        // A Hann line reads a sine's power over 1.5 lines.
        let peak = (2.0 * 1.5 * over).sqrt();
        (0..samples).map(|i| peak * (w * i as f64).sin()).collect()
    }

    fn watch() -> (Arc<Mutex<Inside>>, Arc<DriveRamp>) {
        let ramp = Arc::new(DriveRamp::new(40.0, 1.0));
        let set = Watched {
            slots: vec![0],
            drives: 1,
            limit: vec![1.0; N / 2 + 1],
            band: (8, 100),
            nfft: N,
            // Lines 1 Hz apart.
            fs_hz: N as f64,
        };
        let inside = Inside::new(set, ramp.clone());
        inside.lock().unwrap().guard(Some(Guard {
            alone: 10.0,
            changed: 3.0,
        }));
        (inside, ramp)
    }

    /// Hear `x` in blocks while `drive` plays, and give the excess met.
    fn hear(inside: &Mutex<Inside>, x: &[f64], drive: Option<&[f64]>) -> Option<Excess> {
        let mut w = inside.lock().unwrap();
        w.begin(drive.map(|d| vec![d.to_vec()]).unwrap_or_default(), true);
        for block in x.chunks(BLOCK) {
            let block: Vec<f32> = block.iter().map(|v| *v as f32).collect();
            w.hear(&block, block.len());
        }
        w.excess()
    }

    /// The article gives back its drive, and is expected at its limit.
    fn as_driven(inside: &Mutex<Inside>, expected: f64) {
        inside.lock().unwrap().know(Known {
            response: vec![C64::new(1.0, 0.0); 92],
            expected: vec![expected; 92],
        });
    }

    #[test]
    fn a_line_far_over_brings_the_ramp_down_before_the_frame_is_over() {
        let (inside, ramp) = watch();
        let met = hear(&inside, &tone(40, 1000.0, N), None).expect("over");
        assert_eq!((met.at.line, met.at.gauge), (40, 0));
        assert!(met.before < 3 * N / 4, "{met:?}");
        assert_eq!(met.before + met.after, N);
        assert_eq!(ramp.target_db(), -DOWN_DB);
        // At rest, everything starts again.
        inside.lock().unwrap().clear();
        assert_eq!(inside.lock().unwrap().excess(), None);
    }

    /// The drives went to zero between two looks: what was heard since the last one is read, and
    /// a look that had begun is finished.
    #[test]
    fn the_last_look_reads_what_no_look_had() {
        let (inside, _) = watch();
        let quiet = tone(40, 0.01, 2 * N);
        assert_eq!(hear(&inside, &quiet, None), None);
        let before = inside.lock().unwrap().highest().expect("it was read").1;
        // Less than the time from one look to the next.
        let loud = tone(40, 1e7, N / LOOKS - BLOCK);
        assert_eq!(hear(&inside, &loud, None), None);
        inside.lock().unwrap().last_look();
        let met = inside.lock().unwrap().excess().expect("over");
        assert!(met.at.over_db > met.margin_db, "{met:?}");
        assert!(inside.lock().unwrap().highest().unwrap().1 > before);
        inside.lock().unwrap().level_changes();
        assert_eq!(inside.lock().unwrap().highest(), None);
    }

    #[test]
    fn a_line_under_its_margin_does_not_cut_alone() {
        let (inside, ramp) = watch();
        assert_eq!(hear(&inside, &tone(40, 8.0, 4 * N), None), None);
        assert_eq!(ramp.target_db(), 0.0);
        inside.lock().unwrap().guard(None);
        assert_eq!(hear(&inside, &tone(40, 1000.0, N), None), None);
    }

    /// Eight times the limit is scatter when the drive had as much, and a change when it
    /// had not.
    #[test]
    fn what_the_drive_explains_is_not_an_excess() {
        let high = tone(40, 8.0, 4 * N);
        let (inside, _) = watch();
        as_driven(&inside, 1.0);
        assert_eq!(hear(&inside, &high, Some(&high)), None);
        let (inside, ramp) = watch();
        as_driven(&inside, 1.0);
        let usual = tone(40, 1.0, 4 * N);
        let met = hear(&inside, &high, Some(&usual)).expect("changed");
        assert_eq!(met.at.line, 40);
        assert!((met.margin_db - 10.0 * 3f64.log10()).abs() < 1e-9);
        assert_eq!(ramp.target_db(), -DOWN_DB);
        // The drive tells nothing until a whole frame of it is known.
        assert!(met.before >= N, "{met:?}");
    }

    /// The same change where little was expected leaves the line under its limit in the
    /// mean, so its scatter does not cut.
    #[test]
    fn a_change_that_stays_under_the_limit_does_not_cut() {
        let (inside, _) = watch();
        as_driven(&inside, 0.1);
        let (high, usual) = (tone(40, 8.0, 4 * N), tone(40, 1.0, 4 * N));
        assert_eq!(hear(&inside, &high, Some(&usual)), None);
    }
}
