//! A MIMO TWR run's record (design section 8): what the run folder holds
//! beyond what every module's does. `run.json` with the test, the source as the
//! station states it and the grid; `setup.json` with the configuration as
//! accepted, its derived values and the reference set by digest with its
//! assignment; the law; the streams; and the results, each written through the
//! record's writer, never from the loop thread.

use super::config::WireMt;
use crate::protocol::num;
use crate::random::record::{self as rec, drive_rows, input_rows, Described};
use crate::record::outcome::{round, Judged, Outcome, Verdicts};
use crate::record::{ArrayValues, Begin, ResultArray, StreamSpec};
use crate::shock::record::StationFacts;
use hertzforge_channel_table::{Channel, ChannelTable};
use hertzforge_mimo_twr::{IdentificationRecord, Model, PlayReport, Prediction, RungDrive};
use serde_json::{json, Map, Value};
use std::path::PathBuf;

/// What arm knows when the record opens.
pub struct ArmFacts<'a> {
    pub run_id: &'a str,
    pub run_uid: &'a str,
    pub w: &'a WireMt,
    pub derived: &'a Value,
    pub table: &'a ChannelTable,
    pub revision: u64,
    pub station: &'a StationFacts,
    pub fs_hz: f64,
    pub record_len: usize,
    pub law: Value,
    pub law_file: Option<(String, Vec<u8>)>,
    /// The stored reference set's facts.
    pub reference: &'a Value,
    pub armed_unix: f64,
    pub utc_offset_s: Option<i64>,
    pub streams_off: Option<String>,
}

fn stream_channel(c: &Channel) -> Value {
    rec::stream_channel_value(c)
}

fn text_or_null(s: &str) -> Value {
    Value::from(s)
}

/// The record's opening: folder name, `run.json`, `table.json`, `setup.json`,
/// the law and the streams.
pub fn begin(f: &ArmFacts<'_>, root: PathBuf) -> Begin {
    let w = f.w;
    let mut m = Map::new();
    m.insert("test".into(), Value::from("mimo_twr"));
    m.insert("run_uid".into(), Value::from(f.run_uid));
    m.insert("run_id".into(), Value::from(f.run_id));
    m.insert("title".into(), Value::from(w.title()));
    m.insert("operator".into(), text_or_null(&w.operator));
    m.insert("article".into(), w.article.clone());
    m.insert("notes".into(), text_or_null(&w.notes));
    if !w.specification.is_null() {
        m.insert("specification".into(), w.specification.clone());
    }
    m.insert("source".into(), Value::from(f.station.source));
    if let Some(sim) = &f.station.sim {
        let mut sim = sim.clone();
        if let (Value::Object(s), Some(structure)) = (&mut sim, &w.structure) {
            s.insert("structure".into(), Value::from(structure.as_str()));
        }
        m.insert("sim".into(), sim);
    }
    m.insert("station".into(), f.station.station.clone());
    m.insert(
        "grid".into(),
        json!({"requested_fs_hz": num(w.config.fs_hz), "fs_hz": num(f.fs_hz),
               "record_len": f.record_len, "lines": f.record_len / 2 + 1,
               "df_hz": num(f.fs_hz / f.record_len as f64)}),
    );
    m.insert("build".into(), f.station.build.clone());
    m.insert(
        "armed".into(),
        json!({"unix": f.armed_unix, "utc_offset_s": f.utc_offset_s}),
    );
    m.insert(
        "start".into(),
        rec::start_json(f.armed_unix, f.utc_offset_s, 0),
    );
    m.insert(
        "recording".into(),
        match &f.streams_off {
            None => json!({"streams": "on"}),
            Some(why) => json!({"streams": "off", "why": why}),
        },
    );
    if !w.metadata.is_null() {
        m.insert("metadata".into(), w.metadata.clone());
    }
    let mut streams = Vec::new();
    if let (None, Some((inputs_link, drives_link))) = (&f.streams_off, &f.station.links) {
        let shots = |kind: &str, channels: Vec<Value>| {
            let mut d = Map::new();
            d.insert("kind".into(), Value::from(kind));
            d.insert("fs_hz".into(), num(f.fs_hz));
            d.insert("channels".into(), Value::Array(channels));
            d.insert("first_station_frame".into(), Value::from(0));
            d.insert("shots".into(), Value::Array(Vec::new()));
            d
        };
        streams.push(StreamSpec {
            name: "inputs".into(),
            description: shots(
                "inputs",
                input_rows(f.table)
                    .into_iter()
                    .map(stream_channel)
                    .collect(),
            ),
            link: inputs_link.clone(),
        });
        let mut d = shots(
            "drives",
            drive_rows(f.table)
                .into_iter()
                .map(stream_channel)
                .collect(),
        );
        d.insert(
            "output_latency_frames".into(),
            f.station.output_latency.clone(),
        );
        streams.push(StreamSpec {
            name: "drives".into(),
            description: d,
            link: drives_link.clone(),
        });
    }
    let setup = json!({
        "test": "mimo_twr",
        "config": w.raw,
        "derived": f.derived,
        "reference": f.reference,
        "structure": w.structure,
    });
    let law_file = f
        .law_file
        .as_ref()
        .map(|(sha, bytes)| (format!("{sha}.wasm"), bytes.clone()));
    Begin {
        root,
        name: format!("{}_mimo_twr_{}", rec::utc_stamp(f.armed_unix), f.run_id),
        manifest: m,
        table: rec::table_json(f.table, f.revision),
        setup,
        law: Some((f.law.clone(), law_file)),
        log: Vec::new(),
        streams,
    }
}

