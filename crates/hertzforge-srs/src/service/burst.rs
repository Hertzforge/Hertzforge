//! The estimate of a burst played over and over: the one the identification ends on, and
//! the one a display draws while it plays.

use hertzforge_dsp::fft::fft_in_place;

/// A gain's lines from 0 Hz: the complex estimate, its coherence and the drive's power.
pub(super) type Lines = (Vec<(f64, f64)>, Vec<f64>, Vec<f64>);

/// How the identification reads its burst.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BurstEstimate {
    pub(super) fs_hz: f64,
    pub(super) nfft: usize,
    /// The samples from one burst to the next, for a burst a few samples long; `None` for one
    /// that fills its time.
    pub(super) period: Option<usize>,
    pub(super) band_hz: (f64, f64),
}

/// The estimate so far, on the lines inside the band.
#[derive(Debug, Clone, PartialEq)]
pub struct HeardSoFar {
    pub freqs_hz: Vec<f64>,
    pub h: Vec<(f64, f64)>,
    pub coherence: Vec<f64>,
}

impl BurstEstimate {
    /// The fewest samples that say anything: one average alone reads a coherence of one.
    pub fn least(&self) -> usize {
        self.period.map_or(self.nfft + self.nfft / 2, |p| 2 * p)
    }

    pub(super) fn lines(&self, drive: &[f64], response: &[f64]) -> Lines {
        if let Some(period) = self.period {
            return pulse_lines(drive, response, period, self.nfft);
        }
        welch_lines(drive, response, self.fs_hz, self.nfft)
    }

    /// The gain of what has been heard of a play so far; `None` before [`Self::least`].
    pub fn so_far(&self, drive: &[f64], response: &[f64]) -> Option<HeardSoFar> {
        let n = drive.len().min(response.len());
        if n < self.least() {
            return None;
        }
        let (h, coherence, _) = self.lines(&drive[..n], &response[..n]);
        let df = self.fs_hz / self.nfft as f64;
        let (lo, hi) = self.band_hz;
        let mut out = HeardSoFar {
            freqs_hz: Vec::new(),
            h: Vec::new(),
            coherence: Vec::new(),
        };
        for (k, (h, c)) in h.into_iter().zip(coherence).enumerate() {
            let f = k as f64 * df;
            if f >= lo && f <= hi {
                out.freqs_hz.push(f);
                out.h.push(h);
                out.coherence.push(c);
            }
        }
        Some(out)
    }
}

/// Welch Hv and the coherence of a burst that fills its time.
///
/// SRS stays on Hv = sqrt(Gyy/Gxx) on purpose, not H1 = |Gxy|/Gxx. H1
/// removes Hv's high reading under response noise (up to 1 dB, which brings
/// the first pulse in low, the safe side). But SRS identifies on short
/// blocks (0.16 s), and on sharp modes leakage makes H1 read about 0.6 dB
/// low, which brings the first pulse in high. On two Q30 modes at 240 and
/// 260 Hz at 51.2 kHz that moves the law check's "close modes" case from
/// +2.99 dB to +3.01 dB against its 3 dB limit. Moving SRS to H1 needs
/// longer identification blocks first.
pub(super) fn welch_lines(drive: &[f64], response: &[f64], fs_hz: f64, nfft: usize) -> Lines {
    let (h, coh) = hertzforge_dsp::frf::h_estimate_hv_with_coherence(drive, response, fs_hz, nfft);
    // The drive's power by the estimate's own blocks, for which lines it left out.
    let (_, gxx) = hertzforge_dsp::spectrum::psd_welch(drive, fs_hz, nfft, 0.5);
    (h, coh, gxx)
}

