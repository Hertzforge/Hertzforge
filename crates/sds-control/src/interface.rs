//! The control service's part of the protocol description file,
//! `schema/interface.json`: every method the service serves, with its seat class,
//! the level an agent needs, whether only a person may send it, whether it changes
//! anything, the schema definitions of its params and result where
//! `schema/protocol.schema.json` has them, and the reasons the seat refuses it to
//! an agent client.
//!
//! The file is generated, never edited by hand:
//! `cargo run -p sds-control --example interface` writes the control part from
//! [`crate::seat::TABLE`] and keeps the `analysis` part, which
//! `schema/make_interface.py` writes from the analysis service's operations. A test
//! fails when the committed file differs from what this module generates.

use crate::protocol::{INTERFACE, PROTOCOL};
use crate::seat::{self, Class, Level, Method, Standing, HOLD_CHANGES, TABLE};
use serde_json::{json, Map, Value};
use std::collections::BTreeSet;
use std::path::PathBuf;

/// The file's path in the repository.
pub fn path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/interface.json")
}

/// The protocol schema's path in the repository.
pub fn schema_path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/protocol.schema.json")
}

/// The command that writes the control part of the file.
pub const REGENERATE: &str = "cargo run -p sds-control --example interface";

/// Where a method's params and result are named in the schema: its dotted name
/// in camel case, with `Params` or `Result`. MIMO Random's definitions are named
/// `mimo...`, not `mimoRandom...`.
fn def_stem(method: &str) -> String {
    let mut out = String::new();
    for (i, word) in method
        .replacen("mimo_random.", "mimo.", 1)
        .split(['.', '_'])
        .enumerate()
    {
        let mut chars = word.chars();
        if let Some(first) = chars.next() {
            if i == 0 {
                out.push(first);
            } else {
                out.extend(first.to_uppercase());
            }
            out.extend(chars);
        }
    }
    out
}

/// `{"$ref": "protocol.schema.json#/$defs/<name>"}` when the schema defines `name`.
fn schema_ref(defs: &Map<String, Value>, name: &str) -> Option<Value> {
    defs.contains_key(name)
        .then(|| json!({"$ref": format!("protocol.schema.json#/$defs/{name}")}))
}

/// Whether a call changes anything: everything but reads and plan checks. A
/// method with a dry run changes nothing when called with `"dry_run": true`.
fn mutates(class: Class) -> bool {
    !matches!(class, Class::Read | Class::Plan)
}

/// The reasons the seat refuses `entry` to an agent client, found by asking
/// [`seat::decide`] at every standing (no seat, each level, a stop condition met)
/// with the params that change its class or the test at a hold.
pub fn agent_refusals(entry: &Method) -> Vec<&'static str> {
    let mut found = BTreeSet::new();
    if entry.person_only {
        found.insert("person_only");
    }
    let mut probes = vec![Map::new()];
    if entry.dry_run_plan {
        let mut p = Map::new();
        p.insert("dry_run".into(), Value::Bool(true));
        probes.push(p);
    }
    for (_, param) in HOLD_CHANGES.iter().filter(|(m, _)| *m == entry.name) {
        let mut p = Map::new();
        p.insert((*param).into(), Value::Bool(true));
        probes.push(p);
    }
    let levels = std::iter::once(None).chain(Level::ALL.into_iter().map(Some));
    for level in levels {
        for suspended in [None, Some("probe")] {
            let standing = Standing { level, suspended };
            for params in &probes {
                let class = seat::call_class(entry, params);
                if let Err(e) = seat::decide(entry.name, class, params, standing) {
                    if let Some(reason) = e.reason {
                        found.insert(reason);
                    }
                }
            }
        }
    }
    found.into_iter().collect()
}

/// One method's row.
fn method_json(entry: &Method, defs: &Map<String, Value>) -> Value {
    let stem = def_stem(entry.name);
    let mut row = Map::new();
    row.insert("name".into(), json!(entry.name));
    row.insert("class".into(), json!(entry.class.name()));
    row.insert(
        "min_level".into(),
        json!(entry.min_level.map(Level::number)),
    );
    row.insert("person_only".into(), json!(entry.person_only));
    row.insert("mutates".into(), json!(mutates(entry.class)));
    if entry.dry_run_plan {
        row.insert("dry_run_class".into(), json!(Class::Plan.name()));
    }
    if let Some(r) = schema_ref(defs, &format!("{stem}Params")) {
        row.insert("params".into(), r);
    }
    if let Some(r) = schema_ref(defs, &format!("{stem}Result")) {
        row.insert("result".into(), r);
    }
    row.insert("agent_refusals".into(), json!(agent_refusals(entry)));
    Value::Object(row)
}

