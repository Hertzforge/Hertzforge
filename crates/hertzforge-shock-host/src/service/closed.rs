//! The closed loop of a classical run (`ClassicalTestConfig::control` set): the
//! pulse grid, the identified plant on it, the guarded law call and the
//! checks on what a law returns.
//!
//! The service ([`super::ClassicalShockService`]) owns the run; this module
//! holds the arithmetic and the bookkeeping it runs the loop with, so the open
//! loop's pipeline in the service is left exactly as it was.
//!
//! # The grid
//!
//! Every closed-loop record is one grid: a quiet lead-in, the compensated
//! pulse, and a quiet lead-out padded to a power of two so a record and its
//! spectrum are one transform apart. The margins are the open loop's quiet
//! surround or half a period of the control band's low edge, whichever is
//! longer (`firer::drive_margin_frames`). The
//! station plays the grid as given and measures the same number of samples.
//! The core tapers the outer half of each quiet margin to zero, so a drive
//! starts and ends at 0 V whatever the law returns: an output holds its last
//! value when a task parks.
//!
//! # Conventions
//!
//! Spectra handed to a law are in the `shock-classical` world's
//! negative-exponent convention. The identification's FRF is already in it
//! (`hertzforge_dsp::frf` returns the standard H); time waveform
//! replication's inverse is built for the positive-exponent transform, so the
//! core conjugates it.

use crate::law::{
    ClassicalControl, ClassicalLaw, ClassicalLawFactory, ClassicalLawSetup, ClassicalPlant,
    Polarity, PulseInputs, PulseOutputs,
};
use crate::service::firer::drive_margin_frames;
use crate::service::report::IdentificationSummary;
use crate::spec::ClassicalPulseSpec;
use hertzforge_dsp::fft::Cplx;
use hertzforge_shock_common::law_guard::{
    LawCall, LawCallRecord, LawClock, LawDescriptor, LawFault, LawRecordRing, LawValue,
    MissCounter, OutputRule, MAX_LAW_VALUES,
};
use hertzforge_shock_law_math::spectrum::{abs, irfft_half, mul, rfft_half};
use hertzforge_twr::grid::RecordGrid;
use hertzforge_twr::inverse::GridInverse;
use hertzforge_twr::law::{apply_coherence_gate, build_mask, mask_energy_coverage, LawConfig};
use hertzforge_twr::sysid::SysIdResult;
use serde::{Deserialize, Serialize};
use std::panic::{catch_unwind, AssertUnwindSafe};

/// A bin of the drive spectrum whose last magnitude is under this fraction of
/// the largest bin's (-40 dB) is treated as that small for the per-bin rise
/// cap. The cap compares the records as they play, after the at-rest taper,
/// and the taper spreads every bin into its neighbours: near the pulse's own
/// spectral nulls a bin that carries no drive to speak of can swing by more
/// than the cap while the law's spectrum moved by a few dB. Measured on the
/// one-mode check plant, where at -60 dB the core refused the built-in's own
/// corrections.
const BIN_RISE_FLOOR_FRACTION: f64 = 1e-2;

/// The identification drive's ends fade in and out over this long, seconds,
/// so it starts and ends at 0 V.
const SYSID_FADE_S: f64 = 0.020;

/// The pulse grid of a closed-loop run, at the adopted rate.
#[derive(Debug, Clone)]
pub(crate) struct PulseGrid {
    pub fs_hz: f64,
    /// Samples in every record (a power of two).
    pub n: usize,
    /// Quiet samples before the compensated pulse.
    pub lead: usize,
    /// The compensated pulse's length.
    pub composite_len: usize,
    /// The main pulse's first sample on the grid.
    pub main_start: usize,
    /// The main pulse's length.
    pub main_len: usize,
    /// The full-level reference on the grid, polarity applied, EU. What a
    /// pulse is judged against.
    pub reference: Vec<f64>,
    /// What the law is asked to reach: the reference limited to the control
    /// band and tapered as the core tapers every drive (see
    /// [`PulseGrid::new`]).
    pub target: Vec<f64>,
    /// `1` for a positive pulse, `-1` for a negative one.
    pub sign: f64,
}

