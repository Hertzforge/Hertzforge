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

/// The modules' protected members, each with why it is protected. A key in the
/// family of protections (aborts, ceilings, clips, limits, divergence, budgets,
/// misses, caps, monitors, reviews) is listed wherever the module's configuration
/// has one; `tests/agent_seat_protected.rs` changes one per module as an agent.
pub const PROTECTED: &[Protected] = &[
    // Random (`random::config`).
    Protected {
        method: "random.configure",
        param: "config",
        keys: &[
            "alarms_off_db",      // the levels whose alarms are switched off
            "aborts_off_db",      // the levels whose aborts are switched off
            "abort_db",           // the profile's and each breakpoint's abort band
            "drive_ceiling_vrms", // the drive ceiling
            "drive_abort_vrms",   // the drive abort
            "max_lines_out",      // the envelope abort: lines allowed outside the abort band
            "max_loops_out",      // the loop abort: loops allowed out before the run stops
            "max_sigma",          // the drive clip, in sigma
            "max_vrms",           // the identification's drive ceiling (`pretest.max_vrms`)
            "limits",             // the response limits
            "review_after_sysid", // the review hold after identification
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
    // MIMO Random (`mimo::setup`).
    Protected {
        method: "mimo_random.setup",
        param: "setup",
        keys: &[
            "alarms_off_db",          // the levels whose alarms are switched off
            "aborts_off_db",          // the levels whose aborts are switched off
            "abort_db",               // each control's abort band
            "abort_margin_db",        // each response limit's abort margin
            "ceiling_vrms",           // each drive's ceiling
            "abort_vrms",             // each drive's abort
            "peak_v",                 // each drive's peak, the clip
            "limits",                 // the response limits
            "virtual_limits",         // the limits on combinations of the controls
            "reference_limits",       // the limited motions beside the reference
            "dof_bands",              // the degrees of freedom's bands
            "max_vrms",               // the identification's drive ceiling
            "condition_limit",        // the identification's gate on the plant's condition
            "max_loops_out",          // the divergence abort (`protections.divergence_loops`)
            "max_lines_out", // the envelope abort: lines (or bands) allowed outside the abort band
            "max_lines_out_percent", // the same, as a percent of those judged
            "abort_on",      // whether the envelope abort judges lines or bands
            "abort_bands_per_octave", // the bands the envelope abort judges on
            "cap_up_db",     // the cap on each loop's drive rise
            "cap_down_db",   // the cap on each loop's drive fall
            "law_budget",    // the law's time budget, past which the run stops
            "law_misses",    // the law misses allowed before the run stops
            "review",        // the review holds
        ],
        defaults: &[
            ("control.max_loops_out", "5"),
            ("control.max_lines_out_percent", "10.0"),
            ("control.abort_on", "\"lines\""),
            ("identification.condition_limit", "1000.0"),
        ],
    },
    // Classical shock (`shock::config`).
    Protected {
        method: "shock.configure",
        param: "config",
        keys: &[
            "alarms_off_db",     // the levels whose alarms are switched off
            "aborts_off_db",     // the levels whose aborts are switched off
            "limits",            // drive ceiling and abort, peak acceleration, monitors
            "drive_vpk_ceiling", // the drive ceiling
            "drive_vpk_abort",   // the drive abort
            "peak_ceiling",      // the response peak ceiling
            "monitors",          // the monitor channels' aborts
            "overshoot_abort",   // the standard's overshoot abort
            "tolerance_abort",   // the standard's tolerance abort
            "max_vpk",           // the identification's drive ceiling
            "divergence_pulses", // the divergence abort
            "first_drive_ratio", // the first pulse's drive, against the prediction
            "max_db_per_pulse",  // the cap on each pulse's level step
            "max_bin_rise_db",   // the cap on each bin's drive rise
            "max_peak_rise_db",  // the cap on the drive peak's rise
            "law_budget",        // the law's time budget
            "call_budget_s",     // the law call's time budget
            "law_misses",        // the law misses allowed
            "review",            // the review holds
        ],
        defaults: &[],
    },
    // SRS shock (`srs::config`).
    Protected {
        method: "srs.configure",
        param: "config",
        keys: &[
            "alarms_off_db",        // the levels whose alarms are switched off
            "aborts_off_db",        // the levels whose aborts are switched off
            "limits",               // drive ceiling and abort, monitors
            "limit_channels",       // the limit channels and their bounds
            "drive_vpk_ceiling",    // the drive ceiling
            "drive_vpk_abort",      // the drive abort
            "peak_ceiling",         // the response peak ceiling
            "monitors",             // the monitor channels' aborts
            "abort_db",             // the envelope's abort band
            "abort_factor",         // the abort factor
            "headroom_db",          // the drive headroom
            "max_vpk",              // the identification's drive ceiling
            "max_db_per_pulse",     // the cap on each pulse's level step
            "max_gain_db_per_iter", // the cap on each iteration's gain change
            "max_gain_rise_db",     // the cap on the gain's rise
            "law_budget",           // the law's time budget
            "call_budget_s",        // the law call's time budget
            "law_misses",           // the law misses allowed
            "review",               // the review holds
        ],
        defaults: &[],
    },
    // MIMO Shock (`mimo_shock::config`).
    Protected {
        method: "mimo_shock.configure",
        param: "config",
        keys: &[
            "alarms_off_db",          // the levels whose alarms are switched off
            "aborts_off_db",          // the levels whose aborts are switched off
            "ceiling_vpk",            // each drive's ceiling
            "abort_vpk",              // each drive's abort
            "abort_peak",             // each control's peak abort
            "limits",                 // the response limits
            "abort_db",               // the control abort band
            "scaled_aborts",          // the abort band's scaling with level
            "max_displacement_in",    // the displacement limit
            "max_velocity_ips",       // the velocity limit
            "divergence_pulses",      // the divergence abort: pulses allowed to grow
            "divergence_drive_ratio", // the divergence abort's drive ratio
            "first_drive_ratio",      // the first pulse's drive, against the prediction
            "max_growth_db",          // the cap on each pulse's drive growth
            "max_band_growth_db",     // the cap on each band's drive growth
            "law_budget",             // the law's time budget
            "call_budget_s",          // the law call's time budget
            "seed_budget_s",          // the seed law's time budget
            "law_misses",             // the law misses allowed
            "review",                 // the review holds
        ],
        defaults: &[],
    },
    // MIMO Sine (`mimo_sine::config`).
    Protected {
        method: "mimo_sine.configure",
        param: "config",
        keys: &[
            "alarms_off_db",     // the levels whose alarms are switched off
            "aborts_off_db",     // the levels whose aborts are switched off
            "ceiling_vpk",       // each drive's ceiling
            "abort_vpk",         // each drive's abort
            "limits",            // channel limits and the kinematic monitor
            "kinematic_monitor", // the kinematic monitor
            "abort_ticks",       // the ticks out of tolerance before the abort
            "law_budget",        // the law's deadline
            "call_budget_s",     // the law call's time budget
            "law_misses",        // the law misses allowed
            "max_step_db",       // the cap on each tick's drive step
            "max_rise_db_per_s", // the cap on the drive's rise rate
            "rotation_cap_deg",  // the cap on the drive phase's rotation
            "divergence_s",      // the divergence abort's time
            "max_hold_s",        // the longest hold before the run stops
            "safe_stop_s",       // the safe stop's ramp
            "safe_stop_budget",  // the safe stop's time budget
            "review",            // the review holds
        ],
        defaults: &[],
    },
    // MIMO TWR (`mimo_twr::config`).
    Protected {
        method: "mimo_twr.configure",
        param: "config",
        keys: &[
            "alarms_off_db",        // the levels whose alarms are switched off
            "aborts_off_db",        // the levels whose aborts are switched off
            "limits",               // the response limits
            "envelope_abort_frac",  // the envelope abort band
            "envelope_points_out",  // the points the envelope abort allows out
            "max_drive_vrms",       // the identification's drive ceiling
            "divergence_plays",     // the divergence abort: plays allowed to grow
            "first_drive_ratio",    // the first play's drive, against the prediction
            "max_line_rise_db",     // the cap on each line's drive rise
            "max_peak_rise_db",     // the cap on the drive peak's rise
            "max_plays_per_rung",   // the plays allowed at each level
            "end_on_repeat_miss",   // the stop on a repeated miss
            "unseen_peak_stop_pct", // the stop on a peak the identification did not see
            "law_misses",           // the law misses allowed
            "review",               // the review holds
        ],
        defaults: &[],
    },
    // MIMO Mixed Mode (`mimo_mixed::config`, `MimoMixedConfig`).
    Protected {
        method: "mimo_mixed.configure",
        param: "config",
        keys: &[
            "alarms_off_db",    // the levels whose alarms are switched off
            "aborts_off_db",    // the levels whose aborts are switched off
            "abort_db",         // each control's abort band
            "ceiling_vrms",     // each drive's rms ceiling
            "peak_v",           // each drive's peak, the clip
            "abort_vrms",       // each drive's rms abort
            "abort_vpk",        // each drive's peak abort
            "pretest_max_vrms", // the identification's drive ceiling
            "limits",           // the response limits
            "drive_clip_sigma", // the drive clip, in sigma
            "gates",            // the identification's gates
            "caps",             // the drive change caps
            "protections",      // the protections: divergence, law guards
            "max_loops_out",    // the divergence abort
            "law_budget",       // the law's time budget
            "law_misses",       // the law misses allowed
        ],
        defaults: &[],
    },
    // Sine (`sine::config`).
    Protected {
        method: "sine.configure",
        param: "config",
        keys: &[
            "alarms_off_db",     // the levels whose alarms are switched off
            "aborts_off_db",     // the levels whose aborts are switched off
            "limits", // drive ceiling and abort, channel limits, kinematic monitor, notching
            "drive_vpk_ceiling", // the drive ceiling
            "drive_vpk_abort", // the drive abort
            "kinematic_monitor", // the kinematic monitor
            "divergence_s", // the divergence abort's time
            "max_step_db", // the cap on each tick's drive step
            "max_rise_db_per_s", // the cap on the drive's rise rate
            "max_rate_db_per_s", // the cap on the level's rate
            "law_budget", // the law's deadline
            "call_budget_s", // the law call's time budget
            "law_misses", // the law misses allowed
            "safe_stop_s", // the safe stop's ramp
            "safe_stop_budget", // the safe stop's time budget
            "review", // the review holds
        ],
        defaults: &[],
    },
    // Mixed Mode (`mixed::config`).
    Protected {
        method: "mixed.configure",
        param: "config",
        keys: &[
            "alarms_off_db",      // the levels whose alarms are switched off
            "aborts_off_db",      // the levels whose aborts are switched off
            "limits",             // the response limits
            "limit_profiles",     // the limit profiles
            "abort_db",           // every abort band
            "drive_ceiling_vrms", // the random part's drive ceiling
            "drive_abort_vrms",   // the random part's drive abort
            "drive_vpk_ceiling",  // the peak drive ceiling
            "drive_vpk_abort",    // the peak drive abort
            "max_sigma",          // the drive clip, in sigma
            "drive_clip_sigma",   // the drive clip, in sigma
            "max_vrms",           // the identification's drive ceiling
            "max_lines_out",      // the envelope abort
            "max_loops_out",      // the loop abort
            "kinematic_monitor",  // the kinematic monitor
            "divergence_s",       // the divergence abort's time
            "max_step_db",        // the cap on each tick's drive step
            "max_rise_db_per_s",  // the cap on the drive's rise rate
            "max_change_db",      // the cap on each loop's drive change
            "law_guards",         // the law guards
            "law_budget",         // the law's time budget
            "call_budget_s",      // the law call's time budget
            "law_misses",         // the law misses allowed
            "review_after_sysid", // the review hold after identification
            "review",             // the review holds
        ],
        defaults: &[],
    },
    // TWR (`twr::config`).
    Protected {
        method: "twr.configure",
        param: "config",
        keys: &[
            "alarms_off_db",        // the levels whose alarms are switched off
            "aborts_off_db",        // the levels whose aborts are switched off
            "limits",               // drive ceiling, clip, rms limits, envelope abort
            "drive_vpk_ceiling",    // the drive ceiling
            "drive_clip_vpk",       // the drive clip
            "drive_vrms_limit",     // the drive rms limit
            "response_rms_limit",   // the response rms limit
            "envelope_abort_frac",  // the envelope abort band
            "divergence_plays",     // the divergence abort: plays allowed to grow
            "divergence_rise_frac", // the divergence abort's rise
            "first_drive_ratio",    // the first play's drive, against the prediction
            "max_bin_rise_db",      // the cap on each bin's drive rise
            "max_peak_rise_db",     // the cap on the drive peak's rise
            "max_db_per_iter",      // the cap on each iteration's change
            "law_budget",           // the law's time budget
            "call_budget_s",        // the law call's time budget
            "law_misses",           // the law misses allowed
            "review",               // the review holds
            "gate_pct",             // the level gate: the rms error a level must reach
            "on_gate_fail",         // what a level that misses its gate does (stop or go on)
        ],
        defaults: &[],
    },
    // Explorer (`explorer::config`).
    Protected {
        method: "explorer.configure",
        param: "config",
        keys: &[
            "max_drive_vpk",         // the drive ceiling
            "sweep_max_oct_per_min", // the cap on the sweep's rate
            "safe_stop_budget",      // the safe stop's time budget
            // The drive slew: it sets the controlled stop's time (`stop_s`, 40 dB at
            // this slew). `stop_s` and `stop_wait_s` are figures the service derives
            // from it and its own stop wait, not inputs.
            "drive_db_per_s",
        ],
        defaults: &[],
    },
    // Playback (`playback::config`).
    Protected {
        method: "playback.configure",
        param: "config",
        keys: &[
            "ceiling_v", // the drive ceiling
        ],
        defaults: &[],
    },
    // Modal Test (`modal_test::config`).
    Protected {
        method: "modal_test.configure",
        param: "config",
        keys: &[
            "ceiling_v", // the shaker's drive ceiling
            "range_v",   // the input range, past which a reading clips
        ],
        defaults: &[],
    },
    // Model Finder (`model_finder::config`). The protections are not in it.
    Protected {
        method: "model_finder.configure",
        param: "config",
        keys: &[
            "ceiling_vrms",        // the drive ceiling
            "abort_vrms",          // the drive abort
            "peak_v",              // the clip
            "limits",              // the response limits
            "ceiling_percent",     // the climb's ceiling
            "growth_cap_db",       // how fast one line of the drive may grow
            "gauge_drop_db",       // how far a gauge may fall before the climb stops
            "limit_gauge_drop_db", // the same by its older name
            "exposure_budget_s",   // the exposure the run may put on the article
        ],
        defaults: &[
            ("levels.ceiling_percent", "75"),
            ("levels.growth_cap_db", "3"),
            ("levels.gauge_drop_db", "10"),
            ("levels.limit_gauge_drop_db", "10"),
        ],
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

/// The channel table's protected members, per row (`channels.set`): what scales a
/// reading, what bounds or clips it, and what decides which channel controls or
/// aborts. A row added or removed is a change too. The station is a person's
/// choice (`station.select` is person-only).
pub const TABLE_KEYS: &[&str] = &[
    "enabled",               // whether the row is read, controlled or monitored at all
    "interface",             // the input's coupling and bias, which shape the reading
    "units",                 // the engineering unit the limits are read in
    "sensitivity_mv_per_eu", // scales every reading
    "range_max",             // the full-scale range: the reading clips past it
    "polarity",              // the reading's sign
    "role",                  // control, monitor, limit or drive
    "control_group",         // which readings are averaged for control
    "abort",                 // the row's abort limits
    "physical",              // which front-end channel the row reads
];

/// The protected members a channel table change makes, by path: rows are named by
/// their position, in `after` for a row sent (as table.rs names a row), in `before`
/// for a row removed, and matched by their `index`. A row added or removed is named
/// whole (`channels[2]`).
pub fn table_changes(before: &[Value], after: &[Value]) -> Vec<String> {
    let same = |a: &Value, b: &Value| a.get("index") == b.get("index");
    let mut fields = Vec::new();
    for (at, row) in after.iter().enumerate() {
        match before.iter().find(|b| same(b, row)) {
            None => fields.push(format!("channels[{at}]")),
            Some(old) => fields.extend(
                TABLE_KEYS
                    .iter()
                    .filter(|k| old.get(**k) != row.get(**k))
                    .map(|k| format!("channels[{at}].{k}")),
            ),
        }
    }
    for (at, row) in before.iter().enumerate() {
        if !after.iter().any(|a| same(a, row)) {
            fields.push(format!("channels[{at}]"));
        }
    }
    fields
}

/// The member of `setup` at a path as [`changes`] names it (`limits`, `profile.abort_db`,
/// `channels.drives[1].ceiling_vrms`), if it has one.
pub fn at<'a>(setup: &'a Value, path: &str) -> Option<&'a Value> {
    path.split('.').try_fold(setup, |v, part| {
        let mut keys = part.split('[');
        let named = keys.next().filter(|k| !k.is_empty());
        let v = match named {
            Some(k) => v.get(k)?,
            None => v,
        };
        keys.try_fold(v, |v, i| v.get(i.strip_suffix(']')?.parse::<usize>().ok()?))
    })
}

/// A list whose rows other protected members read by position: moving its rows changes
/// what those members protect while their own text stays the same.
pub struct ReadByPosition {
    /// The configure method.
    pub method: &'static str,
    /// The list, by its path in the configuration, and the member that says which
    /// channel a row is.
    pub list: [&'static str; 2],
    pub key: &'static str,
    /// The protected members beside the list that read it.
    pub readers: &'static [&'static str],
}

/// While one of the readers is in force, the list's channels are protected with it.
pub const READ_BY_POSITION: &[ReadByPosition] = &[
    // A virtual limit has one weight per control, in the controls' order.
    ReadByPosition {
        method: "mimo_random.setup",
        list: ["channels", "controls"],
        key: "channel",
        readers: &["virtual_limits", "reference_limits"],
    },
];

/// The channels of a list that a protected member of `setup` reads by position, in their
/// order; none when no such member is in force.
fn read_channels<'a>(l: &ReadByPosition, setup: &'a Value) -> Vec<&'a Value> {
    let beside = &setup[l.list[0]];
    let in_force = l.readers.iter().any(|r| match &beside[*r] {
        Value::Null => false,
        Value::Array(a) => !a.is_empty(),
        _ => true,
    });
    match &beside[l.list[1]] {
        Value::Array(rows) if in_force => rows.iter().map(|r| &r[l.key]).collect(),
        _ => Vec::new(),
    }
}

