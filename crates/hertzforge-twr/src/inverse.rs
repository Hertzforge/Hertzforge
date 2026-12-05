//! The inverse on the RECORD grid: the exact inverse of the sysid FRF down to
//! a gain floor, `|H|^2` held at the floor below it, interpolated from the sysid grid onto the (much finer) record grid, plus
//! the per-bin trust data the law's mask is built from.
//!
//! # Grid interpolation
//!
//! H is estimated at `nfft_sysid` (df = fs/nfft, e.g. 4 Hz); the record grid is
//! `n_record` points (df often < 1 Hz). The inverse `G` is interpolated LINEARLY
//! on (re, im) independently: `G` is bounded by construction (the gain floor
//! caps `|G| <= 1/sqrt(eps)`), so there is no pole to interpolate across, and
//! residual interpolation error is exactly what the iteration absorbs (that is
//! the point of iterating). Coherence interpolates nearest-bin (it is a trust
//! CLASS, not a smooth quantity).
//!
//! # Gain floor
//!
//! `eps = (tikhonov_beta_floor * Hmax_inband)^2` with `Hmax` taken over the
//! IN-BAND sysid bins only - out-of-band junk (where the excitation put no
//! energy and |H| is noise) must not set the floor. Each line's inverse is
//! `conj(H) / max(|H|^2, eps)`: exact at or above the floor, so the first drive
//! is not short of `R/H` where the plant gain rolls off, and as if the gain were
//! the floor's below it. The Tikhonov form `conj(H) / (|H|^2 + eps)` it replaces
//! was short by `1/(1 + eps/|H|^2)`, 1.94 dB at a tenth of the peak gain. A line
//! with no measured gain gets no drive.

use hertzforge_dsp::fft::Cplx;
use hertzforge_dsp::frf;
use serde::{Deserialize, Serialize};

use crate::grid::RecordGrid;
use crate::sysid::SysIdResult;
use crate::TwrError;

/// Inversion + trust configuration.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct InverseConfig {
    /// Gain floor as a fraction of the in-band peak |H|: a line whose gain is
    /// at or above `beta_floor * Hmax` is inverted exactly, one below it as if
    /// its gain were the floor's. Default 0.05 (26 dB below the peak). The name
    /// is kept from the Tikhonov inverse it set before, for saved setups.
    pub tikhonov_beta_floor: f64,
    /// Per-bin coherence floor for the trust mask: bins identified with
    /// coherence below this get NO correction updates (held, never amplified).
    /// Default 0.9.
    pub coherence_floor: f64,
}

impl Default for InverseConfig {
    fn default() -> Self {
        InverseConfig {
            tikhonov_beta_floor: 0.05,
            coherence_floor: 0.9,
        }
    }
}

impl InverseConfig {
    pub fn validate(&self) -> Result<(), TwrError> {
        if !(self.tikhonov_beta_floor > 0.0 && self.tikhonov_beta_floor < 1.0) {
            return Err(TwrError::Config(
                "tikhonov_beta_floor must be in (0, 1)".into(),
            ));
        }
        if !(self.coherence_floor >= 0.0 && self.coherence_floor <= 1.0) {
            return Err(TwrError::Config("coherence_floor must be in [0, 1]".into()));
        }
        Ok(())
    }
}

/// The regularized inverse resampled onto the record grid.
#[derive(Debug, Clone, PartialEq)]
pub struct GridInverse {
    /// `G[k]` on record-grid bins `0 ..= n/2`.
    pub g: Vec<Cplx>,
    /// Nearest-bin coherence on the record grid (trust input for the mask).
    pub coherence: Vec<f64>,
    /// The gain floor actually used, `(tikhonov_beta_floor * hmax_inband)^2`
    /// (units |H|^2): `|H|^2` is held here on the lines below it.
    pub eps: f64,
    /// In-band peak |H| the epsilon was derived from.
    pub hmax_inband: f64,
}

