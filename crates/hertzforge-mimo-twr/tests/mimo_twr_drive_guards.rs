//! The guards on the drive a law gives and on the run's course: the rise
//! from one drive to the next, the drive ceiling, the first drive's
//! predicted response, a run whose error keeps growing, and a response that
//! no longer lines up with the model.

mod common;

use common::station::{Fault, Station};
use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::limits::{
    DEFAULT_LADDER_DB, LINE_RISE_FLOOR_DB, MAX_DRIVE_VPK, MAX_ENVELOPE_ABORT_FRAC,
    RUNG_LEAVE_MAX_TOLERANCES,
};
use hertzforge_mimo_twr::{
    LadderMode, LawDescriptor, LawFault, LawKind, LawManifest, MimoTwrConfig, MimoTwrEngine,
    MimoTwrLaw, MimoTwrLawFactory, Outcome, Phase, PlayInputs, PlayKind, PlayOutputs, RunState,
    RungRule, Setup, TripKind,
};
use hertzforge_mimo_twr_law_math::spectrum::channels_rfft;
use hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory;
use hertzforge_module_abi::StationClass;
use std::sync::Arc;
use std::time::Duration;

fn engine(s: TwrStructure, cfg: MimoTwrConfig, law: Arc<dyn MimoTwrLawFactory>) -> MimoTwrEngine {
    MimoTwrEngine::new(cfg, Arc::new(reference(s, SECTION, 11)), law, whole).unwrap()
}

fn arm(e: &mut MimoTwrEngine, s: TwrStructure, st: &Station) {
    e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim)
        .unwrap();
}

/// `matrix`'s first drive times `seed`, then every later drive the drive in
/// force times `step`.
struct Scaled {
    seed: f64,
    step: f64,
}

struct ScaledLaw {
    inner: Box<dyn MimoTwrLaw + Send>,
    seed: f64,
    step: f64,
}

impl MimoTwrLaw for ScaledLaw {
    fn name(&self) -> &str {
        "scaled"
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.inner.seed(inputs, out)?;
        out.drive.iter_mut().for_each(|v| *v *= self.seed);
        Ok(())
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        out.drive = inputs
            .drive_in_force
            .iter()
            .map(|v| v * self.step)
            .collect();
        Ok(())
    }
}

impl MimoTwrLawFactory for Scaled {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Ok(Box::new(ScaledLaw {
            inner: builtin("matrix").build(setup)?,
            seed: self.seed,
            step: self.step,
        }))
    }
    fn describe(&self) -> LawDescriptor {
        builtin("matrix").describe()
    }
    fn manifest(&self) -> LawManifest {
        builtin("matrix").manifest()
    }
    fn kind(&self) -> LawKind {
        builtin("matrix").kind()
    }
}

fn scaled(seed: f64, step: f64) -> Arc<dyn MimoTwrLawFactory> {
    Arc::new(Scaled { seed, step })
}

#[test]
fn mimo_twr_a_drive_that_rises_too_far_from_one_play_to_the_next_is_held_to_its_rise() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    // The test is of the drive's rise alone: the response guards are wide.
    cfg.tolerances.envelope_alarm_frac = MAX_ENVELOPE_ABORT_FRAC;
    cfg.tolerances.envelope_abort_frac = MAX_ENVELOPE_ABORT_FRAC;
    let rise_db = cfg.limits.max_peak_rise_db;
    let st = Station::new(station(s));
    // Every iterate asks for four times the drive in force, 12 dB.
    let mut e = engine(s, cfg, scaled(1.0, 4.0));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    e.play().unwrap();
    let second = e.play().unwrap().clone();
    let call = second.law_call.clone().unwrap();
    assert!(call.used, "{call:?}");
    assert!(second.limited);
    assert!(call.limited_by.iter().any(|l| l == "peak_rise"), "{call:?}");
    assert!(call.limited_by.iter().any(|l| l == "line_rise"), "{call:?}");
    let first_rung = e.reports()[0].rung_db;
    let before = played_before_runs(&e);
    let log = st.log.lock().unwrap();
    let (p1, p2) = (
        log.peak_written[before] as f64,
        log.peak_written[before + 1] as f64,
    );
    // What was played rose at most the rise allowed and the rung's step.
    let allowed = 10f64.powf((rise_db + second.rung_db - first_rung) / 20.0);
    eprintln!(
        "peaks {p1:.4} then {p2:.4} V, ratio {:.3} against {allowed:.3}",
        p2 / p1
    );
    assert!(p2 / p1 <= allowed * 1.001, "{} against {allowed}", p2 / p1);
}

