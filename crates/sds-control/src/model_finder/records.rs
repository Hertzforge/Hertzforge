//! What a Model Finder run puts in its run folder (`docs/run-folder.md`, "What a Model
//! Finder Run Saves"): the manifest, the channel table, the setup at start (the
//! configuration as accepted, its check with the plan, the protections and the ceiling
//! with who changed them), the law, the log, the streams (every enabled input as read
//! and every drive as the device accepted it), `finder_limit` (the full-level limit), a
//! line in `finder_bursts` for every burst, `finder_outcome` at the end, and the end.
//!
//! The writing is the shared record's ([`crate::record`]), on its own thread; this
//! module only says what is written. The model itself is an article model in the run
//! folder's `model` (`docs/article-model.md`) and holds each level's response, so no
//! result repeats it.

use super::view::{BurstSpectra, Facts};
use crate::protocol::num;
use crate::random::record as rrec;
use crate::record::outcome::{Outcome, Reason};
use crate::record::{tap::TapLink, ArrayValues, Begin, LawFile, ResultArray, StreamSpec};
use crate::station::source_of;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{Caps, DiscoveredDevice};
use hertzforge_module_abi::StationClass;
use serde_json::{json, Map, Value};
use std::path::PathBuf;

/// A record of a result: its name, description, arrays and, for one that repeats, line.
pub type Described = (String, Map<String, Value>, Vec<ResultArray>, Option<Value>);

/// The facts a run's record begins with, before anything is driven.
pub struct StartFacts<'a> {
    pub run_id: &'a str,
    pub run_uid: &'a str,
    pub wire: &'a super::config::WireFinder,
    /// The configuration's check, with its plan.
    pub check: &'a Value,
    pub ceiling: Value,
    pub protections: Value,
    pub narrow_dips: Value,
    pub table: &'a ChannelTable,
    pub revision: u64,
    pub class: StationClass,
    pub sim: Value,
    pub provenance: &'a hertzforge_station::ProvenanceBasis,
    pub devices: &'a [DiscoveredDevice],
    pub caps: &'a Caps,
    pub started_unix: f64,
    pub utc_offset_s: Option<i64>,
    pub streams_off: Option<String>,
    pub law: Option<(Value, Option<LawFile>)>,
}

fn manifest(f: &StartFacts<'_>) -> Map<String, Value> {
    let (w, s) = (f.wire, f.wire.first());
    let e = &s.estimation;
    let mut m = Map::new();
    m.insert("test".into(), Value::from("model_finder"));
    m.insert("run_uid".into(), Value::from(f.run_uid));
    m.insert("run_id".into(), Value::from(f.run_id));
    m.insert("title".into(), Value::from(w.title.as_str()));
    m.insert("operator".into(), Value::from(s.record.operator.as_str()));
    m.insert("article".into(), Value::from(s.record.article.as_str()));
    m.insert("notes".into(), Value::from(s.record.notes.as_str()));
    if let Some((document, clause)) = &s.record.specification {
        m.insert(
            "specification".into(),
            json!({"document": document, "clause": clause}),
        );
    }
    m.insert("source".into(), Value::from(source_of(f.class)));
    m.insert("sim".into(), f.sim.clone());
    m.insert(
        "station".into(),
        rrec::station_member(f.class, f.provenance, f.devices, f.caps),
    );
    m.insert(
        "grid".into(),
        json!({"fs_hz": num(e.fs_hz), "n_pts": e.n_pts, "df_hz": num(s.df_hz()),
               "lines": e.n_pts / 2 + 1}),
    );
    m.insert("build".into(), rrec::build_value(f.provenance.core_build));
    m.insert(
        "armed".into(),
        json!({"unix": f.started_unix, "utc_offset_s": f.utc_offset_s}),
    );
    m.insert(
        "start".into(),
        rrec::start_json(f.started_unix, f.utc_offset_s, 0),
    );
    m.insert(
        "recording".into(),
        match &f.streams_off {
            None => json!({"streams": "on"}),
            Some(why) => json!({"streams": "off", "why": why}),
        },
    );
    m
}

fn setup(f: &StartFacts<'_>) -> Value {
    json!({
        "config": f.wire.raw,
        "check": f.check,
        "resolved": {
            "control": "open loop: each burst's drive is shaped to the reference from the model \
                        in hand and is not corrected while it plays",
            "law": f.wire.law.as_ref().map_or("per-line pseudo-inverse", |(id, _)| id.as_str()),
            "ceiling": f.ceiling,
            "protections": f.protections,
            "narrow_dips": f.narrow_dips,
            "stop": {"depth_db": 40, "ramp_s": num(super::config::STOP_RAMP_S.min(
                f.wire.first().estimation.n_pts as f64 / f.wire.first().estimation.fs_hz)),
                "then": "zero"},
        },
    })
}

