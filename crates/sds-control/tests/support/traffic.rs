//! The protocol description against real traffic: every successful response a test
//! client reads is checked, with the request that asked for it, against the
//! definitions `schema/interface.json` names for the method (its params, and its
//! result, or its dry-run result for a call with `"dry_run": true`). A response that
//! does not match fails the test that read it, so every wire test is also a test
//! that the description is true.
//!
//! With `SDS_TRAFFIC_LOG` set to a folder, each checked pair is also written there,
//! one line per member (`method<TAB>params|result|dry_run_result`), for counting
//! how many methods real traffic covered.

use super::schema::Schema;
use serde_json::Value;
use std::collections::BTreeMap;
use std::io::Write;
use std::path::PathBuf;
use std::sync::OnceLock;

struct Description {
    /// The control methods' rows, by name.
    rows: BTreeMap<String, Value>,
    /// The event topics' rows, by topic.
    events: BTreeMap<String, Value>,
    schema: Schema,
}

fn description() -> &'static Description {
    static D: OnceLock<Description> = OnceLock::new();
    D.get_or_init(|| {
        let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/interface.json");
        let file: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
        let rows = file["control"]["methods"]
            .as_array()
            .unwrap()
            .iter()
            .map(|r| (r["name"].as_str().unwrap().to_owned(), r.clone()))
            .collect();
        let events = file["control"]["events"]
            .as_array()
            .unwrap()
            .iter()
            .map(|r| (r["topic"].as_str().unwrap().to_owned(), r.clone()))
            .collect();
        Description {
            rows,
            events,
            schema: Schema::load(),
        }
    })
}

/// Load the description now. A test client does this before it connects, so the
/// first answer it checks does not stall the test while other connections sit
/// silent past their heartbeat (the service drops them).
pub fn prime() {
    let _ = description();
}

/// The definitions a row's member names: one `$ref`, or a `oneOf` of them.
fn refs(member: &Value) -> Vec<String> {
    let one = |r: &Value| {
        r["$ref"]
            .as_str()
            .and_then(|s| s.rsplit('/').next())
            .map(str::to_owned)
    };
    match member["oneOf"].as_array() {
        Some(any) => any.iter().filter_map(one).collect(),
        None => one(member).into_iter().collect(),
    }
}

/// `instance` against `defs`: `Ok` when it matches one of them (or there are none).
fn matches(schema: &Schema, defs: &[String], instance: &Value) -> Result<(), String> {
    let mut why = Vec::new();
    for d in defs {
        match schema.check(instance, Some(d)) {
            Ok(()) => return Ok(()),
            Err(e) => why.push(format!("{d}: {}", e.join("; "))),
        }
    }
    if why.is_empty() {
        Ok(())
    } else {
        Err(why.join(" | "))
    }
}

/// `method`'s row in the description, if it is a described control method.
pub fn row(method: &str) -> Option<&'static Value> {
    description().rows.get(method)
}

/// `params` against `method`'s params definitions: `Ok(true)` when they were
/// checked and match, `Ok(false)` when the method names none.
pub fn check_params(method: &str, params: &Value) -> Result<bool, String> {
    let d = description();
    let Some(row) = d.rows.get(method) else {
        return Ok(false);
    };
    let defs = refs(&row["params"]);
    if defs.is_empty() {
        return Ok(false);
    }
    matches(&d.schema, &defs, params)
        .map_err(|e| format!("{method} params do not match {defs:?}: {e}\n{params}"))?;
    Ok(true)
}

/// Which members of `method`'s call were checked, or why it does not match its
/// definitions. Only successful responses to described methods are checked.
pub fn check(method: &str, params: &Value, response: &Value) -> Result<Vec<&'static str>, String> {
    check_with(method, params, response, true)
}

