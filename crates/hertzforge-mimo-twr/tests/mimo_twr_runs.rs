//! Whole runs on the simulator's waveform replication structures, by name:
//! seed to full level, each built-in under each rung rule, the tall
//! structure's hold and its two ways on, the wide and the near-singular
//! structures, the softening plates under each rule, the repeats, a law
//! file against its native form, a record long enough to segment and the
//! band its joined drive keeps. A law that cannot pass a structure is a
//! result: those runs print how far they got and assert only that the run
//! ended under a named outcome.

mod common;

use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{
    HoldAnswer, HoldChoice, LawDescriptor, LawFault, LawKind, LawManifest, LevelRule,
    MimoTwrConfig, MimoTwrEngine, MimoTwrLaw, MimoTwrLawFactory, Outcome, Phase, PlayInputs,
    PlayKind, PlayOutputs, PlayRecord, Repeats, RestTaper, RunEnd, RunState, RungRule, Setup,
    TripKind,
};
use hertzforge_mimo_twr_law_math::spectrum::channels_rfft;
use hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory;
use hertzforge_module_abi::StationClass;
use hertzforge_shock_common::law_guard::LawClock;
use std::sync::Arc;
use std::time::Duration;

fn run(s: TwrStructure, cfg: MimoTwrConfig, law: &str) -> (MimoTwrEngine, RunEnd) {
    let r = reference(s, SECTION, 11);
    let mut e = armed(s, cfg, r, builtin(law));
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    (e, end)
}

fn cfg_of(s: TwrStructure, law: &str, rung: RungRule, level: LevelRule) -> MimoTwrConfig {
    let r = reference(s, SECTION, 11);
    let mut c = config(s, &r, law);
    c.ladder.rung_rule = rung;
    c.identification.level_rule = level;
    c
}

/// The run ended under a named outcome with every play reported.
fn ended_cleanly(e: &MimoTwrEngine, end: &RunEnd) {
    let phase = match end.outcome {
        Outcome::Aborted | Outcome::OperatorAbort | Outcome::Fault => Phase::Aborted,
        _ => Phase::Stopped,
    };
    assert_eq!(e.state(), (RunState::Finished, phase));
    assert!(!end.reason.is_empty());
    assert!(!e.reports().is_empty());
    let got = e.end().unwrap();
    assert_eq!((got.outcome, &got.reason), (end.outcome, &end.reason));
}

fn summary(e: &MimoTwrEngine, end: &RunEnd) -> String {
    let r = e.reports();
    let (Some(first), Some(last)) = (r.first(), r.last()) else {
        return format!(
            "no plays; {:?} ({}: {})",
            end.outcome, end.reason, end.detail
        );
    };
    format!(
        "{} plays; first {:.1} % at {} dB; last {:.1} % at {} dB; {:?} ({}: {})",
        r.len(),
        first.verdict.global_rms_error_pct,
        first.rung_db,
        last.verdict.global_rms_error_pct,
        last.rung_db,
        end.outcome,
        end.reason,
        end.detail
    )
}

#[test]
fn mimo_twr_a_linear_4x4_run_passes_full_level_under_the_matrix_law() {
    let s = TwrStructure::Linear4x4;
    let cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    let (e, end) = run(s, cfg, "matrix");
    eprintln!("matrix, when settled: {}", summary(&e, &end));
    ended_cleanly(&e, &end);
    assert_eq!(end.outcome, Outcome::Completed, "{}", plays_line(&e));
    let last = e.reports().last().unwrap();
    assert_eq!(last.rung_db, 0.0);
    assert!(last.verdict.passed);
    assert!(last
        .verdict
        .controls
        .iter()
        .all(|c| c.rms_error_pct <= 10.0));
    // The error fell on every play.
    let g: Vec<f64> = e
        .reports()
        .iter()
        .map(|r| r.verdict.global_rms_error_pct)
        .collect();
    assert!(g.windows(2).all(|w| w[1] < w[0]), "{g:?}");
    // The record: every rung's drive, the last drive, the law, and its call
    // on every play.
    let rec = e.record();
    assert_eq!(
        rec.rung_drives
            .iter()
            .map(|d| d.rung_db)
            .collect::<Vec<_>>(),
        vec![-12.0, -9.0, -6.0, -3.0, 0.0]
    );
    assert!(rec.last_drive.is_some());
    assert_eq!(rec.law.unwrap().descriptor.id, "matrix");
    // Every play reports the call that gave its drive.
    assert!(e.reports().iter().all(|r| r.law_call.is_some()));
    assert_eq!(e.reports()[0].law_call.as_ref().unwrap().call, "seed");
    assert!(last.readings.condition_max >= 1.0);
    assert!(last.readings.opposition_ratio >= 1.0 - 1e-9);
    assert!(last.readings.controls.iter().all(|c| c.correlation > 0.99));
}

#[test]
fn mimo_twr_each_built_in_on_the_linear_4x4_under_each_rung_rule_reports_how_far_it_got() {
    let s = TwrStructure::Linear4x4;
    for law in ["matrix", "gradient", "paired"] {
        for rule in [RungRule::OnPass, RungRule::WhenSettled] {
            let cfg = cfg_of(s, law, rule, LevelRule::UnderReference);
            let (e, end) = run(s, cfg, law);
            eprintln!("{law}, {}: {}", rule.as_str(), summary(&e, &end));
            ended_cleanly(&e, &end);
        }
    }
}

