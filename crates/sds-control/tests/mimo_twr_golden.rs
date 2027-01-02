//! The MIMO TWR goldens in `schema/golden/`, built by this crate's own
//! builders: the review state is the object the service sends, the live and
//! data frames are the frames it sends (the binary frames compared byte for
//! byte and, decoded, by value), and the subscription parses to its golden
//! result. The configuration's golden is the one the golden run folder runs.
//!
//! The play rows are JSON, as the run's rows reach the display, so the
//! goldens do not depend on the engine's report types.
//!
//! `HERTZFORGE_PRINT_GOLDEN=1` prints what the builders give, for writing
//! `schema/make_golden.py`.

use sds_control::codec::{self, Arrays};
use sds_control::mimo_twr::subscribe::{self, DataContext, Figures, IdentFigures};
use sds_control::mimo_twr::view::{self, MtState, MtView, Plays};
use sds_control::protocol;
use sds_control::shock::view::StationRef;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::Arc;

fn golden(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden")
        .join(name)
}

fn read_json(name: &str) -> Value {
    let text = std::fs::read_to_string(golden(name)).unwrap_or_else(|e| panic!("read {name}: {e}"));
    serde_json::from_str(&text).unwrap()
}

fn printing() -> bool {
    std::env::var_os("HERTZFORGE_PRINT_GOLDEN").is_some()
}

/// Print a message and its arrays as `make_golden.py` writes them.
fn show(name: &str, message: &Value, arrays: &Arrays) {
    if printing() {
        let a: serde_json::Map<String, Value> = arrays
            .iter()
            .map(|(id, x)| {
                (
                    id.to_owned(),
                    json!([x.dtype().name(), x.shape, x.data.to_json_values()]),
                )
            })
            .collect();
        println!(
            "==== {name}\n{}",
            serde_json::to_string(&json!({"message": message, "arrays": a})).unwrap()
        );
    }
}

/// Structural equality with numbers compared by value and keys in order.
fn same(a: &Value, b: &Value, path: &str) {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => {
            let (x, y) = (x.as_f64().unwrap(), y.as_f64().unwrap());
            assert!(x == y, "number differs at {path}: {x} vs {y}")
        }
        (Value::Object(x), Value::Object(y)) => {
            let kx: Vec<&String> = x.keys().collect();
            let ky: Vec<&String> = y.keys().collect();
            assert_eq!(kx, ky, "keys differ at {path}");
            for (k, v) in x {
                same(v, &y[k], &format!("{path}.{k}"));
            }
        }
        (Value::Array(x), Value::Array(y)) => {
            assert_eq!(x.len(), y.len(), "lengths differ at {path}");
            for (i, (u, v)) in x.iter().zip(y).enumerate() {
                same(u, v, &format!("{path}[{i}]"));
            }
        }
        _ => assert_eq!(a, b, "values differ at {path}"),
    }
}

/// The frame against its golden: the same bytes, and decoded the same values
/// as `.expected.json` has them.
fn same_frame(name: &str, message: &Value, arrays: &Arrays) {
    let bytes = codec::encode(message, arrays).unwrap();
    let got = codec::decode(&bytes).unwrap().expanded();
    same(&got, &read_json(&format!("{name}.expected.json")), name);
    let want = std::fs::read(golden(&format!("{name}.bin"))).unwrap();
    assert!(bytes == want, "{name}.bin differs from the service's frame");
}

