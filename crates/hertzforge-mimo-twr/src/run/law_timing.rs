//! A law file's iterate timed on the run's own record before the run.
//!
//! A law file that cannot answer an iterate within its budget on a record
//! misses every call there, and the run ends `law_fault` after a few plays.
//! [`MimoTwrEngine::time_law_file`] finds that out before anything is
//! opened: it builds a second instance of the law, on a setup of the run's
//! own shape, record and segment plan, and times its iterate against the
//! budget every call of the run is held to. Nothing it does reaches the
//! run: the instance, its answers and its inputs are dropped, and the
//! engine is only read. Built-in laws are not timed.
//!
//! How long it can take. Each call to the law (one per segment when the
//! record is split) is held by the host to the law's own deadline `D`, and
//! the timing stops a call (its remaining segments not called) once it is
//! past what it is judged against: the seed at `4 B` and each iterate at
//! `B`, `B` the run's iterate budget, each also at most `S D` for `S`
//! segments. So, after the law's constructor (held to its own build
//! budget), the seed takes at most `min(S D, 4 B + D)` and each of at most
//! two iterates `min(S D, B + D)`, whatever the number of segments.

use super::MimoTwrEngine;
use crate::ident::grid_points;
use crate::law::MimoTwrLaw;
use crate::law::{check_law_accepts, LawKind};
use crate::limits::Segmenting;
use crate::limits::FIRST_SOLVE_BUDGET_FACTOR;
use crate::play::{ControlVerdict, LawFault, PlayInputs, PlayKind, PlayOutputs, PlayVerdict};
use crate::setup::{Model, Setup, Tolerance};
use hertzforge_sdm::law::MimoShape;
use hertzforge_sdm::{MatrixStack, C64};
use hertzforge_shock_common::law_guard::LawClock;
use serde::Serialize;
use std::panic::{catch_unwind, AssertUnwindSafe};

/// What timing a law file's iterate on the run's record measured.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct LawTiming {
    /// The law's name.
    pub law: String,
    /// Frames in the run's record.
    pub record_len: usize,
    /// The calls one iterate is made in: the segments, 1 for the whole
    /// record.
    pub segments: usize,
    /// The budget of every iterate of the run, seconds (unchanged by the
    /// timing).
    pub budget_s: f64,
    /// The host's deadline on each call of the law, seconds, when it has
    /// one.
    pub deadline_s: Option<f64>,
    /// What the iterate's time is judged against, seconds: the budget, or
    /// the most the host's deadline lets the call's segments take when that
    /// is less (`segments` times the deadline; the deadline itself for one
    /// call).
    pub limit_s: f64,
    /// Each iterate timed, seconds, in order: one, or two when the first
    /// was over the limit (none when the seed was not answered).
    pub timings_s: Vec<f64>,
    /// The time judged, seconds: the better of the two iterates, else the
    /// first. An iterate stopped at the limit counts the time to the stop.
    pub took_s: f64,
    /// The iterate judged was stopped at the limit, its segments not all
    /// called: it would have taken longer than `took_s`.
    pub stopped: bool,
    /// The call that answered nothing, and why, when one did: the seed or
    /// an iterate that faulted (a deadline hit, a crash, an instance a
    /// deadline left unusable) or a seed past its own budget. The run would
    /// miss it the same way, so the law is refused.
    pub unanswered: Option<String>,
}

impl LawTiming {
    /// A call answered nothing, or the iterate was over its limit: the run
    /// is refused.
    pub fn over_budget(&self) -> bool {
        self.unanswered.is_some() || self.took_s > self.limit_s
    }

