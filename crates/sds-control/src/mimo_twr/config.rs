//! A MIMO TWR configuration on the wire (schema/PROTOCOL.md, "MIMO TWR
//! Configuration"): the keys the protocol names, each with its default, read
//! into the engine's [`MimoTwrConfig`] and the run record's own keys, then
//! checked against the table, the stored reference set and the law, as typed
//! values.

use super::reference::ReadSet;
use crate::level_switches::LevelsOff;
use crate::protocol::{num, MethodError};
use crate::table::{Item, Report};
use hertzforge_channel_table::{ChannelRole as TableRole, ChannelTable};
use hertzforge_mimo_twr::limits::{
    builtin_samples, DEFAULT_UNSEEN_PEAK_ALARM_PCT, DEFAULT_UNSEEN_PEAK_STOP_PCT,
    DEFAULT_UNSEEN_SHARE_ALARM_PCT, DEFAULT_UNSEEN_SHARE_STOP_PCT, LAW_FILE_SAMPLE_CAP,
    MAX_ENVELOPE_ABORT_FRAC, MAX_ENVELOPE_POINTS_OUT, MAX_UNSEEN_LIMIT_PCT,
};
use hertzforge_mimo_twr::{
    ChannelRole, MimoShape, MimoTwrConfig, MimoTwrEngine, Segmenting, BUILTIN_SAMPLE_CAP,
};
use hertzforge_mimo_twr_laws::LawFacts;
use serde_json::{json, Map, Value};
use std::sync::Arc;

/// Every key a configuration may have.
pub const KEYS: [&str; 18] = [
    "title",
    "fs_hz",
    "channels",
    "reference",
    "conditioning",
    "identification",
    "prediction",
    "ladder",
    "law",
    "tolerances",
    "limits",
    "band_hz",
    "operator",
    "article",
    "notes",
    "specification",
    "record",
    "metadata",
];

/// The defaults of every key the protocol gives one, as the protocol states
/// them, with the engine's level and rung rules.
pub fn defaults() -> Value {
    json!({
        "title": "",
        "conditioning": {"remove_mean": true, "highpass_hz": null, "fix_ends": true,
                         "lead_in_s": 0.5, "lead_out_s": 0.5},
        "identification": {"grid_points": null, "coherence_floor": 0.8, "level_db": -20.0,
                           "max_drive_vrms": 1.0,
                           "level_rule": hertzforge_mimo_twr::DEFAULT_LEVEL_RULE.as_str()},
        "prediction": {"judge_reachable": false, "peak_velocity": null, "displacement_pkpk": null},
        "ladder": {"rungs_db": [-12.0, -9.0, -6.0, -3.0, 0.0], "mode": "auto",
                   "max_plays_per_rung": 8, "repeats": {"kind": "once"},
                   "correct_between_repeats": false, "end_on_repeat_miss": false,
                   "rung_rule": hertzforge_mimo_twr::DEFAULT_RUNG_RULE.as_str()},
        "law": {"id": hertzforge_mimo_twr_laws::default_law(), "params": {}},
        "tolerances": {"gate_pct": 10.0, "envelope_alarm_frac": 0.25, "envelope_abort_frac": 0.5,
                       "envelope_points_out": hertzforge_mimo_twr::limits::DEFAULT_ENVELOPE_POINTS_OUT},
        "limits": {"max_peak_rise_db": 10.0, "max_line_rise_db": 10.0,
                   "first_drive_ratio": hertzforge_mimo_twr::limits::DEFAULT_FIRST_DRIVE_RATIO,
                   "divergence_plays": 3, "law_misses": 3,
                   "unseen_share_alarm_pct": DEFAULT_UNSEEN_SHARE_ALARM_PCT,
                   "unseen_share_stop_pct": DEFAULT_UNSEEN_SHARE_STOP_PCT,
                   "unseen_peak_alarm_pct": DEFAULT_UNSEEN_PEAK_ALARM_PCT,
                   "unseen_peak_stop_pct": DEFAULT_UNSEEN_PEAK_STOP_PCT},
        "band_hz": null,
    })
}

/// A configuration as read.
#[derive(Debug, Clone)]
pub struct WireMt {
    /// The configuration as given.
    pub raw: Value,
    pub config: MimoTwrConfig,
    pub operator: String,
    pub article: Value,
    pub notes: String,
    pub specification: Value,
    pub metadata: Value,
    pub record_streams: bool,
    /// The simulator structure the station named when it was configured.
    pub structure: Option<String>,
}