impl GridInverse {
    /// Build from a sysid result for `grid`, regularizing with `cfg` over the
    /// identification band `[f_lo_hz, f_hi_hz]`.
    pub fn from_sysid(
        sysid: &SysIdResult,
        cfg: &InverseConfig,
        grid: &RecordGrid,
        f_lo_hz: f64,
        f_hi_hz: f64,
    ) -> Result<Self, TwrError> {
        cfg.validate()?;
        if (sysid.fs_hz - grid.fs_hz).abs() > 1e-9 {
            return Err(TwrError::Config(format!(
                "sysid fs {} != grid fs {}",
                sysid.fs_hz, grid.fs_hz
            )));
        }
        let df_sysid = sysid.df();
        // The regularization keys off the in-band peak |H| the identification
        // can vouch for: bins at or over the coherence floor. A bin the
        // excitation did not reach (a band wider than the identification's)
        // carries noise over nothing, often orders of magnitude over the real
        // gain, and an epsilon set from it holds the whole inverse down.
        let vouched = h_band_only(sysid, f_lo_hz, f_hi_hz, cfg.coherence_floor);
        let hmax = vouched
            .iter()
            .map(|&(re, im)| (re * re + im * im).sqrt())
            .fold(0.0f64, f64::max);
        if hmax <= 0.0 {
            return Err(TwrError::SysId(format!(
                "no in-band plant gain identified at or over the coherence floor {} \
                 (|H| = 0 across the band's trusted bins)",
                cfg.coherence_floor
            )));
        }
        let eps = frf::suggest_epsilon(&vouched, cfg.tikhonov_beta_floor);

        // CONVENTION BRIDGE (load-bearing - the TWR analog of hertzforge-dsp's pinned
        // FRF phase sign; do not "simplify"). The H1 estimate returns H in the
        // STANDARD z-domain convention (a lagging plant has negative phase),
        // pinned by hertzforge-dsp's delay-plant test. But this crate SYNTHESIZES
        // drive spectra with `hertzforge_dsp::fft`, whose forward transform is the
        // POSITIVE-exponent DFT (see `transform_in_place`: forward theta =
        // +TAU/len); under that transform the multiplier that delays a signal by
        // `d` samples is `e^{+j w d}`, i.e. the CONJUGATE of the standard
        // z-domain H. So the transfer multiplier applicable to spectra built
        // with this crate's fft is `M = conj(H_std)`, and the drive inverse must
        // be built from M, not H_std. Feeding conj(H) into the inverse does
        // exactly that: G = conj(M)/max(|M|^2, eps) with M = conj(H_std).
        // Verified end-to-end by `tests/phase_alignment.rs` (a pure gain+delay
        // plant: the initial drive must land the response ON the target, not
        // 2*delay late). Getting this sign wrong reproduces as an immediate
        // envelope abort with the response ~2*delay late.
        let m: Vec<Cplx> = sysid.h.iter().map(|&(re, im)| (re, -im)).collect();
        let g_sysid: Vec<Cplx> = m
            .iter()
            .map(|&(re, im)| {
                let den = (re * re + im * im).max(eps);
                if den > 0.0 {
                    (re / den, -im / den)
                } else {
                    (0.0, 0.0)
                }
            })
            .collect();

        // Interpolate onto the record grid.
        let nb = grid.n_bins();
        let last = sysid.h.len() - 1;
        let mut g = Vec::with_capacity(nb);
        let mut coherence = Vec::with_capacity(nb);
        for k in 0..nb {
            let f = grid.freq(k);
            let pos = f / df_sysid;
            let i0 = (pos.floor() as usize).min(last);
            let i1 = (i0 + 1).min(last);
            let fr = (pos - i0 as f64).clamp(0.0, 1.0);
            let (a, b) = (g_sysid[i0], g_sysid[i1]);
            g.push((a.0 * (1.0 - fr) + b.0 * fr, a.1 * (1.0 - fr) + b.1 * fr));
            let ci = if fr < 0.5 { i0 } else { i1 };
            coherence.push(sysid.coherence[ci]);
        }
        Ok(GridInverse {
            g,
            coherence,
            eps,
            hmax_inband: hmax,
        })
    }
}

