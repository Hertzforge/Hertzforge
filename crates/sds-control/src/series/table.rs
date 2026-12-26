//! What the channel table says of the station's channels while a series runs, as far as it
//! protects the article or changes what is measured or driven. It is shown on the sheet and is
//! under both signatures (docs/series.md, "The Two Signatures").

use super::sheet::num;
use serde_json::Value;

/// The axes a row can end a run on: its member, its name and its unit.
const AXES: [(&str, &str, &str); 3] = [
    ("accel_g", "acceleration", "g"),
    ("velocity_ips", "velocity", "in/s"),
    ("displacement_mil", "displacement", "mil"),
];

/// The other members of a row with their names in a sentence.
const MEMBERS: [(&str, &str); 10] = [
    ("gauge", "its gauge"),
    ("enabled", "whether it is on"),
    ("role", "its role"),
    ("units", "its unit"),
    ("sensitivity_mv_per_eu", "its sensitivity, mV per unit"),
    ("range", "its range"),
    ("polarity", "its polarity"),
    ("interface", "its input"),
    ("physical", "its front-end channel"),
    ("limit", "whether it is a limit channel"),
];

fn rows(table: &Value) -> &[Value] {
    table.as_array().map_or(&[], Vec::as_slice)
}

fn said(v: &Value) -> String {
    match v {
        Value::Null => "none".to_owned(),
        Value::Bool(b) => if *b { "yes" } else { "no" }.to_owned(),
        Value::Number(n) => n.as_f64().map_or_else(|| n.to_string(), num),
        // The channel table's own names for these.
        Value::String(s) => match s.as_str() {
            "SingleEnded" => "single-ended".to_owned(),
            "Iepe" => "IEPE".to_owned(),
            "Positive" => "positive".to_owned(),
            "Negative" => "negative".to_owned(),
            _ => s.replace('_', " "),
        },
        Value::Object(o) if o.contains_key("device_id") => {
            format!("{}/{}", said(&o["device_id"]), said(&v["channel"]))
        }
        other => other.to_string(),
    }
}

fn name(row: &Value) -> String {
    format!("{} (channel {})", said(&row["gauge"]), row["channel"])
}

fn limit(row: &Value, (key, _, unit): (&str, &str, &str)) -> Option<String> {
    let at = row["abort"][key].as_f64()?;
    Some(format!("{} {unit}", num(at)))
}

/// Each row in words: what it ends a run at, and how it is read or driven.
pub fn words(table: &Value) -> Vec<String> {
    let of = |r: &Value| {
        let ends: Vec<String> = AXES
            .iter()
            .filter_map(|a| Some(format!("{} {}", a.1, limit(r, *a)?)))
            .collect();
        let ends = match (r["role"] == "drive", ends.is_empty()) {
            (true, _) => "a drive".to_owned(),
            (_, true) => "no abort line".to_owned(),
            _ => format!("ends a run over {}", ends.join(", ")),
        };
        let unit = said(&r["units"]);
        let mut how = format!(
            "{}: {ends}. {} mV/{unit}, range {} {unit}, {} polarity, {}",
            name(r),
            said(&r["sensitivity_mv_per_eu"]),
            said(&r["range"]),
            said(&r["polarity"]),
            said(&r["interface"]),
        );
        if !r["physical"].is_null() {
            how += &format!(", on {}", said(&r["physical"]));
        }
        if r["enabled"] == false {
            how += ". It is off";
        }
        how + "."
    };
    rows(table).iter().map(of).collect()
}