    /// The refusal's message, in plain words, when the law is refused.
    pub fn refusal(&self) -> Option<String> {
        if !self.over_budget() {
            return None;
        }
        let calls = if self.segments > 1 {
            format!("{} frames in {} segments", self.record_len, self.segments)
        } else {
            format!("{} frames in one call", self.record_len)
        };
        let what = "Use a shorter record, a smaller setup (fewer controls, drives or limit \
                    channels), or a built-in law.";
        if let Some(u) = &self.unanswered {
            return Some(format!(
                "The control law {} did not answer {u}, on this record ({calls}), so the run \
                 would miss it too. {what}",
                self.law
            ));
        }
        let limit = if self.limit_s < self.budget_s {
            format!(
                "over the {:.0} ms its calls may take (its budget of {:.0} ms, held to the \
                 host's deadline of {:.0} ms a call)",
                1e3 * self.limit_s,
                1e3 * self.budget_s,
                1e3 * self.deadline_s.unwrap_or(self.limit_s)
            )
        } else {
            format!("over its budget of {:.0} ms", 1e3 * self.budget_s)
        };
        let took = if self.stopped {
            format!("was stopped after {:.0} ms of", 1e3 * self.took_s)
        } else {
            format!("took {:.0} ms for", 1e3 * self.took_s)
        };
        Some(format!(
            "The control law {} {took} one iterate on this record ({calls}), {limit}, so every \
             call of the run would miss. {what}",
            self.law,
        ))
    }
}

/// The law as the timing calls it. Before every call after a whole call's
/// first (a segment), the law clock is read; once the whole call is past
/// `limit_s` the law is not called again and the call answers
/// [`LawFault::OverBudget`] at once, so a whole call takes at most
/// `limit_s` and the one call in flight when it passed.
struct Bounded<'a> {
    law: &'a mut dyn MimoTwrLaw,
    clock: &'a dyn LawClock,
    t0: f64,
    limit_s: f64,
}

impl Bounded<'_> {
    fn past(&self, inputs: &PlayInputs<'_>) -> Result<(), LawFault> {
        if inputs.segment_index == 0 {
            return Ok(());
        }
        let took_s = self.clock.now_s() - self.t0;
        if took_s > self.limit_s {
            return Err(LawFault::OverBudget {
                took_s,
                budget_s: self.limit_s,
            });
        }
        Ok(())
    }
}

impl MimoTwrLaw for Bounded<'_> {
    fn name(&self) -> &str {
        self.law.name()
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.past(inputs)?;
        self.law.seed(inputs, out)
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.past(inputs)?;
        self.law.iterate(inputs, out)
    }
}