#[test]
fn mimo_twr_the_softening_plates_under_each_level_rule_and_each_rung_rule_are_reported() {
    for s in [
        TwrStructure::SofteningMild4x4,
        TwrStructure::SofteningModerate4x4,
    ] {
        for level in [LevelRule::UnderReference, LevelRule::FirstRungDrive] {
            for rung in [RungRule::OnPass, RungRule::WhenSettled] {
                let cfg = cfg_of(s, "matrix", rung, level);
                let (e, end) = run(s, cfg, "matrix");
                let id = e.record().identification.unwrap();
                eprintln!(
                    "{}, {}, {}: identification at {:.1?} dB; {}\n{}",
                    s.name(),
                    level.as_str(),
                    rung.as_str(),
                    id.control_level_db,
                    summary(&e, &end),
                    plays_line(&e)
                );
                ended_cleanly(&e, &end);
                // A structure that changes with level runs to an honest end:
                // its rung changes raise the first play's error, which is
                // not divergence. It completes, or spends its plays.
                assert!(
                    matches!(end.outcome, Outcome::Completed | Outcome::NotConverged),
                    "{}: {:?} {}",
                    s.name(),
                    end.outcome,
                    end.detail
                );
            }
        }
    }
}

#[test]
fn mimo_twr_a_tall_6x3_is_held_before_the_first_play_then_runs_under_each_way_on() {
    let s = TwrStructure::Tall6x3;
    let r = reference(s, SECTION, 11);
    let cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    let held = |cfg: MimoTwrConfig| {
        let mut e = armed(s, cfg, r.clone(), builtin("matrix"));
        let p = e.identify().unwrap().clone();
        assert!(p.held);
        assert_eq!(e.state(), (RunState::Held, Phase::PredictionHold));
        // Nothing plays while held.
        assert!(e.play().is_err());
        assert!(e.reports().is_empty());
        (e, p)
    };
    let (mut e, p) = held(cfg.clone());
    let over: Vec<_> = p.controls.iter().filter(|c| c.held).cloned().collect();
    assert!(!over.is_empty());
    for c in &p.controls {
        assert_eq!(c.held, c.out_of_reach_pct() > c.gate_pct, "{}", c.channel);
    }
    eprintln!(
        "tall 6x3 unreachable: {:.1?} %",
        p.controls
            .iter()
            .map(|c| c.unreachable_pct)
            .collect::<Vec<_>>()
    );
    // A widened gate must be over the unreachable part.
    let low = HoldAnswer {
        channel: over[0].channel.clone(),
        choice: HoldChoice::WidenTolerance {
            gate_pct: over[0].unreachable_pct - 1.0,
        },
    };
    assert_eq!(e.resolve_hold(&[low]).unwrap_err().reason(), "hold_answer");
    // An answer for only some held controls is refused.
    if over.len() > 1 {
        let one = HoldAnswer {
            channel: over[0].channel.clone(),
            choice: HoldChoice::JudgeReachable,
        };
        assert!(e.resolve_hold(&[one]).is_err());
    }
    // First way on: judge each held control against the reachable reference.
    let (mut e, _) = held(cfg.clone());
    let answers: Vec<HoldAnswer> = over
        .iter()
        .map(|c| HoldAnswer {
            channel: c.channel.clone(),
            choice: HoldChoice::JudgeReachable,
        })
        .collect();
    assert!(!e.resolve_hold(&answers).unwrap().held);
    assert_eq!(e.state().1, Phase::AwaitingReview);
    let end = e.run_to_end().unwrap();
    eprintln!("tall 6x3, judged reachable: {}", summary(&e, &end));
    ended_cleanly(&e, &end);
    // The watch follows what a control is judged against: no envelope trip
    // on a control judged against its reachable reference.
    assert!(
        e.reports()
            .iter()
            .all(|r| r.trip.as_ref().map(|t| t.kind) != Some(TripKind::Envelope)),
        "{}",
        plays_line(&e)
    );
    assert_eq!(e.record().hold_answers, answers);
    // Second way on: widen each held control's gate past its unreachable
    // part.
    let (mut e, _) = held(cfg);
    let answers: Vec<HoldAnswer> = over
        .iter()
        .map(|c| HoldAnswer {
            channel: c.channel.clone(),
            choice: HoldChoice::WidenTolerance {
                gate_pct: c.unreachable_pct + 10.0,
            },
        })
        .collect();
    e.resolve_hold(&answers).unwrap();
    let end = e.run_to_end().unwrap();
    eprintln!("tall 6x3, gates widened: {}", summary(&e, &end));
    ended_cleanly(&e, &end);
    let gates = e.setup().unwrap().tolerance.gate_pct.clone();
    for c in &over {
        let i: usize = c.channel.parse().unwrap();
        assert_eq!(gates[i], c.unreachable_pct + 10.0);
    }
}

