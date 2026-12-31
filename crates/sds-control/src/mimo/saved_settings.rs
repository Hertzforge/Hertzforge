//! Law settings saved under names the built-in laws no longer use.
//!
//! The settings of `broyden_congruence`, and those of the refinements of `independent` and
//! `nearly_independent`, were chosen anew when those laws were written anew. A setup saved before
//! that still names the earlier ones. [`read`] turns them into the settings that took their place
//! before anything else reads the setup, and says so in a warning. The checks then judge the
//! result as they judge a setup typed now.
//!
//! The laws are written by people who have not seen the earlier ones, and the names here are the
//! earlier ones'. So they are in this file and its test (`tests/saved_law_settings.rs`) alone, and
//! whoever works on those laws from the description of their mathematics should open neither.
//!
//! A setup that names none of them comes back as it was given. A name that is neither earlier nor
//! declared is left for the checks to refuse, and so is an earlier name beside the one that took
//! its place, since it is not known which of the two is meant.

use crate::table::Item;
use hertzforge_law_host::{ParamKind, ParamSpec};
use hertzforge_random_laws::{builtin_mimo_manifest, BuiltinMimo, FRF_UPDATE_PARAMS};
use serde_json::{json, Map, Value};
use std::borrow::Cow;

/// How an earlier value is said now.
#[derive(Clone, Copy)]
enum How {
    /// The same value: the unit and the meaning are the same.
    Same,
    /// One of two words, now a toggle: the word for on, then the one for off.
    Word(&'static str, &'static str),
    /// A toggle, now one of two words: the one for on, then the one for off.
    Toggle(&'static str, &'static str),
    /// A most, where 0 was none: now the largest number the setting takes.
    ZeroIsNone,
}

/// What becomes of a value the earlier setting took and the present one does not.
#[derive(Clone, Copy)]
enum Beyond {
    /// There are none: one the present setting does not take was refused before, and is now.
    Refused,
    /// The setting took the numbers from the first to the second. One it does not take now is
    /// replaced by the more careful of the default and the nearest it takes, so that a value lost
    /// here never lets more through than the default does: the lower one,
    Lower(f64, f64),
    /// the higher one,
    Higher(f64, f64),
    /// or, where neither is the more careful, the default.
    Default(f64, f64),
}

use Beyond::{Default as OrDefault, Higher, Lower, Refused};

struct Was {
    key: &'static str,
    now: &'static str,
    how: How,
    beyond: Beyond,
}

const fn was(key: &'static str, now: &'static str, how: How, beyond: Beyond) -> Was {
    Was {
        key,
        now,
        how,
        beyond,
    }
}

/// The two settings of the first drive's reduction, now one: a toggle, and a level relative to the
/// specified total (0 dB or below), now how far below it is, with 0 for none.
const CAP: &str = "start_cap";
const CAP_DB: &str = "start_cap_db";
const CAP_NOW: &str = "first_drive_cut_db";
/// The level where only the toggle was given.
const CAP_DB_DEFAULT: f64 = -9.0;
/// What a reduction to exactly the specified total is now: 0 would be none.
const LEAST_CUT_DB: f64 = 0.01;

const BROYDEN: &[Was] = &[
    was("coherence_power", "coherence_weighting", How::Same, Refused),
    // A ratio of the cross spectrum to the root of the two autospectra, then as now.
    was(
        "max_drive_coherence",
        "most_correlation",
        How::Same,
        Refused,
    ),
    was("max_step_db", "level_step_db", How::Same, Lower(0.1, 20.0)),
    was("ridge", "damping", How::Same, Refused),
    was("resonance_sensitivity", "peak_slowing", How::Same, Refused),
    was(
        "resonance_halfwidth_oct",
        "peak_reach_oct",
        How::Same,
        OrDefault(0.05, 2.0),
    ),
    was(
        "resonance_min_gain",
        "peak_least",
        How::Same,
        Lower(0.0, 1.0),
    ),
    // The same name and meaning, a narrower range.
    was("ceiling_db", "ceiling_db", How::Same, Lower(0.0, 40.0)),
    was("broyden_gain", "learning_rate", How::Same, Refused),
    was("model_anchor", "model_share", How::Same, Refused),
    was("min_du_db", "least_change_db", How::Same, Refused),
    was("split_level", "level_apart", How::Same, Refused),
    was(
        "base_on_command",
        "corrected_drive",
        How::Toggle("commanded", "played"),
        Refused,
    ),
    // Lower: the drive played is built on where it is nearer the one asked for.
    was(
        "realize_tol_db",
        "played_tolerance_db",
        How::Same,
        Lower(0.0, 40.0),
    ),
    was("phase_steering", "turn_phases", How::Same, Refused),
    was("max_phase_step_deg", "phase_step_deg", How::Same, Refused),
    was(
        "effective_averages",
        "most_averages",
        How::ZeroIsNone,
        Lower(0.0, 1e6),
    ),
];

