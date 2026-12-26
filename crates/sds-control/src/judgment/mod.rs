//! Whether a finished run met its pass conditions (docs/series.md, "Judging a Run"): the
//! recipe [`RECIPE`], a rule of the control service's own. Random and MIMO Random have
//! this judgment; a run of any other module is Not Judged, by name.
//!
//! [`judge`] is pure: what it needs of the run is in [`Facts`], which [`facts::read`] takes
//! out of the run's own record. A condition that the record cannot settle is Not Judged,
//! never passed.

pub mod facts;

use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

pub const RECIPE: &str = "run.pass_conditions";
pub const VERSION: u64 = 1;
/// The modules whose runs are judged.
pub const JUDGED: [&str; 2] = ["random", "mimo_random"];

/// What a test asks of its run: the recipe's parameters.
#[derive(Debug, Clone, PartialEq)]
pub struct Terms {
    /// The share of the control lines inside their alarm lines.
    pub lines_percent: f64,
    /// The share of the time at full level with that share of lines inside; not judged
    /// for when it is not stated.
    pub time_percent: Option<f64>,
    /// The time at full level; the run's own schedule's when it is not stated.
    pub full_level_s: Option<f64>,
    /// How far over its limit a limit gauge may read.
    pub limit_over_db: f64,
    /// Whether an alarm fails the run. One is counted and shown either way.
    pub no_alarms: bool,
}

/// The parameters the recipe takes.
pub const PARAMETERS: [&str; 5] = [
    "lines_percent",
    "time_percent",
    "full_level_s",
    "limit_over_db",
    "alarms",
];

impl Terms {
    pub fn read(p: &Map<String, Value>) -> Result<Terms, String> {
        if let Some(k) = p.keys().find(|k| !PARAMETERS.contains(&k.as_str())) {
            return Err(format!(
                "{RECIPE} has no parameter \"{k}\"; it takes {}.",
                PARAMETERS.join(", ")
            ));
        }
        let number = |name: &str, ok: fn(f64) -> bool, range: &str| match p.get(name) {
            None | Some(Value::Null) => Ok(None),
            Some(v) => v
                .as_f64()
                .filter(|v| v.is_finite() && ok(*v))
                .map(Some)
                .ok_or_else(|| format!("\"{name}\" of {RECIPE} is {range}.")),
        };
        let percent = |v: f64| v > 0.0 && v <= 100.0;
        Ok(Terms {
            lines_percent: number("lines_percent", percent, "over 0 and at most 100")?
                .unwrap_or(100.0),
            time_percent: number("time_percent", percent, "over 0 and at most 100")?,
            full_level_s: number("full_level_s", |v| v > 0.0, "over 0 seconds")?,
            limit_over_db: number("limit_over_db", |v| (0.0..=6.0).contains(&v), "0 to 6 dB")?
                .unwrap_or(0.0),
            no_alarms: match p.get("alarms") {
                None | Some(Value::Null) => false,
                Some(v) if v == "recorded" => false,
                Some(v) if v == "none" => true,
                Some(_) => {
                    return Err(format!(
                        "\"alarms\" of {RECIPE} is \"none\" or \"recorded\"."
                    ))
                }
            },
        })
    }
}

/// How many lines were judged and how many were inside.
#[derive(Debug, Clone, PartialEq)]
pub struct Share {
    pub label: String,
    pub channel: Option<u32>,
    pub judged: u64,
    pub within: u64,
}

impl Share {
    fn percent(&self) -> f64 {
        100.0 * self.within as f64 / self.judged as f64
    }
}

/// A limit gauge's highest reading over its limit, any line; below 0 it is inside.
#[derive(Debug, Clone, PartialEq)]
pub struct Limit {
    pub label: String,
    pub channel: u32,
    pub over_db: Result<f64, String>,
}

/// One stretch of the time at full level: the least share of lines inside of any control.
pub type Stretches = Result<Vec<f64>, String>;

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Alarms {
    /// At full level.
    pub at_level: u64,
    /// On the way there.
    pub before: u64,
    /// One began on the way there, and the log, of a run before an alarm's end was
    /// written, does not say whether it stood at full level.
    pub unknown: bool,
}

