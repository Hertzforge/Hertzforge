//! The series runner (docs/series.md) against a scripted station: every row of the
//! table of rules, the two signatures, and the resumption after a stop.
//!
//! Nothing here runs a test, simulated or not: the station answers from a script.

use hertzforge_article_model::ledger::{Entry, Verdict};
use sds_control::approvals::digest;
use sds_control::series::given::{policy_sha256, Start};
use sds_control::series::runner::{ModelReport, Reached, RunReport};
use sds_control::series::{
    drive, Act, Actor, Choice, Next, Outcome, Phase, Rule, Runner, Signer, State, Station,
    StopAnswer, TestEnd, When,
};
use sds_control::series_record::SeriesRecord;
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap, VecDeque};

const MODEL: &str = "aaaa";

// ---- a series ---------------------------------------------------------------------------

const LINES: [f64; 5] = [100.0, 200.0, 400.0, 800.0, 1600.0];

fn setup(reference: &str) -> Value {
    json!({
        "title": "Random",
        "channels": {
            "controls": [{"channel": 1, "abort_db": [6, 6]}, {"channel": 2, "abort_db": [6, 6]}],
            "drives": [{"channel": 5, "ceiling_vrms": 2}],
            "limits": [{"channel": 3, "ceiling": 1.0}],
        },
        "reference": {"kind": "file", "path": reference, "sha256": reference},
        "law": {"id": "pinv_closed"},
        "schedule": {"levels": [{"db": -6}, {"db": 0}], "full_level_s": 60},
    })
}

fn curve(gauge: &str, psd: [f64; 5]) -> Value {
    json!({"gauge": gauge, "frequency_hz": LINES, "psd": psd})
}

fn policy() -> Value {
    json!({
        "format": "hertzforge-tailoring-policy/2", "by": "A. Engineer", "at": "2026-12-23",
        "basis": "notch agreement 4", "two_people": "not_required",
        "classes": {
            "feasibility": {"state": "without_person", "gauges": ["1Z", "2Z"],
                            "response_share": 0.9, "drive_share": 0.8},
            "notches": {"state": "without_person", "most": 2, "never": [[700.0, 900.0]],
                        "bands": [{"low": 150.0, "high": 1000.0, "owner": "A. Engineer",
                                   "limit_channel": "9X", "deepest_db": 9.0,
                                   "widest_octaves": 1.0, "basis": "agreed"}]},
            "reference": {"state": "without_person",
                          "bands": [{"low": 100.0, "high": 1600.0, "coherence": [0.0, 0.3],
                                     "phase_deg": [-180.0, 180.0]}]},
            "reshape": {"state": "with_person", "gauges": ["1Z"],
                        "bands": [{"low": 100.0, "high": 250.0, "up_db": 3.0, "down_db": 3.0}]},
        },
    })
}

/// The series' own name for its policy, after a change to the policy.
fn name_policy(raw: &mut Value) {
    raw["series"]["policy"]["sha256"] = json!(policy_sha256(&raw["policy"]));
}

/// A series of `names`, each a MIMO Random test that may start at level.
fn series(names: &[&str]) -> Value {
    json!({
        "format": "hertzforge-series-run/1", "name": "Bracket, vertical",
        "series": {
            "format": "hertzforge-test-series/1", "title": "", "notes": "", "environment": "Life",
            "policy": {"name": "Agreement 4", "sha256": policy_sha256(&policy())},
            "tests": names.iter().map(|n| json!({
                "name": n, "control_law": "each control by itself",
                "pass_conditions": ["within 3 dB"], "levels": [{"db": 0.0, "duration_s": 60.0}],
                "specification": {"name": n, "object": n, "revision": "B",
                                  "sha256": format!("{n} B")},
            })).collect::<Vec<_>>(),
        },
        "policy": policy(), "source": "SIM", "design": "Bracket", "unit": "SN 7",
        "model": {"find": {"setup": {"drives": [5]}, "ceiling_percent": 75.0}},
        "on_drifted": "step", "on_compared": "step",
        "tests": names.iter().map(|n| json!({
            "name": n, "module": "mimo_random", "setup": setup("issued"),
            "start_mode": "at_level",
            "issued": [curve("1Z", [0.04; 5]), curve("2Z", [0.02; 5])],
            "recipes": [{"name": "random.within_tolerance", "version": 1}],
        })).collect::<Vec<_>>(),
    })
}

// ---- the station's answers ----------------------------------------------------------------

/// A revision with a 3 dB notch at 400 Hz, inside the policy.
fn revision(test: &str) -> Value {
    json!({
        "revision": "B-t1", "issued_sha256": format!("{test} B"),
        "specification_sha256": format!("{test} B-t1"), "derivation_sha256": "derived",
        "model_hash": MODEL, "level": 3, "controls": ["1Z", "2Z"],
        "control_law": "each control by itself",
        "changes": [{"class": "notches", "start_hz": 350.0, "stop_hz": 450.0, "depth_db": 3.1}],
        "outside": [], "setup": setup("tailored"),
    })
}

fn tailored(revision: &Value) -> Outcome {
    Outcome::Tailored {
        revision: serde_json::from_value(revision.clone()).unwrap(),
    }
}

/// The control service's prediction of `setup`: the notch, and everything under its limit.
fn prediction(setup: &Value) -> Value {
    json!({
        "setup_digest": digest("mimo_random", setup), "model_hash": MODEL,
        "gauges": [{"channel": 1, "name": "1Z"}, {"channel": 2, "name": "2Z"},
                   {"channel": 3, "name": "3Z"}],
        "reference": [curve("1Z", [0.04, 0.04, 0.02, 0.04, 0.04]),
                      curve("2Z", [0.02, 0.02, 0.01, 0.02, 0.02])],
        "cross_terms_changed": false,
        "responses": [{"name": "1Z", "share": 0.5}, {"name": "2Z", "share": 0.5},
                      {"name": "3Z", "share": 0.7}],
        "drives": [{"name": "Shaker 1", "share": 0.4}],
    })
}

fn predicted(p: &Value) -> Outcome {
    Outcome::Predicted {
        prediction: serde_json::from_value(p.clone()).unwrap(),
    }
}

fn model() -> ModelReport {
    serde_json::from_value(json!({
        "content_hash": MODEL, "source": "SIM", "design": "Bracket", "unit": "SN 7",
        "closing": "current", "highest_db": -2.4,
    }))
    .unwrap()
}

/// A ledger entry of `verdict` whose worst third-octave band reads `value`.
fn entry(when: When, verdict: &str, value: f64) -> Value {
    let mut e = json!({
        "seq": 0, "time": {"unix": 1.0},
        "kind": if when == When::Before { "before_test" } else { "after_test" },
        "source": "SIM", "run": {"run_uid": "r", "test": "mimo_random"},
        "checked": {"unit_serial": "SN 7", "setup_sha256": "s"}, "setup": "same",
        "gates": {"current_below": 0.05, "changed_above": 0.10, "basis": "floor"},
        "verdict": verdict, "sorting": [], "action": {"kind": "recorded"},
    });
    if !verdict.starts_with("not_judged") {
        e["reading"] = json!({
            "method": "m/1", "whole_band_median": value,
            "worst_third_octave": {"center_hz": 400.0, "value": value},
            "resonance_shifts": [], "resonances_appeared": [], "resonances_gone": [],
            "significant_line_fraction": 1.0,
        });
    }
    e
}

fn checked(e: Value) -> Outcome {
    Outcome::Checked {
        model_hash: MODEL.into(),
        entry: serde_json::from_value::<Entry>(e).unwrap(),
        shown: Value::Null,
    }
}

fn check(when: When, verdict: &str) -> Outcome {
    let value = match verdict {
        "current" => 0.02,
        "drifted" => 0.07,
        "changed" => 0.30,
        _ => 0.06,
    };
    let mut e = entry(when, verdict, value);
    if verdict == "compared_only" {
        e["setup"] = json!("remounted");
    }
    checked(e)
}

fn verdict(result: &str) -> Value {
    json!({"seal": "sealed", "verdict": result, "limits": "as_recipe", "departures": [],
           "recipe": {"id": "random.within_tolerance", "version": 1, "digest": "d"},
           "counts": {"passed": 1, "failed": 0, "not_judged": 0}, "reasons": [], "checks": []})
}

fn completed(started: Start, result: &str) -> Outcome {
    Outcome::Completed(RunReport {
        run_uid: "r1".into(),
        folder: "2026-12-23_r1".into(),
        started,
        child_model: None,
        verdicts: vec![verdict(result)],
    })
}

/// A station that answers each step from its script, and well where it has none.
#[derive(Default)]
struct Script {
    /// By [`key`], in order.
    answers: HashMap<String, VecDeque<Outcome>>,
    acts: Vec<Act>,
    /// Entries made so far in the model's ledger.
    entries: u64,
}

/// `find`, `take`, `tailor A`, `predict A`, `read A`, `before A`, `run A`, `after A`.
fn key(act: &Act) -> String {
    match act {
        Act::FindModel { .. } => "find".into(),
        Act::TakeModel { .. } => "take".into(),
        Act::Tailor { test, .. } => format!("tailor {test}"),
        Act::Predict { test, .. } => format!("predict {test}"),
        Act::ReadRevision { test } => format!("read {test}"),
        Act::Check {
            test,
            when: When::Before,
            ..
        } => format!("before {test}"),
        Act::Check { test, .. } => format!("after {test}"),
        Act::RunTest { test, .. } => format!("run {test}"),
    }
}

impl Script {
    fn with(mut self, key: &str, outcome: Outcome) -> Script {
        self.answers
            .entry(key.into())
            .or_default()
            .push_back(outcome);
        self
    }

    fn keys(&self) -> Vec<String> {
        self.acts.iter().map(key).collect()
    }

    fn count(&self, k: &str) -> usize {
        self.keys().iter().filter(|x| *x == k).count()
    }

    /// The mode each run of `test` was given.
    fn starts(&self, wanted: &str) -> Vec<Start> {
        self.acts
            .iter()
            .filter_map(|a| match a {
                Act::RunTest { test, start, .. } if test == wanted => Some(*start),
                _ => None,
            })
            .collect()
    }
}

impl Station for Script {
    fn carry_out(&mut self, act: &Act) -> Outcome {
        self.acts.push(act.clone());
        let scripted = self
            .answers
            .get_mut(&key(act))
            .and_then(VecDeque::pop_front);
        let mut outcome = scripted.unwrap_or_else(|| match act {
            Act::FindModel { .. } => Outcome::Model(model()),
            Act::TakeModel { content_hash } => Outcome::Model(ModelReport {
                content_hash: content_hash.clone(),
                closing: None,
                ..model()
            }),
            Act::Tailor { test, .. } | Act::ReadRevision { test } => tailored(&revision(test)),
            Act::Predict { setup, .. } => predicted(&prediction(setup)),
            Act::Check { when, .. } => check(*when, "current"),
            Act::RunTest { start, .. } => completed(*start, "pass"),
        });
        // The ledger numbers its entries; a script that sets a number keeps it.
        if let Outcome::Checked { entry, .. } = &mut outcome {
            self.entries += 1;
            if entry.seq == 0 {
                entry.seq = self.entries;
            }
        }
        outcome
    }

    fn now(&self) -> f64 {
        1000.0 + self.acts.len() as f64
    }
}

// ---- people ----------------------------------------------------------------------------

fn person() -> Actor {
    Actor::Person("A. Engineer".into())
}

/// The same person by name, with the seat they hold.
fn at_the_seat() -> Signer {
    Signer {
        who: person(),
        seat: Some("Station 1".into()),
    }
}

fn sign(r: &mut Runner, wanted: Phase) {
    let Next::Sign { phase, digest, .. } = r.begin() else {
        panic!("the series waits for no signature: {:?}", r.state());
    };
    assert_eq!(phase, wanted);
    r.sign(&person(), &digest, 10.0).unwrap();
}

fn started(raw: &Value) -> Runner {
    let mut r = Runner::new(raw).unwrap();
    sign(&mut r, Phase::Series);
    r.start(&person(), 11.0).unwrap();
    r
}

/// Carry on, giving the second signature whenever it is asked for.
fn go(r: &mut Runner, s: &mut Script) -> Next {
    loop {
        match drive(r, s).unwrap() {
            Next::Sign {
                phase: Phase::Setups,
                digest,
                ..
            } => {
                r.sign(&person(), &digest, 12.0).unwrap();
                r.declare_untouched(&person(), "Nobody was at the station", 12.0)
                    .unwrap();
            }
            next => return next,
        }
    }
}

fn run(raw: &Value, s: Script) -> (Runner, Script, Next) {
    let (mut r, mut s) = (started(raw), s);
    let next = go(&mut r, &mut s);
    (r, s, next)
}

fn rules(r: &Runner) -> Vec<&str> {
    r.decisions().iter().map(|d| d.rule.as_str()).collect()
}

fn stopped_by(r: &Runner) -> Rule {
    r.stopped()
        .unwrap_or_else(|| panic!("not stopped: {:?}", rules(r)))
        .rule
}

// ---- the table --------------------------------------------------------------------------

/// Hold `value` to `schema/golden/<name>`. Run with `HERTZFORGE_WRITE_SERIES_GOLDEN=1` to
/// write it.
fn golden(name: &str, value: &Value) {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden")
        .join(name);
    if std::env::var_os("HERTZFORGE_WRITE_SERIES_GOLDEN").is_some() {
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        let text = serde_json::to_string_pretty(value).unwrap() + "\n";
        std::fs::write(&path, text).unwrap();
    }
    let held: Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
    assert_eq!(held, *value, "{name}");
}

/// Hold a series' folder to `schema/golden/<name>`, byte for byte: the report of a series
/// reads it (tests/test_report_series.py).
fn golden_folder(name: &str, folder: &std::path::Path) {
    let held = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden")
        .join(name);
    let files = |dir: &std::path::Path| -> std::collections::BTreeMap<String, String> {
        std::fs::read_dir(dir)
            .into_iter()
            .flatten()
            .map(|e| e.unwrap())
            // The lock of the service that has it loaded is no part of the record.
            .filter(|e| e.file_name() != "in-use.lock")
            .map(|e| {
                (
                    e.file_name().into_string().unwrap(),
                    std::fs::read_to_string(e.path()).unwrap(),
                )
            })
            .collect()
    };
    let now = files(folder);
    if std::env::var_os("HERTZFORGE_WRITE_SERIES_GOLDEN").is_some() {
        std::fs::create_dir_all(&held).unwrap();
        for old in files(&held).keys().filter(|f| !now.contains_key(*f)) {
            std::fs::remove_file(held.join(old)).unwrap();
        }
        for (file, text) in &now {
            std::fs::write(held.join(file), text).unwrap();
        }
    }
    assert_eq!(files(&held), now, "{name}");
}

/// One script for each rule of the table, and the series it is played on.
fn script_for(rule: Rule) -> (Value, Script) {
    use When::{After, Before};
    let one = series(&["A"]);
    let mut asks_person = series(&["A"]);
    asks_person["on_drifted"] = json!("person");
    asks_person["on_compared"] = json!("person");
    let s = Script::default;
    let failed = || Outcome::Failed {
        why: "no answer".into(),
    };
    let alarm = |when| {
        let mut e = entry(when, "drifted", 0.07);
        e["sorting"] = json!([{"pattern": "one_gauge"}]);
        checked(e)
    };
    let burst = |when| check(when, "not_judged_burst");
    let other = |f: &dyn Fn(&mut ModelReport)| {
        let mut m = model();
        f(&mut m);
        Outcome::Model(m)
    };
    let mut over = prediction(&setup("tailored"));
    over["responses"][2]["share"] = json!(0.95);
    let mut raised = prediction(&setup("tailored"));
    raised["reference"][0]["psd"][4] = json!(0.041);
    let mut later = revision("A");
    later["revision"] = json!("B-t2");
    match rule {
        Rule::ModelCurrent
        | Rule::TailoredInside
        | Rule::RevisionAsSigned
        | Rule::BeforeCurrent
        | Rule::RunCompleted
        | Rule::AfterCurrent => (one, s()),
        Rule::ModelOtherUnit => (
            one,
            s().with("find", other(&|m| m.unit = Some("SN 8".into()))),
        ),
        Rule::ModelClosing => (
            one,
            s().with("find", other(&|m| m.closing = Some(Verdict::Drifted))),
        ),
        Rule::ModelAbrupt => (
            one,
            s().with(
                "find",
                Outcome::Abrupt {
                    why: "A resonance appeared at 610 Hz at -9 dB.".into(),
                },
            ),
        ),
        Rule::ModelNotTheOne => (one, s().with("find", other(&|m| m.design = "Beam".into()))),
        Rule::ModelEnded => (
            one,
            s().with(
                "find",
                Outcome::Ended {
                    how: "aborted".into(),
                    why: "a drive over its abort".into(),
                    folder: None,
                    reached: None,
                },
            ),
        ),
        Rule::TailoredForPerson => (one, s().with("predict A", predicted(&over))),
        Rule::TailoredRefused => (one, s().with("predict A", predicted(&raised))),
        Rule::NotTailored => (
            one,
            s().with(
                "tailor A",
                Outcome::NoRevision {
                    why: "a sine specification".into(),
                },
            ),
        ),
        Rule::RevisionChanged => (one, s().with("read A", tailored(&later))),
        Rule::BeforeDriftedStep => (one, s().with("before A", check(Before, "drifted"))),
        Rule::BeforeDrifted => (asks_person, s().with("before A", check(Before, "drifted"))),
        Rule::BeforeComparedStep => (one, s().with("before A", check(Before, "compared_only"))),
        Rule::BeforeCompared => (
            asks_person,
            s().with("before A", check(Before, "compared_only")),
        ),
        Rule::BeforeAlarm => (one, s().with("before A", alarm(Before))),
        Rule::BeforeChanged => (one, s().with("before A", check(Before, "changed"))),
        Rule::BeforeSetupFault => (one, s().with("before A", check(Before, "not_judged_setup"))),
        Rule::BeforeBurstAgain => (one, s().with("before A", burst(Before))),
        Rule::BeforeBurst => (
            one,
            s().with("before A", burst(Before))
                .with("before A", burst(Before)),
        ),
        Rule::BeforeNotThis => (one, s().with("before A", check(After, "current"))),
        Rule::RunRecipe => (one, s().with("run A", completed(Start::AtLevel, "fail"))),
        Rule::RunNotJudged => (
            one,
            s().with("run A", completed(Start::AtLevel, "not_judged")),
        ),
        Rule::RunNotStarted => (
            one,
            s().with(
                "run A",
                Outcome::NotStarted {
                    why: "a sensor is out of date".into(),
                },
            ),
        ),
        Rule::RunHeld => (
            one,
            s().with(
                "run A",
                Outcome::Held {
                    why: "Shaker 1 cannot make it.".into(),
                    folder: None,
                },
            ),
        ),
        Rule::RunEnded => (one, s().with("run A", failed())),
        Rule::RunAbove => (
            one,
            s().with("before A", check(Before, "drifted"))
                .with("run A", completed(Start::AtLevel, "pass")),
        ),
        Rule::AfterDriftedStep => (one, s().with("after A", check(After, "drifted"))),
        Rule::AfterDrifted => (asks_person, s().with("after A", check(After, "drifted"))),
        Rule::AfterComparedStep => (one, s().with("after A", check(After, "compared_only"))),
        Rule::AfterCompared => (
            asks_person,
            s().with("after A", check(After, "compared_only")),
        ),
        Rule::AfterAlarm => (one, s().with("after A", alarm(After))),
        // The change was there before the test: a person went on from it.
        Rule::AfterChanged => (
            one,
            s().with("before A", checked(entry(Before, "drifted", 0.09)))
                .with("after A", checked(entry(After, "changed", 0.12))),
        ),
        Rule::AfterChangedDuring => (one, s().with("after A", check(After, "changed"))),
        Rule::AfterSetupFault => (one, s().with("after A", check(After, "not_judged_setup"))),
        Rule::AfterBurstAgain => (one, s().with("after A", burst(After))),
        Rule::AfterBurst => (
            one,
            s().with("after A", burst(After))
                .with("after A", burst(After)),
        ),
        Rule::AfterNotThis => {
            let mut e = entry(After, "current", 0.02);
            e["kind"] = json!("closing");
            (one, s().with("after A", checked(e)))
        }
        Rule::BeforeFailed => (one, s().with("before A", failed())),
        Rule::StepFailed => (one, s().with("predict A", failed())),
        // Played by hand: nothing the station answers makes it.
        Rule::PersonStopped | Rule::RevisionDeclined | Rule::SigningDeclined => (one, s()),
        Rule::SeatLost => (
            one,
            s().with(
                "before A",
                Outcome::Unattended {
                    why: "Nobody is in control.".into(),
                },
            ),
        ),
    }
}