impl PulseGrid {
    /// The grid for `spec` at `fs_hz` and a control band `band_hz`, its quiet
    /// margins sized for the band's low edge and held to what an
    /// identification in blocks of `ident_nfft` resolves
    /// ([`drive_margin_frames`]; 0, no cap).
    ///
    /// The law's target is the reference with the lines outside the band
    /// removed and the core's taper applied. A law corrects its own drive
    /// toward its target, and the core plays that drive tapered; a target the
    /// played drive cannot reach (content outside the band, or inside the
    /// taper) is error the law keeps adding drive for, pulse after pulse,
    /// that the core keeps taking away. The judgement is still against the
    /// reference.
    pub fn new(
        spec: &ClassicalPulseSpec,
        fs_hz: f64,
        polarity: Polarity,
        band_hz: (f64, f64),
        ident_nfft: usize,
    ) -> Self {
        let comp = spec.synthesize(fs_hz);
        let lead = drive_margin_frames(
            spec.duration_ms / 1000.0,
            fs_hz,
            band_hz.0,
            comp.waveform_g.len(),
            ident_nfft,
        );
        let grid = RecordGrid::new(fs_hz, comp.waveform_g.len(), lead, lead);
        let sign = match polarity {
            Polarity::Positive => 1.0,
            Polarity::Negative => -1.0,
        };
        let mut reference = grid.window_from_section(&comp.waveform_g);
        if sign < 0.0 {
            for v in reference.iter_mut() {
                *v = -*v;
            }
        }
        let mut g = PulseGrid {
            fs_hz,
            n: grid.n,
            lead,
            composite_len: comp.waveform_g.len(),
            main_start: lead + comp.pre_len,
            main_len: comp.main_len,
            target: Vec::new(),
            reference,
            sign,
        };
        g.target = g.reachable(band_hz);
        g
    }

    /// The reference limited to `band_hz` and tapered (see [`PulseGrid::new`]).
    fn reachable(&self, band_hz: (f64, f64)) -> Vec<f64> {
        let Ok(mut half) = rfft_half(&self.reference) else {
            return self.reference.clone();
        };
        for (k, v) in half.iter_mut().enumerate() {
            let f = self.freq(k);
            if f < band_hz.0 || f > band_hz.1 {
                *v = (0.0, 0.0);
            }
        }
        let Ok(mut t) = irfft_half(&half, self.n) else {
            return self.reference.clone();
        };
        self.taper(&mut t);
        t
    }

    fn record_grid(&self) -> RecordGrid {
        RecordGrid {
            fs_hz: self.fs_hz,
            n: self.n,
            pad_pre: self.lead,
            section_len: self.composite_len,
        }
    }

    /// Bin `k`'s frequency, Hz.
    pub fn freq(&self, k: usize) -> f64 {
        k as f64 * self.fs_hz / self.n as f64
    }

    /// The core's at-rest taper: the outer half of each quiet margin falls to
    /// zero on a raised cosine, so the record's first and last samples are 0.
    pub fn taper(&self, d: &mut [f64]) {
        let n = d.len().min(self.n);
        let head = self.lead / 2;
        let tail = n.saturating_sub(self.lead + self.composite_len) / 2;
        for (i, v) in d[..head.min(n)].iter_mut().enumerate() {
            *v *= rise(i, head);
        }
        for (j, v) in d[..n].iter_mut().rev().take(tail).enumerate() {
            *v *= rise(j, tail);
        }
    }

    /// The judged window on the grid, `[start, end)`: the standard's quiet
    /// windows either side of the main pulse.
    pub fn judged_window(&self, pre_frac: f64, post_frac: f64) -> (usize, usize) {
        let pre = ((self.main_len as f64) * pre_frac).round() as usize;
        let post = ((self.main_len as f64) * post_frac).round() as usize;
        (
            self.main_start.saturating_sub(pre),
            (self.main_start + self.main_len + post).min(self.n),
        )
    }
}

/// `0` at `i = 0`, rising to just under `1` at `i = len - 1`.
fn rise(i: usize, len: usize) -> f64 {
    0.5 - 0.5 * (std::f64::consts::PI * i as f64 / len as f64).cos()
}

/// Fade the identification drive in and out so it starts and ends at 0 V.
pub(crate) fn fade_ends(x: &mut [f64], fs_hz: f64) {
    let n = x.len();
    let len = ((SYSID_FADE_S * fs_hz).round() as usize).min(n / 4);
    if len == 0 {
        return;
    }
    for i in 0..len {
        let w = rise(i, len);
        x[i] *= w;
        x[n - 1 - i] *= w;
    }
}

/// The largest absolute value of `x`.
pub(crate) fn peak(x: &[f64]) -> f64 {
    x.iter().fold(0.0f64, |m, v| m.max(v.abs()))
}

