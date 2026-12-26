//! `series.build`: a prepared series made from a person's plan (docs/series.md, "Building a
//! Series"), and the article models it can start from.
//!
//! A plan names each test's setup, how it starts and what passes it, with the terms of the
//! whole. What a series file needs beside that is worked out here: each test's reference at each
//! control as its own setup plays it, its level and time, the policy's hash, and a revision that
//! changes nothing, since tailoring is not built. The result is the folder `series.load` takes
//! (docs/series.md, "What Is Prepared"). Building signs nothing and plays nothing.

use crate::judgment;
use crate::mimo::model::ledger_path;
use crate::sequence::Problem;
use crate::series::given::policy_sha256;
use crate::series::Curve;
use crate::series_record::GIVEN;
use hertzforge_article_model::{ArticleModel, HEADER_FILE};
use serde::Deserialize;
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};

pub const FORMAT: &str = "hertzforge-series-plan/1";
/// The folder of the data folder that series are built in.
pub const FOLDER: &str = "prepared";
/// How far under the data folder a model is looked for, and in how many folders.
const DEEP: usize = 4;
const LOOKED: usize = 5000;
/// The most models named.
const MODELS: usize = 50;
/// The shares of a policy that states none, in percent.
const RESPONSE: f64 = 70.0;
const DRIVE: f64 = 80.0;

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub format: String,
    pub name: String,
    #[serde(default)]
    pub notes: String,
    pub model: ModelAt,
    /// The serial number on the table; the model's own when it is not given.
    #[serde(default)]
    pub unit: Option<String>,
    pub policy: PolicyPlan,
    /// Left out here, a term is left out of the series too, and reads as its cautious value.
    #[serde(default)]
    pub on_drifted: Option<String>,
    #[serde(default)]
    pub on_compared: Option<String>,
    pub tests: Vec<TestPlan>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ModelAt {
    /// Its folder, in the data folder.
    pub path: String,
    pub content_hash: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PolicyPlan {
    /// Who answers for the limits.
    pub by: String,
    #[serde(default)]
    pub basis: String,
    #[serde(default)]
    pub two_people: Option<String>,
    #[serde(default)]
    pub response_percent: Option<f64>,
    #[serde(default)]
    pub drive_percent: Option<f64>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TestPlan {
    pub name: String,
    pub module: String,
    pub specification: Specification,
    pub setup: Value,
    #[serde(default)]
    pub start_mode: Option<String>,
    /// What passes it: the parameters of the service's own rule.
    pub conditions: Map<String, Value>,
    #[serde(default)]
    pub note: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Specification {
    pub name: String,
    pub revision: String,
    /// Of the object it was filled from; the setup's own when it was typed.
    #[serde(default)]
    pub sha256: Option<String>,
}

/// What the article model says of itself.
pub struct Model {
    pub content_hash: String,
    pub design: String,
    pub unit: Option<String>,
    pub identity: Value,
    pub levels: usize,
}

impl Model {
    pub fn of(m: &ArticleModel) -> Model {
        let h = m.header();
        let mut identity = json!({"design": h.identity.design, "unit": h.identity.unit});
        if let Some(declared) = &h.identity.setup.declared {
            if let Some(f) = &declared.fixture {
                identity["fixture"] = json!(f);
            }
            if let Some(mount) = &declared.mounting {
                identity["mounting"] = json!(mount);
            }
        }
        Model {
            content_hash: m.content_hash().to_owned(),
            design: h.identity.design.name.clone(),
            unit: h.identity.unit.as_ref().map(|u| u.serial.clone()),
            identity,
            levels: h.levels.len(),
        }
    }
}

fn problem(step: Option<usize>, reason: &'static str, message: impl Into<String>) -> Problem {
    Problem {
        step,
        reason,
        message: message.into(),
    }
}

/// What is wrong with a plan before any setup is read.
pub fn problems(plan: &Plan) -> Vec<Problem> {
    let mut out = Vec::new();
    let mut need = |step, value: &str, what: &str| {
        if value.trim().is_empty() {
            out.push(problem(step, "no_name", format!("{what}.")));
        }
    };
    need(None, &plan.name, "The series has no name");
    need(
        None,
        &plan.policy.by,
        "Nobody is named as answering for the limits",
    );
    for (i, t) in plan.tests.iter().enumerate() {
        let who = if t.name.trim().is_empty() {
            format!("Test {}", i + 1)
        } else {
            t.name.clone()
        };
        need(Some(i), &t.name, &format!("{who} has no name"));
        need(
            Some(i),
            &t.specification.name,
            &format!("{who} does not say which specification it plays"),
        );
        need(
            Some(i),
            &t.specification.revision,
            &format!("{who} does not say which revision of its specification it plays"),
        );
    }
    for (percent, what) in [
        (plan.policy.response_percent, "predicted response"),
        (plan.policy.drive_percent, "predicted drive"),
    ] {
        if percent.is_some_and(|p| !(p > 0.0 && p <= 100.0)) {
            out.push(problem(
                None,
                "bad_policy",
                format!("The limit on the {what} is over 0 and at most 100 percent."),
            ));
        }
    }
    out
}

/// The setup as a series plays it: it holds at the check, as every test of a series does.
pub fn played(setup: &Value) -> Value {
    let mut s = setup.clone();
    if s["identification"].is_object() {
        s["identification"]["review"] = json!(true);
    }
    s
}

/// The series file and each test's revision. `curves` is each test's reference as its setup
/// plays it.
pub fn compose(
    plan: &Plan,
    model: &Model,
    curves: &[Vec<Curve>],
    day: &str,
) -> (Value, Vec<Value>) {
    let mut policy = json!({
        "format": "hertzforge-tailoring-policy/2",
        "by": plan.policy.by.trim(), "at": day, "basis": plan.policy.basis.trim(),
        "classes": {
            "feasibility": {
                "state": "not_allowed", "gauges": [],
                "response_share": plan.policy.response_percent.unwrap_or(RESPONSE) / 100.0,
                "drive_share": plan.policy.drive_percent.unwrap_or(DRIVE) / 100.0},
            "notches": {"state": "not_allowed", "most": null, "never": [], "bands": []},
            "reference": {"state": "not_allowed", "bands": []},
            "reshape": {"state": "not_allowed", "gauges": [], "bands": []}}});
    if let Some(v) = &plan.policy.two_people {
        policy["two_people"] = json!(v);
    }
    let unit = plan
        .unit
        .as_deref()
        .map(str::trim)
        .filter(|u| !u.is_empty());
    let unit = unit.or(model.unit.as_deref()).unwrap_or_default();
    let mut identity = model.identity.clone();
    identity["unit"] = json!({"serial": unit});

    let (mut said, mut tests, mut revisions) = (Vec::new(), Vec::new(), Vec::new());
    for (t, issued) in plan.tests.iter().zip(curves) {
        let setup = played(&t.setup);
        let spec = &t.specification;
        // As text a specification is compared by: the object it came from, or the setup itself.
        let sha = spec.sha256.clone().filter(|s| !s.is_empty());
        let sha = sha.unwrap_or_else(|| policy_sha256(&t.setup));
        let law = setup["law"]["id"].as_str().unwrap_or("").to_owned();
        let schedule = &setup["schedule"];
        let full = schedule["levels"].as_array().and_then(|l| l.last());
        let full = full.map_or(Value::Null, |l| l["db"].clone());
        let mut one = json!({
            "name": t.name.trim(), "control_law": law, "pass_conditions": [],
            "levels": [{"db": full, "duration_s": schedule["full_level_s"]}],
            "specification": {"name": spec.name.trim(), "object": spec.name.trim(),
                              "revision": spec.revision.trim(), "sha256": sha}});
        if !t.note.trim().is_empty() {
            one["note"] = json!(t.note.trim());
        }
        said.push(one);
        let mut test = json!({
            "name": t.name.trim(), "module": t.module, "setup": setup, "issued": issued,
            "recipes": [{"name": judgment::RECIPE, "version": judgment::VERSION,
                         "parameters": t.conditions}]});
        if let Some(mode) = &t.start_mode {
            test["start_mode"] = json!(mode);
        }
        tests.push(test);
        revisions.push(json!({
            "revision": spec.revision.trim(), "issued_sha256": sha, "specification_sha256": sha,
            "derivation_sha256": policy_sha256(&json!({"issued": sha, "changes": []})),
            "model_hash": model.content_hash, "level": model.levels.saturating_sub(1),
            "controls": issued.iter().map(|c| c.gauge.as_str()).collect::<Vec<_>>(),
            "control_law": law, "changes": [], "outside": [], "setup": setup}));
    }
    let mut series = json!({
        "format": "hertzforge-series-run/1", "name": plan.name.trim(), "source": "SIM",
        "series": {
            "format": "hertzforge-test-series/1", "title": "", "notes": plan.notes.trim(),
            "environment": "",
            "policy": {"name": if plan.policy.basis.trim().is_empty() {
                           format!("{}, limits", plan.name.trim())
                       } else {
                           plan.policy.basis.trim().to_owned()
                       },
                       "sha256": policy_sha256(&policy)},
            "tests": said},
        "policy": policy, "design": model.design, "unit": unit, "identity": identity,
        "model": {"stored": {"content_hash": model.content_hash}},
        "tests": tests});
    for (term, value) in [
        ("on_drifted", &plan.on_drifted),
        ("on_compared", &plan.on_compared),
    ] {
        if let Some(v) = value {
            series[term] = json!(v);
        }
    }
    (series, revisions)
}

/// A folder's name made of a series' own.
fn slug(name: &str) -> String {
    let mut out = String::new();
    for c in name.trim().to_lowercase().chars() {
        if c.is_ascii_alphanumeric() {
            out.push(c);
        } else if !out.ends_with('-') && !out.is_empty() {
            out.push('-');
        }
    }
    let out: String = out.chars().take(60).collect();
    let out = out.trim_end_matches('-');
    if out.is_empty() { "series" } else { out }.to_owned()
}

/// Write the series into a new folder of `data` and return its name there. Nothing that is
/// there already is written over: a series that was loaded still reads its own folder.
pub fn write(
    data: &Path,
    name: &str,
    plan: &Value,
    series: &Value,
    revisions: &[Value],
    (from, model): (&Path, &ArticleModel),
) -> Result<String, String> {
    let into = data.join(FOLDER);
    std::fs::create_dir_all(&into).map_err(|e| e.to_string())?;
    let base = slug(name);
    let (at, folder) = (1..1000)
        .find_map(|n| {
            let folder = if n == 1 {
                base.clone()
            } else {
                format!("{base}-{n}")
            };
            // Made by one caller only, whoever else builds at the same time.
            std::fs::create_dir(into.join(&folder))
                .ok()
                .map(|()| (into.join(&folder), folder))
        })
        .ok_or("no folder could be made for it")?;
    let put = |name: String, v: &Value| -> Result<(), String> {
        let bytes = serde_json::to_vec_pretty(v).map_err(|e| e.to_string())?;
        std::fs::write(at.join(name), bytes).map_err(|e| e.to_string())
    };
    model
        .copy_to(&at.join("model"))
        .map_err(|e| e.to_string())?;
    // What its checks have found so far goes with it.
    let found = ledger_path(from);
    if found.is_file() {
        std::fs::copy(found, ledger_path(&at.join("model"))).map_err(|e| e.to_string())?;
    }
    std::fs::create_dir(at.join("revisions")).map_err(|e| e.to_string())?;
    for (i, r) in revisions.iter().enumerate() {
        put(format!("revisions/{}.json", i + 1), r)?;
    }
    put("plan.json".to_owned(), plan)?;
    // The last, so that a folder cut short is no series.
    put(GIVEN.to_owned(), series)?;
    Ok(format!("{FOLDER}/{folder}"))
}

/// A folder under `data` as the protocol and the files name it: relative to `data`, with a
/// forward slash between folders on every system, so that what one machine wrote another reads.
pub fn named(data: &Path, at: &Path) -> String {
    let under = at.strip_prefix(data).unwrap_or(at);
    slashed(&under.to_string_lossy(), std::path::MAIN_SEPARATOR)
}

/// `path` with a forward slash for each of a system's own `separator`.
fn slashed(path: &str, separator: char) -> String {
    path.replace(separator, "/")
}

/// The folder a caller names under `data`, with either slash between folders. A name that is
/// there as it was given is taken so: a backslash can be part of a name on some systems.
pub fn folder_named(data: &Path, path: &str) -> PathBuf {
    let at = data.join(path);
    if path.contains('\\') && !at.exists() {
        return data.join(slashed(path, '\\'));
    }
    at
}

/// The article models under `data`, the latest first, one row for each content.
pub fn models_in(data: &Path) -> Vec<Value> {
    fn look(at: &Path, deep: usize, left: &mut usize, out: &mut Vec<PathBuf>) {
        for f in std::fs::read_dir(at).into_iter().flatten().flatten() {
            let path = f.path();
            if *left == 0 || !path.is_dir() || path.is_symlink() {
                continue;
            }
            *left -= 1;
            if path.join(HEADER_FILE).is_file() {
                out.push(path);
            } else if deep > 1 {
                look(&path, deep - 1, left, out);
            }
        }
    }
    let (mut found, mut left) = (Vec::new(), LOOKED);
    look(data, DEEP, &mut left, &mut found);
    // A copy in a series' own folder stands behind the one it was made from.
    let own = |p: &Path| p.with_file_name(GIVEN).is_file();
    found.sort_by_key(|p| (own(p), p.components().count(), p.clone()));
    let mut out: Vec<Value> = Vec::new();
    for at in found {
        // The header alone: the whole is read and checked when a series is built on it.
        let Ok(h) = crate::series_record::read_json(&at.join(HEADER_FILE)) else {
            continue;
        };
        let hash = &h["content_hash"];
        if !hash.is_string() || out.iter().any(|m| &m["content_hash"] == hash) {
            continue;
        }
        out.push(json!({
            "path": named(data, &at),
            "content_hash": hash, "design": h["identity"]["design"]["name"],
            "unit": h["identity"]["unit"]["serial"],
            "source": h["provenance"]["source"],
            "highest_db": h["validity"]["highest"]["overall_db"],
            "at_unix": h["provenance"]["measured"]["unix"]}));
    }
    out.sort_by(|a, b| {
        let at = |v: &Value| v["at_unix"].as_f64().unwrap_or(0.0);
        at(b).total_cmp(&at(a))
    });
    out.truncate(MODELS);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_folder_is_named_for_its_series_and_never_climbs() {
        assert_eq!(
            slug("Bracket, Vertical (Life 1)"),
            "bracket-vertical-life-1"
        );
        assert_eq!(slug("../../x"), "x");
        assert_eq!(slug(" ?? "), "series");
    }

    #[test]
    fn a_model_whose_number_never_settles_is_still_offered() {
        let data = std::env::temp_dir().join(format!("series-models-{}", std::process::id()));
        let at = data.join("run/model");
        std::fs::create_dir_all(&at).unwrap();
        let header = r#"{"content_hash": "sha256:1", "delay": [-2.391738419532595e-9]}"#;
        std::fs::write(at.join(HEADER_FILE), header).unwrap();
        let found = models_in(&data);
        std::fs::remove_dir_all(&data).ok();
        assert_eq!(found.len(), 1, "{found:?}");
        assert_eq!(found[0]["path"], json!("run/model"));
    }

    /// A listing or a file from a machine with the other separator must be read here.
    #[test]
    fn a_folder_is_named_with_forward_slashes_on_every_system() {
        assert_eq!(slashed("prepared\\a\\model", '\\'), "prepared/a/model");
        assert_eq!(slashed("prepared/a/model", '/'), "prepared/a/model");
        let data = Path::new("data");
        let at = data.join("prepared").join("model");
        assert_eq!(named(data, &at), "prepared/model");
        // No other place in the series' code makes a relative path for itself.
        for (file, text, times) in [
            ("series_build.rs", include_str!("series_build.rs"), 1),
            ("server_series.rs", include_str!("server_series.rs"), 0),
            ("series_record.rs", include_str!("series_record.rs"), 0),
        ] {
            let made = text.matches(concat!("strip_", "prefix(data)")).count();
            assert_eq!(made, times, "{file} names a folder without `named`");
        }
    }

    #[test]
    fn a_plan_with_a_member_nobody_knows_is_refused_by_name() {
        let plan = json!({"format": FORMAT, "name": "A", "model": {"path": "m", "content_hash": "h"},
                          "policy": {"by": "A", "two_peple": "not_required"}, "tests": []});
        let e = Plan::deserialize(&plan).unwrap_err().to_string();
        assert!(e.contains("two_peple"), "{e}");
    }
}