/// Play `rule`'s script to the stop it makes, or to the end.
fn played(rule: Rule) -> (Runner, Script, Next) {
    let (raw, mut s) = script_for(rule);
    let mut r = started(&raw);
    match rule {
        Rule::PersonStopped => assert_eq!(r.stop(&person(), 20.0), StopAnswer::Stopped),
        Rule::RevisionDeclined | Rule::SigningDeclined => {
            assert!(matches!(drive(&mut r, &mut s).unwrap(), Next::Sign { .. }));
            let test = (rule == Rule::RevisionDeclined).then_some("A");
            r.decline(&person(), test, "the notch is too deep", 20.0)
                .unwrap();
        }
        _ => {}
    }
    let next = go(&mut r, &mut s);
    (r, s, next)
}

#[test]
fn every_row_of_the_table_does_what_it_says_and_is_recorded() {
    let mut table = Vec::new();
    for rule in Rule::ALL.iter().copied() {
        let (mut r, mut s, next) = played(rule);
        let name = rule.name();
        let made: Vec<_> = r.decisions().iter().filter(|d| d.rule == name).collect();
        assert_eq!(made.len(), 1, "{name}: {:?}", rules(&r));
        assert_eq!(made[0].by, Actor::Rules, "{name}");
        assert!(!made[0].did.is_empty(), "{name}");
        table.push(json!({
            "rule": name,
            "step": match rule {
                Rule::StepFailed => Some("any but check_before and run"),
                Rule::PersonStopped | Rule::SeatLost => Some("any"),
                _ => made[0].kind.as_deref(),
            },
            "choices": rule.choices(),
        }));
        if rule.choices().is_empty() {
            assert_eq!(next, Next::Completed, "{name}: {:?}", rules(&r));
        } else {
            // It is the last thing done, and a person is shown why and what they may do.
            let Next::Stopped(stop) = next else {
                panic!("{name}: {next:?}")
            };
            assert_eq!(stop.rule, rule);
            assert_eq!(stop.choices, rule.choices(), "{name}");
            assert!(stop.why.iter().all(|w| !w.is_empty()) && !stop.why.is_empty());
            assert_eq!(r.decisions().last().unwrap().rule, name);
            let acts = s.acts.len();
            assert!(matches!(go(&mut r, &mut s), Next::Stopped(_)));
            assert_eq!(
                s.acts.len(),
                acts,
                "{name}: nothing is carried out at a stop"
            );
        }
    }
    // `tests/test_series_schema.py` holds the guide's table to this file.
    golden("series_rules.json", &json!(table));
}

/// Every release of every stop, from every rule: the series goes on to its end or ends.
#[test]
fn every_stop_can_be_released_each_way_it_offers() {
    for rule in Rule::ALL.iter().copied() {
        for choice in rule.choices() {
            let (mut r, mut s, _) = played(rule);
            let said = format!("{} {}", rule.name(), choice.name());
            r.release(&person(), *choice, "looked at it", 30.0).unwrap();
            let d = r
                .decisions()
                .iter()
                .rfind(|d| d.rule == "released")
                .unwrap();
            assert_eq!(d.by, person(), "{said}");
            assert_eq!(d.reason.as_deref(), Some("looked at it"), "{said}");
            let end = go(&mut r, &mut s);
            // Going on from a run that did not complete and pass makes no completed test of it.
            let run = r
                .decisions()
                .iter()
                .any(|d| d.rule == rule.name() && d.kind.as_deref() == Some("run"));
            let ends = match choice {
                Choice::End | Choice::LeaveOut => true,
                Choice::GoOn => run,
                _ => false,
            };
            let wanted = if ends {
                (Next::Ended, State::Ended)
            } else {
                (Next::Completed, State::Completed)
            };
            assert_eq!((end, r.state()), wanted, "{said}: {:?}", rules(&r));
            let outcome = r.outcome().unwrap();
            let word = if ends {
                "Ended: 0 of 1 test"
            } else {
                "Completed: 1 of 1 test"
            };
            // A check after the test may end the series with its test completed.
            assert!(
                outcome.starts_with(word) || outcome.starts_with("Ended: 1 of 1 test"),
                "{said}: {outcome}"
            );
        }
    }
}

// ---- the scenarios ----------------------------------------------------------------------

#[test]
fn a_series_all_current_and_inside_policy_needs_a_person_only_to_sign() {
    let (r, s, next) = run(&series(&["A", "B"]), Script::default());
    assert_eq!(next, Next::Completed);
    assert_eq!(
        s.keys(),
        [
            "find",
            "tailor A",
            "predict A",
            "tailor B",
            "predict B",
            "read A",
            "before A",
            "run A",
            "after A",
            "read B",
            "before B",
            "run B",
            "after B",
        ]
    );
    assert_eq!(s.starts("A"), [Start::AtLevel]);
    assert_eq!(s.starts("B"), [Start::AtLevel]);
    let by_people: Vec<&str> = r
        .decisions()
        .iter()
        .filter(|d| d.by != Actor::Rules)
        .map(|d| d.rule.as_str())
        .collect();
    assert_eq!(
        by_people,
        [
            "signed_series",
            "started",
            "signed_setups",
            "declared_untouched"
        ]
    );
    let seqs: Vec<u64> = r.decisions().iter().map(|d| d.seq).collect();
    assert_eq!(seqs, (1..=seqs.len() as u64).collect::<Vec<_>>());
    let status = r.status();
    assert_eq!(status["state"], "completed");
    assert_eq!(status["stops"], 0);
    assert_eq!(status["runs"], json!({"done": 2, "of": 2}));
}

#[test]
fn the_highest_a_run_may_go_is_what_was_signed_and_what_every_check_allows() {
    // Signed to start in Step, a Current check does not raise it.
    let mut raw = series(&["A"]);
    raw["tests"][0]["start_mode"] = json!("step");
    let (_, s, _) = run(&raw, Script::default());
    assert_eq!(s.starts("A"), [Start::Step]);

    // Drifted: this test in Step, the next judged by its own check.
    let drifted = |k: &str, w| Script::default().with(k, check(w, "drifted"));
    let (_, s, next) = run(&series(&["A", "B"]), drifted("before A", When::Before));
    assert_eq!(next, Next::Completed);
    assert_eq!(
        (s.starts("A"), s.starts("B")),
        (vec![Start::Step], vec![Start::AtLevel])
    );

    // Drifted after a test: the next in Step though its own check is Current.
    let (_, s, _) = run(&series(&["A", "B", "C"]), drifted("after A", When::After));
    assert_eq!(s.starts("B"), [Start::Step]);
    assert_eq!(s.starts("C"), [Start::AtLevel]);

    // A drift changes neither the setup nor the model.
    let models: BTreeSet<_> = s
        .acts
        .iter()
        .filter_map(|a| match a {
            Act::RunTest { model_hash, .. } => Some(model_hash.clone()),
            _ => None,
        })
        .collect();
    assert_eq!(models, BTreeSet::from([MODEL.to_owned()]));
}

/// At level takes a person's word that nobody touched the setup, and the word ends with the
/// next act of a person at the series.
#[test]
fn no_test_starts_at_level_without_a_persons_word_that_the_setup_is_untouched() {
    let raw = series(&["A", "B"]);
    let mut r = started(&raw);
    let mut s = Script::default().with("after A", check(When::After, "changed"));
    let agent = Actor::Agent("Bench agent".into());
    let refused = r.declare_untouched(&agent, "x", 1.0).unwrap_err();
    assert_eq!(refused.reason, "person_only");
    let refused = r.declare_untouched(&person(), "  ", 1.0).unwrap_err();
    assert_eq!(refused.reason, "no_reason");
    go(&mut r, &mut s);
    assert_eq!(s.starts("A"), [Start::AtLevel]);
    assert_eq!(r.status()["untouched"]["by"], "A. Engineer");
    r.release(&person(), Choice::GoOn, "a washer was replaced", 30.0)
        .unwrap();
    assert_eq!(r.status()["untouched"], Value::Null);
    // The check is told so too: its most is Step, and it carries no word.
    let Next::Act(act) = r.begin() else { panic!() };
    r.answer(s.carry_out(&act), 31.0).unwrap();
    let Next::Act(act) = r.begin() else { panic!() };
    assert!(matches!(
        *act,
        Act::Check {
            most: Start::Step,
            untouched: None,
            ..
        }
    ));
    r.answer(s.carry_out(&act), 32.0).unwrap();
    assert_eq!(go(&mut r, &mut s), Next::Completed);
    assert_eq!(s.starts("B"), [Start::Step]);

    // Nobody said it at the second signature: the same.
    let (mut r, mut s) = (started(&series(&["A"])), Script::default());
    drive(&mut r, &mut s).unwrap();
    sign(&mut r, Phase::Setups);
    assert_eq!(drive(&mut r, &mut s).unwrap(), Next::Completed);
    assert_eq!(s.starts("A"), [Start::Step]);
}

#[test]
fn a_test_signed_to_compare_never_takes_the_model() {
    let mut raw = series(&["A"]);
    raw["tests"][0]["start_mode"] = json!("compare");
    let s = Script::default().with("run A", completed(Start::Compare, "pass"));
    let (_, s, next) = run(&raw, s);
    assert_eq!(next, Next::Completed);
    assert_eq!(s.starts("A"), [Start::Compare]);
    let s = Script::default().with("run A", completed(Start::Step, "pass"));
    assert_eq!(stopped_by(&run(&raw, s).0), Rule::RunAbove);
}

#[test]
fn a_changed_check_shows_the_reading_and_a_release_runs_the_test_in_step() {
    let script = Script::default().with("before A", check(When::Before, "changed"));
    let (mut r, mut s, _) = run(&series(&["A"]), script);
    let stop = r.stopped().unwrap().clone();
    assert_eq!(stop.rule, Rule::BeforeChanged);
    assert_eq!(stop.test.as_deref(), Some("A"));
    assert!(
        stop.why[0].contains("30.0 percent in the worst third-octave band, at 400 Hz"),
        "{:?}",
        stop.why
    );
    assert_eq!(
        stop.saw["entry"]["reading"]["worst_third_octave"]["value"],
        0.3
    );
    assert_eq!(s.count("run A"), 0);
    // Not without a reason, and not by a way that is not offered.
    let refused = |r: &mut Runner, c, why| r.release(&person(), c, why, 30.0).unwrap_err().reason;
    assert_eq!(refused(&mut r, Choice::GoOn, " "), "no_reason");
    assert_eq!(refused(&mut r, Choice::Resume, "x"), "not_offered");
    r.release(&person(), Choice::GoOn, "a bolt was tightened", 31.0)
        .unwrap();
    assert_eq!(go(&mut r, &mut s), Next::Completed);
    assert_eq!(s.starts("A"), [Start::Step]);
}

#[test]
fn an_abort_goes_on_only_through_a_check() {
    let aborted = || Outcome::Ended {
        how: "aborted".into(),
        why: "a response over its limit".into(),
        folder: None,
        reached: None,
    };
    let script = || Script::default().with("run A", aborted());
    let (mut r, mut s, _) = run(&series(&["A", "B"]), script());
    assert_eq!(stopped_by(&r), Rule::RunEnded);
    assert!(r.stopped().unwrap().why[0].contains("a response over its limit"));
    assert_eq!(s.keys().last().unwrap(), "run A");
    r.release(&person(), Choice::GoOn, "limit reached", 30.0)
        .unwrap();
    assert_eq!(go(&mut r, &mut s), Next::Ended);
    assert_eq!(
        r.outcome().unwrap(),
        "Ended: 1 of 2 tests completed. 1 ended by its protection."
    );
    let after_run = s.keys().iter().position(|k| k == "run A").unwrap() + 1;
    assert_eq!(s.keys()[after_run], "after A");

    // Run again: the revision and the article are looked at again first.
    let (mut r, mut s, _) = run(&series(&["A"]), script());
    r.release(&person(), Choice::Again, "the cable was loose", 30.0)
        .unwrap();
    go(&mut r, &mut s);
    assert_eq!(
        s.keys()[3..],
        ["read A", "before A", "run A", "read A", "before A", "run A", "after A"]
    );

    // One that started in Step does not start higher the second time.
    let script = script().with("before A", check(When::Before, "drifted"));
    let (mut r, mut s, _) = run(&series(&["A"]), script);
    r.release(&person(), Choice::Again, "again", 30.0).unwrap();
    go(&mut r, &mut s);
    assert_eq!(s.starts("A"), [Start::Step, Start::Step]);
}

/// Which of the station's runs it was that ended early or is held is in the record, as it is
/// for one that completed.
#[test]
fn a_run_that_did_not_complete_is_named_in_the_record() {
    let folder = Some("2026-12-24_r9".to_owned());
    for outcome in [
        Outcome::Ended {
            how: "aborted".into(),
            why: "a response over its limit.".into(),
            folder: folder.clone(),
            reached: None,
        },
        Outcome::Held {
            why: "Shaker 1 cannot make it.".into(),
            folder: folder.clone(),
        },
    ] {
        let (r, ..) = run(&series(&["A"]), Script::default().with("run A", outcome));
        let last = r.decisions().last().unwrap();
        assert!(
            last.did.contains("Its record is 2026-12-24_r9."),
            "{}",
            last.did
        );
        assert_eq!(last.saw["folder"], "2026-12-24_r9");
    }
}

#[test]
fn a_stop_is_taken_at_any_time_and_a_test_is_checked_again_after_it() {
    let agent = Actor::Agent("Bench agent".into());
    // Ask while the check before is under way: the step ends, nothing further begins.
    let mut r = started(&series(&["A"]));
    let mut s = Script::default();
    loop {
        let act = match r.begin() {
            Next::Act(act) => act,
            Next::Sign { digest, .. } => {
                r.sign(&person(), &digest, 12.0).unwrap();
                continue;
            }
            other => panic!("{other:?}"),
        };
        let last = key(&act) == "before A";
        if last {
            assert_eq!(r.stop(&agent, 20.0), StopAnswer::AfterThisStep);
        }
        let outcome = s.carry_out(&act);
        r.answer(outcome, 21.0).unwrap();
        if last {
            break;
        }
    }
    assert_eq!(stopped_by(&r), Rule::PersonStopped);
    assert!(
        rules(&r).contains(&"before_current"),
        "what the step came to is kept"
    );
    assert!(r.stopped().unwrap().why[0].contains("Bench agent"));
    assert_eq!(r.stop(&agent, 22.0), StopAnswer::NotRunning);
    // An agent may ask for a stop and not release one.
    let refused = r.release(&agent, Choice::Resume, "", 23.0).unwrap_err();
    assert_eq!(refused.reason, "person_only");
    assert_eq!(r.release(&person(), Choice::Resume, "", 24.0), Ok(()));
    assert_eq!(go(&mut r, &mut s), Next::Completed);
    assert_eq!((s.count("before A"), s.count("run A")), (2, 1));

    // A stop asked during a run that then aborts is the abort's stop.
    let mut r = started(&series(&["A"]));
    let mut s = Script::default();
    loop {
        match r.begin() {
            Next::Act(act) if key(&act) == "run A" => break,
            Next::Act(act) => {
                let o = s.carry_out(&act);
                r.answer(o, 20.0).unwrap();
            }
            Next::Sign { digest, .. } => r.sign(&person(), &digest, 12.0).unwrap(),
            other => panic!("{other:?}"),
        }
    }
    r.stop(&person(), 21.0);
    let ended = Outcome::Ended {
        how: "stopped".into(),
        why: "the operator".into(),
        folder: None,
        reached: None,
    };
    r.answer(ended, 22.0).unwrap();
    assert_eq!(stopped_by(&r), Rule::RunEnded);
}