/// The root mean square of `x`.
pub(crate) fn rms(x: &[f64]) -> f64 {
    if x.is_empty() {
        0.0
    } else {
        (x.iter().map(|v| v * v).sum::<f64>() / x.len() as f64).sqrt()
    }
}

/// The identified plant on the pulse grid, world convention.
#[derive(Debug, Clone)]
pub(crate) struct GridPlant {
    /// `H[k]`, EU per volt.
    pub h: Vec<Cplx>,
    /// The regularized inverse, `conj(H) / (|H|^2 + eps)`.
    pub inverse: Vec<Cplx>,
    pub coherence: Vec<f64>,
    pub trusted: Vec<bool>,
    pub eps: f64,
    /// The fraction of the reference's energy the trusted bins cover.
    pub coverage: f64,
    /// The coherence floor a line must reach for [`GridPlant::predict`] to
    /// run a drive through it.
    pub vouch_floor: f64,
}

impl GridPlant {
    /// The plant for `sysid` (its FRF already scaled by any identification
    /// error the run asks for) on `grid`, under `control`'s trust settings.
    pub fn new(
        sysid: &SysIdResult,
        control: &ClassicalControl,
        grid: &PulseGrid,
    ) -> Result<Self, String> {
        let rg = grid.record_grid();
        let inv = GridInverse::from_sysid(
            sysid,
            &control.inverse,
            &rg,
            control.band_lo_hz,
            control.band_hi_hz,
        )
        .map_err(|e| e.to_string())?;
        // Time waveform replication's mask, on its own transform's reference
        // spectrum: the mask reads magnitudes, the same in either convention.
        let r_twr = hertzforge_twr::grid::rfft_half(&grid.reference, grid.n);
        let law = LawConfig {
            ref_floor_db: control.ref_floor_db,
            f_lo_hz: control.band_lo_hz,
            f_hi_hz: control.band_hi_hz,
            ..LawConfig::default()
        };
        let mut trusted = build_mask(&r_twr, &rg, &inv, &law);
        apply_coherence_gate(&mut trusted, &inv, control.inverse.coherence_floor);
        let coverage = mask_energy_coverage(&r_twr, &trusted);
        // H on the grid's bins, interpolated on (re, im) as the inverse is.
        let df = sysid.df();
        let last = sysid.h.len() - 1;
        let h = (0..rg.n_bins())
            .map(|k| {
                let pos = rg.freq(k) / df;
                let i0 = (pos.floor() as usize).min(last);
                let i1 = (i0 + 1).min(last);
                let fr = (pos - i0 as f64).clamp(0.0, 1.0);
                let (a, b) = (sysid.h[i0], sysid.h[i1]);
                (a.0 * (1.0 - fr) + b.0 * fr, a.1 * (1.0 - fr) + b.1 * fr)
            })
            .collect();
        Ok(GridPlant {
            h,
            inverse: inv.g.iter().map(|&(re, im)| (re, -im)).collect(),
            coherence: inv.coherence,
            trusted,
            eps: inv.eps,
            coverage,
            vouch_floor: control.inverse.coherence_floor,
        })
    }

    /// The response the plant predicts to `drive` (one grid record), EU,
    /// through the lines the identification vouched for (coherence at or over
    /// the inverse's floor); elsewhere the identified gain is noise over a
    /// drive that did not reach the line, and none is predicted there.
    pub fn predict(&self, drive: &[f64]) -> Result<Vec<f64>, String> {
        let d = rfft_half(drive)?;
        let y: Vec<Cplx> = d
            .iter()
            .zip(&self.h)
            .zip(&self.coherence)
            .map(|((&a, &b), &c)| {
                if c >= self.vouch_floor {
                    mul(a, b)
                } else {
                    (0.0, 0.0)
                }
            })
            .collect();
        irfft_half(&y, drive.len())
    }
}

/// One law call's record, as `law_pulses` stores it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClassicalCallPayload {
    /// The response the law saw, referred to full level (empty at the seed).
    pub response: Vec<f32>,
    /// The drive the law saw as played, referred to full level (empty at the
    /// seed).
    pub drive_in: Vec<f32>,
    /// The drive the law returned (empty when the call gave none).
    pub drive_out: Vec<f32>,
    /// The values the law reported.
    pub values: Vec<LawValue>,
    /// The core's judgement of the last pulse, when there was one.
    pub verdict: Option<crate::law::Verdict>,
    /// The core scaled the last pulse down.
    pub limited: bool,
    /// Drive bins over the per-pulse cap on this output.
    pub capped_bins: u64,
    /// The drive's peak was over the per-pulse cap on this output.
    pub peak_capped: bool,
}