/// The rows of a list read by position that `new` moves, re-points or removes, by path.
fn moved_rows(p: &Protected, old: &Value, new: &Value) -> Vec<String> {
    let mut fields = Vec::new();
    for l in READ_BY_POSITION.iter().filter(|l| l.method == p.method) {
        let [of, list] = l.list;
        for (k, channel) in read_channels(l, old).into_iter().enumerate() {
            if !same(channel, &new[of][list][k][l.key]) {
                fields.push(format!("{of}.{list}[{k}].{}", l.key));
            }
        }
    }
    fields
}

/// A row's names: its words, and the node and direction it is also known by.
const NAME_KEYS: &[&[&str]] = &[
    &["description"],
    &["analysis", "node"],
    &["analysis", "direction"],
];

/// The names a channel table change gives other than they were to the channels a
/// protected member of `setup` (of `method`) reads, by path as [`table_changes`] has
/// them. A reference's limited motions find their channels by these names.
pub fn renamed(method: &str, setup: &Value, before: &[Value], after: &[Value]) -> Vec<String> {
    let read: Vec<&Value> = READ_BY_POSITION
        .iter()
        .filter(|l| l.method == method)
        .flat_map(|l| read_channels(l, setup))
        .collect();
    let mut fields = Vec::new();
    for (at, row) in after.iter().enumerate() {
        if !read.iter().any(|c| same(c, &row["index"])) {
            continue;
        }
        let Some(old) = before.iter().find(|b| b["index"] == row["index"]) else {
            continue;
        };
        for path in NAME_KEYS {
            let name = |r: &Value| path.iter().fold(r.clone(), |v, k| v[*k].clone());
            if name(old) != name(row) {
                fields.push(format!("channels[{at}].{}", path.join(".")));
            }
        }
    }
    fields
}

