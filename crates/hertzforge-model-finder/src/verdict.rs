//! The verdict each step of the climb ends with.

use crate::config::VerdictBands;
use crate::level::{resolution_hz, width_lines, LEAST_WIDTH_LINES};
use crate::within::Within;
use hertzforge_article_model::check::Resonance;
use hertzforge_article_model::header::{Reading, ResonanceShift};

/// What a step was.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    /// Inside the band of the prediction at every control gauge.
    AsPredicted,
    /// The difference is at the resonances, in the direction the last step went and
    /// under the step's bounds.
    Smooth,
    /// Anything else. The run waits for a person.
    Abrupt,
    /// The averages scatter too much to tell. The run waits for a person.
    NotJudged,
}

/// Where a change of a resonance is.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Seen {
    /// The resonance before the step.
    pub f_hz: f64,
    /// The control gauge that departs most from its prediction around it.
    pub gauge: usize,
}

/// Why a step is abrupt, not judged or smooth.
#[derive(Debug, Clone, PartialEq)]
pub enum Reason {
    /// The response departs away from the resonances at these control gauges.
    BroadChange {
        gauges: Vec<usize>,
    },
    /// The same at one gauge of several.
    OneGauge {
        gauge: usize,
    },
    ResonanceAppeared {
        f_hz: f64,
    },
    ResonanceGone {
        mode: Option<u32>,
        f_hz: f64,
    },
    /// A resonance moved further than a step may move it.
    ShiftOverBound {
        mode: u32,
        percent: f64,
        seen: Seen,
        /// Its peak was found after the step. Else the shift is read from the response
        /// around it, and the level's own list does not have the resonance.
        found: bool,
    },
    /// A resonance's peak changed more than a step may change it.
    PeakOverBound {
        mode: u32,
        db: f64,
        seen: Seen,
    },
    /// A resonance turned back from the way the last step moved it.
    TurnedBack {
        mode: u32,
        percent: f64,
        seen: Seen,
    },
    /// The averages at this gauge scatter by this much, dB, more than the bands may be
    /// widened for.
    TooMuchScatter {
        gauge: usize,
        db: f64,
    },
    CoherenceDropped {
        gauge: usize,
        from: f64,
        to: f64,
    },
    /// The article changed while the burst was at its level: its parts differ.
    ChangedDuring {
        gauge: usize,
        f_hz: f64,
        /// The frames before the parts differ most, and all of them.
        frames: (usize, usize),
    },
    /// Smooth: the rms of measured over predicted at this gauge, over its band, both dB.
    ErrorOverBand {
        gauge: usize,
        db: f64,
        band_db: f64,
    },
    /// Smooth: a resonance moved, inside the bound for one step.
    Moved {
        mode: u32,
        percent: f64,
        bound_percent: f64,
    },
    /// Smooth: a resonance's peak changed, inside the bound for one step.
    PeakChanged {
        mode: u32,
        db: f64,
        bound_db: f64,
    },
    /// The response around a resonance reads as if it moved, which the window alone could
    /// make at this frame. It is no part of the verdict.
    NotResolved {
        mode: u32,
        f_hz: f64,
        /// Its width at half power, lines.
        lines: f64,
        /// The shortest frame that would tell, samples: the frame doubled as often as it takes.
        frame: usize,
    },
}

/// What the verdict is given on.
pub struct Step<'a> {
    pub first: bool,
    pub band: (usize, usize),
    pub df_hz: f64,
    /// The frame, samples.
    pub frame: usize,
    pub controls: usize,
    /// Measured over predicted at each control, `[band line, control]`, dB; NaN on a
    /// line too near the noise floor to say.
    pub error_db: &'a [f64],
    /// What the averaging of the frames in hand alone makes of that error, one standard
    /// deviation, `[band line, control]`, dB.
    pub scatter_db: &'a [f64],
    /// Each control's response power per unit of drive power, for the drive as it was
    /// played: predicted and measured, `[band line, control]`.
    pub size: (&'a [f64], &'a [f64]),
    /// The model after the step against the one before it.
    pub reading: &'a Reading,
    /// The resonances before the step.
    pub resonances: &'a [Resonance],
    /// The same ones, no wider than the survey read them ([`crate::level::narrowest`]): what this
    /// frame can tell of them goes by that.
    pub narrowest: &'a [Resonance],
    /// Which way each resonance last moved, by mode: -1, 0 or 1.
    pub last_way: &'a [(u32, i8)],
    /// Each gauge's median coherence before and after.
    pub coherence: (&'a [f64], &'a [f64]),
    /// The parts of the burst against each other.
    pub within: Option<&'a Within>,
}

/// The verdict, what it rests on, and whether a half step should come next.
#[derive(Debug, Clone, PartialEq)]
pub struct StepVerdict {
    pub verdict: Verdict,
    pub reasons: Vec<Reason>,
    /// The rms of measured over predicted over the band at each control, dB.
    pub error_rms_db: Vec<f64>,
    /// The change of the response's size in third-octave bands, over the lines away
    /// from every resonance: the rms over those bands at each control, dB.
    pub away_rms_db: Vec<f64>,
    /// The largest change as a share of its bound.
    pub share_of_bound: f64,
    pub half_step: bool,
}

/// Fewer lines than this are no ground to judge a gauge on.
const LEAST_LINES: usize = 8;
/// A difference is told from scatter from this many times the scatter up, the margin the
/// article model's check takes.
const NOISE_MARGIN: f64 = 1.5;

fn rms(values: impl Iterator<Item = f64>) -> Option<f64> {
    let (mut n, mut sum) = (0usize, 0.0);
    for v in values.filter(|v| v.is_finite()) {
        n += 1;
        sum += v * v;
    }
    (n >= LEAST_LINES).then(|| (sum / n as f64).sqrt())
}