impl WireMt {
    pub fn title(&self) -> &str {
        &self.config.title
    }

    pub fn role_count(&self, role: ChannelRole) -> usize {
        self.config
            .channels
            .iter()
            .filter(|c| c.role == role)
            .count()
    }

    pub fn shape(&self) -> MimoShape {
        let (c, d) = (
            self.role_count(ChannelRole::Control),
            self.role_count(ChannelRole::Drive),
        );
        match c.cmp(&d) {
            std::cmp::Ordering::Equal => MimoShape::Square,
            std::cmp::Ordering::Greater => MimoShape::MoreControlsThanDrives,
            std::cmp::Ordering::Less => MimoShape::FewerControlsThanDrives,
        }
    }

    /// The monitors given a reference column.
    pub fn monitors_with_reference(&self) -> usize {
        self.config
            .channels
            .iter()
            .filter(|c| {
                c.role == ChannelRole::Monitor
                    && self
                        .config
                        .reference
                        .columns
                        .iter()
                        .any(|a| a.channel.as_deref() == Some(c.channel.as_str()))
            })
            .count()
    }
}

fn merge(base: &mut Value, given: &Value) {
    match (base, given) {
        (Value::Object(b), Value::Object(g)) => {
            for (k, v) in g {
                match b.get_mut(k) {
                    // `repeats` is one of three forms; it is taken whole.
                    Some(slot) if slot.is_object() && v.is_object() && k != "repeats" => {
                        merge(slot, v)
                    }
                    _ => {
                        b.insert(k.clone(), v.clone());
                    }
                }
            }
        }
        (b, g) => *b = g.clone(),
    }
}

/// Read `config` into a [`WireMt`]: an unknown key, or a key of the wrong
/// form, is `bad_params` naming it.
pub fn parse(config: &Value) -> Result<WireMt, MethodError> {
    let m = config
        .as_object()
        .ok_or_else(|| MethodError::bad_params("config", "A configuration is an object."))?;
    if let Some(k) = m.keys().find(|k| !KEYS.contains(&k.as_str())) {
        return Err(MethodError::bad_params(
            k,
            format!(
                "A MIMO TWR configuration has no key \"{k}\"{}",
                crate::config_members::meant(k, &KEYS)
            ),
        ));
    }
    for k in ["fs_hz", "channels", "reference"] {
        if m.get(k).is_none_or(Value::is_null) {
            return Err(MethodError::bad_params(
                k,
                format!("A MIMO TWR configuration needs \"{k}\"."),
            ));
        }
    }
    let mut full = defaults();
    let mut engine_part = Map::new();
    for (k, v) in m {
        if !matches!(
            k.as_str(),
            "operator" | "article" | "notes" | "specification" | "record" | "metadata"
        ) {
            engine_part.insert(k.clone(), v.clone());
        }
    }
    merge(&mut full, &Value::Object(engine_part.clone()));
    let config: MimoTwrConfig = serde_json::from_value(full.clone()).map_err(|e| {
        // The key at fault: the first given section whose default in its place
        // makes the configuration readable.
        let base = defaults();
        let key = engine_part
            .keys()
            .find(|k| {
                let mut probe = full.clone();
                match base.get(k.as_str()) {
                    Some(d) => probe[k.as_str()] = d.clone(),
                    None => return false,
                }
                serde_json::from_value::<MimoTwrConfig>(probe).is_ok()
            })
            .cloned()
            .unwrap_or_else(|| {
                let words = e.to_string();
                ["fs_hz", "channels", "reference"]
                    .iter()
                    .find(|k| words.contains(*k))
                    .map_or("config", |k| k)
                    .to_owned()
            });
        MethodError::bad_params(&key, format!("\"{key}\" is not valid: {e}."))
    })?;
    // A member the controller does not read is refused at its path, not left
    // to look as if it were in force (found by the agent sweep: a nested
    // misspelt member was taken and ignored).
    let mut read = serde_json::to_value(&config).unwrap_or(Value::Null);
    // Left out of a stored setup when empty, and read all the same.
    if let Some(l) = read.get_mut("ladder").and_then(Value::as_object_mut) {
        for k in ["alarms_off_db", "aborts_off_db"] {
            l.entry(k).or_insert_with(|| json!([]));
        }
    }
    if let Some((at, parent, meant)) =
        crate::mimo_mixed::config::unread_member(&Value::Object(engine_part.clone()), &read, "")
    {
        let name = at.rsplit(['.', ']']).next().unwrap_or(&at).to_owned();
        return Err(MethodError::bad_params(
            &at,
            format!(
                "\"{name}\" is not a member of {parent} in a MIMO TWR configuration{}",
                meant.map_or(".".to_owned(), |m| format!("; did you mean \"{m}\"?"))
            ),
        ));
    }
    let text = |k: &str| -> Result<String, MethodError> {
        match m.get(k) {
            None | Some(Value::Null) => Ok(String::new()),
            Some(Value::String(s)) => Ok(s.clone()),
            Some(_) => Err(MethodError::bad_params(k, format!("\"{k}\" is text."))),
        }
    };
    let record_streams = match m.get("record") {
        None | Some(Value::Null) => true,
        Some(Value::Object(r)) => match r.get("streams") {
            None | Some(Value::Null) => true,
            Some(Value::Bool(b)) => *b,
            Some(_) => {
                return Err(MethodError::bad_params(
                    "record.streams",
                    "\"record.streams\" is true or false.",
                ))
            }
        },
        Some(_) => {
            return Err(MethodError::bad_params(
                "record",
                "\"record\" is an object.",
            ))
        }
    };
    Ok(WireMt {
        raw: Value::Object(m.clone()),
        config,
        operator: text("operator")?,
        article: m.get("article").cloned().unwrap_or(Value::Null),
        notes: text("notes")?,
        specification: m.get("specification").cloned().unwrap_or(Value::Null),
        metadata: m.get("metadata").cloned().unwrap_or(Value::Null),
        record_streams,
        structure: None,
    })
}