/// The members that name a file or folder, read or written, wherever they appear in
/// an agent's params (at any depth, a string or a list of strings). Each must resolve
/// inside the service's data root or records root: absolute, no `..`, and every
/// symlink along it followed, a dangling one too (so a link out of the root is out,
/// even to a file not yet written), or the call is refused `path_outside_data_root`. A person's calls are not checked.
/// An import's errors echo what it read, so reading counts as much as writing.
pub const PATH_KEYS: &[&str] = &["path", "folder", "pair_path"];

/// The folders and files directly under the data root that hold what a person did or
/// set at this station, and what each is: none is an agent's to name, to read or to
/// write (`station_folder`). The analysis service's list (`KEPT` in
/// `src/hertzforge/service/agent_paths.py`), held to it by `tests/interface.rs`.
pub const KEPT: &[(&str, &str)] = &[
    ("station", "where this station records what a person saved"),
    ("recovery", "where work not saved yet is kept"),
    ("recipes", "where this station keeps its own recipes"),
    (
        "report_templates",
        "where this station keeps its own report templates",
    ),
    (
        "calibration",
        "where this station's calibration records are kept",
    ),
    (
        "calibration_policy.json",
        "the calibration policy of this station",
    ),
    ("sensors", "where this station's sensor library is kept"),
    ("channel_table.json", "the channel table of this station"),
    (
        "laws",
        "where the control laws installed at this station are kept",
    ),
    (
        "model_holds",
        "where this station's register of holds on stored models is kept",
    ),
];