/// The change of one control's size in each third of an octave, over the lines not
/// `near` a resonance: the rms over the bands, dB, and 0 without any lines to judge.
fn band_change_db(step: &Step<'_>, control: usize, near: &[bool]) -> f64 {
    let (mut sum, mut bands) = (0.0, 0usize);
    let (mut before, mut after, mut n) = (0.0f64, 0.0f64, 0usize);
    let mut top = f64::NAN;
    for (l, near) in near.iter().enumerate() {
        let f = (step.band.0 + l) as f64 * step.df_hz;
        if top.is_nan() || f >= top {
            // A band with too few lines joins the next one up.
            if n >= LEAST_LINES && before > 0.0 && after > 0.0 {
                sum += (10.0 * (after / before).log10()).powi(2);
                bands += 1;
                (before, after, n) = (0.0, 0.0, 0);
            }
            top = f * 2f64.powf(1.0 / 3.0);
        }
        let at = l * step.controls + control;
        if !near && step.error_db[at].is_finite() {
            before += step.size.0[at];
            after += step.size.1[at];
            n += 1;
        }
    }
    if n >= LEAST_LINES && before > 0.0 && after > 0.0 {
        sum += (10.0 * (after / before).log10()).powi(2);
        bands += 1;
    }
    if bands == 0 {
        0.0
    } else {
        (sum / bands as f64).sqrt()
    }
}

/// How the largest response within `reach` of `f_hz` changed, every control counted
/// alike, dB.
fn size_change_db(step: &Step<'_>, f_hz: f64, reach: f64) -> f64 {
    let lines = step.band.1 - step.band.0;
    let line = |f: f64| (f / step.df_hz).round() as usize;
    let at = |f: f64| line(f).saturating_sub(step.band.0).min(lines);
    let (from, to) = (
        at(f_hz * (1.0 - reach)),
        at(f_hz * (1.0 + reach) + step.df_hz),
    );
    let n = step.controls;
    let whole: Vec<f64> = (0..n)
        .map(|c| step.size.0.iter().skip(c).step_by(n).sum())
        .collect();
    let peak = |size: &[f64]| {
        (from..to)
            .map(|l| {
                let one = (0..n).filter(|&c| whole[c] > 0.0);
                one.map(|c| size[l * n + c] / whole[c]).sum::<f64>()
            })
            .fold(0.0, f64::max)
    };
    let (before, after) = (peak(step.size.0), peak(step.size.1));
    if before > 0.0 && after > 0.0 {
        10.0 * (after / before).log10()
    } else {
        0.0
    }
}

/// Whether the prediction was off where a resonance is said to have moved. A peak the
/// burst hardly drove can be taken for another one; the response as measured then fits
/// the prediction there.
fn seen(
    step: &Step<'_>,
    s: &ResonanceShift,
    within: &dyn Fn(f64, f64) -> f64,
    band_db: f64,
) -> bool {
    let zeta = s
        .damping_before
        .unwrap_or(0.0)
        .max(s.damping_after.unwrap_or(0.0));
    let reach = (3.0 * zeta * s.f_before_hz).max(2.0 * step.df_hz);
    let (low, high) = (
        s.f_before_hz.min(s.f_after_hz),
        s.f_before_hz.max(s.f_after_hz),
    );
    let lines = step.band.1 - step.band.0;
    let at = |f: f64| {
        ((f / step.df_hz).round() as usize)
            .saturating_sub(step.band.0)
            .min(lines)
    };
    let mean = |of: &[f64], c: usize| {
        let rows = at(low - reach)..at(high + reach + step.df_hz);
        let clear = rows.map(|l| l * step.controls + c);
        let (n, sum) = clear
            .filter(|&k| step.error_db[k].is_finite())
            .fold((0.0, 0.0), |(n, sum), k| (n + 1.0, sum + of[k] * of[k]));
        if n > 0.0 {
            (sum / n).sqrt()
        } else {
            0.0
        }
    };
    (0..step.controls).any(|c| mean(step.error_db, c) > within(band_db, mean(step.scatter_db, c)))
}

/// The largest scatter of any control at `f_hz`, dB.
fn scatter_at(step: &Step<'_>, f_hz: f64) -> f64 {
    let lines = step.band.1 - step.band.0;
    let l = (f_hz / step.df_hz).round() as usize;
    let l = l.saturating_sub(step.band.0).min(lines - 1);
    let row = &step.scatter_db[l * step.controls..(l + 1) * step.controls];
    row.iter().copied().fold(0.0, f64::max)
}

/// The control that departs most from its prediction within a step's reach of a resonance.
fn seen_at(step: &Step<'_>, f_hz: f64, bound: f64) -> Seen {
    let reach = (f_hz * bound).max(step.df_hz);
    let near = (0..step.band.1 - step.band.0)
        .filter(|l| ((step.band.0 + l) as f64 * step.df_hz - f_hz).abs() <= reach);
    let mut sum = vec![0.0; step.controls];
    for l in near {
        let row = &step.error_db[l * step.controls..(l + 1) * step.controls];
        for (of, e) in sum.iter_mut().zip(row).filter(|(_, e)| e.is_finite()) {
            *of += e * e;
        }
    }
    let gauge = (0..step.controls)
        .rev()
        .max_by(|&a, &b| sum[a].total_cmp(&sum[b]));
    Seen {
        f_hz,
        gauge: gauge.unwrap_or(0),
    }
}