fn stream(kind: &str, fs: f64, channels: Vec<Value>, link: TapLink) -> StreamSpec {
    let mut d = Map::new();
    d.insert("kind".into(), Value::from(kind));
    d.insert("fs_hz".into(), num(fs));
    d.insert("channels".into(), Value::Array(channels));
    d.insert("first_station_frame".into(), Value::from(0));
    StreamSpec {
        name: kind.into(),
        description: d,
        link,
    }
}

/// The record a Model Finder run begins with, before anything is driven.
pub fn begin(f: StartFacts<'_>, root: PathBuf, links: (TapLink, TapLink)) -> Begin {
    let fs = f.wire.first().estimation.fs_hz;
    let mut streams = Vec::new();
    if f.streams_off.is_none() {
        let rows = |r: Vec<&hertzforge_channel_table::Channel>| {
            r.into_iter().map(rrec::stream_channel_value).collect()
        };
        streams.push(stream(
            "inputs",
            fs,
            rows(rrec::input_rows(f.table)),
            links.0,
        ));
        let mut d = stream("drives", fs, rows(rrec::drive_rows(f.table)), links.1);
        d.description.insert(
            "output_latency_frames".into(),
            match &f.caps.output_buffer {
                Some(b) => json!({"frames": b.min_lookahead_frames, "how": "declared"}),
                None => json!({"frames": null, "how": "unknown"}),
            },
        );
        streams.push(d);
    }
    Begin {
        root,
        name: format!(
            "{}_model_finder_{}",
            rrec::utc_stamp(f.started_unix),
            f.run_id
        ),
        manifest: manifest(&f),
        table: rrec::table_json(f.table, f.revision),
        setup: setup(&f),
        law: f.law,
        log: Vec::new(),
        streams,
    }
}

/// `[line, width]` as `[width, line]`, a file's order.
fn turned(v: &[f64], width: usize) -> Vec<f64> {
    (0..width)
        .flat_map(|k| v.iter().skip(k).step_by(width).copied())
        .collect()
}

fn f64s(name: &str, shape: Vec<usize>, unit: &str, values: Vec<f64>) -> ResultArray {
    ResultArray {
        name: name.into(),
        shape,
        unit: unit.into(),
        values: ArrayValues::F64(values),
    }
}

/// The unit of the gauges' spectra: empty when they are not all in one unit (the
/// description lists each gauge's).
fn unit_of(gauges: &[(u32, String)]) -> String {
    match gauges.first() {
        Some((_, u)) if gauges.iter().all(|g| g.1 == *u) => rrec::psd_unit(u),
        _ => String::new(),
    }
}

fn described(kind: &str, f: &Facts) -> Map<String, Value> {
    let mut m = Map::new();
    m.insert("kind".into(), Value::from(kind));
    m.insert(
        "abscissa".into(),
        json!({"kind": "frequency", "unit": "Hz", "start": f.band.0 as f64 * f.df_hz, "step": f.df_hz}),
    );
    m.insert(
        "channels".into(),
        json!({"responses": f.gauges.iter().map(|g| g.0).collect::<Vec<_>>(),
               "units": f.gauges.iter().map(|g| g.1.as_str()).collect::<Vec<_>>(),
               "controls": f.controls, "watched": f.watched,
               "drives": f.drives.iter().map(|d| d.0).collect::<Vec<_>>()}),
    );
    m.insert("band".into(), json!([f.band.0, f.band.1]));
    m
}

/// `finder_limit`: the full-level limit in force on every watched gauge.
pub fn limit_result(f: &Facts, limit: &[f64]) -> Described {
    let mut d = described("limit", f);
    d.insert("layout".into(), json!(["watched gauge", "line"]));
    let lines = f.band.1 - f.band.0;
    let a = f64s(
        "limit",
        vec![f.watched, lines],
        &unit_of(&f.gauges[..f.watched]),
        turned(limit, f.watched),
    );
    ("finder_limit".into(), d, vec![a], None)
}

