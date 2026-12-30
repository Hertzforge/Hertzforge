//! Law 11: the optimal diagonal law, with its handoff to the Broyden congruence law. It specifies
//! autospectra only.
//!
//! On every line the drive is the one whose predicted response autospectra come closest to the
//! specified ones in the units of the spectrum, among the drives no two of which are more
//! correlated than a limit, with a price on drive power (`level_solve.rs` states and solves the
//! problem). It is solved again on every loop, from the last loop's answer, so it follows the
//! frequency response as the test measures it.
//!
//! That answer is as good as the frequency response it is worked from, and no better: nothing in
//! it reads the measured response. With the handoff on (the default), the frequency ranges where
//! the error has stopped falling and is still large are given to the Broyden congruence law
//! ([`BroydenCongruenceLaw`]), which corrects from what is measured and starts there from the
//! drive the solve reached. With the handoff off and the frequency response held, the law makes no
//! correction during the run.
//!
//! # Credit
//!
//! Both ideas are N. Hunter's: to fit the control autospectra by least squares over the drives
//! that keep their distance from one another, and to hand what is left to the Broyden congruence
//! law, also N. Hunter's. This implementation was written from a statement of the two problems,
//! not from N. Hunter's code. The method of solution and every choice below are Hertzforge's.
//!
//! # Choices This Implementation Makes
//!
//! 1. **A price on drive power** (`drive_price`), so that a weak direction of the structure is not
//!    driven hard for a small gain. It is in units that depend on neither the structure nor the
//!    sensors: 1 weighs the power of equal, uncorrelated drives at the right mean level the same
//!    as a one decibel error of one control.
//! 2. **No correction in the solve.** Dividing the levels asked for by the measured over the
//!    predicted response was tried. It helps where the frequency response is held and right, and
//!    drives a structure whose resonances have moved with level far too hard, since the ratio
//!    follows the moved peaks. The handoff is the correction.
//! 3. **The ranges are third octaves** centered on 1000 Hz. The error of a range is the root mean
//!    square, over its lines and controls, of the measured level over the specified one in
//!    decibels, less what the scatter of the averaged measurement alone would give. A control that
//!    measures zero, or no number, is left out.
//! 4. **When a range is handed over**: when its mean error over the last [`WINDOW`] loops is not
//!    [`GAIN`] under that of the [`WINDOW`] loops before them, nor the later half of those
//!    [`WINDOW`] loops [`GAIN`] under the earlier half, and is above [`LARGE_DB`]. The halves are
//!    for an error that rose, as it does when the level goes up on a structure that softens, and
//!    is falling again: it has not stopped improving, though it is above what it was.
//! 5. **What Broyden starts from**: the mean of the solve's drives over the last [`WINDOW`] loops.
//!    The limits are convex, so a mean of drives that meet them meets them too, and it holds less
//!    of the measurement's noise than the last drive does.
//! 6. **When a range comes back**: when its mean error over [`WINDOW`] loops, all of them after the
//!    handoff, is [`BACK`] above the error it was handed over with. It then stays with the solve
//!    until the level changes.
//! 7. **A change of level gives every range back.** The controller never tells a law the level. The
//!    law takes a longer pause between two of its calls than it has seen before (loops played
//!    while the level moves are not given to a law), or another number of averages than on the last
//!    call, as the sign of a change. The history so starts when the averages have filled. A step of level with no ramp shows neither; then the halves of choice 4, and choice 6, are what protect the range.
//! 8. **The time limit.** The solve stops at [`TIME_SHARE`] of the time the controller allows a
//!    call. Every line then has a drive inside its limits, the last loop's where the solve had not
//!    come to it, and the lines that have waited longest go first on the next loop. How many lines were cut short,
//!    and on how many loops so far, are declared values, kept with the run: such a run depends on
//!    the speed of the computer, and would not repeat to the digit on another. A law file has no
//!    clock and so no such limit; the controller's own budget stops it.
//! 9. **At most [`STEPS`] steps a loop.** Ten gave the same result on the structures tried.