/// One classical law call's record.
pub type ClassicalCallRecord = LawCallRecord<ClassicalCallPayload>;

/// The law's counts over a run.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub(crate) struct LawStats {
    pub calls: u64,
    pub misses: u64,
    pub refused: u64,
    pub capped_bins: u64,
    pub capped_peaks: u64,
    pub worst_call_s: f64,
}

/// What the core found on one law output.
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct OutputCheck {
    pub capped_bins: u64,
    pub peak_capped: bool,
}

/// The law, its drive in force and its bookkeeping for one run.
pub(crate) struct LawRun {
    pub law: Box<dyn ClassicalLaw + Send>,
    pub descriptor: LawDescriptor,
    /// The full-level drive in force: the last usable output, tapered.
    pub drive: Vec<f64>,
    /// `|D[k]|` of the drive in force.
    pub drive_mags: Vec<f64>,
    /// The plant's predicted full-level response to the drive in force.
    pub predicted: Vec<f64>,
    pub misses: MissCounter,
    pub stats: LawStats,
    pub records: LawRecordRing<ClassicalCallRecord>,
    pub last_values: Vec<LawValue>,
    /// The call behind the drive the next ladder pulse plays.
    pub pending: Option<crate::service::report::PulseLawCall>,
    pub budget_s: f64,
    pub bin_cap_db: f64,
    pub peak_cap_db: f64,
}

/// The closed loop's state for one run.
pub(crate) struct ClosedLoop {
    pub grid: PulseGrid,
    pub plant: Option<GridPlant>,
    /// The identification as measured (its FRF unscaled), for the review view.
    pub sysid: Option<SysIdResult>,
    /// What every input gave during it.
    pub inputs: Vec<super::review::InputAnswer>,
    pub summary: Option<IdentificationSummary>,
    pub run: Option<LawRun>,
    /// The divergence tracker: the level it counts at, the last error there,
    /// the rises in a row.
    pub div_level_db: f64,
    pub div_last_err: Option<f64>,
    pub div_rises: u32,
    /// `law.json` has been written into the run folder.
    pub descriptor_written: bool,
}

impl ClosedLoop {
    pub fn new(grid: PulseGrid) -> Self {
        ClosedLoop {
            grid,
            plant: None,
            sysid: None,
            inputs: Vec::new(),
            summary: None,
            run: None,
            div_level_db: f64::NAN,
            div_last_err: None,
            div_rises: 0,
            descriptor_written: false,
        }
    }

    /// The setup a law is built for, borrowing the grid and the plant.
    pub fn setup<'a>(
        &'a self,
        plant: &'a GridPlant,
        drive_ceiling_v: f64,
        call_budget_s: f64,
        band: (f64, f64),
    ) -> ClassicalLawSetup<'a> {
        ClassicalLawSetup {
            fs_hz: self.grid.fs_hz,
            record_len: self.grid.n,
            band_lo_hz: band.0,
            band_hi_hz: band.1,
            reference: &self.grid.target,
            main_start: self.grid.main_start,
            main_len: self.grid.main_len,
            plant: ClassicalPlant {
                frf: &plant.h,
                coherence: &plant.coherence,
                inverse: &plant.inverse,
                trusted: &plant.trusted,
                epsilon: plant.eps,
            },
            drive_ceiling_v,
            call_budget_s,
        }
    }

    /// Count a pulse's error toward divergence: true when `pulses` errors in a
    /// row at one level have each risen by more than `rise_db` over the last.
    pub fn diverging(&mut self, level_db: f64, error_pct: f64, rise_db: f64, pulses: u32) -> u32 {
        if self.div_level_db.is_nan() || (level_db - self.div_level_db).abs() > 1e-9 {
            self.div_level_db = level_db;
            self.div_last_err = None;
            self.div_rises = 0;
        }
        if let Some(last) = self.div_last_err {
            if last > 0.0 && error_pct > 0.0 && 20.0 * (error_pct / last).log10() > rise_db {
                self.div_rises += 1;
            } else {
                self.div_rises = 0;
            }
        }
        self.div_last_err = Some(error_pct);
        if self.div_rises >= pulses {
            self.div_rises
        } else {
            0
        }
    }
}

/// Build the law with `factory`, contained: a panic is a crash, not the
/// service's.
pub(crate) fn build_law(
    factory: &dyn ClassicalLawFactory,
    setup: &ClassicalLawSetup<'_>,
) -> Result<Box<dyn ClassicalLaw + Send>, LawFault> {
    match catch_unwind(AssertUnwindSafe(|| factory.build(setup))) {
        Ok(r) => r,
        Err(p) => Err(LawFault::Crashed(panic_text(p))),
    }
}