/// The file's members other than `analysis`, generated from the seat's table and
/// the protocol schema `schema` (the parsed `protocol.schema.json`).
pub fn control_part(schema: &Value) -> Map<String, Value> {
    let empty = Map::new();
    let defs = schema["$defs"].as_object().unwrap_or(&empty);
    let levels: Vec<Value> = Level::ALL
        .iter()
        .map(|l| json!({"level": l.number(), "name": l.name()}))
        .collect();
    let classes: Vec<Value> = Class::ALL
        .iter()
        .map(|c| json!({"class": c.name(), "min_level": c.min_level().map(Level::number)}))
        .collect();
    let mut out = Map::new();
    out.insert(
        "about".into(),
        json!(
            "The sds/1 protocol's methods, generated from the services' code; do not edit. \
             The control part: cargo run -p sds-control --example interface. The analysis \
             part: python schema/make_interface.py. Shapes are in protocol.schema.json."
        ),
    );
    out.insert("interface".into(), json!(INTERFACE));
    out.insert("protocol".into(), json!(PROTOCOL));
    out.insert(
        "control".into(),
        json!({
            "levels": levels,
            "classes": classes,
            "methods": TABLE.iter().map(|m| method_json(m, defs)).collect::<Vec<_>>(),
        }),
    );
    out
}

/// The whole file: the generated control part, with `analysis` kept from
/// `existing` (the file as it is) when it has one.
pub fn file(schema: &Value, existing: Option<&Value>) -> Value {
    let mut out = control_part(schema);
    if let Some(analysis) = existing.and_then(|e| e.get("analysis")) {
        out.insert("analysis".into(), analysis.clone());
    }
    Value::Object(out)
}

/// The file's text: pretty JSON with a final newline.
pub fn text(file: &Value) -> String {
    let mut s = serde_json::to_string_pretty(file).expect("JSON serializes");
    s.push('\n');
    s
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn definition_names_follow_the_schema() {
        assert_eq!(def_stem("random.configure"), "randomConfigure");
        assert_eq!(def_stem("mimo_random.setup"), "mimoSetup");
        assert_eq!(def_stem("mimo_shock.configure"), "mimoShockConfigure");
        assert_eq!(
            def_stem("mimo_random.reference.build_rigid_body"),
            "mimoReferenceBuildRigidBody"
        );
        assert_eq!(def_stem("srs.target.import"), "srsTargetImport");
    }

    #[test]
    fn every_listed_method_is_described() {
        let schema = json!({"$defs": {}});
        let part = control_part(&schema);
        let described: BTreeSet<&str> = part["control"]["methods"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| m["name"].as_str().unwrap())
            .collect();
        let missing: Vec<String> = crate::server::METHODS
            .replace(" and ", ", ")
            .split(',')
            .map(|s| s.trim().to_owned())
            .filter(|s| !s.is_empty() && !described.contains(s.as_str()))
            .collect();
        assert!(
            missing.is_empty(),
            "served (server::METHODS) but not in the description: {missing:?}"
        );
        for m in crate::server::DRIVE_METHODS {
            assert!(described.contains(m), "{m} drives but is not described");
        }
    }

    #[test]
    fn refusals_come_from_the_seat() {
        let refusals = |name: &str| agent_refusals(seat::classify(name).unwrap());
        assert_eq!(refusals("random.state"), Vec::<&str>::new());
        assert_eq!(refusals("random.abort"), vec!["not_controller"]);
        assert_eq!(
            refusals("random.configure"),
            vec!["level_too_low", "not_controller"]
        );
        assert_eq!(
            refusals("random.start"),
            vec!["level_too_low", "not_controller", "stop_condition"]
        );
        assert!(refusals("mimo_random.iterate_prediction").contains(&"hold_change"));
        assert_eq!(refusals("laws.import"), vec!["person_only"]);
    }
}