/// What configure derives: the grid as conditioned, the identification's grid
/// and time, the segments a law file would be called in, the band.
#[derive(Debug, Clone)]
pub struct Derived {
    pub fs_hz: f64,
    pub record_len: usize,
    pub section_start: usize,
    pub section_len: usize,
    pub grid_points: usize,
    pub grid_df_hz: f64,
    pub identification_s: f64,
    pub segmenting: Option<Segmenting>,
    pub band_hz: [f64; 2],
    pub shape: MimoShape,
    /// The reference at full level as conditioned, `controls * record_len`.
    pub reference_full: Arc<Vec<f64>>,
}

impl Derived {
    pub fn to_json(&self) -> Value {
        json!({
            "grid": {"fs_hz": num(self.fs_hz), "record_len": self.record_len,
                     "df_hz": num(self.fs_hz / self.record_len as f64),
                     "record_s": num(self.record_len as f64 / self.fs_hz),
                     "section_start": self.section_start, "section_len": self.section_len},
            "grid_points": self.grid_points,
            "grid_df_hz": num(self.grid_df_hz),
            "segmenting": self.segmenting.map_or(Value::Null, |s| json!({
                "segment_len": s.segment_len, "overlap": s.overlap, "count": s.count})),
            "identification_s": num(self.identification_s),
            "band_hz": [num(self.band_hz[0]), num(self.band_hz[1])],
            "shape": crate::mimo::setup::shape_name(self.shape),
        })
    }
}

fn table_role(r: ChannelRole) -> &'static [TableRole] {
    match r {
        ChannelRole::Control => &[TableRole::Control],
        ChannelRole::Monitor | ChannelRole::Limit => &[TableRole::Control, TableRole::Monitor],
        ChannelRole::Drive => &[TableRole::Drive],
    }
}

/// The rungs whose alarms or aborts are switched off.
pub fn levels_off(c: &MimoTwrConfig) -> LevelsOff {
    LevelsOff {
        alarms_db: c.ladder.alarms_off_db.clone(),
        aborts_db: c.ladder.aborts_off_db.clone(),
    }
}