/// A stored model from a climb whose closing check read Changed: the record held nothing of it, and
/// the report of the series showed that the model had no closing check.
#[test]
fn how_the_closing_check_of_a_stored_model_read_is_said_and_stops_nothing() {
    let mut raw = series(&["A"]);
    raw["model"] = json!({"stored": {"content_hash": MODEL}});
    let told = |closing| {
        let m = ModelReport { closing, ..model() };
        let (r, _, next) = run(&raw, Script::default().with("take", Outcome::Model(m)));
        assert_eq!(next, Next::Completed, "{:?}", rules(&r));
        let d = r
            .decisions()
            .iter()
            .find(|d| d.rule == Rule::ModelCurrent.name());
        d.unwrap().did.clone()
    };
    assert_eq!(
        told(Some(Verdict::Changed)),
        format!("uses model {MODEL}, whose own closing check read Changed")
    );
    for quiet in [None, Some(Verdict::Current)] {
        assert_eq!(told(quiet), format!("uses model {MODEL}"));
    }
}

#[test]
fn a_second_unit_never_starts_at_level_on_the_first_units_model() {
    let mut raw = series(&["A", "B"]);
    raw["unit"] = json!("SN 8");
    raw["model"] = json!({"stored": {"content_hash": MODEL}});
    let of_eight = |when, verdict: &str| {
        let mut e = entry(when, verdict, 0.08);
        e["checked"]["unit_serial"] = json!("SN 8");
        e["setup"] = json!("other_unit");
        checked(e)
    };
    let script = || {
        let mut s = Script::default();
        for t in ["A", "B"] {
            s = s
                .with(
                    &format!("before {t}"),
                    of_eight(When::Before, "compared_only"),
                )
                .with(
                    &format!("after {t}"),
                    of_eight(When::After, "compared_only"),
                );
        }
        s
    };
    let (r, s, next) = run(&raw, script());
    assert_eq!(next, Next::Completed, "{:?}", rules(&r));
    assert_eq!(s.keys()[0], "take");
    assert_eq!(
        (s.starts("A"), s.starts("B")),
        (vec![Start::Step], vec![Start::Step])
    );
    assert!(rules(&r).contains(&"model_other_unit"));

    // Even a check that somehow read Current does not raise it.
    let odd = Script::default().with("before A", of_eight(When::Before, "current"));
    let (_, s, _) = run(&raw, odd);
    assert_eq!(s.starts("A"), [Start::Step]);

    // A series may ask for a person at each such check.
    raw["on_compared"] = json!("person");
    let (r, s, _) = run(&raw, script());
    assert_eq!(stopped_by(&r), Rule::BeforeCompared);
    assert_eq!(s.count("run A"), 0);

    // A gauge moved or missing is a person's whatever the series says.
    raw["on_compared"] = json!("step");
    let mut e = entry(When::Before, "compared_only", 0.06);
    e["checked"]["unit_serial"] = json!("SN 8");
    e["setup"] = json!("partial");
    let (r, _, _) = run(&raw, Script::default().with("before A", checked(e)));
    assert_eq!(stopped_by(&r), Rule::BeforeCompared);
}

/// A person reads why a check could only compare, what doing it again leads to, and the gauge
/// that reads worst by its name.
#[test]
fn a_check_that_only_compares_says_why() {
    let mut raw = series(&["A"]);
    raw["on_compared"] = json!("person");
    for (setup, why, again) in [
        ("remounted", "untouched since", "without the statement"),
        ("other_unit", "another unit", "measured again"),
        ("partial", "was moved or is missing", "measured again"),
    ] {
        let mut e = entry(When::Before, "compared_only", 0.06);
        e["setup"] = json!(setup);
        e["reading"]["worst_gauge"] = json!({"channel": 2, "center_hz": 500.0, "value": 0.09});
        let answer = Outcome::Checked {
            model_hash: MODEL.into(),
            entry: serde_json::from_value(e).unwrap(),
            shown: json!({"gauges": [{"channel": 2, "label": "Mast, top"}],
                          "compared_because": ["2X+ is a gauge of the model and not of this test"]}),
        };
        let (r, _, _) = run(&raw, Script::default().with("before A", answer));
        let stop = r.stopped().unwrap();
        assert_eq!(stop.rule, Rule::BeforeCompared);
        let said = stop.why.join(" ");
        for w in [
            why,
            again,
            "band of Mast, top, at 500 Hz",
            "2X+ is a gauge of the model",
        ] {
            assert!(said.contains(w), "{setup}: {w}: {said}");
        }
    }
}

#[test]
fn a_drifted_check_stops_where_the_series_says_so() {
    let mut raw = series(&["A"]);
    raw["on_drifted"] = json!("person");
    for (k, when, rule) in [
        ("before A", When::Before, Rule::BeforeDrifted),
        ("after A", When::After, Rule::AfterDrifted),
    ] {
        let (r, _, _) = run(&raw, Script::default().with(k, check(when, "drifted")));
        assert_eq!(stopped_by(&r), rule);
    }
}

#[test]
fn a_series_that_does_not_say_stops_for_a_person_at_a_small_change() {
    let mut raw = series(&["A"]);
    for k in ["on_drifted", "on_compared"] {
        raw.as_object_mut().unwrap().remove(k);
    }
    for (verdict, rule) in [
        ("drifted", Rule::BeforeDrifted),
        ("compared_only", Rule::BeforeCompared),
    ] {
        let s = Script::default().with("before A", check(When::Before, verdict));
        assert_eq!(stopped_by(&run(&raw, s).0), rule);
    }
}

#[test]
fn under_step_a_small_change_is_recorded_and_a_large_one_still_stops() {
    let raw = series(&["A", "B"]);
    // Small: recorded, and what follows is in Step.
    for (verdict, before, after) in [
        ("drifted", "before_drifted_step", "after_drifted_step"),
        (
            "compared_only",
            "before_compared_step",
            "after_compared_step",
        ),
    ] {
        let of = |when| {
            let mut e = entry(when, verdict, 0.08);
            if verdict == "compared_only" {
                e["setup"] = json!("remounted");
            }
            checked(e)
        };
        let s = Script::default()
            .with("before A", of(When::Before))
            .with("after A", of(When::After));
        let (r, s, next) = run(&raw, s);
        assert_eq!(next, Next::Completed, "{:?}", rules(&r));
        assert!(rules(&r).contains(&before) && rules(&r).contains(&after));
        assert_eq!(
            (s.starts("A"), s.starts("B")),
            (vec![Start::Step], vec![Start::Step])
        );
    }
    // A run its module holds for a person goes no further by itself, whatever the check read.
    for v in ["current", "drifted", "compared_only"] {
        let mut held = entry(When::Before, v, 0.02);
        held["action"] = json!({"kind": "stopped_for_person"});
        let (r, _, _) = run(&raw, Script::default().with("before A", checked(held)));
        assert_eq!(stopped_by(&r), Rule::BeforeAlarm, "{v}");
    }
    // Large: a person's, whatever the terms say.
    for (when, k) in [(When::Before, "before A"), (When::After, "after A")] {
        let mut alarmed = entry(when, "drifted", 0.08);
        alarmed["sorting"] = json!([{"pattern": "one_gauge"}]);
        let mut partial = entry(when, "compared_only", 0.08);
        partial["setup"] = json!("partial");
        let changed = entry(when, "changed", 0.4);
        let rules = match when {
            When::Before => [Rule::BeforeAlarm, Rule::BeforeCompared, Rule::BeforeChanged],
            When::After => [
                Rule::AfterAlarm,
                Rule::AfterCompared,
                Rule::AfterChangedDuring,
            ],
        };
        for (e, rule) in [alarmed, partial, changed].into_iter().zip(rules) {
            let (r, _, _) = run(&raw, Script::default().with(k, checked(e)));
            assert_eq!(stopped_by(&r), rule);
        }
    }
}

#[test]
fn an_entry_that_is_not_this_check_is_not_taken_for_it() {
    let with = |f: &dyn Fn(&mut Value)| {
        let mut e = entry(When::Before, "current", 0.02);
        f(&mut e);
        checked(e)
    };
    let mut answers = vec![
        with(&|e| e["checked"]["unit_serial"] = json!("SN 8")),
        with(&|e| e["source"] = json!("HARDWARE")),
        with(&|e| e["kind"] = json!("closing")),
    ];
    if let Outcome::Checked { entry, .. } = with(&|_| ()) {
        answers.push(Outcome::Checked {
            model_hash: "bbbb".into(),
            entry,
            shown: Value::Null,
        });
    }
    for a in answers {
        let (r, _, _) = run(&series(&["A"]), Script::default().with("before A", a));
        assert_eq!(stopped_by(&r), Rule::BeforeNotThis);
    }
    // The entry of the check before, given again as the one of the next test.
    let old = with(&|e| e["seq"] = json!(1));
    let (r, _, _) = run(
        &series(&["A", "B"]),
        Script::default().with("before B", old),
    );
    assert_eq!(stopped_by(&r), Rule::BeforeNotThis);
    assert_eq!(r.stopped().unwrap().test.as_deref(), Some("B"));
}

// ---- tailoring --------------------------------------------------------------------------

/// Tailor test A as `change` makes the revision and `see` the prediction of it.
fn tailoring(
    raw: &Value,
    change: &dyn Fn(&mut Value),
    see: &dyn Fn(&mut Value),
) -> (Runner, Script) {
    let mut rev = revision("A");
    change(&mut rev);
    let mut p = prediction(&rev["setup"]);
    see(&mut p);
    let script = Script::default()
        .with("tailor A", tailored(&rev))
        .with("predict A", predicted(&p));
    let (r, s, _) = run(raw, script);
    (r, s)
}

#[test]
fn what_no_acceptance_allows_is_refused_and_never_kept() {
    let raw = series(&["A"]);
    type Edit = Box<dyn Fn(&mut Value)>;
    let same = || -> Edit { Box::new(|_| ()) };
    let cases: Vec<(&str, Edit, Edit)> = vec![
        (
            "another specification",
            Box::new(|r| r["issued_sha256"] = json!("A C")),
            same(),
        ),
        (
            "another model",
            Box::new(|r| r["model_hash"] = json!("bbbb")),
            same(),
        ),
        (
            "control law",
            Box::new(|r| r["control_law"] = json!("the average")),
            same(),
        ),
        (
            "above",
            same(),
            Box::new(|p| p["reference"][1]["psd"][0] = json!(0.0200001)),
        ),
        (
            "lower",
            same(),
            Box::new(|p| p["reference"][0]["psd"][0] = json!(0.03)),
        ),
        (
            "lower",
            same(),
            Box::new(|p| p["reference"][0]["psd"][2] = json!(0.015)),
        ),
        (
            "lines",
            same(),
            Box::new(|p| p["reference"][0]["frequency_hz"][0] = json!(99.0)),
        ),
        (
            "cannot be compared",
            same(),
            Box::new(|p| p["reference"] = json!([])),
        ),
        (
            "cross terms",
            same(),
            Box::new(|p| p["cross_terms_changed"] = json!(true)),
        ),
        (
            "101.0 percent",
            same(),
            Box::new(|p| p["responses"][2]["share"] = json!(1.01)),
        ),
        (
            "120.0 percent",
            same(),
            Box::new(|p| p["drives"][0]["share"] = json!(1.2)),
        ),
        (
            "alarm or abort lines",
            same(),
            Box::new(|p| p["tolerances_changed"] = json!(true)),
        ),
        (
            "leaves out gauge 3Z",
            same(),
            Box::new(|p| {
                p["responses"].as_array_mut().unwrap().pop();
            }),
        ),
        (
            "leaves out a drive",
            same(),
            Box::new(|p| p["drives"] = json!([])),
        ),
        (
            "not of this setup",
            same(),
            Box::new(|p| p["setup_digest"] = json!("x")),
        ),
        (
            "more than its reference",
            Box::new(|r| r["setup"]["schedule"]["full_level_s"] = json!(90)),
            same(),
        ),
        (
            "ceiling_vrms",
            Box::new(|r| {
                r["setup"]["channels"]["drives"][0]["ceiling_vrms"] = json!(4);
            }),
            same(),
        ),
        (
            "signed response limit",
            Box::new(|r| {
                r["setup"]["channels"]["limits"][0]["ceiling"] = json!(2.0);
            }),
            same(),
        ),
        (
            "signed response limit",
            Box::new(|r| r["setup"]["channels"]["limits"] = json!([])),
            same(),
        ),
        (
            "controls are not some",
            Box::new(|r| {
                r["setup"]["channels"]["controls"][0]["abort_db"] = json!([9, 9]);
            }),
            same(),
        ),
        (
            "adds a limit at channel 4",
            Box::new(|r| {
                let limits = r["setup"]["channels"]["limits"].as_array_mut().unwrap();
                limits.push(json!({"channel": 4, "ceiling": 1.0}));
            }),
            same(),
        ),
    ];
    for (n, (words, change, see)) in cases.into_iter().enumerate() {
        let (r, s) = tailoring(&raw, &*change, &*see);
        let stop = r
            .stopped()
            .unwrap_or_else(|| panic!("{n} {words}: {:?}", rules(&r)));
        assert_eq!(
            stop.rule,
            Rule::TailoredRefused,
            "{n} {words}: {:?}",
            stop.why
        );
        assert!(
            stop.why.iter().any(|w| w.contains(words)),
            "{n} {words}: {:?}",
            stop.why
        );
        assert!(!stop.choices.contains(&Choice::GoOn));
        assert_eq!(s.count("run A"), 0);
    }
}

/// What a revision says of its cross terms is what the policy is held to, so what they became
/// must be what it says.
#[test]
fn a_cross_term_that_is_not_what_was_declared_is_refused() {
    let raw = series(&["A"]);
    let declared = |r: &mut Value| {
        r["changes"].as_array_mut().unwrap().push(
            json!({"class": "reference", "low_hz": 100.0, "high_hz": 200.0,
                   "coherence": [0.0, 0.2], "phase_deg": [170.0, 180.0]}),
        );
    };
    let became = |hz: f64, coherence: f64, phase: f64| {
        move |p: &mut Value| {
            p["cross_terms_changed"] = json!(true);
            p["cross_terms"] =
                json!([{"frequency_hz": hz, "coherence": coherence, "phase_deg": phase}]);
        }
    };
    for (hz, coherence, phase) in [
        (400.0, 0.1, 175.0),
        (200.0, 0.95, 175.0),
        (200.0, 0.1, 90.0),
    ] {
        let (r, _) = tailoring(&raw, &declared, &became(hz, coherence, phase));
        assert_eq!(stopped_by(&r), Rule::TailoredRefused, "{hz} Hz");
        let why = &r.stopped().unwrap().why;
        assert!(why.iter().any(|w| w.contains("declares")), "{why:?}");
    }
    // As declared; -180 degrees is 180, and a coherence of 0 has no phase.
    for (hz, coherence, phase) in [(200.0, 0.2, 175.0), (100.0, 0.1, -180.0), (100.0, 0.0, 3.0)] {
        let (r, _) = tailoring(&raw, &declared, &became(hz, coherence, phase));
        assert!(rules(&r).contains(&"tailored_inside"), "{:?}", r.stopped());
    }
    // A prediction that does not say what they became settles nothing.
    let (r, _) = tailoring(&raw, &declared, &|p| p["cross_terms_changed"] = json!(true));
    assert_eq!(stopped_by(&r), Rule::TailoredRefused);
}

/// A gauge is known by its name here, so of two with one name only the first was compared.
#[test]
fn two_controls_of_one_name_are_refused() {
    let raw = series(&["A"]);
    let (r, _) = tailoring(&raw, &|r| r["controls"] = json!(["1Z"]), &|p| {
        p["gauges"][1]["name"] = json!("1Z");
        // The second control asks ten times the issued level.
        p["reference"][1] = curve("1Z", [0.2; 5]);
    });
    assert_eq!(stopped_by(&r), Rule::TailoredRefused);
    let why = &r.stopped().unwrap().why;
    assert!(why.iter().any(|w| w.contains("one name")), "{why:?}");

    let mut raw = series(&["A"]);
    raw["tests"][0]["issued"][1]["gauge"] = json!("1Z");
    let problems = Runner::new(&raw).unwrap_err();
    assert_eq!(problems[0].reason, "no_issued_reference", "{problems:?}");
}