/// Answering the hold is all or nothing: answers the engine refuses change
/// no gate, not even the gate of a control answered well before the one
/// refused. On the tall 6x3 every held control but the last is given a
/// widened gate that is taken on its own and the last a gate under its out
/// of reach part; that is refused. Every held control is then judged against
/// its reachable reference, and the first play's setup carries the gates the
/// run was configured with.
#[test]
fn mimo_twr_a_refused_hold_answer_changes_no_gate() {
    let s = TwrStructure::Tall6x3;
    let r = reference(s, SECTION, 11);
    let cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    let mut e = armed(s, cfg, r, builtin("matrix"));
    let p = e.identify().unwrap().clone();
    let over: Vec<_> = p.controls.iter().filter(|c| c.held).cloned().collect();
    assert!(over.len() > 1, "the tall 6x3 holds one control only: {p:?}");
    let last = over.len() - 1;
    let mixed: Vec<HoldAnswer> = over
        .iter()
        .enumerate()
        .map(|(k, c)| HoldAnswer {
            channel: c.channel.clone(),
            choice: HoldChoice::WidenTolerance {
                gate_pct: if k == last {
                    c.out_of_reach_pct() - 1.0
                } else {
                    c.out_of_reach_pct() + 20.0
                },
            },
        })
        .collect();
    let err = e.resolve_hold(&mixed).unwrap_err();
    assert_eq!(err.reason(), "hold_answer", "{err}");
    assert!(
        err.to_string()
            .contains(&format!("is not over {}'s", over[last].channel)),
        "{err}"
    );
    assert_eq!(e.state(), (RunState::Held, Phase::PredictionHold));
    assert_eq!(e.prediction(), Some(&p));
    let answers: Vec<HoldAnswer> = over
        .iter()
        .map(|c| HoldAnswer {
            channel: c.channel.clone(),
            choice: HoldChoice::JudgeReachable,
        })
        .collect();
    assert!(!e.resolve_hold(&answers).unwrap().held);
    e.play().unwrap();
    let gates = e.setup().expect("the first play built the setup");
    for (k, c) in p.controls.iter().enumerate() {
        assert_eq!(
            gates.tolerance.gate_pct[k], c.gate_pct,
            "{}: a refused answer changed its gate",
            c.channel
        );
    }
    assert_eq!(e.record().hold_answers, answers);
}

/// The hold counts what the identification cannot see: on the linear 4x4 at
/// a 5 % gate every control is reachable on its trusted lines (about 1 %),
/// but some of its reference lies on lines the model does not trust (about
/// 6 to 7 % on the default grid). Together that is over the gate, so the run
/// is held before anything plays, the note names the number and the two
/// choices, and a widened gate must be over the two together.
#[test]
fn mimo_twr_a_reference_the_identification_cannot_see_holds_the_run_with_its_share() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    cfg.tolerances.gate_pct = 5.0;
    let held = || {
        let mut e = armed(s, cfg.clone(), r.clone(), builtin("matrix"));
        let p = e.identify().unwrap().clone();
        (e, p)
    };
    let (mut e, p) = held();
    for c in &p.controls {
        eprintln!(
            "{}: unreachable {:.2} %, untrusted share {:.2} %, together {:.2} %, held {}",
            c.channel,
            c.unreachable_pct,
            c.not_judged_pct,
            c.out_of_reach_pct(),
            c.held
        );
        assert!(c.unreachable_pct < c.gate_pct, "{c:?}");
        assert_eq!(c.held, c.out_of_reach_pct() > c.gate_pct, "{c:?}");
    }
    assert!(p.held, "a share over the gate did not hold the run");
    assert_eq!(e.state(), (RunState::Held, Phase::PredictionHold));
    assert!(e.play().is_err());
    assert!(e.reports().is_empty());
    let over: Vec<_> = p.controls.iter().filter(|c| c.held).cloned().collect();
    for c in &over {
        let note = c.note.as_deref().unwrap_or_default();
        assert!(
            note.contains(&format!("{:.1} %", c.out_of_reach_pct()))
                && note.contains("reachable reference")
                && note.contains("widen"),
            "{note}"
        );
    }
    // A gate over the trusted part alone, but not over the two together, is
    // refused, for that reason: every held control is answered, each other
    // one with a gate that is taken, so nothing else can refuse the answers.
    let low_gate = 0.5 * (over[0].unreachable_pct + over[0].out_of_reach_pct());
    assert!(low_gate > over[0].unreachable_pct && low_gate < over[0].out_of_reach_pct());
    let answers: Vec<HoldAnswer> = over
        .iter()
        .enumerate()
        .map(|(k, c)| HoldAnswer {
            channel: c.channel.clone(),
            choice: HoldChoice::WidenTolerance {
                gate_pct: if k == 0 {
                    low_gate
                } else {
                    c.out_of_reach_pct() + 0.5
                },
            },
        })
        .collect();
    let err = e.resolve_hold(&answers).unwrap_err();
    assert_eq!(err.reason(), "hold_answer", "{err}");
    let words = err.to_string();
    assert!(
        words.contains(&format!("is not over {}'s", over[0].channel))
            && words.contains("out of reach"),
        "{words}"
    );
    assert_eq!(e.state(), (RunState::Held, Phase::PredictionHold));
    // A gate over the two together is taken.
    let answers: Vec<HoldAnswer> = over
        .iter()
        .map(|c| HoldAnswer {
            channel: c.channel.clone(),
            choice: HoldChoice::WidenTolerance {
                gate_pct: c.out_of_reach_pct() + 0.5,
            },
        })
        .collect();
    assert!(!e.resolve_hold(&answers).unwrap().held);
    assert_eq!(e.state().1, Phase::AwaitingReview);
    // Or each is judged against its reachable reference.
    let (mut e, _) = held();
    let answers: Vec<HoldAnswer> = over
        .iter()
        .map(|c| HoldAnswer {
            channel: c.channel.clone(),
            choice: HoldChoice::JudgeReachable,
        })
        .collect();
    assert!(!e.resolve_hold(&answers).unwrap().held);
}

/// Rms about the mean.
fn rms_about_mean(x: &[f64]) -> f64 {
    let m = x.iter().sum::<f64>() / x.len().max(1) as f64;
    (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / x.len().max(1) as f64).sqrt()
}

