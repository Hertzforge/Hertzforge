//! The check ledger: read, refused, and only ever added to.

mod common;

use common::{golden, golden_dir, Scratch};
use hertzforge_article_model::check::DecidedBy;
use hertzforge_article_model::header::{ResonanceAppeared, ResonanceGone, WorstGauge};
use hertzforge_article_model::ledger::{ActionKind, CheckKind, Entry, SetupState, Verdict};
use hertzforge_article_model::{refresh, Ledger, ModelError};
use serde_json::{json, Value};

fn text() -> String {
    std::fs::read_to_string(golden_dir().join("model_ledger.json")).unwrap()
}

/// The model the golden ledger is of.
fn model() -> String {
    golden().content_hash().into()
}

fn next() -> Entry {
    let mut e = Ledger::parse(&text()).unwrap().entries[0].clone();
    e.time.unix += 1e6;
    e
}

#[test]
fn an_append_leaves_every_byte_of_the_earlier_entries() {
    let scratch = Scratch::new("append");
    let path = scratch.at("ledger.json");
    let stored = text();
    std::fs::write(&path, &stored).unwrap();
    let after = Ledger::append(&path, &model(), &next()).unwrap();
    assert_eq!(after.entries.len(), 5);
    assert_eq!(after.last().unwrap().seq, 5);
    let new = std::fs::read_to_string(&path).unwrap();
    let kept = stored.trim_end().strip_suffix('}').unwrap().trim_end();
    let kept = kept.strip_suffix(']').unwrap().trim_end();
    assert!(new.starts_with(kept));
    assert_eq!(Ledger::read(&path).unwrap(), after);
}

#[test]
fn a_new_ledger_takes_its_first_entries() {
    let scratch = Scratch::new("new-ledger");
    let path = scratch.at("ledger.json");
    let empty = Ledger::new(&model()).unwrap();
    assert!(empty.last().is_none());
    empty.create(&path).unwrap();
    assert!(matches!(empty.create(&path), Err(ModelError::Exists(_))));
    Ledger::append(&path, &model(), &next()).unwrap();
    let two = Ledger::append(&path, &model(), &next()).unwrap();
    assert_eq!(
        two.entries.iter().map(|e| e.seq).collect::<Vec<_>>(),
        [1, 2]
    );
    assert!(Ledger::new("15342742").is_err());
}

#[test]
fn a_ledger_that_changes_the_stored_one_is_refused() {
    let stored = text();
    let change = |edit: &dyn Fn(&mut Value)| {
        let mut v: Value = serde_json::from_str(&stored).unwrap();
        edit(&mut v);
        Ledger::check_extends(&stored, &v.to_string()).map_err(|e| e.to_string())
    };
    change(&|_| {}).unwrap();
    for (what, edit) in [
        (
            "never removed",
            &(|v: &mut Value| {
                v["entries"].as_array_mut().unwrap().pop();
            }) as &dyn Fn(&mut Value),
        ),
        ("entry 2 is not", &|v| {
            v["entries"][1]["run"]["test"] = json!("other")
        }),
        ("another model", &|v| {
            v["model"] = json!(format!("sha256:{}", "1".repeat(64)))
        }),
    ] {
        let e = change(edit).unwrap_err();
        assert!(e.contains(what), "{what}: {e}");
    }
}