/// Check `w` against `table`, the stored set `reference` (or why it could
/// not be read) and the law's facts; the derived values when nothing is in
/// error.
pub fn check(
    w: &WireMt,
    table: &ChannelTable,
    reference: Result<&ReadSet, &MethodError>,
    law: Result<&LawFacts, &MethodError>,
) -> (Report, Option<Derived>) {
    let mut r = Report {
        errors: Vec::new(),
        warnings: Vec::new(),
    };
    let c = &w.config;
    levels_off(c).report(&c.ladder.rungs_db, "ladder", &mut r);
    for (i, ch) in c.channels.iter().enumerate() {
        let at = format!("channels[{i}].channel");
        let row = ch
            .channel
            .parse::<u32>()
            .ok()
            .and_then(|k| table.channels.iter().find(|x| x.index == k));
        match row {
            None => r.errors.push(Item::field(
                "channel_unknown",
                at,
                format!("Channel {} is not a row of the channel table.", ch.channel),
            )),
            Some(x) if !x.enabled => r.errors.push(Item::field(
                "channel_disabled",
                at,
                format!(
                    "Channel {} is not enabled in the channel table.",
                    ch.channel
                ),
            )),
            Some(x) if !table_role(ch.role).contains(&x.role) => r.errors.push(Item::field(
                "channel_role",
                at,
                format!(
                    "Channel {} is a {:?} row of the table and cannot be a {} of the run.",
                    ch.channel,
                    x.role,
                    ch.role.as_str()
                ),
            )),
            _ => {}
        }
    }
    let used_drives: Vec<&str> = c
        .channels
        .iter()
        .filter(|x| x.role == ChannelRole::Drive)
        .map(|x| x.channel.as_str())
        .collect();
    let table_drives: Vec<String> = table
        .channels
        .iter()
        .filter(|x| x.enabled && x.role == TableRole::Drive)
        .map(|x| x.index.to_string())
        .collect();
    if r.errors.is_empty() && used_drives != table_drives {
        r.errors.push(Item::field(
            "drives_not_table",
            "channels",
            format!(
                "The run's drives are {used_drives:?}; they must be the table's enabled drive \
                 rows in order, {table_drives:?}."
            ),
        ));
    }
    if c.channels
        .iter()
        .filter(|x| x.role == ChannelRole::Control)
        .all(|x| x.weight.is_some_and(|v| v == 0.0))
    {
        r.errors.push(Item::field(
            "weights_invalid",
            "channels",
            "At least one control needs a weight above 0.",
        ));
    }
    let set = match reference {
        Ok(s) => s,
        Err(e) => {
            r.errors.push(Item::field(
                e.reason.unwrap_or("reference_unknown"),
                "reference.sha256",
                e.message.clone(),
            ));
            return (r, None);
        }
    };
    let facts = match law {
        Ok(f) => Some(f),
        Err(e) => {
            r.errors.push(Item::field(
                e.reason.unwrap_or("law_unknown"),
                "law.id",
                e.message.clone(),
            ));
            None
        }
    };
    if let Some(f) = facts {
        let given = c.law.params.as_object().cloned().unwrap_or_default();
        if let Err(why) = super::laws::check_params(f, &given) {
            r.errors.push(Item::field("law_params", "law.params", why));
        }
    }
    if envelope(&c.tolerances, &mut r) | unseen(&c.limits, &mut r) {
        return (r, None);
    }
    // The engine reads the configuration and the set as typed values and
    // conditions the reference: the grid comes from it.
    let probe = hertzforge_mimo_twr_laws::resolve_builtin(hertzforge_mimo_twr_laws::default_law());
    let engine = probe
        .map_err(|e| ("config".to_owned(), e.to_string()))
        .and_then(|law| {
            MimoTwrEngine::new(
                c.clone(),
                Arc::new(set.set.clone()),
                law,
                super::run::whole_call,
            )
            .map_err(|e| {
                // Located at the key the engine names, else the configuration.
                let field = match &e {
                    hertzforge_mimo_twr::EngineError::ConfigAt(f, _) => f.clone(),
                    _ => "config".to_owned(),
                };
                (field, e.to_string())
            })
        });
    let engine = match engine {
        Ok(e) => e,
        Err((field, why)) => {
            r.errors
                .push(Item::field("config_invalid", &field, capital(&why)));
            return (r, None);
        }
    };
    let rec = engine.record();
    let plan = match engine.identification_plan() {
        Ok(p) => p,
        Err(e) => {
            r.errors.push(Item::field(
                "config_invalid",
                "identification.grid_points",
                capital(&e.to_string()),
            ));
            return (r, None);
        }
    };
    let n = rec.record_len;
    let (nc, nm, nl, nd) = (
        w.role_count(ChannelRole::Control),
        w.monitors_with_reference(),
        w.role_count(ChannelRole::Limit),
        w.role_count(ChannelRole::Drive),
    );
    let shape = w.shape();
    if builtin_samples(nc, nm, nl, nd, n) > BUILTIN_SAMPLE_CAP {
        r.errors.push(Item::field(
            "record_too_large",
            "reference",
            format!(
                "The run holds {} samples per set of records; at most {BUILTIN_SAMPLE_CAP}.",
                builtin_samples(nc, nm, nl, nd, n)
            ),
        ));
    }
    let segmenting = Segmenting::for_law_file(nc, nl, nd, n);
    if let Some(f) = facts {
        if !f.shapes.contains(&shape) {
            r.errors.push(Item::field(
                "law_shape_not_accepted",
                "law.id",
                format!(
                    "The law \"{}\" does not take a {} setup.",
                    f.id,
                    crate::mimo::setup::shape_name(shape).replace('_', " ")
                ),
            ));
        }
        if n > f.max_record_len {
            r.errors.push(Item::field(
                "law_record_too_long",
                "law.id",
                format!(
                    "The record is {n} frames; the law \"{}\" takes at most {}.",
                    f.id, f.max_record_len
                ),
            ));
        }
        if !f.builtin {
            if Segmenting::law_file_plan(nc, nl, nd, n).is_none() {
                r.errors.push(Item::field(
                    "law_file_over_cap",
                    "law.id",
                    format!(
                        "A law file cannot be called on this record: one frame of the call is \
                         over the {LAW_FILE_SAMPLE_CAP} samples a call may carry."
                    ),
                ));
            } else if segmenting.is_some() && !f.segmented {
                r.errors.push(Item::field(
                    "law_segmenting_not_accepted",
                    "law.id",
                    format!(
                        "The record must be split into segments for the law \"{}\", and it does \
                         not accept a split call.",
                        f.id
                    ),
                ));
            }
        }
    }
    let derived = r.errors.is_empty().then(|| Derived {
        fs_hz: c.fs_hz,
        record_len: n,
        section_start: rec.section_start,
        section_len: rec.section_len,
        grid_points: plan.grid_points,
        grid_df_hz: c.fs_hz / plan.grid_points as f64,
        identification_s: plan.seconds,
        segmenting,
        band_hz: rec.band_hz,
        shape,
        reference_full: Arc::new(engine.reference_full().to_vec()),
    });
    (r, derived)
}