/// A widened control's envelope grows by its unreachable part on the lines
/// the identification trusts, and not by the share of its reference on lines
/// it does not trust: on the linear 4x4 at a 5 % gate those are about 1 %
/// and 6 to 7 %, so a widening that took in the untrusted share would be
/// several times too wide. The envelope the engine gives a display is the
/// one its watch is given.
/// The setup's switch `prediction.judge_reachable` skips the hold: the
/// prediction says so on each control it would have held, by the switch's
/// name, and records the choice on every control; a control within its
/// gate carries no such words.
#[test]
fn mimo_twr_the_judge_reachable_switch_says_in_the_prediction_which_holds_it_skipped() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    cfg.tolerances.gate_pct = 5.0;
    let mut held = armed(s, cfg.clone(), r.clone(), builtin("matrix"));
    let would: Vec<String> = held
        .identify()
        .unwrap()
        .controls
        .iter()
        .filter(|c| c.held)
        .map(|c| c.channel.clone())
        .collect();
    assert!(!would.is_empty(), "nothing would be held");
    cfg.prediction.judge_reachable = true;
    let mut e = armed(s, cfg, r, builtin("matrix"));
    let p = e.identify().unwrap().clone();
    assert!(!p.held, "the switch holds nothing");
    for c in &p.controls {
        assert!(!c.held, "{}", c.channel);
        assert_eq!(c.choice, Some(HoldChoice::JudgeReachable), "{}", c.channel);
        let note = c.note.clone().unwrap_or_default();
        let said = note.contains("prediction.judge_reachable") && note.contains("with no hold");
        assert_eq!(said, would.contains(&c.channel), "{}: {note}", c.channel);
        if said {
            assert!(note.contains("over its 5 % gate"), "{}: {note}", c.channel);
        }
    }
}

#[test]
fn mimo_twr_a_widened_control_s_envelope_grows_by_its_unreachable_part_alone() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    cfg.tolerances.gate_pct = 5.0;
    let mut e = armed(s, cfg, r, builtin("matrix"));
    let p = e.identify().unwrap().clone();
    let over: Vec<_> = p.controls.iter().filter(|c| c.held).cloned().collect();
    assert!(!over.is_empty(), "nothing was held");
    let answers: Vec<HoldAnswer> = over
        .iter()
        .map(|c| HoldAnswer {
            channel: c.channel.clone(),
            choice: HoldChoice::WidenTolerance {
                gate_pct: c.out_of_reach_pct() + 0.5,
            },
        })
        .collect();
    e.resolve_hold(&answers).unwrap();
    let env = e.envelope().expect("an envelope once predicted");
    let n = e.record().record_len;
    let own = e.reference_full().to_vec();
    for (k, c) in p.controls.iter().enumerate() {
        let ce = &env[k];
        assert_eq!(ce.channel, c.channel);
        if !c.held {
            assert_eq!(ce.basis, hertzforge_mimo_twr::EnvelopeBasis::Reference);
            assert!(ce.widening.is_empty(), "{}", c.channel);
            continue;
        }
        assert_eq!(ce.basis, hertzforge_mimo_twr::EnvelopeBasis::Widened);
        assert_eq!(ce.widening.len(), n);
        let grow_pct =
            100.0 * rms_about_mean(&ce.widening) / rms_about_mean(&own[k * n..(k + 1) * n]);
        eprintln!(
            "{}: widening {grow_pct:.2} % of the reference's rms; unreachable {:.2} %, \
             untrusted share {:.2} %",
            c.channel, c.unreachable_pct, c.not_judged_pct
        );
        assert!(c.not_judged_pct > 3.0 * c.unreachable_pct, "{c:?}");
        // The widening's rms about its mean is the unreachable part's.
        assert!(
            grow_pct < 1.5 * c.unreachable_pct + 0.1,
            "{}: the widening ({grow_pct:.2} %) took in more than the unreachable part \
             ({:.2} %)",
            c.channel,
            c.unreachable_pct
        );
    }
}

#[test]
fn mimo_twr_a_wide_3x6_run_passes_full_level_under_the_matrix_law() {
    let s = TwrStructure::Wide3x6;
    let cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    let (e, end) = run(s, cfg, "matrix");
    eprintln!("wide 3x6: {}", summary(&e, &end));
    ended_cleanly(&e, &end);
    assert_eq!(end.outcome, Outcome::Completed, "{}", plays_line(&e));
    let last = e.reports().last().unwrap();
    assert!(last.verdict.passed && last.rung_db == 0.0);
    assert!(last.readings.max_drive_share_pct < 100.0);
}

#[test]
fn mimo_twr_the_near_singular_4x4_reports_its_conditioning_and_ends_under_a_named_outcome() {
    let s = TwrStructure::NearSingular4x4;
    let r = reference(s, SECTION, 11);
    let cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    let mut e = armed(s, cfg, r, builtin("matrix"));
    let p = e.identify().unwrap().clone();
    // Drives 3 and 4 act almost alike from 395 to 445 Hz: the model's
    // condition number there is over 30.
    let worst = p
        .condition
        .iter()
        .enumerate()
        .filter(|(k, _)| (395.0..=445.0).contains(&(*k as f64 * p.grid_df_hz)))
        .fold(0.0f64, |m, (_, c)| m.max(*c));
    assert!(worst > 30.0, "{worst}");
    let end = e.run_to_end().unwrap();
    eprintln!(
        "near-singular: condition {worst:.0} at worst in 395 to 445 Hz; {}",
        summary(&e, &end)
    );
    ended_cleanly(&e, &end);
}