use crate::broyden::{detmath, BroydenConfig, BroydenCongruenceLaw};
use crate::level_solve::{Options, Workspace};
use crate::pinv::ALL_SHAPES;
use crate::spec::{DiagDecl, DiagKind, LawSpec, ParamDecl, ParamKindDecl, ParamVal};
use crate::support::{diag_correction, largest_change_db, over_line_chunks, ZERO};
use crate::BuiltinMimoLaw;
use hertzforge_sdm::law::{
    DiagnosticData, DiagnosticValue, LawError, MimoControlLaw, MimoInput, MimoLoopInputs,
    MimoLoopOutputs, MimoSetup, MimoShape,
};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};
use std::collections::VecDeque;
use std::sync::Arc;
use std::time::{Duration, Instant};

const NEEDS: [MimoInput; 1] = [MimoInput::LastDrive];

/// Loops a range's error is averaged over (choices 4 to 6).
pub const WINDOW: usize = 10;
/// A range whose error falls by less than this fraction in [`WINDOW`] loops has stopped improving.
pub const GAIN: f64 = 0.02;
/// Only a range with an error above this is handed over, dB.
pub const LARGE_DB: f64 = 1.0;
/// A range whose error rises by more than this fraction after the handoff comes back.
pub const BACK: f64 = 0.05;
/// Newton steps on a line in one loop, at most.
pub const STEPS: usize = 3;
/// Newton steps on a line in the first solve, at most.
pub const FIRST_STEPS: usize = 80;
/// The part of a call's time the solve may take. The rest is for the FRF update, the Broyden step
/// and a computer that is busy.
pub const TIME_SHARE: f64 = 0.5;

/// Decibels of a power ratio per natural log unit.
const DB: f64 = 10.0 / detmath::LN10;

/// The settings of the optimal diagonal law.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct OptimalDiagonalConfig {
    /// What the power of equal, uncorrelated drives costs, in decibels squared.
    pub drive_price: f64,
    /// The most correlation of two drives.
    pub max_drive_coherence: f64,
    /// Hand the ranges that stop improving to the Broyden congruence law.
    pub handoff: bool,
}

impl Default for OptimalDiagonalConfig {
    fn default() -> Self {
        OptimalDiagonalConfig {
            drive_price: 1.0,
            max_drive_coherence: 0.95,
            handoff: true,
        }
    }
}

/// One in-band line between loops.
#[derive(Clone)]
struct Line {
    /// The grid line.
    line: usize,
    /// The solve's drive, drives by drives.
    drive: Vec<C64>,
    /// Newton steps on the last call.
    steps: usize,
    /// It was solved to the end: again with the same frequency response would change nothing.
    settled: bool,
    /// The calls in a row on which the time limit cut it short.
    waited: usize,
}

/// The third-octave ranges and which law has each.
struct Ranges {
    /// The range of each in-band line.
    of: Vec<usize>,
    /// Loops since the last start.
    loops: usize,
    /// The error of every range on the last `2 WINDOW` loops, dB.
    errors: VecDeque<Vec<f64>>,
    /// The solve's drives on the last `WINDOW` loops, on the in-band lines.
    drives: VecDeque<HermitianStack>,
    broyden: Vec<bool>,
    barred: Vec<bool>,
    since: Vec<usize>,
    at: Vec<f64>,
    /// Ranges that came back because Broyden made them worse, over the run.
    returned: usize,
    /// The loop index and the averages of the last call, and the shortest pause seen.
    last: Option<(u64, f64)>,
    pause: u64,
}

impl Ranges {
    fn new(setup: &MimoSetup) -> Self {
        let k = |line: usize| {
            let f = (line as f64 * setup.df_hz).max(0.5 * setup.df_hz);
            (3.0 * detmath::ln(f / 1000.0) / std::f64::consts::LN_2 + 0.5).floor() as i64
        };
        let first = k(setup.band.0);
        let of: Vec<usize> = (setup.band.0..setup.band.1)
            .map(|l| (k(l) - first) as usize)
            .collect();
        let n = of.last().map_or(0, |k| k + 1);
        Ranges {
            of,
            loops: 0,
            errors: VecDeque::new(),
            drives: VecDeque::new(),
            broyden: vec![false; n],
            barred: vec![false; n],
            since: vec![0; n],
            at: vec![0.0; n],
            returned: 0,
            last: None,
            pause: u64::MAX,
        }
    }

