//! What the control band leaves of a pulse, worked out before anything plays.
//!
//! The controller corrects only the lines the identification vouches for, from the
//! band's low edge up, on lines one identification block apart. A long pulse carries
//! part of its velocity change below that, and a run then ends with its pulses failing
//! however well the loop corrects the lines it has.

use super::closed::{GridPlant, PulseGrid};
use crate::law::ClassicalControl;
use crate::spec::ClassicalPulseSpec;
use crate::tolerance::{check_tolerance, ToleranceReport, ToleranceStandard};
use hertzforge_shock_law_math::spectrum::{irfft_half, rfft_half};
use hertzforge_twr::SysIdResult;

/// The standard's checks on the best pulse `control`'s band and blocks allow: an article
/// that answers 1 to 1, identified perfectly over the identification's band. `None` when
/// the settings give no record to judge.
pub fn best_in_band(
    spec: &ClassicalPulseSpec,
    fs_hz: f64,
    control: &ClassicalControl,
    standard: ToleranceStandard,
) -> Option<ToleranceReport> {
    let id = &control.sysid;
    let grid = PulseGrid::new(
        spec,
        fs_hz,
        control.polarity,
        (control.band_lo_hz, control.band_hi_hz),
        id.nfft,
    );
    let df = fs_hz / id.nfft as f64;
    let lines = id.nfft / 2 + 1;
    let sysid = SysIdResult {
        h: vec![(1.0, 0.0); lines],
        coherence: (0..lines)
            .map(|k| k as f64 * df)
            .map(|f| f64::from(u8::from(f >= id.f_lo_hz && f <= id.f_hi_hz)))
            .collect(),
        nfft: id.nfft,
        fs_hz,
        in_band_mean_coherence: 1.0,
    };
    let plant = GridPlant::new(&sysid, control, &grid).ok()?;
    let half = rfft_half(&grid.reference).ok()?;
    let kept: Vec<_> = half
        .iter()
        .zip(&plant.trusted)
        .map(|(&v, &t)| if t { v } else { (0.0, 0.0) })
        .collect();
    let mut best = irfft_half(&kept, grid.n).ok()?;
    grid.taper(&mut best);
    let sign = grid.sign;
    best.iter_mut().for_each(|v| *v *= sign);
    let p = standard.params();
    let (a, b) = grid.judged_window(p.window_pre_frac, p.window_post_frac);
    Some(check_tolerance(&best[a..b], spec, fs_hz, standard))
}
