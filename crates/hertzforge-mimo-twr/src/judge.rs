//! The verdict and the readings of a play (D11, D12): each control's rms,
//! peak and spectral error against its target about the means, over the
//! replicated section; the energy-weighted global error; the worst
//! short-time rms; the correlation of each channel with its reference; the
//! drives' opposition ratio and the largest share one shaker carried; the
//! model's worst condition number in the band.

use crate::engine::{ChannelReadings, Readings, UnseenDrive};
use crate::ident::rms_about_mean;
use crate::limits::SHORT_TIME_RMS_WINDOW_S;
use crate::play::{ControlVerdict, PlayVerdict};
use crate::setup::Model;
use hertzforge_mimo_twr_law_math::spectrum::{channels_irfft, channels_rfft, rfft};
use hertzforge_sdm::linalg::{pinv, Regularization};
use hertzforge_sdm::{MatrixStack, C64};

/// The section of one channel: what it is judged against and what it gave,
/// at the rung (the errors are ratios, so the level does not matter).
pub struct Judged<'a> {
    pub channel: &'a str,
    pub target: &'a [f64],
    pub response: &'a [f64],
    pub gate_pct: f64,
}

fn centred(x: &[f64]) -> Vec<f64> {
    let m = x.iter().sum::<f64>() / x.len().max(1) as f64;
    x.iter().map(|v| v - m).collect()
}

fn peak(x: &[f64]) -> f64 {
    x.iter().fold(0.0f64, |m, v| m.max(v.abs()))
}

/// One third-octave band's level error.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BandError {
    pub lo_hz: f64,
    pub hi_hz: f64,
    /// dB, signed (negative: the response is under its target); NaN where the target has nothing.
    pub error_db: f64,
}

/// Each third-octave band's level error inside `band_hz`, about the means; `None` when the records
/// have no spectrum. A band with no spectral line in it is left out.
pub fn band_errors(
    target: &[f64],
    response: &[f64],
    fs_hz: f64,
    band_hz: (f64, f64),
) -> Option<Vec<BandError>> {
    let n = target.len().next_power_of_two();
    let pad = |x: &[f64]| {
        let mut v = centred(x);
        v.resize(n, 0.0);
        v
    };
    let (Ok(r), Ok(y)) = (rfft(&pad(target)), rfft(&pad(response))) else {
        return None;
    };
    let df = fs_hz / n as f64;
    let mut out = Vec::new();
    let mut lo = band_hz.0.max(df);
    while lo < band_hz.1 {
        let hi = (lo * 2f64.powf(1.0 / 3.0)).min(band_hz.1);
        let (a, b) = (
            (lo / df).ceil() as usize,
            ((hi / df).floor() as usize).min(n / 2),
        );
        if b >= a {
            let er: f64 = r[a..=b].iter().map(|v| v.norm_sqr()).sum();
            let ey: f64 = y[a..=b].iter().map(|v| v.norm_sqr()).sum();
            out.push(BandError {
                lo_hz: lo,
                hi_hz: hi,
                error_db: if er > 0.0 {
                    10.0 * (ey / er).log10()
                } else {
                    f64::NAN
                },
            });
        }
        lo = hi;
    }
    Some(out)
}

/// The worst third-octave band's level error inside `band_hz`, dB, signed
/// (negative: the response is under its target).
fn spectral_error_db(target: &[f64], response: &[f64], fs_hz: f64, band_hz: (f64, f64)) -> f64 {
    band_errors(target, response, fs_hz, band_hz).map_or(f64::NAN, |bands| {
        bands
            .iter()
            .map(|b| b.error_db)
            .fold(0.0f64, |w, e| if e.abs() > w.abs() { e } else { w })
    })
}

/// One channel's verdict against its gate.
pub fn verdict_of(j: &Judged<'_>, fs_hz: f64, band_hz: (f64, f64)) -> ControlVerdict {
    let r = centred(j.target);
    let y = centred(j.response);
    let e: Vec<f64> = y.iter().zip(&r).map(|(a, b)| a - b).collect();
    let rr = rms_about_mean(&r);
    let rms_error_pct = if rr > 0.0 {
        100.0 * rms_about_mean(&e) / rr
    } else {
        0.0
    };
    let pr = peak(&r);
    let peak_error_pct = if pr > 0.0 { 100.0 * peak(&e) / pr } else { 0.0 };
    ControlVerdict {
        passed: rms_error_pct <= j.gate_pct,
        rms_error_pct,
        peak_error_pct,
        spectral_error_db: spectral_error_db(j.target, j.response, fs_hz, band_hz),
    }
}