#[test]
fn what_a_ledger_may_not_hold_is_refused() {
    type Change = fn(&mut Value);
    let cases: &[(Change, &str)] = &[
        (|d| d["surprise"] = json!(1), "surprise"),
        (
            |d| d["format"] = json!("hertzforge-model-ledger/2"),
            "major version 2",
        ),
        (|d| d["model"] = json!("15342742"), "model"),
        (|d| d["entries"][1]["seq"] = json!(3), "seq"),
        (
            |d| d["entries"][0]["kind"] = json!("during_test"),
            "during_test",
        ),
        (|d| d["entries"][0]["verdict"] = json!("pass"), "pass"),
        (|d| d["entries"][0]["run"]["folder"] = json!("x"), "folder"),
        (|d| d["entries"][0]["setup"] = json!("other_unit"), "setup"),
        (
            |d| d["entries"][3]["setup"] = json!("same"),
            "compared_only",
        ),
        (
            |d| d["entries"][0]["checked"]["setup_sha256"] = json!("x"),
            "setup_sha256",
        ),
        (|d| d["entries"][0]["seq"] = json!(1.0), "entries[0].seq"),
        (
            |d| d["entries"][0]["reading"]["method"] = json!("example"),
            "method",
        ),
        (
            |d| d["entries"][0]["drive_rms_v"] = json!([]),
            "drive_rms_v",
        ),
        (
            |d| d["entries"][0]["action"] = json!({"kind": "accepted_by_person"}),
            "person",
        ),
        (
            |d| d["entries"][2]["sorting"][0]["modes"] = json!([1, 1]),
            "modes",
        ),
        (
            |d| d["entries"][2]["extent"]["kind"] = json!("one_gauge"),
            "gauge",
        ),
        (
            |d| d["entries"][2]["worst_band_noise"] = json!(-1),
            "worst_band_noise",
        ),
        (
            |d| {
                d["entries"][0].as_object_mut().unwrap().remove("reading");
            },
            "reading",
        ),
    ];
    for (change, what) in cases {
        let mut v: Value = serde_json::from_str(&text()).unwrap();
        change(&mut v);
        let e = Ledger::parse(&v.to_string()).expect_err(what).to_string();
        assert!(e.contains(what), "{what}: {e}");
    }
}

#[test]
fn a_verdict_the_gates_do_not_give_is_not_added() {
    let add = |edit: &dyn Fn(&mut Entry)| {
        let mut e = next();
        edit(&mut e);
        Ledger::append_text(&text(), &model(), &e).map(|_| ())
    };
    let worst = |e: &mut Entry, x: f64| {
        e.reading.as_mut().unwrap().worst_third_octave.value = x;
    };
    add(&|_| {}).unwrap();
    add(&|e| worst(e, 0.063)).unwrap_err();
    add(&|e| {
        worst(e, 0.063);
        e.verdict = Verdict::Drifted;
    })
    .unwrap();
    add(&|e| {
        worst(e, 0.2);
        e.verdict = Verdict::Drifted;
    })
    .unwrap_err();
    // One gauge counts as the whole does, and one that was not judged is never current.
    let gauge = |e: &mut Entry, value: f64| {
        e.reading.as_mut().unwrap().worst_gauge = Some(WorstGauge {
            channel: 3,
            center_hz: 100.0,
            value,
        });
    };
    let not_judged = |e: &mut Entry| {
        e.reading.as_mut().unwrap().gauges_not_judged = Some(vec![2]);
    };
    let given = |value: Option<f64>, all: bool, verdict: Verdict| {
        add(&|e| {
            value.into_iter().for_each(|x| gauge(e, x));
            if !all {
                not_judged(e);
            }
            e.verdict = verdict;
        })
    };
    for (value, all, verdict) in [
        (Some(0.02), true, Verdict::Current),
        (Some(0.063), true, Verdict::Drifted),
        (Some(0.2), true, Verdict::Changed),
        (None, false, Verdict::Drifted),
        (Some(0.2), false, Verdict::Changed),
    ] {
        given(value, all, verdict).unwrap();
        for other in [Verdict::Current, Verdict::Drifted, Verdict::Changed] {
            if other != verdict {
                given(value, all, other).unwrap_err();
            }
        }
    }
    // A comparison is for a setup that is not the same.
    add(&|e| e.verdict = Verdict::ComparedOnly).unwrap_err();
    add(&|e| {
        e.verdict = Verdict::ComparedOnly;
        e.setup = SetupState::Remounted;
    })
    .unwrap();
    // A resonance that appeared is a change at any value.
    let appeared = |e: &mut Entry| {
        let new = ResonanceAppeared {
            f_hz: 150.0,
            damping_ratio: None,
        };
        e.reading.as_mut().unwrap().resonances_appeared.push(new);
    };
    add(&appeared).unwrap_err();
    add(&|e| {
        appeared(e);
        e.verdict = Verdict::Changed;
    })
    .unwrap();
    add(&|e| e.verdict = Verdict::Changed).unwrap_err();
    // A run's checks of its own model need no serial; a later check does.
    add(&|e| e.checked.unit_serial = None).unwrap();
    add(&|e| {
        e.checked.unit_serial = None;
        e.kind = CheckKind::BeforeTest;
    })
    .unwrap_err();
    // One that was not judged needs no reading.
    add(&|e| {
        e.verdict = Verdict::NotJudgedBurst;
        e.reading = None;
        e.action.kind = ActionKind::BurstRepeated;
    })
    .unwrap();
}