#[test]
fn a_change_outside_its_bounds_or_of_a_persons_class_waits_for_a_person() {
    let raw = series(&["A"]);
    type Edit = Box<dyn Fn(&mut Value)>;
    let same = || -> Edit { Box::new(|_| ()) };
    let notch = |low: f64, high: f64, depth: f64| -> Edit {
        Box::new(move |r| {
            r["changes"] = json!([{"class": "notches", "start_hz": low, "stop_hz": high,
                                   "depth_db": depth}]);
        })
    };
    let cases: Vec<(&str, Edit, Edit)> = vec![
        ("dB deep", notch(350.0, 450.0, 9.5), same()),
        ("octaves wide", notch(200.0, 450.0, 3.1), same()),
        (
            "not inside a band",
            notch(140.0, 240.0, 3.1),
            Box::new(|p| {
                p["reference"][0]["psd"][2] = json!(0.04);
                p["reference"][1]["psd"][2] = json!(0.02);
            }),
        ),
        ("allows none", notch(399.0, 750.0, 3.1), same()),
        (
            "drive of Shaker 1",
            same(),
            Box::new(|p| p["drives"][0]["share"] = json!(0.85)),
        ),
        (
            "Specify said so",
            Box::new(|r| r["outside"] = json!(["Specify said so"])),
            same(),
        ),
        (
            "leaves it to a person",
            Box::new(|r| {
                r["changes"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({"class": "reshape", "gauge": "1Z",
                "low_hz": 100.0, "high_hz": 250.0, "up_db": 2.0, "down_db": 0.0}));
            }),
            Box::new(|p| p["reference"][0]["psd"][0] = json!(0.06)),
        ),
        (
            "3 notches",
            Box::new(|r| {
                let one = r["changes"][0].clone();
                r["changes"] = json!([one, one, one]);
            }),
            same(),
        ),
        (
            "cross terms",
            Box::new(|r| {
                r["changes"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({"class": "reference",
                "low_hz": 100.0, "high_hz": 200.0, "coherence": [0.0, 0.5],
                "phase_deg": [0.0, 0.0]}));
            }),
            Box::new(|p| {
                p["cross_terms_changed"] = json!(true);
                p["cross_terms"] = json!([{"frequency_hz": 200.0, "coherence": 0.45,
                                           "phase_deg": 0.0}]);
            }),
        ),
    ];
    for (n, (words, change, see)) in cases.into_iter().enumerate() {
        let (mut r, mut s) = tailoring(&raw, &*change, &*see);
        let stop = r
            .stopped()
            .unwrap_or_else(|| panic!("{n} {words}: {:?}", rules(&r)));
        assert_eq!(
            stop.rule,
            Rule::TailoredForPerson,
            "{n} {words}: {:?}",
            stop.why
        );
        assert!(
            stop.why.iter().any(|w| w.contains(words)),
            "{n} {words}: {:?}",
            stop.why
        );
        // Accepted, it still waits for the second signature, which says who accepted it.
        r.release(&person(), Choice::GoOn, "agreed", 30.0).unwrap();
        let Next::Sign { phase, shown, .. } = drive(&mut r, &mut s).unwrap() else {
            panic!("{n}")
        };
        assert_eq!(phase, Phase::Setups);
        // What was signed first is still shown, now that it is no longer waiting.
        let given = &r.status()["given"];
        assert_eq!(
            given["policy"],
            sds_control::series::sheet::policy(r.given())
        );
        assert_eq!(given["terms"], r.status()["to_sign"]["terms"]);
        assert_eq!(shown["tests"][0]["accepted_by"], "A. Engineer");
        let outside = shown["tests"][0]["outside"].to_string();
        assert!(outside.contains(words), "{n} {words}: {outside}");
        assert_eq!(s.count("read A"), 0);
    }
}

/// Notches add where they lie over one another, so a deep or a wide one could be written as
/// two that are each inside the policy.
#[test]
fn notches_that_make_one_together_are_judged_as_the_one_they_make() {
    let notches = |list: &'static [(f64, f64, f64)]| {
        move |r: &mut Value| {
            r["changes"] = list
                .iter()
                .map(|(low, high, db)| {
                    json!({"class": "notches", "start_hz": low, "stop_hz": high, "depth_db": db})
                })
                .collect();
        }
    };
    let raw = series(&["A"]);
    for (list, words) in [
        (
            &[(350.0, 450.0, 6.0), (390.0, 460.0, 6.0)][..],
            "together: 12.00 dB deep",
        ),
        (
            &[(200.0, 390.0, 3.1), (390.0, 690.0, 3.1)][..],
            "octaves wide",
        ),
        // No line of the reference lies between 401 and 402 Hz.
        (
            &[(210.0, 401.0, 3.1), (402.0, 690.0, 3.1)][..],
            "octaves wide",
        ),
    ] {
        let (r, _) = tailoring(&raw, &notches(list), &|_| ());
        assert_eq!(stopped_by(&r), Rule::TailoredForPerson, "{list:?}");
        let why = &r.stopped().unwrap().why;
        assert!(why.iter().any(|w| w.contains(words)), "{list:?}: {why:?}");
    }
    // Together still inside, and two with a line between them.
    for list in [
        &[(350.0, 450.0, 4.5), (390.0, 460.0, 4.5)][..],
        &[(155.0, 195.0, 6.0), (210.0, 410.0, 6.0)][..],
    ] {
        let (r, _) = tailoring(&raw, &notches(list), &|_| ());
        assert!(rules(&r).contains(&"tailored_inside"), "{:?}", r.stopped());
    }
}

/// A bound passed by less than the digits shown read "9.00 dB deep, and the policy allows 9".
#[test]
fn a_bound_passed_by_a_little_is_shown_passed() {
    for (stop_hz, depth_db, words) in [
        (600.0, 9.001, "9.001 dB deep, and the policy allows 9 dB"),
        (600.1, 9.0, "1.0002 octaves wide, and the policy allows 1"),
    ] {
        let notch = move |r: &mut Value| {
            r["changes"] = json!([{"class": "notches", "start_hz": 300.0, "stop_hz": stop_hz,
                                   "depth_db": depth_db}]);
        };
        let (r, _) = tailoring(&series(&["A"]), &notch, &|_| ());
        let why = r.stopped().unwrap().why.join(" ");
        assert!(why.contains(words), "{why}");
    }
}

/// Every stop asked for wrote the whole state again, so an agent that asked in a loop filled
/// the record and the disk.
#[test]
fn a_stop_asked_again_is_one_line_of_the_record() {
    let mut r = started(&series(&["A"]));
    let Next::Act(find) = r.begin() else { panic!() };
    for by in [&agent("Z"), &agent("Z"), &person(), &agent("Z"), &person()] {
        assert_eq!(r.stop(by, 9.0), StopAnswer::AfterThisStep);
    }
    let asked = |r: &Runner| rules(r).iter().filter(|r| **r == "stop_asked").count();
    assert_eq!(asked(&r), 2, "one for each who asked");
    let o = Script::default().carry_out(&find);
    r.answer(o, 10.0).unwrap();
    assert_eq!(stopped_by(&r), Rule::PersonStopped);
}

#[test]
fn a_control_set_or_a_limit_channel_the_policy_names_needs_no_person() {
    let raw = series(&["A"]);
    let (r, _) = tailoring(
        &raw,
        &|r| {
            r["controls"] = json!(["1Z"]);
            r["setup"]["channels"]["controls"]
                .as_array_mut()
                .unwrap()
                .pop();
            let limits = r["setup"]["channels"]["limits"].as_array_mut().unwrap();
            limits.push(json!({"channel": 9, "ceiling": 1.0}));
        },
        &|p| {
            p["gauges"] = json!([{"channel": 1, "name": "1Z"}, {"channel": 3, "name": "3Z"},
                                 {"channel": 9, "name": "9X"}]);
            p["responses"][1]["name"] = json!("9X");
        },
    );
    assert!(rules(&r).contains(&"tailored_inside"), "{:?}", r.stopped());

    // The same control set, from gauges the policy does not name.
    let mut raw = series(&["A"]);
    raw["policy"]["classes"]["feasibility"]["gauges"] = json!([]);
    name_policy(&mut raw);
    let (r, _) = tailoring(
        &raw,
        &|r| {
            r["controls"] = json!(["1Z"]);
            r["setup"]["channels"]["controls"]
                .as_array_mut()
                .unwrap()
                .pop();
        },
        &|_| (),
    );
    assert_eq!(stopped_by(&r), Rule::TailoredForPerson);

    // A class the policy does not allow is no person's to accept.
    let mut raw = series(&["A"]);
    raw["policy"]["classes"]["notches"]["state"] = json!("not_allowed");
    name_policy(&mut raw);
    let (r, _) = tailoring(&raw, &|_| (), &|_| ());
    assert_eq!(stopped_by(&r), Rule::TailoredRefused);
}

// ---- the signatures -----------------------------------------------------------------------

#[test]
fn a_name_that_cannot_be_read_signs_nothing() {
    let sign_as = |name: &str| {
        let mut r = Runner::new(&series(&["A"])).unwrap();
        let Next::Sign { digest, .. } = r.begin() else {
            panic!()
        };
        r.sign(&Actor::Person(name.into()), &digest, 1.0)
            .map_err(|e| e.reason)
    };
    for name in [
        "",
        "   ",
        "\u{200b}\u{200b}",
        "-",
        "Robin\nPerson",
        "Robin\u{202e}nosreP",
        "Robin\u{200b} Person",
        "\u{0}",
        // A letter by its kind, and blank on the screen.
        "\u{3164}",
    ] {
        assert_eq!(sign_as(name), Err("no_name"), "{name:?}");
    }
    for name in [
        "Robin Person",
        "R",
        "\u{5c71}\u{7530}",
        "O'Neil-B\u{e9}r",
        "J. P. 2nd",
    ] {
        assert_eq!(sign_as(name), Ok(()), "{name:?}");
    }
}

#[test]
fn only_a_person_signs_and_only_what_was_shown() {
    let mut r = Runner::new(&series(&["A"])).unwrap();
    assert_eq!(r.start(&person(), 1.0).unwrap_err().reason, "not_signed");
    let Next::Sign { digest, .. } = r.begin() else {
        panic!()
    };
    for who in [Actor::Agent("Bench agent".into()), Actor::Rules] {
        assert_eq!(
            r.sign(&who, &digest, 1.0).unwrap_err().reason,
            "person_only"
        );
    }
    let nobody = Actor::Person(" ".into());
    assert_eq!(r.sign(&nobody, &digest, 1.0).unwrap_err().reason, "no_name");
    assert_eq!(
        r.sign(&person(), "other", 1.0).unwrap_err().reason,
        "not_what_is_signed"
    );
    assert_eq!((r.state(), r.decisions().len()), (State::Unsigned, 0));
    r.sign(&person(), &digest, 1.0).unwrap();
    assert_eq!(
        r.sign(&person(), &digest, 1.0).unwrap_err().reason,
        "nothing_to_sign"
    );
    r.start(&Actor::Agent("Bench agent".into()), 2.0).unwrap();

    // The second: no agent, and no test before it.
    let mut s = Script::default();
    let Next::Sign { digest, .. } = drive(&mut r, &mut s).unwrap() else {
        panic!()
    };
    let refused = r.sign(&Actor::Agent("Bench agent".into()), &digest, 3.0);
    assert_eq!(refused.unwrap_err().reason, "person_only");
    assert_eq!(r.state(), State::WaitingForSignature);
    assert_eq!(s.keys(), ["find", "tailor A", "predict A"]);
}

#[test]
fn the_first_signature_covers_every_member_of_the_series() {
    let raw = series(&["A"]);
    let r = started(&raw);
    for (path, value) in [
        ("/tests/0/start_mode", json!("step")),
        ("/tests/0/issued/0/psd/0", json!(0.05)),
        ("/tests/0/setup/schedule/full_level_s", json!(61)),
        ("/policy/classes/notches/bands/0/deepest_db", json!(12.0)),
        ("/policy/basis", json!("another")),
        ("/series/notes", json!("another")),
        ("/on_drifted", json!("person")),
        ("/model/find/ceiling_percent", json!(90.0)),
    ] {
        let mut saved = r.save();
        *saved["given"].pointer_mut(path).unwrap() = value;
        // An edit that keeps the series' own names for its parts in step with it.
        name_policy(&mut saved["given"]);
        let time = saved["given"]["tests"][0]["setup"]["schedule"]["full_level_s"].clone();
        saved["given"]["series"]["tests"][0]["levels"][0]["duration_s"] = time;
        let back = Runner::restore(&saved, 5.0).unwrap();
        assert_eq!(back.state(), State::Unsigned, "{path}");
    }
}

/// A test whose limit gauges are judged records its inputs: the series turns the recording on
/// in the setup that is signed, says so in the terms, and does it to the tailored revision.
#[test]
fn a_judged_limit_gauge_turns_the_recording_on_in_what_is_signed() {
    let off = |v: &mut Value| v["record"] = json!({"streams": false, "operator": "A. Engineer"});
    let mut raw = series(&["A"]);
    off(&mut raw["tests"][0]["setup"]);
    let on = |r: &Runner| {
        let s = r.status();
        let said = s["to_sign"]["terms"]
            .as_array()
            .unwrap()
            .iter()
            .any(|t| t["term"] == "record_inputs" && t["test"] == "A" && !t["words"].is_null());
        let streams = &s["to_sign"]["shown"]["tests"][0]["setup"]["record"]["streams"];
        assert_eq!(said, *streams == true, "{s:#}");
        said
    };
    // Judged by another recipe: left as it was prepared.
    assert!(!on(&Runner::new(&raw).unwrap()));
    raw["tests"][0]["recipes"] =
        json!([{"name": "run.pass_conditions", "version": 1, "parameters": {}}]);
    let r = Runner::new(&raw).unwrap();
    assert!(on(&r));
    // Saved and read again, it is the same series and its signature stands.
    let r = started(&raw);
    let back = Runner::restore(&r.save(), 5.0).unwrap();
    assert_ne!(back.state(), State::Unsigned);

    let mut b = revision("A");
    off(&mut b["setup"]);
    let mut recorded = b.clone();
    recorded["setup"]["record"]["streams"] = json!(true);
    let s = Script::default()
        .with("tailor A", tailored(&b))
        .with("read A", tailored(&b))
        .with("run A", {
            let mut v = verdict("pass");
            v["recipe"]["id"] = json!("run.pass_conditions");
            let Outcome::Completed(mut report) = completed(Start::AtLevel, "pass") else {
                unreachable!()
            };
            report.verdicts = vec![v];
            Outcome::Completed(report)
        });
    let (r, s, _) = run(&raw, s);
    assert_eq!(r.state(), State::Completed, "{:?}", rules(&r));
    let ran = s.acts.iter().find_map(|a| match a {
        Act::RunTest { setup, .. } => Some(setup.clone()),
        _ => None,
    });
    assert_eq!(ran.unwrap(), recorded["setup"]);

    // No limit gauge, and a policy that allows none to be added: nothing to record for.
    raw["tests"][0]["setup"]["channels"]["limits"] = json!([]);
    assert!(on(&Runner::new(&raw).unwrap()), "one may be added");
    raw["policy"]["classes"]["notches"]["bands"][0]["limit_channel"] = Value::Null;
    name_policy(&mut raw);
    assert!(!on(&Runner::new(&raw).unwrap()));
}

#[test]
fn a_revision_changed_after_signing_does_not_run_until_it_is_signed_again() {
    let mut later = revision("A");
    later["revision"] = json!("B-t2");
    later["specification_sha256"] = json!("A B-t2");
    let script = Script::default()
        .with("read A", tailored(&later))
        .with("tailor A", tailored(&revision("A")))
        .with("tailor A", tailored(&later))
        .with("read A", tailored(&later));
    let (mut r, mut s, _) = run(&series(&["A", "B"]), script);
    let stop = r.stopped().unwrap().clone();
    assert_eq!(stop.rule, Rule::RevisionChanged);
    assert!(stop.why[0].contains("B-t2") && stop.why[0].contains("B-t1"));
    assert_eq!((s.count("before A"), s.count("run A")), (0, 0));

    r.release(&person(), Choice::TailorAgain, "take B-t2", 30.0)
        .unwrap();
    // B is not tailored again, and both wait for the new signature.
    let Next::Sign { shown, .. } = drive(&mut r, &mut s).unwrap() else {
        panic!("{:?}", r.stopped())
    };
    assert_eq!(shown["tests"][0]["revision"], "B-t2");
    assert_eq!(shown["tests"].as_array().unwrap().len(), 2);
    assert_eq!(s.count("tailor B"), 1);
    assert_eq!((s.count("before A"), s.count("run A")), (0, 0));
    assert_eq!(go(&mut r, &mut s), Next::Completed, "{:?}", r.stopped());
}

#[test]
fn any_part_of_a_revision_changed_after_signing_stops_it() {
    for (path, value) in [
        ("/derivation_sha256", json!("other")),
        ("/level", json!(2)),
        ("/setup/schedule/full_level_s", json!(90)),
        ("/setup/reference/sha256", json!("other")),
        ("/changes/0/depth_db", json!(3.2)),
    ] {
        let mut now = revision("A");
        *now.pointer_mut(path).unwrap() = value;
        let (r, s, _) = run(
            &series(&["A"]),
            Script::default().with("read A", tailored(&now)),
        );
        assert_eq!(stopped_by(&r), Rule::RevisionChanged, "{path}");
        // Both are named B-t1, so the names alone say nothing.
        let why = &r.stopped().unwrap().why[0];
        assert!(
            why.contains("what it holds is not what was signed"),
            "{why}"
        );
        assert_eq!(s.count("run A"), 0, "{path}");
    }
}

#[test]
fn what_a_run_is_given_is_what_was_signed() {
    let (r, s, _) = run(&series(&["A"]), Script::default());
    let signed = r
        .decisions()
        .iter()
        .find(|d| d.rule == "signed_setups")
        .unwrap();
    assert!(signed.saw["digest"].is_string());
    let Some(Act::RunTest {
        setup: given,
        setup_digest,
        ..
    }) = s.acts.iter().find(|a| key(a) == "run A")
    else {
        panic!()
    };
    assert_eq!(*given, setup("tailored"));
    assert_eq!(*setup_digest, digest("mimo_random", given));
}

/// A setup swapped in the saved state, past the check before: the signature no longer
/// covers it, so it is not run.
#[test]
fn a_setup_changed_in_the_saved_state_is_not_run() {
    let mut r = started(&series(&["A"]));
    let mut s = Script::default();
    while s.count("before A") == 0 {
        match r.begin() {
            Next::Act(act) => {
                let o = s.carry_out(&act);
                r.answer(o, 20.0).unwrap();
            }
            Next::Sign { digest, .. } => r.sign(&person(), &digest, 12.0).unwrap(),
            other => panic!("{other:?}"),
        }
    }
    let mut saved = r.save();
    let t: &mut Value = &mut saved["memory"]["kept"][0]["tailored"]["setup"];
    t["schedule"]["full_level_s"] = json!(600);
    let mut back = Runner::restore(&saved, 21.0).unwrap();
    assert!(matches!(
        back.begin(),
        Next::Sign {
            phase: Phase::Setups,
            ..
        }
    ));
    // As it was saved, it goes on to the run.
    let mut back = Runner::restore(&r.save(), 21.0).unwrap();
    assert!(matches!(back.begin(), Next::Act(a) if key(&a) == "run A"));
}