/// Call the law once, timed on `clock` and contained. A call that returns an
/// output after its budget is over budget; a call that fails keeps its own
/// reason.
pub(crate) fn guarded_call(
    law: &mut (dyn ClassicalLaw + Send),
    which: LawCall,
    inputs: &PulseInputs<'_>,
    clock: &dyn LawClock,
    budget_s: f64,
) -> (Result<PulseOutputs, LawFault>, f64) {
    let t0 = clock.now_s();
    let r = catch_unwind(AssertUnwindSafe(|| match which {
        LawCall::Seed => law.seed(inputs),
        LawCall::Iterate => law.iterate(inputs),
    }));
    let took_s = (clock.now_s() - t0).max(0.0);
    let r = match r {
        Ok(Ok(_)) if took_s > budget_s => Err(LawFault::OverBudget { took_s, budget_s }),
        Ok(r) => r,
        Err(p) => Err(LawFault::Crashed(panic_text(p))),
    };
    (r, took_s)
}

fn panic_text(p: Box<dyn std::any::Any + Send>) -> String {
    if let Some(s) = p.downcast_ref::<&str>() {
        (*s).to_string()
    } else if let Some(s) = p.downcast_ref::<String>() {
        s.clone()
    } else {
        "a panic with no message".into()
    }
}

/// Check a law's output: its length, that every number is finite, how many
/// values it reports, and (against the drive in force) the per-pulse rise caps
/// on its peak and on every bin. `candidate` is the output already tapered.
pub(crate) fn check_output(
    out: &PulseOutputs,
    candidate: &[f64],
    n: usize,
    last: Option<(&[f64], &[f64])>,
    peak_cap_db: f64,
    bin_cap_db: f64,
) -> Result<(OutputCheck, Vec<f64>), (LawFault, OutputCheck)> {
    let none = OutputCheck::default();
    if out.drive.len() != n {
        return Err((LawFault::BadOutput(OutputRule::WrongLength), none));
    }
    if out.drive.iter().any(|v| !v.is_finite()) || out.values.iter().any(|v| !v.value.is_finite()) {
        return Err((LawFault::BadOutput(OutputRule::NonFinite), none));
    }
    if out.values.len() > MAX_LAW_VALUES {
        return Err((LawFault::BadOutput(OutputRule::TooManyValues), none));
    }
    let spec =
        rfft_half(candidate).map_err(|_| (LawFault::BadOutput(OutputRule::WrongLength), none))?;
    let mags: Vec<f64> = spec.iter().map(|&c| abs(c)).collect();
    let Some((last_drive, last_mags)) = last else {
        return Ok((none, mags));
    };
    let mut check = OutputCheck::default();
    let peak_grow = 10f64.powf(peak_cap_db / 20.0);
    let last_peak = peak(last_drive);
    if peak(candidate) > last_peak.max(f64::MIN_POSITIVE) * peak_grow {
        check.peak_capped = true;
    }
    let bin_grow = 10f64.powf(bin_cap_db / 20.0);
    let floor = BIN_RISE_FLOOR_FRACTION * last_mags.iter().fold(0.0f64, |m, &v| m.max(v));
    for (new, old) in mags.iter().zip(last_mags) {
        if *new > old.max(floor) * bin_grow {
            check.capped_bins += 1;
        }
    }
    if check.peak_capped {
        return Err((LawFault::BadOutput(OutputRule::PeakRise), check));
    }
    if check.capped_bins > 0 {
        return Err((LawFault::BadOutput(OutputRule::BinRise), check));
    }
    Ok((check, mags))
}