fn f64s(name: &str, shape: Vec<usize>, unit: &str, values: Vec<f64>) -> ResultArray {
    ResultArray {
        name: name.into(),
        shape,
        unit: unit.into(),
        values: ArrayValues::F64(values),
    }
}

fn described(kind: &str, abscissa: Value, channels: Value, words: &str) -> Map<String, Value> {
    let mut m = Map::new();
    m.insert("kind".into(), Value::from(kind));
    m.insert("abscissa".into(), abscissa);
    m.insert("channels".into(), channels);
    m.insert("description".into(), Value::from(words));
    m
}

fn sample_axis(fs_hz: f64) -> Value {
    json!({"kind": "time", "unit": "s", "start": 0.0, "step": 1.0 / fs_hz})
}

fn grid_axis(df_hz: f64) -> Value {
    json!({"kind": "frequency", "unit": "Hz", "start": 0.0, "step": df_hz})
}

/// The channels the results name, by their table ids, with their units.
pub struct Names {
    pub controls: Vec<String>,
    pub monitors: Vec<String>,
    pub limits: Vec<String>,
    pub drives: Vec<String>,
    pub units: Vec<String>,
    pub fs_hz: f64,
    pub record_len: usize,
}

impl Names {
    pub fn of(w: &WireMt, table: &ChannelTable, fs_hz: f64, record_len: usize) -> Names {
        use hertzforge_mimo_twr::ChannelRole as R;
        let of = |r: R| -> Vec<String> {
            w.config
                .channels
                .iter()
                .filter(|c| c.role == r)
                .map(|c| c.channel.clone())
                .collect()
        };
        let controls = of(R::Control);
        let units = controls
            .iter()
            .map(|id| {
                table
                    .channels
                    .iter()
                    .find(|c| c.index.to_string() == *id)
                    .map_or_else(String::new, |c| c.units.name().to_owned())
            })
            .collect();
        Names {
            controls,
            monitors: of(R::Monitor),
            limits: of(R::Limit),
            drives: of(R::Drive),
            units,
            fs_hz,
            record_len,
        }
    }

    fn unit(&self) -> &str {
        self.units.first().map_or("", String::as_str)
    }
}

