//! `laws.check` of a MIMO Sine law: the laws crate's cases
//! (`hertzforge_mimo_sine_laws::check`), each run on the simulator's sine
//! structure it names and judged by that crate's `judge`, one `laws.check`
//! event as each case starts and as it ends, and the report on the wire. A law
//! file's scored verdicts are recorded against its exact file by the caller;
//! the hardware arming gate reads that record, as every other world's does.
//!
//! The check here holds every law call to the setup's budget, as a run on
//! hardware does, unless the service was made with another deadline for
//! MIMO Sine law calls on the simulator
//! ([`crate::server::ServiceOptions::mimo_sine_law_budget`], which only the
//! wire tests set). A late answer is judged by the check's `on_time`, never
//! as a law fault, and each case's line carries the law's call times.

use crate::protocol::{num, MethodError};
use hertzforge_hal::Backend;
use hertzforge_mimo_sine::MimoSineLawFactory;
use hertzforge_mimo_sine_laws::check::{
    self as mcheck, CaseMeasure, CaseVerdict, StationSpec, StructureEdit, MIMO_SINE_CHECK_VERSION,
};
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::Duration;

/// The simulator's station of a case: its sine structure, edited as the case
/// says, its delay, noise and seed.
pub fn station(spec: &StationSpec) -> Result<Box<dyn Backend>, String> {
    use hertzforge_hal_sim::plants::SineStructure;
    use hertzforge_hal_sim::PlantModel;
    let s = SineStructure::from_name(spec.structure)
        .ok_or_else(|| format!("no standard sine structure {}", spec.structure))?;
    let mut model = s.build().model;
    if spec.edit != StructureEdit::None || spec.transport_delay_s > 0.0 {
        let PlantModel::Jointed(p) = &mut model else {
            return Err(format!("{} is not a modal structure", spec.structure));
        };
        match spec.edit {
            StructureEdit::None => {}
            StructureEdit::MassLineOnly => p.modes.clear(),
            StructureEdit::MoveMode { from_hz, to_hz } => {
                let k = (0..p.modes.len())
                    .min_by(|&a, &b| {
                        (p.modes[a].f_hz - from_hz)
                            .abs()
                            .total_cmp(&(p.modes[b].f_hz - from_hz).abs())
                    })
                    .ok_or("the structure has no mode")?;
                p.modes[k].f_hz = to_hz;
            }
        }
        p.transport_delay_samples = (spec.transport_delay_s * spec.fs_hz).round() as usize;
    }
    Ok(Box::new(
        hertzforge_hal_sim::SimConfig::new()
            .sample_rate_hz(spec.fs_hz)
            .plant(model)
            .noise_level(spec.noise_g)
            .seed(spec.seed)
            .shared_clock(true)
            .build(),
    ))
}

/// One case's line in the check report, for the law named `law`: a case a
/// law set up for weakly coupled pairs runs on the weakly coupled structure
/// says so. With the case's measure `m`, the line carries the law's call
/// times: its refused answers (`misses`) and of those the late ones
/// (`late`), its calls, the slowest and the median call, and how many were
/// over the setup's budget (`over_budget`, of `budget_ms`); without one
/// (the case could not run), those are null.
pub fn case_json(v: &CaseVerdict, m: Option<&CaseMeasure>, law: &str) -> Value {
    let structure = if mcheck::PAIRED_SETUP_LAWS.contains(&law) && v.case.runs_on_pairs() {
        format!(
            "{}, on the weakly coupled structure {} (the law is set up for weakly coupled pairs)",
            v.case.describe(),
            mcheck::PAIRED_STRUCTURE
        )
    } else {
        v.case.describe().to_owned()
    };
    json!({
        "case": v.case.name(),
        "structure": structure,
        "scored": v.scored,
        "passed": v.passed,
        "failed": v.failed,
        "number": num(crate::views::round_to(v.number, 3)),
        "detail": v.detail,
        "misses": m.map(|m| m.misses),
        "late": m.map(|m| m.late_misses),
        "calls": m.map(|m| m.calls),
        "worst_call_ms": m.map(|m| num(crate::views::round_to(m.slowest_call_s * 1e3, 3))),
        "median_call_ms": m.map(|m| num(crate::views::round_to(m.median_call_s * 1e3, 3))),
        "over_budget": m.map(|m| m.calls_over_budget),
        "budget_ms": m.map(|m| num(crate::views::round_to(m.law_budget_s * 1e3, 3))),
    })
}

