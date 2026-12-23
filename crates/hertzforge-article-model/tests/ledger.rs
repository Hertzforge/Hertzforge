//! The check ledger: read, refused, and only ever added to.

mod common;

use common::{golden_dir, Scratch};
use hertzforge_article_model::ledger::{ActionKind, Entry, SetupState, Verdict};
use hertzforge_article_model::{Ledger, ModelError};
use serde_json::{json, Value};

fn text() -> String {
    std::fs::read_to_string(golden_dir().join("model_ledger.json")).unwrap()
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
    let after = Ledger::append(&path, &next()).unwrap();
    assert_eq!(after.entries.len(), 4);
    assert_eq!(after.last().unwrap().seq, 4);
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
    let model = Ledger::parse(&text()).unwrap().model;
    let empty = Ledger::new(&model).unwrap();
    assert!(empty.last().is_none());
    empty.create(&path).unwrap();
    assert!(matches!(empty.create(&path), Err(ModelError::Exists(_))));
    Ledger::append(&path, &next()).unwrap();
    let two = Ledger::append(&path, &next()).unwrap();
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
        Ledger::append_text(&text(), &e).map(|_| ())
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
    // A comparison is for a setup that is not the same.
    add(&|e| e.verdict = Verdict::ComparedOnly).unwrap_err();
    add(&|e| {
        e.verdict = Verdict::ComparedOnly;
        e.setup = SetupState::Remounted;
    })
    .unwrap();
    // One that was not judged needs no reading.
    add(&|e| {
        e.verdict = Verdict::NotJudgedBurst;
        e.reading = None;
        e.action.kind = ActionKind::BurstRepeated;
    })
    .unwrap();
}

#[test]
fn a_ledger_of_a_later_minor_version_is_read_and_not_written() {
    let mut v: Value = serde_json::from_str(&text()).unwrap();
    v["format_minor"] = json!(1);
    v["entries"][0]["later"] = json!(true);
    assert_eq!(Ledger::parse(&v.to_string()).unwrap().entries.len(), 3);
    let e = Ledger::append_text(&v.to_string(), &next()).unwrap_err();
    assert!(matches!(e, ModelError::Version(_)), "{e}");
}