/// How far a listed resonance moved, as a fraction of its frequency, where the averages were too
/// few to fit it: the shift of a resonance of its damping that explains best what the prediction
/// missed around it. `None` unless a shift over `bound` explains it far better than any within.
///
/// A burst drives an article least in the dips over its resonances, so a low one with few lines
/// can be lost in the scatter there while its shift is still plain in the size of the response.
fn unfitted_shift(step: &Step<'_>, r: &Resonance, bound: f64) -> Option<f64> {
    // What the shape of one resonance leaves out of a real response, dB.
    const ROUGH_DB: f64 = 1.0;
    // The gain in the sum of squares that scatter does not reach.
    const SURE: f64 = 25.0;
    const STEPS: i32 = 60;
    let next = step.resonances.iter().filter(|o| o.mode != r.mode);
    let next = next.map(|o| (o.f_hz - r.f_hz).abs());
    let widest = r.f_hz * (3.0 * r.damping_ratio + bound);
    let reach = next.fold(widest, |w, gap| w.min(0.5 * gap));
    let lines: Vec<usize> = (0..step.band.1 - step.band.0)
        .filter(|l| ((step.band.0 + l) as f64 * step.df_hz - r.f_hz).abs() <= reach)
        .collect();
    if lines.len() < 5 {
        return None;
    }
    let size = |f: f64, at: f64| {
        let u = f / at;
        (1.0 - u * u).hypot(2.0 * r.damping_ratio * u)
    };
    let left = |shift: f64| -> f64 {
        let of_line = |&l: &usize| {
            let f = (step.band.0 + l) as f64 * step.df_hz;
            let expected = 20.0 * (size(f, r.f_hz) / size(f, r.f_hz * (1.0 + shift))).log10();
            let row = l * step.controls..(l + 1) * step.controls;
            row.filter(|&k| step.error_db[k].is_finite())
                .map(|k| {
                    (step.error_db[k] - expected).powi(2)
                        / (step.scatter_db[k].powi(2) + ROUGH_DB * ROUGH_DB)
                })
                .sum::<f64>()
        };
        lines.iter().map(of_line).sum()
    };
    let shifts = (-STEPS..=STEPS).map(|k| 3.0 * bound * f64::from(k) / f64::from(STEPS));
    let tried: Vec<(f64, f64)> = shifts.map(|s| (s, left(s))).collect();
    let least = |inside: bool| {
        let of = tried.iter().filter(|(s, _)| (s.abs() <= bound) == inside);
        of.copied().min_by(|a, b| a.1.total_cmp(&b.1))
    };
    let (within, (shift, over)) = (least(true)?.1, least(false)?);
    (over <= 0.5 * within && within - over > SURE).then_some(shift)
}

/// Whether a change of a resonance's frequency is more than the window alone can make.
fn is_resolved(r: &Resonance, change_hz: f64, df_hz: f64) -> bool {
    change_hz.abs() > resolution_hz(r.f_hz, r.damping_ratio, df_hz)
}

/// Whether a shift the reading fitted is one that this frame can not tell: of a resonance under
/// [`LEAST_WIDTH_LINES`] wide, and no more than the window alone can make of it. A larger one is
/// told however narrow the resonance is.
pub(crate) fn is_unresolved(list: &[Resonance], s: &ResonanceShift, df_hz: f64) -> bool {
    list.iter().find(|r| r.mode == s.mode).is_some_and(|r| {
        width_lines(r.f_hz, r.damping_ratio, df_hz) < LEAST_WIDTH_LINES
            && !is_resolved(r, s.f_after_hz - s.f_before_hz, df_hz)
    })
}

/// What is said of a resonance that seems to have moved and that this frame can not judge.
fn not_resolved(step: &Step<'_>, r: &Resonance, bound: f64) -> Reason {
    let lines = |df_hz| width_lines(r.f_hz, r.damping_ratio, df_hz);
    // A frame twice as long halves the spacing of the lines.
    let mut times = 1;
    let judges = |times: usize| {
        let df_hz = step.df_hz / times as f64;
        lines(df_hz) >= LEAST_WIDTH_LINES && is_resolved(r, bound * r.f_hz, df_hz)
    };
    while !judges(times) && times < 1 << 16 {
        times *= 2;
    }
    Reason::NotResolved {
        mode: r.mode,
        f_hz: r.f_hz,
        lines: lines(step.df_hz),
        frame: step.frame * times,
    }
}