/// The envelope's bounds, each refused by its key: the abort band above 0
/// and at most [`MAX_ENVELOPE_ABORT_FRAC`] of the reference's peak, the alarm
/// band above 0 and at most the abort band, and 1 to
/// [`MAX_ENVELOPE_POINTS_OUT`] samples out in a row. True when any is refused.
fn envelope(t: &hertzforge_mimo_twr::Tolerances, r: &mut Report) -> bool {
    let before = r.errors.len();
    let abort_ok = t.envelope_abort_frac > 0.0 && t.envelope_abort_frac <= MAX_ENVELOPE_ABORT_FRAC;
    if !abort_ok {
        r.errors.push(Item::field(
            "out_of_range",
            "tolerances.envelope_abort_frac",
            format!(
                "The abort band ({}) is above 0 and at most {} of the reference's peak.",
                num(t.envelope_abort_frac),
                num(MAX_ENVELOPE_ABORT_FRAC)
            ),
        ));
    }
    if t.envelope_alarm_frac.is_nan() || t.envelope_alarm_frac <= 0.0 {
        r.errors.push(Item::field(
            "out_of_range",
            "tolerances.envelope_alarm_frac",
            format!(
                "The alarm band ({}) is above 0.",
                num(t.envelope_alarm_frac)
            ),
        ));
    } else if abort_ok && t.envelope_alarm_frac > t.envelope_abort_frac {
        r.errors.push(Item::field(
            "alarm_wider_than_abort",
            "tolerances.envelope_alarm_frac",
            format!(
                "The alarm band ({}) is wider than the abort band ({}); the alarm comes first.",
                num(t.envelope_alarm_frac),
                num(t.envelope_abort_frac)
            ),
        ));
    }
    if !(1..=MAX_ENVELOPE_POINTS_OUT).contains(&t.envelope_points_out) {
        r.errors.push(Item::field(
            "out_of_range",
            "tolerances.envelope_points_out",
            format!(
                "{} samples out in a row: it runs from 1 to {MAX_ENVELOPE_POINTS_OUT}.",
                t.envelope_points_out
            ),
        ));
    }
    r.errors.len() > before
}

