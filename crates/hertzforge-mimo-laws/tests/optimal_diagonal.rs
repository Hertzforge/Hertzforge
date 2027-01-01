//! The optimal diagonal law in the loop: which ranges go to the Broyden congruence law and when
//! they come back, what the handoff corrects, and what the time limit leaves.

mod common;

use common::*;
use hertzforge_mimo_laws::{
    with_threads, BroydenCongruenceLaw, BuiltinMimo, BuiltinMimoLaw, OptimalDiagonalLaw, ParamVal,
};
use hertzforge_sdm::law::{DiagnosticData, MimoControlLaw, MimoLoopOutputs};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;

const LINES: usize = 256;
const BAND: (usize, usize) = (32, 224);
const DOF: f64 = 128.0;

/// A plant with a specification it can reach, the estimate equal to it.
fn reachable(seed: u64, nc: usize, nd: usize) -> Synthetic {
    let plant = well_conditioned(seed, nc, nd, LINES);
    let reference = reachable_reference(&plant, seed, BAND);
    run_on(seed, plant.clone(), plant, reference, BAND, 0.0)
}

fn law(s: &Synthetic, given: &[(&str, ParamVal)]) -> OptimalDiagonalLaw {
    OptimalDiagonalLaw::with_params(&s.setup, given).expect("builds")
}