/// Run the check of `factory`'s law (catalog id `law_id`): every case its
/// manifest accepts, telling `progress` as each starts and ends. Every law
/// call is held to `law_budget` when given, to the setup's budget when not.
/// Returns the verdicts and each case's line in the report.
pub fn run_check(
    law_id: &str,
    factory: Arc<dyn MimoSineLawFactory>,
    law_budget: Option<Duration>,
    progress: &mut dyn FnMut(Value),
) -> Result<(Vec<CaseVerdict>, Vec<Value>), MethodError> {
    let name = factory.describe().name;
    let cases = mcheck::cases_for(&factory.manifest());
    let mut lines = Vec::with_capacity(cases.len());
    let of = cases.len();
    let mut out = Vec::with_capacity(of);
    for (index, case) in cases.into_iter().enumerate() {
        progress(
            json!({"law_id": law_id, "index": index, "of": of, "case": case.name(),
                        "state": "running", "result": null}),
        );
        // The case's run for this law, as the laws crate's own check runs
        // it: a law set up for weakly coupled pairs runs its pair cases on
        // the weakly coupled structure.
        let r = mcheck::check_case_with(case, factory.clone(), &mut station, law_budget);
        let v = r.verdict;
        let line = case_json(&v, r.measure.as_ref(), &name);
        progress(
            json!({"law_id": law_id, "index": index, "of": of, "case": case.name(),
                        "state": "done", "result": line.clone()}),
        );
        out.push(v);
        lines.push(line);
    }
    Ok((out, lines))
}

/// The `laws.check` report: passed when every scored case passed.
pub fn report_json(verdicts: &[CaseVerdict], lines: Vec<Value>, recorded: bool) -> Value {
    json!({
        "passed": !verdicts.is_empty() && mcheck::check_passed(verdicts),
        "recorded": recorded,
        "tool_version": MIMO_SINE_CHECK_VERSION,
        "cases": lines,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_mimo_sine::law::{LawDescriptor, LawManifest, LawSetup, LawValues};
    use hertzforge_mimo_sine::laws::builtin;
    use hertzforge_mimo_sine::{LawFault, MimoSineLaw, TestType, TickInputs, TickOutputs};
    use std::sync::atomic::{AtomicBool, Ordering};

    /// How late the law's first call is: twelve times the setup's budget of a
    /// quarter of the 10 ms update, as a loaded runner once held one.
    const SLOW: Duration = Duration::from_millis(30);

    /// `matrix`, offered for the stepped sine alone (so the check runs its one
    /// case), with its very first call `SLOW` late.
    struct SlowFirst(Arc<dyn MimoSineLawFactory>, Arc<AtomicBool>);

    struct SlowFirstLaw(Box<dyn MimoSineLaw + Send>, Arc<AtomicBool>);

    impl SlowFirstLaw {
        fn first_call(&self) {
            if !self.1.swap(true, Ordering::SeqCst) {
                std::thread::sleep(SLOW);
            }
        }
    }

    impl MimoSineLaw for SlowFirstLaw {
        fn name(&self) -> &str {
            "slow_first"
        }
        fn engage(
            &mut self,
            x: &TickInputs<'_>,
            o: &mut TickOutputs,
            v: &mut LawValues,
        ) -> Result<(), LawFault> {
            self.0.engage(x, o, v)?;
            self.first_call();
            Ok(())
        }
        fn tick(
            &mut self,
            x: &TickInputs<'_>,
            o: &mut TickOutputs,
            v: &mut LawValues,
        ) -> Result<(), LawFault> {
            self.0.tick(x, o, v)?;
            self.first_call();
            Ok(())
        }
    }

    impl MimoSineLawFactory for SlowFirst {
        fn build(&self, s: &LawSetup) -> Result<Box<dyn MimoSineLaw + Send>, LawFault> {
            Ok(Box::new(SlowFirstLaw(self.0.build(s)?, self.1.clone())))
        }
        fn describe(&self) -> LawDescriptor {
            self.0.describe()
        }
        fn manifest(&self) -> LawManifest {
            LawManifest {
                test_types: vec![TestType::Stepped],
                ..self.0.manifest()
            }
        }
    }

    fn check(budget: Option<Duration>) -> (CaseVerdict, Value) {
        let law = Arc::new(SlowFirst(
            builtin("matrix").unwrap(),
            Arc::new(AtomicBool::new(false)),
        ));
        let (mut v, mut lines) = run_check("slow_first", law, budget, &mut |_| {}).unwrap();
        assert_eq!(v.len(), 1, "{lines:?}");
        (v.remove(0), lines.remove(0))
    }

    /// A law whose first call comes late fails the check under the setup's
    /// budget, which a user's check holds, on that one call at the engage;
    /// under the deadline the wire tests give the service, the same law runs
    /// its whole case and passes it, and its line still reports the late call
    /// against the setup's budget. So a test's verdict does not depend on how
    /// long a loaded machine holds the law's first call.
    #[test]
    fn mimo_sine_check_a_slow_first_call_fails_only_under_the_setups_budget() {
        let (v, line) = check(None);
        assert_eq!(v.failed.as_deref(), Some("on_time"), "{line}");
        assert!(v.detail.contains("on a late answer at an engage"), "{line}");
        assert_eq!(line["calls"], 1, "{line}");

        let (v, line) = check(Some(hertzforge_engine::TEST_RELAX_COMPUTE_BUDGET));
        assert!(v.passed, "{line}");
        assert!(line["calls"].as_u64().unwrap() > 100, "{line}");
        assert!(line["over_budget"].as_u64().unwrap() >= 1, "{line}");
        assert!(
            line["worst_call_ms"].as_f64().unwrap() >= SLOW.as_secs_f64() * 1e3,
            "{line}"
        );
    }
}