#[test]
fn a_check_of_another_model_is_not_added() {
    let scratch = Scratch::new("another-model");
    let path = scratch.at("ledger.json");
    std::fs::write(&path, text()).unwrap();
    let other = format!("sha256:{}", "1".repeat(64));
    let e = Ledger::append(&path, &other, &next()).unwrap_err();
    assert!(matches!(e, ModelError::Rule(_)), "{e}");
    assert!(e.to_string().contains(&other), "{e}");
    assert_eq!(std::fs::read_to_string(&path).unwrap(), text());
    // What was checked is kept as the caller gives it, whatever the model says.
    let mut e = next();
    e.setup = SetupState::Remounted;
    e.verdict = Verdict::ComparedOnly;
    e.checked.unit_serial = Some("another".into());
    e.checked.setup_sha256 = other;
    let after = Ledger::append(&path, &model(), &e).unwrap();
    assert_eq!(after.last().unwrap().checked, e.checked);
}

/// The first reading that names bands it could not judge makes the ledger one of minor version 1,
/// which is what older software goes by.
#[test]
fn bands_that_could_not_be_judged_raise_the_ledgers_minor_version() {
    let mut e = next();
    e.reading.as_mut().unwrap().bands_not_judged =
        Some(vec![hertzforge_article_model::check::BandNotJudged {
            center_hz: 40.0,
            value: 0.12,
            noise: 0.11,
            whole: true,
            gauges: None,
            modes: None,
        }]);
    let plain = Ledger::append_text(&text(), &model(), &next()).unwrap();
    assert_eq!(Ledger::parse(&plain).unwrap().format_minor, 0);
    let raised = Ledger::append_text(&text(), &model(), &e).unwrap();
    let after = Ledger::parse(&raised).unwrap();
    assert_eq!(after.format_minor, 1);
    assert_eq!(after.last().unwrap().reading, e.reading);
    let again = Ledger::append_text(&raised, &model(), &next()).unwrap();
    assert_eq!(Ledger::parse(&again).unwrap().format_minor, 1);
    let old = raised.replacen("\"format_minor\": 1", "\"format_minor\": 0", 1);
    assert_ne!(old, raised);
    let refused = Ledger::parse(&old).unwrap_err().to_string();
    assert!(refused.contains("bands_not_judged"), "{refused}");
}

#[test]
fn a_ledger_of_a_later_minor_version_is_read_and_not_written() {
    let mut v: Value = serde_json::from_str(&text()).unwrap();
    v["format_minor"] = json!(2);
    v["entries"][0]["later"] = json!(true);
    assert_eq!(Ledger::parse(&v.to_string()).unwrap().entries.len(), 4);
    let e = Ledger::append_text(&v.to_string(), &model(), &next()).unwrap_err();
    assert!(matches!(e, ModelError::Version(_)), "{e}");
    // What was there is held to its form all the same.
    v["entries"][0]["checked"]["unit_serial"] = json!(null);
    let e = Ledger::parse(&v.to_string()).unwrap_err().to_string();
    assert!(e.contains("null where it should be left out"), "{e}");
}