// ---- resuming ---------------------------------------------------------------------------

/// Saved and read back after every step, the series goes the same way.
#[test]
fn a_series_saved_and_restored_between_steps_goes_the_same_way() {
    let raw = series(&["A", "B"]);
    let (whole, mut s) = (run(&raw, Script::default()).0, Script::default());
    let mut r = started(&raw);
    loop {
        // Through text, as a file holds it.
        let text = r.save().to_string();
        r = Runner::restore(&serde_json::from_str(&text).unwrap(), 50.0).unwrap();
        match r.begin() {
            Next::Act(act) => {
                let o = s.carry_out(&act);
                r.answer(o, s.now()).unwrap();
            }
            Next::Sign { digest, .. } => {
                r.sign(&person(), &digest, 12.0).unwrap();
                r.declare_untouched(&person(), "Nobody was at the station", 12.0)
                    .unwrap();
            }
            Next::Completed => break,
            other => panic!("{other:?}"),
        }
    }
    assert_eq!(r.decisions(), whole.decisions());
}

#[test]
fn a_restart_during_a_step_stops_there_and_a_run_is_not_taken_as_done() {
    for (during, rule) in [
        ("tailor A", Rule::StepFailed),
        ("before A", Rule::BeforeFailed),
        ("run A", Rule::RunEnded),
    ] {
        let mut r = started(&series(&["A"]));
        let mut s = Script::default();
        loop {
            match r.begin() {
                Next::Act(act) if key(&act) == during => break,
                Next::Act(act) => {
                    let o = s.carry_out(&act);
                    r.answer(o, 20.0).unwrap();
                }
                Next::Sign { digest, .. } => r.sign(&person(), &digest, 12.0).unwrap(),
                other => panic!("{other:?}"),
            }
        }
        let mut back = Runner::restore(&r.save(), 40.0).unwrap();
        assert_eq!(stopped_by(&back), rule, "{during}");
        back.release(&person(), Choice::Again, "restarted", 41.0)
            .unwrap();
        assert_eq!(go(&mut back, &mut s), Next::Completed, "{during}");
    }
}

/// Between two steps a restart stops the series too: a run held for the next step ended with
/// the service.
#[test]
fn a_restart_between_steps_stops_and_the_test_is_checked_again() {
    let (mut r, mut s) = (started(&series(&["A"])), Script::default());
    drive(&mut r, &mut s).unwrap();
    sign(&mut r, Phase::Setups);
    while s.count("before A") == 0 {
        let Next::Act(act) = r.begin() else { panic!() };
        r.answer(s.carry_out(&act), 20.0).unwrap();
    }
    let mut back = Runner::restore(&r.save(), 40.0).unwrap();
    back.interrupted(40.0);
    assert_eq!(stopped_by(&back), Rule::PersonStopped);
    back.release(&person(), Choice::Resume, "", 41.0).unwrap();
    assert_eq!(go(&mut back, &mut s), Next::Completed);
    assert_eq!((s.count("before A"), s.count("run A")), (2, 1));
    // Nothing is stopped that waits for a person or is over.
    let was = back.clone();
    back.interrupted(42.0);
    assert_eq!(back, was);
}

#[test]
fn a_test_left_out_is_not_run_and_the_rest_are() {
    let none = Outcome::NoRevision {
        why: "a sine specification".into(),
    };
    let (mut r, mut s, _) = run(
        &series(&["A", "B"]),
        Script::default().with("tailor A", none),
    );
    r.release(&person(), Choice::LeaveOut, "later", 30.0)
        .unwrap();
    assert_eq!(go(&mut r, &mut s), Next::Ended);
    assert_eq!(
        r.outcome().unwrap(),
        "Ended: 1 of 2 tests completed. 1 left out by a person."
    );
    assert_eq!((s.count("run A"), s.count("run B")), (0, 1));
    let states: Vec<_> = r.status()["steps"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|p| p["test"] == "A")
        .map(|p| p["state"].clone())
        .collect();
    assert_eq!(states, vec![json!("left_out"); 4]);
}

/// The last test left out after it was tailored again: nothing is left to sign or run.
/// The check before the first test read Drifted, so nothing starts at level until a test has run
/// and been checked: leaving that test out is no check.
#[test]
fn a_test_left_out_after_a_check_that_held_it_to_step_holds_the_next_one() {
    let s = Script::default()
        .with("before A", check(When::Before, "drifted"))
        .with("run A", Outcome::NotStarted { why: "no".into() });
    let (mut r, mut s, _) = run(&series(&["A", "B"]), s);
    assert_eq!(stopped_by(&r), Rule::RunNotStarted);
    r.release(&person(), Choice::LeaveOut, "it does not start", 20.0)
        .unwrap();
    r.declare_untouched(&person(), "Nobody was at it", 20.0)
        .unwrap();
    assert_eq!(go(&mut r, &mut s), Next::Ended);
    assert_eq!(s.starts("B"), [Start::Step]);
}

#[test]
fn the_last_test_left_out_at_a_second_tailoring_ends_the_series() {
    let mut later = revision("B");
    later["revision"] = json!("B-t2");
    let none = Outcome::NoRevision { why: "gone".into() };
    let script = Script::default()
        .with("read B", tailored(&later))
        .with("tailor B", tailored(&revision("B")))
        .with("tailor B", none);
    let (mut r, mut s, _) = run(&series(&["A", "B"]), script);
    r.release(&person(), Choice::TailorAgain, "x", 30.0)
        .unwrap();
    go(&mut r, &mut s);
    assert_eq!(stopped_by(&r), Rule::NotTailored);
    r.release(&person(), Choice::LeaveOut, "x", 31.0).unwrap();
    assert_eq!(go(&mut r, &mut s), Next::Ended);
}

#[test]
fn an_answer_to_another_step_changes_nothing() {
    let mut r = started(&series(&["A"]));
    let early = r.answer(Outcome::Model(model()), 1.0).unwrap_err();
    assert_eq!(early.reason, "not_running");
    r.begin();
    let before = r.clone();
    let wrong = completed(Start::Step, "pass");
    assert_eq!(r.answer(wrong, 1.0).unwrap_err().reason, "wrong_outcome");
    assert_eq!(r, before);
}

// ---- what is taken ------------------------------------------------------------------------

#[test]
fn a_series_that_cannot_be_run_by_rules_is_refused_by_name() {
    // What Specify writes, whole: named as what it is, not by each member that is not known.
    let planned =
        json!({"format": "hertzforge-test-series/2", "title": "", "tests": [{"event": "Ascent"}]});
    let p = Runner::new(&planned).err().unwrap();
    assert_eq!((p.len(), p[0].reason), (1, "format_not_read_yet"));
    for said in [
        "hertzforge-test-series/2",
        "hertzforge-series-run/1",
        "Specify",
        "Build a Series",
    ] {
        assert!(p[0].message.contains(said), "{said}: {}", p[0].message);
    }
    for (path, value, reason) in [
        ("/format", json!("x"), "bad_format"),
        ("/source", json!("HARDWARE"), "simulator_only"),
        ("/unit", json!(""), "no_name"),
        ("/on_drifted", json!("ignore"), "bad_format"),
        (
            "/policy/format",
            json!("hertzforge-tailoring-policy/1"),
            "bad_format",
        ),
        (
            "/policy/format",
            json!("hertzforge-tailoring-policy/3"),
            "format_not_read_yet",
        ),
        (
            "/series/format",
            json!("hertzforge-test-series/2"),
            "format_not_read_yet",
        ),
        ("/series/policy", json!(null), "no_policy_named"),
        ("/policy/basis", json!("another"), "other_policy"),
        (
            "/series/tests/0/levels/0/duration_s",
            json!(61),
            "other_levels",
        ),
        ("/series/tests/0/levels/0/db", json!(-3), "other_levels"),
        ("/series/tests/0/levels", json!([]), "other_levels"),
        (
            "/tests/0/setup/schedule/levels/0/db",
            json!(1),
            "other_levels",
        ),
        ("/run_by", json!("person"), "run_by_person"),
        ("/identity/unit/serial", json!("SN 8"), "other_identity"),
        (
            "/tests/0/setup/identification",
            json!({"review": false}),
            "no_review_hold",
        ),
        (
            "/policy/classes/reshape/state",
            json!("without_person"),
            "bad_policy",
        ),
        ("/model/find/ceiling_percent", json!(110.0), "bad_ceiling"),
        ("/tests", json!([]), "no_tests"),
        ("/tests/0/name", json!("Z"), "other_tests"),
        ("/tests/0/recipes", json!([]), "pass_condition_not_judged"),
        (
            "/tests/0/recipes/0",
            json!({"name": "run.pass_conditions", "version": 2}),
            "bad_pass_conditions",
        ),
        (
            "/tests/0/recipes/0",
            json!({"name": "run.pass_conditions", "version": 1,
                   "parameters": {"lines_percent": 101}}),
            "bad_pass_conditions",
        ),
        ("/tests/0/issued", json!([]), "no_issued_reference"),
        ("/tests/0/module", json!("no_module"), "not_a_sequence"),
        ("/tests/0/setup", json!(3), "not_a_sequence"),
    ] {
        let mut raw = series(&["A"]);
        raw["run_by"] = json!("runner");
        raw["identity"] = json!({"design": {"name": "Bracket"}, "unit": {"serial": "SN 7"}});
        raw["tests"][0]["setup"]["identification"] = json!({});
        assert!(Runner::new(&raw).is_ok());
        *raw.pointer_mut(path).unwrap() = value;
        let problems = Runner::new(&raw).unwrap_err();
        assert!(
            problems.iter().any(|p| p.reason == reason),
            "{path}: {problems:?}"
        );
    }
}

/// A band written high to low holds nothing: a `never` band so written would never have said a
/// word, and the notch in it would have gone without a person.
#[test]
fn a_policy_with_a_band_or_a_bound_that_cannot_be_meant_is_refused() {
    for (path, value) in [
        ("notches/never/0", json!([900.0, 700.0])),
        ("notches/never/0", json!([700.0, 700.0])),
        ("notches/bands/0/high", json!(100.0)),
        ("reference/bands/0/high", json!(50.0)),
        ("reshape/bands/0/low", json!(-1.0)),
        ("notches/bands/0/deepest_db", json!(-9.0)),
        ("reshape/bands/0/up_db", json!(-1.0)),
        ("feasibility/drive_share", json!(-0.8)),
    ] {
        let mut raw = series(&["A"]);
        *raw.pointer_mut(&format!("/policy/classes/{path}")).unwrap() = value;
        name_policy(&mut raw);
        let problems = Runner::new(&raw).map(|_| ()).unwrap_err();
        assert_eq!(problems[0].reason, "bad_policy", "{path}: {problems:?}");
    }
    let mut raw = series(&["A"]);
    raw["policy"]["classes"]["notches"]["bands"][0]["high"] = Value::Null;
    name_policy(&mut raw);
    assert!(
        Runner::new(&raw).is_ok(),
        "no upper end is every frequency above"
    );
}

#[test]
fn a_test_whose_levels_a_person_steps_or_without_a_name_is_refused() {
    let with = |mode: Value| {
        let mut raw = series(&["A"]);
        raw["tests"][0]["setup"]["schedule"]["mode"] = mode;
        Runner::new(&raw).map(|_| ()).map_err(|p| p[0].reason)
    };
    assert_eq!(with(json!("auto")), Ok(()));
    assert_eq!(with(Value::Null), Ok(()));
    assert_eq!(with(json!("manual")), Err("manual_levels"));
    let nameless = Runner::new(&series(&[" "])).unwrap_err();
    assert_eq!(nameless[0].reason, "no_name", "{nameless:?}");
}

/// A run without a full-level time has no end, and 0 s was taken as none.
#[test]
fn a_test_without_a_time_at_level_is_refused() {
    let with = |s: f64| {
        let mut raw = series(&["A"]);
        raw["series"]["tests"][0]["levels"][0]["duration_s"] = json!(s);
        raw["tests"][0]["setup"]["schedule"]["full_level_s"] = json!(s);
        Runner::new(&raw).map(|_| ()).map_err(|p| p[0].reason)
    };
    assert_eq!(with(60.0), Ok(()));
    for s in [0.0, -5.0] {
        assert_eq!(with(s), Err("no_level_time"), "{s} s");
    }
}

/// The hash Python's canonical JSON gives, worked out by Python.
#[test]
fn a_policy_is_hashed_as_the_workspace_that_wrote_it_does() {
    let text = "{\"b\":[1.5,3.0,0.0001,1e-05,1e+16,1.2345678901234568e+17,1000000000000000.0,\
                -0.0,0.1,2],\"a\":{\"\u{e9} \\\"q\\\"\\n\":null,\"z\":true},\"e\":[],\"f\":{}}";
    assert_eq!(
        policy_sha256(&serde_json::from_str(text).unwrap()),
        "0f1adc38eb89331c1d136340ef89ad4dbf94893ed0764da1aae4d18f3a8d00ac"
    );
}

#[test]
fn a_test_of_a_module_that_is_not_tailored_runs_only_as_it_was_signed() {
    let mut raw = series(&["A"]);
    raw["tests"][0]["module"] = json!("random");
    let play = |setup_now: Value| {
        let mut rev = revision("A");
        rev["setup"] = setup_now;
        rev["changes"] = json!([]);
        let mut p = prediction(&rev["setup"]);
        p["setup_digest"] = json!(digest("random", &rev["setup"]));
        p["reference"] = raw["tests"][0]["issued"].clone();
        let script = Script::default()
            .with("tailor A", tailored(&rev))
            .with("read A", tailored(&rev))
            .with("predict A", predicted(&p));
        run(&raw, script)
    };
    assert_eq!(play(setup("issued")).2, Next::Completed);
    assert_eq!(
        stopped_by(&play(setup("tailored")).0),
        Rule::TailoredRefused
    );
}

// ---- what a series comes to ---------------------------------------------------------------

fn ended(how: &str) -> Outcome {
    Outcome::Ended {
        how: how.into(),
        why: "it was asked for".into(),
        folder: Some("runs/2026-12-24_r9".into()),
        reached: Some(Reached {
            level_db: Some(-3.0),
            full_level_s: 0.0,
            of_s: 60.0,
        }),
    }
}

/// A run that failed stops the series in sentences: what failed, and what the person does.
#[test]
fn a_failed_run_stops_the_series_with_what_failed_and_what_to_do_next() {
    let script = Script::default().with("run A", completed(Start::AtLevel, "fail"));
    let (r, _, _) = run(&series(&["A"]), script);
    let status = r.status();
    let step = status["steps"]
        .as_array()
        .unwrap()
        .iter()
        .find(|s| s["state"] == "stopped")
        .unwrap();
    let said = step["detail"].as_str().unwrap();
    assert!(said.starts_with("Stops for a person. "), "{said}");
    assert!(said.contains(" failed ("), "{said}");
    assert!(!said.contains(". the "), "{said}");
    assert!(
        said.ends_with(
            "Read the run's report, then choose: End the Series, Do the Step Again, Go On."
        ),
        "{said}"
    );
}

/// Nobody's word at a stop makes a completed test of one that did not complete.
#[test]
fn a_series_says_what_became_of_each_test() {
    let s = Script::default()
        .with("run A", ended("operator_stop"))
        .with("run B", Outcome::NotStarted { why: "no".into() });
    let (mut r, mut s, _) = run(&series(&["A", "B"]), s);
    assert_eq!(r.outcome(), None, "it is not over");
    r.release(&person(), Choice::GoOn, "x", 20.0).unwrap();
    go(&mut r, &mut s);
    assert_eq!(stopped_by(&r), Rule::RunNotStarted);
    r.release(&person(), Choice::End, "x", 21.0).unwrap();
    let said = "Ended: 0 of 2 tests completed. 1 stopped by a person, 1 did not leave its check.";
    assert_eq!(r.outcome().as_deref(), Some(said));
    // The same words in the record, with each test.
    let last = r.decisions().last().unwrap();
    assert_eq!(
        (last.rule.as_str(), last.did.as_str()),
        ("series_ended", said)
    );
    assert_eq!(last.saw["tests"][0]["end"], "stopped_by_person");
    assert_eq!(last.saw["tests"][1]["end"], "did_not_leave_check");
    let status = r.status();
    assert_eq!(
        (&status["state"], &status["outcome"]),
        (&json!("ended"), &json!(said))
    );
    assert_eq!(status["runs"], json!({"done": 0, "of": 2}));
    // Nothing of an ended series waits.
    for step in status["steps"].as_array().unwrap() {
        assert!(step["state"] != "pending", "{step}");
    }

    let of = |key: &str, outcome: Outcome, choice: Choice| {
        let (mut r, mut s, _) = run(&series(&["A"]), Script::default().with(key, outcome));
        if r.stopped().is_some() {
            r.release(&person(), choice, "x", 20.0).unwrap();
        }
        go(&mut r, &mut s);
        r.outcome().unwrap()
    };
    let go_on = Choice::GoOn;
    for (outcome, wanted) in [
        (
            completed(Start::AtLevel, "pass"),
            "Completed: 1 of 1 test completed and passed.",
        ),
        (
            completed(Start::AtLevel, "fail"),
            "Ended: 0 of 1 test completed. 1 ran to its end and did not pass.",
        ),
        (
            completed(Start::AtLevel, "not_judged"),
            "Ended: 0 of 1 test completed. 1 ran to its end and was not judged.",
        ),
        (
            ended("aborted"),
            "Ended: 0 of 1 test completed. 1 ended by its protection.",
        ),
        (
            ended("error"),
            "Ended: 0 of 1 test completed. 1 ended early.",
        ),
    ] {
        assert_eq!(of("run A", outcome, go_on), wanted);
    }
    // What the article reads at the end is part of it.
    let drifted = check(When::After, "drifted");
    assert_eq!(
        of("after A", drifted, go_on),
        "Completed: 1 of 1 test completed and passed. The article reads Drifted."
    );
    let changed = check(When::After, "changed");
    assert_eq!(
        of("after A", changed, Choice::End),
        "Ended: 1 of 1 test completed and passed. The article reads Changed."
    );
}