const INDEPENDENT: &[Was] = &[
    was(
        "solve",
        "constrained_levels",
        How::Word("nonnegative", "set_to_zero"),
        Refused,
    ),
    was(
        "solve_weighting",
        "relative_fit",
        How::Word("target", "none"),
        Refused,
    ),
];

/// Beside [`INDEPENDENT`]'s.
const NEARLY_INDEPENDENT: &[Was] = &[
    was(
        "exact_tolerance",
        "met_tolerance",
        How::Same,
        OrDefault(0.0, 1e-3),
    ),
    was("level_set", "match_level", How::Same, Refused),
    was("loop", "closed_loop", How::Word("closed", "open"), Refused),
];

fn table(law: BuiltinMimo) -> Vec<&'static Was> {
    match law {
        BuiltinMimo::BroydenCongruence => BROYDEN.iter().collect(),
        BuiltinMimo::Independent => INDEPENDENT.iter().collect(),
        BuiltinMimo::NearlyIndependent => INDEPENDENT.iter().chain(NEARLY_INDEPENDENT).collect(),
        _ => Vec::new(),
    }
}

/// `config` with the settings of its law at `law` (a JSON pointer) under the names the law
/// declares, and what a person is told of it: items of `reason` at `field`. `config` itself, and
/// nothing to tell, when it names no earlier setting.
pub(crate) fn read<'a>(
    config: &'a Value,
    law: &str,
    reason: &'static str,
    field: &str,
) -> (Cow<'a, Value>, Vec<Item>) {
    let Some((params, said)) = config.pointer(law).and_then(translated) else {
        return (Cow::Borrowed(config), Vec::new());
    };
    let mut now = config.clone();
    if let Some(l) = now.pointer_mut(law) {
        l["params"] = Value::Object(params);
    }
    let said = said
        .into_iter()
        .map(|words| Item::field(reason, field, words))
        .collect();
    (Cow::Owned(now), said)
}

/// The settings of the law choice `law` and what is said of them; `None` when none is an earlier
/// one.
fn translated(law: &Value) -> Option<(Map<String, Value>, Vec<String>)> {
    let builtin = BuiltinMimo::from_id(law.get("id")?.as_str()?)?;
    let given = law.get("params")?.as_object()?;
    let rows = table(builtin);
    let caps = builtin == BuiltinMimo::BroydenCongruence && !given.contains_key(CAP_NOW);
    let is_cap = |key: &str| caps && (key == CAP || key == CAP_DB);
    let row_of = |key: &str| {
        rows.iter()
            .find(|r| r.key == key && (r.now == key || !given.contains_key(r.now)))
    };
    let old: Vec<&str> = given
        .keys()
        .map(String::as_str)
        .filter(|k| is_cap(k) || row_of(k).is_some_and(|r| r.now != *k))
        .collect();
    if old.is_empty() {
        return None;
    }
    let manifest = builtin_mimo_manifest(builtin).law;
    let spec = |key: &str| {
        let found = manifest.params.iter().find(|p| p.key == key);
        found.expect("a setting that took another's place is declared")
    };
    let mut out = Map::new();
    let mut changed = Vec::new();
    for (key, value) in given {
        if is_cap(key) {
            continue;
        }
        let Some(row) = row_of(key) else {
            out.insert(key.clone(), value.clone());
            continue;
        };
        let to = spec(row.now);
        let (value, words) = taken(key, to, said_now(row.how, value, to), row.beyond);
        out.insert(row.now.into(), value);
        changed.extend(words);
    }
    if old.iter().any(|k| is_cap(k)) {
        let (value, words) = first_drive(given, spec(CAP_NOW));
        out.insert(CAP_NOW.into(), value);
        changed.extend(words);
    }
    let left_out = manifest
        .params
        .iter()
        .any(|p| !out.contains_key(&p.key) && !FRF_UPDATE_PARAMS.contains(&p.key.as_str()));
    let named: Vec<String> = old.iter().map(|k| format!("\"{k}\"")).collect();
    let mut said = vec![format!(
        "The law \"{}\" has been written anew since this setup was saved, and its results differ \
         from the earlier law's. Settings the setup gives by names that are not used any more: \
         {}. Each is read as the setting that took its place, with the value it had{}.{}",
        manifest.name,
        named.join(", "),
        if changed.is_empty() {
            ""
        } else {
            " unless another is given here"
        },
        if left_out {
            " A setting the setup does not give is at its present default, which may differ from \
             the earlier one."
        } else {
            ""
        },
    )];
    said.extend(changed);
    Some((out, said))
}

