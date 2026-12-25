//! The trust gate's release: lines held at the identification for low coherence
//! are judged again by the control loop at test level.
//!
//! The identification runs at its own level (by default -20 dB of the
//! reference). Lines near the station's noise floor there read coherence under
//! `hinv.trust_coherence_floor` and the law holds them at their starting drive.
//! At test level the same lines can be well above the floor. So each judged
//! loop the service also estimates, per held line, the coherence between the
//! drive it synthesized and the control response, with the identification's
//! own estimator (H1, Hann blocks at 50 % overlap, the response aligned to the
//! drive by the pipeline lag the identification measured, the composite built
//! by the identification's rule). A window is at least
//! [`config::PRETEST_STEP_MIN_BLOCKS`] blocks, gathered over consecutive loops
//! when one loop holds fewer. A line coherent for
//! [`config::TRUST_RELEASE_WINDOWS`] windows in a row is released: its `|H|^2`
//! and coherence become the window's, so the law trusts it, seeds it again from
//! the new gain and corrects it like any other line.
//!
//! A line held for the operator's gain floor (`hinv.trust_h_floor_frac` above
//! 0), or with no measured gain (it has no drive to judge), is never released.
//! A released line is not held again; the divergence accounting and the
//! envelope protections guard it as they guard every line.

use super::{composite_identification, config, engine, ChannelEstimate, EventKind, RandomService};
use hertzforge_dsp::frf::CrossSpectra;

/// The release's state over one run, from the identification on.
#[derive(Debug, Clone, Default)]
pub(super) struct TrustRelease {
    /// Per line: held for low coherence only, and still to be judged.
    candidate: Vec<bool>,
    /// This window's sums, one per control channel, in control order.
    window: Vec<CrossSpectra>,
    /// Per line, consecutive judged windows at or above the floor.
    streak: Vec<u32>,
    /// The lines released so far, in the order they were released.
    released: Vec<usize>,
    /// The composite coherence of the last window judged, per line (empty
    /// before the first).
    judged: Vec<f64>,
}

impl TrustRelease {
    /// Whether any line is still to be judged.
    pub(super) fn pending(&self) -> bool {
        self.candidate.iter().any(|&c| c)
    }

    /// Forget this window's blocks (a restart transient, or a new
    /// identification).
    pub(super) fn clear_window(&mut self) {
        self.window.clear();
    }
}

impl RandomService {
    /// Start the release from the identification just made: the candidates are
    /// the control lines the trust gate holds for low coherence only.
    pub(super) fn begin_trust_release(&mut self) {
        let n = self.coherence.len().min(self.h_mag2.len());
        let (lo, hi) = (self.band.0.min(n), self.band.1.min(n));
        let floor = self.cfg.hinv.trust_coherence_floor;
        let floor2 = self.trust_gain_floor2();
        let mut candidate = vec![false; n];
        for (k, c) in candidate.iter_mut().enumerate().take(hi).skip(lo) {
            let h2 = self.h_mag2[k];
            *c = self.is_control_line(k)
                && self.coherence[k] < floor
                && h2.is_finite()
                && h2 > 0.0
                && !(floor2 > 0.0 && h2 < floor2);
        }
        self.trust_release = TrustRelease {
            candidate,
            window: Vec::new(),
            streak: vec![0; n],
            released: Vec::new(),
            judged: Vec::new(),
        };
    }

    /// The operator's trust gain floor as `|H|^2`, `(trust_h_floor_frac *
    /// Hmax)^2` over the band's identified gain; 0 when the floor is off.
    fn trust_gain_floor2(&self) -> f64 {
        let frac = self.cfg.hinv.trust_h_floor_frac;
        let n = self.h_mag2.len();
        let (lo, hi) = (self.band.0.min(n), self.band.1.min(n));
        if frac <= 0.0 || lo >= hi {
            return 0.0;
        }
        let peak = self.h_mag2[lo..hi].iter().copied().fold(0.0f64, f64::max);
        frac * frac * peak
    }

    /// The lines the control loop has released from the trust gate, in the order
    /// it released them.
    pub fn trust_released_lines(&self) -> &[usize] {
        &self.trust_release.released
    }

    /// The drive-to-control coherence of the last window the release judged at
    /// test level, per line of the grid (empty before the first window, and
    /// when the gate held no line it could release).
    pub fn trust_release_coherence(&self) -> &[f64] {
        &self.trust_release.judged
    }