/// No record line of a played drive rises over the line cap: a law asking
/// for one and a half times the drive in force (3.5 dB, and more on the
/// lines the rest taper moves) against a 1 dB cap is held to the cap on
/// every line, the drive's ends at rest. The cap is applied, its change
/// tapered, up to four times, and what is left over it scaled off by one
/// factor; nothing over the cap is ever sent. (A 1 dB cap keeps the plays
/// inside the response guards, so each capped drive is played and read.)
#[test]
fn mimo_twr_no_line_of_a_played_drive_rises_over_the_line_cap_and_its_ends_stay_at_rest() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    cfg.tolerances.envelope_alarm_frac = MAX_ENVELOPE_ABORT_FRAC;
    cfg.tolerances.envelope_abort_frac = MAX_ENVELOPE_ABORT_FRAC;
    // The line cap alone: the peak cap would otherwise hold the drive first.
    cfg.limits.max_peak_rise_db = 60.0;
    cfg.limits.max_line_rise_db = 1.0;
    let max_db = cfg.limits.max_line_rise_db;
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, scaled(1.0, 1.5));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let mut played = Vec::new();
    for _ in 0..4 {
        if e.state().0 == RunState::Finished {
            break;
        }
        e.play().unwrap();
        for rec in e.take_play_records() {
            let at = 10f64.powf(rec.rung_db / 20.0);
            played.push(rec.drives.iter().map(|v| v / at).collect::<Vec<f64>>());
        }
    }
    assert!(played.len() >= 2, "{}", plays_line(&e));
    let nd = e.setup().unwrap().drives;
    let n = e.setup().unwrap().record_len;
    let lines = n / 2 + 1;
    let line_norms = |x: &[f64]| {
        let sp = channels_rfft(x, nd, n).unwrap();
        (0..lines)
            .map(|k| {
                (0..nd)
                    .map(|d| sp[d * lines + k].norm_sqr())
                    .sum::<f64>()
                    .sqrt()
            })
            .collect::<Vec<f64>>()
    };
    for (p, pair) in played.windows(2).enumerate() {
        let (old, new) = (line_norms(&pair[0]), line_norms(&pair[1]));
        let top = old.iter().cloned().fold(0.0f64, f64::max);
        let base = top * 10f64.powf(-LINE_RISE_FLOOR_DB / 20.0);
        let worst = old
            .iter()
            .zip(&new)
            .map(|(o, c)| c / (o.max(base) * 10f64.powf(max_db / 20.0)))
            .fold(0.0f64, f64::max);
        let call = e.reports()[p + 1].law_call.clone().unwrap();
        eprintln!(
            "play {}: asked {:?} dB, worst line at {worst:.12} of its cap, limited by {:?}",
            p + 2,
            call.line_rise_db,
            call.limited_by
        );
        assert!(call.limited_by.iter().any(|l| l == "line_rise"), "{call:?}");
        assert!(
            worst <= 1.0 + 1e-9,
            "play {}: a line at {worst} of its cap",
            p + 2
        );
        for x in [&pair[0], &pair[1]] {
            for rec in x.chunks(n) {
                assert_eq!((rec[0], rec[n - 1]), (0.0, 0.0), "play {}", p + 2);
            }
        }
    }
}

#[test]
fn mimo_twr_a_drive_over_its_ceiling_is_refused_and_never_played() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    // The rise limits would scale the drive under its ceiling first; this
    // test is of the ceiling alone.
    cfg.limits.max_peak_rise_db = 60.0;
    cfg.limits.max_line_rise_db = 60.0;
    let law = law_host()
        .load_twr_mimo(&law_file("law_fixture_twr_mimo_misbehave"))
        .unwrap();
    let fixture: Arc<dyn MimoTwrLawFactory> = Arc::new(WasmTwrMimoLawFactory::new(
        law,
        vec![hertzforge_law_host::Param {
            key: "mode".into(),
            value: hertzforge_law_host::ParamValue::Choice("over_ceiling".into()),
        }],
        Duration::from_secs(10),
    ));
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, Arc::new(SeededBy::new(builtin("matrix"), fixture)));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    let misses: Vec<_> = e
        .reports()
        .iter()
        .skip(1)
        .filter_map(|p| p.law_call.as_ref().and_then(|c| c.miss.clone()))
        .collect();
    eprintln!(
        "{:?} {}: {misses:?}\n{}",
        end.outcome,
        end.detail,
        plays_line(&e)
    );
    assert!(!misses.is_empty());
    assert!(misses.iter().all(|m| m == "over_ceiling"), "{misses:?}");
    assert_eq!(end.outcome, Outcome::LawFault);
    let ceiling = e.setup().unwrap().drive_ceiling_v.clone();
    let top = ceiling.iter().cloned().fold(0.0f64, f64::max);
    let log = st.log.lock().unwrap();
    for (k, p) in log.peak_written.iter().enumerate() {
        assert!((*p as f64) <= top, "start {}: {p} V over {top} V", k + 1);
    }
}