#[test]
fn mimo_twr_repeats_hold_the_passed_drive_unless_the_switch_keeps_the_law_correcting() {
    let s = TwrStructure::Linear4x4;
    for correct in [false, true] {
        let mut cfg = cfg_of(
            s,
            "matrix",
            RungRule::WhenSettled,
            LevelRule::UnderReference,
        );
        cfg.ladder.repeats = Repeats::Count { count: 3 };
        cfg.ladder.correct_between_repeats = correct;
        let (e, end) = run(s, cfg, "matrix");
        eprintln!("repeats, correcting {correct}: {}", summary(&e, &end));
        assert_eq!(end.outcome, Outcome::Completed, "{}", plays_line(&e));
        let reps: Vec<_> = e
            .reports()
            .iter()
            .filter(|r| r.kind == PlayKind::Repeat)
            .collect();
        assert_eq!(reps.len(), 3);
        assert!(reps.iter().all(|r| r.rung_db == 0.0));
        // A repeat's drive comes from a new call only when the switch is on.
        for r in &reps {
            assert_eq!(r.law_call.is_some(), correct, "repeat {}", r.play_index);
        }
        let rec = e.record();
        let passed = &rec.rung_drives.last().unwrap().drive;
        let last = rec.last_drive.unwrap();
        assert_eq!(&last == passed, !correct);
    }
}

#[test]
fn mimo_twr_a_law_file_and_its_native_form_give_the_same_run() {
    let s = TwrStructure::Linear4x4;
    let cfg = cfg_of(
        s,
        "matrix",
        RungRule::WhenSettled,
        LevelRule::UnderReference,
    );
    let (native, _) = run(s, cfg.clone(), "matrix");
    let loaded = law_host()
        .load_twr_mimo(&law_file("hertzforge_law_twr_mimo_matrix"))
        .unwrap();
    let file = Arc::new(WasmTwrMimoLawFactory::new(
        loaded,
        vec![],
        Duration::from_secs(30),
    ));
    let mut e = armed(s, cfg, reference(s, SECTION, 11), file);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    eprintln!("law file: {}", summary(&e, &end));
    assert_eq!(e.reports().len(), native.reports().len());
    for (a, b) in e.reports().iter().zip(native.reports()) {
        assert_eq!(a.rung_db, b.rung_db);
        let (x, y) = (
            a.verdict.global_rms_error_pct,
            b.verdict.global_rms_error_pct,
        );
        assert!(
            (x - y).abs() <= 1e-9 * y.abs().max(1.0),
            "play {}: {x} {y}",
            a.play_index
        );
    }
    let (da, db) = (
        e.record().last_drive.unwrap(),
        native.record().last_drive.unwrap(),
    );
    let worst = da
        .iter()
        .zip(&db)
        .fold(0.0f64, |m, (a, b)| m.max((a - b).abs()));
    assert!(worst <= 1e-9, "{worst}");
}

#[test]
fn mimo_twr_a_record_too_long_for_one_law_file_call_is_played_in_segments() {
    let s = TwrStructure::Linear24x12;
    // 65 536 frames at 24 controls and 12 drives is over the law file cap.
    let section = 65_536 - (2.0 * LEAD_S * s.rate_hz()) as usize;
    let r = reference(s, section, 5);
    let mut cfg = config(s, &r, "matrix");
    cfg.ladder.rungs_db = vec![-6.0, 0.0];
    cfg.ladder.max_plays_per_rung = 2;
    cfg.ladder.rung_rule = RungRule::WhenSettled;
    let loaded = law_host()
        .load_twr_mimo(&law_file("hertzforge_law_twr_mimo_matrix"))
        .unwrap();
    let file = Arc::new(WasmTwrMimoLawFactory::new(
        loaded,
        vec![],
        Duration::from_secs(60),
    ));
    let mut e = armed(s, cfg, r, file);
    let p = e.identify().unwrap().clone();
    for c in &p.controls {
        eprintln!(
            "{}: unreachable {:.1} %, not judged {:.1} %, held {}",
            c.channel, c.unreachable_pct, c.not_judged_pct, c.held
        );
        assert!(c.unreachable_pct <= 100.0, "{c:?}");
    }
    if p.held {
        let answers: Vec<HoldAnswer> = p
            .controls
            .iter()
            .filter(|c| c.held)
            .map(|c| HoldAnswer {
                channel: c.channel.clone(),
                choice: HoldChoice::JudgeReachable,
            })
            .collect();
        e.resolve_hold(&answers).unwrap();
    }
    let end = e.run_to_end().unwrap();
    eprintln!("24x12 segmented: {}", summary(&e, &end));
    let setup = e.setup().unwrap();
    assert_eq!(setup.record_len, 65_536);
    let seg = setup.segmenting.expect("the record is segmented");
    assert!(seg.count > 1, "{seg:?}");
    // The first drive came whole from the segmented seed and was played;
    // how far the run got is reported.
    let first = &e.reports()[0];
    let call = first.law_call.as_ref().unwrap();
    assert_eq!((call.call.as_str(), call.used), ("seed", true));
    assert!(call.miss.is_none());
    // The first play is judged against a target the model stands behind:
    // it gets through.
    assert!(first.trip.is_none(), "{:?}", first.trip);
    ended_cleanly(&e, &end);
}

/// A native law the engine treats as a law file: split into segments
/// whenever its law-file form would be.
struct AsLawFile(Arc<dyn MimoTwrLawFactory>);

impl MimoTwrLawFactory for AsLawFile {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        let whole = Setup {
            segmenting: None,
            ..setup.clone()
        };
        self.0.build(&whole)
    }
    fn describe(&self) -> LawDescriptor {
        self.0.describe()
    }
    fn manifest(&self) -> LawManifest {
        self.0.manifest()
    }
    fn kind(&self) -> LawKind {
        LawKind::LawFile
    }
}

/// A law clock that never moves. A segmented call on the 24 x 12 takes
/// seconds; what these runs read is the drive each call gives, not whether
/// the call kept its budget (the budget has its own tests).
struct Unhurried;

impl LawClock for Unhurried {
    fn now_s(&self) -> f64 {
        0.0
    }
}

/// The smallest record the 24 x 12 plays in segments for a law file.
const SEGMENTED_RECORD: usize = 65_536;

