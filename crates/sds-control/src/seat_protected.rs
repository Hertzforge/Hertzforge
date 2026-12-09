//! The settings an agent client may not change: abort limits, drive ceilings,
//! clipping and the protections that stop a run (the review holds a person set
//! among them). An agent's configure that would change one from the module's
//! present configuration (or, with none, from the module's defaults) is refused
//! `protected_setting`, naming the fields, unless a person approved the change.
//!
//! Each module's protected members are listed by key in [`PROTECTED`]. A key is
//! protected wherever it appears in the configuration, at any depth and in every
//! row of a list, so a per-channel or per-drive limit is covered with the module's
//! own. A member the configuration leaves out takes the default given beside the
//! keys where one is known; otherwise it is taken as null, and any value set for
//! it is a change.
//!
//! No module's configuration has an interlock of its own today; the protections
//! that end a run (aborts, guards, monitors, kinematic monitors) are what the
//! lists below hold in that place.

use serde_json::Value;
use std::collections::BTreeMap;

/// One module's protected members.
pub struct Protected {
    /// The configure method.
    pub method: &'static str,
    /// The member of the params that carries the configuration.
    pub param: &'static str,
    /// The protected keys.
    pub keys: &'static [&'static str],
    /// The defaults of protected members a configuration may leave out, by path
    /// (JSON text).
    pub defaults: &'static [(&'static str, &'static str)],
}