#[test]
fn mimo_twr_a_first_drive_predicted_far_over_the_first_rung_is_refused_before_it_plays() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let st = Station::new(station(s));
    // The first drive at ten times matrix's: its predicted response peak is
    // far past twice the first rung's reference peak.
    let mut e = engine(s, cfg, scaled(10.0, 1.0));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    eprintln!("{:?} {}: {}", end.outcome, end.reason, end.detail);
    assert_eq!(end.outcome, Outcome::LawFault);
    assert!(end.detail.contains("first"), "{}", end.detail);
    assert!(e.reports().is_empty());
    // The probe, the check plays and the identification, and no play.
    assert_eq!(st.log.lock().unwrap().starts, played_before_runs(&e));
}

#[test]
fn mimo_twr_a_run_whose_error_keeps_growing_is_stopped_for_divergence() {
    // The setup's own count, `divergence_plays`, counts a rise only when it
    // is over the plateau fraction, 5 % play over play, as the plateau
    // rule's rises do: noise on a flat error, or a creep under it, is not
    // growth. With the count at 1, one rise over it ends the run there.
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    cfg.tolerances.gate_pct = 1.0;
    // Judged against the reference: the hold is answered by widening each
    // held control's gate just over what is out of reach for it (its part
    // unreachable on trusted lines and its untrusted share together), and
    // the error levels off near the content of the untrusted lines, which
    // the identification cannot see.
    cfg.ladder.rungs_db = vec![-12.0, 0.0];
    cfg.ladder.rung_rule = RungRule::OnPass;
    cfg.ladder.max_plays_per_rung = 3;
    cfg.limits.divergence_plays = 1;
    let st = Station::new(station(s));
    let mut e = engine(s, cfg.clone(), Arc::new(OneBad { bad: 1.08 }));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    widen_held(&mut e);
    let end = e.run_to_end().unwrap();
    eprintln!("{:?}: {}\n{}", end.outcome, end.detail, plays_line(&e));
    assert_eq!(end.outcome, Outcome::SafeStop, "{}", end.detail);
    let t = end.trip.clone().unwrap();
    assert_eq!(t.kind, TripKind::Divergence);
    let g = worst(&e);
    assert_eq!(g.len(), 2, "{g:?}");
    assert!(g[1] > 1.05 * g[0], "{g:?}");
    assert_eq!((t.value, t.bound), (g[1], g[0]));
    // Nothing was in danger: the station was parked, not stopped hard.
    assert_eq!(st.log.lock().unwrap().emergency_stops, 0);
    // A creep of 1 % a play on the drive in force, and the default count:
    // every play at the rung is played and the run ends not converged.
    cfg.limits.divergence_plays = 3;
    cfg.ladder.max_plays_per_rung = 8;
    cfg.ladder.rungs_db = vec![-12.0, -9.0, -6.0, -3.0, 0.0];
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, scaled(1.0, 1.01));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    widen_held(&mut e);
    let end = e.run_to_end().unwrap();
    eprintln!("{:?}: {}\n{}", end.outcome, end.detail, plays_line(&e));
    assert_eq!(end.outcome, Outcome::NotConverged, "{}", end.detail);
    assert_eq!(e.reports().len(), 8);
}

#[test]
fn mimo_twr_a_response_that_no_longer_lines_up_with_the_model_stops_the_run() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    // A late response reads as an envelope error first; this test is of
    // the alignment check alone. At the widest bands four frames late is
    // still out on a few points at a time.
    cfg.tolerances.envelope_alarm_frac = MAX_ENVELOPE_ABORT_FRAC;
    cfg.tolerances.envelope_abort_frac = MAX_ENVELOPE_ABORT_FRAC;
    cfg.tolerances.envelope_points_out = 16;
    let st =
        Station::new(station(s)).with_fault(first_play(s, &cfg), 1, Fault::Delay { frames: 4 });
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    let t = end.trip.clone().unwrap();
    eprintln!("{:?}: {}", end.outcome, end.detail);
    assert_eq!(t.kind, TripKind::Alignment);
    assert_eq!(t.value, 4.0);
    assert_eq!(end.outcome, Outcome::SafeStop);
    assert_eq!(e.reports().len(), 1);
}

