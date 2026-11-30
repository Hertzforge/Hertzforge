//! The MIMO TWR law choice: the one place a configuration's law becomes the
//! factory a run builds its law with, built-in or law file, with the hardware
//! gate; and the `twr_mimo` world's entries for `laws.list`.
//!
//! Built-in ids are resolved in this world by its own laws crate: `matrix` and
//! `paired` are also names in other worlds.

use crate::protocol::{ErrorCode, MethodError};
use hertzforge_law_host::ParamSpec;
use hertzforge_mimo_twr::MimoTwrLawFactory;
use hertzforge_mimo_twr_laws::{self as mtl, LawFacts};
use hertzforge_random_laws::{may_arm_on_hardware, LawCatalog, LawWorld};
use serde_json::{Map, Value};
use std::sync::Arc;
use std::time::Duration;

/// The facts of the law `id` in this world, or why it cannot be used here.
pub fn facts(cat: &LawCatalog, id: &str) -> Result<LawFacts, MethodError> {
    if let Some(f) = mtl::all_facts(cat).into_iter().find(|f| f.id == id) {
        return Ok(f);
    }
    match cat.entry(id) {
        Some(e) if e.world != LawWorld::TwrMimo => Err(MethodError::named(
            ErrorCode::Refused,
            "law_wrong_world",
            format!(
                "The control law \"{id}\" is a {} law; MIMO TWR takes a twr_mimo law.",
                e.world.test_type()
            ),
        )),
        _ => Err(MethodError::named(
            ErrorCode::NotFound,
            "law_unknown",
            format!("No MIMO TWR control law \"{id}\" is in the catalog."),
        )),
    }
}

/// The parameter values of a choice, checked against what the law declares.
pub fn check_params(f: &LawFacts, given: &Map<String, Value>) -> Result<(), String> {
    for (k, v) in given {
        match f.params.iter().find(|p| &p.key == k) {
            None => return Err(format!("the law \"{}\" has no parameter {k}", f.id)),
            Some(spec) => {
                if let Some(why) = crate::shock::config::param_problem(spec, v) {
                    return Err(format!("{} {why}", spec.label));
                }
            }
        }
    }
    Ok(())
}

/// The run's law: the factory, the facts, and whether its check clears it for
/// hardware.
pub struct Chosen {
    pub factory: Arc<dyn MimoTwrLawFactory>,
    pub facts: LawFacts,
    /// The law file's bytes, for the run's record.
    pub file: Option<Vec<u8>>,
    /// The law's check as `laws.list` gives it, for the run's record.
    pub check: Value,
}

/// Why a law may not drive hardware, or `None` when it may: a law file needs a
/// passed check of its exact file at this world's check in force; a built-in on
/// the simulator-only list never drives hardware.
pub fn hardware_refusal(cat: &LawCatalog, f: &LawFacts) -> Option<MethodError> {
    if f.builtin && f.simulator_only {
        return Some(MethodError::named(
            ErrorCode::Refused,
            "law_simulator_only",
            format!(
                "The control law \"{}\" runs on the simulator only: {}.",
                f.id,
                mtl::facts::simulator_only_reason(&f.id)
                    .unwrap_or("the law check found it unfit for hardware")
            ),
        ));
    }
    // A built-in law needs a passed record of the check in force, as a law
    // file does, under its check identity.
    let entry = if f.builtin {
        mtl::facts::builtin_gate_entry(&f.id, cat.laws_dir())?
    } else {
        cat.entry(&f.id)?
    };
    may_arm_on_hardware(&entry).err().map(|why| {
        MethodError::named(
            ErrorCode::Refused,
            "law_not_checked",
            format!(
                "The control law \"{}\" has no passed check for this file at {}; run laws.check \
                 on it before it drives hardware ({why}).",
                f.identity.name,
                mtl::TWR_MIMO_CHECK_VERSION
            ),
        )
        .with_detail(serde_json::json!({"check_version": mtl::TWR_MIMO_CHECK_VERSION}))
    })
}

/// Resolve the law `id` with `given` parameter values for a run. On
/// `hardware`, [`hardware_refusal`] applies; the simulator takes any law.
pub fn resolve(
    cat: &LawCatalog,
    id: &str,
    given: &Map<String, Value>,
    budget: Duration,
    hardware: bool,
    data_root: &std::path::Path,
) -> Result<Chosen, MethodError> {
    let f = facts(cat, id)?;
    if hardware {
        if let Some(e) = hardware_refusal(cat, &f) {
            return Err(e);
        }
    }
    let params = crate::mimo::adapter::params_of(&f.params, given);
    let factory = mtl::resolve(cat, id, params, budget).map_err(|e| {
        MethodError::named(
            ErrorCode::Refused,
            "arm_refused",
            format!("The control law could not be built: {e}."),
        )
    })?;
    // An imported law lives in the catalog as `<data_root>/laws/<sha256>.wasm`.
    let file = (!f.builtin)
        .then(|| std::fs::read(data_root.join("laws").join(format!("{}.wasm", f.id))).ok())
        .flatten();
    let check = mtl::facts::entries(cat)
        .iter()
        .find(|e| e.entry.id == id)
        .map_or(Value::Null, |e| crate::laws::check_json(&e.entry));
    Ok(Chosen {
        factory,
        facts: f,
        file,
        check,
    })
}

fn shape_name(s: hertzforge_mimo_twr::MimoShape) -> &'static str {
    crate::mimo::setup::shape_name(s)
}

/// The `twr_mimo` world's entries for `laws.list`: the built-ins first
/// (`matrix`, the default, then `gradient` and `paired`), then the imported
/// files, each with what the picker shows.
pub fn list(cat: &LawCatalog) -> Vec<Value> {
    mtl::facts::entries(cat)
        .iter()
        .map(|e| {
            let mut v = crate::laws::entry_json(&e.entry);
            if let Value::Object(m) = &mut v {
                m.insert("shapes".into(), Value::from(e.shape_names()));
                if e.entry.builtin {
                    m.insert("check".into(), builtin_check_json(cat, &e.entry.id));
                }
            }
            v
        })
        .collect()
}

/// Where a built-in law stands on the check: its record, read as a law
/// file's is; a simulator-only law is never cleared for hardware.
fn builtin_check_json(cat: &LawCatalog, id: &str) -> Value {
    let Some(gate) = mtl::facts::builtin_gate_entry(id, cat.laws_dir()) else {
        return Value::Null;
    };
    let mut v = crate::laws::check_json(&gate);
    if let Some(why) = mtl::facts::simulator_only_reason(id) {
        if let Value::Object(m) = &mut v {
            m.insert("hardware".into(), Value::Bool(false));
            m.insert(
                "message".into(),
                Value::from(format!("Built in, on the simulator only: {why}.")),
            );
        }
    }
    v
}

/// The law's declared parameters, for the run's record.
pub fn params_json(specs: &[ParamSpec]) -> Value {
    Value::from(
        specs
            .iter()
            .map(crate::laws::param_json)
            .collect::<Vec<_>>(),
    )
}

/// The shapes a law takes, by wire name.
pub fn shapes_json(f: &LawFacts) -> Value {
    Value::from(f.shapes.iter().map(|s| shape_name(*s)).collect::<Vec<_>>())
}