/// The reference: each control's column of the stored set as imported, then
/// as conditioned at full level (`target`), on the record's grid; after the
/// controls, each monitor that has a column (`monitors`, by channel, each
/// `record_len` samples).
pub fn reference_results(
    reference_full: &[f64],
    monitors: &[(&str, &[f64])],
    names: &Names,
) -> Vec<Described> {
    let (nc, n) = (names.controls.len(), names.record_len);
    if reference_full.len() != nc * n || monitors.iter().any(|(_, m)| m.len() != n) {
        return Vec::new();
    }
    let mut responses = names.controls.clone();
    responses.extend(monitors.iter().map(|(c, _)| (*c).to_owned()));
    let mut values = reference_full.to_vec();
    for (_, m) in monitors {
        values.extend_from_slice(m);
    }
    let mut d = described(
        "transient_reference",
        sample_axis(names.fs_hz),
        json!({"responses": responses}),
        if monitors.is_empty() {
            "each control's reference as conditioned (mean removed, filtered, ends fixed, the \
             quiet lead-in and lead-out added), at full level, time from the record's start"
        } else {
            "each control's reference as conditioned (mean removed, filtered, ends fixed, the \
             quiet lead-in and lead-out added), then each monitor's that has one, at full level, \
             time from the record's start"
        },
    );
    d.insert("level_db".into(), num(0.0));
    vec![(
        "reference".to_owned(),
        d,
        vec![f64s(
            "reference",
            vec![responses.len(), n],
            names.unit(),
            values,
        )],
    )]
}

/// The identification: the transfer function matrix (control response over
/// drive, EU per volt), each control's multiple coherence, and its facts.
pub fn identification_results(id: &IdentificationRecord, names: &Names) -> Vec<Described> {
    let m: &Model = &id.model;
    let (lines, rows, cols) = m.response.dims();
    let mut out = Vec::new();
    // The engine holds the matrix line by line; the record holds it as the
    // other modules do, response by reference by line.
    let data = m.response.data();
    let mut frf: Vec<(f64, f64)> = Vec::with_capacity(data.len());
    for r in 0..rows {
        for c in 0..cols {
            for k in 0..lines {
                let v = data[(k * rows + r) * cols + c];
                frf.push((v.re, v.im));
            }
        }
    }
    out.push((
        "identification_frf".to_owned(),
        described(
            "frf",
            grid_axis(m.grid_df_hz),
            json!({"responses": names.controls, "references": names.drives}),
            "each control's response to each drive, on the identification's grid, EU per volt",
        ),
        vec![ResultArray {
            name: "values".into(),
            shape: vec![rows, cols, lines],
            unit: format!("{}/V", names.unit()),
            values: ArrayValues::C128(frf),
        }],
    ));
    out.push((
        "identification_coherence".to_owned(),
        described(
            "coherence",
            grid_axis(m.grid_df_hz),
            json!({"responses": names.controls}),
            "each control's multiple coherence over every drive, on the identification's grid",
        ),
        vec![
            f64s("values", vec![rows, lines], "", m.coherence.clone()),
            f64s(
                "trusted",
                vec![rows, lines],
                "",
                m.trusted.iter().map(|t| f64::from(u8::from(*t))).collect(),
            ),
        ],
    ));
    let mut facts = described(
        "identification",
        grid_axis(m.grid_df_hz),
        json!({"responses": names.controls, "references": names.drives}),
        "the identification's level and rule, its grid, and the condition number by line",
    );
    facts.insert(
        "facts".into(),
        json!({"level_rule": id.level_rule.as_str(), "level_db_setting": num(id.level_db_setting),
               "level_db": num(id.level_db), "probe_drive_vrms": num(id.probe_drive_vrms),
               "probe_control_level_db": id.probe_control_level_db.iter().map(|x| num(*x)).collect::<Vec<_>>(),
               "drive_vrms": id.drive_vrms.iter().map(|x| num(*x)).collect::<Vec<_>>(),
               "control_level_db": id.control_level_db.iter().map(|x| num(*x)).collect::<Vec<_>>(),
               "grid_points": id.grid_points, "grid_df_hz": num(id.grid_df_hz),
               "blocks": id.blocks, "overlap": num(id.overlap),
               "coherence_floor": num(id.coherence_floor),
               "trusted_pct": id.trusted_pct.iter().map(|x| num(*x)).collect::<Vec<_>>(),
               "probe_frames": id.probe_frames, "frames": id.frames, "seconds": num(id.seconds)}),
    );
    out.push((
        "identification".to_owned(),
        facts,
        vec![f64s("condition", vec![lines], "", m.condition.clone())],
    ));
    out
}