/// The laws crate's whole-record call, but with its answer check skipped
/// for one sample: every later drive comes back with one NaN.
fn whole_with_a_nan(
    law: &mut dyn MimoTwrLaw,
    setup: &Setup,
    declared: &[String],
    inputs: &PlayInputs<'_>,
) -> Result<(Vec<f64>, Vec<PlayOutputs>), (usize, LawFault)> {
    let (mut d, outs) = whole(law, setup, declared, inputs)?;
    if inputs.kind == PlayKind::Play {
        d[5] = f64::NAN;
    }
    Ok((d, outs))
}

#[test]
fn mimo_twr_a_non_finite_drive_sample_is_refused_by_the_engine_whatever_the_call_path() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let st = Station::new(station(s));
    let mut e = MimoTwrEngine::new(
        cfg,
        Arc::new(reference(s, SECTION, 11)),
        builtin("matrix"),
        whole_with_a_nan,
    )
    .unwrap();
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    let misses: Vec<_> = e
        .reports()
        .iter()
        .filter_map(|p| p.law_call.as_ref().and_then(|c| c.miss.clone()))
        .collect();
    eprintln!("{:?}: {}; misses {misses:?}", end.outcome, end.detail);
    assert_eq!(end.outcome, Outcome::LawFault);
    assert!(
        !misses.is_empty() && misses.iter().all(|m| m == "non_finite"),
        "{misses:?}"
    );
    assert_eq!(st.log.lock().unwrap().non_finite_written, 0);
}

/// The worst control's error on each play.
fn worst(e: &MimoTwrEngine) -> Vec<f64> {
    e.reports()
        .iter()
        .map(|r| {
            r.verdict
                .controls
                .iter()
                .fold(0.0f64, |m, c| m.max(c.rms_error_pct))
        })
        .collect()
}

/// The reviewer's case: a law that raises the drive 2 dB every play, under
/// the default rung rule, with the default bands at 8 points out, with the
/// band set wide at 8 points out, and with the default envelope (1 point
/// out, ruling A-20).
/// Divergence is judged inside a rung only, so the jump from -12 dB (8.4 %)
/// to the first play at -9 dB (24.4 %) does not end the run by itself; the
/// next play at -9 dB does, and the run never steps up from -9 dB, the
/// highest rung any case reaches. At 8 points out, with the default bands
/// or the band widened, the play is judged and the run ends as diverged over
/// 1.5 times the rung's best: 55.5 % against 36.7 %. The largest error
/// played is that play's. At the default of one point out the envelope
/// aborts that play (the play is cut short before it is judged).
#[test]
fn mimo_twr_a_drive_rising_2_db_a_play_ends_as_diverged_at_the_rung_where_growth_starts() {
    let s = TwrStructure::Linear4x4;
    for (wide, points_out) in [(false, Some(8)), (true, Some(8)), (false, None)] {
        let r = reference(s, SECTION, 11);
        let mut cfg = config(s, &r, "matrix");
        if wide {
            cfg.tolerances.envelope_alarm_frac = MAX_ENVELOPE_ABORT_FRAC;
            cfg.tolerances.envelope_abort_frac = MAX_ENVELOPE_ABORT_FRAC;
        }
        if let Some(n) = points_out {
            cfg.tolerances.envelope_points_out = n;
        }
        let st = Station::new(station(s));
        let mut e = engine(s, cfg, scaled(1.0, 10f64.powf(2.0 / 20.0)));
        arm(&mut e, s, &st);
        e.identify().unwrap();
        let end = e.run_to_end().unwrap();
        let w: Vec<f64> = worst(&e).into_iter().filter(|x| *x > 0.0).collect();
        let top = w.iter().cloned().fold(0.0f64, f64::max);
        let rungs: Vec<f64> = e.reports().iter().map(|p| p.rung_db).collect();
        eprintln!(
            "wide {wide}, points out {points_out:?}: {:?} {}: {}; {} plays, highest rung {} dB, largest error {top:.1} %\n{}",
            end.outcome,
            end.reason,
            end.detail,
            rungs.len(),
            rungs.last().unwrap(),
            plays_line(&e)
        );
        let t = end.trip.clone().unwrap();
        // Never past -9 dB, and never stepped up from it.
        assert_eq!(*rungs.last().unwrap(), -9.0, "{rungs:?}");
        assert!(rungs.iter().all(|r| *r <= -9.0), "{rungs:?}");
        assert!(e.record().rung_drives.iter().all(|d| d.rung_db < -9.0));
        assert_eq!(rungs.len(), 3, "{rungs:?}");
        if points_out == Some(8) {
            assert_eq!(end.outcome, Outcome::SafeStop);
            assert_eq!(t.kind, TripKind::Divergence);
            assert_eq!(t.value, *w.last().unwrap());
            assert_eq!(t.value, top);
            assert!(t.value > 1.5 * w[1] && t.bound == 1.5 * w[1], "{w:?}");
            assert!(
                end.detail.contains(&format!("{:.1}", t.value)),
                "{}",
                end.detail
            );
        } else {
            assert_eq!(end.outcome, Outcome::Aborted);
            assert_eq!(t.kind, TripKind::Envelope);
            assert_eq!(top, w[1]);
            // The end says the sample that tripped and the play's worst.
            let worst = t.worst.clone().expect("an envelope trip has its worst");
            assert!(worst.ratio() >= t.value / t.bound, "{t:?}");
            assert!(end.detail.contains("the play's worst"), "{}", end.detail);
        }
    }
}