impl MimoTwrEngine {
    /// Time one iterate of the run's law, when it is a law file, on the
    /// run's own record before the run is armed. `None` for a built-in law,
    /// and for a law that does not accept the run or cannot be built for it
    /// (the run's start refuses those, as it always has).
    ///
    /// A second instance of the law is built on a setup of the run's shape,
    /// record, band, ceilings and segment plan, with a model of the run's
    /// grid made here (no identification has run): unit couplings on the
    /// lines of the band, every line of the band trusted. It is seeded
    /// (which also warms it), then its iterate is timed on the engine's law
    /// clock with the run's reference, a response short of it and the
    /// seed's drive in force, against the budget, or against what the
    /// host's deadline on each call lets it take when that is less
    /// ([`LawTiming::limit_s`]). An iterate within it ends the timing. One
    /// over it is timed again, and the better of the two is judged, so a
    /// moment's load on the machine does not refuse a law that keeps its
    /// budget. A call that answers nothing (it faulted, it was stopped at
    /// its deadline, or a deadline left the instance unusable) refuses the
    /// law at once, as does a seed past the run's seed budget: the run would
    /// miss the same call. A call past its limit is stopped between
    /// segments (see the module's docs for how long the timing can take).
    /// At most three calls are made. The instance and every answer are
    /// dropped; nothing is driven and the engine's state is not changed.
    pub fn time_law_file(&self) -> Option<LawTiming> {
        if self.factory.kind() != LawKind::LawFile {
            return None;
        }
        let setup = self.timing_setup()?;
        check_law_accepts(&self.factory.manifest(), &setup, LawKind::LawFile).ok()?;
        let mut law = match catch_unwind(AssertUnwindSafe(|| self.factory.build(&setup))) {
            Ok(Ok(l)) => l,
            _ => return None,
        };
        let declared = self.factory.manifest().values;
        let (nc, nl, n) = (setup.controls, setup.limits, setup.record_len);
        let reference = &self.ref_full;
        let response: Vec<f64> = reference.iter().map(|v| 0.7 * v).collect();
        let limits: Vec<f64> = (0..nl * n)
            .map(|x| 0.1 * reference[((x / n) % nc) * n + x % n])
            .collect();
        let verdict = PlayVerdict {
            passed: false,
            global_rms_error_pct: 30.0,
            controls: vec![
                ControlVerdict {
                    passed: false,
                    rms_error_pct: 30.0,
                    peak_error_pct: 40.0,
                    spectral_error_db: 2.0,
                };
                nc
            ],
        };
        let empty: Vec<f64> = Vec::new();
        let rung_db = self.config.ladder.rungs_db[0];
        let seed = PlayInputs {
            play_index: 0,
            rung_db,
            plays_at_rung: 0,
            kind: PlayKind::Seed,
            segment_index: 0,
            reference,
            response: &empty,
            limits: &empty,
            drive_in_force: &empty,
            limited: false,
            verdict: None,
        };
        let whole = self.whole;
        let clock = self.clock.as_ref();
        let mut call = |inputs: &PlayInputs<'_>, limit_s: f64| {
            let t0 = clock.now_s();
            let mut bounded = Bounded {
                law: law.as_mut(),
                clock,
                t0,
                limit_s,
            };
            let r = catch_unwind(AssertUnwindSafe(|| {
                whole(&mut bounded, &setup, &declared, inputs)
            }));
            let took_s = (clock.now_s() - t0).max(0.0);
            let answer = match r {
                Ok(Ok((drive, _))) => Ok(drive),
                Ok(Err((_, f))) => Err(f.to_string()),
                Err(_) => Err("the control law crashed".to_string()),
            };
            (answer, took_s)
        };
        let segments = setup.segmenting.map_or(1, |s| s.count);
        let deadline_s = self.factory.call_deadline_s();
        let most_s = deadline_s.map_or(f64::INFINITY, |d| d * segments as f64);
        let budget_s = self.budget_s();
        let limit_s = budget_s.min(most_s);
        let timing = |timings_s: Vec<f64>, took_s: f64, stopped: bool, unanswered| LawTiming {
            law: self.factory.describe().name,
            record_len: n,
            segments,
            budget_s,
            deadline_s,
            limit_s,
            timings_s,
            took_s,
            stopped,
            unanswered,
        };
        let seed_limit_s = (FIRST_SOLVE_BUDGET_FACTOR * budget_s).min(most_s);
        let drive = match call(&seed, seed_limit_s) {
            (Ok(d), t) if t <= seed_limit_s => d,
            (Ok(_), t) => {
                let f = LawFault::OverBudget {
                    took_s: t,
                    budget_s: seed_limit_s,
                };
                return Some(timing(Vec::new(), t, false, Some(format!("its seed: {f}"))));
            }
            (Err(f), t) => {
                return Some(timing(Vec::new(), t, false, Some(format!("its seed: {f}"))))
            }
        };
        let mut timings_s = Vec::with_capacity(2);
        let mut took_s = f64::INFINITY;
        let mut stopped = false;
        for play in 1..=2u64 {
            let inputs = PlayInputs {
                play_index: play,
                rung_db,
                plays_at_rung: play as u32,
                kind: PlayKind::Play,
                segment_index: 0,
                reference,
                response: &response,
                limits: &limits,
                drive_in_force: &drive,
                limited: false,
                verdict: Some(&verdict),
            };
            let (answer, t) = call(&inputs, limit_s);
            timings_s.push(t);
            match answer {
                // Past the limit and stopped there, by the timing or by the
                // host: over it. Timed again; a call on an instance a
                // deadline left unusable answers nothing at once.
                Err(_) if t > limit_s => {
                    if t < took_s {
                        (took_s, stopped) = (t, true);
                    }
                }
                Err(f) => {
                    let u = Some(format!("an iterate: {f}"));
                    return Some(timing(timings_s, t, false, u));
                }
                Ok(_) => {
                    if t < took_s {
                        (took_s, stopped) = (t, false);
                    }
                }
            }
            if took_s <= limit_s {
                break;
            }
        }
        Some(timing(timings_s, took_s, stopped, None))
    }

    /// The setup the run's law would be built with, but for its model: one
    /// made on the run's identification grid, as [`Self::time_law_file`]
    /// states. `None` when the setup is refused.
    fn timing_setup(&self) -> Option<Setup> {
        let fs = self.config.fs_hz;
        let (nc, nd, nl) = (
            self.control_ids.len(),
            self.drive_ids.len(),
            self.limit_ids.len(),
        );
        let n = self.rec.record_len;
        let nfft = grid_points(self.config.identification.grid_points, fs).ok()?;
        let lines = nfft / 2 + 1;
        let df = fs / nfft as f64;
        let in_band = |k: usize| {
            let f = k as f64 * df;
            f >= self.band.0 && f <= self.band.1
        };
        let mut response = MatrixStack::zeros(lines, nc, nd);
        let mut limit_response = MatrixStack::zeros(if nl == 0 { 0 } else { lines }, nl, nd);
        let mut coherence = vec![0.0; nc * lines];
        let mut limit_coherence = vec![0.0; nl * lines];
        let mut trusted = vec![false; nc * lines];
        let mut condition = vec![f64::INFINITY; lines];
        for k in (0..lines).filter(|k| in_band(*k)) {
            let f = k as f64 * df;
            for c in 0..nc {
                for d in 0..nd {
                    let near = if c % nd == d { 1.0 } else { 0.2 };
                    let delay_s = 1e-3 * (1 + (c + d) % 5) as f64;
                    let ph = -std::f64::consts::TAU * f * delay_s;
                    response.set(k, c, d, C64::from_polar(near, ph));
                }
                coherence[c * lines + k] = 1.0;
                trusted[c * lines + k] = true;
            }
            for l in 0..nl {
                for d in 0..nd {
                    limit_response.set(k, l, d, C64::new(0.3, 0.0));
                }
                limit_coherence[l * lines + k] = 1.0;
            }
            condition[k] = 2.0;
        }
        let t = &self.config.tolerances;
        let s = Setup {
            controls: nc,
            drives: nd,
            limits: nl,
            fs_hz: fs,
            record_len: n,
            section_start: self.rec.section_start,
            section_len: self.rec.section_len,
            shape: MimoShape::of(nc, nd),
            band_lo_hz: self.band.0,
            band_hi_hz: self.band.1,
            drive_ceiling_v: self.ceilings.clone(),
            model: Model {
                grid_df_hz: df,
                response,
                limit_response,
                coherence,
                limit_coherence,
                trusted,
                coherence_floor: Some(self.config.identification.coherence_floor),
                condition,
            },
            identification_level_db: Some(self.config.identification.level_db),
            weights: self.weights.clone(),
            limit_bounds: self.limit_bounds.clone(),
            tolerance: Tolerance {
                gate_pct: self.gates.clone(),
                envelope_alarm_frac: t.envelope_alarm_frac,
                envelope_abort_frac: t.envelope_abort_frac,
            },
            ladder_db: self.config.ladder.rungs_db.clone(),
            segmenting: Segmenting::for_law_file(nc, nl, nd, n),
        };
        s.validate().ok()?;
        Some(s)
    }
}
