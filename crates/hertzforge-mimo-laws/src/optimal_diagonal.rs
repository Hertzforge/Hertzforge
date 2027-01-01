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
//! ([`BroydenCongruenceLaw`]), with the drive the solve reached. With the handoff off and the
//! frequency response held, the law makes no correction during the run.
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
//! 6. **What Broyden reads after the handoff.** The response a law is given is an average over
//!    several loops, about four by default, so for a while it still holds the drive from before the
//!    handoff. Where that drive was far too loud its part outweighs the new one, and corrections
//!    worked from the average go on turning down a level that has already come down. On structures
//!    that soften this left whole ranges 10 to 25 dB low for ten loops, and choice 7 then sent them
//!    back. So until the old part is under [`OLD_SHARE`] of the average, Broyden reads what the
//!    newest loop alone measured: the average less the last one's share of it. The averages behind
//!    the two tell the share: each loop adds as many, until the average has its full length. They do
//!    not tell it while they still grow, and need not: a change in them gives every range back
//!    (choice 8), so they have been the same for two [`WINDOW`]s when a range is handed over. So does
//!    a pause longer than usual. Where each drive is heard a loop late, every pause is two loops,
//!    and the newest reading is a mean of both, one of them of the drive before.
//!
//!    What is taken out is exactly that loop's own reading, so it scatters as one loop does and is
//!    never negative; Broyden is told the averages of one loop, and trusts it less. A reading under
//!    what the share leaves of the last one means the share is wrong, and then the whole average is
//!    read on that loop. A sensor that has died reads nothing at once.
//! 7. **When a range comes back**: when its mean error over [`WINDOW`] loops, all of them after the
//!    handoff, is [`BACK`] above the error it was handed over with. It then stays with the solve
//!    until the level changes.
//! 8. **A change of level gives every range back.** The controller never tells a law the level. The
//!    law takes a longer pause between two of its calls than it has seen before (loops played
//!    while the level moves are not given to a law), or another number of averages than on the last
//!    call, as the sign of a change. The history so starts when the averages have filled. A step of level with no ramp shows neither; then the halves of choice 4, and choice 7, are what protect the range.
//! 9. **The time limit.** The solve stops at [`TIME_SHARE`] of the time the controller allows a
//!    call. Every line then has a drive inside its limits, the last loop's where the solve had not
//!    come to it, and the lines that have waited longest go first on the next loop. How many lines were cut short,
//!    and on how many loops so far, are declared values, kept with the run: such a run depends on
//!    the speed of the computer, and would not repeat to the digit on another. A law file has no
//!    clock and so no such limit; the controller's own budget stops it.
//! 10. **At most [`STEPS`] steps a loop.** Ten gave the same result on the structures tried.

use crate::broyden::{BroydenConfig, BroydenCongruenceLaw};
use crate::detmath;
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