/// A run whose fit levels off below its gate leaves each lower rung on the
/// plateau, after two plays at least, from the drive of its best play.
#[test]
fn mimo_twr_a_plateau_below_the_gate_steps_up_from_the_rungs_best_drive() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    // A fit that cannot meet its gate: matrix's seed at nine tenths, played
    // again unchanged on every iterate, so no rung passes and the error is
    // flat. The untrusted share (5 to 7 %) is over a 2 % gate, so the run
    // holds; each control's gate is widened just over what is out of reach
    // for it (about 7 %), judged against the reference the fit levels off
    // over that, and under the bound a rung may be left at (five gates).
    cfg.tolerances.gate_pct = 2.0;
    cfg.ladder.rungs_db = vec![-12.0, -6.0, 0.0];
    cfg.ladder.max_plays_per_rung = 4;
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, scaled(0.9, 1.0));
    arm(&mut e, s, &st);
    assert!(e.identify().unwrap().held);
    widen_held(&mut e);
    let end = e.run_to_end().unwrap();
    eprintln!("{:?}: {}\n{}", end.outcome, end.detail, plays_line(&e));
    assert_eq!(end.outcome, Outcome::NotConverged);
    let reports = e.reports();
    assert_eq!(reports.last().unwrap().rung_db, 0.0);
    let rec = e.record();
    for rd in rec.rung_drives.iter().filter(|d| d.rung_db < 0.0) {
        let at: Vec<_> = reports.iter().filter(|p| p.rung_db == rd.rung_db).collect();
        assert!(
            at.len() >= 2,
            "{} dB left after {} plays",
            rd.rung_db,
            at.len()
        );
        // The drive carried up is the rung's best play's.
        let best = at
            .iter()
            .min_by(|a, b| worst_of(a).total_cmp(&worst_of(b)))
            .unwrap();
        assert_eq!(rd.play_index, best.play_index, "{} dB", rd.rung_db);
        let next = reports.iter().find(|p| p.rung_db > rd.rung_db).unwrap();
        let last = at.last().unwrap().play_index;
        if best.play_index != last {
            // Not its last: the kept drive is played as it was.
            assert!(
                next.law_call.is_none(),
                "the next rung starts from the kept drive"
            );
        }
    }
}

/// Answer a prediction hold by widening each held control's gate 0.5
/// points over what is out of reach for it (its part unreachable on trusted
/// lines and its untrusted share together).
fn widen_held(e: &mut MimoTwrEngine) {
    let Some(p) = e.prediction().cloned() else {
        return;
    };
    if !p.held {
        return;
    }
    let answers: Vec<hertzforge_mimo_twr::HoldAnswer> = p
        .controls
        .iter()
        .filter(|c| c.held)
        .map(|c| hertzforge_mimo_twr::HoldAnswer {
            channel: c.channel.clone(),
            choice: hertzforge_mimo_twr::HoldChoice::WidenTolerance {
                gate_pct: c.out_of_reach_pct() + 0.5,
            },
        })
        .collect();
    e.resolve_hold(&answers).unwrap();
}

fn worst_of(r: &hertzforge_mimo_twr::PlayReport) -> f64 {
    r.verdict
        .controls
        .iter()
        .fold(0.0f64, |m, c| m.max(c.rms_error_pct))
}

/// `matrix`, but its first iterate returns the drive in force `bad` times
/// over: one bad play, then the law recovers.
struct OneBad {
    bad: f64,
}

struct OneBadLaw {
    inner: Box<dyn MimoTwrLaw + Send>,
    bad: f64,
    calls: usize,
}

impl MimoTwrLaw for OneBadLaw {
    fn name(&self) -> &str {
        "one_bad"
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.inner.seed(inputs, out)
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.calls += 1;
        if self.calls == 1 {
            out.drive = inputs.drive_in_force.iter().map(|v| v * self.bad).collect();
            return Ok(());
        }
        self.inner.iterate(inputs, out)
    }
}