/// One channel's readings: its verdict, its worst short-time rms against its
/// target's (windows where the target is at least a tenth of its rms), and
/// its correlation with it.
pub fn readings_of(j: &Judged<'_>, fs_hz: f64, band_hz: (f64, f64)) -> ChannelReadings {
    let verdict = verdict_of(j, fs_hz, band_hz);
    let r = centred(j.target);
    let y = centred(j.response);
    let w = ((SHORT_TIME_RMS_WINDOW_S * fs_hz) as usize).max(1);
    let whole = rms_about_mean(&r);
    let mut worst = 0.0f64;
    for (rw, yw) in r.chunks(w).zip(y.chunks(w)) {
        let (a, b) = (rms(rw), rms(yw));
        if a >= 0.1 * whole && a > 0.0 {
            let db = if b > 0.0 {
                20.0 * (b / a).log10()
            } else {
                f64::NEG_INFINITY
            };
            if db.abs() > worst.abs() {
                worst = db;
            }
        }
    }
    let (sr, sy) = (rms(&r), rms(&y));
    let correlation = if sr > 0.0 && sy > 0.0 {
        r.iter().zip(&y).map(|(a, b)| a * b).sum::<f64>() / (r.len() as f64 * sr * sy)
    } else {
        0.0
    };
    ChannelReadings {
        channel: j.channel.to_string(),
        verdict,
        short_time_rms_db: worst,
        correlation,
    }
}

fn rms(x: &[f64]) -> f64 {
    (x.iter().map(|v| v * v).sum::<f64>() / x.len().max(1) as f64).sqrt()
}

/// The play's verdict from its controls' readings.
pub fn play_verdict(
    controls: &[ChannelReadings],
    targets: &[&[f64]],
    responses: &[&[f64]],
) -> PlayVerdict {
    let (mut ee, mut rr) = (0.0, 0.0);
    for (t, y) in targets.iter().zip(responses) {
        let (t, y) = (centred(t), centred(y));
        ee += t
            .iter()
            .zip(&y)
            .map(|(a, b)| (b - a) * (b - a))
            .sum::<f64>();
        rr += t.iter().map(|a| a * a).sum::<f64>();
    }
    PlayVerdict {
        passed: controls.iter().all(|c| c.verdict.passed),
        global_rms_error_pct: if rr > 0.0 {
            100.0 * (ee / rr).sqrt()
        } else {
            0.0
        },
        controls: controls.iter().map(|c| c.verdict).collect(),
    }
}

/// The model's projection onto what the controls see, `H^+ H` per grid
/// line (drives by drives), for the opposition ratio.
pub fn projection(model: &Model) -> Option<MatrixStack> {
    let (p, _) = pinv(&model.response, Regularization::None).ok()?;
    let (lines, nd, nc) = p.dims();
    let mut out = MatrixStack::zeros(lines, nd, nd);
    for k in 0..lines {
        for i in 0..nd {
            for j in 0..nd {
                let mut s = C64::new(0.0, 0.0);
                for c in 0..nc {
                    s += p.get(k, i, c) * model.response.get(k, c, j);
                }
                out.set(k, i, j, s);
            }
        }
    }
    Some(out)
}

/// The drives' opposition ratio over the band, `||D|| / ||H^+ H D||` summed
/// over the record's lines (each on its nearest grid line), and the largest
/// share of the drive one shaker carried, percent. `drive` is
/// `drives * len`.
pub fn drive_readings(
    drive: &[f64],
    drives: usize,
    proj: Option<&MatrixStack>,
    grid_df_hz: f64,
    fs_hz: f64,
    band_hz: (f64, f64),
) -> (f64, f64) {
    let len = drive.len() / drives.max(1);
    let energy: Vec<f64> = drive
        .chunks(len.max(1))
        .map(|d| d.iter().map(|v| v * v).sum())
        .collect();
    let total: f64 = energy.iter().sum();
    let share = if total > 0.0 {
        100.0 * energy.iter().fold(0.0f64, |m, e| m.max(*e)) / total
    } else {
        0.0
    };
    let Some(p) = proj else {
        return (f64::NAN, share);
    };
    let specs: Vec<Vec<C64>> = match drive.chunks(len).map(rfft).collect::<Result<Vec<_>, _>>() {
        Ok(s) => s,
        Err(_) => return (f64::NAN, share),
    };
    let df = fs_hz / len as f64;
    let (mut num, mut den) = (0.0, 0.0);
    for k in 0..len / 2 + 1 {
        let f = k as f64 * df;
        if f < band_hz.0 || f > band_hz.1 {
            continue;
        }
        let g = ((f / grid_df_hz).round() as usize).min(p.lines() - 1);
        for i in 0..drives {
            num += specs[i][k].norm_sqr();
            let mut s = C64::new(0.0, 0.0);
            for (j, sj) in specs.iter().enumerate() {
                s += p.get(g, i, j) * sj[k];
            }
            den += s.norm_sqr();
        }
    }
    let ratio = if den > 0.0 {
        (num / den).sqrt()
    } else {
        f64::INFINITY
    };
    (ratio, share)
}