/// The sysid FRF restricted to the band's bins at or over the coherence floor
/// (zeros elsewhere) - so the gain floor keys off the peak the
/// identification can vouch for.
fn h_band_only(sysid: &SysIdResult, f_lo_hz: f64, f_hi_hz: f64, coherence_floor: f64) -> Vec<Cplx> {
    let df = sysid.df();
    sysid
        .h
        .iter()
        .enumerate()
        .map(|(k, &h)| {
            let f = k as f64 * df;
            let c = sysid.coherence.get(k).copied().unwrap_or(0.0);
            if f >= f_lo_hz && f <= f_hi_hz && c >= coherence_floor {
                h
            } else {
                (0.0, 0.0)
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sysid::SysIdResult;

    /// A synthetic sysid result with H = 2.0 flat in band and garbage outside.
    fn flat_sysid(fs: f64, nfft: usize) -> SysIdResult {
        let nb = nfft / 2 + 1;
        let df = fs / nfft as f64;
        let mut h = Vec::with_capacity(nb);
        let mut c = Vec::with_capacity(nb);
        for k in 0..nb {
            let f = k as f64 * df;
            if (20.0..=2000.0).contains(&f) {
                h.push((2.0, 0.0));
                c.push(0.99);
            } else {
                h.push((250.0, 0.0)); // out-of-band junk that must NOT set eps
                c.push(0.05);
            }
        }
        SysIdResult {
            h,
            coherence: c,
            nfft,
            fs_hz: fs,
            in_band_mean_coherence: 0.99,
        }
    }

    #[test]
    fn eps_keys_off_the_in_band_peak_only() {
        let fs = 8192.0;
        let sysid = flat_sysid(fs, 2048);
        let grid = RecordGrid::new(fs, 6000, 512, 512);
        let inv = GridInverse::from_sysid(&sysid, &InverseConfig::default(), &grid, 20.0, 2000.0)
            .unwrap();
        assert!((inv.hmax_inband - 2.0).abs() < 1e-12);
        let expect = (0.05f64 * 2.0).powi(2);
        assert!((inv.eps - expect).abs() < 1e-12, "eps {}", inv.eps);
    }

    /// A bin inside the band that the identification did not excite (its
    /// coherence near zero) carries a gain that is noise over nothing. On a
    /// shaker bench (2026-12-02) such bins near the top of a band wider than
    /// the identification's read 8,800 to 68,000 g/V against a real 133 g/V
    /// peak, and the epsilon they set held the first drive about fifty times
    /// too low. The epsilon keys off the bins the coherence floor admits.
    #[test]
    fn eps_ignores_in_band_bins_under_the_coherence_floor() {
        let fs = 8192.0;
        let mut sysid = flat_sysid(fs, 2048);
        let df = fs / 2048.0;
        for (k, (h, c)) in sysid
            .h
            .iter_mut()
            .zip(sysid.coherence.iter_mut())
            .enumerate()
        {
            let f = k as f64 * df;
            if (1800.0..=2000.0).contains(&f) {
                *h = (5000.0, 0.0);
                *c = 0.01;
            }
        }
        let grid = RecordGrid::new(fs, 6000, 512, 512);
        let inv = GridInverse::from_sysid(&sysid, &InverseConfig::default(), &grid, 20.0, 2000.0)
            .unwrap();
        assert!(
            (inv.hmax_inband - 2.0).abs() < 1e-12,
            "the in-band peak came from an unexcited bin: {}",
            inv.hmax_inband
        );
        let expect = (0.05f64 * 2.0).powi(2);
        assert!((inv.eps - expect).abs() < 1e-12, "eps {}", inv.eps);
    }

    #[test]
    fn in_band_inverse_is_one_over_h_and_interpolates() {
        let fs = 8192.0;
        let sysid = flat_sysid(fs, 2048);
        let grid = RecordGrid::new(fs, 6000, 512, 512);
        let inv = GridInverse::from_sysid(&sysid, &InverseConfig::default(), &grid, 20.0, 2000.0)
            .unwrap();
        assert_eq!(inv.g.len(), grid.n_bins());
        // At 500 Hz (well in-band, far over the floor): G = 1/2 exactly.
        let k = (500.0 / grid.df()).round() as usize;
        let g = inv.g[k];
        assert!(
            (g.0 - 0.5).abs() < 1e-12 && g.1.abs() < 1e-12,
            "{g:?}"
        );
        // Coherence mapped nearest-bin.
        assert!(inv.coherence[k] > 0.9);
    }

    /// A line whose gain is a tenth of the in-band peak, inside the band and
    /// over the 0.05 gain floor: the first drive is the reference through this
    /// inverse, so the inverse must be exactly 1/H there. The Tikhonov inverse
    /// conj(H)/(|H|^2 + eps) was short by 1/(1 + eps/|H|^2), 1.94 dB at a tenth
    /// of the peak, so the first play started that much low where the plant
    /// gain rolls off. A line under the floor is inverted as if its gain were
    /// the floor's, so the inverse stays bounded by 1/(floor * Hmax).
    #[test]
    fn inverse_is_exact_above_the_gain_floor_and_floored_below() {
        let fs = 8192.0;
        let mut sysid = flat_sysid(fs, 2048);
        let df = fs / 2048.0;
        for (k, h) in sysid.h.iter_mut().enumerate() {
            let f = k as f64 * df;
            if (900.0..=1100.0).contains(&f) {
                *h = (0.0, 0.2); // 0.1 of the 2.0 peak, over the 0.05 floor
            } else if (1300.0..=1500.0).contains(&f) {
                *h = (0.04, 0.0); // 0.02 of the peak, under the floor
            }
        }
        let grid = RecordGrid::new(fs, 6000, 512, 512);
        let inv = GridInverse::from_sysid(&sysid, &InverseConfig::default(), &grid, 20.0, 2000.0)
            .unwrap();
        // The convention bridge conjugates H, so G = 1/conj(H): for H = 0.2j
        // (conj -0.2j) the exact inverse is +5j.
        let k = (1000.0 / grid.df()).round() as usize;
        let g = inv.g[k];
        assert!(
            g.0.abs() < 1e-9 && (g.1 - 5.0).abs() < 1e-9,
            "a line at 0.1 of the peak gain must invert exactly to 5j: {g:?} \
             (|G| {:.3}, {:+.2} dB from exact)",
            (g.0 * g.0 + g.1 * g.1).sqrt(),
            20.0 * ((g.0 * g.0 + g.1 * g.1).sqrt() / 5.0).log10()
        );
        // Under the floor: |H|^2 held at (0.05 * 2)^2 = 0.01, G = 0.04 / 0.01 = 4.
        let k = (1400.0 / grid.df()).round() as usize;
        let g = inv.g[k];
        assert!((g.0 - 4.0).abs() < 1e-9 && g.1.abs() < 1e-12, "{g:?}");
        // The flat in-band lines are exact too.
        let k = (500.0 / grid.df()).round() as usize;
        assert!((inv.g[k].0 - 0.5).abs() < 1e-12, "{:?}", inv.g[k]);
    }

    #[test]
    fn fs_mismatch_is_rejected() {
        let sysid = flat_sysid(8192.0, 2048);
        let grid = RecordGrid::new(4096.0, 6000, 512, 512);
        assert!(
            GridInverse::from_sysid(&sysid, &InverseConfig::default(), &grid, 20.0, 2000.0)
                .is_err()
        );
    }
}
