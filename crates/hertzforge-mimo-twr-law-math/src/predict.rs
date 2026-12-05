//! The prediction before the first play, from the model alone.
//!
//! - **The first drive:** `matrix`'s seed with the parameters given.
//! - **The reachable reference:** on each record line of the band where
//!   the law drives (some control is trusted there), the model's response
//!   at each control to the drive `H+ R` the trusted controls ask for, with
//!   `H+` the weighted Moore-Penrose inverse (every singular value above the
//!   numerical-rank floor, no regularization, the untrusted controls'
//!   weights zero). A control untrusted on such a line takes the model's
//!   response there too, its magnitude held to at most its reference's own
//!   magnitude on that line, so it cannot be unbounded. Zero where no
//!   control is trusted (the mask commands no drive there) and outside the
//!   band (no law changes the drive there). With the same weights and mask
//!   as `matrix`, this is where `matrix` settles on a structure equal to its
//!   model (`mimo_twr_tall_settled_error_equals_unreachable_part`), save
//!   where the hold on an untrusted control's magnitude bites.
//! - **Untrusted lines:** on a line of the band where a control is
//!   untrusted, nothing is claimed about the model's response there. The
//!   untrusted share counts the reference's own content on those lines, the
//!   rms about the mean of the reference there as a percentage of the
//!   reference's, whatever the reachable reference is there: it is what the
//!   identification could not see.
//! - **The unreachable part per control,** each as a percentage of the rms
//!   about the mean of that control's reference: on trusted lines, the rms
//!   about the mean of `R - H H+ R` over every line but its untrusted ones
//!   (reference content outside the band counts as unreachable); and the
//!   total, the rms about the mean of `R` less the reachable reference over
//!   every line. The total's square is the trusted part's square and the
//!   square of the reference less the reachable reference on the untrusted
//!   lines; that last equals the untrusted share where no control is trusted
//!   and is at most twice it anywhere.
//! - **Dropped lines:** a record line of the band whose weighted matrix
//!   gives no inverse (not finite, zero, or no decomposition after all three
//!   tries; the law leaves its drive uncorrected there) is taken as untrusted
//!   for every control: no reach is claimed there, and its reference content
//!   counts in the untrusted share, so the hold sees it. They are counted.
//! - **The first drive's peak** (absolute) **and rms** (about the mean) per
//!   drive, at full level.
//! - **The condition number by line:** the unweighted model's largest over
//!   smallest singular value on every grid line (infinite where the smallest
//!   is zero, or where the line gives no decomposition).

use crate::inverse::{mat_vec, try_line_inverse, try_singular_values, Regularization};
use crate::law::{record_len, Context, Prepared, RecordLaw};
use crate::matrix::{MatrixLaw, MatrixParams};
use crate::model::Model;
use crate::refusal::Refusal;
use crate::spectrum::{channels_irfft, channels_rfft, peak, rms_about_mean};
use crate::C64;

const ZERO: C64 = C64::new(0.0, 0.0);

/// What the model says before the first play.
#[derive(Clone, Debug, PartialEq)]
pub struct Prediction {
    /// The first drive at full level, flat, `drives x record_len`.
    pub first_drive: Vec<f64>,
    /// The reachable reference, flat, `controls x record_len`.
    pub reachable: Vec<f64>,
    /// Per control, the part unreachable on its trusted lines (and outside
    /// the band) as a percentage of its reference's rms about the mean (0
    /// for a control whose reference is flat).
    pub unreachable_pct: Vec<f64>,
    /// Per control, the untrusted share: the part of its reference on lines
    /// of the band where it is untrusted, as a percentage of its reference's
    /// rms about the mean (0 for a control whose reference is flat).
    pub not_judged_pct: Vec<f64>,
    /// Per control, the whole of its reference the reachable reference
    /// leaves out, as a percentage of its rms about the mean: the rms about
    /// the mean of the reference less the reachable reference over every
    /// line (0 for a flat reference).
    pub unreachable_total_pct: Vec<f64>,
    /// The reference less the reachable reference on each control's
    /// untrusted lines of the band, flat, `controls x record_len`: the part
    /// of `reference - reachable` that is not judged for reach (the
    /// reference itself where no control is trusted).
    pub untrusted: Vec<f64>,
    /// Per drive, the first drive's absolute peak at full level.
    pub drive_peak: Vec<f64>,
    /// Per drive, the first drive's rms about the mean at full level.
    pub drive_rms: Vec<f64>,
    /// Per grid line, the model's condition number.
    pub condition: Vec<f64>,
    /// The record lines of the band where some control is trusted but the
    /// line's matrix gives no inverse: taken as untrusted for every control.
    pub dropped_lines: usize,
}