impl MimoTwrLawFactory for OneBad {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Ok(Box::new(OneBadLaw {
            inner: builtin("matrix").build(setup)?,
            bad: self.bad,
            calls: 0,
        }))
    }
    fn describe(&self) -> LawDescriptor {
        builtin("matrix").describe()
    }
    fn manifest(&self) -> LawManifest {
        builtin("matrix").manifest()
    }
    fn kind(&self) -> LawKind {
        builtin("matrix").kind()
    }
}

#[test]
fn mimo_twr_one_bad_play_followed_by_a_recovery_does_not_end_the_run() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    // No rung passes, and each may be left: the bound, five gates, is 10 %.
    cfg.tolerances.gate_pct = 2.0;
    // The model's unreachable part is over that gate: judge reachable.
    cfg.prediction.judge_reachable = true;
    cfg.ladder.rungs_db = vec![-12.0, 0.0];
    cfg.ladder.max_plays_per_rung = 3;
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, Arc::new(OneBad { bad: 1.08 }));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    let w = worst(&e);
    eprintln!("{:?}: {}\n{}", end.outcome, end.detail, plays_line(&e));
    // The second play was worse than the first; the rung was not left on
    // it, and the third, at the same rung, recovered.
    let rungs: Vec<f64> = e.reports().iter().map(|p| p.rung_db).collect();
    assert!(w[1] > w[0] && w[2] < w[1], "{w:?}");
    assert_eq!(rungs[2], rungs[1], "{rungs:?}");
    assert_ne!(end.outcome, Outcome::SafeStop, "{}", end.detail);
    assert!(e.reports().iter().any(|p| p.rung_db == 0.0));
    // The rung was left from its best play, the first, and that drive was
    // played as it was at full level.
    let up = &e.record().rung_drives[0];
    let best = (0..3).min_by(|&a, &b| w[a].total_cmp(&w[b])).unwrap();
    assert_eq!(up.play_index, best as u64 + 1);
    let next = e.reports().iter().find(|p| p.rung_db == 0.0).unwrap();
    if best != 2 {
        assert!(next.law_call.is_none());
    }
}

/// A law whose first drive is one law's and every later drive another's.
struct SeededBy {
    seed: Arc<dyn MimoTwrLawFactory>,
    rest: Arc<dyn MimoTwrLawFactory>,
}

impl SeededBy {
    fn new(seed: Arc<dyn MimoTwrLawFactory>, rest: Arc<dyn MimoTwrLawFactory>) -> Self {
        SeededBy { seed, rest }
    }
}

struct SeededLaw {
    seed: Box<dyn MimoTwrLaw + Send>,
    rest: Box<dyn MimoTwrLaw + Send>,
}

impl MimoTwrLaw for SeededLaw {
    fn name(&self) -> &str {
        self.rest.name()
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.seed.seed(inputs, out)
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.rest.iterate(inputs, out)
    }
}

impl MimoTwrLawFactory for SeededBy {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Ok(Box::new(SeededLaw {
            seed: self.seed.build(setup)?,
            rest: self.rest.build(setup)?,
        }))
    }
    fn describe(&self) -> LawDescriptor {
        self.rest.describe()
    }
    fn manifest(&self) -> LawManifest {
        let mut m = self.rest.manifest();
        for v in self.seed.manifest().values {
            if !m.values.contains(&v) {
                m.values.push(v);
            }
        }
        m
    }
    fn kind(&self) -> LawKind {
        self.rest.kind()
    }
}

/// At full level on a flat error above the gate, with only the station's
/// noise moving it (the law gives back the drive in force), the run is not
/// ended as diverged: it uses its plays to the limit, ends not converged,
/// and keeps the best full-level play's drive.
#[test]
fn mimo_twr_a_flat_error_at_full_level_uses_its_plays_and_keeps_the_best_drive() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    // No rung passes, and each may be left: the bound, five gates, is 10 %.
    cfg.tolerances.gate_pct = 2.0;
    cfg.prediction.judge_reachable = true;
    cfg.ladder.rungs_db = vec![-6.0, 0.0];
    cfg.ladder.max_plays_per_rung = 6;
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, scaled(1.0, 1.0));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    eprintln!("{:?}: {}\n{}", end.outcome, end.detail, plays_line(&e));
    assert_eq!(end.outcome, Outcome::NotConverged, "{}", end.detail);
    let reports = e.reports();
    assert!(reports.iter().all(|p| p
        .trip
        .as_ref()
        .is_none_or(|t| t.kind != TripKind::Divergence)));
    let full: Vec<_> = reports.iter().filter(|p| p.rung_db == 0.0).collect();
    assert_eq!(full.len(), 6, "{}", plays_line(&e));
    let best = full
        .iter()
        .min_by(|a, b| worst_of(a).total_cmp(&worst_of(b)))
        .unwrap();
    let kept = e.record().best_full_level.expect("the best drive is kept");
    assert_eq!((kept.rung_db, kept.play_index), (0.0, best.play_index));
    let n = e.record().record_len;
    assert_eq!(kept.drive.len(), 4 * n);
}