/// Loops a range's error is averaged over (choices 4, 5 and 7).
pub const WINDOW: usize = 10;
/// A range whose error falls by less than this fraction in [`WINDOW`] loops has stopped improving.
pub const GAIN: f64 = 0.02;
/// Only a range with an error above this is handed over, dB.
pub const LARGE_DB: f64 = 1.0;
/// A range whose error rises by more than this fraction after the handoff comes back.
pub const BACK: f64 = 0.05;
/// A range's readings hold too little of the drive before the handoff to matter when its share of the
/// average is under this. A reading 20 dB over then adds a tenth to one that is right.
pub const OLD_SHARE: f64 = 1e-3;
/// A newest reading under this fraction of the averaged one is rounding, and is none.
const ROUNDING: f64 = 1e-9;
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

    /// Whether the level has changed since the last call, as far as a law can tell (choice 8).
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

    /// Take this loop's `errors` and decide who has each range from here (choices 4 and 7). The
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

    /// The ranges whose averaged reading still holds too much of the drive before the handoff, when
    /// a loop leaves the last average the share `old` of the new one (choice 6).
    fn catching_up(&self, old: f64) -> Vec<bool> {
        (0..self.broyden.len())
            .map(|k| {
                // `since` is from before the last start where the solve has the range.
                let loops = if self.broyden[k] {
                    self.loops - self.since[k]
                } else {
                    0
                };
                loops > 0 && (0..loops).fold(1.0, |left, _| left * old) > OLD_SHARE
            })
            .collect()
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

/// What the newest loop alone measured, taken out of the average the law is given (choice 6).
#[derive(Default)]
struct Newest {
    /// The averages one loop adds: the largest step that another followed, so that it was not cut
    /// short by the average reaching its length.
    one: f64,
    /// The step of the last call, per loop.
    step: f64,
    /// The loop index and the averages of the last call, and the autospectra it gave in the band,
    /// controls by line.
    last: Option<(u64, f64)>,
    before: Vec<f64>,
    now: Vec<f64>,
}

impl Newest {
    /// Take a loop's readings. Returns the share the last call's average has of this one's: 0 where
    /// there is none or the averages do not show it.
    fn take(&mut self, setup: &MimoSetup, inputs: &MimoLoopInputs<'_>) -> f64 {
        std::mem::swap(&mut self.before, &mut self.now);
        self.now.clear();
        for line in setup.band.0..setup.band.1 {
            self.now.extend(inputs.response.diagonal(line));
        }
        let (index, dof) = (inputs.loop_index, inputs.response_dof);
        let Some((before, held)) = self.last.replace((index, dof)) else {
            return 0.0;
        };
        let loops = index.saturating_sub(before);
        if loops == 0 || !(held > 0.0 && dof >= held && dof.is_finite()) {
            self.step = 0.0;
            return 0.0;
        }
        if dof > held {
            self.one = self.one.max(self.step);
            self.step = (dof - held) / loops as f64;
            return 0.0;
        }
        self.step = 0.0;
        if self.one == 0.0 {
            return 0.0;
        }
        // An average of its full length takes in a loop with the weight 2 over its length in loops.
        let kept = 1.0 - (2.0 * self.one / dof).min(1.0);
        let share = (0..loops).fold(1.0, |share, _| share * kept);
        // No reading can be less than what is left of the last one.
        let less = |(now, before): (&f64, &f64)| *now < (1.0 - ROUNDING) * share * before;
        if self.now.iter().zip(&self.before).any(less) {
            return 0.0;
        }
        share
    }

    /// The autospectrum at `i` the loops since the last call measured, when the last average has the
    /// share `old` of this one.
    fn at(&self, i: usize, old: f64) -> f64 {
        let v = (self.now[i] - old * self.before[i]) / (1.0 - old);
        if v > ROUNDING * self.now[i] {
            v
        } else {
            0.0
        }
    }
}

/// Seconds since some moment, for the time limit.
type Clock = Arc<dyn Fn() -> f64 + Send + Sync>;

/// How long the solve may run, by which clock (choice 9).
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
    newest: Newest,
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
            // Under the same limit as the drives it is handed.
            let cfg = BroydenConfig {
                most_correlation: cfg.max_drive_coherence,
                ..BroydenConfig::default()
            };
            Some(BroydenCongruenceLaw::new(setup, &cfg)?)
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
            newest: Newest::default(),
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

    /// The response and the averages Broyden reads in place of the average, while a range still holds
    /// too much of the drive before its handoff (choice 6). The last average has the share `old` of
    /// this one. Only the autospectra of such ranges differ from `averaged`.
    fn newest_for_broyden(
        &self,
        averaged: &HermitianStack,
        old: f64,
    ) -> Option<(HermitianStack, f64)> {
        let catching_up = self.ranges.catching_up(old);
        if !catching_up.contains(&true) {
            return None;
        }
        let (mut response, nc) = (averaged.clone(), self.setup.controls);
        for (i, &k) in self.ranges.of.iter().enumerate() {
            if catching_up[k] {
                for c in 0..nc {
                    let v = C64::new(self.newest.at(i * nc + c, old), 0.0);
                    response.set(self.setup.band.0 + i, c, c, v);
                }
            }
        }
        Some((response, self.newest.one))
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
        self.newest = Newest::default();
        if let Some(b) = self.second.as_mut() {
            // Its own first drive is not used.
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
        let mut old = 0.0;
        if self.cfg.handoff {
            if self
                .ranges
                .level_changed(inputs.loop_index, inputs.response_dof)
            {
                self.ranges.start_again();
            }
            old = self.newest.take(&self.setup, inputs);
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
        let newest = self.newest_for_broyden(inputs.response, old);
        let mut drive = match self.second.as_mut() {
            Some(b) if theirs.contains(&true) => {
                b.step_only(theirs);
                match newest {
                    Some((response, response_dof)) => {
                        let inputs = MimoLoopInputs {
                            response: &response,
                            response_dof,
                            ..inputs.clone()
                        };
                        b.iterate(&inputs)?.drive
                    }
                    None => b.iterate(inputs)?.drive,
                }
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
                      1 dB goes to the Broyden congruence law. With the handoff off and the \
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

    /// The shares and the newest readings `Newest` finds on loops of one reading each, `(loop index,
    /// averages, averaged reading)`.
    fn newest(calls: &[(u64, f64, f64)]) -> Vec<(f64, f64)> {
        let (setup, frf) = plant();
        let coherence = vec![1.0; LINES * setup.controls];
        let mut n = Newest::default();
        calls
            .iter()
            .map(|&(index, dof, y)| {
                let mut response = HermitianStack::zeros(LINES, setup.controls);
                response.set(BAND.0 + 2, 1, 1, C64::new(y, 0.0));
                let mut i = inputs(&setup, &frf, &response, &coherence, &response, index);
                i.response_dof = dof;
                let old = n.take(&setup, &i);
                let newest = if old > 0.0 {
                    n.at(2 * setup.controls + 1, old)
                } else {
                    y
                };
                (old, newest)
            })
            .collect()
    }

    #[test]
    fn the_newest_loop_is_taken_out_of_the_controllers_average_exactly() {
        // As the controller averages: a plain mean until it holds `2 / new` loops of 16 frames, then
        // an exponential one. The reading falls by 20 dB and the sensor dies.
        for memory in [1.0, 4.0, 9.0] {
            let most = 2.0 / (memory + 1.0);
            let loops: Vec<f64> = (0..40)
                .map(|l| [100.0, 1.0, 0.0][(l > 25) as usize + (l > 30) as usize])
                .collect();
            let (mut y, mut calls, mut shares) = (0.0, Vec::new(), Vec::new());
            for (l, v) in loops.iter().enumerate() {
                let new = f64::max(most, 1.0 / (l + 1) as f64);
                y += new * (v - y);
                let dof = 32.0 * f64::min((l + 1) as f64, 2.0 / most);
                calls.push((7 + l as u64, dof, y));
                shares.push(1.0 - new);
            }
            for (l, (old, v)) in newest(&calls)
                .into_iter()
                .enumerate()
                .skip(memory as usize + 1)
            {
                assert!((old - shares[l]).abs() < 1e-12, "loop {l}: {old}");
                assert!((v - loops[l]).abs() < 1e-9 * y.max(100.0), "loop {l}: {v}");
                // A dead sensor reads nothing at once, not what the average has left of it.
                assert!(loops[l] > 0.0 || v == 0.0, "loop {l}: {v}");
            }
        }
    }

    #[test]
    fn without_averages_that_show_it_no_share_is_taken_and_never_more_than_there_is() {
        let shares = |calls: &[(u64, f64)]| -> Vec<f64> {
            let calls: Vec<_> = calls.iter().map(|&(i, dof)| (i, dof, 1.0)).collect();
            newest(&calls).into_iter().map(|(old, _)| old).collect()
        };
        // The same averages on every loop, none, or no number.
        assert_eq!(shares(&[(1, 160.0), (2, 160.0), (3, 160.0)]), [0.0; 3]);
        let odd = [(1, 0.0), (2, 0.0), (3, f64::NAN), (4, 9.0), (5, 9.0)];
        assert_eq!(shares(&odd), [0.0; 5]);
        // Five loops remembered hold 0.6 of the last average once the averages have stopped growing.
        let most = |calls: &[(u64, f64)]| *shares(calls).last().unwrap();
        let grown = [
            (1, 32.0),
            (2, 64.0),
            (3, 96.0),
            (4, 128.0),
            (5, 160.0),
            (6, 160.0),
        ];
        assert!((most(&grown) - 0.6).abs() < 1e-12);
        assert_eq!(shares(&grown)[..5], [0.0; 5]);
        // A station that is behind calls every second loop, and its last step is cut short.
        let behind = [(2, 64.0), (4, 128.0), (6, 160.0), (8, 160.0)];
        assert!((most(&behind) - 0.36).abs() < 1e-12);
        // Steps that differ, as when a control drops out for a loop: the largest whole one.
        let uneven = [(1, 32.0), (2, 48.0), (3, 80.0), (4, 112.0), (5, 128.0)];
        let uneven = [&uneven[..], &[(6, 160.0), (7, 160.0)]].concat();
        assert!((most(&uneven) - 0.6).abs() < 1e-12);
        // Three loops remembered: the only step is cut short, and says nothing.
        assert_eq!(most(&[(2, 64.0), (4, 96.0), (6, 96.0)]), 0.0);
        // Nor do two that a pause parts.
        let cut = [(2, 64.0), (4, 96.0), (6, 96.0), (8, 128.0), (10, 128.0)];
        assert_eq!(most(&cut), 0.0);
        // A loop index that goes back, and averages that start again or lose a control's.
        for l in [(6, 160.0), (3, 160.0), (7, 32.0), (7, 128.0)] {
            assert_eq!(most(&[&grown[..], &[l]].concat()), 0.0);
        }
    }

    #[test]
    fn a_reading_below_what_the_share_leaves_shows_the_share_to_be_wrong() {
        // The averages say 0.6 is left of the last reading. One that fell to half says otherwise.
        let grown = [32.0, 64.0, 96.0, 128.0, 160.0, 160.0];
        for (y, share) in [(0.61, 0.6), (0.5, 0.0)] {
            let mut calls: Vec<_> = (1..).zip(grown).map(|(l, dof)| (l, dof, 1.0)).collect();
            calls.push((7, 160.0, y));
            let (old, v) = newest(&calls)[6];
            assert!((old - share).abs() < 1e-12, "{y}: {old}");
            let want = (y - share) / (1.0 - share);
            assert!((v - want).abs() < 1e-12, "{y}: {v}");
        }
    }

    #[test]
    fn broyden_reads_the_newest_loop_until_little_of_the_drive_before_is_left() {
        let (setup, frf) = plant();
        let coherence = vec![1.0; LINES * setup.controls];
        let mut law = OptimalDiagonalLaw::new(&setup, &OptimalDiagonalConfig::default()).unwrap();
        // All read 10 on average and 2 on the newest loop, which has a part of 0.4 in it.
        let flat = |v: f64| {
            let mut y = setup.reference.clone();
            for line in 0..LINES {
                for c in 0..setup.controls {
                    y.set(line, c, c, C64::new(v, 0.0));
                    if c > 0 {
                        y.set(line, c, 0, C64::new(0.1, 0.2));
                    }
                }
            }
            y
        };
        let (before, now) = (flat(10.0), flat(0.6 * 10.0 + 0.4 * 2.0));
        let mut old = 0.0;
        for (l, dof) in (1..).zip([32.0, 64.0, 96.0, 128.0, 160.0, 160.0, 160.0]) {
            let y = if l < 7 { &before } else { &now };
            let mut i = inputs(&setup, &frf, y, &coherence, &setup.reference, l);
            i.response_dof = dof;
            old = law.newest.take(&setup, &i);
        }
        assert!((old - 0.6).abs() < 1e-12);
        // No range is Broyden's. `since` is left from before the level changed.
        law.ranges.loops = 30;
        law.ranges.since.fill(29);
        assert!(law.newest_for_broyden(&now, old).is_none());
        // 0.6^13 is over a thousandth and 0.6^14 is under it. The handoff's own loop is no part.
        let k = law.ranges.of[20];
        law.ranges.broyden[k] = true;
        for loops in 0..20 {
            law.ranges.since[k] = 30 - loops;
            let read = law.newest_for_broyden(&now, old);
            assert_eq!(read.is_some(), (1..=13).contains(&loops), "{loops} loops");
            let Some((read, dof)) = read else { continue };
            assert_eq!(dof, 32.0);
            for line in 0..LINES {
                let i = line.wrapping_sub(setup.band.0);
                let newest = law.ranges.of.get(i) == Some(&k);
                for c in 0..setup.controls {
                    let want = if newest { 2.0 } else { 6.8 };
                    let v = read.get(line, c, c).re;
                    assert!((v - want).abs() < 1e-12, "line {line}: {v}");
                    assert!(c == 0 || read.get(line, c, 0) == now.get(line, c, 0));
                }
            }
        }
        // Nothing is read where the averages do not show the share, and a new start forgets it.
        law.ranges.since[k] = 29;
        assert!(law.newest_for_broyden(&now, 0.0).is_none());
        let i = inputs(&setup, &frf, &now, &coherence, &setup.reference, 0);
        law.seed(&i).unwrap();
        assert!(law.newest.last.is_none() && law.newest.one == 0.0);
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
        assert_eq!(law.second.as_ref().unwrap().state(), Some(with.as_slice()));
    }
}
