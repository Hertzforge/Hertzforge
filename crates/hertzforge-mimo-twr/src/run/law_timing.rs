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

use super::MimoTwrEngine;
use crate::ident::grid_points;
use crate::law::{check_law_accepts, LawKind};
use crate::limits::Segmenting;
use crate::play::{ControlVerdict, PlayInputs, PlayKind, PlayVerdict};
use crate::setup::{Model, Setup, Tolerance};
use hertzforge_sdm::law::MimoShape;
use hertzforge_sdm::{MatrixStack, C64};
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
    /// Each iterate timed, seconds, in order: one, or two when the first
    /// was over the budget.
    pub timings_s: Vec<f64>,
    /// The time judged, seconds: the better of the two iterates when the
    /// second answered, else the first.
    pub took_s: f64,
}

impl LawTiming {
    /// The iterate was over its budget: the run is refused.
    pub fn over_budget(&self) -> bool {
        self.took_s > self.budget_s
    }

    /// The refusal's message, in plain words, when the iterate was over its
    /// budget.
    pub fn refusal(&self) -> Option<String> {
        if !self.over_budget() {
            return None;
        }
        let calls = if self.segments > 1 {
            format!("{} frames in {} segments", self.record_len, self.segments)
        } else {
            format!("{} frames in one call", self.record_len)
        };
        Some(format!(
            "The control law {} took {:.0} ms for one iterate on this record ({calls}), over its \
             budget of {:.0} ms, so every call of the run would miss. Use a shorter record, a \
             smaller setup (fewer controls, drives or limit channels), or a built-in law.",
            self.law,
            1e3 * self.took_s,
            1e3 * self.budget_s
        ))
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
    /// lines of the band, every line of the band trusted. It is seeded (not
    /// timed, which also warms it), then its iterate is timed on the
    /// engine's law clock with the run's reference, a response short of it
    /// and the seed's drive in force. An iterate within the budget ends the
    /// timing. One over it is timed again, and the better of the two that
    /// answered is judged, so a moment's load on the machine does not
    /// refuse a law that keeps its budget. At most three calls are made,
    /// each under the law's own deadline. The instance and every answer are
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
        let (nc, nd, nl, n) = (setup.controls, setup.drives, setup.limits, setup.record_len);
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
        let mut call = |inputs: &PlayInputs<'_>| {
            let t0 = self.clock.now_s();
            let r = catch_unwind(AssertUnwindSafe(|| {
                whole(
                    law.as_mut() as &mut dyn crate::law::MimoTwrLaw,
                    &setup,
                    &declared,
                    inputs,
                )
            }));
            let took_s = (self.clock.now_s() - t0).max(0.0);
            (r.ok().and_then(|a| a.ok()).map(|(drive, _)| drive), took_s)
        };
        let drive = call(&seed).0.unwrap_or_else(|| vec![0.0; nd * n]);
        let budget_s = self.budget_s();
        let mut timings_s = Vec::with_capacity(2);
        let mut took_s = f64::INFINITY;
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
            let (answer, t) = call(&inputs);
            timings_s.push(t);
            // The first time stands; a second counts only when it answered
            // (a law stopped by its deadline answers nothing after, at once).
            if play == 1 || answer.is_some() {
                took_s = took_s.min(t);
            }
            if took_s <= budget_s {
                break;
            }
        }
        Some(LawTiming {
            law: self.factory.describe().name,
            record_len: n,
            segments: setup.segmenting.map_or(1, |s| s.count),
            budget_s,
            timings_s,
            took_s,
        })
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