/// The modules' protected members.
pub const PROTECTED: &[Protected] = &[
    // Random (`random::config`): the profile's and every breakpoint's abort band,
    // the drive ceiling and abort, the envelope and loop aborts, the drive clip
    // (`max_sigma`), the identification's drive ceiling (`pretest.max_vrms`), the
    // response limits and the review hold after identification.
    Protected {
        method: "random.configure",
        param: "config",
        keys: &[
            "abort_db",
            "drive_ceiling_vrms",
            "drive_abort_vrms",
            "max_lines_out",
            "max_loops_out",
            "max_sigma",
            "max_vrms",
            "limits",
            "review_after_sysid",
        ],
        defaults: &[
            ("control.drive_ceiling_vrms", "10.0"),
            ("control.max_lines_out", "10"),
            ("control.max_loops_out", "5"),
            ("control.max_sigma", "5.0"),
            ("control.pretest.max_vrms", "1.0"),
            ("control.review_after_sysid", "true"),
        ],
    },
    // MIMO Random (`mimo::setup`): each control's abort band, each drive's ceiling,
    // abort and peak (the clip), the response limits and their abort margins, the
    // degrees of freedom's bands, the identification's ceiling and its review.
    Protected {
        method: "mimo_random.setup",
        param: "setup",
        keys: &[
            "abort_db",
            "ceiling_vrms",
            "abort_vrms",
            "peak_v",
            "limits",
            "dof_bands",
            "max_vrms",
            "review",
        ],
        defaults: &[],
    },
    // Classical shock (`shock::config`): `limits` (drive ceiling and abort, peak
    // acceleration, monitors), the standard's overshoot and tolerance aborts, the
    // identification's drive ceiling and review.
    Protected {
        method: "shock.configure",
        param: "config",
        keys: &[
            "limits",
            "overshoot_abort",
            "tolerance_abort",
            "max_vpk",
            "review",
        ],
        defaults: &[],
    },
    // SRS shock (`srs::config`): `limits`, the limit channels and their bounds, the
    // envelope's abort band and abort factor, the identification's ceiling and review.
    Protected {
        method: "srs.configure",
        param: "config",
        keys: &[
            "limits",
            "limit_channels",
            "abort_db",
            "abort_factor",
            "max_vpk",
            "review",
        ],
        defaults: &[],
    },
    // MIMO Shock (`mimo_shock::config`): each drive's ceiling and abort, the
    // response limits, the control abort band and its scaling, the review.
    Protected {
        method: "mimo_shock.configure",
        param: "config",
        keys: &[
            "ceiling_vpk",
            "abort_vpk",
            "limits",
            "abort_db",
            "scaled_aborts",
            "review",
        ],
        defaults: &[],
    },
    // MIMO Sine (`mimo_sine::config`): each drive's ceiling and abort, `limits`
    // (channel limits, kinematic monitor), the control guards (law deadline, step
    // and rise caps, rotation cap, divergence time, abort ticks), the review.
    Protected {
        method: "mimo_sine.configure",
        param: "config",
        keys: &[
            "ceiling_vpk",
            "abort_vpk",
            "limits",
            "abort_ticks",
            "law_budget",
            "max_step_db",
            "max_rise_db_per_s",
            "rotation_cap_deg",
            "divergence_s",
            "review",
        ],
        defaults: &[],
    },
    // MIMO TWR (`mimo_twr::config`): `limits`, the envelope abort band and the
    // points it allows out, the identification's drive ceiling, the review.
    Protected {
        method: "mimo_twr.configure",
        param: "config",
        keys: &[
            "limits",
            "envelope_abort_frac",
            "envelope_points_out",
            "max_drive_vrms",
            "review",
        ],
        defaults: &[],
    },
    // MIMO Mixed Mode (`mimo_mixed::config`, the controller's `MimoMixedConfig`):
    // each control's abort band, each drive's ceilings, peak and aborts, the
    // identification's ceiling, the response limits, the drive clip, the gates,
    // caps and protections.
    Protected {
        method: "mimo_mixed.configure",
        param: "config",
        keys: &[
            "abort_db",
            "ceiling_vrms",
            "peak_v",
            "abort_vrms",
            "abort_vpk",
            "pretest_max_vrms",
            "limits",
            "drive_clip_sigma",
            "gates",
            "caps",
            "protections",
        ],
        defaults: &[],
    },
    // Sine (`sine::config`): `limits` (drive ceiling and abort, channel limits,
    // kinematic monitor, notching), the review.
    Protected {
        method: "sine.configure",
        param: "config",
        keys: &["limits", "review"],
        defaults: &[],
    },
    // Mixed Mode (`mixed::config`): `limits`, every abort band, the random part's
    // drive ceiling, abort, clip and envelope aborts, the law guards, the review.
    Protected {
        method: "mixed.configure",
        param: "config",
        keys: &[
            "limits",
            "abort_db",
            "drive_ceiling_vrms",
            "drive_abort_vrms",
            "max_sigma",
            "max_lines_out",
            "max_loops_out",
            "law_guards",
            "review",
        ],
        defaults: &[],
    },
    // TWR (`twr::config`): `limits` (drive ceiling, clip, rms limits, envelope
    // abort), the review.
    Protected {
        method: "twr.configure",
        param: "config",
        keys: &["limits", "review"],
        defaults: &[],
    },
    // Explorer (`explorer::config`): the drive ceiling.
    Protected {
        method: "explorer.configure",
        param: "config",
        keys: &["max_drive_vpk"],
        defaults: &[],
    },
    // Playback (`playback::config`): the drive ceiling.
    Protected {
        method: "playback.configure",
        param: "config",
        keys: &["ceiling_v"],
        defaults: &[],
    },
    // Modal Test (`modal_test::config`): the shaker's drive ceiling.
    Protected {
        method: "modal_test.configure",
        param: "config",
        keys: &["ceiling_v"],
        defaults: &[],
    },
    // Recorder (`recorder::config`): it drives nothing and has no abort, ceiling or
    // clip of its own.
    Protected {
        method: "recorder.configure",
        param: "config",
        keys: &[],
        defaults: &[],
    },
];

/// The channel table's protected member, per row: its abort limits (`channels.set`).
/// The station (`station.select`) carries none.
pub const TABLE_KEYS: &[&str] = &["abort"];

/// The protected list of a configure method, if it has one.
pub fn of(method: &str) -> Option<&'static Protected> {
    PROTECTED.iter().find(|p| p.method == method)
}

/// The protected members `new` changes from `old` (`None`: no configuration, the
/// defaults), by path.
pub fn changes(p: &Protected, old: Option<&Value>, new: &Value) -> Vec<String> {
    changed_keys(p.keys, p.defaults, old, new)
}