/// `value` as the setting that took its place says it. One the earlier setting did not take is
/// made one the present setting does not take either, for the check to refuse.
fn said_now(how: How, value: &Value, to: &ParamSpec) -> Value {
    match how {
        How::Same => value.clone(),
        How::Word(on, off) => match value.as_str() {
            Some(w) if w == on => Value::Bool(true),
            Some(w) if w == off => Value::Bool(false),
            _ => refused(value),
        },
        How::Toggle(on, off) => match value.as_bool() {
            Some(is_on) => Value::from(if is_on { on } else { off }),
            None => refused(value),
        },
        // More than the most is no more of a limit than the most: no reading has that many.
        How::ZeroIsNone => match (&to.kind, value.as_f64()) {
            (ParamKind::Number(n), Some(x)) if x == 0.0 || (n.max..=1e6).contains(&x) => {
                Value::from(n.max)
            }
            _ => value.clone(),
        },
    }
}

/// `value` as no number, toggle or choice takes it.
fn refused(value: &Value) -> Value {
    json!([value])
}

/// `value` for the setting `to`, or the number that stands for it where only the earlier setting
/// took it, with the words that say so. `key` is the name it was given by.
fn taken(key: &str, to: &ParamSpec, value: Value, beyond: Beyond) -> (Value, Option<String>) {
    let (ParamKind::Number(n), Some(x)) = (&to.kind, value.as_f64()) else {
        return (value, None);
    };
    let (Lower(low, high) | Higher(low, high) | OrDefault(low, high)) = beyond else {
        return (value, None);
    };
    if (n.min..=n.max).contains(&x) || !(low..=high).contains(&x) {
        return (value, None);
    }
    let nearest = x.clamp(n.min, n.max);
    let used = match beyond {
        Lower(..) => nearest.min(n.default),
        Higher(..) => nearest.max(n.default),
        _ => n.default,
    };
    let unit = if n.unit.is_empty() {
        String::new()
    } else {
        format!(" {}", n.unit)
    };
    let words = format!(
        "The value of \"{key}\" is {}{unit} for what is now \"{}\", which takes {} to {}{unit}. It \
         is set to {}{unit}; check it before a run.",
        shown(x),
        to.label,
        shown(n.min),
        shown(n.max),
        shown(used)
    );
    (Value::from(used), Some(words))
}

/// `x` to six digits, a small one too.
fn shown(x: f64) -> f64 {
    format!("{x:.5e}").parse().unwrap_or(x)
}

fn default_alone(to: &ParamSpec) -> (Value, Option<String>) {
    let ParamKind::Number(n) = &to.kind else {
        unreachable!("the first drive's reduction is a number")
    };
    let words = format!(
        "The setup gives \"{CAP_DB}\" without \"{CAP}\", so \"{}\" is at its present default. It is \
         set to {} {}; check it before a run.",
        to.label,
        shown(n.default),
        n.unit
    );
    (Value::from(n.default), Some(words))
}

/// The first drive's reduction from the toggle and the level it was given by.
fn first_drive(given: &Map<String, Value>, to: &ParamSpec) -> (Value, Option<String>) {
    let below = match given.get(CAP) {
        // Off: the level said nothing.
        Some(Value::Bool(false)) => return (Value::from(0.0), None),
        // A level alone did nothing either, but nobody turned the reduction off: as for any
        // setting left out, the present default, which may start the drive lower.
        None => return default_alone(to),
        Some(Value::Bool(true)) => match given.get(CAP_DB) {
            None => -CAP_DB_DEFAULT,
            Some(v) => match v.as_f64() {
                Some(x) => -x,
                None => return (refused(v), None),
            },
        },
        Some(other) => return (refused(other), None),
    };
    if below == 0.0 {
        let words = format!(
            "\"{CAP_DB}\" held the first drive to the specified total. 0 is now no reduction at \
             all, so \"{}\" is set to {LEAST_CUT_DB} dB.",
            to.label
        );
        return (Value::from(LEAST_CUT_DB), Some(words));
    }
    taken(CAP_DB, to, Value::from(below), Higher(0.0, 40.0))
}
