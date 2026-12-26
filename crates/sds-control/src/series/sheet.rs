//! What a person reads before they sign, in words made from the values the service enforces
//! (docs/series.md, "What a Signature Shows"). Nothing here is written beside a value: a value
//! changed changes its words. An author's own text is apart from them, as notes.

use super::given::{Allowed, Given, ModelFrom, Recipe};
use super::rules::Rule;
use super::signing::Kept;
use super::tailored::{Change, Curve};
use crate::judgment;
use crate::mimo::setup::MimoSetup;
use hertzforge_article_model::header::Gates;
use hertzforge_mimo_random::service::{
    CHECK_BURST_S, START_AT_LEVEL_DB, START_LINES_OUT, START_LINE_DB,
};
use serde_json::{json, Value};

/// The share of a drive's ceiling the check, like identification, stays under.
const CHECK_SHARE: f64 = 0.1;
/// Heading of an author's own text.
pub const NOTES: &str = "The author's notes. Not part of what is signed: no rule reads them.";

/// One test's setup as the service reads it.
pub struct Shown<'a> {
    pub setup: &'a MimoSetup,
    /// The reference it plays, at full level, control by control.
    pub curves: &'a [Curve],
    pub gauge: &'a dyn Fn(u32) -> String,
    pub unit: &'a dyn Fn(u32) -> String,
}

/// A number as short as it can be written without losing what it is.
pub(super) fn num(x: f64) -> String {
    let r = (x * 1e9).round() / 1e9;
    if r == 0.0 && x != 0.0 {
        format!("{x:e}")
    } else {
        format!("{r}")
    }
}

/// A measured or computed number, to three figures.
fn about(x: f64) -> String {
    if x == 0.0 || !x.is_finite() {
        return num(x);
    }
    let digits = (2 - x.abs().log10().floor() as i32).clamp(0, 9) as usize;
    let s = format!("{x:.digits$}");
    if digits == 0 {
        s
    } else {
        s.trim_end_matches('0').trim_end_matches('.').to_owned()
    }
}

fn percent(share: f64) -> String {
    format!("{} percent", num(share * 100.0))
}

fn time(s: f64) -> String {
    if s < 120.0 {
        return format!("{} s", num(s));
    }
    let (m, rest) = ((s / 60.0).floor(), s % 60.0);
    if rest < 1e-9 {
        format!("{} min", num(m))
    } else {
        format!("{} min {} s", num(m), num(rest))
    }
}

fn hz(low: f64, high: Option<f64>) -> String {
    match high {
        Some(h) => format!("{} to {} Hz", num(low), num(h)),
        None => format!("{} Hz and above", num(low)),
    }
}

fn names(v: &[String]) -> String {
    if v.is_empty() {
        "no gauge".to_owned()
    } else {
        v.join(", ")
    }
}

fn row(name: &str, words: Vec<String>) -> Value {
    json!({"name": name, "words": words})
}

/// `[below, above]` in dB.
fn band(b: [f64; 2]) -> String {
    if b[0] == b[1] {
        format!("{} dB either side", num(b[0]))
    } else {
        format!("{} dB below to {} dB above", num(b[0]), num(b[1]))
    }
}

/// Rows that say the same of several channels say it once.
fn together(of: Vec<(String, String)>) -> Vec<String> {
    let mut out: Vec<(Vec<String>, String)> = Vec::new();
    for (name, says) in of {
        match out.iter_mut().find(|(_, s)| *s == says) {
            Some((n, _)) => n.push(name),
            None => out.push((vec![name], says)),
        }
    }
    out.into_iter()
        .map(|(n, s)| format!("{}: {s}", n.join(", ")))
        .collect()
}

/// The rms of a reference.
fn rms(c: &Curve) -> f64 {
    let df = c
        .frequency_hz
        .windows(2)
        .next()
        .map_or(0.0, |w| w[1] - w[0]);
    (c.psd.iter().sum::<f64>() * df).sqrt()
}

