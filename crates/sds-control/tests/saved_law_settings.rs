//! A setup saved before the laws `broyden_congruence`, `independent` and `nearly_independent`
//! were written anew still opens: its settings are read under the names the laws declare now
//! (`mimo::saved_settings`), and the person is told.
//!
//! This file holds the earlier names. Whoever works on those laws from the description of their
//! mathematics does not open it.

mod support;

use hertzforge_channel_table::{ChannelRole, ChannelTable, Units};
use hertzforge_law_host::ParamKind;
use hertzforge_random_laws::{builtin_mimo_manifest, BuiltinMimo, LawCatalog};
use sds_control::laws;
use sds_control::mimo::setup::{self, SetupContext};
use sds_control::model_finder::config as finder;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use sds_control::table::{self, Item, Report};
use sds_control::{mimo_mixed, seat};
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;
use support::Client;

const BROYDEN: &str = "broyden_congruence";
const INDEPENDENT: &str = "independent";
const NEARLY: &str = "nearly_independent";

/// Every setting of the earlier Broyden law, as the screen saved them, none at its default.
fn old_broyden() -> Value {
    json!({
        "regularization": "tikhonov", "regularization_amount": 0.002,
        "max_drive_coherence": 0.9, "start_cap": true, "start_cap_db": -6.0,
        "convergence": 0.4, "max_step_db": 2.0, "ridge": 0.2,
        "resonance_sensitivity": 0.7, "resonance_halfwidth_oct": 0.4, "resonance_min_gain": 0.2,
        "ceiling_db": 9.0, "broyden_gain": 0.3, "coherence_power": 2.0, "model_anchor": 0.06,
        "min_du_db": 0.07, "split_level": false, "base_on_command": false, "realize_tol_db": 4.0,
        "phase_steering": false, "max_phase_step_deg": 20.0, "effective_averages": 30.0
    })
}

/// The same settings by the names the law declares now.
fn new_broyden() -> Value {
    json!({
        "regularization": "tikhonov", "regularization_amount": 0.002,
        "most_correlation": 0.9, "first_drive_cut_db": 6.0,
        "convergence": 0.4, "level_step_db": 2.0, "damping": 0.2,
        "peak_slowing": 0.7, "peak_reach_oct": 0.4, "peak_least": 0.2,
        "ceiling_db": 9.0, "learning_rate": 0.3, "coherence_weighting": 2.0, "model_share": 0.06,
        "least_change_db": 0.07, "level_apart": false, "corrected_drive": "played",
        "played_tolerance_db": 4.0, "turn_phases": false, "phase_step_deg": 20.0,
        "most_averages": 30.0
    })
}

fn old_independent() -> Value {
    json!({
        "regularization_constant": 0.02, "negative_floor": 0.01, "limit_up_percent": 90.0,
        "limit_down_percent": 50.0, "convergence": 0.8, "solve": "set_to_zero",
        "solve_weighting": "target"
    })
}

fn new_independent() -> Value {
    json!({
        "regularization_constant": 0.02, "negative_floor": 0.01, "limit_up_percent": 90.0,
        "limit_down_percent": 50.0, "convergence": 0.8, "constrained_levels": false,
        "relative_fit": true
    })
}

fn old_nearly() -> Value {
    json!({
        "regularization_constant": 0.02, "convergence": 0.4, "solve": "set_to_zero",
        "solve_weighting": "none", "level_set": false, "loop": "open", "exact_tolerance": 1e-8
    })
}

fn new_nearly() -> Value {
    json!({
        "regularization_constant": 0.02, "convergence": 0.4, "constrained_levels": false,
        "relative_fit": false, "match_level": false, "closed_loop": false, "met_tolerance": 1e-8
    })
}

fn table() -> ChannelTable {
    let mut t = table::Table::new().table;
    let row = |i: u32, role: ChannelRole| {
        let mut c = table::new_row(i);
        c.description = format!("Channel {i}");
        c.role = role;
        if role == ChannelRole::Drive {
            c.units = Units::VoltageV;
            c.sensitivity_mv_per_eu = 1000.0;
            c.range_max = 10.0;
        }
        c
    };
    t.channels = vec![
        row(1, ChannelRole::Control),
        row(2, ChannelRole::Control),
        row(3, ChannelRole::Drive),
        row(4, ChannelRole::Drive),
    ];
    t
}