/// The words an agent's call that names one of [`KEPT`] is refused with.
pub const KEPT_REFUSED: &str = "An agent client may not name what a person keeps at this station";

/// How the name of a recovery copy ends; one may lie beside the file it is a copy of.
pub const RECOVERY_SUFFIX: &str = ".recovery.hforge";

/// Methods that change what a run starts from without a configure, so they void
/// every approval (schema/PROTOCOL.md, "Approvals"): the method, and the parameter
/// it must carry (not null) to do so, if any. One line per method on why.
pub const RUN_INPUTS: &[(&str, Option<&str>)] = &[
    // The identification a MIMO run starts from, loaded from a file.
    ("mimo_random.identification.load", None),
    ("mimo_mixed.identification.load", None),
    // The stored model a run starts from, loaded from a folder.
    ("random.model.load", None),
    ("mixed.model.load", None),
    ("twr.model.load", None),
    ("mimo_random.model.load", None),
    // The reference a TWR run's setup names, written into the store.
    ("twr.reference.import", None),
    ("mimo_twr.reference.import", None),
    // A law a setup names by its id, brought into the catalog.
    ("laws.import", None),
    ("laws.check", Some("path")),
    // What a person changed on a configured Model Finder run.
    ("model_finder.set_ceiling", None),
    ("model_finder.set_protection", None),
    // A restored channel table (its revision changes as well).
    ("channels.apply", None),
];