/// [`check`], reading the params only when `with_params`: a test that sends a
/// member the description does not allow, to show the service ignores it, still
/// has its answer checked.
pub fn check_with(
    method: &str,
    params: &Value,
    response: &Value,
    with_params: bool,
) -> Result<Vec<&'static str>, String> {
    let d = description();
    let Some(result) = response.get("result") else {
        // A refusal's reason is one of the description's, in each module a stored model
        // can start.
        let reason = &response["error"]["reason"];
        let named = ["random.", "mixed.", "twr.", "mimo_random."];
        if !reason.is_null() && named.iter().any(|m| method.starts_with(m)) {
            matches(&d.schema, &["reason".to_owned()], reason)
                .map_err(|e| format!("{method} was refused with {reason}: {e}"))?;
        }
        return Ok(Vec::new());
    };
    let Some(row) = d.rows.get(method) else {
        return Ok(Vec::new());
    };
    let mut checked = Vec::new();
    // A result that reports errors in the params (a configure or setup answering
    // with its report, or its validation) refused them: params off the description
    // may come back so.
    let refused = result["errors"].as_array().is_some_and(|e| !e.is_empty())
        || result["validation"]["ok"] == Value::Bool(false);
    if with_params && !refused && check_params(method, params)? {
        checked.push("params");
    }
    // A dry run's answer is the dry-run result's, never the result's.
    let dry = params.get("dry_run") == Some(&Value::Bool(true)) && !row["dry_run_class"].is_null();
    let (member, defs) = if dry {
        ("dry_run_result", refs(&row["dry_run_result"]))
    } else {
        ("result", refs(&row["result"]))
    };
    if !defs.is_empty() {
        matches(&d.schema, &defs, result).map_err(|e| {
            keep_mismatch(method, result);
            let mut shown = result.to_string();
            shown.truncate(4000);
            format!("{method} {member} does not match {defs:?}: {e}\n{shown}")
        })?;
        checked.push(member);
    }
    Ok(checked)
}

/// [`check`], failing the test on a mismatch and logging what was checked when
/// `SDS_TRAFFIC_LOG` names a folder.
pub fn assert_described(method: &str, params: &Value, response: &Value) {
    assert_described_with(method, params, response, true)
}

/// [`assert_described`], reading the params only when `with_params` ([`check_with`]).
pub fn assert_described_with(method: &str, params: &Value, response: &Value, with_params: bool) {
    match check_with(method, params, response, with_params) {
        Ok(checked) => log(method, &checked),
        Err(e) => panic!("the protocol description is not true of this response: {e}"),
    }
}

/// With `SDS_TRAFFIC_LOG` set, a mismatching instance is written there whole, for
/// reading (the panic message shows only its start).
fn keep_mismatch(what: &str, instance: &Value) {
    let Some(dir) = std::env::var_os("SDS_TRAFFIC_LOG") else {
        return;
    };
    use std::sync::atomic::{AtomicUsize, Ordering};
    static N: AtomicUsize = AtomicUsize::new(0);
    let n = N.fetch_add(1, Ordering::Relaxed);
    let path = PathBuf::from(dir).join(format!("mismatch-{what}-{}-{n}.json", std::process::id()));
    let _ = std::fs::write(path, instance.to_string());
}

fn log(method: &str, checked: &[&str]) {
    let Some(dir) = std::env::var_os("SDS_TRAFFIC_LOG") else {
        return;
    };
    if checked.is_empty() {
        return;
    }
    let path = PathBuf::from(dir).join(format!("traffic-{}.tsv", std::process::id()));
    let mut f = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .unwrap();
    // One write for all the lines: tests in one process append at once, and an
    // append of one buffer is not interleaved with another's.
    let lines: String = checked.iter().map(|m| format!("{method}\t{m}\n")).collect();
    f.write_all(lines.as_bytes()).unwrap();
}

/// An event against the description: its topic is listed, and its data matches its
/// topic's definitions. A binary frame's data is its message as sent, each array a
/// `{"$array": ...}` reference, as the definitions describe it.
pub fn check_event(topic: &str, data: &Value, _binary: bool) -> Result<bool, String> {
    let d = description();
    let row = d
        .events
        .get(topic)
        .ok_or_else(|| format!("the event topic {topic} is not in the description"))?;
    let defs = refs(&row["data"]);
    if defs.is_empty() {
        return Ok(false);
    }
    matches(&d.schema, &defs, data).map_err(|e| {
        keep_mismatch(topic, data);
        let mut shown = data.to_string();
        shown.truncate(4000);
        format!("{topic} data does not match {defs:?}: {e}\n{shown}")
    })?;
    Ok(true)
}

/// [`check_event`], failing the test on a mismatch and logging the checked topic
/// (`event<TAB>topic`) when `SDS_TRAFFIC_LOG` names a folder.
pub fn assert_event(topic: &str, data: &Value, binary: bool) {
    match check_event(topic, data, binary) {
        Ok(true) => log("event", &[topic]),
        Ok(false) => {}
        Err(e) => panic!("the protocol description is not true of this event: {e}"),
    }
}