/// A setup's levels in order, dB from full level, each with its time; none where a person
/// steps it.
pub fn levels(s: &MimoSetup) -> Vec<(f64, Option<f64>)> {
    let last = s.schedule.levels.len().saturating_sub(1);
    let all = s.schedule.levels.iter().enumerate();
    all.map(|(k, (db, dwell))| {
        let full = (k == last).then_some(s.schedule.full_level_s);
        (*db, full.or(*dwell))
    })
    .collect()
}

/// What a test does to the article, as `kept` or, before it is tailored, as prepared.
pub fn of_test(given: &Given, i: usize, kept: Option<&Kept>, shown: &Shown<'_>) -> Value {
    let test = &given.tests[i];
    let s = shown.setup;
    let said = &given.raw["series"]["tests"][i];
    let spec = &said["specification"];
    let text = |v: &Value| v.as_str().unwrap_or_default().trim().to_owned();
    let mut rows = Vec::new();

    let named = [text(&spec["object"]), text(&spec["name"])];
    let named = named.iter().find(|n| !n.is_empty()).cloned();
    let mut words = vec![format!(
        "{}, revision {}",
        named.unwrap_or_else(|| "Not named".to_owned()),
        match text(&spec["revision"]) {
            r if r.is_empty() => "not stated".to_owned(),
            r => r,
        }
    )];
    if let Some(k) = kept {
        words.push(format!("Tailored: revision {}", k.tailored.revision));
        words.extend(k.tailored.changes.iter().map(change));
        if k.tailored.changes.is_empty() {
            words.push("Nothing is changed.".to_owned());
        }
    }
    rows.push(row("Specification", words));

    let unit_of = |c: &Curve| {
        let row = s
            .controls
            .iter()
            .find(|r| (shown.gauge)(r.channel) == c.gauge);
        row.map_or_else(String::new, |r| r.unit.clone())
    };
    let full: Vec<(&str, f64, String)> = shown
        .curves
        .iter()
        .map(|c| (c.gauge.as_str(), rms(c), unit_of(c)))
        .collect();
    let at = |db: f64| {
        full.iter()
            .map(|(_, v, u)| (v * 10f64.powf(db / 20.0), u))
            .fold(None::<(f64, &String)>, |a, b| match a {
                Some(a) if a.0 >= b.0 => Some(a),
                _ => Some(b),
            })
            .map_or_else(String::new, |(v, u)| format!("{} {u} rms", about(v)))
    };
    let ends = shown.curves.iter().filter_map(|c| {
        let f = &c.frequency_hz;
        Some((*f.first()?, *f.last()?))
    });
    let (low, high) = ends.fold((f64::INFINITY, 0f64), |a, b| (a.0.min(b.0), a.1.max(b.1)));
    rows.push(row(
        "Plays",
        vec![format!(
            "MIMO Random, {}, on {} drives at once",
            hz(low, Some(high)),
            s.drives.len()
        )],
    ));
    rows.push(row(
        "Full Level",
        together(
            full.iter()
                .map(|(g, v, u)| {
                    (
                        (*g).to_owned(),
                        format!(
                            "{} {u} rms, with peaks to about {} {u}",
                            about(*v),
                            about(3.0 * v)
                        ),
                    )
                })
                .collect(),
        ),
    ));

    let steps = levels(s);
    rows.push(row(
        "Levels, in Order",
        steps
            .iter()
            .map(|(db, t)| {
                format!(
                    "{}, up to {}: {}",
                    if *db == 0.0 {
                        "Full level".to_owned()
                    } else {
                        format!("{} dB from full level", num(*db))
                    },
                    at(*db),
                    t.map_or("until a person steps it".to_owned(), time)
                )
            })
            .collect(),
    ));
    let whole: f64 = steps.iter().filter_map(|(_, t)| *t).sum();
    rows.push(row(
        "Exposes the Article To",
        vec![
            format!(
                "{} at its levels in one run{}, and two low-level checks, each about {} at its \
                 level and a few seconds more to step up to it. Run again, all of it again.",
                time(whole),
                match s.control.level_ramp_s {
                    0.0 => String::new(),
                    r => format!(", with a ramp of {} to each", time(r)),
                },
                time(CHECK_BURST_S)
            ),
            format!(
                "The checks stay under {} of each drive's ceiling.",
                percent(CHECK_SHARE)
            ),
        ],
    ));
    rows.push(row(
        "Alarm Lines",
        together(
            s.controls
                .iter()
                .map(|c| ((shown.gauge)(c.channel), band(c.alarm_db)))
                .collect(),
        ),
    ));
    let mut words = together(
        s.controls
            .iter()
            .map(|c| ((shown.gauge)(c.channel), band(c.abort_db)))
            .collect(),
    );
    let what = if s.control.abort_on_bands {
        "bands"
    } else {
        "lines"
    };
    let out = match (s.control.max_lines_out, s.control.max_lines_out_percent) {
        (Some(n), _) => format!("{n} {what}"),
        (None, Some(p)) => format!("{} percent of the {what}", num(p)),
        _ => format!("any of the {what}"),
    };
    words.push(format!(
        "The run aborts when more than {out} of a control stay outside for {} loops in a row, and \
         ramps down in {}.",
        s.control.max_loops_out,
        time(s.control.shutdown_ramp_s)
    ));
    rows.push(row("Abort Lines", words));
    rows.push(row(
        "Limit Gauges",
        if s.limits.is_empty() {
            vec!["None.".to_owned()]
        } else {
            together(
                s.limits
                    .iter()
                    .map(|l| {
                        (
                            (shown.gauge)(l.channel),
                            format!(
                                "held under {} {}²/Hz on every line at full level; aborts {} dB \
                                 above that",
                                num(l.ceiling),
                                (shown.unit)(l.channel),
                                num(l.abort_margin_db)
                            ),
                        )
                    })
                    .collect(),
            )
        },
    ));
    rows.push(row(
        "Drives",
        together(
            s.drives
                .iter()
                .map(|d| {
                    let abort = d
                        .abort_vrms
                        .map_or_else(String::new, |v| format!("; aborts above {} V rms", num(v)));
                    let name = match d.label.trim() {
                        "" => (shown.gauge)(d.channel),
                        l => l.to_owned(),
                    };
                    (
                        name,
                        format!(
                            "at most {} V rms and {} V peak{abort}",
                            num(d.ceiling_vrms),
                            num(d.peak_v)
                        ),
                    )
                })
                .collect(),
        ),
    ));
    rows.push(row(
        "Starts",
        vec![format!("{}. {}", test.start_mode.title(), {
            test.start_mode.starts_words()
        })],
    ));
    rows.push(row("Passes If", passes(&test.recipes)));

    let mut notes = Vec::new();
    for (name, v) in [
        ("Environment", &given.raw["series"]["environment"]),
        ("Event", &said["event"]),
        ("Note", &said["note"]),
    ] {
        if !text(v).is_empty() {
            notes.push(json!({"name": name, "text": text(v)}));
        }
    }
    for v in said["pass_conditions"].as_array().into_iter().flatten() {
        if !text(v).is_empty() {
            notes.push(json!({"name": "Pass condition as written", "text": text(v)}));
        }
    }
    json!({"test": test.name, "rows": rows, "notes": notes})
}