/// Whether a call is taken under the seat's lock, one at a time with the others
/// that change what a run starts from or drive it: every class but read, plan, note
/// and stop, and a plan that changes a run's inputs or is a person's only in its form
/// (`laws.check` with `path`). Never the seat's own verbs (take-back, claim,
/// approvals) and never what stops or resets a run (`*.reset`, `sim.stop`).
pub fn serialized(method: &str, params: &serde_json::Map<String, Value>) -> bool {
    use crate::seat::{self, Class};
    let Some(m) = seat::classify(method) else {
        return false;
    };
    let class = seat::call_class(m, params);
    if matches!(class, Class::Stop | Class::Seat)
        || method.ends_with(".reset")
        || method == "sim.stop"
        // A series' own calls take the lock one by one, and it orders its acts itself.
        || method.starts_with("series.")
    {
        return false;
    }
    let person_form = seat::PERSON_PARAMS
        .iter()
        .any(|(pm, p)| *pm == method && params.get(*p).is_some_and(|v| !v.is_null()));
    if changes_run_inputs(method, params) || person_form {
        return true;
    }
    !matches!(class, Class::Read | Class::Note | Class::Plan)
}

/// Whether this call changes a run's inputs without a configure.
pub fn changes_run_inputs(method: &str, params: &serde_json::Map<String, Value>) -> bool {
    RUN_INPUTS
        .iter()
        .any(|(m, p)| *m == method && p.is_none_or(|p| params.get(p).is_some_and(|v| !v.is_null())))
}

/// Where those members are, method by method, from reading every handler that
/// takes one (for the reader and for `tests/agent_seat_fixes.rs`, which sends each).
pub const PATH_FORMS: &[(&str, &str)] = &[
    ("laws.import", "path"),                           // the law file copied in
    ("laws.check", "path"),                            // imports the file first, every route
    ("mimo_random.identification.save", "path"),       // writes the set
    ("mimo_random.identification.load", "path"),       // reads the set
    ("random.model.store", "path"),                    // writes the model
    ("random.model.load", "path"),                     // reads the model
    ("random.model.preview", "path"),                  // reads the model and its ledger
    ("mixed.model.store", "path"),                     // writes the model
    ("mixed.model.load", "path"),                      // reads the model
    ("mixed.model.preview", "path"),                   // reads the model and its ledger
    ("twr.model.store", "path"),                       // writes the model
    ("twr.model.load", "path"),                        // reads the model
    ("twr.model.preview", "path"),                     // reads the model and its ledger
    ("mimo_random.model.store", "path"),               // writes the model
    ("mimo_random.model.load", "path"),                // reads the model
    ("mimo_random.model.preview", "path"),             // reads the model and its ledger
    ("mimo_mixed.identification.save", "path"),        // writes the set
    ("mimo_mixed.identification.load", "path"),        // reads the set
    ("mimo_random.reference.import", "path"),          // the reference file, and `pair_path`
    ("mimo_random.reference.validate", "path"),        // the reference file
    ("mimo_mixed.reference.import", "path"),           // the reference file, and `pair_path`
    ("mimo_mixed.reference.validate", "path"),         // the reference file
    ("mimo_random.setup", "setup.reference.path"),     // a file reference
    ("mimo_mixed.configure", "config.reference.path"), // a file reference
    ("model_finder.configure", "config.series.reference.path"), // each test's file reference
    ("srs.target.import", "path"),                     // the target file
    ("srs.table.import", "path"),                      // the table file
    ("sine.profile.import", "path"),                   // the profile file
    ("sine.profile.validate", "path"),                 // the profile file
    ("twr.reference.import", "path"),                  // the reference file
    ("twr.configure", "config.reference.path"),        // the reference's file
    ("mimo_twr.reference.import", "path"),             // the reference folder
    ("playback.configure", "config.folder"),           // the recording played back
];

/// Every member of `params` named in [`PATH_KEYS`], by path, with its value(s).
pub fn path_values(params: &Value) -> Vec<(String, String)> {
    fn walk(v: &Value, at: &str, out: &mut Vec<(String, String)>) {
        match v {
            Value::Object(m) => {
                for (k, x) in m {
                    let here = if at.is_empty() {
                        k.clone()
                    } else {
                        format!("{at}.{k}")
                    };
                    if PATH_KEYS.contains(&k.as_str()) {
                        match x {
                            Value::String(s) => out.push((here.clone(), s.clone())),
                            Value::Array(a) => out.extend(
                                a.iter()
                                    .filter_map(Value::as_str)
                                    .map(|s| (here.clone(), s.to_owned())),
                            ),
                            _ => {}
                        }
                    }
                    walk(x, &here, out);
                }
            }
            Value::Array(a) => {
                for (i, x) in a.iter().enumerate() {
                    walk(x, &format!("{at}[{i}]"), out);
                }
            }
            _ => {}
        }
    }
    let mut out = Vec::new();
    walk(params, "", &mut out);
    out
}

/// `path` resolves inside one of `roots`, as it is given and as a request that drops
/// the spaces after it reads it: absolute, no `..` part, and where it lands once every symlink along it is followed (each part looked at with
/// `symlink_metadata`, a link's target read with `read_link`, a dangling link
/// followed to where it points, so a save cannot create a file outside) lies under a
/// canonicalized root.
pub fn inside_roots(path: &std::path::Path, roots: &[std::path::PathBuf]) -> bool {
    use std::path::Component;
    if !path.is_absolute() || path.components().any(|c| matches!(c, Component::ParentDir)) {
        return false;
    }
    if let Some(given) = path.to_str().filter(|p| p.trim_end() != *p) {
        if !inside_roots(std::path::Path::new(given.trim_end()), roots) {
            return false;
        }
    }
    let Some(real) = resolved(path).map(|p| canonical(&p)) else {
        return false;
    };
    roots
        .iter()
        .filter_map(|r| r.canonicalize().ok())
        .any(|r| real.starts_with(r))
}