/// The prediction: each control's unreachable part against its gate, each
/// drive's predicted peak and rms against its ceiling, the condition by line,
/// and any hold's answers.
pub fn prediction_result(p: &Prediction, answers: &[hertzforge_mimo_twr::HoldAnswer]) -> Described {
    let mut d = described(
        "mimo_twr_prediction",
        grid_axis(p.grid_df_hz),
        json!({"responses": p.controls.iter().map(|c| c.channel.clone()).collect::<Vec<_>>(),
               "references": p.drives.iter().map(|c| c.channel.clone()).collect::<Vec<_>>()}),
        "the prediction before any play at test level: per control the part of its reference \
         the drives cannot reach, percent of its rms, against its gate; per drive the full-level \
         peak and rms voltage against its ceiling; the condition number by line",
    );
    d.insert("prediction".into(), super::view::prediction_json(p));
    d.insert(
        "hold_answers".into(),
        serde_json::to_value(answers).unwrap_or(Value::Null),
    );
    (
        "prediction".to_owned(),
        d,
        vec![
            f64s(
                "unreachable_pct",
                vec![p.controls.len()],
                "%",
                p.controls.iter().map(|c| c.unreachable_pct).collect(),
            ),
            f64s(
                "drive_peak_v",
                vec![p.drives.len()],
                "V",
                p.drives.iter().map(|d| d.peak_v).collect(),
            ),
            f64s(
                "drive_rms_v",
                vec![p.drives.len()],
                "V",
                p.drives.iter().map(|d| d.rms_v).collect(),
            ),
            f64s(
                "condition",
                vec![p.condition.len()],
                "",
                p.condition.clone(),
            ),
        ],
    )
}

/// One judged play: each control's errors (rms, peak, spectral), its verdict,
/// and the row as `mimo_twr.plays` gives it.
pub fn play_result(p: &PlayReport, row: &Value, names: &Names, record: u64) -> (Described, Value) {
    let nc = names.controls.len();
    let pick = |f: &dyn Fn(&hertzforge_mimo_twr::ChannelReadings) -> f64| -> Vec<f64> {
        (0..nc)
            .map(|i| p.readings.controls.get(i).map_or(f64::NAN, f))
            .collect()
    };
    let mut d = described(
        "mimo_twr_plays",
        json!({"kind": "index", "unit": "", "array": null}),
        json!({"responses": names.controls}),
        "every judged play: its rung, each control's rms, peak and spectral error with its \
         verdict, the global error, the drives' readings, any trip or alarm",
    );
    d.insert(
        "records".into(),
        json!({"index": "record", "play": "the play, from 1", "row": "the play's row"}),
    );
    let arrays = vec![
        f64s(
            "rms_error_pct",
            vec![nc],
            "%",
            pick(&|r| r.verdict.rms_error_pct),
        ),
        f64s(
            "peak_error_pct",
            vec![nc],
            "%",
            pick(&|r| r.verdict.peak_error_pct),
        ),
        f64s(
            "spectral_error_db",
            vec![nc],
            "dB",
            pick(&|r| r.verdict.spectral_error_db),
        ),
        f64s(
            "passed",
            vec![nc],
            "",
            pick(&|r| f64::from(u8::from(r.verdict.passed))),
        ),
    ];
    (
        ("plays".to_owned(), d, arrays),
        json!({"index": record, "play": p.play_index, "row": row}),
    )
}

/// One law call: its diagnostics and any model report, the play it made the
/// drive for.
pub fn law_call_result(p: &PlayReport, record: u64) -> Option<(Described, Value)> {
    let c = p.law_call.as_ref()?;
    let d = described(
        "law_calls",
        json!({"kind": "index", "unit": "", "array": null}),
        json!({}),
        "every law call: how long it took against its budget, whether its drive was used, any \
         miss with its segment, the values the law reported and its model report",
    );
    Some((
        ("law_calls".to_owned(), d, Vec::new()),
        json!({"index": record, "play": p.play_index,
               "call": serde_json::to_value(c).unwrap_or(Value::Null)}),
    ))
}