/// Controls 1 and 2, drives 3 and 4, on a record of four frames at 4 Hz.
fn review_view() -> MtView {
    MtView {
        run_id: "mimo-twr-0003".into(),
        title: "Bracket replication".into(),
        state: MtState::Review,
        phase: "awaiting_review",
        source: Some("SIM"),
        station: StationRef {
            kind: "sim",
            class: "sim",
            devices: Vec::new(),
        },
        structure: Some("twr-linear-4x4".into()),
        fs_hz: 4.0,
        record_len: 4,
        section_start: 0,
        section_len: 4,
        actual: true,
        shape: "square",
        controls: 2,
        drives: 2,
        limits: 0,
        monitors: 0,
        mode: "auto",
        levels_off: Default::default(),
        levels_db: vec![-6.0, 0.0],
        level_db: None,
        rung: None,
        plays: Plays {
            done: 0,
            at_rung: 0,
            of_rung: 8,
            repeats: 0,
            of_repeats: Some(0),
        },
        t_s: Some(2.5),
        alarm: false,
        identification: Some(json!({
            "grid_points": 2, "grid_df_hz": 1, "level_db": -12, "level_rule": "under_reference",
            "passed": true, "coherence_mean": [0.9375, 0.875], "trusted_frac": [1, 0.5],
            "condition_max": 2.5, "lag_frames": 0})),
        prediction: Some(json!({
            "held": false, "grid_df_hz": 1, "trusted_pct": 75, "condition_max": 2.5,
            "controls": [
                {"channel": "1", "unreachable_pct": 0.5, "untrusted_pct": 1.2,
                 "unreachable_total_pct": 1.3, "gate_pct": 25, "held": false,
                 "peak_velocity": null, "displacement_pkpk": null, "note": null},
                {"channel": "2", "unreachable_pct": 1.25, "untrusted_pct": 3,
                 "unreachable_total_pct": 3.25, "gate_pct": 25, "held": false,
                 "peak_velocity": null, "displacement_pkpk": null, "note": null}],
            "drives": [
                {"channel": "3", "peak_v": 1.5, "rms_v": 0.5, "ceiling_v": 10,
                 "over_ceiling": false},
                {"channel": "4", "peak_v": 2.25, "rms_v": 0.75, "ceiling_v": 10,
                 "over_ceiling": false}]})),
        segmenting: Value::Null,
        last_play: None,
        law: json!({"id": "matrix", "name": "matrix", "version": "0.1.0", "sha256": null,
                    "params": {}}),
        misses: 0,
        end: None,
        streaming: true,
        record: None,
        progress: None,
        unseen_hold: None,
    }
}

/// The run two plays in: the seed at -6 dB, missed, and the first at 0 dB,
/// passed, with the second in flight.
fn running_view() -> MtView {
    let mut v = review_view();
    v.state = MtState::Running;
    v.phase = "iterating";
    v.level_db = Some(0.0);
    v.rung = Some(1);
    v.plays = Plays {
        done: 2,
        at_rung: 1,
        of_rung: 8,
        repeats: 0,
        of_repeats: Some(0),
    };
    v.t_s = Some(7.5);
    v.last_play = Some(rows()[1].clone());
    v.progress = Some((2, 4));
    v
}

fn control(channel: &str, passed: bool, rms: f64) -> Value {
    json!({"channel": channel, "passed": passed, "rms_error_pct": rms,
           "peak_error_pct": rms / 2.0, "spectral_error_db": 1.5,
           "short_time_rms_db": -0.25, "correlation": 0.875})
}

/// Two play rows as `mimo_twr.plays` gives them.
fn rows() -> Vec<Value> {
    vec![
        json!({"index": 0, "kind": "play", "seed": true, "rung_db": -6, "rung": 0,
               "plays_at_rung": 1,
               "verdict": {"passed": false, "global_rms_error_pct": 37.5,
                           "controls": [control("1", false, 40.0), control("2", false, 35.0)]},
               "monitors": [],
               "readings": {"opposition_ratio": 1, "max_drive_share_pct": 62.5,
                            "condition_max": 2.5},
               "limited": false, "drive_vpk": [0.75, 1.125], "limit_peak": [],
               "law_misses": 0, "law_fault": null, "law": null, "trip": null, "alarms": [],
               "lag_frames": 0, "start_frame": 16, "frames": 4, "at_s": 4}),
        json!({"index": 1, "kind": "play", "seed": false, "rung_db": 0, "rung": 1,
               "plays_at_rung": 1,
               "verdict": {"passed": true, "global_rms_error_pct": 12.5,
                           "controls": [control("1", true, 12.5), control("2", true, 12.5)]},
               "monitors": [],
               "readings": {"opposition_ratio": 1, "max_drive_share_pct": 56.25,
                            "condition_max": 2.5},
               "limited": false, "drive_vpk": [1.5, 2.25], "limit_peak": [],
               "law_misses": 0, "law_fault": null,
               "law": {"used": true, "miss": null, "miss_segment": null, "call": "iterate",
                       "segments": 1, "call_ms": 0.5,
                       "values": {"corrected_lines": 2, "clamped_lines": 0, "peak_scale": 1},
                       "model_changed_lines": null, "law_flagged": false},
               "trip": null, "alarms": [], "lag_frames": 0, "start_frame": 24, "frames": 4,
               "at_s": 6}),
    ]
}