/// Give the verdict on a step.
pub fn judge<'a>(step: &Step<'a>, bands: &VerdictBands) -> StepVerdict {
    let many = if step.first {
        bands.first_multiple
    } else {
        1.0
    };
    let (shift_bound, peak_bound) = (many * bands.smooth_shift, many * bands.smooth_peak_db);
    let lines = step.band.1 - step.band.0;
    // An article that changed during the burst has two sets of resonances in one average. A
    // resonance fitted to that is neither, and the last bit may decide which it falls to.
    let during = step.within.filter(|w| w.ratio > 1.0);
    let fitted: &[ResonanceShift] = match during {
        Some(_) => &[],
        None => &step.reading.resonance_shifts,
    };
    let moved = |mode: u32| fitted.iter().find(|s| s.mode == mode);
    // The ground a resonance holds before and after: as far as a step may move it, or
    // three half-power widths.
    let near: Vec<bool> = (0..lines)
        .map(|l| {
            let f = (step.band.0 + l) as f64 * step.df_hz;
            step.resonances.iter().any(|r| {
                let after = moved(r.mode).map_or(r.f_hz, |s| s.f_after_hz);
                let zeta = moved(r.mode)
                    .and_then(|s| s.damping_after)
                    .map_or(r.damping_ratio, |z| z.max(r.damping_ratio));
                let reach = r.f_hz * (6.0 * zeta).max(shift_bound);
                f >= r.f_hz.min(after) - reach && f <= r.f_hz.max(after) + reach
            })
        })
        .collect();
    let column = |of: &'a [f64], c: usize| of.iter().skip(c).step_by(step.controls).copied();
    let error_rms_db: Vec<f64> = (0..step.controls)
        .map(|c| rms(column(step.error_db, c)).unwrap_or(f64::INFINITY))
        .collect();
    // What scatter alone would make of that rms.
    let scatter_rms_db: Vec<f64> = (0..step.controls)
        .map(|c| {
            let clear = column(step.scatter_db, c).zip(column(step.error_db, c));
            rms(clear.map(|(s, e)| if e.is_finite() { s } else { e })).unwrap_or(0.0)
        })
        .collect();
    // A resonance that moves a little inside a band leaves the band's size alone, listed
    // or not; a gauge that reads wrong or a joint that let go does not.
    let away_rms_db: Vec<f64> = (0..step.controls)
        .map(|c| band_change_db(step, c, &near))
        .collect();

    let mut reasons = Vec::new();
    // The size of a third of an octave is an average over many lines, so it needs no
    // allowance for scatter, and the first burst has no reason to change it more.
    let out: Vec<usize> = (0..step.controls)
        .filter(|&c| away_rms_db[c] > bands.broad_db || error_rms_db[c].is_infinite())
        .collect();
    match out[..] {
        [] => {}
        [gauge] if step.controls > 1 => reasons.push(Reason::OneGauge { gauge }),
        _ => reasons.push(Reason::BroadChange { gauges: out }),
    }
    for g in 0..step.coherence.0.len() {
        let (from, to) = (step.coherence.0[g], step.coherence.1[g]);
        if from - to > bands.coherence_drop {
            reasons.push(Reason::CoherenceDropped { gauge: g, from, to });
        }
    }
    if let Some(w) = during {
        reasons.push(Reason::ChangedDuring {
            gauge: w.gauge,
            f_hz: w.center_hz,
            frames: w.frames,
        });
    }
    // Widened for the scatter, but never so far that a change could hide in it.
    let most = bands.most_widening;
    let within = |band: f64, scatter: f64| band.hypot(NOISE_MARGIN * scatter).min(most * band);
    let share = |s: &&ResonanceShift| {
        let shift = match is_unresolved(step.narrowest, s, step.df_hz) {
            true => 0.0,
            false => s.shift_percent.abs() / 100.0 / shift_bound,
        };
        let bound = within(peak_bound, scatter_at(step, s.f_after_hz));
        shift.max(s.peak_change_db.unwrap_or(0.0).abs() / bound)
    };
    let shifts: Vec<&ResonanceShift> = fitted
        .iter()
        .filter(|s| seen(step, s, &within, bands.as_predicted_db))
        .collect();
    let moving = |s: &&&ResonanceShift| s.moved == Some(true);
    let told =
        |s: &ResonanceShift| s.moved == Some(true) && !is_unresolved(step.narrowest, s, step.df_hz);
    // The resonances of the list that the reading says nothing of.
    let unread = step.resonances.iter().filter(|r| {
        let gone = &step.reading.resonances_gone;
        during.is_none() && moved(r.mode).is_none() && gone.iter().all(|g| g.mode != Some(r.mode))
    });
    let lost: Vec<(&Resonance, f64)> = unread
        .filter_map(|r| unfitted_shift(step, r, shift_bound).map(|s| (r, s)))
        .collect();
    // Under so few lines, or inside what the window can do, that is no movement to tell.
    let as_narrow = |r: &Resonance| {
        let known = step.narrowest.iter().find(|n| n.mode == r.mode);
        known.copied().unwrap_or(*r)
    };
    let lost = lost.into_iter().map(|(r, s)| (as_narrow(r), s));
    let (lost, mut unresolved): (Vec<_>, Vec<_>) = lost.partition(|(r, s)| {
        width_lines(r.f_hz, r.damping_ratio, step.df_hz) >= LEAST_WIDTH_LINES
            && is_resolved(r, s * r.f_hz, step.df_hz)
    });
    // The same of one that was fitted, where the step would have been held for it.
    unresolved.extend(shifts.iter().filter_map(|s| {
        let shift = s.shift_percent / 100.0;
        let held_for = s.moved == Some(true) && shift.abs() > bands.turn_share * shift_bound;
        let r = step.resonances.iter().find(|r| r.mode == s.mode)?;
        (held_for && !told(s)).then_some((as_narrow(r), shift))
    }));
    let share_of_bound = shifts
        .iter()
        .filter(moving)
        .map(share)
        .chain(lost.iter().map(|(_, s)| s.abs() / shift_bound))
        .fold(0.0, f64::max);

    // A resonance that went most of the way a step may take it is a change, however
    // little it does to the rms.
    let large = share_of_bound > bands.half_step_share;
    let inside = !large
        && error_rms_db
            .iter()
            .zip(&scatter_rms_db)
            .all(|(e, s)| *e <= within(bands.as_predicted_db, *s));
    // A peak found or lost is a resonance come or gone only when the response there
    // changed by more than a peak may.
    let mut smooth = Vec::new();
    let changed_at = |f: f64| size_change_db(step, f, shift_bound).abs() > peak_bound;
    if during.is_none() && !(inside && reasons.is_empty()) {
        for r in step
            .reading
            .resonances_appeared
            .iter()
            .filter(|r| changed_at(r.f_hz))
        {
            reasons.push(Reason::ResonanceAppeared { f_hz: r.f_hz });
        }
        for r in step
            .reading
            .resonances_gone
            .iter()
            .filter(|r| changed_at(r.f_hz))
        {
            reasons.push(Reason::ResonanceGone {
                mode: r.mode,
                f_hz: r.f_hz,
            });
        }
        for (r, shift) in lost {
            reasons.push(Reason::ShiftOverBound {
                mode: r.mode,
                percent: 100.0 * shift,
                seen: seen_at(step, r.f_hz, shift_bound),
                found: false,
            });
        }
        for s in shifts.iter().filter(|s| told(s)) {
            let percent = s.shift_percent;
            if percent.abs() / 100.0 > shift_bound {
                reasons.push(Reason::ShiftOverBound {
                    mode: s.mode,
                    percent,
                    seen: seen_at(step, s.f_before_hz, shift_bound),
                    found: true,
                });
            }
            let way = step.last_way.iter().find(|(m, _)| *m == s.mode);
            let back = way.is_some_and(|(_, w)| f64::from(*w) * percent < 0.0);
            if back && !step.first && percent.abs() / 100.0 > bands.turn_share * shift_bound {
                reasons.push(Reason::TurnedBack {
                    mode: s.mode,
                    percent,
                    seen: seen_at(step, s.f_before_hz, shift_bound),
                });
            }
        }
        for s in shifts {
            let bound_db = within(peak_bound, scatter_at(step, s.f_after_hz));
            if let Some(db) = s.peak_change_db.filter(|db| db.abs() > bound_db) {
                reasons.push(Reason::PeakOverBound {
                    mode: s.mode,
                    db,
                    seen: seen_at(step, s.f_before_hz, shift_bound),
                });
            }
            let mode = s.mode;
            if told(s) {
                smooth.push(Reason::Moved {
                    mode,
                    percent: s.shift_percent,
                    bound_percent: 100.0 * shift_bound,
                });
            }
            if let Some(db) = s.peak_change_db.filter(|db| 2.0 * db.abs() > bound_db) {
                smooth.push(Reason::PeakChanged { mode, db, bound_db });
            }
        }
    }
    // Nothing was found; that says something only where the scatter is under the widest band.
    let abrupt = !reasons.is_empty();
    let widest = bands.as_predicted_db * most;
    for (gauge, s) in scatter_rms_db.iter().enumerate() {
        if !abrupt && bands.as_predicted_db.hypot(NOISE_MARGIN * s) > widest {
            reasons.push(Reason::TooMuchScatter { gauge, db: *s });
        }
    }
    let verdict = match (abrupt, reasons.is_empty(), inside) {
        (true, ..) => Verdict::Abrupt,
        (_, false, _) => Verdict::NotJudged,
        (_, true, true) => Verdict::AsPredicted,
        (_, true, false) => Verdict::Smooth,
    };
    if verdict == Verdict::Smooth {
        for (gauge, (db, s)) in error_rms_db.iter().zip(&scatter_rms_db).enumerate() {
            let (db, band_db) = (*db, within(bands.as_predicted_db, *s));
            if db > band_db {
                reasons.push(Reason::ErrorOverBand { gauge, db, band_db });
            }
        }
        reasons.append(&mut smooth);
    }
    reasons.extend(
        unresolved
            .iter()
            .map(|(r, _)| not_resolved(step, r, shift_bound)),
    );
    StepVerdict {
        verdict,
        reasons,
        error_rms_db,
        away_rms_db,
        share_of_bound,
        half_step: verdict == Verdict::Smooth && large,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_article_model::header::{ResonanceAppeared, ResonanceGone, ThirdOctave};

    const LINES: usize = 400;

    fn mode() -> [Resonance; 1] {
        [Resonance {
            mode: 1,
            f_hz: 200.0,
            damping_ratio: 0.01,
            error_hz: None,
        }]
    }

    fn reading(percent: f64) -> Reading {
        Reading {
            method: "test".into(),
            whole_band_median: 0.01,
            worst_third_octave: ThirdOctave {
                center_hz: 200.0,
                value: 0.01,
            },
            resonance_shifts: vec![ResonanceShift {
                mode: 1,
                f_before_hz: 200.0,
                f_after_hz: 200.0 * (1.0 + percent / 100.0),
                shift_percent: percent,
                shift_bandwidths: percent / 2.0,
                peak_change_db: Some(-0.5),
                damping_before: Some(0.01),
                damping_after: Some(0.011),
                moved: Some(percent.abs() > 0.1),
            }],
            resonances_appeared: Vec::new(),
            resonances_gone: Vec::new(),
            significant_line_fraction: 0.1,
            worst_gauge: None,
            gauges_not_judged: None,
            bands_not_judged: None,
        }
    }

    /// Two controls: an error of `at` dB within 10 Hz of the resonance, `away` elsewhere
    /// at the first and `other` at the second.
    fn given(first: bool, percent: f64, at: f64, away: f64, other: f64, way: i8) -> StepVerdict {
        given_with(0.0, first, percent, at, away, other, way)
    }

    /// Response sizes that differ by the errors.
    fn sizes(errors: &[f64]) -> (Vec<f64>, Vec<f64>) {
        let after = errors.iter().map(|e| 10f64.powf(e / 10.0)).collect();
        (vec![1.0; errors.len()], after)
    }

    #[allow(clippy::too_many_arguments)]
    fn given_with(
        scatter_db: f64,
        first: bool,
        percent: f64,
        at: f64,
        away: f64,
        other: f64,
        way: i8,
    ) -> StepVerdict {
        let errors: Vec<f64> = (0..LINES)
            .flat_map(|l| {
                let f = (l + 1) as f64;
                if (f - 200.0).abs() < 10.0 {
                    [at, at]
                } else {
                    [away, other]
                }
            })
            .collect();
        let (before, after) = sizes(&errors);
        judge(
            &Step {
                first,
                band: (1, LINES + 1),
                df_hz: 1.0,
                frame: 2 * LINES,
                controls: 2,
                error_db: &errors,
                scatter_db: &vec![scatter_db; errors.len()],
                size: (&before, &after),
                reading: &reading(percent),
                resonances: &mode(),
                narrowest: &mode(),
                last_way: &[(1, way)],
                coherence: (&[0.99, 0.99], &[0.98, 0.98]),
                within: None,
            },
            &VerdictBands::default(),
        )
    }

    #[test]
    fn a_step_inside_the_band_is_as_predicted() {
        let v = given(false, 0.05, 0.5, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::AsPredicted, "{v:?}");
    }

    #[test]
    fn a_change_at_the_resonance_the_same_way_is_smooth_and_a_large_one_asks_for_a_half_step() {
        let v = given(false, -0.8, 9.0, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::Smooth, "{v:?}");
        assert!(!v.half_step);
        let v = given(false, -1.5, 9.0, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::Smooth, "{v:?}");
        assert!(v.half_step);
    }
    #[test]
    fn scatter_can_not_hide_a_change_that_a_step_may_not_bring() {
        // 9 dB of error at a resonance that went 8 percent.
        for scatter in [0.0, 1.0, 2.0, 3.0, 5.0, 8.0, 20.0] {
            let v = given_with(scatter, false, -8.0, 9.0, 0.3, 0.3, -1).verdict;
            let told = matches!(v, Verdict::Abrupt | Verdict::NotJudged);
            assert!(told, "{v:?} with {scatter} dB of scatter");
        }
        // The scatter at the resonance alone, where the whole band's says little of it.
        let errors: Vec<f64> = (1..=LINES)
            .map(|f| if f.abs_diff(200) < 10 { 9.0 } else { 0.3 })
            .collect();
        let scatter: Vec<f64> = errors
            .iter()
            .map(|e| if *e > 1.0 { 7.0 } else { 0.1 })
            .collect();
        let (before, after) = sizes(&errors);
        let step = Step {
            first: false,
            band: (1, LINES + 1),
            df_hz: 1.0,
            frame: 2 * LINES,
            controls: 1,
            error_db: &errors,
            scatter_db: &scatter,
            size: (&before, &after),
            reading: &reading(-8.0),
            resonances: &mode(),
            narrowest: &mode(),
            last_way: &[],
            coherence: (&[0.99], &[0.98]),
            within: None,
        };
        assert_eq!(
            judge(&step, &VerdictBands::default()).verdict,
            Verdict::Abrupt
        );
        // Nothing to see, and no saying so.
        let v = given_with(5.0, false, 0.0, 0.3, 0.3, 0.3, 0);
        assert_eq!(v.verdict, Verdict::NotJudged);
        assert!(matches!(v.reasons[..], [Reason::TooMuchScatter { .. }, ..]));
    }

    /// A resonance the averages can not fit is judged by what the prediction missed around it.
    #[test]
    fn a_resonance_that_could_not_be_fitted_is_still_judged() {
        let size = |f: f64, at: f64| {
            let u = f / at;
            (1.0 - u * u).hypot(2.0 * 0.01 * u)
        };
        let with = |percent: f64, scatter: f64, gone: bool| {
            let at = 200.0 * (1.0 + percent / 100.0);
            let errors: Vec<f64> = (1..=LINES)
                .map(|f| 20.0 * (size(f as f64, 200.0) / size(f as f64, at)).log10())
                .collect();
            let (before, after) = sizes(&errors);
            let mut said = reading(0.0);
            said.resonance_shifts.clear();
            if gone {
                said.resonances_gone.push(ResonanceGone {
                    mode: Some(1),
                    f_hz: 200.0,
                });
            }
            judge(
                &Step {
                    first: false,
                    band: (1, LINES + 1),
                    df_hz: 1.0,
                    frame: 2 * LINES,
                    controls: 1,
                    error_db: &errors,
                    scatter_db: &vec![scatter; LINES],
                    size: (&before, &after),
                    reading: &said,
                    resonances: &mode(),
                    narrowest: &mode(),
                    last_way: &[],
                    coherence: (&[0.99], &[0.98]),
                    within: None,
                },
                &VerdictBands::default(),
            )
        };
        let moved = |v: &StepVerdict| {
            let of = |r: &Reason| match r {
                Reason::ShiftOverBound { percent, .. } => Some(*percent),
                _ => None,
            };
            v.reasons.iter().find_map(of)
        };
        for percent in [-3.0, 3.0] {
            let v = with(percent, 0.5, false);
            assert_eq!(v.verdict, Verdict::Abrupt, "{v:?}");
            assert!((moved(&v).unwrap() - percent).abs() < 0.2, "{v:?}");
            assert!((v.share_of_bound - 1.5).abs() < 0.1, "{v:?}");
            // The level has no such peak in its own list, and the words say how it is known.
            let words = v.reasons[0].words(&[7]);
            assert!(
                words.starts_with("Resonance 1 at 200.0 Hz moved "),
                "{words}"
            );
            assert!(
                words.contains("in one step, seen most at gauge 7. "),
                "{words}"
            );
            assert!(
                words.ends_with(hertzforge_article_model::header::NO_PEAK),
                "{words}"
            );
        }
        // Inside the bound, in too much scatter to tell, and where the reading has spoken.
        assert_eq!(moved(&with(-1.5, 0.5, false)), None);
        assert_eq!(moved(&with(-3.0, 20.0, false)), None);
        assert_eq!(moved(&with(-3.0, 0.5, true)), None);
    }

    /// The same departure from the prediction at a resonance one line wide is one that the window
    /// alone can make, so no movement is told. Where the lines are narrow enough it still is.
    #[test]
    fn a_resonance_too_narrow_for_the_frame_is_not_said_to_have_moved() {
        // 0.5 percent of critical at 100 Hz, that went 3 percent.
        let (f_hz, damping_ratio) = (100.0, 0.005);
        let size = |f: f64, at: f64| {
            let u = f / at;
            (1.0 - u * u).hypot(2.0 * damping_ratio * u)
        };
        let as_read = |df_hz: f64, frame: usize, fitted: Option<f64>, in_hand: f64| {
            let lines = (400.0 / df_hz) as usize;
            let errors: Vec<f64> = (1..=lines)
                .map(|l| l as f64 * df_hz)
                .map(|f| 20.0 * (size(f, f_hz) / size(f, 1.03 * f_hz)).log10())
                .collect();
            let (before, after) = sizes(&errors);
            let mut said = reading(fitted.unwrap_or(0.0));
            match fitted {
                None => said.resonance_shifts.clear(),
                Some(percent) => {
                    let s = &mut said.resonance_shifts[0];
                    (s.f_before_hz, s.f_after_hz) = (f_hz, f_hz * (1.0 + percent / 100.0));
                }
            }
            judge(
                &Step {
                    first: false,
                    band: (1, lines + 1),
                    df_hz,
                    frame,
                    controls: 1,
                    error_db: &errors,
                    scatter_db: &vec![0.0; lines],
                    size: (&before, &after),
                    reading: &said,
                    resonances: &[Resonance {
                        mode: 1,
                        f_hz,
                        damping_ratio: in_hand,
                        error_hz: None,
                    }],
                    narrowest: &[Resonance {
                        mode: 1,
                        f_hz,
                        damping_ratio,
                        error_hz: None,
                    }],
                    last_way: &[],
                    coherence: (&[0.99], &[0.98]),
                    within: None,
                },
                &VerdictBands::default(),
            )
        };
        let with = |df_hz, frame, fitted| as_read(df_hz, frame, fitted, damping_ratio);
        let v = with(1.0, 1024, None);
        assert_ne!(v.verdict, Verdict::Abrupt, "{v:?}");
        assert!(v.share_of_bound < 1.0 && !v.half_step, "{v:?}");
        let Some(&Reason::NotResolved { lines, frame, .. }) = v.reasons.last() else {
            panic!("{v:?}");
        };
        // Two lines wide at half a hertz, where the window makes no more than 0.67 Hz of the
        // 2 Hz that one step may move it.
        assert!((lines - 1.0).abs() < 1e-9);
        assert_eq!(frame, 2048);
        let words = v.reasons.last().unwrap().words(&[7]);
        assert_eq!(
            words,
            "Resonance 1 at 100.0 Hz is 1.0 lines wide at half power. Whether its frequency \
             changed in this step can not be judged at this frame. A frame of 2048 samples or \
             more can tell."
        );
        // At that frame it can, and the same movement holds the climb.
        let v = with(0.5, frame, None);
        assert_eq!(v.verdict, Verdict::Abrupt, "{v:?}");
        assert!(
            matches!(v.reasons[..], [Reason::ShiftOverBound { found: false, .. }]),
            "{v:?}"
        );
        // One that was fitted is the same: the window makes up to 2.67 Hz of it, and no more.
        let of = |v: &StepVerdict| {
            let held = |r: &Reason| matches!(r, Reason::ShiftOverBound { found: true, .. });
            let open = |r: &Reason| matches!(r, Reason::NotResolved { .. });
            (v.reasons.iter().any(held), v.reasons.iter().any(open))
        };
        assert_eq!(of(&with(1.0, 1024, Some(2.5))), (false, true));
        assert_eq!(of(&with(1.0, 1024, Some(3.0))), (true, false));
        // A level whose scatter read it three lines wide does not make it so.
        let scattered = as_read(1.0, 1024, Some(2.5), 0.015);
        assert_eq!(of(&scattered), (false, true));
        assert_eq!(of(&with(0.5, frame, Some(2.5))), (true, false));
    }

    /// Two sets of resonances in one average have no resonance of their own to name.
    #[test]
    fn a_change_during_the_burst_names_no_resonance_of_the_mixture() {
        let errors: Vec<f64> = (1..=LINES)
            .map(|f| if f.abs_diff(200) < 10 { 9.0 } else { 0.1 })
            .collect();
        let (before, after) = sizes(&errors);
        let with = |ratio: f64| {
            let within = Within {
                ratio,
                share: 0.5,
                gauge: 0,
                center_hz: 200.0,
                frames: (8, 32),
            };
            let step = Step {
                first: false,
                band: (1, LINES + 1),
                df_hz: 1.0,
                frame: 2 * LINES,
                controls: 1,
                error_db: &errors,
                scatter_db: &vec![0.0; LINES],
                size: (&before, &after),
                reading: &reading(-8.0),
                resonances: &mode(),
                narrowest: &mode(),
                last_way: &[],
                coherence: (&[0.99], &[0.98]),
                within: Some(&within),
            };
            judge(&step, &VerdictBands::default())
        };
        let v = with(2.0);
        assert_eq!(v.verdict, Verdict::Abrupt);
        assert!(
            matches!(v.reasons[..], [Reason::ChangedDuring { .. }]),
            "{v:?}"
        );
        assert_eq!(v.share_of_bound, 0.0);
        let v = with(0.5);
        let over = |r: &Reason| matches!(r, Reason::ShiftOverBound { .. });
        assert!(v.reasons.iter().any(over), "{v:?}");
    }

    #[test]
    fn scatter_of_the_frames_in_hand_is_not_a_change() {
        // 2.5 dB of error everywhere is over the band. It is what 2 dB of scatter makes.
        let errors: Vec<f64> = (0..2 * LINES)
            .map(|l| if l / 2 % 2 == 0 { 2.5 } else { -2.5 })
            .collect();
        let (before, after) = sizes(&errors);
        let with = |scatter: f64| {
            let step = Step {
                first: false,
                band: (1, LINES + 1),
                df_hz: 1.0,
                frame: 2 * LINES,
                controls: 2,
                error_db: &errors,
                scatter_db: &vec![scatter; 2 * LINES],
                size: (&before, &after),
                reading: &reading(0.0),
                resonances: &mode(),
                narrowest: &mode(),
                last_way: &[],
                coherence: (&[0.99, 0.99], &[0.98, 0.98]),
                within: None,
            };
            judge(&step, &VerdictBands::default()).verdict
        };
        assert_eq!(with(2.0), Verdict::AsPredicted);
        assert_eq!(with(0.0), Verdict::Smooth);
        // A gauge that reads 3 dB low is abrupt whatever the scatter.
        let v = given_with(2.0, false, 0.0, 0.5, 0.5, -4.0, 0);
        assert_eq!(v.verdict, Verdict::Abrupt, "{v:?}");
    }

    #[test]
    fn a_resonance_that_wavers_has_not_turned_back() {
        let v = given(false, 0.3, 9.0, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::Smooth, "{v:?}");
    }

    #[test]
    fn a_change_is_seen_at_the_gauge_that_departs_most_around_it() {
        // The first gauge is far out elsewhere; around the resonance the second is.
        let errors: Vec<f64> = (0..LINES)
            .flat_map(|l| {
                let near = (l + 1).abs_diff(200) < 10;
                if near {
                    [1.0, -4.0]
                } else {
                    [6.0, 0.1]
                }
            })
            .collect();
        let (before, after) = sizes(&errors);
        let step = Step {
            first: false,
            band: (1, LINES + 1),
            df_hz: 1.0,
            frame: 2 * LINES,
            controls: 2,
            error_db: &errors,
            scatter_db: &vec![0.0; 2 * LINES],
            size: (&before, &after),
            reading: &reading(0.0),
            resonances: &mode(),
            narrowest: &mode(),
            last_way: &[],
            coherence: (&[0.99, 0.99], &[0.98, 0.98]),
            within: None,
        };
        let seen = seen_at(&step, 200.0, 0.02);
        assert_eq!((seen.f_hz, seen.gauge), (200.0, 1));
        assert_eq!(seen_at(&step, 100.0, 0.02).gauge, 0);
    }

    #[test]
    fn everything_else_is_abrupt() {
        let v = given(false, -2.5, 9.0, 0.5, 0.5, -1);
        assert!(
            matches!(v.reasons[..], [Reason::ShiftOverBound { found: true, .. }]),
            "{v:?}"
        );
        // One the level did find says no more than where it moved.
        assert_eq!(
            v.reasons[0].words(&[3, 9]),
            "Resonance 1 at 200.0 Hz moved -2.50 percent in one step, seen most at gauge 3."
        );
        let v = given(false, 1.0, 9.0, 0.5, 0.5, -1);
        assert!(
            matches!(v.reasons[..], [Reason::TurnedBack { .. }]),
            "{v:?}"
        );
        let v = given(false, 0.0, 0.5, 3.0, 3.0, 0);
        assert!(
            matches!(v.reasons[..], [Reason::BroadChange { .. }]),
            "{v:?}"
        );
        let v = given(false, 0.0, 0.5, 0.5, 3.0, 0);
        assert_eq!(v.reasons, vec![Reason::OneGauge { gauge: 1 }]);
        for v in [
            given(false, -2.5, 9.0, 0.5, 0.5, -1),
            given(false, 0.0, 0.5, 0.5, 3.0, 0),
        ] {
            assert_eq!(v.verdict, Verdict::Abrupt);
        }
    }

    #[test]
    fn the_first_burst_has_a_wider_bound_and_no_direction() {
        let v = given(true, 3.5, 9.0, 0.5, 0.5, -1);
        assert_eq!(v.verdict, Verdict::Smooth, "{v:?}");
        let v = given(true, 4.5, 9.0, 0.5, 0.5, 0);
        assert_eq!(v.verdict, Verdict::Abrupt, "{v:?}");
    }

    #[test]
    fn a_resonance_that_appears_and_a_coherence_that_drops_are_abrupt() {
        // 7 dB more within 5 Hz of 90 Hz, and 2 dB up and down elsewhere.
        let waves = |f: usize| if f.is_multiple_of(2) { 2.0 } else { -2.0 };
        let flat: Vec<f64> = (1..=LINES).map(waves).collect();
        let errors: Vec<f64> = (1..=LINES)
            .map(|f| if f.abs_diff(90) < 5 { 7.0 } else { waves(f) })
            .collect();
        let mut r = reading(0.0);
        r.resonances_appeared.push(ResonanceAppeared {
            f_hz: 90.0,
            damping_ratio: None,
        });
        let with = |reading: &Reading, errors: &[f64], after: &[f64]| {
            let (small, large) = sizes(errors);
            judge(
                &Step {
                    first: true,
                    band: (1, LINES + 1),
                    df_hz: 1.0,
                    frame: 2 * LINES,
                    controls: 1,
                    error_db: errors,
                    scatter_db: &vec![0.0; errors.len()],
                    size: (&small, &large),
                    reading,
                    resonances: &mode(),
                    narrowest: &mode(),
                    last_way: &[],
                    coherence: (&[0.99], after),
                    within: None,
                },
                &VerdictBands::default(),
            )
        };
        let v = with(&r, &errors, &[0.99]);
        assert_eq!(v.reasons, vec![Reason::ResonanceAppeared { f_hz: 90.0 }]);
        // The peak finder listed one more where the response is as it was.
        let v = with(&r, &flat, &[0.99]);
        assert_eq!(v.verdict, Verdict::Smooth, "{v:?}");
        // Coherence is judged however good the prediction was.
        let v = with(&reading(0.0), &vec![0.1; LINES], &[0.6]);
        assert!(
            matches!(v.reasons[..], [Reason::CoherenceDropped { .. }]),
            "{v:?}"
        );
        assert_eq!(v.verdict, Verdict::Abrupt);
    }
}