    /// Every range back with the solve, and its history forgotten.
    fn start_again(&mut self) {
        self.loops = 0;
        self.errors.clear();
        self.drives.clear();
        self.broyden.fill(false);
        self.barred.fill(false);
    }

    /// Whether the level has changed since the last call, as far as a law can tell (choice 7).
    fn level_changed(&mut self, index: u64, dof: f64) -> bool {
        let Some((before, averages)) = self.last.replace((index, dof)) else {
            return false;
        };
        let Some(pause) = index.checked_sub(before).filter(|&p| p > 0) else {
            return true;
        };
        let longer = self.pause != u64::MAX && pause > self.pause;
        self.pause = self.pause.min(pause);
        longer || (dof - averages).abs() > 1e-3 * averages
    }

    /// The error of every range, dB (choice 3).
    fn error_db(&self, setup: &MimoSetup, response: &HermitianStack, dof: f64) -> Vec<f64> {
        let mut sums = vec![(0.0, 0.0); self.broyden.len()];
        for (i, &k) in self.of.iter().enumerate() {
            let line = setup.band.0 + i;
            let (mut sum, mut count) = (0.0, 0.0);
            for c in 0..setup.controls {
                let (y, t) = (
                    response.get(line, c, c).re,
                    setup.reference.get(line, c, c).re,
                );
                if y > 0.0 && y.is_finite() && t > 0.0 && t.is_finite() {
                    let e = DB * detmath::ln(y / t);
                    sum += e * e;
                    count += 1.0;
                }
            }
            if count > 0.0 {
                sums[k].0 += sum / count;
                sums[k].1 += 1.0;
            }
        }
        let scatter = if dof > 0.0 {
            DB * DB / (0.5 * dof)
        } else {
            f64::INFINITY
        };
        sums.iter()
            .map(|&(sum, n)| {
                if n > 0.0 {
                    (sum / n - scatter).max(0.0).sqrt()
                } else {
                    0.0
                }
            })
            .collect()
    }

    /// The mean of the errors `from` to `to` loops back, range by range.
    fn mean(&self, from: usize, to: usize) -> Vec<f64> {
        let n = self.errors.len();
        let mut out = vec![0.0; self.broyden.len()];
        for e in self.errors.range(n - from..n - to) {
            for (o, e) in out.iter_mut().zip(e) {
                *o += e / (from - to) as f64;
            }
        }
        out
    }

    /// Take this loop's `errors` and decide who has each range from here (choices 4 and 6). The
    /// ranges handed over on this loop are returned.
    fn decide(&mut self, errors: Vec<f64>) -> Vec<bool> {
        self.loops += 1;
        self.errors.push_back(errors);
        if self.errors.len() > 2 * WINDOW {
            self.errors.pop_front();
        }
        let mut new = vec![false; self.broyden.len()];
        if self.errors.len() < 2 * WINDOW {
            return new;
        }
        let (now, before) = (self.mean(WINDOW, 0), self.mean(2 * WINDOW, WINDOW));
        let (late, early) = (self.mean(WINDOW / 2, 0), self.mean(WINDOW, WINDOW / 2));
        let flat = |now: f64, before: f64| now > (1.0 - GAIN) * before;
        for k in 0..new.len() {
            if self.broyden[k] {
                if self.loops - self.since[k] >= WINDOW && now[k] > (1.0 + BACK) * self.at[k] {
                    self.broyden[k] = false;
                    self.barred[k] = true;
                    self.returned += 1;
                }
            } else if !self.barred[k]
                && now[k] > LARGE_DB
                && flat(now[k], before[k])
                && flat(late[k], early[k])
            {
                (self.broyden[k], new[k]) = (true, true);
                (self.since[k], self.at[k]) = (self.loops, now[k]);
            }
        }
        new
    }