/// What is not in `now` as it was in `was`, channel by channel.
pub fn changes(was: &Value, now: &Value) -> Vec<String> {
    let mut out = Vec::new();
    let find = |t: &'_ Value, c: &Value| rows(t).iter().find(|r| r["channel"] == *c).cloned();
    for w in rows(was) {
        let Some(n) = find(now, &w["channel"]) else {
            out.push(format!("{} is off or no longer in the table", name(w)));
            continue;
        };
        let mut say = |what: &str, a: String, b: String| {
            out.push(format!("{}: {what} was {a} and is {b}", name(w)));
        };
        for a in AXES {
            let (x, y) = (limit(w, a), limit(&n, a));
            if x != y {
                let or = |l: Option<String>| l.unwrap_or_else(|| "none".to_owned());
                say(&format!("its {} abort line", a.1), or(x), or(y));
            }
        }
        for (key, what) in MEMBERS {
            if w[key] != n[key] {
                say(what, said(&w[key]), said(&n[key]));
            }
        }
    }
    for n in rows(now) {
        if find(was, &n["channel"]).is_none() {
            out.push(format!("{} is new or was off", name(n)));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn row(more: Value) -> Value {
        let mut r = json!({"channel": 1, "gauge": "1X+", "enabled": true, "role": "control",
                           "units": "g", "sensitivity_mv_per_eu": 100.0, "range": 50.0,
                           "polarity": "Positive", "interface": "SingleEnded",
                           "abort": {"accel_g": 40.0, "velocity_ips": null, "displacement_mil": null},
                           "physical": null, "limit": false});
        for (k, v) in more.as_object().unwrap() {
            r[k] = v.clone();
        }
        r
    }

    #[test]
    fn every_member_that_changes_is_said_with_both_values() {
        let was = json!([row(json!({}))]);
        assert_eq!(changes(&was, &was), Vec::<String>::new());
        let abort =
            |a: Value| json!({"accel_g": a, "velocity_ips": null, "displacement_mil": null});
        for (more, wanted) in [
            (
                json!({"abort": abort(Value::Null)}),
                "abort line was 40 g and is none",
            ),
            (
                json!({"abort": abort(json!(50.5))}),
                "was 40 g and is 50.5 g",
            ),
            (json!({"gauge": "7X+"}), "its gauge was 1X+ and is 7X+"),
            (
                json!({"enabled": false}),
                "whether it is on was yes and is no",
            ),
            (json!({"role": "monitor"}), "control and is monitor"),
            (json!({"units": "in/s"}), "g and is in/s"),
            (json!({"sensitivity_mv_per_eu": 10.0}), "was 100 and is 10"),
            (json!({"range": 5.0}), "its range was 50 and is 5"),
            (json!({"polarity": "Negative"}), "positive and is negative"),
            (json!({"interface": "Iepe"}), "single-ended and is IEPE"),
            (
                json!({"physical": {"device_id": "Dev1", "channel": "ai0"}}),
                "none and is Dev1/ai0",
            ),
            (json!({"limit": true}), "limit channel was no and is yes"),
        ] {
            let said = changes(&was, &json!([row(more.clone())]));
            assert_eq!(said.len(), 1, "{more}: {said:?}");
            assert!(
                said[0].starts_with("1X+ (channel 1): ") && said[0].contains(wanted),
                "{said:?}"
            );
        }
        // Every member of a row is one of those compared.
        let mut keys: Vec<&str> = MEMBERS
            .iter()
            .map(|m| m.0)
            .chain(["abort", "channel"])
            .collect();
        keys.sort_unstable();
        let row = row(json!({}));
        let mut held: Vec<&String> = row.as_object().unwrap().keys().collect();
        held.sort_unstable();
        assert_eq!(held, keys);
        assert!(changes(&was, &json!([]))[0].contains("no longer in the table"));
        assert!(changes(&json!([]), &was)[0].contains("is new"));
    }

    #[test]
    fn a_row_says_what_it_ends_a_run_at() {
        let said = words(&json!([
            row(json!({})),
            row(json!({"abort": {}, "enabled": false})),
            row(json!({"role": "drive"}))
        ]));
        assert_eq!(
            said[0],
            "1X+ (channel 1): ends a run over acceleration 40 g. 100 mV/g, range 50 g, \
             positive polarity, single-ended."
        );
        assert!(said[1].contains("no abort line") && said[1].ends_with("It is off."));
        assert!(said[2].contains("a drive"));
    }
}
