//! The error spread and the share of the envelope inside its lines: what they draw
//! is what the envelope abort judges, computed here again from the run's response,
//! reference and tolerances.
//!
//! The runs are on the 4 x 4 modal plant to a reference it can reach, with alarm
//! lines 0.1 dB and abort lines 0.25 dB about the reference: close enough that the
//! estimate's scatter puts some lines outside them and leaves most inside.
mod common;

use common::*;
use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_mimo_random::{MimoConfig, MimoQuantity, MimoRandomService, MimoState, Series};

const ALARM_DB: f64 = 0.1;
const ABORT_DB: f64 = 0.25;

fn run(bands: Option<usize>, tag: &str) -> (MimoRandomService, Grid) {
    run_notched(bands, None, tag)
}

/// [`run`] with the reference zero on the lines `notch` names, `[from, to)`.
fn run_notched(
    bands: Option<usize>,
    notch: Option<(usize, usize)>,
    tag: &str,
) -> (MimoRandomService, Grid) {
    run_limited(bands, notch, &[1.0; 4], &[1.0; 4], tag)
}

/// [`run_notched`] with each control's own limits: `above` and `below` scale the
/// alarm and abort limits, dB, over and under its reference.
fn run_limited(
    bands: Option<usize>,
    notch: Option<(usize, usize)>,
    above: &[f64; 4],
    below: &[f64; 4],
    tag: &str,
) -> (MimoRandomService, Grid) {
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table): (MimoConfig, _) = physical_config(&p, &grid, 0.5);
    if let Some((from, to)) = notch {
        let factors: Vec<f64> = (0..cfg.reference.sdm.lines())
            .map(|l| if (from..to).contains(&l) { 0.0 } else { 1.0 })
            .collect();
        cfg.reference
            .sdm
            .scale_lines(&factors)
            .expect("one factor a line");
    }
    let mut tol = tolerances(&cfg.reference.sdm, &grid, ALARM_DB, ABORT_DB);
    let (lo, hi) = grid.band();
    for l in lo..hi {
        for i in 0..4 {
            let p = cfg.reference.sdm.get(l, i, i).re;
            let at = |by: f64| p * 10f64.powf(by / 10.0);
            let k = l * 4 + i;
            tol.alarm_upper[k] = at(ALARM_DB * above[i]);
            tol.alarm_lower[k] = at(-ALARM_DB * below[i]);
            tol.abort_upper[k] = at(ABORT_DB * above[i]);
            tol.abort_lower[k] = at(-ABORT_DB * below[i]);
        }
    }
    cfg.reference.tolerances = tol;
    cfg.protections.envelope_abort_percent = Some(100.0);
    cfg.protections.envelope_bands = bands;
    let mut svc = service(cfg, table, &p, &grid, tag);
    let st = svc.run_auto(0).expect("the run engages");
    assert_eq!(st, MimoState::Engaged, "{:?}", svc.log().events());
    while svc.state().is_running() && svc.loop_count() < 24 {
        svc.loop_tick().expect("a loop");
    }
    assert!(svc.state().is_running(), "{:?}", svc.trip());
    (svc, grid)
}

fn trace<'a>(s: &'a Series, label: &str) -> &'a [f64] {
    &s.traces.iter().find(|t| t.label == label).expect(label).y
}

fn db(x: f64) -> f64 {
    10.0 * x.log10()
}

/// Each control's error on line `l`, dB, from the run's own response and reference.
fn errors_at(svc: &MimoRandomService, l: usize) -> Vec<f64> {
    let snap = svc.quantity_snapshot();
    let r = snap.response_full().expect("a judged loop");
    let g = snap.reference();
    (0..g.n())
        .map(|i| db(r.get(l, i, i).re / g.get(l, i, i).re))
        .collect()
}