/// The prediction for a reference (`controls x record_len`, full level).
pub fn predict(
    model: &Model,
    ctx: &Context,
    params: MatrixParams,
    reference: &[f64],
) -> Result<Prediction, Refusal> {
    let law = MatrixLaw::new(model, ctx, params)?;
    let p = Prepared::new(model, ctx)?;
    let (n, m) = (p.n(), p.m());
    let nr = record_len("reference", reference, n)?;
    let first_drive = law.seed(reference)?.drive;
    let lines = nr / 2 + 1;
    let r = channels_rfft(reference, n, nr)?;
    let mut reach = vec![ZERO; n * lines];
    let mut unjudged = vec![ZERO; n * lines];
    let mut h = vec![ZERO; n * m];
    let mut w = vec![0.0; n];
    let mut rv = vec![ZERO; n];
    let mut dv = vec![ZERO; m];
    let mut yv = vec![ZERO; n];
    let exact = Regularization::Truncate {
        condition_limit: f64::INFINITY,
    };
    // Per control, the energy of the reference on its untrusted lines of
    // the band, the mean's line left out (Parseval's sum, as `nr` times the
    // record's sum of squares).
    let mut share = vec![0.0f64; n];
    let mut dropped_lines = 0usize;
    for k in 0..lines {
        let f = k as f64 * p.fs_hz / nr as f64;
        if !p.in_band(f) {
            continue;
        }
        let mut any = p.line_weights(f, &mut w);
        if any {
            p.grid.response_at(f, &mut h);
            for c in 0..n {
                rv[c] = r[c * lines + k];
            }
            match try_line_inverse(&h, n, m, &w, exact, 0.0)? {
                Ok(inv) => {
                    mat_vec(&inv.z, m, n, &rv, &mut dv);
                    mat_vec(&h, n, m, &dv, &mut yv);
                }
                Err(_) => {
                    // No inverse: untrusted for every control.
                    dropped_lines += 1;
                    any = false;
                }
            }
        }
        let twice = if k == 0 || 2 * k == nr { 1.0 } else { 2.0 };
        for c in 0..n {
            let i = c * lines + k;
            if any && w[c] > 0.0 {
                reach[i] = yv[c];
                continue;
            }
            if k > 0 {
                share[c] += twice * r[i].norm_sqr();
            }
            if any {
                // The model's response to the trusted controls' drive, its
                // magnitude held to the reference's own on this line.
                let (cap, a) = (r[i].norm(), yv[c].norm());
                let y = if a > cap { yv[c] * (cap / a) } else { yv[c] };
                reach[i] = y;
                unjudged[i] = r[i] - y;
            } else {
                unjudged[i] = r[i];
            }
        }
    }
    drop(r);
    let unjudged = channels_irfft(&unjudged, n, nr)?;
    let reachable = channels_irfft(&reach, n, nr)?;
    drop(reach);
    // Per control, the rms about the mean of the reference less the
    // reachable reference, less `skip` too where given, against the
    // reference's.
    let left_out = |skip: Option<&[f64]>| -> Vec<f64> {
        (0..n)
            .map(|c| {
                let rc = &reference[c * nr..(c + 1) * nr];
                let base = rms_about_mean(rc);
                if base <= 0.0 {
                    return 0.0;
                }
                let yc = &reachable[c * nr..(c + 1) * nr];
                let diff: Vec<f64> = match skip {
                    Some(u) => rc
                        .iter()
                        .zip(yc)
                        .zip(&u[c * nr..(c + 1) * nr])
                        .map(|((a, b), x)| a - b - x)
                        .collect(),
                    None => rc.iter().zip(yc).map(|(a, b)| a - b).collect(),
                };
                100.0 * rms_about_mean(&diff) / base
            })
            .collect()
    };
    let unreachable_pct = left_out(Some(&unjudged));
    let unreachable_total_pct = left_out(None);
    let not_judged_pct = (0..n)
        .map(|c| {
            let base = rms_about_mean(&reference[c * nr..(c + 1) * nr]);
            if base <= 0.0 {
                return 0.0;
            }
            100.0 * (share[c] / (nr as f64 * nr as f64)).sqrt() / base
        })
        .collect();
    let drive_peak = (0..m)
        .map(|j| peak(&first_drive[j * nr..(j + 1) * nr]))
        .collect();
    let drive_rms = (0..m)
        .map(|j| rms_about_mean(&first_drive[j * nr..(j + 1) * nr]))
        .collect();
    let ones = vec![1.0; n];
    let mut condition = Vec::with_capacity(p.grid.lines());
    for k in 0..p.grid.lines() {
        p.grid.response_on_grid(k, &mut h);
        let s = try_singular_values(&h, n, m, &ones)?.unwrap_or_default();
        let smax = s.first().copied().unwrap_or(0.0);
        let smin = s.last().copied().unwrap_or(0.0);
        condition.push(if smin > 0.0 {
            smax / smin
        } else {
            f64::INFINITY
        });
    }
    Ok(Prediction {
        first_drive,
        reachable,
        unreachable_pct,
        not_judged_pct,
        unreachable_total_pct,
        untrusted: unjudged,
        drive_peak,
        drive_rms,
        condition,
        dropped_lines,
    })
}