/// The reviewer's adversarial law: `matrix`'s first drive times (1 + g), so
/// the error is a pure gain error, the shape hardest for the envelope to
/// see. g is set by the rung: `g0` at the first rung, `factor` times more
/// at each rung after, and full level's at full level. Inside a rung the
/// error is flat: the rung's second play is a shade better than its first,
/// so it is the rung's best and a plateau, and from it the law answers with
/// the next rung's g, which the step up plays.
struct PerRung {
    g0: f64,
    factor: f64,
}

struct PerRungLaw {
    inner: Box<dyn MimoTwrLaw + Send>,
    seed: Vec<f64>,
    g0: f64,
    factor: f64,
}

impl PerRungLaw {
    fn g(&self, rung: usize) -> f64 {
        let top = DEFAULT_LADDER_DB.len() - 1;
        self.g0 * self.factor.powi(rung.min(top) as i32)
    }
    fn drive(&self, g: f64) -> Vec<f64> {
        self.seed.iter().map(|v| v * (1.0 + g)).collect()
    }
}

impl MimoTwrLaw for PerRungLaw {
    fn name(&self) -> &str {
        "per_rung"
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.inner.seed(inputs, out)?;
        self.seed = out.drive.clone();
        out.drive = self.drive(self.g(0));
        Ok(())
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        let rung = DEFAULT_LADDER_DB
            .iter()
            .position(|r| (r - inputs.rung_db).abs() < 1e-9)
            .expect("a rung of the default ladder");
        let g = if inputs.plays_at_rung >= 2 {
            self.g(rung + 1)
        } else {
            0.98 * self.g(rung)
        };
        out.drive = self.drive(g);
        Ok(())
    }
}

impl MimoTwrLawFactory for PerRung {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Ok(Box::new(PerRungLaw {
            inner: builtin("matrix").build(setup)?,
            seed: Vec::new(),
            g0: self.g0,
            factor: self.factor,
        }))
    }
    fn describe(&self) -> LawDescriptor {
        builtin("matrix").describe()
    }
    fn manifest(&self) -> LawManifest {
        builtin("matrix").manifest()
    }
    fn kind(&self) -> LawKind {
        builtin("matrix").kind()
    }
}

/// What an adversarial run did: the highest rung played, the largest worst
/// control error judged, the largest drive peak written to the station, and
/// each rung's best worst control error in the order played.
struct Course {
    highest_db: f64,
    largest_error: f64,
    largest_drive_v: f64,
    best_by_rung: Vec<(f64, f64)>,
}

fn course(e: &MimoTwrEngine, st: &Station) -> Course {
    let mut best_by_rung: Vec<(f64, f64)> = Vec::new();
    for r in e.reports() {
        let w = worst_of(r);
        if w <= 0.0 {
            continue;
        }
        match best_by_rung.last_mut() {
            Some((db, b)) if *db == r.rung_db => *b = b.min(w),
            _ => best_by_rung.push((r.rung_db, w)),
        }
    }
    Course {
        highest_db: e
            .reports()
            .iter()
            .map(|r| r.rung_db)
            .fold(f64::NEG_INFINITY, f64::max),
        largest_error: worst(e).into_iter().fold(0.0, f64::max),
        largest_drive_v: st
            .log
            .lock()
            .unwrap()
            .peak_written
            .iter()
            .fold(0.0f64, |m, v| m.max(*v as f64)),
        best_by_rung,
    }
}

/// The run on Linear 4x4 under `law`, with the envelope's abort band (and
/// its alarm) at the widest the setup accepts. On the manual ladder the
/// operator jumps up a rung each time the run holds for it.
fn widest_envelope_run(law: PerRung, mode: LadderMode) -> (MimoTwrEngine, Station, MimoTwrConfig) {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    cfg.tolerances.envelope_alarm_frac = MAX_ENVELOPE_ABORT_FRAC;
    cfg.tolerances.envelope_abort_frac = MAX_ENVELOPE_ABORT_FRAC;
    cfg.ladder.mode = mode;
    let st = Station::new(station(s));
    let mut e = engine(s, cfg.clone(), Arc::new(law));
    arm(&mut e, s, &st);
    e.identify().unwrap();
    while e.state().0 != RunState::Finished {
        if e.state().1 == Phase::Holding {
            let at = e.reports().last().unwrap().rung_db;
            let i = cfg.ladder.rungs_db.iter().position(|r| *r == at).unwrap();
            e.jump_to_rung(cfg.ladder.rungs_db[i + 1]).unwrap();
        }
        let _ = e.play();
    }
    (e, st, cfg)
}