/// [`changes`] on any keys and defaults.
pub fn changed_keys(
    keys: &[&str],
    defaults: &[(&str, &str)],
    old: Option<&Value>,
    new: &Value,
) -> Vec<String> {
    let mut before = BTreeMap::new();
    let mut after = BTreeMap::new();
    if let Some(old) = old {
        collect(old, "", keys, &mut before);
    }
    collect(new, "", keys, &mut after);
    let default = |path: &str| {
        defaults
            .iter()
            .find(|(p, _)| *p == path)
            .and_then(|(_, v)| serde_json::from_str::<Value>(v).ok())
            .unwrap_or(Value::Null)
    };
    let mut paths: Vec<&String> = before.keys().chain(after.keys()).collect();
    paths.sort();
    paths.dedup();
    paths
        .into_iter()
        .filter(|path| {
            let a = before.get(*path).cloned().unwrap_or_else(|| default(path));
            let b = after.get(*path).cloned().unwrap_or_else(|| default(path));
            !same(&a, &b)
        })
        .cloned()
        .collect()
}

fn collect(v: &Value, path: &str, keys: &[&str], out: &mut BTreeMap<String, Value>) {
    match v {
        Value::Object(o) => {
            for (k, child) in o {
                let p = if path.is_empty() {
                    k.clone()
                } else {
                    format!("{path}.{k}")
                };
                if keys.contains(&k.as_str()) {
                    out.insert(p, child.clone());
                } else {
                    collect(child, &p, keys, out);
                }
            }
        }
        Value::Array(a) => {
            for (i, child) in a.iter().enumerate() {
                collect(child, &format!("{path}[{i}]"), keys, out);
            }
        }
        _ => {}
    }
}

/// Equal as settings: numbers by value (`10` is `10.0`).
fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x.as_f64() == y.as_f64(),
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| same(p, q))
        }
        (Value::Object(x), Value::Object(y)) => {
            x.len() == y.len() && x.iter().all(|(k, p)| y.get(k).is_some_and(|q| same(p, q)))
        }
        _ => a == b,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn every_configure_method_has_a_list_and_every_list_a_configure_method() {
        for m in crate::seat::TABLE {
            let configures = m.name.ends_with(".configure") || m.name == "mimo_random.setup";
            assert_eq!(of(m.name).is_some(), configures, "{}", m.name);
        }
        for p in PROTECTED {
            assert!(crate::seat::classify(p.method).is_some(), "{}", p.method);
        }
    }

    #[test]
    fn a_protected_member_changed_anywhere_is_named() {
        let p = of("random.configure").unwrap();
        let old = json!({"profile": {"abort_db": [6, 6], "breakpoints": [{"freq_hz": 20}]},
                         "control": {"drive_ceiling_vrms": 2.0, "damping": 4}});
        // The damping and the profile's shape are not protected.
        let same = json!({"profile": {"abort_db": [6.0, 6.0], "breakpoints": [{"freq_hz": 40}]},
                          "control": {"drive_ceiling_vrms": 2, "damping": 8}});
        assert!(changes(p, Some(&old), &same).is_empty());
        let wider = json!({"profile": {"abort_db": [6, 6],
                                       "breakpoints": [{"freq_hz": 20, "abort_db": [9, 9]}]},
                           "control": {"drive_ceiling_vrms": 5.0}});
        assert_eq!(
            changes(p, Some(&old), &wider),
            vec![
                "control.drive_ceiling_vrms",
                "profile.breakpoints[0].abort_db"
            ]
        );
        // Left out, a member is the old one's to lose.
        let dropped = json!({"profile": {"abort_db": [6, 6]}, "control": {}});
        assert_eq!(
            changes(p, Some(&old), &dropped),
            vec!["control.drive_ceiling_vrms"]
        );
    }

    #[test]
    fn with_no_configuration_the_defaults_are_the_baseline() {
        let p = of("random.configure").unwrap();
        let at_default = json!({"control": {"drive_ceiling_vrms": 10, "max_sigma": 5}});
        assert!(changes(p, None, &at_default).is_empty());
        let raised = json!({"control": {"drive_ceiling_vrms": 20}});
        assert_eq!(
            changes(p, None, &raised),
            vec!["control.drive_ceiling_vrms"]
        );
        let unclipped = json!({"control": {"max_sigma": null}});
        assert_eq!(changes(p, None, &unclipped), vec!["control.max_sigma"]);
        // A member with no known default may only be left out.
        let s = of("shock.configure").unwrap();
        let limits = json!({"limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 6}});
        assert_eq!(changes(s, None, &limits), vec!["limits"]);
    }
}