/// What identification found, as the status shows it.
pub(crate) fn summarize(
    drive: &[f64],
    sysid: &SysIdResult,
    plant: &GridPlant,
    control: &ClassicalControl,
) -> IdentificationSummary {
    IdentificationSummary {
        drive_vrms: rms(drive),
        drive_vpk: peak(drive),
        coherence_mean: sysid.in_band_mean_coherence,
        min_mean_coherence: control.sysid.min_mean_coherence,
        trusted_bins: plant.trusted.iter().filter(|&&t| t).count(),
        band_energy: plant.coverage,
        passed: sysid.in_band_mean_coherence >= control.sysid.min_mean_coherence
            && plant.coverage >= control.min_band_energy,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::spec::ClassicalShape;
    use hertzforge_dsp::shock::{CompensationConfig, CompensationShape};

    fn spec() -> ClassicalPulseSpec {
        let mut s = ClassicalPulseSpec::new(ClassicalShape::HalfSine, 20.0, 11.0);
        s.compensation = CompensationConfig {
            shape: CompensationShape::Rectangular,
            pre_frac: 4.0,
            post_frac: 4.0,
            symmetric: true,
        };
        s
    }

    /// The margin never makes a grid finer than the identification resolves:
    /// on a 51.2 kHz station identified in 2048-sample blocks (25 Hz lines) a
    /// 6 ms haversine's record stays at 4096 samples, its first line 12.5 Hz,
    /// the nearest identification line to it 25 Hz, not DC. Identified in
    /// 16384-sample blocks the band's margin stands.
    #[test]
    fn the_margin_holds_the_grid_to_what_the_identification_resolves() {
        let mut s = spec();
        s.shape = ClassicalShape::Haversine;
        s.duration_ms = 6.0;
        let band = (
            crate::law::DEFAULT_BAND_LO_HZ,
            crate::law::DEFAULT_BAND_HI_HZ,
        );
        let fs = 51_200.0;
        let coarse = PulseGrid::new(&s, fs, Polarity::Positive, band, 2048);
        assert!(coarse.n <= 2 * 2048, "{} samples", coarse.n);
        assert!(coarse.lead >= crate::service::firer::quiet_lead_frames(0.006, fs));
        assert!(fs / coarse.n as f64 >= 0.5 * fs / 2048.0);
        let fine = PulseGrid::new(&s, fs, Polarity::Positive, band, 16_384);
        assert_eq!(fine.lead, 5120, "half a period of 5 Hz");
        let uncapped = PulseGrid::new(&s, fs, Polarity::Positive, band, 0);
        assert_eq!(uncapped.lead, fine.lead);
    }

    #[test]
    fn the_grid_holds_the_pulse_in_its_quiet_margins_on_a_power_of_two() {
        let g = PulseGrid::new(
            &spec(),
            51_200.0,
            Polarity::Positive,
            (
                crate::law::DEFAULT_BAND_LO_HZ,
                crate::law::DEFAULT_BAND_HI_HZ,
            ),
            0,
        );
        assert!(g.n.is_power_of_two());
        // An 11 ms half-sine with 4x shoulders is 99 ms; the default band's low
        // edge (5 Hz) asks for 100 ms of margin either side.
        assert_eq!(g.lead, 5120);
        assert_eq!(g.n, 16_384, "an 11 ms half-sine at 51.2 kHz");
        assert!(g.reference[..g.lead].iter().all(|&v| v == 0.0));
        assert!(g.reference[g.lead + g.composite_len..]
            .iter()
            .all(|&v| v == 0.0));
        let main_peak = g.reference[g.main_start..g.main_start + g.main_len]
            .iter()
            .fold(0.0f64, |m, &v| m.max(v));
        assert!((main_peak - 20.0).abs() < 0.01);
        let neg = PulseGrid::new(
            &spec(),
            51_200.0,
            Polarity::Negative,
            (
                crate::law::DEFAULT_BAND_LO_HZ,
                crate::law::DEFAULT_BAND_HI_HZ,
            ),
            0,
        );
        assert!(neg
            .reference
            .iter()
            .zip(&g.reference)
            .all(|(a, b)| *a == -*b));
    }

    /// The drive a closed loop asks for on a shaker above its suspension: the
    /// target through the Tikhonov inverse of `K s^2 / (s^2 + w0 s / Q + w0^2)`,
    /// on the band's lines, before the core's taper.
    fn suspended_shaker_drive(g: &PulseGrid, band_hz: (f64, f64)) -> Vec<f64> {
        let (k, f0, q) = (130.0, 60.0, 0.7);
        let half = rfft_half(&g.target).unwrap();
        let h: Vec<(f64, f64)> = (0..half.len())
            .map(|i| {
                let w = 2.0 * std::f64::consts::PI * g.freq(i);
                let w0 = 2.0 * std::f64::consts::PI * f0;
                // K (jw)^2 / ((jw)^2 + jw w0 / Q + w0^2)
                let (nr, ni) = (-k * w * w, 0.0);
                let (dr, di) = (w0 * w0 - w * w, w * w0 / q);
                let d2 = dr * dr + di * di;
                ((nr * dr + ni * di) / d2, (ni * dr - nr * di) / d2)
            })
            .collect();
        let hmax2 = h
            .iter()
            .enumerate()
            .filter(|(i, _)| g.freq(*i) >= band_hz.0 && g.freq(*i) <= band_hz.1)
            .map(|(_, &(r, i))| r * r + i * i)
            .fold(0.0f64, f64::max);
        let eps = 0.05 * 0.05 * hmax2;
        let d: Vec<(f64, f64)> = half
            .iter()
            .zip(&h)
            .enumerate()
            .map(|(i, (&(rr, ri), &(hr, hi)))| {
                let f = g.freq(i);
                if f < band_hz.0 || f > band_hz.1 {
                    return (0.0, 0.0);
                }
                let m = hr * hr + hi * hi + eps;
                let (gr, gi) = (hr / m, -hi / m);
                (rr * gr - ri * gi, rr * gi + ri * gr)
            })
            .collect();
        irfft_half(&d, g.n).unwrap()
    }

    /// The quiet margins leave the drive's slow content room to fall before
    /// the taper. Below its suspension a shaker needs a large drive for
    /// little acceleration, so the drive for a compensated pulse carries slow
    /// content at the band's low edge through the margins. The taper takes
    /// what is left there to zero; on 5.5 ms margins that was a third of the
    /// drive's peak cut in under 3 ms, which rang the shaker 2.6 g ahead of a
    /// 5 g sawtooth on the bench.
    #[test]
    fn the_taper_cuts_little_of_the_drive_a_suspended_shaker_needs() {
        let mut s = ClassicalPulseSpec::new(ClassicalShape::TerminalPeakSawtooth, 20.0, 11.0);
        s.compensation = CompensationConfig {
            shape: CompensationShape::HalfSine,
            pre_frac: 2.0,
            post_frac: 2.0,
            symmetric: true,
        };
        let band = (10.0, 5000.0);
        let g = PulseGrid::new(&s, 51_200.0, Polarity::Positive, band, 0);
        let d = suspended_shaker_drive(&g, band);
        let peak = d.iter().fold(0.0f64, |m, v| m.max(v.abs()));
        let head = g.lead / 2;
        let tail = g.n.saturating_sub(g.lead + g.composite_len) / 2;
        let cut = d[..head]
            .iter()
            .chain(&d[g.n - tail..])
            .fold(0.0f64, |m, v| m.max(v.abs()));
        assert!(
            cut < 0.15 * peak,
            "the taper cuts {:.0} % of the drive's peak ({} frames of margin)",
            100.0 * cut / peak,
            g.lead
        );
    }

    /// The law is asked for what a played drive can reach: no line outside the
    /// band, and nothing in the stretch the core tapers away.
    #[test]
    fn the_target_is_the_reference_in_band_and_at_rest_where_the_core_tapers() {
        let band = (20.0, 2000.0);
        let g = PulseGrid::new(&spec(), 5120.0, Polarity::Positive, band, 0);
        let below = |x: &[f64]| {
            rfft_half(x)
                .unwrap()
                .iter()
                .enumerate()
                .filter(|(i, _)| g.freq(*i) < 0.5 * band.0)
                .map(|(_, &(r, i))| (r * r + i * i).sqrt())
                .fold(0.0f64, f64::max)
        };
        let (target, reference) = (below(&g.target), below(&g.reference));
        // The taper spreads every line into its neighbours, so a little comes
        // back below the band; the reference's own content there is gone.
        assert!(
            target < 0.25 * reference,
            "under half the band's low edge the target holds {target}, the reference {reference}"
        );
        let inside = g.target.iter().fold(0.0f64, |m, v| m.max(v.abs()));
        assert_eq!(g.target[0], 0.0);
        assert!(
            g.target[g.n - 1].abs() < 1e-3 * inside,
            "{}",
            g.target[g.n - 1]
        );
    }

    #[test]
    fn the_taper_brings_both_ends_to_zero_and_leaves_the_pulse_alone() {
        let g = PulseGrid::new(
            &spec(),
            5120.0,
            Polarity::Positive,
            (
                crate::law::DEFAULT_BAND_LO_HZ,
                crate::law::DEFAULT_BAND_HI_HZ,
            ),
            0,
        );
        let mut d = vec![1.0; g.n];
        g.taper(&mut d);
        assert_eq!(d[0], 0.0);
        assert!(d[g.n - 1].abs() < 1e-3, "{}", d[g.n - 1]);
        assert!(d[g.lead / 2..g.lead + g.composite_len]
            .iter()
            .all(|&v| v == 1.0));
        assert!(d.windows(2).take(g.lead / 2).all(|w| w[1] >= w[0]));
    }

    #[test]
    fn divergence_counts_rises_in_a_row_at_one_level() {
        let mut c = ClosedLoop::new(PulseGrid::new(
            &spec(),
            5120.0,
            Polarity::Positive,
            (
                crate::law::DEFAULT_BAND_LO_HZ,
                crate::law::DEFAULT_BAND_HI_HZ,
            ),
            0,
        ));
        assert_eq!(c.diverging(-12.0, 10.0, 1.0, 3), 0);
        assert_eq!(c.diverging(-12.0, 12.0, 1.0, 3), 0);
        assert_eq!(c.diverging(-12.0, 14.0, 1.0, 3), 0);
        assert_eq!(c.diverging(-12.0, 16.0, 1.0, 3), 3);
        // A fall starts the count again, and so does a new level.
        assert_eq!(c.diverging(-12.0, 10.0, 1.0, 3), 0);
        assert_eq!(c.diverging(-12.0, 12.0, 1.0, 3), 0);
        assert_eq!(c.diverging(-9.0, 15.0, 1.0, 3), 0);
        assert_eq!(c.div_rises, 0);
    }
}

#[cfg(test)]
mod unexcited_bins {
    use super::*;
    use crate::spec::ClassicalShape;
    use hertzforge_dsp::shock::{pulse_kinematics, CompensationConfig, CompensationShape};
    use hertzforge_twr::sysid::SysIdResult;

    /// The response predicted for a drive (the first-drive bound, the
    /// pre-pulse kinematic check, the run's prediction) runs only through the
    /// lines the identification vouched for. On a shaker bench (2026-12-02)
    /// the identification covered 10 Hz to 2 kHz of a 5 kHz correction band;
    /// above 2 kHz its gain was noise over nothing, up to 68,000 g/V, and the
    /// small content the grid's taper puts there predicted 96 in/s for a pulse
    /// of about 11 in/s and stopped the run before its first pulse.
    #[test]
    fn the_prediction_does_not_run_through_lines_the_identification_did_not_excite() {
        let fs = 51_200.0;
        let mut spec = ClassicalPulseSpec::new(ClassicalShape::TerminalPeakSawtooth, 5.0, 11.0);
        spec.compensation = CompensationConfig {
            shape: CompensationShape::HalfSine,
            pre_frac: 2.0,
            post_frac: 2.0,
            symmetric: true,
        };
        let grid = PulseGrid::new(
            &spec,
            fs,
            Polarity::Positive,
            (
                crate::law::DEFAULT_BAND_LO_HZ,
                crate::law::DEFAULT_BAND_HI_HZ,
            ),
            0,
        );
        // A 1 g/V plant identified to 2 kHz; above it, noise over nothing.
        let nfft = 16_384;
        let df = fs / nfft as f64;
        let (mut h, mut coherence) = (Vec::new(), Vec::new());
        for k in 0..=nfft / 2 {
            if k as f64 * df <= 2000.0 {
                h.push((1.0, 0.0));
                coherence.push(0.99);
            } else {
                h.push((50_000.0, 0.0));
                coherence.push(0.001);
            }
        }
        let sysid = SysIdResult {
            h,
            coherence,
            nfft,
            fs_hz: fs,
            in_band_mean_coherence: 0.99,
        };
        let mut control = ClassicalControl::new(fs, 1.0, 1.5);
        control.band_lo_hz = 10.0;
        control.band_hi_hz = 5000.0;
        let plant = GridPlant::new(&sysid, &control, &grid).unwrap();
        // On a 1 g/V plant the drive is the reference, tapered as the core
        // tapers every drive.
        let mut drive = grid.reference.clone();
        grid.taper(&mut drive);
        let own = pulse_kinematics(&grid.reference, fs);
        let predicted = pulse_kinematics(&plant.predict(&drive).unwrap(), fs);
        assert!(
            (predicted.peak_velocity_ips / own.peak_velocity_ips - 1.0).abs() < 0.05,
            "predicted {:.2} in/s for a pulse of {:.2}",
            predicted.peak_velocity_ips,
            own.peak_velocity_ips
        );
        // The prediction stops where the identification stopped, 2 kHz: the
        // sawtooth's sharp fall rings a little there (Gibbs), so the peak is
        // within 15 %, not 5.
        assert!(
            (predicted.peak_accel_g / own.peak_accel_g - 1.0).abs() < 0.15,
            "predicted {:.2} g for a pulse of {:.2}",
            predicted.peak_accel_g,
            own.peak_accel_g
        );
    }
}