/// A hold stays open for its unit until a person accepts it or the model is used after it, and
/// no reading in between closes it.
#[test]
fn a_hold_is_open_until_a_person_answers_it_on_any_unit() {
    use ActionKind::*;
    let entry = |serial: Option<&str>, kind: ActionKind, over: bool| {
        let mut e = next();
        e.checked.unit_serial = serial.map(Into::into);
        e.setup = SetupState::Remounted;
        e.verdict = Verdict::ComparedOnly;
        e.reading.as_mut().unwrap().worst_third_octave.value = if over { 0.5 } else { 0.01 };
        e.action.kind = kind;
        e
    };
    let open = |entries: &[(Option<&str>, ActionKind, bool)]| {
        let mut l = Ledger::new(&model()).unwrap();
        for (k, (s, kind, over)) in entries.iter().enumerate() {
            let mut e = entry(*s, *kind, *over);
            e.seq = k as u64 + 1;
            l.entries.push(e);
        }
        l.open_hold().map(|e| e.seq)
    };
    let held = (Some("A"), StoppedForPerson, true);
    assert_eq!(open(&[]), None);
    assert_eq!(open(&[held]), Some(1));
    for unit in [Some("A"), Some("B"), None] {
        // A reading that held for the earlier one, or a run that took the model, closes nothing.
        for kind in [
            Recorded,
            BurstRepeated,
            StoppedForPerson,
            ModelUsed,
            LadderRun,
            BurstRefresh,
        ] {
            assert_eq!(open(&[held, (unit, kind, false)]), Some(1), "{kind:?}");
        }
        let answer = (unit, AcceptedByPerson, true);
        assert_eq!(open(&[held, answer]), None);
        assert_eq!(
            open(&[held, answer, (unit, StoppedForPerson, true)]),
            Some(3)
        );
    }
    // One with nothing to look at is a burst that could not be judged.
    assert_eq!(open(&[(Some("A"), StoppedForPerson, false)]), None);
}

/// A check that said changed and stopped its run is a hold, whatever its numbers and gates.
#[test]
fn a_changed_verdict_that_held_is_a_hold_by_its_word() {
    let mut e = next();
    e.verdict = Verdict::Changed;
    e.action.kind = ActionKind::StoppedForPerson;
    e.reading = None;
    e.sorting.clear();
    let mut l = Ledger::new(&model()).unwrap();
    l.entries.push(e);
    assert!(l.open_hold().is_some());
}

#[test]
fn a_change_during_a_run_is_a_hold_though_the_model_shows_none() {
    let mut e = next();
    e.verdict = Verdict::ComparedOnly;
    e.setup = SetupState::Remounted;
    e.reading.as_mut().unwrap().worst_third_octave.value = 0.01;
    e.action.kind = ActionKind::StoppedForPerson;
    let open = |kind: CheckKind, verdict: Verdict| {
        let mut e = e.clone();
        (e.kind, e.verdict) = (kind, verdict);
        let mut l = Ledger::new(&model()).unwrap();
        l.entries.push(e);
        l.open_hold().is_some()
    };
    assert!(open(CheckKind::AfterTest, Verdict::ComparedOnly));
    assert!(!open(CheckKind::BeforeTest, Verdict::ComparedOnly));
    assert!(!open(CheckKind::AfterTest, Verdict::NotJudgedBurst));
    // Nor when it was the model's refresh that it changed from.
    e.action.child_model = Some(model());
    let mut l = Ledger::new(&model()).unwrap();
    l.entries.push(e);
    assert!(l.open_hold().is_some());
}

#[test]
fn the_models_last_verdict_is_of_its_own_setup() {
    let ledger = Ledger::parse(&text()).unwrap();
    assert_eq!(ledger.last().unwrap().setup, SetupState::OtherUnit);
    let own = ledger.last_own().unwrap();
    assert_eq!((own.seq, own.verdict), (3, Verdict::Drifted));
    assert!(Ledger::new(&ledger.model).unwrap().last_own().is_none());
    // The setup is named the same way from the header's text and from its types.
    let m = golden();
    let named = &own.checked.setup_sha256;
    assert_eq!(&m.setup_sha256().unwrap(), named);
    let mut setup = m.header().identity.setup.clone();
    assert_eq!(&setup.sha256().unwrap(), named);
    setup.declared = None;
    assert_eq!(&setup.sha256().unwrap(), named);
    setup.channels[0].sensor = None;
    assert_ne!(&setup.sha256().unwrap(), named);
}

