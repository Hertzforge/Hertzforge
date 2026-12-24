//! What a MIMO Random setup would ask of the article, from its measured model: the drives
//! that make the reference, and what each control and limit gauge would read. Nothing is
//! driven. It is what [`crate::series::tailored::judge`] holds a tailored setup to.

use crate::mimo::adapter::reference_on_grid;
use crate::mimo::setup::{ControlSpace, MimoSetup};
use crate::series::tailored::{Curve, Gauge, Prediction, Share};
use hertzforge_article_model::{ArticleModel, HermitianStack, MatrixStack, C64};
use hertzforge_mimo_random::guards::predict_limits;
use hertzforge_sdm::linalg::{congruence, pinv, Regularization};

/// The lines of a controlled band a model may leave out, percent. What it does not know is
/// taken to ask for as much drive as the lines it does.
const MOST_UNKNOWN_PERCENT: f64 = 10.0;
/// A cross term changed by no more than this, as a coherence, is rounding.
const SAME_CROSS: f64 = 1e-6;

/// A gauge's name by its channel, from the channel table.
pub type Names<'a> = &'a dyn Fn(u32) -> String;

fn physical(setup: &MimoSetup) -> Result<(), String> {
    match setup.space {
        ControlSpace::Physical => Ok(()),
        ControlSpace::Virtual { .. } => Err(
            "a setup under virtual control is not predicted in a series: its reference is not \
             at gauges"
                .into(),
        ),
    }
}

/// The reference a setup plays at each control gauge, on the lines it controls.
pub fn reference_curves(setup: &MimoSetup, name: Names<'_>) -> Result<Vec<Curve>, String> {
    physical(setup)?;
    let r = reference_on_grid(setup)?.spec;
    let lines = r.band.0..r.band.1;
    Ok(setup
        .controls
        .iter()
        .enumerate()
        .map(|(i, c)| Curve {
            gauge: name(c.channel),
            frequency_hz: lines.clone().map(|l| l as f64 * r.df_hz).collect(),
            psd: lines.clone().map(|l| r.sdm.get(l, i, i).re).collect(),
        })
        .collect())
}

/// Whether the coherence or phase between two controls that both setups have differs.
fn cross_terms_changed(now: &MimoSetup, was: &MimoSetup) -> Result<bool, String> {
    let (a, b) = (reference_on_grid(now)?.spec, reference_on_grid(was)?.spec);
    if a.band != b.band || a.df_hz != b.df_hz {
        return Ok(true);
    }
    let shared: Vec<(usize, usize)> = now
        .controls
        .iter()
        .enumerate()
        .filter_map(|(i, c)| {
            let j = was.controls.iter().position(|w| w.channel == c.channel)?;
            Some((i, j))
        })
        .collect();
    let cross = |s: &HermitianStack, line: usize, i: usize, j: usize| {
        let power = s.get(line, i, i).re * s.get(line, j, j).re;
        if power > 0.0 {
            s.get(line, i, j) / power.sqrt()
        } else {
            C64::new(0.0, 0.0)
        }
    };
    for line in a.band.0..a.band.1 {
        for (k, (i, wi)) in shared.iter().enumerate() {
            for (j, wj) in &shared[k + 1..] {
                let change = cross(&a.sdm, line, *i, *j) - cross(&b.sdm, line, *wi, *wj);
                let change = change.norm();
                if change.is_nan() || change > SAME_CROSS {
                    return Ok(true);
                }
            }
        }
    }
    Ok(false)
}