fn change(c: &Change) -> String {
    match c {
        Change::Notches {
            start_hz,
            stop_hz,
            depth_db,
        } => format!(
            "Notch, {}, {} dB deep",
            hz(*start_hz, Some(*stop_hz)),
            num(*depth_db)
        ),
        Change::Reference {
            low_hz,
            high_hz,
            coherence,
            phase_deg,
        } => format!(
            "Cross terms written, {}: coherence {} to {}, phase {} to {} degrees",
            hz(*low_hz, Some(*high_hz)),
            num(coherence[0]),
            num(coherence[1]),
            num(phase_deg[0]),
            num(phase_deg[1])
        ),
        Change::Reshape {
            gauge,
            low_hz,
            high_hz,
            up_db,
            down_db,
        } => format!(
            "Level changed at {gauge}, {}: up {} dB, down {} dB",
            hz(*low_hz, Some(*high_hz)),
            num(*up_db),
            num(*down_db)
        ),
    }
}

/// What a test's run must meet, condition by condition.
pub fn passes(recipes: &[Recipe]) -> Vec<String> {
    if recipes.is_empty() {
        return vec![
            "Nothing judges it. A run that reaches its end counts as Not Judged, never as \
             completed."
                .to_owned(),
        ];
    }
    let mut out = Vec::new();
    for r in recipes {
        match (
            r.name == judgment::RECIPE,
            judgment::Terms::read(&r.parameters),
        ) {
            (true, Ok(t)) => {
                out.push("The run reaches its own end.".to_owned());
                out.push(match t.full_level_s {
                    Some(s) => format!("The time at full level is at least {}.", time(s)),
                    None => "The time at full level is at least what its levels state.".to_owned(),
                });
                out.push(format!(
                    "At every control, {} percent of the lines are inside the alarm lines.",
                    num(t.lines_percent)
                ));
                out.push(match t.time_percent {
                    Some(p) => format!(
                        "That holds for {} percent of the time at full level.",
                        num(p)
                    ),
                    None => "That is judged on the whole time at full level, not for how long it \
                             held."
                        .to_owned(),
                });
                out.push(if t.limit_over_db == 0.0 {
                    "No limit gauge is over its limit on any line.".to_owned()
                } else {
                    format!(
                        "No limit gauge is over its limit by more than {} dB on any line.",
                        num(t.limit_over_db)
                    )
                });
                out.push(if t.no_alarms {
                    "There is no alarm at full level.".to_owned()
                } else {
                    "An alarm at full level is recorded and does not fail it.".to_owned()
                });
            }
            _ => {
                let with: Vec<String> = r
                    .parameters
                    .iter()
                    .map(|(k, v)| format!("{k} {v}"))
                    .collect();
                out.push(format!(
                    "The recipe {}, version {}{}, passes it{}.",
                    r.name,
                    r.version,
                    r.digest
                        .as_ref()
                        .map_or_else(String::new, |d| format!(" ({d})")),
                    if with.is_empty() {
                        String::new()
                    } else {
                        format!(", with {}", with.join(", "))
                    }
                ));
            }
        }
    }
    out
}