/// A run that ended early says how far it came, and what another one would add.
#[test]
fn a_run_that_ended_early_shows_what_the_article_had() {
    let (r, _, _) = run(
        &series(&["A"]),
        Script::default().with("run A", ended("operator_abort")),
    );
    let why = r.stopped().unwrap().why.join(" ");
    for said in [
        "The run was aborted by a person.",
        "Its record is 2026-12-24_r9.",
        "It had reached -3.0 dB.",
        "0.0 s at full level of the 60.0 s the test asks for",
        "Running it again adds 60.0 s at full level to the 0.0 s already given.",
    ] {
        assert!(why.contains(said), "{said}: {why}");
    }
}

/// A change is said to have come during a test only when the checks on both sides show it.
#[test]
fn a_change_is_the_tests_only_when_the_checks_before_and_after_show_it() {
    let of = |before: Value, after: f64| {
        let s = Script::default()
            .with("before A", checked(before))
            .with("after A", checked(entry(When::After, "changed", after)));
        let (r, _, _) = run(&series(&["A"]), s);
        (stopped_by(&r), r.stopped().unwrap().why.join(" "))
    };
    let (rule, why) = of(entry(When::Before, "drifted", 0.08), 0.12);
    assert_eq!(rule, Rule::AfterChanged);
    assert!(
        why.contains("8.0 percent before this test, 12.0 percent after it"),
        "{why}"
    );
    let (rule, why) = of(entry(When::Before, "drifted", 0.06), 0.12);
    assert_eq!(rule, Rule::AfterChangedDuring);
    assert!(why.contains("the article changed during the test"), "{why}");
    // A change found before the test, and one a person went on with, is not the test's.
    let s = Script::default()
        .with("before A", check(When::Before, "changed"))
        .with("after A", check(When::After, "changed"));
    let (mut r, mut s, _) = run(&series(&["A"]), s);
    assert_eq!(stopped_by(&r), Rule::BeforeChanged);
    r.release(&person(), Choice::GoOn, "x", 20.0).unwrap();
    go(&mut r, &mut s);
    assert_eq!(stopped_by(&r), Rule::AfterChanged);
}

/// An agent may stop a series, and the stop is never told as a person's.
#[test]
fn a_stop_says_who_asked_for_it() {
    let bench = Actor::Agent("Bench Agent".into());
    let mut r = started(&series(&["A"]));
    r.stop(&bench, 20.0);
    let stop = r.stopped().unwrap();
    assert_eq!(stop.asked_by.as_ref(), Some(&bench));
    assert_eq!(stop.why[0], "Stopped at the request of Bench Agent.");

    // During a run: the run's own outcome is a person's stop, for the module took the call.
    let mut s = Script::default().with("run A", ended("operator_stop"));
    let mut r = started(&series(&["A"]));
    assert!(matches!(drive(&mut r, &mut s).unwrap(), Next::Sign { .. }));
    sign(&mut r, Phase::Setups);
    r.declare_untouched(&person(), "x", 12.0).unwrap();
    loop {
        let Next::Act(act) = r.begin() else {
            panic!("{:?}", r.state())
        };
        if matches!(*act, Act::RunTest { .. }) {
            r.stop(&bench, 20.0);
        }
        r.answer(s.carry_out(&act), 21.0).unwrap();
        if r.stopped().is_some() {
            break;
        }
    }
    assert_eq!(
        r.stopped().unwrap().why[0],
        "Stopped at the request of Bench Agent."
    );
    assert_eq!(r.end_of(0), TestEnd::StoppedByAgent);
}

// ---- not signing ------------------------------------------------------------------------

#[test]
fn a_signature_declined_is_recorded_and_nothing_is_driven() {
    let mut r = Runner::new(&series(&["A"])).unwrap();
    for by in [agent("Bench Agent"), Actor::Rules] {
        assert_eq!(
            r.decline(&by, None, "", 9.0).unwrap_err().reason,
            "person_only"
        );
    }
    let nobody = Actor::Person(" ".into());
    assert_eq!(
        r.decline(&nobody, None, "", 9.0).unwrap_err().reason,
        "no_name"
    );
    assert_eq!(
        r.decline(&person(), Some("A"), "", 9.0).unwrap_err().reason,
        "no_such_test"
    );
    r.decline(&person(), None, "the band is wrong", 10.0)
        .unwrap();
    assert_eq!(r.state(), State::Ended);
    assert_eq!(
        r.outcome().unwrap(),
        "Ended: A. Engineer did not sign the series. Nothing was driven."
    );
    let d = r.decisions().iter().find(|d| d.rule == "declined").unwrap();
    assert_eq!(
        (d.by.clone(), d.reason.as_deref()),
        (person(), Some("the band is wrong"))
    );
    assert_eq!(r.begin(), Next::Ended);
    assert_eq!(r.start(&person(), 11.0).unwrap_err().reason, "not_signed");

    // At the second one, the series or one test: a stop, and no signature stands.
    let mut r = started(&series(&["A", "B"]));
    let mut s = Script::default();
    drive(&mut r, &mut s).unwrap();
    assert_eq!(
        r.decline(&person(), Some("C"), "", 20.0)
            .unwrap_err()
            .reason,
        "no_such_test"
    );
    r.decline(&person(), Some("B"), "", 20.0).unwrap();
    assert_eq!(stopped_by(&r), Rule::RevisionDeclined);
    assert_eq!(r.stopped().unwrap().test.as_deref(), Some("B"));
    r.release(&person(), Choice::LeaveOut, "x", 21.0).unwrap();
    assert!(matches!(drive(&mut r, &mut s).unwrap(), Next::Sign { .. }));
    assert_eq!(
        r.decline(&person(), Some("B"), "", 22.0)
            .unwrap_err()
            .reason,
        "no_such_test"
    );
    go(&mut r, &mut s);
    assert_eq!((s.count("run A"), s.count("run B")), (1, 0));
    assert_eq!(
        r.decline(&person(), None, "", 30.0).unwrap_err().reason,
        "nothing_to_sign"
    );
}

#[test]
fn a_series_is_put_down_by_a_person_and_never_while_it_runs() {
    let mut r = Runner::new(&series(&["A"])).unwrap();
    let bench = agent("Bench Agent");
    assert_eq!(
        r.put_down(&bench, "", 9.0).unwrap_err().reason,
        "person_only"
    );
    r.put_down(&person(), "not today", 9.0).unwrap();
    let d = r.decisions().last().unwrap();
    assert_eq!(
        (d.rule.as_str(), d.did.as_str()),
        ("put_down", "Puts the series down. Nothing was driven")
    );
    assert_eq!(
        r.state(),
        State::Unsigned,
        "it can be opened and signed later"
    );

    let mut r = started(&series(&["A"]));
    assert!(matches!(r.begin(), Next::Act(_)));
    assert_eq!(
        r.put_down(&person(), "", 12.0).unwrap_err().reason,
        "series_running"
    );
}

/// The number beside a verdict is the one it was made on, whichever of the two readings that is.
#[test]
fn a_check_says_which_reading_its_verdict_was_made_on() {
    let read = |gauge: f64| {
        let mut e = entry(When::Before, "changed", 0.02);
        e["reading"]["worst_gauge"] = json!({"channel": 2, "center_hz": 630.0, "value": gauge});
        let Outcome::Checked {
            model_hash, entry, ..
        } = checked(e)
        else {
            unreachable!()
        };
        let o = Outcome::Checked {
            model_hash,
            entry,
            shown: json!({"gauges": [{"channel": 2, "label": "2X+"}]}),
        };
        let r = run(&series(&["A"]), Script::default().with("before A", o)).0;
        let stop = r.stopped().unwrap().clone();
        assert_eq!(stop.rule, Rule::BeforeChanged);
        // The status and the record have the same.
        let kept = r.decisions().iter().find(|d| d.rule == "before_changed");
        assert_eq!(kept.unwrap().saw["decided"], stop.saw["decided"]);
        (stop.saw["decided"].clone(), stop.why.join(" "))
    };
    let (on, why) = read(0.12);
    assert_eq!(
        (&on["value"], &on["gauge"], &on["channel"], &on["center_hz"]),
        (&json!(0.12), &json!("2X+"), &json!(2), &json!(630.0))
    );
    assert!(why.contains("12.0 percent") && why.contains("2X+"), "{why}");
    let (on, why) = read(0.01);
    assert_eq!(
        (&on["value"], &on["gauge"], &on["channel"], &on["center_hz"]),
        (&json!(0.02), &Value::Null, &Value::Null, &json!(400.0))
    );
    assert!(!why.contains("2X+"), "{why}");
}

/// Carry `r` on to the run of A, ask for a stop while it is under way, and answer `how`.
fn stopped_beside(how: &str, by: &Actor) -> Runner {
    let mut s = Script::default().with("run A", ended(how));
    let mut r = started(&series(&["A"]));
    drive(&mut r, &mut s).unwrap();
    sign(&mut r, Phase::Setups);
    while r.stopped().is_none() {
        let Next::Act(act) = r.begin() else {
            panic!("{:?}", r.state())
        };
        if matches!(*act, Act::RunTest { .. }) {
            r.stop(by, 20.0);
        }
        r.answer(s.carry_out(&act), 21.0).unwrap();
    }
    r
}

/// What ended a run decides, never who asked for something beside it.
#[test]
fn a_run_its_protection_ended_is_never_called_stopped_by_a_person() {
    for by in [person(), agent("Bench Agent")] {
        let mut r = stopped_beside("aborted", &by);
        assert_eq!(r.end_of(0), TestEnd::EndedByProtection);
        let stop = r.stopped().unwrap().clone();
        assert_eq!(stop.asked_by, None);
        assert!(!stop.why[0].contains("request"), "{:?}", stop.why);
        let last = stop.why.last().unwrap();
        assert!(
            last.contains(by.name()) && last.contains("also asked"),
            "{last}"
        );
        r.release(&person(), Choice::End, "x", 22.0).unwrap();
        let said = r.outcome().unwrap();
        assert!(said.contains("ended by its protection"), "{said}");
        assert!(!said.contains("stopped by"), "{said}");
    }
    // A run a person's stop did end says so.
    let r = stopped_beside("operator_stop", &person());
    assert_eq!(r.end_of(0), TestEnd::StoppedByPerson);
    assert_eq!(r.stopped().unwrap().asked_by, Some(person()));
}

/// The channel table is under both signatures: another one takes them back, and putting the old
/// one back does not make them stand again.
#[test]
fn a_channel_table_that_is_not_the_signed_one_voids_every_signature() {
    let table = |g: f64| {
        json!([{"channel": 1, "gauge": "1X+", "enabled": true, "role": "control", "units": "g",
                "sensitivity_mv_per_eu": 100.0, "range": 50.0, "polarity": "positive",
                "interface": "single_ended", "physical": null, "limit": false,
                "abort": {"accel_g": g, "velocity_ips": null, "displacement_mil": null}}])
    };
    let mut r = Runner::new(&series(&["A"])).unwrap();
    assert!(r.set_table(table(40.0), 9.0));
    sign(&mut r, Phase::Series);
    r.start(&person(), 11.0).unwrap();
    let mut s = Script::default();
    drive(&mut r, &mut s).unwrap();
    sign(&mut r, Phase::Setups);
    assert!(
        !r.set_table(table(40.0), 12.0),
        "the same table is no change"
    );
    assert_eq!(r.state(), State::Running);
    assert!(r.set_table(table(50.0), 13.0));
    let d = r.decisions().last().unwrap();
    assert_eq!(d.rule, "table_changed");
    assert!(d.did.contains("was 40 g and is 50 g"), "{}", d.did);
    assert!(r.signatures().iter().all(|s| s.void));
    assert!(r.set_table(table(40.0), 14.0));
    assert_eq!(r.state(), State::Unsigned);
    // The step under way keeps the table it was given with.
    assert!(matches!(
        r.begin(),
        Next::Sign {
            phase: Phase::Series,
            ..
        }
    ));
    assert_eq!(s.count("run A"), 0);
    // Shown and signed again, it goes on to its end.
    sign(&mut r, Phase::Series);
    if r.state() == State::Ready {
        r.start(&person(), 15.0).unwrap();
    }
    assert_eq!(go(&mut r, &mut s), Next::Completed);
}

/// What a person may send in each state: the board's buttons are held to this file, and the
/// service's answers are too (`series_service.rs`).
#[test]
fn what_a_series_takes_in_each_state_is_in_its_file() {
    let mut seen: Vec<Value> = vec![json!({"state": "none", "takes": ["build", "load"]})];
    let mut at = |name: &str, r: &Runner, on_station: bool| {
        seen.push(json!({"state": name, "takes": r.takes(on_station)}));
    };
    let mut r = Runner::new(&series(&["A"])).unwrap();
    at("unsigned", &r, false);
    sign(&mut r, Phase::Series);
    at("ready", &r, false);
    r.start(&person(), 11.0).unwrap();
    at("running", &r, true);
    let mut s = Script::default().with("before A", check(When::Before, "changed"));
    drive(&mut r, &mut s).unwrap();
    at("waiting_for_signature", &r, false);
    go(&mut r, &mut s);
    assert_eq!(r.state(), State::Stopped);
    at("stopped", &r, false);
    at("stopped_held", &r, true);
    r.propose(&agent("Bench Agent"), Choice::End, "x", 20.0)
        .unwrap();
    at("stopped_proposal", &r, true);
    r.release(&person(), Choice::GoOn, "x", 21.0).unwrap();
    assert_eq!(go(&mut r, &mut s), Next::Completed);
    at("completed", &r, false);
    let mut r = Runner::new(&series(&["A"])).unwrap();
    r.decline(&person(), None, "", 9.0).unwrap();
    at("ended", &r, false);
    golden("series_takes.json", &json!(seen));
}

/// The library decides and nothing else: no clock, file, socket, thread or service in it.
#[test]
fn the_rules_reach_nothing_outside_themselves() {
    let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src/series");
    let mut read = 0;
    for f in std::fs::read_dir(dir).unwrap() {
        let path = f.unwrap().path();
        let text = std::fs::read_to_string(&path).unwrap();
        read += 1;
        for word in [
            "std::fs",
            "std::net",
            "std::thread",
            "std::time",
            "std::env",
            "tokio",
            "async ",
            "crate::server",
            "crate::station",
            "hertzforge_hal",
            "hertzforge_station",
        ] {
            assert!(!text.contains(word), "{}: {word}", path.display());
        }
    }
    assert_eq!(read, 10);
}

// ---- the protocol's examples --------------------------------------------------------------