/// The unseen drive's limits, each refused by its key: off (null), or above
/// 0 and at most [`MAX_UNSEEN_LIMIT_PCT`] percent, and an alarm at most its
/// stop. True when any is refused.
fn unseen(l: &hertzforge_mimo_twr::DriveLimits, r: &mut Report) -> bool {
    let before = r.errors.len();
    let pairs = [
        (
            "share",
            "unseen_share_alarm_pct",
            l.unseen_share_alarm_pct,
            "unseen_share_stop_pct",
            l.unseen_share_stop_pct,
        ),
        (
            "peak",
            "unseen_peak_alarm_pct",
            l.unseen_peak_alarm_pct,
            "unseen_peak_stop_pct",
            l.unseen_peak_stop_pct,
        ),
    ];
    for (what, ak, a, sk, s) in pairs {
        let ok = |v: Option<f64>| v.is_none_or(|v| v > 0.0 && v <= MAX_UNSEEN_LIMIT_PCT);
        for (k, v) in [(ak, a), (sk, s)] {
            if !ok(v) {
                r.errors.push(Item::field(
                    "out_of_range",
                    format!("limits.{k}"),
                    format!(
                        "The unseen drive's {what} limit ({} %) is above 0 and at most {} %, \
                         or null for off.",
                        num(v.unwrap_or(f64::NAN)),
                        num(MAX_UNSEEN_LIMIT_PCT)
                    ),
                ));
            }
        }
        if let (Some(a), Some(s)) = (a, s) {
            if ok(Some(a)) && ok(Some(s)) && a > s {
                r.errors.push(Item::field(
                    "alarm_over_stop",
                    format!("limits.{ak}"),
                    format!(
                        "The unseen drive's {what} alarm ({} %) is over its stop ({} %); the \
                         alarm comes first.",
                        num(a),
                        num(s)
                    ),
                ));
            }
        }
    }
    r.errors.len() > before
}

fn capital(s: &str) -> String {
    let mut c = s.chars();
    match c.next() {
        Some(f) => {
            let t = format!("{}{}", f.to_uppercase(), c.as_str());
            if t.ends_with('.') {
                t
            } else {
                format!("{t}.")
            }
        }
        None => String::new(),
    }
}

