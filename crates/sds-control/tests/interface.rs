//! The protocol description file, `schema/interface.json`, against the service: the
//! committed file is the one the code generates, every method it describes is one
//! the service dispatches, every control request in the golden frames is described,
//! and the golden params
//! carry the members of the definition the file names.

mod support;

use sds_control::interface;
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::time::Duration;
use support::{options, serve, Client};

fn committed() -> (String, Value) {
    let text = std::fs::read_to_string(interface::path())
        .expect("schema/interface.json exists; write it with the command below");
    let value = serde_json::from_str(&text).expect("schema/interface.json is JSON");
    (text, value)
}

fn schema() -> Value {
    serde_json::from_str(&std::fs::read_to_string(interface::schema_path()).unwrap()).unwrap()
}

fn described(file: &Value) -> Vec<Value> {
    file["control"]["methods"].as_array().unwrap().clone()
}

#[test]
fn the_committed_file_is_the_generated_one() {
    let (text, value) = committed();
    let generated = interface::text(&interface::file(&schema(), Some(&value)));
    if text != generated {
        let old: BTreeSet<String> = described(&value).iter().map(|m| m.to_string()).collect();
        let new: BTreeSet<String> = described(&serde_json::from_str(&generated).unwrap())
            .iter()
            .map(|m| m.to_string())
            .collect();
        let gone: Vec<_> = old.difference(&new).take(5).collect();
        let added: Vec<_> = new.difference(&old).take(5).collect();
        panic!(
            "schema/interface.json is stale or was edited by hand. Regenerate it with\n\n    \
             {}\n\nand commit the result.\nrows in the file, not generated: {gone:?}\n\
             rows generated, not in the file: {added:?}",
            interface::REGENERATE
        );
    }
}

/// What a person keeps at this station, which no agent may name, is one list in both
/// services: this service's names are the ones the analysis service wrote here.
#[test]
fn what_a_person_keeps_is_the_analysis_services_list() {
    use sds_control::seat_protected::{KEPT, RECOVERY_SUFFIX};
    let (_, file) = committed();
    let names: Vec<Value> = KEPT
        .iter()
        .map(|(name, what)| json!({"name": name, "what": what}))
        .collect();
    assert_eq!(
        file["analysis"]["agent_kept"],
        json!({"names": names, "simulated": sds_control::SIMULATE_DATA_DIR,
               "recovery_suffix": RECOVERY_SUFFIX})
    );
}

/// Every described method reaches a handler: called with empty params on a fresh
/// service by a connection that does not hold the seat, none is answered
/// `unknown_method`, while names the service does not serve are.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn every_described_method_is_dispatched() {
    let (_, file) = committed();
    let o = options(
        support::msine::no_driver(),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(30),
    );
    let addr = serve(sds_control::server::Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let mut unknown = Vec::new();
    for m in described(&file) {
        let name = m["name"].as_str().unwrap();
        // The seat verbs are sent last, so no earlier call runs as the controller.
        if name.starts_with("session.") {
            continue;
        }
        let r = c.call_raw(name, json!({})).await;
        if r["error"]["code"] == "unknown_method" {
            unknown.push(name.to_owned());
        }
    }
    for name in ["session.state", "session.release", "session.claim"] {
        let r = c.call_raw(name, json!({})).await;
        if r["error"]["code"] == "unknown_method" {
            unknown.push(name.to_owned());
        }
    }
    assert!(
        unknown.is_empty(),
        "described in schema/interface.json but answered unknown_method: {unknown:?}"
    );
    for name in ["no.such_method", "random.no_such_verb", "session"] {
        let r = c.call_raw(name, json!({})).await;
        assert_eq!(r["error"]["code"], "unknown_method", "{name}: {r}");
    }
}