/// `schema/golden/series/`: the frames of the contract (schema/PROTOCOL.md, "Series Run by
/// Rules"), each status and record as the runner makes it.
#[test]
fn the_golden_frames_are_what_the_runner_says() {
    let mut raw = series(&["A"]);
    raw["on_drifted"] = json!("person");
    let mut ids = 0..;
    let mut frames: Vec<(&str, Value)> = Vec::new();
    let mut request = |method: &str, params: Value| json!({"type": "request", "id": ids.next().unwrap(), "method": method, "params": params});
    let answer =
        |to: &Value, result: Value| json!({"type": "response", "id": to["id"], "result": result});

    let mut r = Runner::new(&raw).unwrap();
    golden("series_run.json", &raw);
    golden(
        "series_terms.json",
        &json!(sds_control::series::given::TERMS),
    );
    // The service adds where the series is saved.
    let status_of = |r: &Runner| {
        let mut s = r.status();
        s["folder"] = json!("20261223T120000Z_Bracket__vertical");
        for t in s["tests"].as_array_mut().into_iter().flatten() {
            t["levels"] = json!([[-3.0, 10.0], [0.0, 60.0]]);
        }
        s["check_s"] = json!(40.0);
        s["run_id"] = Value::Null;
        s["takes"] = json!(r.takes(false));
        s
    };
    let kept = std::env::temp_dir().join(format!("sds-control-folder-{}", std::process::id()));
    let mut file =
        SeriesRecord::create(&kept, &r, std::path::Path::new("bracket"), 1_798_027_200.0).unwrap();
    let load = request("series.load", json!({"path": "bracket/vertical"}));
    frames.push(("response_load", answer(&load, status_of(&r))));
    frames.push(("request_load", load));
    let digest = r.status()["to_sign"]["digest"].clone();
    let sign_it = request(
        "series.sign",
        json!({"digest": digest, "operator": "A. Engineer",
        "untouched": {"reason": "Nothing was moved since the survey"}}),
    );
    let refused = r
        .sign(
            &Actor::Agent("Bench agent".into()),
            digest.as_str().unwrap(),
            9.0,
        )
        .unwrap_err();
    frames.push((
        "response_sign_refused",
        json!({"type": "response", "id": sign_it["id"],
               "error": {"code": "refused", "reason": refused.reason, "message": refused.message}}),
    ));
    frames.push(("request_sign", sign_it));
    frames.push((
        "request_decline",
        request(
            "series.decline",
            json!({"operator": "A. Engineer", "test": "A", "reason": "The notch is too deep"}),
        ),
    ));
    frames.push((
        "request_unload",
        request(
            "series.unload",
            json!({"operator": "A. Engineer", "reason": "Not this week"}),
        ),
    ));
    r.sign(at_the_seat(), digest.as_str().unwrap(), 10.0)
        .unwrap();
    r.start(&person(), 11.0).unwrap();
    frames.push(("request_start", request("series.start", json!({}))));
    file.save(&r, 1_798_027_260.0).unwrap();

    let mut s = Script::default().with("before A", check(When::Before, "changed"));
    drive(&mut r, &mut s).unwrap();
    let status = request("series.status", json!({}));
    frames.push(("response_status", answer(&status, status_of(&r))));
    frames.push(("request_status", status));
    go(&mut r, &mut s);
    frames.push((
        "event_changed",
        json!({"type": "event", "topic": "series.changed", "seq": 1, "data": status_of(&r)}),
    ));
    let why = "The band at 400 Hz moved down, as after a loose bolt";
    let agent = Actor::Agent("Bench agent".into());
    let propose = request("series.propose", json!({"choice": "again", "reason": why}));
    r.propose(&agent, Choice::Again, why, 27.0).unwrap();
    frames.push(("response_propose", answer(&propose, status_of(&r))));
    frames.push(("request_propose", propose));
    let made = r.stopped().unwrap().proposals[0].seq;
    let no = "The bolt is tight";
    frames.push((
        "request_put_aside",
        request(
            "series.put_aside",
            json!({"proposal": made, "reason": no, "operator": "A. Engineer"}),
        ),
    ));
    r.put_aside(at_the_seat(), made, no, 28.0).unwrap();
    let why = "The response is the same on a second look";
    r.propose(&agent, Choice::GoOn, why, 29.0).unwrap();
    let made = r.stopped().unwrap().proposals[0].seq;
    let choice = json!({"choice": "go_on", "reason": "A bolt was tightened",
                        "operator": "A. Engineer", "proposal": made});
    frames.push(("request_release", request("series.release", choice)));
    let why = "A bolt was tightened";
    r.release_with(at_the_seat(), Choice::GoOn, why, Some(made), 30.0)
        .unwrap();
    frames.push(("request_stop", request("series.stop", json!({}))));
    go(&mut r, &mut s);
    file.save(&r, 1_798_030_800.0).unwrap();
    golden_folder("series_folder", file.folder());
    // Put down first: on Windows a loaded series' record cannot be removed.
    drop(file);
    std::fs::remove_dir_all(&kept).unwrap();
    let record = request("series.record", json!({"after": 6}));
    let last = r.decisions().len();
    let after: Vec<_> = r.decisions().iter().filter(|d| d.seq > 6).collect();
    frames.push((
        "response_record",
        answer(&record, json!({"entries": after, "last": last})),
    ));
    frames.push(("request_record", record));
    let whole = request("series.read", json!({}));
    let mut read = r.read_whole();
    read["folder"] = status_of(&r)["folder"].clone();
    read["path"] = json!("/data/series/20261223T120000Z_Bracket__vertical");
    frames.push(("response_read", answer(&whole, read)));
    frames.push(("request_read", whole));
    let build = request(
        "series.build",
        json!({"plan": {
            "format": "hertzforge-series-plan/1", "name": "Bracket, Vertical", "notes": "",
            "model": {"path": "models/bracket", "content_hash": "0db951a5ebf2"}, "unit": "SN 7",
            "policy": {"by": "A. Engineer", "basis": "Test plan 4", "two_people": "required",
                       "response_percent": 70, "drive_percent": 80},
            "on_drifted": "person", "on_compared": "person",
            "tests": [{"name": "A", "module": "mimo_random", "setup": {},
                       "specification": {"name": "Bracket Life", "revision": "B", "sha256": null},
                       "start_mode": "step",
                       "conditions": {"lines_percent": 90, "alarms": "recorded"}, "note": ""}]}}),
    );
    frames.push((
        "response_build",
        answer(&build, json!({"path": "prepared/bracket-vertical"})),
    ));
    frames.push(("request_build", build));
    let list = request("series.list", json!({}));
    let known = json!({
        "prepared": [{"path": "prepared/bracket", "at_unix": 1_798_027_000.0, "name": "Bracket, Vertical",
                      "design": "Bracket", "unit": "SN 7", "tests": ["A", "B"], "problem": null},
                     {"path": "prepared/old", "at_unix": 1_798_026_000.0, "name": null, "design": null,
                      "unit": null, "tests": [], "problem": "The series has no tests."}],
        "data_folder": "/data",
        "models": [{"path": "models/bracket", "content_hash": "0db951a5ebf2", "design": "Bracket",
                    "unit": "SN 7", "source": "SIM", "highest_db": -3.0,
                    "at_unix": 1_798_020_000.0}],
        "saved": [{"folder": "20261223T120000Z_Bracket__vertical", "name": "Bracket, Vertical",
                   "design": "Bracket", "unit": "SN 7", "state": "running", "put_down": false, "outcome": null,
                   "at_unix": 1_798_027_260.0}]});
    frames.push(("response_list", answer(&list, known)));
    frames.push(("request_list", list));
    let curves = request("series.read", json!({"test": "A"}));
    frames.push((
        "response_read_test",
        answer(&curves, r.curves("A").unwrap()),
    ));
    frames.push(("request_read_test", curves));
    let asked = json!({"lines_percent": 95, "alarms": "none"});
    let run = "runs/random/20261223T120500Z_Golden_Random";
    let judge = request("run.judge", json!({"folder": run, "parameters": asked}));
    let folder =
        std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/runs/random");
    let terms = sds_control::judgment::Terms::read(asked.as_object().unwrap()).unwrap();
    let facts = sds_control::judgment::facts::read(&folder, &terms).unwrap();
    let mut verdict = sds_control::judgment::judge(&facts, &terms, asked.as_object().unwrap());
    verdict["folder"] = json!(format!("/data/{run}"));
    frames.push(("response_judge", answer(&judge, verdict)));
    frames.push(("request_judge", judge));

    for (name, frame) in &frames {
        golden(&format!("series/{name}.json"), frame);
    }
}

// ---- what a signature shows ---------------------------------------------------------------

/// Every number and text under `v`, by its pointer.
fn leaves(v: &Value, at: &str, out: &mut Vec<String>) {
    match v {
        Value::Object(m) => m
            .iter()
            .for_each(|(k, x)| leaves(x, &format!("{at}/{k}"), out)),
        Value::Array(a) => a
            .iter()
            .enumerate()
            .for_each(|(i, x)| leaves(x, &format!("{at}/{i}"), out)),
        _ => out.push(at.to_owned()),
    }
}

#[test]
fn every_value_of_the_policy_is_in_the_words_signed() {
    use sds_control::series::sheet;
    let mut raw = series(&["A"]);
    raw["policy"]["two_people"] = json!("required");
    name_policy(&mut raw);
    let of = |raw: &Value| {
        let g = Runner::new(raw).map(|r| r.given().clone());
        g.map(|g| {
            (
                sheet::policy(&g),
                g.terms(),
                sheet::whole(&g, &json!([]), None, vec![]),
            )
        })
    };
    let was = of(&raw).unwrap();
    let mut all = Vec::new();
    leaves(&raw["policy"]["classes"], "/policy/classes", &mut all);
    assert!(all.len() > 25, "{all:?}");
    for at in all {
        let mut raw = raw.clone();
        let v = raw.pointer_mut(&at).unwrap();
        *v = match &*v {
            Value::Number(n) if n.as_f64() == Some(0.0) => json!(0.01),
            Value::Number(n) => json!(n.as_f64().unwrap() * 1.001),
            Value::String(s) if s == "with_person" => json!("not_allowed"),
            Value::String(s) if s == "without_person" => json!("with_person"),
            Value::String(s) => json!(format!("{s} too")),
            other => panic!("{at}: {other}"),
        };
        if at.ends_with("/most") {
            *raw.pointer_mut(&at).unwrap() = json!(3);
        }
        name_policy(&mut raw);
        let now = of(&raw).unwrap_or_else(|p| panic!("{at}: {p:?}"));
        assert_ne!(now.0, was.0, "{at} changed and no word did");
    }
    // The limits hold when nothing may be changed, and are said then too.
    for c in ["feasibility", "notches", "reference", "reshape"] {
        raw["policy"]["classes"][c]["state"] = json!("not_allowed");
    }
    name_policy(&mut raw);
    let always = of(&raw).unwrap().0["always"].to_string();
    assert!(
        always.contains("90 percent of each gauge's limit"),
        "{always}"
    );
    assert!(
        always.contains("80 percent of each drive's ceiling"),
        "{always}"
    );
}

#[test]
fn every_term_and_pass_condition_is_in_the_words_signed() {
    use sds_control::series::sheet;
    let raw = series(&["A"]);
    let terms = |raw: &Value| Runner::new(raw).unwrap().given().terms();
    let was = terms(&raw);
    for (at, value) in [
        ("/on_drifted", json!("person")),
        ("/on_compared", json!("person")),
        ("/tests/0/start_mode", json!("compare")),
        ("/policy/two_people", json!("required")),
    ] {
        let mut raw = raw.clone();
        *raw.pointer_mut(at).unwrap() = value;
        name_policy(&mut raw);
        let now = terms(&raw);
        let changed = |k: &str| {
            let of = |v: &Value| -> Vec<Value> {
                v.as_array().unwrap().iter().map(|t| t[k].clone()).collect()
            };
            of(&now) != of(&was)
        };
        assert!(changed("words"), "{at}: no word of the terms changed");
        assert!(now
            .as_array()
            .unwrap()
            .iter()
            .all(|t| t["words"].is_string()));
    }

    let passes = |p: Value| {
        let mut raw = raw.clone();
        raw["tests"][0]["recipes"] =
            json!([{"name": "run.pass_conditions", "version": 1, "parameters": p}]);
        sheet::passes(&Runner::new(&raw).unwrap().given().tests[0].recipes)
    };
    let stated = json!({"lines_percent": 95, "time_percent": 90, "full_level_s": 60,
                        "limit_over_db": 1, "alarms": "none"});
    let was = passes(stated.clone());
    for k in sds_control::judgment::PARAMETERS {
        let mut p = stated.clone();
        p[k] = match &p[k] {
            Value::Number(n) => json!(n.as_f64().unwrap() * 0.5),
            _ => json!("recorded"),
        };
        assert_ne!(passes(p), was, "{k} changed and no word did");
        let mut p = stated.clone();
        p.as_object_mut().unwrap().remove(k);
        assert_ne!(passes(p), was, "{k} was left out and no word changed");
    }
    // Another recipe is named whole.
    let mut raw = raw.clone();
    raw["tests"][0]["recipes"] =
        json!([{"name": "own.rule", "version": 7, "digest": "abc", "parameters": {"most": 4}}]);
    let said = sheet::passes(&Runner::new(&raw).unwrap().given().tests[0].recipes).join(" ");
    for w in ["own.rule", "7", "abc", "most 4"] {
        assert!(said.contains(w), "{said}");
    }
    raw["tests"][0]["recipes"] = json!([]);
    raw["series"]["tests"][0]["pass_conditions"] = json!([]);
    let said = sheet::passes(&Runner::new(&raw).unwrap().given().tests[0].recipes).join(" ");
    assert!(said.contains("Nothing judges it"), "{said}");
}

/// The words of the terms and of what always stops, against the rules they speak of.
#[test]
fn the_words_of_the_terms_are_those_of_the_rules() {
    use sds_control::series::{given::TERMS, sheet};
    let words = |t: &str, v: &str| {
        let found = TERMS.iter().find(|(n, w, _)| (*n, *w) == (t, v));
        found.unwrap().2
    };
    // What a person may do at the stop a term makes.
    for (term, rule) in [
        ("on_drifted", Rule::BeforeDrifted),
        ("on_compared", Rule::BeforeCompared),
    ] {
        let said = words(term, "person");
        for (c, w) in [
            (Choice::GoOn, "go on (in Step)"),
            (Choice::Again, "repeat the check"),
            (Choice::LeaveOut, "leave the test out"),
            (Choice::End, "end the series"),
            (Choice::TailorAgain, "tailor"),
            (Choice::Resume, "resume"),
        ] {
            assert_eq!(rule.choices().contains(&c), said.contains(w), "{term}: {w}");
        }
    }
    for w in sheet::at_level_words() {
        assert!(words("start_mode", "at_level").contains(&w), "{w}");
    }
    // Every rule that stops is said to, or is a term's to decide.
    let of_terms = [
        Rule::BeforeDrifted,
        Rule::AfterDrifted,
        Rule::BeforeCompared,
        Rule::AfterCompared,
    ];
    for r in Rule::ALL {
        let stops = !r.choices().is_empty() && !of_terms.contains(r);
        assert_eq!(sheet::always_stops(*r).is_some(), stops, "{r:?}");
    }
}

#[test]
fn a_term_left_out_is_read_as_the_cautious_one_and_said() {
    let mut raw = series(&["A"]);
    raw.as_object_mut().unwrap().remove("on_drifted");
    raw.as_object_mut().unwrap().remove("on_compared");
    raw["policy"].as_object_mut().unwrap().remove("two_people");
    raw["tests"][0]
        .as_object_mut()
        .unwrap()
        .remove("start_mode");
    name_policy(&mut raw);
    let r = Runner::new(&raw).unwrap();
    let values: Vec<_> = r
        .given()
        .terms()
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t["value"].as_str().unwrap().to_owned())
        .collect();
    assert_eq!(values, ["person", "person", "required", "step"]);
    let sheet = sds_control::series::sheet::whole(r.given(), r.table(), None, vec![]);
    assert_eq!(sheet["unsaid"].as_array().unwrap().len(), 4, "{sheet}");
    let r = Runner::new(&series(&["A"])).unwrap();
    let sheet = sds_control::series::sheet::whole(r.given(), r.table(), None, vec![]);
    assert_eq!(sheet["unsaid"], json!([]));
}

#[test]
fn a_member_nobody_here_knows_is_refused_by_name() {
    for (at, name) in [
        ("", "policy.extra"),
        ("/policy/classes/notches", ""),
        ("/policy/classes/notches/bands/0", ""),
        ("/series", ""),
        ("/series/tests/0", ""),
        ("/series/tests/0/levels/0", ""),
        ("/series/tests/0/specification", ""),
        ("/tests/0", ""),
    ] {
        let mut raw = series(&["A"]);
        let (at, member) = if at.is_empty() {
            ("/policy", name)
        } else {
            (at, "extra")
        };
        raw.pointer_mut(at).unwrap()["extra"] = json!(1);
        name_policy(&mut raw);
        let p = Runner::new(&raw).map(|_| ()).unwrap_err();
        assert_eq!(p[0].reason, "unknown_member", "{at}: {p:?}");
        assert!(p[0].message.contains(member), "{}", p[0].message);
    }
    let mut raw = series(&["A"]);
    raw["series"]["extra_a"] = json!(1);
    raw["policy"]["extra_b"] = json!(null);
    name_policy(&mut raw);
    let p = Runner::new(&raw).map(|_| ()).unwrap_err();
    assert!(
        p[0].message.contains("series.extra_a") && p[0].message.contains("policy.extra_b"),
        "{}",
        p[0].message
    );
    // One it knows and does not hold anything to.
    let mut raw = series(&["A"]);
    raw["series"]["envelope"] = json!({"sha256": "e"});
    let p = Runner::new(&raw).map(|_| ()).unwrap_err();
    assert_eq!(p[0].reason, "envelope_not_held");
}

/// To the second signature, signed first by `first`.
fn at_the_second(two_people: Option<&str>, first: &str) -> (Runner, String) {
    let mut raw = series(&["A"]);
    raw["policy"].as_object_mut().unwrap().remove("two_people");
    if let Some(v) = two_people {
        raw["policy"]["two_people"] = json!(v);
    }
    name_policy(&mut raw);
    let mut r = Runner::new(&raw).unwrap();
    let digest = r.due().unwrap();
    r.sign(&Actor::Person(first.into()), &digest, 1.0).unwrap();
    r.start(&Actor::Person(first.into()), 2.0).unwrap();
    drive(&mut r, &mut Script::default()).unwrap();
    assert_eq!(r.state(), State::WaitingForSignature);
    let digest = r.due().unwrap();
    (r, digest)
}

#[test]
fn both_signatures_by_one_person_are_refused_or_said() {
    for term in [None, Some("required")] {
        let (mut r, digest) = at_the_second(term, "K. Cross");
        for same in ["K. Cross", " k.  cross "] {
            let e = r.sign(&Actor::Person(same.into()), &digest, 3.0);
            assert_eq!(e.unwrap_err().reason, "same_person", "{term:?} {same}");
        }
        assert_eq!(r.state(), State::WaitingForSignature);
        r.sign(&Actor::Person("L. Hart".into()), &digest, 3.0)
            .unwrap();
        assert_eq!(r.status()["same_person"], Value::Null);
    }
    let (mut r, digest) = at_the_second(Some("not_required"), "K. Cross");
    assert_eq!(r.status()["same_person"], Value::Null);
    r.sign(&Actor::Person("k. cross".into()), &digest, 3.0)
        .unwrap();
    let said = r.status()["same_person"].as_str().unwrap().to_owned();
    assert_eq!(said, "Both signatures are by the same person, k. cross.");
    let d = r.decisions().iter().rfind(|d| d.rule == "signed_setups");
    let did = &d.unwrap().did;
    assert!(
        did.contains("Both signatures are by the same person"),
        "{did}"
    );
}

// ---- who signs, and an agent's proposals --------------------------------------------------

/// A series stopped at a Changed check.
fn stopped_at_a_change() -> (Runner, Script) {
    let s = Script::default().with("before A", check(When::Before, "changed"));
    let (r, s, _) = run(&series(&["A"]), s);
    assert_eq!(stopped_by(&r), Rule::BeforeChanged);
    (r, s)
}

fn agent(name: &str) -> Actor {
    Actor::Agent(name.into())
}