#[test]
fn a_models_refreshes_are_found_from_its_ledger_newest_first() {
    let mut l = Ledger::new(&model()).unwrap();
    for (run, kind) in [
        ("a", ActionKind::BurstRefresh),
        ("b", ActionKind::StoppedForPerson),
        ("c", ActionKind::BurstRefresh),
    ] {
        let mut e = next();
        e.seq = l.entries.len() as u64 + 1;
        e.run.run_uid = run.into();
        (e.action.kind, e.action.child_model) = (kind, Some(model()));
        l.entries.push(e);
    }
    let found = refresh::all(&l, std::path::Path::new("/models/bracket"));
    let named = |n: &refresh::Named| (n.seq, n.folder.clone());
    assert_eq!(
        found.iter().map(named).collect::<Vec<_>>(),
        [
            (3, "/models/bracket-after-c".into()),
            (1, "/models/bracket-after-a".into())
        ]
    );
    assert!(found[0].read().is_err(), "it is not there");
}

#[test]
fn a_models_folder_remembers_that_it_was_checked() {
    use hertzforge_article_model::ledger::{mark, marked, Marked, CHECKED_FILE};
    let dir = std::env::temp_dir().join(format!("checked-mark-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let hash = golden().content_hash().to_owned();
    assert_eq!(marked(&dir, &hash), Marked::Never);
    mark(&dir, &hash, 4).unwrap();
    assert_eq!(marked(&dir, &hash), Marked::Entries(4));
    // One that is another model's, damaged, or of another format says that the model was used
    // and not how often, which is never less than no mark says.
    let unknown = |model: &str, word: &str| match marked(&dir, model) {
        Marked::Unknown(why) => assert!(why.contains(word), "{why}"),
        m => panic!("{m:?}"),
    };
    unknown("sha256:other", "another model's");
    let good = std::fs::read_to_string(dir.join(CHECKED_FILE)).unwrap();
    std::fs::write(
        dir.join(CHECKED_FILE),
        good.replace("checked/1", "checked/9"),
    )
    .unwrap();
    unknown(&hash, "checked/9");
    std::fs::write(dir.join(CHECKED_FILE), "{").unwrap();
    unknown(&hash, "cannot be read");
    std::fs::remove_dir_all(&dir).unwrap();
}

/// The number said beside a verdict is the larger of the worst band and the worst gauge, and
/// what else decided is said with it.
#[test]
fn the_number_beside_a_verdict_is_the_one_it_was_decided_on() {
    let decided = |whole: f64, gauge: Option<f64>, edit: &dyn Fn(&mut Entry)| {
        let mut e = next();
        let r = e.reading.as_mut().unwrap();
        (r.worst_third_octave.center_hz, r.worst_third_octave.value) = (400.0, whole);
        r.worst_gauge = gauge.map(|value| WorstGauge {
            channel: 3,
            center_hz: 100.0,
            value,
        });
        (r.gauges_not_judged, r.resonances_gone) = (None, Vec::new());
        edit(&mut e);
        let d = e.judgment().decided().unwrap();
        (d.by, d.value, d.center_hz, d.channel)
    };
    let none = |_: &mut Entry| {};
    use DecidedBy::{GaugeNotJudged, Resonance, Value};
    // The band is under the gate that the gauge is over.
    let one = decided(0.0592, Some(0.104), &none);
    assert_eq!(one, (Value, 0.104, 100.0, Some(3)));
    let whole = decided(0.12, Some(0.03), &none);
    assert_eq!(whole, (Value, 0.12, 400.0, None));
    let alone = decided(0.02, None, &none);
    assert_eq!(alone, (Value, 0.02, 400.0, None));
    let unjudged = |e: &mut Entry| e.reading.as_mut().unwrap().gauges_not_judged = Some(vec![2]);
    assert_eq!(decided(0.02, Some(0.03), &unjudged).0, GaugeNotJudged);
    assert_eq!(decided(0.07, Some(0.03), &unjudged).0, Value);
    let gone = |e: &mut Entry| {
        e.reading.as_mut().unwrap().resonances_gone = vec![ResonanceGone {
            mode: None,
            f_hz: 250.0,
        }]
    };
    assert_eq!(decided(0.02, Some(0.03), &gone).0, Resonance);
    assert_eq!(decided(0.2, Some(0.03), &gone).0, Value);

    let mut unread = next();
    unread.reading = None;
    assert_eq!(unread.judgment().decided(), None);
}