fn figures() -> Figures {
    let units: BTreeMap<String, String> = [("1", "g"), ("2", "g"), ("3", "V"), ("4", "V")]
        .into_iter()
        .map(|(a, b)| (a.to_owned(), b.to_owned()))
        .collect();
    Figures {
        fs_hz: 4.0,
        record_len: 4,
        controls: vec!["1".into(), "2".into()],
        monitors: Vec::new(),
        limits: Vec::new(),
        drives: vec!["3".into(), "4".into()],
        units,
        gates: vec![25.0, 25.0],
        band_hz: [1.0, 2.0],
        reference_full: Arc::new(vec![0.0, 0.5, -0.25, 0.0, 0.0, -0.5, 0.75, 0.0]),
        identification: Some(Arc::new(IdentFigures {
            freqs_hz: vec![1.0, 2.0],
            channels: vec!["1".into(), "2".into()],
            gain: vec![
                vec![vec![2.0, 1.5], vec![0.25, 0.5]],
                vec![vec![0.5, 0.25], vec![1.0, 2.0]],
            ],
            phase_deg: vec![
                vec![vec![0.0, -45.0], vec![90.0, 180.0]],
                vec![vec![-90.0, 45.0], vec![0.0, -22.5]],
            ],
            coherence: vec![vec![1.0, 0.875], vec![0.9375, 0.8125]],
            condition: vec![2.5, 1.5],
            coherence_floor: 0.5,
        })),
        drive: Some(Arc::new(vec![0.0, 1.5, -1.0, 0.0, 0.0, -2.25, 1.25, 0.0])),
        // No play's record is kept: the record's plots stay empty here.
        ..Figures::default()
    }
}

#[test]
fn mimo_twr_golden_the_review_state_is_the_service_object() {
    let got = view::state_json(Some(&review_view()));
    let message = protocol::event("mimo_twr.state", 401, got);
    show("event_mimo_twr_state", &message, &Arrays::new());
    if printing() {
        return;
    }
    same(&message, &read_json("event_mimo_twr_state.json"), "state");
}

/// The shell reads every member of a state before any run is configured, as
/// TWR's and MIMO Shock's do: the unconfigured state carries them all, empty.
#[test]
fn mimo_twr_golden_the_unconfigured_state_carries_every_member_of_a_run() {
    let none = view::state_json(None);
    let run = view::state_json(Some(&review_view()));
    let keys = |v: &Value| v.as_object().unwrap().keys().cloned().collect::<Vec<_>>();
    assert_eq!(keys(&none), keys(&run), "{none}");
    assert_eq!(none["state"], "unconfigured");
    assert_eq!(none["levels_db"], json!([]));
    assert_eq!(none["plays"]["done"], 0);
    assert_eq!(none["structure"], Value::Null);
}

#[test]
fn mimo_twr_golden_the_live_and_data_frames_are_the_service_frames() {
    let v = running_view();
    let live = protocol::event("mimo_twr.live", 402, view::live_json(&v, Vec::new()));
    show("event_mimo_twr_live", &live, &Arrays::new());
    let sub = subscribe::parse(
        read_json("request_mimo_twr_subscribe.json")["params"]
            .as_object()
            .unwrap(),
    )
    .unwrap()
    .unwrap();
    let f = figures();
    let rows = rows();
    let ctx = DataContext {
        view: &v,
        figures: &f,
        rows: &rows,
        scope: None,
    };
    let mut a = Arrays::new();
    let data = protocol::event(
        "mimo_twr.data",
        403,
        subscribe::data_json(&ctx, &sub, &mut a),
    );
    show("event_mimo_twr_data", &data, &a);
    if printing() {
        return;
    }
    same_frame("event_mimo_twr_live", &live, &Arrays::new());
    same_frame("event_mimo_twr_data", &data, &a);
}

#[test]
fn mimo_twr_golden_the_subscription_parses_to_its_result() {
    let req = read_json("request_mimo_twr_subscribe.json");
    let sub = subscribe::parse(req["params"].as_object().unwrap()).unwrap();
    let got = subscribe::result_json(sub.as_ref());
    show("response_mimo_twr_subscribe.result", &got, &Arrays::new());
    if printing() {
        return;
    }
    same(
        &got,
        &read_json("response_mimo_twr_subscribe.json")["result"],
        "result",
    );
}

#[test]
fn mimo_twr_golden_the_configuration_parses_and_its_methods_are_served() {
    let req = read_json("request_mimo_twr_configure.json");
    sds_control::mimo_twr::config::parse(&req["params"]["config"]).unwrap();
    let mut names: Vec<String> = std::fs::read_dir(golden(""))
        .unwrap()
        .filter_map(|e| e.ok()?.file_name().into_string().ok())
        .filter(|n| {
            n.contains("mimo_twr") && n.ends_with(".json") && !n.ends_with(".expected.json")
        })
        .collect();
    names.sort();
    assert!(names.len() >= 4, "{names:?}");
    for n in names {
        let v = read_json(&n);
        let kind = v["type"].as_str().unwrap();
        assert!(matches!(kind, "request" | "response" | "event"), "{n}");
        if let Some(m) = v["method"].as_str() {
            assert!(m.starts_with("mimo_twr."), "{n}: {m}");
        }
    }
}