    /// The mean of the kept drives.
    fn mean_drive(&self) -> Option<HermitianStack> {
        let first = self.drives.front()?;
        let mut sum = first.data().to_vec();
        for d in self.drives.iter().skip(1) {
            for (o, v) in sum.iter_mut().zip(d.data()) {
                *o += v;
            }
        }
        let k = 1.0 / self.drives.len() as f64;
        for v in &mut sum {
            *v *= k;
        }
        HermitianStack::from_packed(first.lines(), first.n(), sum).ok()
    }
}

/// Seconds since some moment, for the time limit.
type Clock = Arc<dyn Fn() -> f64 + Send + Sync>;

/// How long the solve may run, by which clock (choice 8).
#[derive(Clone)]
struct TimeLimit {
    clock: Clock,
    first_s: f64,
    call_s: f64,
}

/// The optimal diagonal law for one run.
pub struct OptimalDiagonalLaw {
    setup: MimoSetup,
    cfg: OptimalDiagonalConfig,
    limit: Option<TimeLimit>,
    /// The specified autospectra of the in-band lines, controls by line.
    levels: Vec<f64>,
    lines: Vec<Line>,
    /// The in-band frequency response the lines were last solved with.
    key: Vec<C64>,
    ranges: Ranges,
    second: Option<BroydenCongruenceLaw>,
    /// The last drive returned.
    last: Option<HermitianStack>,
    loops_cut_short: usize,
}

impl OptimalDiagonalLaw {
    /// The law for `setup` with `cfg`, with no time limit.
    pub fn new(setup: &MimoSetup, cfg: &OptimalDiagonalConfig) -> Result<Self, LawError> {
        setup.check()?;
        let second = if cfg.handoff {
            let broyden = BroydenConfig {
                max_drive_coherence: cfg.max_drive_coherence,
                ..BroydenConfig::default()
            };
            Some(BroydenCongruenceLaw::new(setup, &broyden)?)
        } else {
            None
        };
        let band = setup.band;
        Ok(OptimalDiagonalLaw {
            levels: (band.0..band.1)
                .flat_map(|l| setup.reference.diagonal(l))
                .collect(),
            lines: Vec::new(),
            key: Vec::new(),
            ranges: Ranges::new(setup),
            second,
            last: None,
            loops_cut_short: 0,
            limit: None,
            cfg: *cfg,
            setup: setup.clone(),
        })
    }

    /// Hold the solve to its share of the time the controller allows: `seed` for the first solve
    /// and `call` for every one after it.
    pub fn within(self, call: Duration, seed: Duration) -> Self {
        let start = Instant::now();
        self.timed_by(Arc::new(move || start.elapsed().as_secs_f64()), call, seed)
    }

    /// [`Self::within`] with a clock of the caller's, in seconds. For tests.
    #[doc(hidden)]
    pub fn timed_by(mut self, clock: Clock, call: Duration, seed: Duration) -> Self {
        self.limit = Some(TimeLimit {
            clock,
            first_s: TIME_SHARE * seed.as_secs_f64(),
            call_s: TIME_SHARE * call.as_secs_f64(),
        });
        self
    }

    /// Solve the lines in `on`, from their last drives unless this is the first solve.
    fn solve(&mut self, frf: &MatrixStack, on: &[bool], first: bool) {
        let (nc, nd, band) = (self.setup.controls, self.setup.drives, self.setup.band);
        let inband = &frf.data()[band.0 * nc * nd..band.1 * nc * nd];
        let same = self.key == inband;
        let options = Options {
            price: self.cfg.drive_price,
            most: self.cfg.max_drive_coherence,
            steps: if first { FIRST_STEPS } else { STEPS },
        };
        let limit = self.limit.as_ref().map(|l| {
            let s = if first { l.first_s } else { l.call_s };
            (l.clock.clone(), (l.clock)() + s)
        });
        let mut todo: Vec<&mut Line> = Vec::with_capacity(self.lines.len());
        for (l, on) in self.lines.iter_mut().zip(on) {
            if *on && !(same && l.settled) {
                todo.push(l);
            } else {
                (l.steps, l.waited) = (0, 0);
            }
        }
        let levels = &self.levels;
        let n = todo.len();
        over_line_chunks(&mut todo, 1, n, |_, lines| {
            let stop = || limit.as_ref().is_some_and(|(clock, end)| clock() >= *end);
            let mut w = Workspace::new(nc, nd);
            // Those that have waited longest go first, so none waits for good.
            lines.sort_by_key(|l| std::cmp::Reverse(l.waited));
            for l in lines.iter_mut() {
                let i = l.line - band.0;
                let a = &levels[i * nc..(i + 1) * nc];
                let e = w.solve(frf.line(l.line), a, &options, !first, &mut l.drive, &stop);
                (l.steps, l.settled) = (e.steps, e.settled);
                l.waited = if e.stopped { l.waited + 1 } else { 0 };
            }
        });
        if !same {
            self.key.clear();
            self.key.extend_from_slice(inband);
        }
        self.loops_cut_short += usize::from(self.lines.iter().any(|l| l.waited > 0));
    }