/// The share of `drives`' energy (`drive_ids` drives of `n` frames at
/// `fs_hz`) on the record lines outside the band, and at DC, in percent.
fn outside_share_of(drives: &[f64], nd: usize, n: usize, fs_hz: f64, band: (f64, f64)) -> f64 {
    let lines = n / 2 + 1;
    let spec = channels_rfft(drives, nd, n).unwrap();
    let (mut out, mut all) = (0.0, 0.0);
    for k in 0..lines {
        let f = k as f64 * fs_hz / n as f64;
        let inside = k > 0 && f >= band.0 && f <= band.1;
        for d in 0..nd {
            let e = spec[d * lines + k].norm_sqr();
            all += e;
            if !inside {
                out += e;
            }
        }
    }
    100.0 * out / all
}

/// The drive outside the band of one played record: every drive's energy on
/// the record lines outside the band, and at DC, in percent of all of it.
fn outside_share_pct(rec: &PlayRecord, band: (f64, f64)) -> f64 {
    outside_share_of(
        &rec.drives,
        rec.drive_ids.len(),
        rec.record_len,
        rec.fs_hz,
        band,
    )
}

/// One whole-record law call as [`recording_whole`] saw it: the drive it
/// answered (the segments joined, before any guard of the engine's).
#[derive(Clone)]
struct SeenCall {
    answer: Option<Vec<f64>>,
}

thread_local! {
    /// The calls [`recording_whole`] made on this thread.
    static SEEN: std::cell::RefCell<Vec<SeenCall>> = const { std::cell::RefCell::new(Vec::new()) };
}

/// The laws crate's whole-record call ([`whole`]), keeping what it
/// answered in [`SEEN`]. The engine makes its law calls on the
/// thread that plays.
fn recording_whole(
    law: &mut dyn MimoTwrLaw,
    setup: &Setup,
    declared: &[String],
    inputs: &PlayInputs<'_>,
) -> Result<(Vec<f64>, Vec<PlayOutputs>), (usize, LawFault)> {
    let r = whole(law, setup, declared, inputs);
    SEEN.with(|s| {
        s.borrow_mut().push(SeenCall {
            answer: r.as_ref().ok().map(|(d, _)| d.clone()),
        })
    });
    r
}

/// One play of [`ladder_run`]: its report index, its rung (dB), the share
/// of its drive's energy outside the band (percent), its drive as played
/// and that drive at 0 dB (the drive in force).
struct LadderPlay {
    play: u64,
    rung_db: f64,
    share: f64,
    drives: Vec<f64>,
    in_force: Vec<f64>,
}

/// What [`ladder_run`] gives back: the plays, the law calls in order (the
/// seed first, then the iterate after each play), and the engine.
struct LadderRun {
    plays: Vec<LadderPlay>,
    calls: Vec<SeenCall>,
    e: MimoTwrEngine,
}

/// A run of `law` on the 24 x 12 over the segmented record's length, the
/// hold answered by widening, played to its end or to `max_plays`, the
/// engine's law clock [`Unhurried`], its law calls recorded
/// ([`recording_whole`]). The record is split for a law the engine treats as
/// a law file ([`AsLawFile`] or a law file) and whole for a built-in.
fn ladder_run(
    cfg_edit: impl FnOnce(&mut MimoTwrConfig),
    law: Arc<dyn MimoTwrLawFactory>,
    max_plays: usize,
) -> LadderRun {
    SEEN.with(|s| s.borrow_mut().clear());
    let s = TwrStructure::Linear24x12;
    let section = SEGMENTED_RECORD - (2.0 * LEAD_S * s.rate_hz()) as usize;
    let r = reference(s, section, 5);
    let mut cfg = config(s, &r, "matrix");
    cfg_edit(&mut cfg);
    let mut e = MimoTwrEngine::new(cfg, Arc::new(r), law, recording_whole)
        .unwrap()
        .with_clock(Arc::new(Unhurried));
    e.arm(Box::new(station(s)), table(s), StationClass::HertzforgeSim)
        .unwrap();
    let p = e.identify().unwrap().clone();
    if p.held {
        let answers: Vec<HoldAnswer> = p
            .controls
            .iter()
            .filter(|c| c.held)
            .map(|c| HoldAnswer {
                channel: c.channel.clone(),
                choice: HoldChoice::WidenTolerance {
                    gate_pct: c.out_of_reach_pct() + 0.5,
                },
            })
            .collect();
        e.resolve_hold(&answers).unwrap();
    }
    let mut plays = Vec::new();
    while e.state().0 != RunState::Finished && plays.len() < max_plays {
        if e.state().1 == Phase::Holding {
            e.advance().unwrap();
            continue;
        }
        e.play().unwrap();
        let setup = e.setup().unwrap();
        let band = (setup.band_lo_hz, setup.band_hi_hz);
        for rec in e.take_play_records() {
            let at = 10f64.powf(rec.rung_db / 20.0);
            plays.push(LadderPlay {
                play: rec.play_index,
                rung_db: rec.rung_db,
                share: outside_share_pct(&rec, band),
                in_force: rec.drives.iter().map(|v| v / at).collect(),
                drives: rec.drives,
            });
        }
    }
    let calls = SEEN.with(|s| s.borrow_mut().split_off(0));
    LadderRun { plays, calls, e }
}

/// [`ladder_run`] on a record that must be split.
fn segmented_run(
    cfg_edit: impl FnOnce(&mut MimoTwrConfig),
    law: Arc<dyn MimoTwrLawFactory>,
    max_plays: usize,
) -> LadderRun {
    let run = ladder_run(cfg_edit, law, max_plays);
    let seg = run
        .e
        .setup()
        .unwrap()
        .segmenting
        .expect("the record is segmented");
    assert!(seg.count > 1, "{seg:?}");
    run
}