/// The policy's classes, each with who may allow a change and within what, and the limits that
/// hold for every tailored test whatever is allowed.
pub fn policy(given: &Given) -> Value {
    let c = &given.policy.classes;
    let who = |a: Allowed| match a {
        Allowed::NotAllowed => "Not allowed",
        Allowed::WithPerson => "Only with a person",
        Allowed::WithoutPerson => "By rule, without a person",
    };
    let of = |name: &str, a: Allowed, within: Vec<String>| {
        json!({"name": name, "allowed": a, "who": who(a),
               "within": if a == Allowed::NotAllowed { Vec::new() } else { within }})
    };
    let mut notches = vec![match c.notches.most {
        Some(n) => format!("At most {n}"),
        None => "Any number".to_owned(),
    }];
    notches.extend(c.notches.bands.iter().map(|b| {
        format!(
            "{}: at most {} dB deep and {} wide{}. {}, {}",
            hz(b.low, b.high),
            num(b.deepest_db),
            match num(b.widest_octaves).as_str() {
                "1" => "1 octave".to_owned(),
                n => format!("{n} octaves"),
            },
            b.limit_channel
                .as_ref()
                .map_or_else(String::new, |l| format!(", with limit gauge {l}")),
            b.owner,
            b.basis
        )
    }));
    notches.extend(
        c.notches
            .never
            .iter()
            .map(|[l, h]| format!("Never in {}", hz(*l, Some(*h)))),
    );
    let cross = c.reference.bands.iter().map(|b| {
        format!(
            "{}: coherence {} to {}, phase {} to {} degrees",
            hz(b.low, Some(b.high)),
            num(b.coherence[0]),
            num(b.coherence[1]),
            num(b.phase_deg[0]),
            num(b.phase_deg[1])
        )
    });
    let mut levels = vec![format!("At {}", names(&c.reshape.gauges))];
    levels.extend(c.reshape.bands.iter().map(|b| {
        format!(
            "{}: up at most {} dB, down at most {} dB",
            hz(b.low, Some(b.high)),
            num(b.up_db),
            num(b.down_db)
        )
    }));
    json!({
        "changes": [
            of("Which Gauges Control", c.feasibility.state,
               vec![format!("Chosen from {}", names(&c.feasibility.gauges))]),
            of("Notches", c.notches.state, notches),
            of("Cross Terms", c.reference.state, cross.collect()),
            of("Levels", c.reshape.state, levels),
        ],
        "always": [
            format!("The predicted response stays under {} of each gauge's limit.",
                    percent(c.feasibility.response_share)),
            format!("The predicted drive stays under {} of each drive's ceiling.",
                    percent(c.feasibility.drive_share)),
            "A test whose prediction is over either stops the series for a person.".to_owned(),
        ],
    })
}