    /// The solve's drives on the in-band lines.
    fn solved(&self) -> HermitianStack {
        let mut out = HermitianStack::zeros(self.lines.len(), self.setup.drives);
        for (i, l) in self.lines.iter().enumerate() {
            put(&mut out, i, &l.drive);
        }
        out
    }

    fn check(&self, inputs: &MimoLoopInputs<'_>) -> Result<(), LawError> {
        let (lines, nc, nd) = (self.setup.lines, self.setup.controls, self.setup.drives);
        if inputs.frf.dims() != (lines, nc, nd) {
            return Err(LawError(format!(
                "the frequency response is {:?}, expected ({lines}, {nc}, {nd})",
                inputs.frf.dims()
            )));
        }
        let band = self.setup.band;
        if !inputs.frf.data()[band.0 * nc * nd..band.1 * nc * nd]
            .iter()
            .all(|v| v.re.is_finite() && v.im.is_finite())
        {
            return Err(LawError(
                "the frequency response is not finite in the band".into(),
            ));
        }
        if (inputs.response.lines(), inputs.response.n()) != (lines, nc) {
            return Err(LawError(format!(
                "the response is {} lines by {}, expected {lines} by {nc}",
                inputs.response.lines(),
                inputs.response.n()
            )));
        }
        Ok(())
    }

    fn outputs(
        &mut self,
        drive: HermitianStack,
        errors: &[f64],
    ) -> Result<MimoLoopOutputs, LawError> {
        if !drive.is_finite() {
            return Err(LawError("the drive is not finite".into()));
        }
        let (lines, band) = (self.setup.lines, self.setup.band);
        let correction = self
            .last
            .as_ref()
            .map_or(0.0, |last| largest_change_db(last, &drive, band));
        self.last = Some(drive.clone());
        let per_line = |f: &dyn Fn(usize) -> f64| {
            let mut v = vec![0.0; lines];
            for i in 0..band.1 - band.0 {
                v[band.0 + i] = f(i);
            }
            DiagnosticData::PerLine(v)
        };
        let r = &self.ranges;
        let count = |n: usize| DiagnosticData::Scalar(n as f64);
        let values = [
            ("correction_db", DiagnosticData::Scalar(correction)),
            (
                "range_error_db",
                per_line(&|i| errors.get(r.of[i]).copied().unwrap_or(0.0)),
            ),
            ("with_broyden", per_line(&|i| f64::from(r.broyden[r.of[i]]))),
            ("solver_steps", per_line(&|i| self.lines[i].steps as f64)),
            (
                "ranges_with_broyden",
                count(r.broyden.iter().filter(|b| **b).count()),
            ),
            ("ranges_returned", count(r.returned)),
            (
                "lines_cut_short",
                count(self.lines.iter().filter(|l| l.waited > 0).count()),
            ),
            ("loops_cut_short", count(self.loops_cut_short)),
        ];
        Ok(MimoLoopOutputs {
            drive,
            diagnostics: values
                .into_iter()
                .map(|(key, data)| DiagnosticValue {
                    key: key.into(),
                    data,
                })
                .collect(),
        })
    }
}

/// Write the drives-by-drives matrix `x` into `out` at `line`.
fn put(out: &mut HermitianStack, line: usize, x: &[C64]) {
    let n = out.n();
    for r in 0..n {
        for c in r..n {
            out.set(line, r, c, x[r * n + c]);
        }
    }
}