/// Mutation: take the spread's lowest, median or highest from the wrong end of the
/// sorted errors, or the median of an even count from one side, in `error_spread`.
#[test]
fn on_lines_the_spread_is_each_lines_lowest_median_and_highest_control_error() {
    let (svc, grid) = run(None, "spread-lines");
    let s = svc
        .quantity(&MimoQuantity::ErrorSpread)
        .expect("a spread after a judged loop");
    let (lo, hi) = grid.band();
    assert_eq!(s.x.len(), hi - lo, "one column per line judged");
    assert_eq!(s.unit, "dB");
    // each line flat across its own bin
    assert_eq!(s.edges.len(), s.x.len() + 1);
    for (k, l) in (lo..=hi).enumerate() {
        assert!(
            (s.edges[k] - (l as f64 - 0.5) * grid.df()).abs() < 1e-9,
            "edge {k}"
        );
    }
    for (k, l) in (lo..hi).enumerate() {
        assert!((s.x[k] - l as f64 * grid.df()).abs() < 1e-9);
        let mut e = errors_at(&svc, l);
        e.sort_by(f64::total_cmp);
        // four controls: the median is the mean of the middle two
        assert_eq!(e.len(), 4);
        let median = 0.5 * (e[1] + e[2]);
        assert!((trace(&s, "lowest")[k] - e[0]).abs() < 1e-9, "line {l}");
        assert!((trace(&s, "median")[k] - median).abs() < 1e-9, "line {l}");
        assert!((trace(&s, "highest")[k] - e[3]).abs() < 1e-9, "line {l}");
        assert!((trace(&s, "alarm upper")[k] - ALARM_DB).abs() < 1e-9);
        assert!((trace(&s, "alarm lower")[k] + ALARM_DB).abs() < 1e-9);
        assert!((trace(&s, "abort upper")[k] - ABORT_DB).abs() < 1e-9);
        assert!((trace(&s, "abort lower")[k] + ABORT_DB).abs() < 1e-9);
        // every control's limits the same: out is past the drawn lines
        assert_eq!(
            trace(&s, "over own abort")[k],
            f64::from(u8::from(e[3] > ABORT_DB))
        );
        assert_eq!(
            trace(&s, "under own abort")[k],
            f64::from(u8::from(e[0] < -ABORT_DB))
        );
        assert_eq!(trace(&s, "limits differ")[k], 0.0);
    }
    let spread: f64 = (0..s.x.len())
        .map(|k| trace(&s, "highest")[k] - trace(&s, "lowest")[k])
        .sum();
    assert!(spread > 0.0, "the controls' errors differ somewhere");
}

/// Controls with limits of their own: the lines drawn are the tightest on each side, and
/// a line is marked out where some control is past its own abort line, which a control
/// past the drawn line need not be.
///
/// Mutation: take the loosest control's limit, or one control's for both sides, judge
/// the controls against the drawn lines, or never say the limits differ, in
/// `error_spread`.
#[test]
fn the_limits_drawn_are_the_tightest_controls_on_each_side() {
    let (above, below) = ([3.0, 1.0, 2.0, 4.0], [2.0, 4.0, 3.0, 1.5]);
    let (svc, grid) = run_limited(None, None, &above, &below, "spread-tightest");
    let s = svc.quantity(&MimoQuantity::ErrorSpread).expect("a spread");
    for k in 0..s.x.len() {
        for (label, want) in [
            ("alarm upper", ALARM_DB),
            ("alarm lower", -1.5 * ALARM_DB),
            ("abort upper", ABORT_DB),
            ("abort lower", -1.5 * ABORT_DB),
        ] {
            let got = trace(&s, label)[k];
            assert!((got - want).abs() < 1e-9, "{label}, column {k}: {got}");
        }
    }
    let (lo, _) = grid.band();
    let (mut past_drawn_only, mut out) = (0, 0);
    for k in 0..s.x.len() {
        let e = errors_at(&svc, lo + k);
        let own_over = (0..4).any(|i| e[i] > ABORT_DB * above[i]);
        let own_under = (0..4).any(|i| e[i] < -ABORT_DB * below[i]);
        assert_eq!(
            trace(&s, "over own abort")[k],
            f64::from(u8::from(own_over)),
            "column {k}: {e:?}"
        );
        assert_eq!(
            trace(&s, "under own abort")[k],
            f64::from(u8::from(own_under)),
            "column {k}: {e:?}"
        );
        assert_eq!(trace(&s, "limits differ")[k], 1.0);
        let drawn = trace(&s, "highest")[k] > ABORT_DB || trace(&s, "lowest")[k] < -1.5 * ABORT_DB;
        past_drawn_only += usize::from(drawn && !own_over && !own_under);
        out += usize::from(own_over || own_under);
    }
    // the run has lines of both kinds, so the flags are not read off the drawn lines
    assert!(
        past_drawn_only > 0 && out > 0,
        "{past_drawn_only} past the drawn lines only, {out} out"
    );
}