/// The unseen drive of `drive` (`drives * len`, as it is played): on each
/// line outside `band_hz`, and at DC even when the band starts at 0 Hz (the
/// engine's band never takes DC), the whole drive, since the model is
/// not trusted there to say the controls see it; on each record line inside
/// the band, when `in_band` is true (a setup with more drives than
/// controls), the drive less its projection onto what the controls see,
/// `(I - P) D` with `P = H^+ H` from [`projection`] on the nearest grid
/// line, as [`drive_readings`] splits it, and when it is false (as many
/// controls as drives or more) nothing: the in-band drive is not judged
/// there, so a rank-deficient line cannot read as unseen. Its energy share
/// of the whole drive's energy, and each drive's peak of its time record, in
/// volts and against `ceilings`. `None` when the reading cannot be made: the
/// model gave no split where one is needed (`in_band`), the record cannot be
/// transformed, or the unseen record or its energy is not a number. A drive
/// with no energy reads 0: nothing is divided by zero.
#[allow(clippy::too_many_arguments)]
pub fn unseen_drive(
    drive: &[f64],
    drives: usize,
    proj: Option<&MatrixStack>,
    in_band: bool,
    grid_df_hz: f64,
    fs_hz: f64,
    band_hz: (f64, f64),
    ceilings: &[f64],
) -> Option<UnseenDrive> {
    if drives == 0 {
        return None;
    }
    let p = if in_band {
        let p = proj?;
        if p.lines() == 0 || grid_df_hz.is_nan() || grid_df_hz <= 0.0 {
            return None;
        }
        Some(p)
    } else {
        None
    };
    let len = drive.len() / drives;
    let lines = len / 2 + 1;
    let spec = channels_rfft(drive, drives, len).ok()?;
    let mut unseen = vec![C64::new(0.0, 0.0); spec.len()];
    let df = fs_hz / len as f64;
    let (mut num, mut den) = (0.0, 0.0);
    for k in 0..lines {
        let f = k as f64 * df;
        // Each line's weight in the record's energy: DC and, for an even
        // length, the last line once, every other line twice.
        let w = if k == 0 || (len.is_multiple_of(2) && k == lines - 1) {
            1.0
        } else {
            2.0
        };
        // DC is outside the band whatever its lower edge: the engine's band
        // never takes line 0 (it is not excited or identified there).
        let inside = k > 0 && f >= band_hz.0 && f <= band_hz.1;
        for i in 0..drives {
            let d = spec[i * lines + k];
            let u = match (inside, p) {
                (false, _) => d,
                (true, None) => C64::new(0.0, 0.0),
                (true, Some(p)) => {
                    let g = ((f / grid_df_hz).round() as usize).min(p.lines() - 1);
                    let mut seen = C64::new(0.0, 0.0);
                    for j in 0..drives {
                        seen += p.get(g, i, j) * spec[j * lines + k];
                    }
                    d - seen
                }
            };
            unseen[i * lines + k] = u;
            num += w * u.norm_sqr();
            den += w * d.norm_sqr();
        }
    }
    if !(num.is_finite() && den.is_finite()) {
        return None;
    }
    let share_pct = if den > 0.0 {
        (100.0 * num / den).clamp(0.0, 100.0)
    } else {
        0.0
    };
    let time = channels_irfft(&unseen, drives, len).ok()?;
    // A sample that is not a number makes the reading one that cannot be
    // made: the peak would otherwise pass over it.
    if time.iter().any(|v| !v.is_finite()) {
        return None;
    }
    let peak_v: Vec<f64> = time.chunks(len.max(1)).map(peak).collect();
    let peak_pct = peak_v
        .iter()
        .zip(ceilings)
        .map(|(v, c)| {
            if *c > 0.0 {
                100.0 * v / c
            } else {
                f64::INFINITY
            }
        })
        .collect();
    Some(UnseenDrive {
        share_pct,
        peak_v,
        peak_pct,
    })
}