/// Every control request in the golden frames names a described method, and its
/// params carry the members of the params definition the description names: each
/// one a property of it, and every one it requires.
#[test]
fn the_golden_requests_are_described() {
    let (_, file) = committed();
    let rows: Vec<Value> = described(&file);
    let schema = schema();
    let golden = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
    let analysis_side: BTreeSet<&str> = [
        "project.",
        "op.",
        "report.",
        "catalog.",
        "units.",
        "drive.",
        "tables.",
        "article_model.",
    ]
    .into_iter()
    .collect();
    let mut checked = 0;
    let mut missing = Vec::new();
    let mut undescribed = Vec::new();
    for entry in std::fs::read_dir(&golden).unwrap() {
        let path = entry.unwrap().path();
        let name = path.file_name().unwrap().to_string_lossy().into_owned();
        if !(name.starts_with("request_") && name.ends_with(".json")) {
            continue;
        }
        let msg: Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        let method = msg["method"].as_str().unwrap();
        if analysis_side.iter().any(|p| method.starts_with(p)) {
            continue;
        }
        let Some(row) = rows.iter().find(|r| r["name"] == method) else {
            missing.push(format!("{name}: {method}"));
            continue;
        };
        let given = msg["params"].as_object().unwrap();
        if row["params"].is_null() {
            // Params a golden carries are described, or explicitly have no definition.
            if !given.is_empty() && row["no_definition"]["params"].is_null() {
                undescribed.push(format!("{name}: {method}"));
            }
            continue;
        }
        if let Some(r) = row["params"]["$ref"].as_str() {
            let def = &schema["$defs"][r.rsplit('/').next().unwrap()];
            if let Some(props) = def["properties"].as_object() {
                for key in given.keys() {
                    assert!(props.contains_key(key), "{name}: {key} is not in {r}");
                }
            }
            for key in def["required"].as_array().into_iter().flatten() {
                let key = key.as_str().unwrap();
                assert!(given.contains_key(key), "{name}: {r} requires {key}");
            }
            checked += 1;
        }
    }
    assert!(
        missing.is_empty(),
        "golden requests to methods not in schema/interface.json: {missing:?}"
    );
    assert!(
        undescribed.is_empty(),
        "golden requests with params, to methods with neither a params definition nor a \
         reason for none: {undescribed:?}"
    );
    assert!(
        checked > 20,
        "only {checked} golden requests had a params definition"
    );
}

/// Every params and result reference names a definition the schema has.
#[test]
fn every_reference_resolves() {
    let (_, file) = committed();
    let schema = schema();
    for row in described(&file) {
        for key in ["params", "result", "dry_run_result"] {
            let refs: Vec<&str> = match row[key]["oneOf"].as_array() {
                Some(any) => any.iter().filter_map(|r| r["$ref"].as_str()).collect(),
                None => row[key]["$ref"].as_str().into_iter().collect(),
            };
            assert!(
                row[key].is_null() || !refs.is_empty(),
                "{}: {key} is neither a reference nor a choice of references",
                row["name"]
            );
            for r in refs {
                let def = r
                    .strip_prefix("protocol.schema.json#/$defs/")
                    .unwrap_or_else(|| panic!("{r} is not a protocol schema reference"));
                assert!(
                    schema["$defs"][def].is_object(),
                    "{}: no {def}",
                    row["name"]
                );
            }
        }
    }
}

/// Every event topic is listed once, and its data's references name definitions
/// the schema has.
#[test]
fn every_event_reference_resolves() {
    let (_, file) = committed();
    let schema = schema();
    let events = file["control"]["events"].as_array().unwrap();
    assert_eq!(events.len(), interface::EVENT_TOPICS.len());
    let mut seen = BTreeSet::new();
    for e in events {
        let topic = e["topic"].as_str().unwrap();
        assert!(seen.insert(topic), "{topic} is listed twice");
        let data = &e["data"];
        let refs: Vec<&str> = match data["oneOf"].as_array() {
            Some(any) => any.iter().filter_map(|r| r["$ref"].as_str()).collect(),
            None => data["$ref"].as_str().into_iter().collect(),
        };
        assert!(
            !refs.is_empty() || e["no_definition"]["data"].is_string(),
            "{topic}: its data is neither described nor said to have no definition"
        );
        for r in refs {
            let def = r
                .strip_prefix("protocol.schema.json#/$defs/")
                .unwrap_or_else(|| panic!("{r} is not a protocol schema reference"));
            assert!(schema["$defs"][def].is_object(), "{topic}: no {def}");
        }
    }
}