/// The rest taper of `e`'s record.
fn rest_of(e: &MimoTwrEngine) -> RestTaper {
    let st = e.setup().unwrap();
    RestTaper::new(st.record_len, st.section_start, st.section_len).unwrap()
}

/// A segmented drive carries nothing outside the band but what the rest
/// taper puts there, over a whole ladder, the seed and every iterate:
///
/// - the join itself, before the engine's guards, keeps the band to rounding:
///   every joined answer's share outside the band and at DC is at most
///   1e-12 percent (about 1e-23 percent measured, as an unsplit drive's);
///   before the join kept the band, this run's first answer read 1.628e-3
///   percent, and a 16-play ladder grew to 4.03e-3 percent;
/// - every play the guards did not limit played exactly the joined answer
///   tapered to rest (within 1e-12 of its peak), so what it carries outside
///   the band is the taper's alone, and its ends are at 0 V;
/// - the segmented drive carries no more outside the band than its unsplit
///   twin (the same law and run on the whole record, tapered the same way):
///   at most twice the twin's share on every play. The two cannot agree
///   more closely than that: the taper acts at the record's ends, where the
///   segmented and the whole-record drives differ in the band (the outer
///   segments' own wrap stands in for the record's). Measured on 2026-12-02
///   over the 10 plays: 1.42e-4 down to 3.23e-5 percent segmented, 8.06e-5
///   up to 2.67e-4 percent unsplit, the segmented share 0.12 to 1.76 times
///   the twin's.
///
/// The native law is split as its law file is (the law file gives the same
/// drive, which [`mimo_twr_a_segmented_law_file_run_and_its_native_twin_agree`]
/// checks).
#[test]
fn mimo_twr_a_segmented_drive_carries_nothing_outside_the_band_but_its_rest_taper_over_a_full_ladder(
) {
    let LadderRun { plays, calls, e } = segmented_run(
        |c| c.ladder.max_plays_per_rung = 2,
        Arc::new(AsLawFile(builtin("matrix"))),
        usize::MAX,
    );
    let twin = ladder_run(
        |c| c.ladder.max_plays_per_rung = 2,
        builtin("matrix"),
        usize::MAX,
    );
    assert!(twin.e.setup().unwrap().segmenting.is_none());
    let mut rungs: Vec<f64> = plays.iter().map(|p| p.rung_db).collect();
    rungs.dedup();
    eprintln!(
        "24x12 segmented, {} plays over the rungs {rungs:?}: {}; unsplit twin {} plays",
        plays.len(),
        e.end().map(|x| x.reason.clone()).unwrap_or_default(),
        twin.plays.len()
    );
    assert_eq!(rungs, vec![-12.0, -9.0, -6.0, -3.0, 0.0], "a full ladder");
    let st = e.setup().unwrap();
    let (nd, n, fs, band) = (
        st.drives,
        st.record_len,
        st.fs_hz,
        (st.band_lo_hz, st.band_hi_hz),
    );
    let rest = rest_of(&e);
    for (k, c) in calls.iter().enumerate() {
        let a = c.answer.as_ref().expect("every call answered");
        let joined = outside_share_of(a, nd, n, fs, band);
        eprintln!("call {k}: the join's answer {joined:.3e} % outside the band");
        assert!(joined <= 1e-12, "call {k}: {joined:e} %");
    }
    for p in &plays {
        let report = &e.reports()[p.play as usize - 1];
        // The play's drive came from the call before it: the seed for the
        // first play, the iterate after play k for play k + 1.
        let answer = calls[p.play as usize - 1].answer.clone().unwrap();
        let mut tapered = answer;
        rest.apply(&mut tapered);
        let top = tapered.iter().fold(0.0f64, |m, v| m.max(v.abs()));
        let off = p
            .in_force
            .iter()
            .zip(&tapered)
            .fold(0.0f64, |m, (x, y)| m.max((x - y).abs()));
        let twin_share = twin
            .plays
            .iter()
            .find(|q| q.play == p.play)
            .map(|q| q.share);
        eprintln!(
            "play {} at {} dB: {:.3e} % outside the band (unsplit twin {:?}); {} the tapered \
             answer within {off:.1e} of {top:.3}",
            p.play,
            p.rung_db,
            p.share,
            twin_share,
            if report.limited { "limited," } else { "played" },
        );
        for rec in p.drives.chunks(n) {
            assert_eq!((rec[0], rec[n - 1]), (0.0, 0.0), "play {}", p.play);
        }
        if !report.limited {
            assert!(off <= 1e-12 * top, "play {}: {off:e} of {top}", p.play);
        }
        let t = twin_share.expect("the twin played as many");
        assert!(
            p.share <= 2.0 * t,
            "play {}: {} % against the twin's {t} %",
            p.play,
            p.share
        );
    }
}