/// The refusal of a configuration with errors.
pub fn config_invalid(report: &Report) -> MethodError {
    crate::shock::config::config_invalid(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn minimal() -> Value {
        json!({"fs_hz": 8192, "channels": [
                  {"channel": "0", "role": "control"}, {"channel": "1", "role": "drive"}],
               "reference": {"sha256": "a".repeat(64),
                             "columns": [{"column": "c0", "channel": "0"}]}})
    }

    #[test]
    fn mimo_twr_a_minimal_configuration_takes_the_protocols_defaults() {
        let w = parse(&minimal()).unwrap();
        let c = &w.config;
        assert_eq!(c.ladder.rungs_db, vec![-12.0, -9.0, -6.0, -3.0, 0.0]);
        assert_eq!(c.ladder.max_plays_per_rung, 8);
        assert_eq!(c.law.id, "matrix");
        assert_eq!(c.tolerances.gate_pct, 10.0);
        assert_eq!(c.identification.coherence_floor, 0.8);
        assert_eq!(
            c.identification.level_rule,
            hertzforge_mimo_twr::DEFAULT_LEVEL_RULE
        );
        assert_eq!(c.ladder.rung_rule, hertzforge_mimo_twr::DEFAULT_RUNG_RULE);
        assert_eq!(c.band_hz, None);
        assert!(w.record_streams);
        assert_eq!(w.shape(), MimoShape::Square);
    }

    /// The first drive's predicted response may reach twice the reference's
    /// peak by default, as single-output TWR's may: at 1.0 a first drive that
    /// inverts the model exactly is refused on chance alone.
    #[test]
    fn mimo_twr_the_first_drive_bound_defaults_to_single_output_twr_s_ratio() {
        let c = parse(&minimal()).unwrap().config;
        assert_eq!(c.limits.first_drive_ratio, 2.0);
        assert_eq!(
            c.limits.first_drive_ratio,
            hertzforge_twr::control::DEFAULT_FIRST_DRIVE_RATIO
        );
        assert_eq!(defaults()["limits"]["first_drive_ratio"], 2.0);
    }

    /// The envelope aborts on the first sample outside its abort band by
    /// default (ruling A-20): the service, its defaults and the engine agree.
    #[test]
    fn mimo_twr_the_envelope_points_out_default_to_the_first_sample_out() {
        let c = parse(&minimal()).unwrap().config;
        assert_eq!(c.tolerances.envelope_points_out, 1);
        assert_eq!(defaults()["tolerances"]["envelope_points_out"], 1);
        assert_eq!(
            hertzforge_mimo_twr::Tolerances::default().envelope_points_out,
            1
        );
    }

    /// The unseen drive's limits default to the design's (5 and 20 percent
    /// on the share, 10 and 25 percent of the ceiling on the peak); null is
    /// off and is kept as off; a limit out of range or an alarm over its
    /// stop is refused by its key.
    #[test]
    fn mimo_twr_the_unseen_drive_limits_default_and_are_checked_by_their_keys() {
        let c = parse(&minimal()).unwrap().config;
        assert_eq!(c.limits.unseen_share_alarm_pct, Some(5.0));
        assert_eq!(c.limits.unseen_share_stop_pct, Some(20.0));
        assert_eq!(c.limits.unseen_peak_alarm_pct, Some(10.0));
        assert_eq!(c.limits.unseen_peak_stop_pct, Some(25.0));
        assert!(c.limits.unseen_guard_stated());
        assert_eq!(defaults()["limits"]["unseen_peak_stop_pct"], 25.0);
        let mut off = minimal();
        off["limits"] = json!({"unseen_peak_stop_pct": null});
        let c = parse(&off).unwrap().config;
        assert_eq!(c.limits.unseen_peak_stop_pct, None);
        assert_eq!(c.limits.unseen_share_stop_pct, Some(20.0));
        assert!(!c.limits.unseen_guard_stated());
        let mut r = Report::default();
        let mut l = c.limits.clone();
        assert!(!unseen(&l, &mut r), "off is a value");
        l.unseen_share_stop_pct = Some(0.0);
        l.unseen_peak_alarm_pct = Some(30.0);
        l.unseen_peak_stop_pct = Some(25.0);
        assert!(unseen(&l, &mut r));
        let field = |i: &Item| match &i.at {
            crate::table::At::Field(f) => f.clone(),
            other => format!("{other:?}"),
        };
        let keys: Vec<(&str, String)> = r.errors.iter().map(|i| (i.reason, field(i))).collect();
        assert_eq!(
            keys,
            vec![
                ("out_of_range", "limits.unseen_share_stop_pct".to_string()),
                (
                    "alarm_over_stop",
                    "limits.unseen_peak_alarm_pct".to_string()
                ),
            ]
        );
        let mut r = Report::default();
        l = c.limits.clone();
        l.unseen_share_alarm_pct = Some(101.0);
        assert!(unseen(&l, &mut r));
        assert_eq!(field(&r.errors[0]), "limits.unseen_share_alarm_pct");
    }

    #[test]
    fn mimo_twr_a_configuration_key_is_refused_by_its_name() {
        let mut c = minimal();
        c["gain"] = json!(1);
        assert_eq!(parse(&c).unwrap_err().detail.unwrap()["param"], "gain");
        let mut c = minimal();
        c.as_object_mut().unwrap().remove("reference");
        assert_eq!(parse(&c).unwrap_err().detail.unwrap()["param"], "reference");
        let mut c = minimal();
        c["ladder"] = json!({"mode": "sideways"});
        assert_eq!(parse(&c).unwrap_err().detail.unwrap()["param"], "ladder");
        let mut c = minimal();
        c["record"] = json!({"streams": "yes"});
        assert_eq!(
            parse(&c).unwrap_err().detail.unwrap()["param"],
            "record.streams"
        );
        // A partial section keeps the rest of its defaults; repeats is whole.
        let mut c = minimal();
        c["ladder"] = json!({"mode": "manual", "repeats": {"kind": "count", "count": 3}});
        let w = parse(&c).unwrap();
        assert_eq!(w.config.ladder.max_plays_per_rung, 8);
        assert_eq!(
            w.config.ladder.repeats,
            hertzforge_mimo_twr::Repeats::Count { count: 3 }
        );
    }
}