fn catalog() -> LawCatalog {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let dir = std::env::temp_dir().join(format!(
        "sds-saved-law-settings-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    ));
    LawCatalog::open(dir).unwrap()
}

fn golden_params(name: &str) -> Value {
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden")
        .join(name);
    let v: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    v["params"].clone()
}

fn setup_with(law: &str, params: Value) -> Value {
    let mut s = golden_params("request_mimo_random_setup.json")["setup"].clone();
    s["law"] = json!({"id": law, "params": params});
    s
}

fn read(setup: &Value) -> (setup::MimoSetup, Report) {
    let cat = catalog();
    let lookup = |id: &str| cat.entry(id).map(|e| laws::law_info(&e));
    let table = table();
    let ctx = SetupContext {
        table: &table,
        selected_kind: "sim",
        law: &lookup,
    };
    setup::parse(setup, &ctx).unwrap()
}

/// The words said about the law's settings, and the errors.
fn said(r: &Report) -> (Vec<String>, Vec<Item>) {
    let of_law = r
        .warnings
        .iter()
        .filter(|i| i.to_json()["field"] == "setup.law.params")
        .map(|i| i.message.clone())
        .collect();
    (of_law, r.errors.clone())
}

/// Equal with numbers by value.
fn same(got: &Map<String, Value>, want: &Value) {
    let want = want.as_object().unwrap();
    let sorted = |m: &Map<String, Value>| {
        let mut k: Vec<String> = m.keys().cloned().collect();
        k.sort();
        k
    };
    assert_eq!(sorted(got), sorted(want));
    for (k, v) in want {
        match (v.as_f64(), got[k].as_f64()) {
            (Some(a), Some(b)) => assert!((a - b).abs() <= 1e-12 * a.abs(), "{k}: {b}, wanted {a}"),
            _ => assert_eq!(&got[k], v, "{k}"),
        }
    }
}

fn declared(law: &str) -> Vec<hertzforge_law_host::ParamSpec> {
    builtin_mimo_manifest(BuiltinMimo::from_id(law).unwrap())
        .law
        .params
}

fn cases() -> [(&'static str, Value, Value); 3] {
    [
        (BROYDEN, old_broyden(), new_broyden()),
        (INDEPENDENT, old_independent(), new_independent()),
        (NEARLY, old_nearly(), new_nearly()),
    ]
}

#[test]
fn an_earlier_setup_opens_with_every_setting_under_its_present_name() {
    for (law, old, new) in cases() {
        let given = setup_with(law, old.clone());
        let (s, r) = read(&given);
        let (words, errors) = said(&r);
        assert_eq!(errors, [], "{law}");
        same(&s.law.params, &new);
        // What the run's record keeps opens again, and says nothing more.
        same(s.raw["law"]["params"].as_object().unwrap(), &new);
        assert_eq!(said(&read(&s.raw).1), (vec![], vec![]), "{law}");
        // One message, which names each setting by the name it had.
        assert_eq!(words.len(), 1, "{law}: {words:?}");
        assert!(words[0].contains("not used any more"), "{}", words[0]);
        for key in old.as_object().unwrap().keys() {
            let renamed = !new.as_object().unwrap().contains_key(key);
            let quoted = format!("\"{key}\"");
            assert_eq!(words[0].contains(&quoted), renamed, "{law}: {key}");
            assert_eq!(
                declared(law).iter().any(|p| &p.key == key),
                !renamed,
                "{key}"
            );
        }
        // The test covers every setting the law had: each the law has now is in it, but the
        // update's, which are the same as they were.
        for p in declared(law) {
            let update = hertzforge_random_laws::FRF_UPDATE_PARAMS.contains(&p.key.as_str());
            assert!(update || new.get(&p.key).is_some(), "{law}: {}", p.key);
        }
    }
}

#[test]
fn each_earlier_setting_is_read_as_the_one_that_took_its_place() {
    let rows = [
        (
            BROYDEN,
            json!({"coherence_power": 4}),
            "coherence_weighting",
            json!(4),
        ),
        (
            NEARLY,
            json!({"exact_tolerance": 1e-10}),
            "met_tolerance",
            json!(1e-10),
        ),
        (
            NEARLY,
            json!({"exact_tolerance": 0}),
            "met_tolerance",
            json!(0),
        ),
        (
            BROYDEN,
            json!({"max_drive_coherence": 0.8}),
            "most_correlation",
            json!(0.8),
        ),
        (
            BROYDEN,
            json!({"start_cap": false, "start_cap_db": -9}),
            "first_drive_cut_db",
            json!(0.0),
        ),
        (
            BROYDEN,
            json!({"start_cap": true, "start_cap_db": -9}),
            "first_drive_cut_db",
            json!(9.0),
        ),
        (
            BROYDEN,
            json!({"start_cap": true}),
            "first_drive_cut_db",
            json!(9.0),
        ),
        (
            BROYDEN,
            json!({"max_step_db": 1.5}),
            "level_step_db",
            json!(1.5),
        ),
        (BROYDEN, json!({"ridge": 0.3}), "damping", json!(0.3)),
        (
            BROYDEN,
            json!({"resonance_sensitivity": 0}),
            "peak_slowing",
            json!(0),
        ),
        (
            BROYDEN,
            json!({"resonance_halfwidth_oct": 0.5}),
            "peak_reach_oct",
            json!(0.5),
        ),
        (
            BROYDEN,
            json!({"resonance_min_gain": 1}),
            "peak_least",
            json!(1),
        ),
        (
            BROYDEN,
            json!({"broyden_gain": 0}),
            "learning_rate",
            json!(0),
        ),
        (
            BROYDEN,
            json!({"model_anchor": 0.4}),
            "model_share",
            json!(0.4),
        ),
        (
            BROYDEN,
            json!({"min_du_db": 0.2}),
            "least_change_db",
            json!(0.2),
        ),
        (
            BROYDEN,
            json!({"split_level": true}),
            "level_apart",
            json!(true),
        ),
        (
            BROYDEN,
            json!({"split_level": false}),
            "level_apart",
            json!(false),
        ),
        (
            BROYDEN,
            json!({"base_on_command": true}),
            "corrected_drive",
            json!("commanded"),
        ),
        (
            BROYDEN,
            json!({"base_on_command": false}),
            "corrected_drive",
            json!("played"),
        ),
        (
            BROYDEN,
            json!({"realize_tol_db": 2}),
            "played_tolerance_db",
            json!(2),
        ),
        (
            BROYDEN,
            json!({"phase_steering": false}),
            "turn_phases",
            json!(false),
        ),
        (
            BROYDEN,
            json!({"max_phase_step_deg": 45}),
            "phase_step_deg",
            json!(45),
        ),
        (
            BROYDEN,
            json!({"effective_averages": 12}),
            "most_averages",
            json!(12),
        ),
        // 0 was no limit, and the most the law takes is as good as none.
        (
            BROYDEN,
            json!({"effective_averages": 0}),
            "most_averages",
            json!(100_000.0),
        ),
        (
            BROYDEN,
            json!({"effective_averages": 1e6}),
            "most_averages",
            json!(100_000.0),
        ),
        (
            INDEPENDENT,
            json!({"solve": "nonnegative"}),
            "constrained_levels",
            json!(true),
        ),
        (
            INDEPENDENT,
            json!({"solve": "set_to_zero"}),
            "constrained_levels",
            json!(false),
        ),
        (
            INDEPENDENT,
            json!({"solve_weighting": "target"}),
            "relative_fit",
            json!(true),
        ),
        (
            INDEPENDENT,
            json!({"solve_weighting": "none"}),
            "relative_fit",
            json!(false),
        ),
        (
            NEARLY,
            json!({"solve": "nonnegative"}),
            "constrained_levels",
            json!(true),
        ),
        (
            NEARLY,
            json!({"solve_weighting": "none"}),
            "relative_fit",
            json!(false),
        ),
        (
            NEARLY,
            json!({"level_set": true}),
            "match_level",
            json!(true),
        ),
        (
            NEARLY,
            json!({"level_set": false}),
            "match_level",
            json!(false),
        ),
        (
            NEARLY,
            json!({"loop": "closed"}),
            "closed_loop",
            json!(true),
        ),
        (NEARLY, json!({"loop": "open"}), "closed_loop", json!(false)),
    ];
    for (law, given, now, want) in rows {
        let (s, r) = read(&setup_with(law, given.clone()));
        let (words, errors) = said(&r);
        assert_eq!(errors, [], "{given}");
        same(&s.law.params, &json!({now: want}));
        assert_eq!(words.len(), 1, "{given}: {words:?}");
        let left_out = "at its present default, which may differ from the earlier one";
        assert!(words[0].contains(left_out), "{}", words[0]);
    }
}

/// A value the setting that took its place does not take is not used: the more careful of the
/// default and the nearest one is, and a second message says so.
#[test]
fn a_value_out_of_the_present_range_is_replaced_and_said() {
    let default = |law: &str, key: &str| {
        let found = declared(law).into_iter().find(|p| p.key == key).unwrap();
        match found.kind {
            ParamKind::Number(n) => n.default,
            _ => panic!("{key} is a number"),
        }
    };
    let rows = [
        // Given without the toggle that made it act.
        (
            json!({"start_cap_db": -12}),
            "start_cap_db",
            "first_drive_cut_db",
            default(BROYDEN, "first_drive_cut_db"),
        ),
        (
            json!({"exact_tolerance": 1e-3}),
            "exact_tolerance",
            "met_tolerance",
            default(NEARLY, "met_tolerance"),
        ),
        (
            json!({"start_cap": true, "start_cap_db": -30}),
            "start_cap_db",
            "first_drive_cut_db",
            20.0,
        ),
        (
            json!({"start_cap": true, "start_cap_db": 0}),
            "start_cap_db",
            "first_drive_cut_db",
            0.01,
        ),
        (
            json!({"max_step_db": 12}),
            "max_step_db",
            "level_step_db",
            default(BROYDEN, "level_step_db"),
        ),
        (
            json!({"resonance_halfwidth_oct": 2}),
            "resonance_halfwidth_oct",
            "peak_reach_oct",
            default(BROYDEN, "peak_reach_oct"),
        ),
        (
            json!({"resonance_min_gain": 0}),
            "resonance_min_gain",
            "peak_least",
            0.01,
        ),
        (
            json!({"split_level": true, "ceiling_db": 30}),
            "ceiling_db",
            "ceiling_db",
            default(BROYDEN, "ceiling_db"),
        ),
        (
            json!({"split_level": true, "ceiling_db": 0}),
            "ceiling_db",
            "ceiling_db",
            0.5,
        ),
        (
            json!({"realize_tol_db": 40}),
            "realize_tol_db",
            "played_tolerance_db",
            default(BROYDEN, "played_tolerance_db"),
        ),
        (
            json!({"realize_tol_db": 0}),
            "realize_tol_db",
            "played_tolerance_db",
            0.1,
        ),
        (
            json!({"effective_averages": 0.5}),
            "effective_averages",
            "most_averages",
            1.0,
        ),
    ];
    for (given, old, now, want) in rows {
        let law = if old == "exact_tolerance" {
            NEARLY
        } else {
            BROYDEN
        };
        let (s, r) = read(&setup_with(law, given.clone()));
        let (words, errors) = said(&r);
        assert_eq!(errors, [], "{given}");
        let got = s.law.params[now].as_f64().unwrap();
        assert!((got - want).abs() < 1e-12, "{given}: {got}");
        assert_eq!(words.len(), 2, "{given}: {words:?}");
        let label = declared(law)
            .into_iter()
            .find(|p| p.key == now)
            .unwrap()
            .label;
        for part in [
            format!("\"{old}\""),
            label,
            format!("set to {}", format!("{got:.5e}").parse::<f64>().unwrap()),
        ] {
            assert!(words[1].contains(&part), "{part}: {}", words[1]);
        }
    }
}

/// Every value read for an earlier one is judged as one typed now is.
#[test]
fn a_value_the_earlier_setting_did_not_take_is_refused_under_the_present_name() {
    for (law, given, now) in [
        (
            BROYDEN,
            json!({"coherence_power": -1}),
            "coherence_weighting",
        ),
        (NEARLY, json!({"exact_tolerance": 0.1}), "met_tolerance"),
        (BROYDEN, json!({"max_step_db": "3"}), "level_step_db"),
        (BROYDEN, json!({"split_level": 1}), "level_apart"),
        (
            BROYDEN,
            json!({"base_on_command": "yes"}),
            "corrected_drive",
        ),
        (BROYDEN, json!({"start_cap": "on"}), "first_drive_cut_db"),
        (
            BROYDEN,
            json!({"start_cap": true, "start_cap_db": "low"}),
            "first_drive_cut_db",
        ),
        (INDEPENDENT, json!({"solve": "other"}), "constrained_levels"),
        (NEARLY, json!({"loop": true}), "closed_loop"),
        (
            BROYDEN,
            json!({"base_on_command": "played"}),
            "corrected_drive",
        ),
        (BROYDEN, json!({"start_cap": 3}), "first_drive_cut_db"),
        (
            BROYDEN,
            json!({"start_cap": true, "start_cap_db": 3}),
            "first_drive_cut_db",
        ),
        (
            BROYDEN,
            json!({"start_cap": true, "start_cap_db": -50}),
            "first_drive_cut_db",
        ),
        (BROYDEN, json!({"max_step_db": 25}), "level_step_db"),
        (BROYDEN, json!({"ridge": 0}), "damping"),
        (BROYDEN, json!({"broyden_gain": 2}), "learning_rate"),
        (BROYDEN, json!({"effective_averages": -1}), "most_averages"),
        (BROYDEN, json!({"effective_averages": 1e7}), "most_averages"),
    ] {
        let (_, errors) = said(&read(&setup_with(law, given.clone())).1);
        assert_eq!(errors.len(), 1, "{given}: {errors:?}");
        assert_eq!(errors[0].reason, "law_param_invalid", "{given}");
        let at = errors[0].to_json()["field"].as_str().unwrap().to_owned();
        assert_eq!(at, format!("setup.law.params.{now}"));
    }
}

#[test]
fn a_name_that_is_neither_earlier_nor_present_is_refused() {
    let unknown = |law: &str, given: Value, key: &str| {
        let (_, errors) = said(&read(&setup_with(law, given)).1);
        let at: Vec<_> = errors.iter().map(|e| (e.reason, e.to_json())).collect();
        assert_eq!(at.len(), 1, "{law} {key}: {at:?}");
        assert_eq!(at[0].0, "law_param_unknown");
        assert_eq!(at[0].1["field"], format!("setup.law.params.{key}"));
    };
    for (law, old, _) in cases() {
        unknown(law, json!({"not_a_setting": 1}), "not_a_setting");
        let mut beside = old;
        beside["not_a_setting"] = json!(1);
        unknown(law, beside, "not_a_setting");
    }
    // An earlier name beside the one that took its place, and one of another law.
    unknown(BROYDEN, json!({"ridge": 0.2, "damping": 0.1}), "ridge");
    unknown(
        BROYDEN,
        json!({"start_cap": true, "first_drive_cut_db": 3}),
        "start_cap",
    );
    unknown(BROYDEN, json!({"solve": "nonnegative"}), "solve");
    unknown(INDEPENDENT, json!({"loop": "open"}), "loop");
    unknown("pinv_closed", json!({"ridge": 0.2}), "ridge");
}

/// A setup that gives no earlier name is read as it is, by every law: at the defaults, and with
/// the names that did not change.
#[test]
fn present_names_are_read_as_they_are() {
    for law in BuiltinMimo::ALL {
        let mut params = Map::new();
        for p in builtin_mimo_manifest(law).law.params {
            let v = match p.kind {
                ParamKind::Number(n) => json!(n.default),
                ParamKind::Integer(n) => json!(n.default),
                ParamKind::Toggle(on) => json!(on),
                ParamKind::Choice(c) => json!(c.default),
                _ => continue,
            };
            params.insert(p.key, v);
        }
        let given = setup_with(law.id(), Value::Object(params));
        let (s, r) = read(&given);
        assert_eq!(s.raw, given, "{}", law.id());
        assert_eq!(said(&r).0, Vec::<String>::new(), "{}", law.id());
    }
    let (s, r) = read(&setup_with(BROYDEN, json!({"ceiling_db": 30})));
    assert_eq!(s.law.params["ceiling_db"], 30);
    assert_eq!(said(&r).1[0].reason, "law_param_invalid");
}

fn mixed(law: Value) -> (mimo_mixed::config::WireMimoMixed, Report) {
    let mut config = golden_params("request_mimo_mixed_configure.json")["config"].clone();
    config["law"]["floor"] = law;
    let w = mimo_mixed::config::parse(&config).unwrap();
    let mut t = table::Table::new().table;
    t.channels = (1..=8)
        .map(|i| {
            let mut c = table::new_row(i);
            c.role = if i <= 4 {
                ChannelRole::Control
            } else {
                c.units = Units::VoltageV;
                ChannelRole::Drive
            };
            c
        })
        .collect();
    let (r, _) = mimo_mixed::config::check(&w, &t, &catalog());
    (w, r)
}

#[test]
fn the_floor_law_of_a_mimo_mixed_test_is_read_the_same_way() {
    for (law, old, new) in cases() {
        let (w, r) = mixed(json!({"id": law, "params": old}));
        assert_eq!(r.errors, [], "{law}");
        let told: Vec<_> = r
            .warnings
            .iter()
            .filter(|i| i.reason == "param_unknown")
            .map(Item::to_json)
            .collect();
        assert_eq!(told.len(), 1, "{law}: {told:?}");
        assert_eq!(told[0]["field"], "law.floor.params");
        for kept in [&w.raw, &Value::Object(w.core.clone())] {
            same(kept["law"]["floor"]["params"].as_object().unwrap(), &new);
        }
    }
    let (_, r) = mixed(json!({"id": BROYDEN, "params": {"not_a_setting": 1}}));
    assert_eq!(r.errors[0].reason, "param_unknown");
    let (_, r) = mixed(json!({"id": BROYDEN, "params": new_broyden()}));
    assert_eq!(
        (
            r.errors.len(),
            r.warnings
                .iter()
                .filter(|i| i.reason == "param_unknown")
                .count()
        ),
        (0, 0)
    );
}

#[test]
fn a_model_finder_run_reads_its_law_the_same_way() {
    let freqs: Vec<f64> = (16..=44).map(|k| f64::from(k) * 4.0).collect();
    let n = freqs.len();
    let test = |name: &str| {
        json!({"name": name, "reference": {"kind": "inline", "freqs_hz": freqs, "n": 1,
               "re": vec![0.001; n], "im": vec![0.0; n]}})
    };
    let config = |law: &str, params: Value| {
        json!({
            "title": "Bracket",
            "channels": {"controls": [{"channel": 1}], "drives": [{"channel": 3, "ceiling_vrms": 5}],
                         "limits": []},
            "estimation": {"fs_hz": 4096, "n_pts": 1024},
            "series": [test("One"), test("Two")],
            "law": {"id": law, "params": params},
            "levels": {"ladder_db": [-12, -6, 0]},
            "identity": {"design": {"name": "Bracket", "part_number": "B-1"}},
        })
    };
    let cat = catalog();
    let lookup = |id: &str| cat.entry(id).map(|e| laws::law_info(&e));
    for (law, old, new) in cases() {
        let (w, r) = finder::parse(&config(law, old), &table(), "sim", &lookup).unwrap();
        assert_eq!(r.errors, [], "{law}");
        let (id, params) = w.law.unwrap();
        assert_eq!(id, law);
        same(&params, &new);
        same(w.raw["law"]["params"].as_object().unwrap(), &new);
        // Said once, however many tests the series has.
        let told: Vec<_> = r
            .warnings
            .iter()
            .filter(|i| i.reason == "law_param_unknown")
            .map(Item::to_json)
            .collect();
        assert_eq!(told.len(), 1, "{law}: {told:?}");
        assert_eq!(told[0]["field"], "config.law.params");
        let (_, r) = finder::parse(&config(law, new), &table(), "sim", &lookup).unwrap();
        assert!(r.warnings.iter().all(|i| i.reason != "law_param_unknown"));
    }
}

/// The warning is in the setup's answer, and an agent's run is held by it for a person.
#[tokio::test]
async fn the_service_warns_of_an_earlier_setup_and_an_agent_is_held_by_it() {
    let opts = support::options(
        FixedScanner(Ok(vec![])),
        20.0,
        Duration::from_secs(8),
        Duration::from_millis(500),
    );
    let mut c = Client::connect(support::serve(Service::with_options(opts)).await).await;
    for (law, old, new) in cases() {
        for (params, times) in [(old, 1), (new, 0)] {
            let got = c
                .ok(
                    "mimo_random.setup",
                    json!({"setup": setup_with(law, params), "dry_run": true}),
                )
                .await;
            let told: Vec<_> = got["validation"]["warnings"]
                .as_array()
                .unwrap()
                .iter()
                .filter(|w| w["reason"] == "law_param_unknown")
                .collect();
            assert_eq!(told.len(), times, "{law}: {told:?}");
            let alone = json!({"validation": {"warnings": told}});
            assert_eq!(seat::has_warnings(&alone, &Value::Null), times > 0);
        }
    }
}