/// Mutation: judge the spread line by line whatever `envelope_bands` says.
#[test]
fn on_bands_the_spread_has_a_column_per_band_from_the_bands_mean_response() {
    let (svc, grid) = run(Some(3), "spread-bands");
    let s = svc.quantity(&MimoQuantity::ErrorSpread).expect("a spread");
    let (lo, hi) = grid.band();
    assert!(
        s.x.len() > 1 && s.x.len() < hi - lo,
        "{} bands of {} lines",
        s.x.len(),
        hi - lo
    );
    assert!(s.x.windows(2).all(|w| w[0] < w[1]));
    // each band flat across its own lines, from the first line's lower edge to the last's
    // upper edge: the bands meet, cover the lines judged, and widen with frequency
    let df = grid.df();
    assert_eq!(s.edges.len(), s.x.len() + 1);
    assert!((s.edges[0] - (lo as f64 - 0.5) * df).abs() < 1e-9);
    assert!((s.edges[s.x.len()] - (hi as f64 - 0.5) * df).abs() < 1e-9);
    for k in 0..s.x.len() {
        assert!(s.edges[k] < s.x[k] && s.x[k] < s.edges[k + 1], "band {k}");
        let lines = (s.edges[k + 1] - s.edges[k]) / df;
        assert!(
            (lines - lines.round()).abs() < 1e-9,
            "band {k} is whole lines"
        );
    }
    let width = |k: usize| s.edges[k + 1] - s.edges[k];
    assert!(width(s.x.len() - 1) > 2.0 * width(0), "octave bands widen");
    for k in 0..s.x.len() {
        let (l, m, h) = (
            trace(&s, "lowest")[k],
            trace(&s, "median")[k],
            trace(&s, "highest")[k],
        );
        assert!(l <= m && m <= h, "band {k}: {l} {m} {h}");
    }
}

/// Mutation: let a step run on over the lines between two groups, or drop the gap's column,
/// in `error_spread`.
#[test]
fn lines_with_nothing_to_judge_are_a_gap_not_a_step() {
    let grid = Grid::standard();
    let (lo, hi) = grid.band();
    let mid = (lo + hi) / 2;
    let notch = (mid, mid + 5);
    let (svc, _) = run_notched(None, Some(notch), "spread-notch");
    let s = svc.quantity(&MimoQuantity::ErrorSpread).expect("a spread");
    let df = grid.df();
    assert_eq!(s.edges.len(), s.x.len() + 1);
    // one gap column across the five notched lines, every trace NaN on it
    let gap: Vec<usize> = (0..s.x.len())
        .filter(|&k| trace(&s, "median")[k].is_nan())
        .collect();
    assert_eq!(gap.len(), 1, "{gap:?}");
    let k = gap[0];
    assert!((s.edges[k] - (notch.0 as f64 - 0.5) * df).abs() < 1e-9);
    assert!((s.edges[k + 1] - (notch.1 as f64 - 0.5) * df).abs() < 1e-9);
    for t in &s.traces {
        assert!(t.y[k].is_nan(), "{} across the gap", t.label);
    }
    // the lines either side are judged as before, one column each
    assert_eq!(s.x.len(), hi - lo - 5 + 1);
}

/// Mutation: count the share outside from the alarm counts where the abort counts are
/// meant, drop the clamp, or pick the control with the fewest lines out as the
/// nearest to its abort, in `tolerance_loop`.
#[test]
fn the_share_outside_is_what_the_last_judged_loop_counted() {
    let (svc, grid) = run(None, "outside");
    let s = svc
        .quantity(&MimoQuantity::OutOfTolerance)
        .expect("a history");
    assert_eq!(s.unit, "%");
    assert!(s.x.len() >= 5, "{} judged loops", s.x.len());
    assert!(
        s.x.windows(2).all(|w| w[0] < w[1]),
        "run time rises loop by loop"
    );
    for t in &s.traces {
        assert!(
            t.y.iter().all(|v| (0.0..=100.0).contains(v)),
            "{}: {:?}",
            t.label,
            t.y
        );
    }

    let (lo, hi) = grid.band();
    let per_control: Vec<(usize, usize)> = (0..4)
        .map(|i| {
            let (mut alarm, mut abort) = (0, 0);
            for l in lo..hi {
                let e = errors_at(&svc, l)[i];
                if e.abs() > ALARM_DB {
                    alarm += 1;
                }
                if e.abs() > ABORT_DB {
                    abort += 1;
                }
            }
            (alarm, abort)
        })
        .collect();
    let judged = (hi - lo) as f64;
    let last = |label: &str| *trace(&s, label).last().unwrap();
    let alarm: usize = per_control.iter().map(|c| c.0).sum();
    let abort: usize = per_control.iter().map(|c| c.1).sum();
    let worst = per_control.iter().map(|c| c.1).max().unwrap();
    assert!((last("outside alarm") - 100.0 * alarm as f64 / (4.0 * judged)).abs() < 1e-9);
    assert!((last("outside abort") - 100.0 * abort as f64 / (4.0 * judged)).abs() < 1e-9);
    assert!((last("worst outside abort") - 100.0 * worst as f64 / judged).abs() < 1e-9);
    // at 100 % the abort trips only with every line out
    assert_eq!(last("trip"), 100.0);
    assert!(
        alarm > 0 && alarm < 4 * (hi - lo),
        "the test sits between all in and all out: {alarm}"
    );
    assert!(
        abort > 0 && abort < alarm,
        "some lines past abort, fewer than past alarm: {abort} of {alarm}"
    );
}