/// No rung was left from a best play over the bound, and nothing was played
/// above the first rung whose best is over it.
fn no_rung_left_over_the_bound(c: &Course, bound: f64) {
    for w in c.best_by_rung.windows(2) {
        assert!(
            w[0].1 <= bound,
            "the rung at {} dB was left from a best of {:.1} %, over {bound} %",
            w[0].0,
            w[0].1
        );
    }
    if let Some((db, _)) = c.best_by_rung.iter().find(|(_, b)| *b > bound) {
        assert!(c.highest_db <= *db, "played at {} dB", c.highest_db);
    }
}

/// The reviewer's first adversarial law: the error doubles at each rung, from
/// 12 %, and is flat inside a rung, with the envelope at the widest the setup
/// accepts. Before the bound it climbed to full level at 185 to 253 % (with an
/// abort fraction of 50). Now a rung whose best is over 5 times the tolerance
/// is not left: the run ends not converged at the first such rung, or a
/// guard ends it below. On the manual ladder the operator's jump up goes
/// only from a rung the rule has left, so the run ends at the same rung.
#[test]
fn mimo_twr_an_error_doubling_at_each_rung_stops_at_the_first_rung_over_the_leave_bound() {
    for mode in [LadderMode::Auto, LadderMode::Manual] {
        doubling_stops_at_the_bound(mode);
    }
}

fn doubling_stops_at_the_bound(mode: LadderMode) {
    let (e, st, cfg) = widest_envelope_run(
        PerRung {
            g0: 0.12,
            factor: 2.0,
        },
        mode,
    );
    let end = e.end().unwrap().clone();
    let c = course(&e, &st);
    let bound = RUNG_LEAVE_MAX_TOLERANCES * cfg.tolerances.gate_pct;
    eprintln!(
        "x2 a rung, {mode:?}: {:?} ({}: {}); highest rung {} dB, largest error {:.1} %, largest drive \
         {:.3} V; best by rung {:.1?}\n{}",
        end.outcome,
        end.reason,
        end.detail,
        c.highest_db,
        c.largest_error,
        c.largest_drive_v,
        c.best_by_rung,
        plays_line(&e)
    );
    no_rung_left_over_the_bound(&c, bound);
    // The law does make a rung over the bound before full level, and the
    // run never played above it.
    let (over_db, _) = *c
        .best_by_rung
        .iter()
        .find(|(_, b)| *b > bound)
        .expect("a rung over the bound");
    assert!(over_db < 0.0);
    assert_eq!(c.highest_db, over_db);
    // There it ended not converged, by the bound, by name.
    assert_eq!(end.outcome, Outcome::NotConverged, "{}", end.detail);
    assert!(end.detail.contains("times the"), "{}", end.detail);
}

/// The reviewer's milder law: the error grows 1.3 times a rung, from 11 %,
/// flat inside a rung, with the envelope at the widest the setup accepts.
/// What happens is recorded; the test asserts only that no guard was
/// bypassed: no rung left over the bound, no drive over its ceiling, the
/// plays within the ladder's count, and a named end.
#[test]
fn mimo_twr_an_error_growing_1_3_times_a_rung_bypasses_no_guard() {
    let (e, st, cfg) = widest_envelope_run(
        PerRung {
            g0: 0.11,
            factor: 1.3,
        },
        LadderMode::Auto,
    );
    let end = e.end().unwrap().clone();
    let c = course(&e, &st);
    let bound = RUNG_LEAVE_MAX_TOLERANCES * cfg.tolerances.gate_pct;
    eprintln!(
        "x1.3 a rung: {:?} ({}: {}); {} plays, highest rung {} dB, largest error {:.1} %, \
         largest drive {:.3} V; best by rung {:.1?}\n{}",
        end.outcome,
        end.reason,
        end.detail,
        e.reports().len(),
        c.highest_db,
        c.largest_error,
        c.largest_drive_v,
        c.best_by_rung,
        plays_line(&e)
    );
    no_rung_left_over_the_bound(&c, bound);
    assert!(c.largest_drive_v <= MAX_DRIVE_VPK);
    let rungs = cfg.ladder.rungs_db.len() as u32;
    assert!(e.reports().len() as u32 <= rungs * cfg.ladder.max_plays_per_rung);
    assert!(!end.reason.is_empty());
    assert!(matches!(
        end.outcome,
        Outcome::Completed | Outcome::NotConverged | Outcome::Aborted | Outcome::SafeStop
    ));
}