impl MimoControlLaw for OptimalDiagonalLaw {
    fn needs(&self) -> &[MimoInput] {
        &NEEDS
    }

    fn shapes(&self) -> &[MimoShape] {
        &ALL_SHAPES
    }

    fn seed(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.check(inputs)?;
        let (band, nd) = (self.setup.band, self.setup.drives);
        self.lines = (band.0..band.1)
            .map(|line| Line {
                line,
                drive: vec![ZERO; nd * nd],
                steps: 0,
                settled: false,
                waited: 0,
            })
            .collect();
        self.key.clear();
        self.last = None;
        self.loops_cut_short = 0;
        self.ranges = Ranges::new(&self.setup);
        if let Some(b) = self.second.as_mut() {
            // Its own first drive is not used: the floor it sets for each line is.
            b.seed(inputs)?;
        }
        self.solve(inputs.frf, &vec![true; band.1 - band.0], true);
        let mut drive = HermitianStack::zeros(self.setup.lines, nd);
        for l in &self.lines {
            put(&mut drive, l.line, &l.drive);
        }
        self.outputs(drive, &[])
    }

    fn iterate(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        if self.lines.is_empty() {
            return Err(LawError("iterate was called before seed".into()));
        }
        self.check(inputs)?;
        let mut errors = Vec::new();
        if self.cfg.handoff {
            if self
                .ranges
                .level_changed(inputs.loop_index, inputs.response_dof)
            {
                self.ranges.start_again();
            }
            errors = self
                .ranges
                .error_db(&self.setup, inputs.response, inputs.response_dof);
            let solved = self.solved();
            self.ranges.drives.push_back(solved);
            if self.ranges.drives.len() > WINDOW {
                self.ranges.drives.pop_front();
            }
            let new = self.ranges.decide(errors.clone());
            if let (true, Some(b), Some(mean)) = (
                new.contains(&true),
                self.second.as_mut(),
                self.ranges.mean_drive(),
            ) {
                for (i, k) in self.ranges.of.iter().enumerate() {
                    if new[*k] {
                        b.start_from(i, &mean);
                    }
                }
            }
        }
        let theirs: Vec<bool> = self
            .ranges
            .of
            .iter()
            .map(|&k| self.ranges.broyden[k])
            .collect();
        let ours: Vec<bool> = theirs.iter().map(|t| !t).collect();
        self.solve(inputs.frf, &ours, false);
        let mut drive = match self.second.as_mut() {
            Some(b) if theirs.contains(&true) => {
                b.step_only(theirs);
                b.iterate(inputs)?.drive
            }
            _ => HermitianStack::zeros(self.setup.lines, self.setup.drives),
        };
        for (l, _) in self.lines.iter().zip(&ours).filter(|(_, ours)| **ours) {
            put(&mut drive, l.line, &l.drive);
        }
        self.outputs(drive, &errors)
    }
}