/// What of a person's at this station `path` lands in, once resolved as
/// [`inside_roots`] resolves it: one of [`KEPT`] under `data_root`, or under the
/// folder a simulating service keeps the same names in there, or anything inside
/// one; or a recovery copy, wherever it lies. Names compare in any case of letters,
/// since a disk may take them alike, and so with dots or spaces after a name: some disks
/// drop them, and a request may drop them from the path it is given. In words that
/// follow "is".
pub fn kept(path: &std::path::Path, data_root: &std::path::Path) -> Option<String> {
    // Upper case first: a letter with no lower case of its own (a long s, a ligature)
    // becomes the plain letters a disk that ignores case takes it for.
    let folded = |name: &std::ffi::OsStr| {
        let name = name.to_string_lossy().to_uppercase().to_lowercase();
        let bare = name.trim_end_matches(|c: char| c == '.' || c.is_whitespace());
        bare.to_owned()
    };
    let real = canonical(&resolved(path)?);
    let root = data_root.canonicalize().ok();
    if let Some(inside) = root.and_then(|r| real.strip_prefix(r).ok()) {
        let mut parts = inside.iter().map(folded).peekable();
        parts.next_if(|p| p == crate::SIMULATE_DATA_DIR);
        if let Some((_, what)) = parts
            .next()
            .and_then(|p| KEPT.iter().find(|(name, _)| *name == p))
        {
            return Some(match what.starts_with("where") {
                true => format!("in the folder {what}"),
                false => (*what).to_owned(),
            });
        }
    }
    real.file_name()
        .is_some_and(|n| folded(n).ends_with(RECOVERY_SUFFIX))
        .then(|| "a copy of work not saved yet".to_owned())
}

/// `path` (its symlinks already followed) in the form the roots are compared in:
/// its longest existing part canonicalized, the parts not yet written appended as
/// they are. So a path and a root that name one folder in different spellings (a
/// Windows 8.3 short name or `\\?\` prefix, another case where the file system
/// ignores case) compare equal, part by part.
fn canonical(path: &std::path::Path) -> std::path::PathBuf {
    let mut head = path;
    let mut tail = Vec::new();
    loop {
        if let Ok(mut c) = head.canonicalize() {
            for part in tail.iter().rev() {
                c.push(part);
            }
            return c;
        }
        match (head.parent(), head.file_name()) {
            (Some(parent), Some(name)) => {
                tail.push(name);
                head = parent;
            }
            _ => return path.to_path_buf(),
        }
    }
}

/// Where an absolute `path` lands: every symlink part followed, existing or not;
/// parts past the last existing one taken as they are. `None` for a link loop.
fn resolved(path: &std::path::Path) -> Option<std::path::PathBuf> {
    use std::collections::VecDeque;
    use std::ffi::OsString;
    use std::path::{Component, PathBuf};
    let mut out = PathBuf::new();
    let mut parts: VecDeque<OsString> = VecDeque::new();
    let push_front = |parts: &mut VecDeque<OsString>, p: &std::path::Path, out: &mut PathBuf| {
        let mut front = Vec::new();
        for c in p.components() {
            match c {
                Component::Prefix(x) => {
                    *out = PathBuf::from(x.as_os_str());
                    front.clear();
                }
                Component::RootDir => {
                    out.push(std::path::MAIN_SEPARATOR_STR);
                    front.clear();
                }
                Component::CurDir => {}
                Component::ParentDir => front.push(OsString::from("..")),
                Component::Normal(n) => front.push(n.to_owned()),
            }
        }
        for f in front.into_iter().rev() {
            parts.push_front(f);
        }
    };
    push_front(&mut parts, path, &mut out);
    let mut hops = 0;
    while let Some(part) = parts.pop_front() {
        if part == ".." {
            out.pop();
            continue;
        }
        let next = out.join(&part);
        match std::fs::symlink_metadata(&next) {
            Ok(m) if m.file_type().is_symlink() => {
                hops += 1;
                if hops > 40 {
                    return None;
                }
                let target = std::fs::read_link(&next).ok()?;
                // A relative target is taken from the link's folder (`out`); an
                // absolute one starts over from its root.
                push_front(&mut parts, &target, &mut out);
            }
            _ => out = next,
        }
    }
    Some(out)
}

/// The pre-run checks member of a setup's answer: its warnings and validation, or
/// null.
pub fn checks_of(answer: &Value) -> Value {
    let mut m = serde_json::Map::new();
    for k in ["warnings", "validation", "checks"] {
        if let Some(v) = answer.get(k).filter(|v| !v.is_null()) {
            m.insert(k.into(), v.clone());
        }
    }
    if m.is_empty() {
        Value::Null
    } else {
        Value::Object(m)
    }
}

/// The protected list of a configure method, if it has one.
pub fn of(method: &str) -> Option<&'static Protected> {
    PROTECTED.iter().find(|p| p.method == method)
}

/// The setup method of a module (`random` -> `random.configure`), if it has one.
pub fn of_module(module: &str) -> Option<&'static Protected> {
    PROTECTED
        .iter()
        .find(|p| p.method.split('.').next() == Some(module))
}