/// What a rule stops the series for whatever the terms say, in words; none for a rule that
/// goes on, or that a term decides.
pub fn always_stops(rule: Rule) -> Option<&'static str> {
    Some(match rule {
        Rule::ModelClosing => "Model Finder's closing check does not read Current.",
        Rule::ModelAbrupt => "A step of Model Finder's climb is abrupt.",
        Rule::ModelNotTheOne => "The article model is not the one signed.",
        Rule::ModelEnded => "Model Finder ends early.",
        Rule::TailoredForPerson => "A tailored test is outside what the policy allows by rule.",
        Rule::TailoredRefused => "A tailored test is not one the policy allows at all.",
        Rule::NotTailored => "A test cannot be tailored.",
        Rule::RevisionChanged => "A tailored test is not as it was signed.",
        Rule::BeforeAlarm | Rule::AfterAlarm => {
            "A check raises an alarm: its reading is over the upper gate, one gain explains the \
             difference, one gauge differs from the rest, a resonance has come or gone, or an \
             earlier hold on the setup is still open."
        }
        Rule::BeforeChanged | Rule::AfterChanged | Rule::AfterChangedDuring => {
            "A check reads Changed."
        }
        Rule::BeforeSetupFault | Rule::AfterSetupFault => {
            "A gauge has moved, been added or is missing."
        }
        Rule::BeforeBurst | Rule::AfterBurst => "A check cannot be judged twice running.",
        Rule::BeforeNotThis | Rule::AfterNotThis => "A check is not of the test it stands beside.",
        Rule::RunRecipe => "A test does not meet a pass condition.",
        Rule::RunNotJudged => "A pass condition of a test cannot be judged.",
        Rule::RunNotStarted => "A test does not start.",
        Rule::RunHeld => "A test holds for a person at its start.",
        Rule::RunEnded => "A test ends early, or an abort ends it.",
        Rule::RunAbove => "A test started higher than it was allowed.",
        Rule::StepFailed | Rule::BeforeFailed => "A step cannot be carried out.",
        Rule::PersonStopped => "Somebody asks for a stop.",
        Rule::SeatLost => "Nobody is in control when a step is due.",
        Rule::RevisionDeclined | Rule::SigningDeclined => "A person does not sign.",
        Rule::BeforeDrifted
        | Rule::AfterDrifted
        | Rule::BeforeCompared
        | Rule::AfterCompared
        | Rule::ModelCurrent
        | Rule::ModelOtherUnit
        | Rule::TailoredInside
        | Rule::RevisionAsSigned
        | Rule::BeforeCurrent
        | Rule::BeforeDriftedStep
        | Rule::BeforeComparedStep
        | Rule::BeforeBurstAgain
        | Rule::RunCompleted
        | Rule::AfterCurrent
        | Rule::AfterDriftedStep
        | Rule::AfterComparedStep
        | Rule::AfterBurstAgain => return None,
    })
}

/// What an agent may do and may not (docs/series.md, "What an Agent May Do").
pub const AGENT: [&str; 2] = [
    "An agent may read the series and its record, judge a finished run, ask for a stop, and \
     propose one of a stop's releases for a person to take or put aside.",
    "An agent may not load, sign, decline, start, release or put down a series, whatever level it \
     was handed.",
];

/// How a check is judged, by the gates of a model without a repeat of its own and the range a
/// repeat may set them in.
fn gates() -> Vec<String> {
    let g = Gates::default();
    vec![
        format!(
            "A check reads Current while the response differs from the model's by less than {}, \
             and Changed above {}. Between them it reads Drifted. The difference is the larger \
             of two: the worst third-octave band of all gauges together, and the worst of any \
             one gauge.",
            percent(g.current_below),
            percent(g.changed_above)
        ),
        "A model measured with a repeat sets its own gates from it, up to twice as wide. The \
         record of each check states the gates it was judged by."
            .to_owned(),
    ]
}

