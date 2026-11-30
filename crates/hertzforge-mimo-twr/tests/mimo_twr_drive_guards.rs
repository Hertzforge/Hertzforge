//! The guards on the drive a law gives and on the run's course: the rise
//! from one drive to the next, the drive ceiling, the first drive's
//! predicted response, a run whose error keeps growing, and a response that
//! no longer lines up with the model.

mod common;

use common::station::{Fault, Station};
use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{
    LawDescriptor, LawFault, LawKind, LawManifest, MimoTwrConfig, MimoTwrEngine, MimoTwrLaw,
    MimoTwrLawFactory, Outcome, PlayInputs, PlayKind, PlayOutputs, RungRule, Setup, TripKind,
};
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
    cfg.tolerances.envelope_alarm_frac = 50.0;
    cfg.tolerances.envelope_abort_frac = 100.0;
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
    cfg.prediction.judge_reachable = true;
    cfg.ladder.rungs_db = vec![-12.0, 0.0];
    cfg.ladder.rung_rule = RungRule::OnPass;
    cfg.ladder.max_plays_per_rung = 3;
    cfg.limits.divergence_plays = 1;
    let st = Station::new(station(s));
    let mut e = engine(s, cfg.clone(), Arc::new(OneBad { bad: 1.08 }));
    arm(&mut e, s, &st);
    e.identify().unwrap();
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
    // the alignment check alone.
    cfg.tolerances.envelope_alarm_frac = 50.0;
    cfg.tolerances.envelope_abort_frac = 100.0;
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

/// The reviewer's case: a law whose drive in force rises 2 dB a play, under
/// the default rung rule, with the default envelope and with it set wide.
/// The reviewer's case: a law that raises the drive 2 dB every play.
/// Divergence is judged inside a rung only, so the jump from -12 dB (8.4 %)
/// to the first play at -9 dB (24.4 %) does not end the run by itself; the
/// next play at -9 dB does, and the run never steps up from -9 dB, the
/// highest rung either case reaches. With the default envelope band the
/// envelope aborts that play (the play is cut short before it is judged);
/// with the band widened, the play is judged and the run ends as diverged
/// over 1.5 times the rung's best: 55.5 % against 36.7 %. The largest error
/// played is that play's.
#[test]
fn mimo_twr_a_drive_rising_2_db_a_play_ends_as_diverged_at_the_rung_where_growth_starts() {
    let s = TwrStructure::Linear4x4;
    for wide in [false, true] {
        let r = reference(s, SECTION, 11);
        let mut cfg = config(s, &r, "matrix");
        if wide {
            cfg.tolerances.envelope_alarm_frac = 50.0;
            cfg.tolerances.envelope_abort_frac = 100.0;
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
            "wide {wide}: {:?} {}: {}; {} plays, highest rung {} dB, largest error {top:.1} %\n{}",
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
        if wide {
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
    // A gate matrix cannot meet on this structure: no rung passes.
    cfg.tolerances.gate_pct = 1.0;
    // The model's unreachable part is over that gate: judge reachable.
    cfg.prediction.judge_reachable = true;
    cfg.ladder.rungs_db = vec![-12.0, -6.0, 0.0];
    cfg.ladder.max_plays_per_rung = 4;
    let st = Station::new(station(s));
    let mut e = engine(s, cfg, builtin("matrix"));
    arm(&mut e, s, &st);
    e.identify().unwrap();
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
    cfg.tolerances.gate_pct = 1.0;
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
    cfg.tolerances.gate_pct = 1.0;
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