fn off() -> [(&'static str, ParamVal); 1] {
    [("handoff", ParamVal::Toggle(false))]
}

/// The third octave of every in-band line, centered on 1000 Hz, from 0.
fn ranges(s: &Synthetic) -> Vec<usize> {
    let k = |l: usize| (3.0 * (l as f64 * s.setup.df_hz / 1000.0).log2()).round() as i64;
    (BAND.0..BAND.1)
        .map(|l| (k(l) - k(BAND.0)) as usize)
        .collect()
}

/// A law that is told the error of each range, whatever it drives.
struct Told {
    s: Synthetic,
    law: OptimalDiagonalLaw,
    of: Vec<usize>,
    last: HermitianStack,
    index: u64,
    dof: f64,
}

impl Told {
    fn new(s: Synthetic, given: &[(&str, ParamVal)]) -> Self {
        let mut law = law(&s, given);
        let last = closed_loop(&mut law, &s, 0).last().clone();
        Told {
            of: ranges(&s),
            law,
            last,
            index: 0,
            dof: DOF,
            s,
        }
    }

    fn ranges(&self) -> usize {
        self.of.last().expect("lines") + 1
    }

    /// One loop with every control of range `k` off by `error(k)` dB beyond the scatter, over the
    /// specification or, where it is negative, under it.
    fn tell(&mut self, error: impl Fn(usize) -> f64) -> (MimoLoopOutputs, Vec<bool>) {
        self.index += 1;
        let scatter = (10.0 / 10f64.ln()).powi(2) / (self.dof / 2.0);
        let nc = self.s.setup.controls;
        let mut y = HermitianStack::zeros(LINES, nc);
        for (i, &k) in self.of.iter().enumerate() {
            let line = BAND.0 + i;
            let e = error(k);
            let g = 10f64.powf((e.powi(2) + scatter).sqrt().copysign(e) / 10.0);
            for c in 0..nc {
                y.set(line, c, c, self.s.setup.reference.get(line, c, c) * g);
            }
        }
        let csd = cross(&self.s.plant, &self.last);
        let needs = self.law.needs().to_vec();
        let mut inputs = self.s.inputs(&y, &self.last, &csd, self.index, &needs);
        inputs.response_dof = self.dof;
        let out = self.law.iterate(&inputs).expect("a drive");
        self.last = out.drive.clone();
        let on = per_line(&out, "with_broyden");
        let mut has = vec![false; self.ranges()];
        for (i, &k) in self.of.iter().enumerate() {
            has[k] = on[BAND.0 + i] == 1.0;
        }
        (out, has)
    }
}

fn per_line(out: &MimoLoopOutputs, key: &str) -> Vec<f64> {
    match out
        .diagnostics
        .iter()
        .find(|d| d.key == key)
        .map(|d| &d.data)
    {
        Some(DiagnosticData::PerLine(v)) => v.clone(),
        other => panic!("{key}: {other:?}"),
    }
}

fn scalar(out: &MimoLoopOutputs, key: &str) -> f64 {
    match out
        .diagnostics
        .iter()
        .find(|d| d.key == key)
        .map(|d| &d.data)
    {
        Some(DiagnosticData::Scalar(v)) => *v,
        other => panic!("{key}: {other:?}"),
    }
}

/// The largest correlation of any two drives on any line, and the fewest watts of drive.
fn limits(d: &HermitianStack) -> (f64, f64) {
    let (mut worst, mut least) = (0.0f64, f64::INFINITY);
    for line in BAND.0..BAND.1 {
        least = least.min(d.trace(line));
        for i in 0..d.n() {
            for j in i + 1..d.n() {
                let k = (d.get(line, i, i).re * d.get(line, j, j).re).sqrt();
                worst = worst.max(d.get(line, i, j).norm() / k);
            }
        }
    }
    (worst, least)
}

fn rms_db(s: &Synthetic, d: &HermitianStack) -> f64 {
    let y = congruence(&s.plant, d);
    let (mut sum, mut n) = (0.0, 0.0);
    for line in BAND.0..BAND.1 {
        for c in 0..s.setup.controls {
            let e = 10.0 * (y.get(line, c, c).re / s.setup.reference.get(line, c, c).re).log10();
            sum += e * e;
            n += 1.0;
        }
    }
    (sum / n).sqrt()
}

#[test]
fn only_a_range_that_has_stopped_improving_and_is_still_large_is_handed_over() {
    let mut t = Told::new(reachable(1, 6, 3), &[]);
    assert!(t.ranges() >= 5);
    // Range 0 improves, 1 is stuck, 2 is stuck and small, 3 improves by less than counts.
    let error = |k: usize, l: i32| match k {
        0 => 5.0 * 0.95f64.powi(l),
        1 => 3.0,
        3 => 3.0 * 0.999f64.powi(l),
        _ => 0.9,
    };
    for l in 0..19 {
        let (out, has) = t.tell(|k| error(k, l));
        assert!(!has.contains(&true), "loop {l}: {has:?}");
        let e = per_line(&out, "range_error_db");
        for (i, &k) in t.of.iter().enumerate() {
            assert!((e[BAND.0 + i] - error(k, l)).abs() < 1e-9, "{k}");
        }
    }
    let (out, has) = t.tell(|k| error(k, 19));
    let want: Vec<bool> = (0..has.len()).map(|k| k == 1 || k == 3).collect();
    assert_eq!(has, want);
    assert_eq!(scalar(&out, "ranges_with_broyden"), 2.0);
}

/// The level goes up in steps with no ramp, which a law cannot see, on a structure whose error
/// rises with level and then falls as the frequency response is measured again.
#[test]
fn an_error_that_rose_and_is_falling_again_has_not_stopped_improving() {
    let mut t = Told::new(reachable(11, 6, 3), &[]);
    let error = |l: i32| {
        if l < 6 {
            1.5 + 0.6 * l as f64
        } else {
            5.0 * 0.98f64.powi(l - 6)
        }
    };
    for l in 0..45 {
        let (_, has) = t.tell(|_| error(l));
        assert!(!has.contains(&true), "loop {l}");
    }
    let last = error(44);
    // Once it is level, it goes over when the ten loops before the last ten are level too.
    let handed = (0..30).position(|_| !t.tell(|_| last).1.contains(&false));
    assert!(handed.is_some_and(|l| (14..20).contains(&l)), "{handed:?}");
}

#[test]
fn a_range_that_gets_worse_comes_back_and_stays_until_the_level_changes() {
    let mut t = Told::new(reachable(2, 6, 3), &[]);
    let n = t.ranges();
    for _ in 0..20 {
        t.tell(|_| 3.0);
    }
    // 4 percent worse is not enough; 10 percent is.
    let worse = |k: usize| [3.3, 3.12][k.min(1)];
    for l in 0..10 {
        let (_, has) = t.tell(worse);
        assert_eq!(
            has,
            (0..n).map(|k| k > 0 || l < 9).collect::<Vec<_>>(),
            "loop {l}"
        );
    }
    for _ in 0..40 {
        let (out, has) = t.tell(worse);
        assert!(!has[0] && has[1..].iter().all(|h| *h));
        assert_eq!(scalar(&out, "ranges_returned"), 1.0);
    }
    // Loops the law was not called for: the level moved.
    t.index += 2;
    assert!(!t.tell(|_| 3.0).1.contains(&true));
    for _ in 0..18 {
        assert!(!t.tell(|_| 3.0).1.contains(&true));
    }
    assert!(
        !t.tell(|_| 3.0).1.contains(&false),
        "handed over again, the first range too"
    );
    // Averages started again, and each loop on which they are still filling: the same.
    for quarter in 1..=4 {
        t.dof = DOF * quarter as f64 / 4.0;
        assert!(!t.tell(|_| 3.0).1.contains(&true));
    }
    for _ in 0..18 {
        assert!(!t.tell(|_| 3.0).1.contains(&true));
    }
    assert!(!t.tell(|_| 3.0).1.contains(&false));
}

/// Over the specification or under it, coming closer or not: what counts is that the last ten loops
/// were further off than before the handoff.
#[test]
fn a_range_that_is_further_off_comes_back_on_whichever_side_it_is() {
    let mut t = Told::new(reachable(14, 6, 3), &[]);
    for _ in 0..20 {
        t.tell(|_| 3.0);
    }
    let error = |k: usize, l: i32| match k {
        0 => 2.5,
        1 => -2.5,
        2 => 9.0 * 0.93f64.powi(l),
        3 => -4.0,
        _ => 4.0,
    };
    for l in 0..30 {
        let (out, has) = t.tell(|k| error(k, l));
        for (k, has) in has.iter().enumerate() {
            assert_eq!(*has, k < 2 || l < 9, "loop {l}, range {k}");
        }
        let returned = if l < 9 { 0 } else { t.ranges() - 2 };
        assert_eq!(scalar(&out, "ranges_returned"), returned as f64);
    }
}

#[test]
fn a_station_that_is_always_behind_does_not_look_like_a_change_of_level() {
    let mut t = Told::new(reachable(3, 6, 3), &[]);
    for _ in 0..19 {
        t.index += 2;
        t.tell(|_| 3.0);
    }
    t.index += 2;
    assert!(!t.tell(|_| 3.0).1.contains(&false));
}

#[test]
fn the_error_leaves_out_what_the_averages_scatter_and_controls_that_measure_nothing() {
    let s = reachable(4, 6, 3);
    let mut law = law(&s, &[]);
    let last = closed_loop(&mut law, &s, 0).last().clone();
    let mut rng = Rng::new(9);
    let mut y = HermitianStack::zeros(LINES, 6);
    for line in BAND.0..BAND.1 {
        for c in 0..6usize {
            // 64 averages of a response that is exactly right.
            let g = (0..64).map(|_| rng.cnormal().norm_sqr()).sum::<f64>() / 64.0;
            let g = [g, 0.0, f64::NAN][c.saturating_sub(3)];
            y.set(line, c, c, s.setup.reference.get(line, c, c) * g);
        }
    }
    let csd = cross(&s.plant, &last);
    let needs = law.needs().to_vec();
    let mut inputs = s.inputs(&y, &last, &csd, 1, &needs);
    inputs.response_dof = 128.0;
    let out = law.iterate(&inputs).expect("a drive");
    // The scatter alone is 0.54 dB. The last range has the most lines.
    let e = per_line(&out, "range_error_db")[BAND.1 - 1];
    assert!(e < 0.25, "{e} dB");
    // An error of 2 dB is read as one, whatever the dead controls hold.
    y.scale_lines(&vec![10f64.powf(0.2); LINES])
        .expect("scales");
    let mut inputs = s.inputs(&y, &last, &csd, 2, &needs);
    inputs.response_dof = 128.0;
    let out = law.iterate(&inputs).expect("a drive");
    let e = per_line(&out, "range_error_db")[BAND.1 - 1];
    assert!((e - 2.0).abs() < 0.2, "{e} dB");
    assert!(out.drive.is_finite());
}

#[test]
fn the_handoff_corrects_an_frf_that_is_wrong_and_without_it_the_drive_is_held() {
    let mut s = reachable(5, 8, 3);
    // The structure answers a third as strongly in two controls as the estimate says.
    let (lines, nc, nd) = s.plant.dims();
    for line in 0..lines {
        for c in 0..2 {
            for d in 0..nd {
                let v = s.plant.get(line, c, d);
                s.plant.set(line, c, d, v * 0.3);
            }
        }
    }
    assert_eq!(nc, 8);
    let on = closed_loop(&mut law(&s, &[]), &s, 80);
    let off = closed_loop(&mut law(&s, &off()), &s, 80);
    let (first, with, without) = (
        rms_db(&s, &on.outputs[0].drive),
        rms_db(&s, on.last()),
        rms_db(&s, off.last()),
    );
    println!("first drive {first:.2} dB, with the handoff {with:.2} dB, without {without:.2} dB");
    assert!(with < 0.8 * first);
    assert!((without - first).abs() < 0.01);
    // The frequency response is held, so once solved nothing is left to do.
    assert!(off.per_line(80, "solver_steps").iter().all(|n| *n == 0.0));
    assert_eq!(off.scalar(80, "ranges_with_broyden"), 0.0);
    // No drive played passes the limit, with the handoff on or off.
    for run in [&on, &off] {
        for d in run.drives() {
            assert!(limits(d).0 <= 0.95 + 1e-12 && limits(d).1 > 0.0);
        }
    }
}

#[test]
fn the_settings_do_what_they_say() {
    let s = reachable(6, 8, 4);
    let power = |given: &[(&str, ParamVal)]| {
        let run = closed_loop(&mut law(&s, given), &s, 0);
        let p: f64 = (BAND.0..BAND.1).map(|l| run.last().trace(l)).sum();
        (p, limits(run.last()).0)
    };
    let price = |v: f64| power(&[("drive_price", ParamVal::Number(v))]).0;
    assert!(price(100.0) < 0.95 * price(1.0));
    for c in [0.5, 0.8, 1.0] {
        let got = power(&[
            ("max_drive_coherence", ParamVal::Number(c)),
            ("drive_price", ParamVal::Number(0.001)),
        ]);
        assert!(got.1 <= c, "{c}: {got:?}");
        assert!(c == 1.0 || got.1 > 0.9 * c, "{c}: {got:?}");
    }
}

/// A clock that moves a second each time it is read.
fn ticking() -> Arc<dyn Fn() -> f64 + Send + Sync> {
    let n = AtomicU64::new(0);
    Arc::new(move || n.fetch_add(1, Ordering::Relaxed) as f64)
}

#[test]
fn stopped_by_the_time_limit_every_line_still_has_a_drive_that_may_be_played() {
    let mut s = reachable(7, 8, 4);
    let seconds = Duration::from_secs;
    with_threads(1, || {
        // The clock is read before every step, so a call has time for about 50 steps.
        let mut law = law(&s, &off()).timed_by(ticking(), seconds(100), seconds(200));
        let run = closed_loop(&mut law, &s, 0);
        let inband = (BAND.1 - BAND.0) as f64;
        let short = run.scalar(0, "lines_cut_short");
        assert!(short > 0.5 * inband && short < inband, "{short}");
        // Half of the 200 seconds, and a reading of the clock for each step and each line.
        let steps: f64 = run.per_line(0, "solver_steps").iter().sum();
        assert!(steps > 80.0 && steps <= 100.0, "{steps}");
        let mut last = run.last().clone();
        let mut solved = [false; LINES];
        for l in 1..=30u64 {
            assert!(limits(&last).0 <= 0.95 && limits(&last).1 > 0.0, "loop {l}");
            // A new estimate every loop, so there is always something to solve.
            s.frf = perturbed(&s.plant, l, 0.02);
            let y = s.respond(&last, l);
            let csd = cross(&s.plant, &last);
            let needs = law.needs().to_vec();
            let out = law
                .iterate(&s.inputs(&y, &last, &csd, l, &needs))
                .expect("a drive");
            assert!(scalar(&out, "lines_cut_short") > 0.0);
            assert_eq!(scalar(&out, "loops_cut_short"), (l + 1) as f64);
            for (d, n) in solved.iter_mut().zip(per_line(&out, "solver_steps")) {
                *d |= n > 0.0;
            }
            last = out.drive;
        }
        // The lines left out one loop go first on the next, so none is left out for good.
        assert!(solved[BAND.0..BAND.1].iter().all(|d| *d));
    });
}

#[test]
fn a_run_with_time_to_spare_is_the_run_without_a_limit_and_reports_no_stop() {
    let mut s = reachable(8, 8, 4);
    s.frf = perturbed(&s.plant, 8, 0.1);
    let free = closed_loop(&mut law(&s, &[]), &s, 25);
    let minute = Duration::from_secs(60);
    let held = closed_loop(&mut law(&s, &[]).within(minute, minute), &s, 25);
    assert_eq!(free.last().data(), held.last().data());
    assert_eq!(held.scalar(25, "loops_cut_short"), 0.0);
}

#[test]
fn the_controllers_budget_reaches_the_law_through_the_catalog() {
    let s = reachable(9, 6, 3);
    let id = BuiltinMimo::OptimalDiagonal;
    let params = id.spec().resolve(&[]).expect("defaults");
    let none = Duration::ZERO;
    let mut law = id
        .build_within(&s.setup, &params, none, none)
        .expect("builds");
    let run = closed_loop(law.as_mut(), &s, 1);
    for l in 0..2 {
        assert_eq!(run.scalar(l, "lines_cut_short"), (BAND.1 - BAND.0) as f64);
    }
    assert!(limits(run.last()).1 > 0.0);
    // A law with no limit of its own is the same however little time it has.
    let id = BuiltinMimo::PseudoInverse;
    let params = id.spec().resolve(&[]).expect("defaults");
    let mut a = id
        .build_within(&s.setup, &params, none, none)
        .expect("builds");
    let mut b = id.build(&s.setup, &params).expect("builds");
    let (a, b) = (
        closed_loop(a.as_mut(), &s, 2),
        closed_loop(b.as_mut(), &s, 2),
    );
    assert_eq!(a.last().data(), b.last().data());
}

#[test]
fn a_line_with_no_specification_gets_no_drive_and_bad_inputs_are_refused() {
    let mut s = reachable(10, 6, 3);
    for c in 0..6 {
        for d in c..6 {
            s.setup.reference.set(100, c, d, C64::new(0.0, 0.0));
        }
    }
    let run = closed_loop(&mut law(&s, &[]), &s, 25);
    for d in run.drives() {
        assert_eq!(d.trace(100), 0.0);
        assert!(d.trace(99) > 0.0);
    }
    let needs = law(&s, &[]).needs().to_vec();
    let (y, last) = (s.sysid_response.clone(), s.sysid_drive.clone());
    let csd = cross(&s.plant, &last);
    let refused = |s: &Synthetic, l: u64, y: &HermitianStack| {
        let mut law = law(s, &off());
        if l == 0 {
            law.seed(&s.inputs(y, &last, &csd, 0, &needs))
                .unwrap_err()
                .0
        } else {
            law.iterate(&s.inputs(y, &last, &csd, l, &needs))
                .unwrap_err()
                .0
        }
    };
    assert!(refused(&s, 1, &y).contains("before seed"));
    assert!(refused(&s, 0, &HermitianStack::zeros(LINES, 2)).contains("the response is"));
    s.frf.set(50, 0, 0, C64::new(f64::NAN, 0.0));
    assert!(refused(&s, 0, &y).contains("not finite"));
}

#[test]
fn the_second_handoff_of_a_range_keeps_nothing_from_the_first() {
    let mut t = Told::new(reachable(12, 6, 3), &[]);
    let right = t.s.frf.clone();
    // Another estimate every loop, so no two solves are alike. The level changes after the
    // first pass; the second is given the same as the first.
    let pass = |t: &mut Told| {
        let mut after = Vec::new();
        for l in 0..24 {
            t.s.frf = perturbed(&right, 100 + l, 0.05);
            let (out, has) = t.tell(|_| 3.0);
            assert_eq!(has.contains(&true), l >= 19);
            if l >= 19 {
                after.push(out.drive);
            }
        }
        after
    };
    let first = pass(&mut t);
    t.index += 5;
    let second = pass(&mut t);
    // What the solves start from differs, so they agree to the solver's tolerance.
    for (a, b) in first.iter().zip(&second) {
        for line in BAND.0..BAND.1 {
            let rel = line_rel(a, b, line);
            assert!(rel < 1e-2, "line {line}: {rel:e}");
        }
    }
}

#[test]
fn broyden_goes_on_from_the_drives_averaged_before_the_handoff() {
    let mut t = Told::new(reachable(13, 6, 3), &[]);
    let right = t.s.frf.clone();
    let mut solves = Vec::new();
    for l in 0..22 {
        t.s.frf = perturbed(&right, 200 + l, 0.05);
        let (out, has) = t.tell(|_| 3.0);
        assert!(has.iter().all(|h| *h == (l >= 19)), "loop {l}: {has:?}");
        if l < 19 {
            solves.push(out.drive);
            continue;
        }
        // The Broyden law changes gains and phases, never a coherence.
        let mut total = vec![C64::new(0.0, 0.0); solves[0].data().len()];
        for d in &solves[solves.len() - 10..] {
            total.iter_mut().zip(d.data()).for_each(|(t, v)| *t += v);
        }
        let total = HermitianStack::from_packed(LINES, 3, total).unwrap();
        let coherence = |g: &HermitianStack, line: usize, j: usize| {
            let i = (j + 1) % 3;
            g.get(line, i, j).norm_sqr() / (g.get(line, i, i).re * g.get(line, j, j).re)
        };
        for k in 0..3 * (BAND.1 - BAND.0) {
            let (line, j) = (BAND.0 + k / 3, k % 3);
            let (is, was) = (coherence(&out.drive, line, j), coherence(&total, line, j));
            assert!(
                (is - was).abs() < 1e-9,
                "line {line}, drive {j}: {is}, {was}"
            );
        }
    }
}

/// A structure whose resonances fall and whose damping rises as it moves more.
struct Softening {
    seed: u64,
    size: (usize, usize),
    at_hz: Vec<f64>,
    shape: Vec<f64>,
    /// The mean square motion of each mode at which half of the fall has come.
    half: Vec<f64>,
}

impl Softening {
    const MODES: usize = 12;
    /// The most any resonance falls.
    const FALL: f64 = 0.2;
    const DF: f64 = 2.5;

    fn new(seed: u64, size: (usize, usize)) -> Self {
        let mut rng = Rng::new(seed);
        let n = Self::MODES;
        Softening {
            seed,
            size,
            at_hz: (0..n)
                .map(|m| 95.0 * 6.0f64.powf((m as f64 + 0.5 * rng.uniform()) / n as f64))
                .collect(),
            shape: (0..n * (size.0 + size.1)).map(|_| rng.normal()).collect(),
            half: vec![f64::INFINITY; n],
        }
    }

    /// Each mode's receptance at `hz` and its shape, with the modes moved by `moved` (0 to 1).
    fn mode(&self, m: usize, hz: f64, moved: &[f64]) -> (C64, &[f64]) {
        let r = hz / (self.at_hz[m] * (1.0 - Self::FALL * moved[m]));
        let damping = 0.02 * (1.0 + moved[m]);
        let n = self.size.0 + self.size.1;
        let q = C64::new(r * r, 0.0) / C64::new(1.0 - r * r, 2.0 * damping * r);
        (q, &self.shape[m * n..(m + 1) * n])
    }

    fn plant(&self, moved: &[f64]) -> MatrixStack {
        let (nc, nd) = self.size;
        let mut h = MatrixStack::zeros(LINES, nc, nd);
        for line in 0..LINES {
            for m in 0..Self::MODES {
                let (q, shape) = self.mode(m, line as f64 * Self::DF, moved);
                for c in 0..nc {
                    for d in 0..nd {
                        let rigid = if m == 0 { 0.1 } else { 0.0 };
                        h.set(
                            line,
                            c,
                            d,
                            h.get(line, c, d) + q * shape[c] * shape[nc + d] + rigid,
                        );
                    }
                }
            }
        }
        h
    }

    fn motion(&self, moved: &[f64], drive: &HermitianStack) -> Vec<f64> {
        let (nc, nd) = self.size;
        (0..Self::MODES)
            .map(|m| {
                let mut sum = 0.0;
                for line in BAND.0..BAND.1 {
                    let (q, shape) = self.mode(m, line as f64 * Self::DF, moved);
                    for i in 0..nd {
                        for j in 0..nd {
                            let p = shape[nc + i] * shape[nc + j];
                            sum += q.norm_sqr() * p * drive.get(line, i, j).re;
                        }
                    }
                }
                sum
            })
            .collect()
    }

    /// Let the modes come to rest where `drive` takes them.
    fn settle(&self, moved: &mut [f64], drive: &HermitianStack) {
        for _ in 0..12 {
            let motion = self.motion(moved, drive);
            for (v, (a, h)) in moved.iter_mut().zip(motion.iter().zip(&self.half)) {
                *v += 0.4 * (a / (a + h) - *v);
            }
        }
    }

    /// The structure, and a run whose estimate was made at a low level and whose specification is
    /// what equal, uncorrelated drives give with half of the fall.
    fn run(seed: u64, size: (usize, usize)) -> (Self, Synthetic) {
        let mut at = Self::new(seed, size);
        let mut equal = HermitianStack::zeros(LINES, size.1);
        for line in BAND.0..BAND.1 {
            for d in 0..size.1 {
                equal.set(line, d, d, C64::new(1.0, 0.0));
            }
        }
        let moved = [0.5; Self::MODES];
        at.half = at.motion(&moved, &equal);
        let reference = congruence(&at.plant(&moved), &equal);
        let low = at.plant(&[0.0; Self::MODES]);
        let s = run_on(seed, low.clone(), low, reference, BAND, 0.0);
        (at, s)
    }
}

/// What a loop under the controller left: the rms error and the mean level over the specification
/// of the true response, dB, and the ranges returned so far.
type Left = (f64, f64, f64);

/// How the controller averages and calls a law.
#[derive(Clone, Copy, Debug)]
struct Controller {
    /// Loops the average remembers, and the frames of one loop.
    memory: f64,
    frames: usize,
    /// Each drive is heard one loop late. The loop before counts in the average with no call.
    behind: bool,
    /// The level moves before this call: three loops count in the average with no call, then two
    /// settle and the average starts again.
    moves: Option<usize>,
}

const USUAL: Controller = Controller {
    memory: 4.0,
    frames: 32,
    behind: false,
    moves: None,
};

/// A run as the controller makes it, `calls` of the law long. No drive falls by more than 6 dB or
/// rises by more than 3.5 dB in a call.
fn under_the_controller(
    law: &mut dyn MimoControlLaw,
    (at, s): (&Softening, &Synthetic),
    by: Controller,
    calls: usize,
) -> Vec<Left> {
    let (nc, nd) = at.size;
    let needs = law.needs().to_vec();
    let csd = MatrixStack::zeros(LINES, nc, nd);
    let mut rng = Rng::new(at.seed + 400);
    let mut moved = [0.0; Softening::MODES];
    let first = s.inputs(&s.sysid_response, &s.sysid_drive, &csd, 0, &needs);
    let mut played = law.seed(&first).expect("a drive").drive;
    let mut before = played.clone();
    // The loop's index, the loops in the average and the average.
    let (mut index, mut held, mut average) = (0u64, 0u32, vec![0.0; LINES * nc]);
    let mut left = Vec::new();
    for call in 0..calls {
        let moves = by.moves == Some(call);
        let uncalled = if moves { 3 } else { usize::from(by.behind) };
        let (mut square, mut level, mut alpha) = (0.0, 0.0, 1.0);
        for loop_ in 0..=uncalled {
            if moves && loop_ == uncalled {
                (index, held) = (index + 2, 0);
            }
            let drive = if by.behind && loop_ == 0 {
                &before
            } else {
                &played
            };
            at.settle(&mut moved, drive);
            let truth = congruence(&at.plant(&moved), drive);
            (index, held) = (index + 1, held + 1);
            (square, level) = (0.0, 0.0);
            alpha = (2.0 / (by.memory + 1.0)).max(1.0 / f64::from(held));
            for line in BAND.0..BAND.1 {
                for c in 0..nc {
                    let v = truth.get(line, c, c).re;
                    let a = s.setup.reference.get(line, c, c).re;
                    let (e, n) = (10.0 * (v / a).log10(), ((BAND.1 - BAND.0) * nc) as f64);
                    (square, level) = (square + e * e / n, level + e / n);
                    let scatter = (0..by.frames)
                        .map(|_| rng.cnormal().norm_sqr())
                        .sum::<f64>()
                        / by.frames as f64;
                    let y = &mut average[line * nc + c];
                    *y += alpha * (v * scatter - *y);
                }
            }
        }
        let mut y = HermitianStack::zeros(LINES, nc);
        for line in BAND.0..BAND.1 {
            for c in 0..nc {
                y.set(line, c, c, C64::new(average[line * nc + c], 0.0));
            }
        }
        let mut inputs = s.inputs(&y, &played, &csd, index, &needs);
        inputs.response_dof = 2.0 * by.frames as f64 * f64::from(held).min(2.0 / alpha);
        let out = law.iterate(&inputs).expect("a drive");
        let count = |key: &str| {
            let has = out.diagnostics.iter().any(|d| d.key == key);
            if has {
                scalar(&out, key)
            } else {
                0.0
            }
        };
        left.push((square.sqrt(), level, count("ranges_returned")));
        let mut held = vec![1.0; LINES * nd];
        for line in BAND.0..BAND.1 {
            for d in 0..nd {
                let change = out.drive.get(line, d, d).re / played.get(line, d, d).re;
                held[line * nd + d] = change.clamp(10f64.powf(-0.6), 10f64.powf(0.35)) / change;
            }
        }
        before = std::mem::replace(&mut played, out.drive);
        played.diagonal_congruence(&held).expect("sizes");
    }
    left
}

/// The average a law is given still holds the loud drive from before the handoff. Corrected from
/// that, a level that has come down is turned down again on every loop.
#[test]
fn the_level_does_not_fall_away_after_the_handoff() {
    let eight = Controller { frames: 8, ..USUAL };
    let remembers = |memory: f64| Controller { memory, ..USUAL };
    let behind = Controller {
        behind: true,
        ..eight
    };
    let moves = Controller {
        moves: Some(28),
        ..eight
    };
    // Where each drive is heard a loop late, half of what the newest loops measured is of the drive
    // before, and the level falls somewhat.
    for (seed, size, by, low) in [
        (1, (6, 3), USUAL, -1.5),
        (2, (6, 3), USUAL, -1.5),
        (3, (8, 4), USUAL, -1.5),
        (1, (6, 3), remembers(1.0), -1.5),
        (1, (6, 3), remembers(12.0), -1.5),
        (1, (6, 3), eight, -1.5),
        (3, (8, 4), eight, -1.5),
        (1, (6, 3), behind, -2.5),
        (1, (6, 3), moves, -1.5),
    ] {
        let (at, s) = Softening::run(seed, size);
        let run = |law: &mut dyn MimoControlLaw| under_the_controller(law, (&at, &s), by, 90);
        let on = run(&mut law(&s, &[]));
        let solve = run(&mut law(&s, &off()));
        let alone = run(&mut BroydenCongruenceLaw::with_params(&s.setup, &[]).expect("builds"));
        // The handoff is on loop 24 or 33, when the averages have been full for twenty loops.
        let before = on[18].0;
        let worst = on[19..].iter().map(|l| l.0).fold(0.0, f64::max);
        let lowest = on[19..].iter().map(|l| l.1).fold(0.0, f64::min);
        // Twenty loops after the handoff. On the 8 x 4 structure Broyden then slowly takes the top
        // range from 2.8 to 5.2 dB, and it comes back as it should.
        let (end, returned) = (on[89].0, on[if by.memory > 4.0 { 52 } else { 43 }].2);
        println!(
            "{size:?}, seed {seed}, {by:?}: {before:.2} dB before, then at \
             worst {worst:.2} and {lowest:.2} on average, {end:.2} at the end, {returned} returned; \
             solve alone {:.2}, Broyden alone {:.2}",
            solve[89].0, alone[89].0
        );
        assert!(before > 3.0, "{before} dB is nothing to correct");
        assert!(worst < 1.05 * before, "{worst} dB after {before}");
        assert!(lowest > low, "{lowest} dB");
        assert_eq!(returned, 0.0);
        assert!(end < 0.6 * solve[89].0, "{end} dB");
    }
}