/// The model's worst condition number on the band's grid lines.
pub fn condition_max(model: &Model, band_hz: (f64, f64)) -> f64 {
    model
        .condition
        .iter()
        .enumerate()
        .filter(|(k, _)| {
            let f = *k as f64 * model.grid_df_hz;
            f >= band_hz.0 && f <= band_hz.1
        })
        .fold(1.0f64, |m, (_, c)| m.max(*c))
}

/// The readings of a play.
pub fn readings(
    controls: Vec<ChannelReadings>,
    monitors: Vec<ChannelReadings>,
    global_rms_error_pct: f64,
    opposition: (f64, f64),
    condition_max: f64,
) -> Readings {
    Readings {
        controls,
        monitors,
        global_rms_error_pct,
        opposition_ratio: opposition.0,
        max_drive_share_pct: opposition.1,
        condition_max,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mimo_twr_the_errors_are_about_the_means_and_the_gate_judges_the_rms() {
        let r: Vec<f64> = (0..4096).map(|i| (i as f64 * 0.05).sin()).collect();
        // The response is the reference at 0.9 and an offset: 10 % rms error.
        let y: Vec<f64> = r.iter().map(|v| 0.9 * v + 3.0).collect();
        let j = Judged {
            channel: "1",
            target: &r,
            response: &y,
            gate_pct: 10.5,
        };
        let v = verdict_of(&j, 1024.0, (5.0, 200.0));
        assert!((v.rms_error_pct - 10.0).abs() < 0.05, "{}", v.rms_error_pct);
        assert!(v.passed);
        assert!((v.spectral_error_db - 20.0 * 0.9f64.log10()).abs() < 0.05);
        let rd = readings_of(&j, 1024.0, (5.0, 200.0));
        assert!((rd.correlation - 1.0).abs() < 1e-9);
        assert!((rd.short_time_rms_db - 20.0 * 0.9f64.log10()).abs() < 0.05);
        let (ratio, share) = drive_readings(&[1.0, -1.0, 0.0, 0.0], 2, None, 1.0, 4.0, (0.0, 2.0));
        assert!(ratio.is_nan());
        assert_eq!(share, 100.0);
    }

    #[test]
    fn mimo_twr_a_rank_deficient_line_reads_finite_and_a_full_rank_square_one_reads_no_unseen_drive(
    ) {
        // Three grid lines of a square 2 by 2 model: full rank, rank one
        // (both controls see the drives' sum alike) and all zero.
        let mut response = MatrixStack::zeros(3, 2, 2);
        let full = [[1.0, 0.3], [-0.2, 0.8]];
        for (r, row) in full.iter().enumerate() {
            for (c, v) in row.iter().enumerate() {
                response.set(0, r, c, C64::new(*v, 0.1 * *v));
                response.set(1, r, c, C64::new(1.0, 0.0));
            }
        }
        let model = Model {
            grid_df_hz: 100.0,
            response,
            limit_response: MatrixStack::zeros(0, 0, 2),
            coherence: vec![1.0; 6],
            limit_coherence: Vec::new(),
            trusted: vec![true; 6],
            coherence_floor: None,
            condition: vec![1.5, f64::INFINITY, f64::INFINITY],
        };
        let proj = projection(&model).expect("a split");
        let (fs, len) = (1024.0, 1024);
        let tone = |hz: f64, a: f64, ph: f64| -> Vec<f64> {
            (0..len)
                .map(|t| a * (2.0 * std::f64::consts::PI * hz * t as f64 / fs + ph).sin())
                .collect()
        };
        let ceilings = [10.0, 10.0];
        for (hz, band) in [
            (40.0, (20.0, 60.0)),
            (100.0, (80.0, 120.0)),
            (200.0, (180.0, 220.0)),
        ] {
            let mut drive = tone(hz, 1.0, 0.0);
            drive.extend(tone(hz, 0.5, 1.0));
            let u = unseen_drive(
                &drive,
                2,
                Some(&proj),
                true,
                model.grid_df_hz,
                fs,
                band,
                &ceilings,
            )
            .expect("a reading");
            assert!(
                u.share_pct.is_finite() && (0.0..=100.0).contains(&u.share_pct),
                "{u:?}"
            );
            assert!(
                u.peak_v.iter().chain(&u.peak_pct).all(|v| v.is_finite()),
                "{u:?}"
            );
            if hz == 40.0 {
                // Full rank: the controls see all of it.
                assert!(
                    u.share_pct < 1e-9 && u.peak_v.iter().all(|v| *v < 1e-9),
                    "{u:?}"
                );
            }
            // A drive with nothing in the band reads 0, not 0 over 0.
            let quiet = vec![0.0; 2 * len];
            let q = unseen_drive(
                &quiet,
                2,
                Some(&proj),
                true,
                model.grid_df_hz,
                fs,
                band,
                &ceilings,
            )
            .expect("a reading");
            assert_eq!(q.share_pct, 0.0);
            assert!(q.peak_v.iter().all(|v| *v == 0.0));
        }
    }

    #[test]
    fn mimo_twr_drive_outside_the_band_and_at_dc_counts_as_unseen() {
        // A full-rank square model on every grid line: the controls see all
        // of the drive in the band.
        let mut response = MatrixStack::zeros(6, 2, 2);
        for k in 0..6 {
            for (r, row) in [[1.0, 0.3], [-0.2, 0.8]].iter().enumerate() {
                for (c, v) in row.iter().enumerate() {
                    response.set(k, r, c, C64::new(*v, 0.0));
                }
            }
        }
        let model = Model {
            grid_df_hz: 100.0,
            response,
            limit_response: MatrixStack::zeros(0, 0, 2),
            coherence: vec![1.0; 12],
            limit_coherence: Vec::new(),
            trusted: vec![true; 12],
            coherence_floor: None,
            condition: vec![1.5; 6],
        };
        let proj = projection(&model).expect("a split");
        let (fs, len) = (1024.0, 1024);
        let band = (20.0, 200.0);
        let tone = |hz: f64, a: f64| -> Vec<f64> {
            (0..len)
                .map(|t| a * (2.0 * std::f64::consts::PI * hz * t as f64 / fs).cos())
                .collect()
        };
        let read = |drive: &[f64]| {
            unseen_drive(drive, 2, Some(&proj), true, 100.0, fs, band, &[10.0, 10.0])
                .expect("a reading")
        };
        // In the band alone: nothing unseen.
        let inside: Vec<f64> = [tone(100.0, 1.0), tone(100.0, 0.5)].concat();
        let u = read(&inside);
        assert!(u.share_pct < 1e-9 && u.worst_peak().0 < 1e-9, "{u:?}");
        // DC and a tone just above the band, alone: all of it unseen, its
        // peak the whole of the drive's.
        for (hz, a) in [(0.0, 0.4), (201.0, 0.4)] {
            let mut d = tone(hz, a);
            d.extend(vec![0.0; len]);
            let u = read(&d);
            assert!((u.share_pct - 100.0).abs() < 1e-9, "{hz} Hz: {u:?}");
            assert!((u.peak_v[0] - a).abs() < 1e-9, "{hz} Hz: {u:?}");
            assert!((u.peak_pct[0] - 10.0 * a).abs() < 1e-7, "{hz} Hz: {u:?}");
            assert!(u.peak_v[1] < 1e-9, "{hz} Hz: {u:?}");
        }
        // The two together: the share is the outside part's energy over the
        // whole drive's, and the peak is the outside part's alone.
        let mut both = inside.clone();
        for (x, o) in both[..len].iter_mut().zip(tone(0.0, 0.3)) {
            *x += o;
        }
        let e = |x: &[f64]| x.iter().map(|v| v * v).sum::<f64>();
        let want = 100.0 * e(&vec![0.3; len]) / e(&both);
        let u = read(&both);
        assert!((u.share_pct - want).abs() < 1e-6, "{} {want}", u.share_pct);
        assert!((u.peak_v[0] - 0.3).abs() < 1e-9, "{u:?}");
    }

    #[test]
    fn mimo_twr_with_the_band_not_split_only_drive_outside_the_band_reads_unseen() {
        // A square 2 by 2 model whose every line is rank one: split in the
        // band, a tone the controls cannot place reads unseen; not split
        // (as many controls as drives), it reads nothing, and DC or a tone
        // just above the band still read as the whole of the drive. No split
        // is needed for it.
        let mut response = MatrixStack::zeros(6, 2, 2);
        for k in 0..6 {
            for r in 0..2 {
                for c in 0..2 {
                    response.set(k, r, c, C64::new(1.0, 0.0));
                }
            }
        }
        let model = Model {
            grid_df_hz: 100.0,
            response,
            limit_response: MatrixStack::zeros(0, 0, 2),
            coherence: vec![1.0; 12],
            limit_coherence: Vec::new(),
            trusted: vec![true; 12],
            coherence_floor: None,
            condition: vec![f64::INFINITY; 6],
        };
        let proj = projection(&model).expect("a split");
        let (fs, len) = (1024.0, 1024);
        let band = (20.0, 200.0);
        let tone = |hz: f64, a: f64| -> Vec<f64> {
            (0..len)
                .map(|t| a * (2.0 * std::f64::consts::PI * hz * t as f64 / fs).cos())
                .collect()
        };
        // Drives in opposition at 100 Hz: the controls see nothing of it.
        let inside: Vec<f64> = [tone(100.0, 1.0), tone(100.0, -1.0)].concat();
        let split = unseen_drive(
            &inside,
            2,
            Some(&proj),
            true,
            100.0,
            fs,
            band,
            &[10.0, 10.0],
        )
        .expect("a reading");
        assert!(split.share_pct > 99.0, "{split:?}");
        for p in [Some(&proj), None] {
            let u = unseen_drive(&inside, 2, p, false, 100.0, fs, band, &[10.0, 10.0])
                .expect("a reading");
            // Round-off of the transform out of the band, no more.
            assert!(u.share_pct < 1e-12, "{u:?}");
            assert!(u.worst_peak().0 < 1e-9, "{u:?}");
            for (hz, a) in [(0.0, 0.4), (201.0, 0.4)] {
                let mut d = tone(hz, a);
                d.extend(vec![0.0; len]);
                let u = unseen_drive(&d, 2, p, false, 100.0, fs, band, &[10.0, 10.0])
                    .expect("a reading");
                assert!((u.share_pct - 100.0).abs() < 1e-9, "{hz} Hz: {u:?}");
                assert!((u.peak_v[0] - a).abs() < 1e-9, "{hz} Hz: {u:?}");
                assert!((u.peak_pct[0] - 10.0 * a).abs() < 1e-7, "{hz} Hz: {u:?}");
            }
        }
        // A band from 0 Hz does not take DC: DC still reads whole, split or
        // not.
        let mut dc = tone(0.0, 0.4);
        dc.extend(tone(0.0, 0.4));
        for in_band in [true, false] {
            let u = unseen_drive(
                &dc,
                2,
                Some(&proj),
                in_band,
                100.0,
                fs,
                (0.0, 200.0),
                &[1.0; 2],
            )
            .expect("a reading");
            assert!((u.share_pct - 100.0).abs() < 1e-9, "{in_band}: {u:?}");
            assert!((u.peak_pct[1] - 40.0).abs() < 1e-7, "{in_band}: {u:?}");
        }
        // With the band split, no split from the model is no reading.
        assert_eq!(
            unseen_drive(&inside, 2, None, true, 100.0, fs, band, &[10.0, 10.0]),
            None
        );
    }

    #[test]
    fn mimo_twr_an_unseen_record_that_is_not_a_number_is_a_reading_that_cannot_be_made() {
        // A split with one entry not a number: the unseen drive on that
        // drive is not a number on every line of the band.
        let mut p = MatrixStack::zeros(4, 2, 2);
        for k in 0..4 {
            p.set(k, 0, 0, C64::new(1.0, 0.0));
            p.set(k, 1, 1, C64::new(1.0, 0.0));
        }
        p.set(1, 1, 0, C64::new(f64::NAN, 0.0));
        let (fs, len) = (1024.0, 1024);
        let drive: Vec<f64> = (0..2 * len)
            .map(|t| (2.0 * std::f64::consts::PI * 100.0 * (t % len) as f64 / fs).sin())
            .collect();
        assert_eq!(
            unseen_drive(
                &drive,
                2,
                Some(&p),
                true,
                100.0,
                fs,
                (20.0, 200.0),
                &[10.0, 10.0]
            ),
            None
        );
        // The same split whole reads a number.
        p.set(1, 1, 0, C64::new(0.0, 0.0));
        let u = unseen_drive(
            &drive,
            2,
            Some(&p),
            true,
            100.0,
            fs,
            (20.0, 200.0),
            &[10.0, 10.0],
        )
        .expect("a reading");
        assert!(u.share_pct < 1e-9, "{u:?}");
    }
}