/// The drives: the passing drive of each rung, and the last drive in force.
pub fn drives_results(rungs: &[RungDrive], last: Option<&[f64]>, names: &Names) -> Vec<Described> {
    let (nd, n) = (names.drives.len(), names.record_len);
    let mut out = Vec::new();
    let ok: Vec<&RungDrive> = rungs.iter().filter(|r| r.drive.len() == nd * n).collect();
    if !ok.is_empty() {
        let mut d = described(
            "mimo_twr_drives",
            sample_axis(names.fs_hz),
            json!({"references": names.drives}),
            "the passing drive of each rung at full level, volts, time from the record's start",
        );
        d.insert(
            "rungs".into(),
            Value::from(
                ok.iter()
                    .map(|r| json!({"rung_db": num(r.rung_db), "play": r.play_index}))
                    .collect::<Vec<_>>(),
            ),
        );
        out.push((
            "drives".to_owned(),
            d,
            vec![f64s(
                "values",
                vec![ok.len(), nd, n],
                "V",
                ok.iter().flat_map(|r| r.drive.iter().copied()).collect(),
            )],
        ));
    }
    if let Some(l) = last.filter(|l| l.len() == nd * n) {
        out.push((
            "last_drive".to_owned(),
            described(
                "mimo_twr_drives",
                sample_axis(names.fs_hz),
                json!({"references": names.drives}),
                "the last drive in force at full level, volts",
            ),
            vec![f64s("values", vec![nd, n], "V", l.to_vec())],
        ));
    }
    out
}

/// A shot of both streams.
/// The label of the identification's shot `k`: the probe first, then a check
/// play for each of its `checks` steps up (`check 1` on), then the estimate.
/// With `checks` unknown (the identification did not finish) every shot
/// after the probe is a check.
pub fn identification_shot_label(
    k: usize,
    checks: Option<usize>,
    quiet_frames: usize,
) -> Map<String, Value> {
    let estimate = checks.is_some_and(|n| k == n + 1);
    let mut m = shot_label(
        if k == 0 { "probe" } else { "identification" },
        None,
        quiet_frames,
    );
    if k > 0 && !estimate {
        m.insert("step".into(), Value::from(format!("check {k}")));
    }
    m
}

pub fn shot_label(
    what: &str,
    play: Option<&PlayReport>,
    quiet_frames: usize,
) -> Map<String, Value> {
    let mut m = Map::new();
    // The identification's two records are its steps; a play's shot names
    // its play counted from 0, as every module's shot does.
    let step = match what {
        "probe" => Some("probe"),
        "identification" => Some("estimate"),
        _ => None,
    };
    m.insert(
        "what".into(),
        Value::from(if step.is_some() {
            "identification"
        } else {
            what
        }),
    );
    m.insert(
        "play".into(),
        play.map_or(Value::Null, |p| Value::from(p.play_index.saturating_sub(1))),
    );
    if let Some(s) = step {
        m.insert("step".into(), Value::from(s));
    }
    m.insert(
        "rung_db".into(),
        play.map_or(Value::Null, |p| num(p.rung_db)),
    );
    // As single-output TWR's shots: the play's kind, its level, how it
    // ended, and the lag its response is aligned to the reference by.
    if let Some(p) = play {
        m.insert(
            "kind".into(),
            Value::from(match p.kind {
                hertzforge_mimo_twr::PlayKind::Repeat => "repeat",
                _ => "play",
            }),
        );
        m.insert("level_db".into(), num(p.rung_db));
        m.insert(
            "outcome".into(),
            Value::from(if p.trip.is_some() {
                "tripped"
            } else {
                "judged"
            }),
        );
        m.insert("lag_frames".into(), Value::from(p.lag_frames));
    } else if what == "unjudged" {
        m.insert("outcome".into(), Value::from("cancelled"));
    }
    m.insert("pre_frames".into(), Value::from(quiet_frames));
    m
}

/// What the run met at full level, play by play, from the core's own verdict
/// on each control against its gate. The verdict is each control's in the last
/// play at full level, the result the test ended with; the plays before it are
/// reported, not judged.
#[derive(Debug, Clone)]
pub struct OutcomeTally {
    /// Each control's entry, with its gate.
    controls: Vec<Judged>,
    /// Each play at full level in order: per control whether it passed and its
    /// rms error, and what the outcome lists for the play and per control.
    plays: Vec<FullPlay>,
    frames: u64,
}