impl BuiltinMimoLaw for OptimalDiagonalLaw {
    fn spec() -> LawSpec {
        let d = OptimalDiagonalConfig::default();
        let number = |key, label, help, unit, (min, max, step, default)| ParamDecl {
            key,
            label,
            help,
            kind: ParamKindDecl::Number {
                unit,
                min,
                max,
                step,
                default,
            },
        };
        let diag = |key, label, unit, help, kind| DiagDecl {
            key,
            label,
            unit,
            help,
            kind,
        };
        LawSpec {
            name: "optimal diagonal",
            version: "1.0.0",
            author: "Hertzforge; method by N. Hunter",
            summary:
                "N. Hunter's method, written for Hertzforge from a statement of the problem. It \
                      specifies autospectra only. On each line it finds the drive whose predicted \
                      autospectra are closest to the specified ones in the units of the spectrum, \
                      so loud controls count for more, with a limit on the coherence of any two \
                      drives and a price on drive power, and solves it again as the frequency \
                      response is updated. The solve reads no measured response. With the handoff \
                      on, a third-octave range whose error stops falling while it is still above \
                      1 dB goes to the Broyden congruence law, which starts from the drive reached \
                      and corrects from the measured response. With the handoff off and the \
                      frequency response held, the law makes no correction during the run.",
            params: vec![
                ParamDecl {
                    key: "handoff",
                    label: "Hand off to Broyden congruence",
                    help:
                        "A third-octave range whose error has stopped falling for 10 loops and is \
                           still above 1 dB is controlled by the Broyden congruence law from then \
                           on, starting from the drive reached. It comes back if its error rises \
                           by 5 percent. Off, the drive is always the least-squares solution.",
                    kind: ParamKindDecl::Toggle(d.handoff),
                },
                number(
                    "drive_price",
                    "Price of drive power",
                    "What drive power costs against error. At 1, the power of equal drives at the \
                     right mean level weighs as much as a 1 dB error of one control. More lowers \
                     the drive and raises the error.",
                    "",
                    (0.001, 1000.0, 0.1, d.drive_price),
                ),
                number(
                    "max_drive_coherence",
                    "Largest drive coherence",
                    "No two drives may be more coherent than this on a line. 1 turns the limit \
                     off.",
                    "",
                    (0.5, 1.0, 0.01, d.max_drive_coherence),
                ),
            ],
            diagnostics: vec![
                diag_correction(),
                diag(
                    "range_error_db",
                    "Error of the range",
                    "dB",
                    "The rms error of the controls over the line's third-octave range, less the \
                     scatter of the averages. 0 with the handoff off.",
                    DiagKind::PerLine,
                ),
                diag(
                    "with_broyden",
                    "With Broyden",
                    "",
                    "1 on a line the Broyden congruence law controls, 0 on the others.",
                    DiagKind::PerLine,
                ),
                diag(
                    "solver_steps",
                    "Solver steps",
                    "",
                    "Newton steps the least-squares solve took on the line this loop.",
                    DiagKind::PerLine,
                ),
                diag(
                    "ranges_with_broyden",
                    "Ranges with Broyden",
                    "",
                    "Third-octave ranges the Broyden congruence law controls now.",
                    DiagKind::Scalar,
                ),
                diag(
                    "ranges_returned",
                    "Ranges returned",
                    "",
                    "Ranges that came back from the Broyden congruence law because it made them \
                     worse, over the run.",
                    DiagKind::Scalar,
                ),
                diag(
                    "lines_cut_short",
                    "Lines cut short",
                    "",
                    "Lines the time limit stopped this loop. Their drive is within its limits, but \
                     it is not the solution for this loop's frequency response.",
                    DiagKind::Scalar,
                ),
                diag(
                    "loops_cut_short",
                    "Loops cut short",
                    "",
                    "Loops of this run on which the time limit stopped the solve. Above 0, the run \
                     depended on the speed of the computer.",
                    DiagKind::Scalar,
                ),
            ],
            shapes: ALL_SHAPES.to_vec(),
            needs: NEEDS.to_vec(),
        }
    }