#[test]
fn a_signature_and_a_release_keep_the_persons_name_and_their_seat() {
    let mut r = Runner::new(&series(&["A"])).unwrap();
    let Next::Sign { digest, .. } = r.begin() else {
        panic!()
    };
    r.sign(at_the_seat(), &digest, 1.0).unwrap();
    r.declare_untouched(at_the_seat(), "Nothing moved", 1.0)
        .unwrap();
    let signed = &r.status()["signatures"][0];
    assert_eq!(signed["by"], "A. Engineer");
    assert_eq!(signed["seat"], "Station 1");
    for d in r.decisions() {
        assert_eq!(
            (&d.by, d.seat.as_deref()),
            (&person(), Some("Station 1")),
            "{}",
            d.rule
        );
    }
    // A state saved before the seat was kept still opens.
    let mut old = r.save();
    let text = old.to_string().replace(",\"seat\":\"Station 1\"", "");
    assert!(!text.contains("Station 1"), "{text}");
    old = serde_json::from_str(&text).unwrap();
    let back = Runner::restore(&old, 2.0).unwrap();
    assert_eq!(back.status()["signatures"][0]["seat"], Value::Null);
    assert_eq!(back.state(), State::Ready);

    let (mut r, _) = stopped_at_a_change();
    let nobody = Signer {
        who: Actor::Person("  ".into()),
        seat: Some("Station 1".into()),
    };
    let refused = r.release(&nobody, Choice::End, "seen", 3.0).unwrap_err();
    assert_eq!(refused.reason, "no_name");
    r.release(at_the_seat(), Choice::End, "seen", 3.0).unwrap();
    let d = r
        .decisions()
        .iter()
        .rfind(|d| d.rule == "released")
        .unwrap();
    assert_eq!(
        (d.by.name(), d.seat.as_deref()),
        ("A. Engineer", Some("Station 1"))
    );
}

/// A person reads the most cautious release first, at every stop.
#[test]
fn the_releases_of_a_stop_go_from_the_most_cautious_to_the_least() {
    let order = [
        Choice::End,
        Choice::LeaveOut,
        Choice::TailorAgain,
        Choice::Again,
        Choice::Resume,
        Choice::GoOn,
    ];
    let place = |c: &Choice| order.iter().position(|o| o == c).unwrap();
    for rule in Rule::ALL {
        let c = rule.choices();
        assert!(
            c.windows(2).all(|w| place(&w[0]) < place(&w[1])),
            "{rule:?}"
        );
        assert!(c.is_empty() || c[0] == Choice::End, "{rule:?}");
    }
}

#[test]
fn an_agents_proposal_stands_beside_the_stop_and_releases_nothing() {
    let (mut r, mut s) = stopped_at_a_change();
    let acts = s.acts.len();
    r.propose(&agent("Bench agent"), Choice::GoOn, " Looks the same ", 5.0)
        .unwrap();
    assert_eq!(stopped_by(&r), Rule::BeforeChanged);
    assert!(matches!(go(&mut r, &mut s), Next::Stopped(_)));
    assert_eq!(s.acts.len(), acts, "a proposal carries nothing out");
    let shown = &r.status()["stop"]["proposals"][0];
    assert_eq!(shown["by"], "Bench agent");
    assert_eq!(shown["choice"], "go_on");
    assert_eq!(shown["reason"], "Looks the same");
    assert_eq!(shown["seq"], r.decisions().last().unwrap().seq);

    // Accepting is the person's own release, with their own reason.
    let seq = shown["seq"].as_u64();
    let by_agent = r.release_with(&agent("Bench agent"), Choice::GoOn, "x", seq, 6.0);
    assert_eq!(by_agent.unwrap_err().reason, "person_only");
    let bare = r.release_with(&person(), Choice::GoOn, " ", seq, 6.0);
    assert_eq!(bare.unwrap_err().reason, "no_reason");
    let other = r.release_with(&person(), Choice::End, "x", seq, 6.0);
    assert_eq!(other.unwrap_err().reason, "not_proposed");
    r.release_with(&person(), Choice::GoOn, "I looked too", seq, 6.0)
        .unwrap();
    let d = r.decisions().last().unwrap();
    assert_eq!((d.by.clone(), d.saw["proposal"].as_u64()), (person(), seq));
    assert_eq!(go(&mut r, &mut s), Next::Completed);
}

#[test]
fn a_proposal_is_an_agents_one_each_and_only_what_the_stop_offers() {
    let (mut r, mut s) = stopped_at_a_change();
    let a = agent("Bench agent");
    let mut no = |by: &Actor, c: Choice, why: &str| r.propose(by, c, why, 5.0).unwrap_err().reason;
    assert_eq!(no(&person(), Choice::End, "x"), "agent_only");
    assert_eq!(no(&Actor::Rules, Choice::End, "x"), "agent_only");
    assert_eq!(no(&a, Choice::Resume, "x"), "not_offered");
    assert_eq!(no(&a, Choice::End, "  "), "no_reason");
    let long = "x".repeat(sds_control::series::runner::PROPOSAL_WORDS + 1);
    assert_eq!(no(&a, Choice::End, &long), "reason_too_long");
    r.propose(&a, Choice::End, "x", 5.0).unwrap();
    let twice = r.propose(&a, Choice::End, "x", 5.0).unwrap_err();
    assert_eq!(twice.reason, "already_proposed");
    r.propose(&a, Choice::Again, "y", 5.0).unwrap();
    r.propose(&agent("Night agent"), Choice::LeaveOut, "z", 5.0)
        .unwrap();
    let stands: Vec<_> = r.stopped().unwrap().proposals.iter().collect();
    assert_eq!(stands.len(), 2, "one of each agent, its last");
    assert_eq!(stands[0].choice, Choice::Again);
    // The first is replaced, so a person cannot accept it.
    let replaced = stands[0].seq - 1;
    let gone = r.release_with(&person(), Choice::End, "x", Some(replaced), 6.0);
    assert_eq!(gone.unwrap_err().reason, "not_proposed");
    for k in 0.. {
        if let Err(e) = r.propose(&a, Choice::End, &format!("again {k}"), 7.0) {
            assert_eq!((e.reason, k), ("proposal_limit", 17));
            break;
        }
    }
    // A next stop starts with none.
    r.release(&person(), Choice::GoOn, "looked", 8.0).unwrap();
    assert_eq!(
        r.propose(&a, Choice::End, "x", 8.0).unwrap_err().reason,
        "not_stopped"
    );
    go(&mut r, &mut s);
}

#[test]
fn a_person_puts_a_proposal_aside_and_the_stop_stays() {
    let (mut r, _) = stopped_at_a_change();
    let a = agent("Bench agent");
    r.propose(&a, Choice::GoOn, "the same", 5.0).unwrap();
    let seq = r.stopped().unwrap().proposals[0].seq;
    let own = r.put_aside(&a, seq, "", 6.0).unwrap_err();
    assert_eq!(own.reason, "person_only");
    let other = r.put_aside(&person(), seq + 1, "", 6.0).unwrap_err();
    assert_eq!(other.reason, "not_proposed");
    r.put_aside(at_the_seat(), seq, "It is not", 6.0).unwrap();
    assert_eq!(stopped_by(&r), Rule::BeforeChanged);
    assert!(r.stopped().unwrap().proposals.is_empty());
    let accepted = r.release_with(&person(), Choice::GoOn, "x", Some(seq), 7.0);
    assert_eq!(accepted.unwrap_err().reason, "not_proposed");
    r.release(&person(), Choice::End, "seen", 8.0).unwrap();
    let stops = r.stops();
    assert_eq!(stops.len(), 1);
    assert_eq!(stops[0]["proposals"][0]["put_aside_by"], "A. Engineer");
    assert_eq!(stops[0]["release"]["choice"], "end");
}

#[test]
fn the_series_is_read_whole_with_both_curves_of_a_test() {
    let (mut r, mut s) = stopped_at_a_change();
    r.release(at_the_seat(), Choice::GoOn, "looked", 8.0)
        .unwrap();
    go(&mut r, &mut s);
    let v = r.read_whole();
    assert_eq!(v["signatures"].as_array().unwrap().len(), 2);
    let signed = json!({"series": v["digest"], "table": r.table()});
    assert_eq!(
        v["signatures"][0]["digest"],
        sds_control::series::signing::first_digest(&signed)
    );
    assert_eq!(v["model"]["content_hash"], MODEL);
    assert_eq!(v["tests"][0]["revision"], "B-t1");
    assert_eq!(v["stops"][0]["rule"], "before_changed");
    assert_eq!(v["stops"][0]["release"]["seat"], "Station 1");
    let c = r.curves("A").unwrap();
    let issued = series(&["A"])["tests"][0]["issued"].clone();
    assert_eq!(c["gauges"][0]["issued"], issued[0]["psd"]);
    let tailored = prediction(&setup("tailored"))["reference"].clone();
    assert_eq!(c["gauges"][0]["tailored"], tailored[0]["psd"]);
    assert_ne!(c["gauges"][0]["tailored"], c["gauges"][0]["issued"]);
    assert_eq!(r.curves("Z"), None);
    // Nothing tailored yet: the issued one alone.
    let fresh = Runner::new(&series(&["A"])).unwrap();
    assert_eq!(
        fresh.curves("A").unwrap()["gauges"][0]["tailored"],
        json!(null)
    );
}

#[test]
fn a_run_that_failed_and_one_that_was_not_judged_stop_by_their_own_rules() {
    let judge = |v: Vec<Value>| {
        let mut o = completed(Start::AtLevel, "pass");
        if let Outcome::Completed(r) = &mut o {
            r.verdicts = v;
        }
        let r = run(&series(&["A"]), Script::default().with("run A", o)).0;
        (stopped_by(&r), r.stopped().unwrap().why.join(" "))
    };
    let mut fails = verdict("fail");
    fails["checks"] = json!([{"criterion": "time at full level", "channel": null, "label": null,
                              "measure": "seconds", "test": "at least", "limit": 60.0,
                              "measured": 12.0, "result": "fail"}]);
    let (rule, why) = judge(vec![fails]);
    assert_eq!(rule, Rule::RunRecipe);
    assert!(
        why.contains("time at full level (seconds at least 60.0, measured 12.0)"),
        "{why}"
    );
    let none = json!({"not_judged": "No judgment exists yet for sine runs"});
    let (rule, why) = judge(vec![none]);
    assert_eq!(rule, Rule::RunNotJudged);
    assert!(why.contains("sine runs"), "{why}");
    assert_eq!(judge(vec![]).0, Rule::RunNotJudged);
}

// ---- its files --------------------------------------------------------------------------

fn scratch(name: &str) -> std::path::PathBuf {
    let dir = std::env::temp_dir().join(format!("series-rules-{name}-{}", std::process::id()));
    std::fs::remove_dir_all(&dir).ok();
    dir
}

#[test]
fn a_record_is_read_back_as_it_was_left_and_refused_when_a_line_was_changed() {
    use sds_control::series_record::{SeriesRecord, RECORD};
    use sha2::Digest;
    let root = scratch("record");
    let mut r = Runner::new(&series(&["A"])).unwrap();
    let mut kept = SeriesRecord::create(&root, &r, &root, 1.0).unwrap();
    let folder = kept.folder().to_path_buf();
    let other = SeriesRecord::create(&root, &r, &root, 1.0).unwrap();
    assert_ne!(other.folder(), folder, "a folder is never taken over");
    sign(&mut r, Phase::Series);
    kept.save(&r, 2.0).unwrap();
    let before = std::fs::read(folder.join("state-3.json")).unwrap();
    r.start(&person(), 11.0).unwrap();
    kept.save(&r, 3.0).unwrap();
    let path = folder.join(RECORD);
    let whole = std::fs::read_to_string(&path).unwrap();
    let reason = || SeriesRecord::look(&folder).map(|_| ()).unwrap_err().reason;
    // One that is loaded is not taken up a second time, and is once it is let go.
    let e = SeriesRecord::open(&folder, None).map(|_| ()).unwrap_err();
    assert_eq!(e.reason, "series_in_use", "{}", e.message);
    drop(kept);

    // Any line changed, taken out or put in another order.
    let lines: Vec<&str> = whole.lines().collect();
    assert_eq!(lines.len(), 4);
    for at in 0..lines.len() {
        let mut one = lines.clone();
        let changed = one[at].replacen("\"at_unix\":", "\"at_unix\":1", 1);
        one[at] = &changed;
        std::fs::write(&path, one.join("\n") + "\n").unwrap();
        assert_eq!(reason(), "record_altered", "line {at} changed");
        let mut fewer = lines.clone();
        fewer.remove(at);
        std::fs::write(&path, fewer.join("\n") + "\n").unwrap();
        assert_eq!(reason(), "record_altered", "line {at} taken out");
        // Changed with its own hash made to fit, it no longer fits the line after it.
        if at + 1 < lines.len() {
            let body = changed.rsplit_once(",\"sha256\":").unwrap().0;
            let hash = sha2::Sha256::digest(format!("{body}}}").as_bytes());
            let hash: String = hash.iter().map(|b| format!("{b:02x}")).collect();
            let fitted = format!("{body},\"sha256\":\"{hash}\"}}");
            one[at] = &fitted;
            std::fs::write(&path, one.join("\n") + "\n").unwrap();
            assert_eq!(reason(), "record_altered", "line {at} fitted");
        }
    }
    // The last line taken out with an older state put back is a whole older record: a chain
    // cannot tell, and the guide says so.
    std::fs::write(folder.join("state-3.json"), before).unwrap();
    std::fs::write(&path, lines[..3].join("\n") + "\n").unwrap();
    assert_eq!(
        SeriesRecord::look(&folder).unwrap().state["given"],
        r.save()["given"]
    );
    std::fs::remove_file(folder.join("state-3.json")).unwrap();

    // A line cut short as the service stopped is no edit, and the next takes its place.
    std::fs::write(&path, format!("{whole}{{\"at_unix\":")).unwrap();
    let mut opened = SeriesRecord::open(&folder, None).unwrap();
    assert_eq!(opened.state, r.save());
    assert_eq!(opened.prepared, root);
    let back = Runner::restore(&opened.state, 4.0).unwrap();
    opened.record.save(&back, 4.0).unwrap();
    let again = std::fs::read_to_string(&path).unwrap();
    assert!(again.starts_with(&whole) && again.lines().count() == 5);
    SeriesRecord::look(&folder).unwrap();
    drop(opened);

    std::fs::write(&path, "").unwrap();
    assert_eq!(reason(), "record_unreadable");
    drop(other);
    std::fs::remove_dir_all(&root).ok();
}

/// The series beside its record is what a person opens to see what was signed.
#[test]
fn a_series_file_that_is_not_the_records_is_found_when_it_is_taken_up() {
    let dir = scratch("other-series-file");
    let r = Runner::new(&series(&["A"])).unwrap();
    let record = SeriesRecord::create(&dir, &r, &dir, 1.0).unwrap();
    let folder = record.folder().to_path_buf();
    assert!(SeriesRecord::look(&folder).is_ok());
    let mut other = series(&["A"]);
    other["on_drifted"] = json!("person");
    std::fs::write(folder.join("series.json"), other.to_string()).unwrap();
    let e = SeriesRecord::look(&folder).err().unwrap();
    assert_eq!(e.reason, "record_altered", "{}", e.message);
    std::fs::remove_file(folder.join("series.json")).unwrap();
    assert!(SeriesRecord::look(&folder).is_err());
    drop(record);
    std::fs::remove_dir_all(&dir).ok();
}

/// A record changed under a loaded series takes no more lines: one more would have made it look
/// whole, over a file that is not. On Windows nobody can change one meanwhile, which
/// `a_loaded_series_keeps_its_record_from_a_copy_on_windows` shows.
#[cfg(not(windows))]
#[test]
fn a_record_changed_while_the_series_is_loaded_takes_no_more_lines() {
    let dir = scratch("changed-under");
    let mut r = Runner::new(&series(&["A"])).unwrap();
    let mut record = SeriesRecord::create(&dir, &r, &dir, 1.0).unwrap();
    let file = record.folder().join("record.jsonl");
    sign(&mut r, Phase::Series);
    record.save(&r, 2.0).unwrap();
    let whole = std::fs::read_to_string(&file).unwrap();
    let first = whole.split_inclusive('\n').next().unwrap();
    for (what, text) in [
        ("edited", whole.replacen("A. Engineer", "B. Engineer", 1)),
        ("shortened", first.to_owned()),
        ("emptied", String::new()),
        ("another", format!("{first}{first}")),
    ] {
        std::fs::write(&file, &text).unwrap();
        let e = record.save(&r, 3.0).unwrap_err();
        assert!(e.contains("was changed"), "{what}: {e}");
        assert_eq!(std::fs::read_to_string(&file).unwrap(), text, "{what}");
    }
    // What a write cut short left at the end is not a change.
    std::fs::write(&file, format!("{whole}{{\"n\"")).unwrap();
    record.save(&r, 4.0).unwrap();
    let folder = record.folder().to_path_buf();
    // Read back, it is held to the same.
    let mut again = SeriesRecord::open(&folder, record.in_use()).unwrap().record;
    again.save(&r, 5.0).unwrap();
    let now = std::fs::read_to_string(&file).unwrap();
    std::fs::write(&file, &whole).unwrap();
    assert!(again.save(&r, 6.0).is_err());
    // Removed, it takes no line, and neither does a whole one put in its place until the series
    // is taken up from it.
    std::fs::remove_file(&file).unwrap();
    assert!(again.save(&r, 7.0).is_err());
    std::fs::write(&file, &now).unwrap();
    assert!(again.save(&r, 7.0).is_err());
    let mut last = SeriesRecord::open(&folder, again.in_use()).unwrap().record;
    last.save(&r, 8.0).unwrap();
    std::fs::remove_dir_all(&dir).ok();
}

#[test]
fn a_number_is_given_as_a_file_gives_it_back() {
    let awkward: Vec<f64> = (1..2000).map(|k| (k as f64).sqrt() * 1e-7 / 3.0).collect();
    let v = sds_control::series_record::settled(json!(awkward)).unwrap();
    let back: Value = serde_json::from_str(&v.to_string()).unwrap();
    assert_eq!(back, v);
}