/// Predict `setup` on level `level` of `model`; `untailored` is the setup it was made from.
pub fn predict(
    setup: &MimoSetup,
    untailored: &MimoSetup,
    setup_digest: String,
    model: &ArticleModel,
    level: usize,
    name: Names<'_>,
) -> Result<Prediction, String> {
    physical(setup)?;
    let reference = reference_on_grid(setup)?.spec;
    let grid = model
        .on_grid(level, reference.df_hz)
        .map_err(|e| e.to_string())?;
    let rows = model.header().gauges();
    let gauge_row = |channel: u32| {
        rows.iter()
            .position(|r| r.channel == channel)
            .ok_or_else(|| format!("the model has no gauge at channel {channel}"))
    };
    let drives = model.header().drives();
    let drive_col = |channel: u32| {
        drives
            .iter()
            .position(|r| r.channel == channel)
            .ok_or_else(|| format!("the model has no drive at channel {channel}"))
    };
    let controls = setup
        .controls
        .iter()
        .map(|c| gauge_row(c.channel))
        .collect::<Result<Vec<_>, _>>()?;
    let limits = setup
        .limits
        .iter()
        .map(|l| gauge_row(l.channel))
        .collect::<Result<Vec<_>, _>>()?;
    let cols = setup
        .drives
        .iter()
        .map(|d| drive_col(d.channel))
        .collect::<Result<Vec<_>, _>>()?;

    let (lo, hi) = reference.band;
    // Each line of the band and its place in the model's.
    let known: Vec<(usize, usize)> = (lo..hi)
        .filter_map(|l| Some((l, l.checked_sub(grid.first_line)?)))
        .filter(|(_, k)| grid.covered.get(*k) == Some(&true))
        .collect();
    let unknown = 100.0 * (1.0 - known.len() as f64 / (hi - lo) as f64);
    if known.is_empty() || unknown > MOST_UNKNOWN_PERCENT {
        return Err(format!(
            "the model does not know {unknown:.1} percent of the lines the setup controls"
        ));
    }
    let part = |rows: &[usize]| {
        let mut h = MatrixStack::zeros(known.len(), rows.len(), cols.len());
        for (at, (_, k)) in known.iter().enumerate() {
            for (r, row) in rows.iter().enumerate() {
                for (c, col) in cols.iter().enumerate() {
                    h.set(at, r, c, grid.frf.get(*k, *row, *col));
                }
            }
        }
        h
    };
    let (inverse, _) = pinv(&part(&controls), Regularization::None).map_err(|e| e.to_string())?;
    let n = controls.len();
    let mut asked = HermitianStack::zeros(known.len(), n);
    for (at, (line, _)) in known.iter().enumerate() {
        for i in 0..n {
            for j in i..n {
                asked.set(at, i, j, reference.sdm.get(*line, i, j));
            }
        }
    }
    // G = H+ S H+^H is the drive, and the diagonal of H G H^H what a gauge reads.
    let drive = congruence(&inverse, &asked).map_err(|e| e.to_string())?;
    let per_line = reference.df_hz * (hi - lo) as f64 / known.len() as f64;
    let drives = setup
        .drives
        .iter()
        .enumerate()
        .map(|(d, row)| {
            let square: f64 = (0..known.len()).map(|l| drive.get(l, d, d).re).sum();
            Share {
                name: row.label.clone(),
                share: (square * per_line).sqrt() / row.ceiling_vrms,
            }
        })
        .collect();

    let read = |rows: &[usize]| -> Vec<Vec<f64>> {
        let all = predict_limits(&part(rows), &drive, (0, known.len()));
        (0..rows.len())
            .map(|i| all.iter().skip(i).step_by(rows.len()).copied().collect())
            .collect()
    };

    // A share is of amplitude: the root of the worst line's density over its limit.
    let worst = |psd: &[f64], limit: &dyn Fn(usize) -> f64| {
        known
            .iter()
            .zip(psd)
            .map(|((line, _), p)| p / limit(*line))
            .fold(0.0, |a: f64, b| if b.is_nan() { b } else { a.max(b) })
            .sqrt()
    };
    let at_controls = read(&controls);
    let at_limits = read(&limits);
    let mut responses: Vec<Share> = Vec::new();
    for (i, c) in setup.controls.iter().enumerate() {
        let abort = |line: usize| reference.tolerances.abort_upper[line * n + i];
        let held = |line: usize| abort(line).is_finite() && abort(line) > 0.0;
        if known.iter().any(|(l, _)| !held(*l)) {
            return Err(format!(
                "{} has no abort line over some of its band, so there is nothing to hold its \
                 prediction to",
                name(c.channel)
            ));
        }
        responses.push(Share {
            name: name(c.channel),
            share: worst(&at_controls[i], &abort),
        });
    }
    for (l, psd) in setup.limits.iter().zip(&at_limits) {
        let share = worst(psd, &|_| l.ceiling);
        let gauge = name(l.channel);
        // A gauge that is a control and a limit is held to the nearer of the two.
        match responses.iter_mut().find(|r| r.name == gauge) {
            Some(r) => r.share = r.share.max(share),
            None => responses.push(Share { name: gauge, share }),
        }
    }
    let mut gauges: Vec<Gauge> = Vec::new();
    for channel in setup
        .controls
        .iter()
        .map(|c| c.channel)
        .chain(setup.limits.iter().map(|l| l.channel))
    {
        if gauges.iter().all(|g| g.channel != u64::from(channel)) {
            gauges.push(Gauge {
                channel: channel.into(),
                name: name(channel),
            });
        }
    }
    Ok(Prediction {
        setup_digest,
        model_hash: model.content_hash().to_owned(),
        gauges,
        reference: reference_curves(setup, name)?,
        cross_terms_changed: cross_terms_changed(setup, untailored)?,
        responses,
        drives,
    })
}