/// A line of `finder_bursts`: the burst as the state reports it, and its spectra at the
/// level it reached. `measured` is NaN for a burst that left no level.
pub fn burst_result(f: &Facts, line: &Value, s: &BurstSpectra) -> Described {
    let mut d = described("finder_burst", f);
    d.insert(
        "layout".into(),
        json!({"asked": ["control", "line"], "predicted": ["gauge", "line"],
               "measured": ["gauge", "line"], "drives": ["drive", "line"]}),
    );
    d.insert(
        "records".into(),
        json!({"n": "the burst's number", "asked_db": "dB under the ceiling",
               "reached_db": "the level it ended at, null when it was not played",
               "outcome": "how it ended", "verdict": "the step's verdict",
               "worst_measured": "its worst line against the full-level limit"}),
    );
    let (lines, gauges, drives) = (f.band.1 - f.band.0, f.gauges.len(), f.drives.len());
    let unit = unit_of(&f.gauges);
    let measured = match &s.measured {
        Some(m) => turned(m, gauges),
        None => vec![f64::NAN; gauges * lines],
    };
    let arrays = vec![
        f64s(
            "asked",
            vec![f.controls, lines],
            &unit_of(&f.gauges[..f.controls]),
            turned(&s.asked, f.controls),
        ),
        f64s(
            "predicted",
            vec![gauges, lines],
            &unit,
            turned(&s.predicted, gauges),
        ),
        f64s("measured", vec![gauges, lines], &unit, measured),
        f64s(
            "drives",
            vec![drives, lines],
            &rrec::psd_unit("V"),
            turned(&s.drives, drives),
        ),
    ];
    ("finder_bursts".into(), d, arrays, Some(line.clone()))
}

/// The members of the state the outcome keeps.
const KEPT: [&str; 13] = [
    "ceiling",
    "protections",
    "narrow_dips",
    "progress",
    "surveys",
    "repeat",
    "resonances",
    "exposure",
    "closing",
    "model",
    "model_problem",
    "record",
    "end",
];

/// `finder_outcome`: how the run ended, the exposure and the stored model, from its last
/// state.
pub fn outcome_result(state: &Value) -> Described {
    let mut d = Map::new();
    d.insert("kind".into(), Value::from("finder_outcome"));
    d.insert("abscissa".into(), Value::Null);
    d.insert("channels".into(), json!([]));
    for k in KEPT {
        d.insert(k.into(), state[k].clone());
    }
    let value = |v: &Value| v.as_f64().unwrap_or(0.0);
    let arrays = vec![
        f64s(
            "driven_s",
            vec![1],
            "s",
            vec![value(&state["exposure"]["driven_s"])],
        ),
        f64s(
            "ceiling_s",
            vec![1],
            "s",
            vec![value(&state["exposure"]["ceiling_s"])],
        ),
        f64s(
            "bursts",
            vec![1],
            "",
            vec![state["bursts"].as_array().map_or(0, Vec::len) as f64],
        ),
    ];
    ("finder_outcome".into(), d, arrays, None)
}

/// The shared outcome words for `end.outcome`.
fn reason_of(outcome: &str) -> Reason {
    match outcome {
        "completed" | "budget" => Reason::Completed,
        "refused_level" | "tripped" => Reason::Protection,
        "climb_ended" | "operator_stop" => Reason::Stop,
        "safe_stop" => Reason::SafeStop,
        "aborted" => Reason::Abort,
        _ => Reason::Fault,
    }
}

/// `end.json`: the end as the state reports it, the frames, the model and the state.
pub fn end_map(run_uid: &str, state: &Value, frames: Option<u64>) -> Map<String, Value> {
    let end = &state["end"];
    let mut m = Map::new();
    m.insert("run_uid".into(), Value::from(run_uid));
    m.insert("run_id".into(), state["run_id"].clone());
    m.insert("end".into(), end.clone());
    m.insert("at_unix".into(), end["at_unix"].clone());
    m.insert(
        "station_frames".into(),
        frames.map_or(Value::Null, Value::from),
    );
    m.insert("model".into(), state["model"].clone());
    m.insert("state".into(), state.clone());
    crate::record::outcome::insert(&mut m, || {
        Outcome::new("model_finder", end)
            .reason(reason_of(end["outcome"].as_str().unwrap_or("")), end)
            .by(end["by"].as_str())
            .duration_s(state["exposure"]["driven_s"].as_f64())
            .judged_on("nothing: a Model Finder run measures and keeps no tolerance")
            .detail("exposure", state["exposure"].clone())
            .detail("model", state["model"].clone())
    });
    m
}