/// The terms a series file did not state, with what is taken in their place.
fn unsaid(given: &Given) -> Vec<String> {
    let mut out = Vec::new();
    let raw = &given.raw;
    if raw["on_drifted"].is_null() {
        out.push("What a Drifted check does is not stated, so it stops for a person.".to_owned());
    }
    if raw["on_compared"].is_null() {
        out.push(
            "What a check that can only compare does is not stated, so it stops for a person."
                .to_owned(),
        );
    }
    if raw["policy"]["two_people"].is_null() {
        out.push(
            "The policy does not state who may give the second signature, so it takes another \
             person than the first."
                .to_owned(),
        );
    }
    for (i, t) in given.tests.iter().enumerate() {
        if raw["tests"][i]["start_mode"].is_null() {
            out.push(format!(
                "How {} starts is not stated, so it starts from the model and climbs its own \
                 levels.",
                t.name
            ));
        }
    }
    out
}

/// What no judgment made before a measurement can tell, so a signature does not rest on it.
fn later(given: &Given) -> Vec<&'static str> {
    let mut out = Vec::new();
    if matches!(given.model, ModelFrom::Find { .. }) {
        out.push(
            "What the model of the article is, and whether these tests can run from it: it is \
             measured after the first signature.",
        );
    }
    out.extend([
        "Whether the article still answers as its model says: the check before each test \
         measures it.",
        "Whether every gauge and drive works and stands clear of the noise: the same check \
         measures it.",
        "Whether the drive each test needs stays under its limits: it is predicted from the \
         model before the second signature, and measured only as the test climbs.",
    ]);
    out
}

/// The whole of what a person reads, around the tests' own sheets. `closing` is what the stored
/// model's own closing check leaves open.
pub fn whole(given: &Given, table: &Value, closing: Option<String>, tests: Vec<Value>) -> Value {
    let model = match &given.model {
        ModelFrom::Find {
            setup,
            ceiling_percent,
        } => {
            let with: Vec<String> = setup
                .as_object()
                .into_iter()
                .flatten()
                .map(|(k, v)| format!("{} {v}", k.replace('_', " ")))
                .collect();
            let mut out = vec![format!(
                "Model Finder measures the article at rising levels, to at most {} percent of the \
                 highest response any test asks for. This drives the article before the second \
                 signature.",
                num(*ceiling_percent)
            )];
            if !with.is_empty() {
                out.push(format!("Its setup: {}.", with.join(", ")));
            }
            out
        }
        ModelFrom::Stored { content_hash } => vec![format!(
            "The stored model {content_hash} is read. Nothing is driven before the second \
             signature."
        )]
        .into_iter()
        .chain(closing)
        .collect(),
    };
    let mut stops: Vec<&str> = Vec::new();
    for w in Rule::ALL.iter().filter_map(|r| always_stops(*r)) {
        if !stops.contains(&w) {
            stops.push(w);
        }
    }
    let notes: Vec<Value> = [
        ("Title", &given.raw["series"]["title"]),
        ("Notes", &given.raw["series"]["notes"]),
    ]
    .into_iter()
    .filter_map(|(name, v)| {
        let t = v.as_str()?.trim();
        (!t.is_empty()).then(|| json!({"name": name, "text": t}))
    })
    .collect();
    json!({
        "article": [format!("{}, unit {}", given.design, given.unit)],
        "model": model,
        "table": super::table::words(table),
        "tests": tests,
        "policy": policy(given),
        "gates": gates(),
        "stops": stops,
        "later": later(given),
        "agent": AGENT,
        "unsaid": unsaid(given),
        "notes_are": NOTES,
        "notes": notes,
    })
}

/// The constants the words of a signed term name: a test holds the two to each other.
pub fn at_level_words() -> [String; 3] {
    [
        format!("{} dB under full level", num(-START_AT_LEVEL_DB)),
        format!(
            "more than {} of any control's lines",
            percent(START_LINES_OUT)
        ),
        format!("more than {} dB out", num(START_LINE_DB)),
    ]
}