/// Hv and the coherence of a pulse repeated every `period` samples, averaged over the pulses,
/// each with its whole ring-down and no window.
///
/// Welch's windowed blocks are for a drive that is always on. A pulse a few samples
/// long meets the window wherever it falls, at the start of the record at the
/// window's zero, while its ring-down meets the window's middle: the drive read
/// there is next to nothing, the response is not, and the gain came out hundreds of
/// times high with a coherence near one. Here each pulse and all it caused are read
/// alike. The period is folded onto the block, so the lines are the block's and each
/// holds the whole period's transform at its frequency.
fn pulse_lines(drive: &[f64], response: &[f64], period: usize, nfft: usize) -> Lines {
    let folded = |x: &[f64]| {
        let mut buf = vec![(0.0f64, 0.0f64); nfft];
        for (i, v) in x.iter().enumerate() {
            buf[i % nfft].0 += v;
        }
        fft_in_place(&mut buf);
        buf
    };
    let nout = nfft / 2 + 1;
    let (mut gxx, mut gyy) = (vec![0.0f64; nout], vec![0.0f64; nout]);
    let mut gxy = vec![(0.0f64, 0.0f64); nout];
    for (x, y) in drive
        .chunks_exact(period.max(1))
        .zip(response.chunks_exact(period.max(1)))
    {
        let (x, y) = (folded(x), folded(y));
        for k in 0..nout {
            let ((xr, xi), (yr, yi)) = (x[k], y[k]);
            gxx[k] += xr * xr + xi * xi;
            gyy[k] += yr * yr + yi * yi;
            // <X conj(Y)>, as the Welch estimate has it.
            gxy[k].0 += xr * yr + xi * yi;
            gxy[k].1 += xi * yr - xr * yi;
        }
    }
    let mut h = vec![(0.0f64, 0.0f64); nout];
    let mut coh = vec![0.0f64; nout];
    for k in 0..nout {
        if gxx[k] <= 0.0 || gyy[k] <= 0.0 {
            continue;
        }
        let (re, im) = gxy[k];
        let cross = re.hypot(im);
        if cross > 0.0 {
            let mag = (gyy[k] / gxx[k]).sqrt();
            h[k] = (mag * re / cross, mag * im / cross);
        }
        coh[k] = (cross * cross / (gxx[k] * gyy[k])).clamp(0.0, 1.0);
    }
    (h, coh, gxx)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A few-sample pulse is read as the identification reads it, on part of the play too:
    /// averaged, windowed blocks get the gain of a ringing article wrong.
    #[test]
    fn a_pulse_is_read_alike_while_it_plays() {
        let (fs_hz, nfft, period) = (8192.0, 1024, 1536);
        let how = BurstEstimate {
            fs_hz,
            nfft,
            period: Some(period),
            band_hz: (100.0, 2000.0),
        };
        // One mode at 400 Hz, ringing for longer than the pulse lasts.
        let (r, w) = (0.99f64, std::f64::consts::TAU * 400.0 / fs_hz);
        let (a1, a2) = (2.0 * r * w.cos(), -r * r);
        let gain = |f: f64| {
            let t = std::f64::consts::TAU * f / fs_hz;
            let re = 1.0 - a1 * t.cos() - a2 * (2.0 * t).cos();
            let im = a1 * t.sin() + a2 * (2.0 * t).sin();
            1.0 / re.hypot(im)
        };
        let mut drive = vec![0.0; 8 * period];
        for one in drive.chunks_mut(period) {
            one[..2].fill(1.0);
        }
        let mut response = vec![0.0; drive.len()];
        for i in 0..drive.len() {
            let back = |n: usize| i.checked_sub(n).map_or(0.0, |k| response[k]);
            response[i] = drive[i] + a1 * back(1) + a2 * back(2);
        }
        assert!(how
            .so_far(&drive[..how.least() - 1], &response[..])
            .is_none());
        for heard in [how.least(), 3 * period + 700, drive.len()] {
            let e = how.so_far(&drive[..heard], &response[..heard]).unwrap();
            assert!(e.freqs_hz[0] >= 100.0 && *e.freqs_hz.last().unwrap() <= 2000.0);
            for (f, (re, im)) in e.freqs_hz.iter().zip(&e.h) {
                let off = re.hypot(*im) / gain(*f) - 1.0;
                assert!(off.abs() < 0.02, "{f} Hz after {heard} samples: {off}");
            }
        }
    }
}