/// The protected members `new` changes from `old` (`None`: no configuration, the
/// defaults), by path, then the rows a protected member reads by position
/// ([`READ_BY_POSITION`]).
pub fn changes(p: &Protected, old: Option<&Value>, new: &Value) -> Vec<String> {
    let mut fields = changed_keys(p.keys, p.defaults, old, new);
    if let Some(old) = old {
        fields.extend(moved_rows(p, old, new));
    }
    fields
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
            // A calibration's configure carries no protection to loosen: its drive
            // is set by the procedure's plan, not by the setup, and the person
            // acknowledges every run before it drives (`calibrate.acknowledge`,
            // `calibrate.sensor.acknowledge`).
            let configures = (m.name.ends_with(".configure")
                && m.name != "calibrate.configure"
                && m.name != "calibrate.sensor.configure")
                || m.name == "mimo_random.setup";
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

    /// A virtual limit's weights go to the controls by position, so the same text over
    /// other controls is another limit.
    /// In every test with a schedule: neither switched on nor off, whatever was there before.
    #[test]
    fn the_levels_switched_off_are_a_persons_to_change() {
        let mut modules = 0;
        for p in PROTECTED {
            let part = match p.method {
                "mimo_twr.configure" => "ladder",
                m if p.keys.contains(&"aborts_off_db") => {
                    assert!(crate::seat::classify(m).is_some());
                    "schedule"
                }
                _ => continue,
            };
            modules += 1;
            for key in ["alarms_off_db", "aborts_off_db"] {
                if p.method == "mimo_shock.configure" && key == "alarms_off_db" {
                    continue; // it judges no alarms against its control
                }
                let with = |v: Value| json!({ part: { key: v } });
                let named = vec![format!("{part}.{key}")];
                let on = json!({ part: {} });
                let off = with(json!([-12]));
                assert_eq!(changes(p, Some(&on), &off), named, "{}", p.method);
                assert_eq!(changes(p, Some(&off), &on), named, "{}", p.method);
                assert_eq!(changes(p, None, &off), named, "{}", p.method);
                assert!(changes(p, Some(&off), &off).is_empty(), "{}", p.method);
            }
        }
        assert_eq!(modules, 11);
    }

    #[test]
    fn the_controls_a_virtual_limit_reads_are_protected_with_it() {
        let p = of("mimo_random.setup").unwrap();
        let setup = |controls: &[u32], held: Value| {
            let mut s = json!({"channels": {"controls": controls.iter()
                .map(|c| json!({"channel": c})).collect::<Vec<_>>()}});
            for (k, v) in held.as_object().unwrap() {
                s["channels"][k] = v.clone();
            }
            s
        };
        let listed = json!({"virtual_limits": [
            {"label": "Lean", "weights": [1, -1, 0, 0], "ceiling": 1}]});
        let beside = json!({"reference_limits": {"sha256": "ab"}});
        let at = |k: usize| format!("channels.controls[{k}].channel");
        for held in [&listed, &beside] {
            let old = setup(&[1, 2, 3, 4], held.clone());
            assert!(changes(p, Some(&old), &old).is_empty());
            for (now, want) in [
                (&[3, 4, 1, 2][..], vec![at(0), at(1), at(2), at(3)]),
                (&[1, 9, 3, 4][..], vec![at(1)]),
                (&[1, 2, 3][..], vec![at(3)]),
            ] {
                assert_eq!(changes(p, Some(&old), &setup(now, held.clone())), want);
            }
        }
        // Taking the limit out with the reordering is both.
        let old = setup(&[1, 2, 3, 4], listed.clone());
        assert_eq!(
            changes(p, Some(&old), &setup(&[2, 1, 3, 4], json!({}))),
            vec!["channels.virtual_limits".to_owned(), at(0), at(1)]
        );
        // With none in force the controls are the agent's to arrange, as before.
        for none in [
            json!({}),
            json!({"virtual_limits": [], "reference_limits": null}),
        ] {
            let old = setup(&[1, 2, 3, 4], none.clone());
            assert!(changes(p, Some(&old), &setup(&[3, 4, 1, 2], none)).is_empty());
        }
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

    #[test]
    fn every_protected_channel_field_is_named_and_others_are_not() {
        let row = json!({"index": 1, "enabled": true, "interface": "iepe", "units": "g",
            "sensitivity_mv_per_eu": 100.0, "range_max": 50.0, "polarity": "normal",
            "role": "control", "control_group": null, "abort": {"accel_g": 20.0},
            "physical": null, "description": "top", "limit": false});
        let before = vec![row.clone(), json!({"index": 2, "role": "monitor"})];
        for k in TABLE_KEYS {
            let mut changed = row.clone();
            changed[*k] = json!("other");
            let after = vec![changed, before[1].clone()];
            assert_eq!(
                table_changes(&before, &after),
                vec![format!("channels[0].{k}")]
            );
        }
        let mut words = row.clone();
        words["description"] = json!("bottom");
        words["limit"] = json!(true);
        assert!(table_changes(&before, &[words, before[1].clone()]).is_empty());
        // A row removed, and one added in its place.
        let after = vec![row.clone(), json!({"index": 3, "role": "control"})];
        assert_eq!(
            table_changes(&before, &after),
            vec!["channels[1]", "channels[1]"]
        );
    }

    #[test]
    fn the_seats_lock_takes_what_changes_a_run_and_never_a_seat_verb_or_a_stop() {
        let p = |v: Value| v.as_object().cloned().unwrap();
        let none = p(json!({}));
        for m in [
            "random.configure",
            "random.start",
            "channels.set",
            "station.select",
            "twr.reference.import",
            "mimo_random.identification.load",
            "random.model.load",
            "mixed.model.load",
            "twr.model.load",
            "mimo_random.model.load",
        ] {
            assert!(serialized(m, &none), "{m}");
        }
        assert!(
            serialized("laws.check", &p(json!({"path": "/x"}))),
            "laws.check with a path imports a law"
        );
        assert!(!serialized("laws.check", &none), "a plan");
        assert!(
            !serialized("random.configure", &p(json!({"dry_run": true}))),
            "a dry run"
        );
        for m in [
            "seat.take_back",
            "seat.hand_off",
            "session.claim",
            "seat.approve",
            "seat.decline",
            "seat.setup_ready",
            "random.abort",
            "random.stop",
            "twr.reset",
            "random.reset",
            "sim.stop",
            "random.state",
        ] {
            assert!(!serialized(m, &none), "{m}");
        }
    }

    #[test]
    fn paths_are_found_at_any_depth_and_must_resolve_inside_a_root() {
        let params = json!({"path": "/a", "config": {"reference": {"path": "/b"}},
                            "rows": [{"folder": "/c"}], "pair_path": ["/d"], "name": "x"});
        let mut got = path_values(&params);
        got.sort();
        assert_eq!(
            got,
            vec![
                ("config.reference.path".to_owned(), "/b".to_owned()),
                ("pair_path".to_owned(), "/d".to_owned()),
                ("path".to_owned(), "/a".to_owned()),
                ("rows[0].folder".to_owned(), "/c".to_owned()),
            ]
        );
        assert!(
            !inside_roots(std::path::Path::new("sets/x"), &[std::env::temp_dir()]),
            "relative"
        );
    }

    #[test]
    fn what_a_person_keeps_is_found_in_any_case_and_under_simulate() {
        let base = std::env::temp_dir().join(format!("sds-seat-kept-{}", std::process::id()));
        let root = base.join("root");
        std::fs::create_dir_all(root.join("sets")).unwrap();
        let what = |p: &str| kept(&root.join(p), &root);
        for (name, words) in KEPT {
            for p in [
                name.to_string(),
                format!("{name}/deeper/x"),
                name.to_uppercase(),
                format!("simulate/{name}"),
                format!("Simulate/{}/x", name.to_uppercase()),
            ] {
                assert!(what(&p).is_some_and(|w| w.ends_with(words)), "{p}");
            }
        }
        // The register of holds, by the name the module that writes it has for it.
        let held = crate::mimo::holds::FOLDER;
        for p in [format!("{held}/x.json"), format!("simulate/{held}")] {
            assert!(what(&p).is_some(), "{p}");
        }
        // A long s is an s to a disk that ignores case.
        assert!(what("\u{17f}tation/saves/x").is_some());
        for p in ["work/a.0a1b.recovery.hforge", "a.RECOVERY.HFORGE"] {
            assert_eq!(what(p).unwrap(), "a copy of work not saved yet", "{p}");
        }
        for p in [
            "",
            "simulate",
            "sets/x",
            "stations/x",
            "station.csv",
            "random/station/x",
            "sets/laws",
            "a.hforge",
        ] {
            assert_eq!(what(p), None, "{p}");
        }
        std::fs::remove_dir_all(&base).unwrap();
    }

    /// A root and a path that name the same folder in different spellings (on
    /// Windows the temp folder's 8.3 short name against the `\\?\` long form that
    /// canonicalizing gives; on macOS the folder's name in another case) are
    /// compared as the same folder.
    #[test]
    fn a_root_named_in_another_spelling_still_holds_its_paths() {
        let base = std::env::temp_dir().join(format!("sds-seat-spelling-{}", std::process::id()));
        let root = base.join("Root");
        std::fs::create_dir_all(root.join("sets")).unwrap();
        std::fs::write(root.join("sets").join("old.json"), "{}").unwrap();
        let canonical = root.canonicalize().unwrap();
        let mut spellings = vec![root.clone(), canonical.clone()];
        // The same folder in upper case, where the file system ignores case.
        let upper = base.join("ROOT");
        if upper.join("sets").join("old.json").exists() {
            spellings.push(upper);
        }
        for r in &spellings {
            for p in &spellings {
                let roots = [r.clone()];
                for inside in [
                    p.clone(),
                    p.join("sets"),
                    p.join("sets").join("old.json"),
                    p.join("sets").join("new.json"),
                    p.join("new").join("deeper").join("file.json"),
                ] {
                    assert!(
                        inside_roots(&inside, &roots),
                        "{} is inside {}",
                        inside.display(),
                        r.display()
                    );
                }
                assert!(!inside_roots(&base.join("other.json"), &roots));
            }
        }
        std::fs::remove_dir_all(&base).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_path_must_resolve_inside_a_root_with_every_symlink_followed() {
        let base = std::env::temp_dir().join(format!("sds-seat-paths-{}", std::process::id()));
        let root = base.join("root");
        let out = base.join("out");
        std::fs::create_dir_all(root.join("sets")).unwrap();
        std::fs::create_dir_all(&out).unwrap();
        let link = root.join("link");
        let _ = std::fs::remove_file(&link);
        std::os::unix::fs::symlink(&out, &link).unwrap();
        let roots = [root.clone()];
        assert!(inside_roots(&root.join("sets"), &roots));
        assert!(
            inside_roots(&root.join("sets/new/file.json"), &roots),
            "not yet written"
        );
        assert!(!inside_roots(&out, &roots));
        assert!(!inside_roots(&root.join("sets/../../out"), &roots), "no ..");
        assert!(!inside_roots(&link.join("x"), &roots), "a symlink out");
        // A dangling link out: a save through it would create the outside file.
        let dangling = root.join("x.json");
        let _ = std::fs::remove_file(&dangling);
        std::os::unix::fs::symlink(out.join("new.json"), &dangling).unwrap();
        assert!(!inside_roots(&dangling, &roots), "a dangling symlink out");
        // A relative link that stays inside, and a loop.
        let inner = root.join("inner");
        let _ = std::fs::remove_file(&inner);
        std::os::unix::fs::symlink("sets", &inner).unwrap();
        assert!(inside_roots(&inner.join("y.json"), &roots), "a link inside");
        let (l1, l2) = (root.join("l1"), root.join("l2"));
        let _ = std::fs::remove_file(&l1);
        let _ = std::fs::remove_file(&l2);
        std::os::unix::fs::symlink(&l2, &l1).unwrap();
        std::os::unix::fs::symlink(&l1, &l2).unwrap();
        assert!(!inside_roots(&l1, &roots), "a loop");
        // The same root named through a symlink to its folder (as /var is to
        // /private/var on macOS): the answers do not change.
        let via = base.with_extension("via");
        let _ = std::fs::remove_file(&via);
        std::os::unix::fs::symlink(&base, &via).unwrap();
        let roots = [via.join("root")];
        assert!(inside_roots(&via.join("root/sets/new.json"), &roots));
        assert!(inside_roots(&root.join("sets/new.json"), &roots));
        assert!(
            !inside_roots(&via.join("root/link/x"), &roots),
            "a symlink out"
        );
        assert!(
            !inside_roots(&via.join("root/x.json"), &roots),
            "a dangling one"
        );
        assert!(!inside_roots(&via.join("out/x"), &roots));
        std::fs::remove_file(&via).unwrap();
        std::fs::remove_dir_all(&base).unwrap();
    }
}