/// A segmented law-file run and its native twin split the same way give the
/// same run, play for play: the same rungs, drives within 1e-7 of their peak
/// (the two forms' arithmetic differs in its last bits, and each play feeds
/// the next: 9e-16 V, 1.3e-10 V and 2.0e-9 V on drives peaking near 0.7 V
/// over the three plays here on 2026-12-02), the same share outside the band
/// within 1e-6 of it (the rest taper's, the same on both), and both joins
/// keeping the band to rounding before the taper (at most 1e-12 percent of
/// each answer's energy outside the band and at DC).
#[test]
fn mimo_twr_a_segmented_law_file_run_and_its_native_twin_agree() {
    let edit = |c: &mut MimoTwrConfig| {
        c.ladder.rungs_db = vec![-6.0, 0.0];
        c.ladder.max_plays_per_rung = 2;
    };
    let loaded = law_host()
        .load_twr_mimo(&law_file("hertzforge_law_twr_mimo_matrix"))
        .unwrap();
    let file = Arc::new(WasmTwrMimoLawFactory::new(
        loaded,
        vec![],
        Duration::from_secs(60),
    ));
    let a = segmented_run(edit, file, 3);
    let b = segmented_run(edit, Arc::new(AsLawFile(builtin("matrix"))), 3);
    assert_eq!(a.plays.len(), 3);
    assert_eq!(a.plays.len(), b.plays.len());
    let st = b.e.setup().unwrap();
    let (nd, n, fs, band) = (
        st.drives,
        st.record_len,
        st.fs_hz,
        (st.band_lo_hz, st.band_hi_hz),
    );
    for (x, y) in a.plays.iter().zip(&b.plays) {
        assert_eq!((x.play, x.rung_db), (y.play, y.rung_db));
        let worst = x
            .drives
            .iter()
            .zip(&y.drives)
            .fold(0.0f64, |m, (p, q)| m.max((p - q).abs()));
        let top = y.drives.iter().fold(0.0f64, |m, v| m.max(v.abs()));
        eprintln!(
            "play {}: law file and native within {worst:e} V of {top:.3} V; outside the band \
             {:.6e} % and {:.6e} %",
            x.play, x.share, y.share
        );
        assert!(
            worst <= 1e-7 * top,
            "play {}: {worst:e} V of {top} V",
            x.play
        );
        assert!(
            (x.share - y.share).abs() <= 1e-6 * y.share,
            "play {}: {} % {} %",
            x.play,
            x.share,
            y.share
        );
    }
    for (form, run) in [("law file", &a), ("native", &b)] {
        for (k, c) in run.calls.iter().enumerate() {
            let joined = outside_share_of(c.answer.as_ref().unwrap(), nd, n, fs, band);
            eprintln!("{form} call {k}: the join's answer {joined:.3e} % outside the band");
            assert!(joined <= 1e-12, "{form} call {k}: {joined:e} %");
        }
    }
}

/// Blocker 1 stays closed on the 24 x 12: with each control's reachable
/// reference on its untrusted lines held to the reference's own magnitude
/// there (zero where no control is trusted), no control's reachable
/// reference outgrows its reference (the total it leaves out is under 100
/// percent), the three numbers agree (the total is at least the part
/// unreachable on trusted lines, and at most that with twice the untrusted
/// share), and the first play plays whole.
#[test]
fn mimo_twr_on_the_24x12_no_reachable_reference_outgrows_its_reference() {
    let s = TwrStructure::Linear24x12;
    let r = reference(s, SECTION, 5);
    let mut cfg = config(s, &r, "matrix");
    cfg.ladder.rungs_db = vec![-6.0, 0.0];
    cfg.ladder.max_plays_per_rung = 1;
    let mut e = armed(s, cfg, r, builtin("matrix"));
    let p = e.identify().unwrap().clone();
    let mut untrusted = 0;
    for c in &p.controls {
        eprintln!(
            "{}: unreachable on trusted lines {:.1} %, untrusted share {:.1} %, total {:.1} %, \
             held {}",
            c.channel, c.unreachable_pct, c.not_judged_pct, c.unreachable_total_pct, c.held
        );
        let (t, u, all) = (c.unreachable_pct, c.not_judged_pct, c.unreachable_total_pct);
        assert!(all < 100.0, "{c:?}");
        assert!(t <= all + 1e-9, "{c:?}");
        assert!(
            all * all <= t * t + 4.0 * u * u + 1e-6 * all.max(1.0).powi(2),
            "{c:?}"
        );
        if u > 0.0 {
            untrusted += 1;
        }
    }
    eprintln!("{untrusted} of 24 controls have untrusted lines in the band");
    if p.held {
        let answers: Vec<HoldAnswer> = p
            .controls
            .iter()
            .filter(|c| c.held)
            .map(|c| HoldAnswer {
                channel: c.channel.clone(),
                choice: HoldChoice::JudgeReachable,
            })
            .collect();
        e.resolve_hold(&answers).unwrap();
    }
    let end = e.run_to_end().unwrap();
    eprintln!("24x12: {}", summary(&e, &end));
    let first = &e.reports()[0];
    assert!(first.trip.is_none(), "{}", plays_line(&e));
}

/// Each play reports the rms of the drive it was given at full level: the
/// played drive's rms over every drive and frame, less the rung's scale, so
/// one play's drive can be set against another's whatever their rungs.
#[test]
fn mimo_twr_each_play_reports_its_drive_rms_at_full_level() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    cfg.ladder.rungs_db = vec![-6.0, 0.0];
    cfg.ladder.max_plays_per_rung = 2;
    let mut e = armed(s, cfg, r, builtin("matrix"));
    e.identify().unwrap();
    let mut checked = 0;
    while e.state().0 != RunState::Finished {
        if e.state().1 == Phase::Holding {
            e.advance().unwrap();
            continue;
        }
        let _ = e.play();
        for rec in e.take_play_records() {
            let rep = &e.reports()[rec.play_index as usize - 1];
            let played =
                (rec.drives.iter().map(|v| v * v).sum::<f64>() / rec.drives.len() as f64).sqrt();
            let full = played / 10f64.powf(rec.rung_db / 20.0);
            let got = rep
                .full_level_drive_rms
                .expect("every play reports its drive");
            assert!(
                (got - full).abs() <= 1e-9 * full,
                "play {}: {got} against {full}",
                rec.play_index
            );
            checked += 1;
        }
    }
    assert!(checked >= 2, "{}", plays_line(&e));
    assert!(e.reports().iter().all(|p| p.full_level_drive_rms.is_some()));
}