/// What a run's record says, as far as the conditions ask.
#[derive(Debug, Clone, PartialEq)]
pub struct Facts {
    pub module: String,
    pub run_uid: String,
    /// The outcome's reason: `completed`, or why it was not.
    pub reason: String,
    pub message: String,
    /// The time at full level, and what the schedule asked for.
    pub full_level_s: Option<f64>,
    pub scheduled_s: Option<f64>,
    pub controls: Vec<Share>,
    pub judged_on: String,
    /// The least percent of lines inside, for each stretch of the time at full level.
    pub stretches: Stretches,
    /// How long one stretch is, in words.
    pub stretch: String,
    pub limits: Vec<Limit>,
    pub alarms: Result<Alarms, String>,
}

/// The recipe's digest: of what version 1 judges.
pub fn digest() -> String {
    hex(b"run.pass_conditions/1 completed; full_level_s; lines_percent; time_percent; limit_over_db; alarms")
}

fn hex(b: &[u8]) -> String {
    Sha256::digest(b)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// Whether a run of `module` can be judged; the words when it cannot.
pub fn no_judgment(module: &str) -> Option<String> {
    (!JUDGED.contains(&module)).then(|| {
        format!(
            "No judgment exists yet for {module} runs, so a person reads the run and decides. \
             Random and MIMO Random runs are judged."
        )
    })
}

/// The verdict on a run nothing can be read of: Not Judged, with why.
pub fn not_judged(why: &str, terms: &Map<String, Value>) -> Value {
    sealed(
        Value::Null,
        Vec::new(),
        vec![why.to_owned()],
        Vec::new(),
        terms,
    )
}

/// Judge a run, in the shape of a recipe's verdict. Any condition that fails fails it; one
/// that cannot be judged leaves it Not Judged.
pub fn judge(f: &Facts, terms: &Terms, stated: &Map<String, Value>) -> Value {
    let run = json!({"module": f.module, "run_uid": f.run_uid});
    if let Some(why) = no_judgment(&f.module) {
        return sealed(run, Vec::new(), vec![why], Vec::new(), stated);
    }
    let mut checks = Vec::new();
    let mut reasons = Vec::new();
    let mut say = |criterion: &str,
                   of: (Option<u32>, Option<&str>),
                   measure: &str,
                   test: &str,
                   limit: Value,
                   measured: Result<(bool, Value), String>| {
        let (result, measured, why) = match measured {
            Ok((true, v)) => ("pass", v, None),
            Ok((false, v)) => ("fail", v, None),
            Err(why) => ("not_judged", Value::Null, Some(why)),
        };
        if let Some(why) = &why {
            reasons.push(match of.1 {
                Some(l) => format!("{criterion}, {l}: {why}"),
                None => format!("{criterion}: {why}"),
            });
        }
        checks.push(
            json!({"criterion": criterion, "channel": of.0, "label": of.1,
                           "measure": measure, "test": test, "limit": limit,
                           "measured": measured, "result": result, "why": why}),
        );
    };

    say(
        "run completed",
        (None, None),
        "end",
        "is",
        json!("completed"),
        Ok((f.reason == "completed", json!(f.reason))),
    );

    let wanted = terms.full_level_s.or(f.scheduled_s).filter(|s| *s > 0.0);
    say(
        "time at full level",
        (None, None),
        "seconds",
        "at least",
        json!(wanted),
        match (wanted, f.full_level_s) {
            (None, _) => Err("neither the test nor the run's schedule states a time".into()),
            (Some(_), None) => Ok((false, json!(0.0))),
            // A schedule's time is counted in whole loops: a rounding is no shortfall.
            (Some(w), Some(got)) => Ok((got >= w * (1.0 - 1e-6), json!(got))),
        },
    );

    if f.controls.is_empty() {
        say(
            "control inside tolerance",
            (None, None),
            "percent of lines",
            "at least",
            json!(terms.lines_percent),
            Err("the run's outcome holds no control judged at full level".into()),
        );
    }
    for c in &f.controls {
        say(
            "control inside tolerance",
            (c.channel, Some(&c.label)),
            "percent of lines",
            "at least",
            json!(terms.lines_percent),
            if c.judged == 0 {
                Err("no line of it was judged".into())
            } else {
                Ok((
                    c.percent() >= terms.lines_percent - 1e-9,
                    json!(tenth(c.percent())),
                ))
            },
        );
    }

    let mut open = Vec::new();
    match terms.time_percent {
        None => open.push("the share of time inside tolerance"),
        Some(wanted) => {
            let got = f.stretches.clone().and_then(|s| {
                if s.is_empty() {
                    return Err("the record holds no stretch at full level".into());
                }
                let inside = s
                    .iter()
                    .filter(|p| **p >= terms.lines_percent - 1e-9)
                    .count();
                let percent = 100.0 * inside as f64 / s.len() as f64;
                Ok((percent >= wanted - 1e-9, json!(tenth(percent))))
            });
            say(
                "control inside tolerance over time",
                (None, None),
                "percent of time",
                "at least",
                json!(wanted),
                got,
            );
        }
    }

    for l in &f.limits {
        say(
            "limit gauge inside its limit",
            (Some(l.channel), Some(&l.label)),
            "dB over",
            "at most",
            json!(terms.limit_over_db),
            l.over_db
                .clone()
                .map(|db| (db <= terms.limit_over_db + 1e-9, json!(hundredth(db)))),
        );
    }

    if terms.no_alarms {
        say(
            "no alarm at full level",
            (None, None),
            "alarms",
            "at most",
            json!(0),
            f.alarms.clone().and_then(|a| {
                if a.at_level == 0 && a.unknown {
                    return Err("an alarm began before full level, and the run's log, from \
                                before an alarm's end was written, does not say when it ended"
                        .into());
                }
                Ok((a.at_level == 0, json!(a.at_level)))
            }),
        );
    } else {
        open.push("alarms");
    }
    let mut v = sealed(run, checks, reasons, open, stated);
    v["judged_on"] = json!(f.judged_on);
    v["stretch"] = json!(f.stretch);
    v["alarms"] = match &f.alarms {
        Ok(a) => json!({"at_level": a.at_level, "before": a.before}),
        Err(_) => Value::Null,
    };
    v["seal"] = json!(seal(&v));
    v
}

fn tenth(v: f64) -> f64 {
    (v * 10.0).floor() / 10.0
}

fn hundredth(v: f64) -> f64 {
    (v * 100.0).ceil() / 100.0
}

fn sealed(
    run: Value,
    checks: Vec<Value>,
    reasons: Vec<String>,
    open: Vec<&str>,
    stated: &Map<String, Value>,
) -> Value {
    let count = |r: &str| checks.iter().filter(|c| c["result"] == r).count();
    let (passed, failed, open_checks) = (count("pass"), count("fail"), count("not_judged"));
    let verdict = if failed > 0 {
        "fail"
    } else if open_checks > 0 || checks.is_empty() {
        "not_judged"
    } else {
        "pass"
    };
    let departures: Vec<Value> = stated
        .iter()
        .map(|(k, v)| json!({"name": k, "kind": "changed", "value": v}))
        .collect();
    let mut v = json!({
        "recipe": {"id": RECIPE, "version": VERSION, "digest": digest()},
        "judged_by": "control service", "run": run, "verdict": verdict,
        "counts": {"passed": passed, "failed": failed, "not_judged": open_checks},
        "checks": checks, "reasons": reasons, "not_asked": open,
        "limits": "as_recipe", "departures": departures,
    });
    v["seal"] = json!(seal(&v));
    v
}

/// The digest of a verdict without its seal: a verdict changed later no longer matches. It
/// is no signature.
pub fn seal(v: &Value) -> String {
    let mut v = v.clone();
    if let Some(o) = v.as_object_mut() {
        o.remove("seal");
    }
    format!("sha256:{}", hex(v.to_string().as_bytes()))
}