#[derive(Debug, Clone)]
struct FullPlay {
    index: u64,
    kind: &'static str,
    tripped: bool,
    /// Per control: passed (and not tripped), rms error, the item listed.
    controls: Vec<(bool, f64, Value)>,
}

impl OutcomeTally {
    pub fn new(w: &WireMt) -> OutcomeTally {
        let c = &w.config;
        let controls = c
            .channels
            .iter()
            .filter(|u| u.role == hertzforge_mimo_twr::ChannelRole::Control)
            .map(|u| {
                let mut j = Judged::new(u.channel.parse().ok(), "control", "plays");
                if j.index.is_none() {
                    j = j.label(u.channel.clone());
                }
                let gate = u.gate_pct.unwrap_or(c.tolerances.gate_pct);
                j.tolerance = Some(json!({"gate_rms_error_pct": num(gate)}));
                j
            })
            .collect();
        OutcomeTally {
            controls,
            plays: Vec::new(),
            frames: 0,
        }
    }

    /// One play's report, counted when it was at full level.
    pub fn push(&mut self, p: &PlayReport, record_len: usize) {
        if p.rung_db.abs() > 1e-9 || p.kind == hertzforge_mimo_twr::PlayKind::Seed {
            return;
        }
        let played = p
            .trip
            .as_ref()
            .and_then(|t| t.at_frame)
            .unwrap_or(record_len)
            .min(record_len);
        self.frames += played as u64;
        let tripped = p.trip.is_some();
        let controls = p
            .verdict
            .controls
            .iter()
            .take(self.controls.len())
            .map(|cv| {
                let item = json!({"play": p.play_index, "kind": p.kind.as_str(),
                                  "passed": cv.passed, "tripped": tripped,
                                  "rms_error_pct": num(round(cv.rms_error_pct, 2)),
                                  "peak_error_pct": num(round(cv.peak_error_pct, 2)),
                                  "spectral_error_db": num(round(cv.spectral_error_db, 2))});
                (cv.passed && !tripped, cv.rms_error_pct, item)
            })
            .collect();
        self.plays.push(FullPlay {
            index: p.play_index,
            kind: p.kind.as_str(),
            tripped,
            controls,
        });
    }
}

/// The run's outcome (`end.json` `outcome`): each control in the last play at
/// full level against its gate (the result the test ended with), the plays at
/// full level before it in `detail` (`earlier_plays`, each with every control's
/// verdict and rms error); the time at full level is the frames all of them
/// drove (`fs_hz`: the run's rate).
pub fn outcome(
    end: &Value,
    by: Option<&str>,
    tally: Option<&OutcomeTally>,
    fs_hz: Option<f64>,
) -> Outcome {
    let o = Outcome::new("mimo_twr", end).by(by);
    let Some(t) = tally else {
        return o;
    };
    let held = fs_hz
        .filter(|f| *f > 0.0 && !t.plays.is_empty())
        .map(|f| round(t.frames as f64 / f, 3));
    let last = t.plays.last();
    let judged = t.controls.iter().enumerate().map(|(c, j)| {
        let mut v = Verdicts::new(j.clone());
        if let Some((passed, rms, item)) = last.and_then(|p| p.controls.get(c)) {
            v.push(*passed, *rms, || item.clone());
        }
        v.judged()
    });
    let earlier: Vec<Value> = t
        .plays
        .iter()
        .take(t.plays.len().saturating_sub(1))
        .map(|p| {
            json!({"play": p.index, "kind": p.kind, "tripped": p.tripped,
                   "passed": p.controls.iter().map(|c| c.0).collect::<Vec<_>>(),
                   "rms_error_pct": p.controls.iter()
                       .map(|c| num(round(c.1, 2))).collect::<Vec<_>>()})
        })
        .collect();
    o.full_level_s(held)
        .judged_on(
            "each control in the last play at full level, the result the test ended with, by \
             the core's verdict (results plays); the plays at full level before it in detail \
             earlier_plays",
        )
        .judge_all(judged)
        .detail("full_level_plays", Value::from(t.plays.len()))
        .detail(
            "earlier_plays",
            crate::twr::record::outcome_earlier(&earlier, |p| {
                p["passed"]
                    .as_array()
                    .is_some_and(|a| a.iter().all(|x| x == true))
            }),
        )
}