    /// Add this judged loop's drive and control responses to the window, and
    /// when the window holds enough blocks, judge the held lines on it and
    /// release those coherent for long enough.
    pub(super) fn judge_trust_release(&mut self, seg: &engine::SegmentResult, drive: &[f64]) {
        if !self.trust_release.pending() {
            return;
        }
        let nfft = self.loop_cfg.nfft;
        let lag = self.sysid_lag_frames;
        let slots: Vec<Option<usize>> = self
            .cfg
            .control
            .indices()
            .iter()
            .map(|&i| self.slot_of(i))
            .collect();
        if self.trust_release.window.len() != slots.len() {
            self.trust_release.window = vec![CrossSpectra::new(nfft); slots.len()];
        }
        // The response follows the drive by the pipeline lag: pair the
        // response from `lag` on with the drive from its start, as the
        // identification and the drive-referenced FRF pairs do.
        for (acc, slot) in self.trust_release.window.iter_mut().zip(&slots) {
            let Some(slot) = *slot else { continue };
            let resp = seg.channel(slot);
            if lag >= resp.len() {
                continue;
            }
            acc.add(drive, &resp[lag..]);
        }
        let blocks = self
            .trust_release
            .window
            .iter()
            .map(CrossSpectra::blocks)
            .min()
            .unwrap_or(0);
        if blocks < config::PRETEST_STEP_MIN_BLOCKS {
            return;
        }
        let per_channel: Vec<ChannelEstimate> = self
            .trust_release
            .window
            .iter()
            .map(CrossSpectra::h1_with_coherence)
            .collect();
        self.trust_release.clear_window();
        let Ok((_h, mag2, coh)) = composite_identification(
            &per_channel,
            &self.cfg.control.weights(),
            self.cfg.control.mode,
        ) else {
            return;
        };
        self.trust_release.judged.clone_from(&coh);
        let floor = self.cfg.hinv.trust_coherence_floor;
        let floor2 = self.trust_gain_floor2();
        let n = self
            .trust_release
            .candidate
            .len()
            .min(coh.len())
            .min(mag2.len());
        let mut batch: Vec<(usize, f64)> = Vec::new();
        for k in 0..n {
            if !self.trust_release.candidate[k] {
                continue;
            }
            if coh[k] < floor {
                self.trust_release.streak[k] = 0;
                continue;
            }
            self.trust_release.streak[k] += 1;
            if self.trust_release.streak[k] < config::TRUST_RELEASE_WINDOWS {
                continue;
            }
            let h2 = mag2[k];
            if !(h2.is_finite() && h2 > 0.0) || (floor2 > 0.0 && h2 < floor2) {
                // Coherent, but the gain measured at test level is under the
                // operator's floor (or none): the floor holds it.
                self.trust_release.candidate[k] = false;
                continue;
            }
            self.trust_release.candidate[k] = false;
            // A held model's gain stays the model's; the line is only trusted again.
            if !self.held {
                self.h_mag2[k] = h2;
            }
            self.coherence[k] = coh[k];
            batch.push((k, coh[k]));
        }
        if batch.is_empty() {
            return;
        }
        let lines: Vec<usize> = batch.iter().map(|&(k, _)| k).collect();
        let (cmin, cmax) = batch
            .iter()
            .fold((f64::INFINITY, f64::NEG_INFINITY), |(a, b), &(_, c)| {
                (a.min(c), b.max(c))
            });
        let ranges = line_ranges(&lines, self.df_hz);
        let shown = ranges.len().min(8);
        let more = if ranges.len() > shown {
            format!(" and {} more ranges", ranges.len() - shown)
        } else {
            String::new()
        };
        let coherence = if (cmax - cmin).abs() < 0.005 {
            format!("coherence {cmin:.2}")
        } else {
            format!("coherence {cmin:.2} to {cmax:.2}")
        };
        self.log.push(EventKind::Note {
            text: format!(
                "trust gate: released {} line{} ({}{more}), coherent at test level ({coherence})",
                lines.len(),
                if lines.len() == 1 { "" } else { "s" },
                ranges[..shown].join(", "),
            ),
        });
        self.trust_release.released.extend(lines);
    }
}

/// Lines as frequency ranges, `"5.0 to 10.0 Hz"` or `"14.0 Hz"`, in order.
pub(super) fn line_ranges(lines: &[usize], df: f64) -> Vec<String> {
    let mut ranges: Vec<String> = Vec::new();
    let Some(&first) = lines.first() else {
        return ranges;
    };
    let (mut start, mut prev) = (first, first);
    for &k in lines.iter().skip(1).chain(std::iter::once(&usize::MAX)) {
        if k != prev + 1 {
            let (a, b) = (start as f64 * df, prev as f64 * df);
            ranges.push(if start == prev {
                format!("{a:.1} Hz")
            } else {
                format!("{a:.1} to {b:.1} Hz")
            });
            start = k;
        }
        prev = k;
    }
    ranges
}