    fn build(setup: &MimoSetup, params: &[(String, ParamVal)]) -> Result<Self, LawError> {
        let mut cfg = OptimalDiagonalConfig::default();
        for (key, v) in params {
            match key.as_str() {
                "handoff" => cfg.handoff = v.toggle(key)?,
                "drive_price" => cfg.drive_price = v.number(key)?,
                "max_drive_coherence" => cfg.max_drive_coherence = v.number(key)?,
                other => return Err(LawError(format!("parameter `{other}` is not declared"))),
            }
        }
        OptimalDiagonalLaw::new(setup, &cfg)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_sdm::law::Tolerances;

    const LINES: usize = 128;
    const BAND: (usize, usize) = (16, 120);

    fn plant() -> (MimoSetup, MatrixStack) {
        let (nc, nd) = (4, 2);
        let mut frf = MatrixStack::zeros(LINES, nc, nd);
        let mut reference = HermitianStack::zeros(LINES, nc);
        for line in 0..LINES {
            for c in 0..nc {
                reference.set(line, c, c, C64::new(1.0 + c as f64, 0.0));
                for d in 0..nd {
                    let a = 0.7 * (c * (d + 2)) as f64 + 0.05 * line as f64;
                    frf.set(
                        line,
                        c,
                        d,
                        C64::new(a.cos(), a.sin()) * (1.0 + (c + d) as f64),
                    );
                }
            }
        }
        let setup = MimoSetup {
            controls: nc,
            drives: nd,
            lines: LINES,
            df_hz: 5.0,
            band: BAND,
            tolerances: Tolerances::none(LINES, nc),
            reference,
        };
        (setup, frf)
    }

    fn inputs<'a>(
        setup: &'a MimoSetup,
        frf: &'a MatrixStack,
        response: &'a HermitianStack,
        coherence: &'a [f64],
        last: &'a HermitianStack,
        loop_index: u64,
    ) -> MimoLoopInputs<'a> {
        MimoLoopInputs {
            reference: &setup.reference,
            tolerances: &setup.tolerances,
            response,
            response_dof: 256.0,
            frf,
            multiple_coherence: coherence,
            df_hz: setup.df_hz,
            band: setup.band,
            loop_index,
            last_drive: Some(last),
            response_drive_csd: None,
            sysid_response: None,
            sysid_drive: None,
            sysid_noise: None,
            loop_spectra: None,
        }
    }

    #[test]
    fn the_broyden_law_steps_only_its_own_lines_and_judges_only_those() {
        let (setup, frf) = plant();
        let coherence = vec![1.0; LINES * setup.controls];
        let mut response = setup.reference.clone();
        let mut all = BroydenCongruenceLaw::new(&setup, &BroydenConfig::default()).unwrap();
        let mut some = BroydenCongruenceLaw::new(&setup, &BroydenConfig::default()).unwrap();
        let first = {
            let i = inputs(&setup, &frf, &response, &coherence, &setup.reference, 0);
            some.seed(&i).unwrap();
            all.seed(&i).unwrap().drive
        };
        let _ = response.scale_lines(&vec![2.0; LINES]);
        // A quarter of the lines are its own. The other law drives the rest at 100 times the
        // power, which says nothing about whether this law's command was played.
        let own = |line: usize| line.is_multiple_of(4);
        let mut played = first.clone();
        let gain: Vec<f64> = (0..LINES)
            .map(|l| if own(l) { 1.0 } else { 100.0 })
            .collect();
        let _ = played.scale_lines(&gain);
        some.step_only((BAND.0..BAND.1).map(own).collect());
        let a = all
            .iterate(&inputs(&setup, &frf, &response, &coherence, &first, 1))
            .unwrap();
        let b = some
            .iterate(&inputs(&setup, &frf, &response, &coherence, &played, 1))
            .unwrap();
        for line in BAND.0..BAND.1 {
            let want = if own(line) { &a.drive } else { &first };
            assert_eq!(b.drive.line(line), want.line(line), "line {line}");
        }
        assert_ne!(a.drive.line(16), first.line(16));
        let base = b.diagnostics.iter().find(|d| d.key == "base_played");
        match base.map(|d| &d.data) {
            Some(DiagnosticData::PerLine(v)) => assert!(v.iter().all(|v| *v == 0.0)),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn the_broyden_law_is_given_the_lines_of_the_ranges_it_has() {
        let (setup, frf) = plant();
        let coherence = vec![1.0; LINES * setup.controls];
        let mut law = OptimalDiagonalLaw::new(&setup, &OptimalDiagonalConfig::default()).unwrap();
        // Lines from 60 on are 3 dB off, the others right.
        let mut response = setup.reference.clone();
        let gain: Vec<f64> = (0..LINES).map(|l| if l < 60 { 1.0 } else { 2.0 }).collect();
        let _ = response.scale_lines(&gain);
        let mut last = law
            .seed(&inputs(
                &setup,
                &frf,
                &response,
                &coherence,
                &setup.reference,
                0,
            ))
            .unwrap()
            .drive;
        for l in 1..=20 {
            last = law
                .iterate(&inputs(&setup, &frf, &response, &coherence, &last, l))
                .unwrap()
                .drive;
        }
        let with: Vec<bool> = law
            .ranges
            .of
            .iter()
            .map(|&k| law.ranges.broyden[k])
            .collect();
        assert!(with.contains(&true) && with.contains(&false));
        assert_eq!(law.second.as_ref().unwrap().only(), Some(with.as_slice()));
    }
}
