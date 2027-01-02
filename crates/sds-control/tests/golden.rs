//! The codec against the shared golden frames in `schema/golden/`.
//!
//! Three checks per binary golden: messages built here encode to the golden bytes
//! exactly; decoding the golden bytes matches `*.expected.json`; and decoding then
//! re-encoding reproduces the golden bytes.

use sds_control::codec::{self, Array, ArrayData, Arrays, Frame};
use sds_control::random::config::Grid;
use sds_control::random::subscribe;
use sds_control::random::view::{
    control_view, Alarm, Inputs, LimitLines, Lines, LiveChannel, RunView, State, StationRef,
};
use sds_control::views::{self, Axis, Role, Row, Scale, Series, Status};
use serde_json::{json, Value};
use std::path::PathBuf;

fn golden(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden")
        .join(name)
}

fn read_bin(name: &str) -> Vec<u8> {
    std::fs::read(golden(name)).unwrap_or_else(|e| panic!("read {name}: {e}"))
}

fn read_json(name: &str) -> Value {
    let text = std::fs::read_to_string(golden(name)).unwrap_or_else(|e| panic!("read {name}: {e}"));
    serde_json::from_str(&text).unwrap()
}

/// Structural equality with numbers compared by value (Python writes `20.0` where
/// a decoded `u32` is `20`; both are the number twenty) and object keys compared in
/// order.
fn same(a: &Value, b: &Value, path: &str) {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => {
            // serde_json's default parser can land a long decimal one bit off the value
            // the expected file was written from (an octave band's value); its
            // `float_roundtrip` feature would fix that but, unified into every crate's
            // tests, changes how other crates read their own data.
            let (u, v) = (x.as_f64().unwrap(), y.as_f64().unwrap());
            assert!(
                u == v || (u - v).abs() <= 2.0 * f64::EPSILON * u.abs().max(v.abs()),
                "number differs at {path}: {u} against {v}"
            )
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

/// `response_spectrum`, built with this crate's view builders (the builders assign
/// `a0`..`a3` in series order, then `counts` takes `a4`).
fn response_spectrum() -> (Value, Arrays) {
    let mut arrays = Arrays::new();
    let spectrum = views::spectrum(
        &mut arrays,
        "PSD Against Specification",
        &Axis::new("Frequency", Some("Hz"), Scale::Log),
        &Axis::new("PSD", Some("g²/Hz"), Scale::Log),
        vec![
            Series::new(
                "Control",
                Role::Measured,
                vec![20.0, 80.0, 350.0, 1000.0, 2000.0],
                vec![0.0101, 0.0398, 0.0403, 0.0396, 0.0099],
            ),
            Series::new(
                "Specification",
                Role::Reference,
                vec![20.0, 80.0, 1000.0, 2000.0],
                vec![0.01, 0.04, 0.04, 0.01],
            ),
        ],
        Some("frequency"),
    );
    let reading = views::reading(
        "Overall",
        vec![
            Row::number("Control rms", 6.06, Some("g"), Status::Pass),
            Row::text("Lines in tolerance", "all", Status::Info),
        ],
    );
    let counts = arrays.push(Array::vector(ArrayData::U32(vec![3, 1, 4])));
    let message = json!({
        "type": "response", "id": 7,
        "result": {"views": [spectrum, reading], "counts": counts},
    });
    (message, arrays)
}

/// `event_shape`, built by hand with named ids.
fn event_shape() -> (Value, Arrays) {
    let mut arrays = Arrays::new();
    let n = arrays.insert(
        "n",
        Array::new(
            vec![4, 3],
            ArrayData::F32(vec![
                0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 0.0,
            ]),
        )
        .unwrap(),
    );
    let t = arrays.insert(
        "t",
        Array::new(vec![2, 3], ArrayData::U32(vec![0, 1, 2, 0, 2, 3])).unwrap(),
    );
    let s = arrays.insert(
        "s",
        Array::new(
            vec![4, 3],
            ArrayData::F32(vec![
                0.0, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 1.0, 0.0, 0.0, 0.25,
            ]),
        )
        .unwrap(),
    );
    // a complex mode: its real and imaginary parts
    let r = arrays.insert(
        "r",
        Array::new(
            vec![4, 3],
            ArrayData::F32(vec![
                0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0,
            ]),
        )
        .unwrap(),
    );
    let i = arrays.insert(
        "i",
        Array::new(
            vec![4, 3],
            ArrayData::F32(vec![
                0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0,
            ]),
        )
        .unwrap(),
    );
    let message = json!({
        "type": "event", "topic": "demo.shape", "seq": 42,
        "data": {"views": [
            {"view": "shape3d", "title": "Two Triangles", "unit": "m",
             "nodes": n, "triangles": t,
             "modes": [{"index": 1, "frequency_hz": 12.5, "damping": null, "shape": s},
                       {"index": 2, "frequency_hz": 31.0, "damping": 0.02, "shape": r,
                        "shape_imag": i}]},
        ]},
    });
    (message, arrays)
}

/// `event_random_live`, built with this crate's view builders: every series
/// stepped on the run's lines, ids `a0`.. in traversal order. Whole numbers in
/// the data are integers, as the golden writes them.
fn event_random_live() -> (Value, Arrays) {
    let lines = vec![100.0, 106.25, 112.5, 118.75];
    let flat = |v: f64| vec![v; 4];
    let mut arrays = Arrays::new();
    let freq = Axis::new("Frequency", Some("Hz"), Scale::Log);
    let control = views::spectrum(
        &mut arrays,
        "Control",
        &freq,
        &Axis::new("PSD", Some("g²/Hz"), Scale::Log),
        vec![
            Series::new(
                "Control",
                Role::Measured,
                lines.clone(),
                vec![0.0398, 0.0402, 0.0411, 0.0389],
            )
            .stepped(),
            Series::new("Reference", Role::Reference, lines.clone(), flat(0.04)).stepped(),
            Series::new("Alarm high", Role::Tolerance, lines.clone(), flat(0.0798)).stepped(),
            Series::new("Alarm low", Role::Tolerance, lines.clone(), flat(0.02005)).stepped(),
            Series::new("Abort high", Role::Abort, lines.clone(), flat(0.1592)).stepped(),
            Series::new("Abort low", Role::Abort, lines.clone(), flat(0.01005)).stepped(),
        ],
        Some("frequency"),
    );
    let drive = views::spectrum(
        &mut arrays,
        "Drive",
        &freq,
        &Axis::new("PSD", Some("V²/Hz"), Scale::Log),
        vec![Series::new(
            "Drive",
            Role::Drive,
            lines.clone(),
            vec![0.00021, 0.00025, 0.00031, 0.00028],
        )
        .stepped()],
        Some("frequency"),
    );
    let reading = views::reading(
        "Run",
        vec![
            Row::number("Control rms", 6.02, Some("g"), Status::Pass),
            Row::number("Reference rms", 6.06, Some("g"), Status::Info),
            Row::number("Drive rms", 0.412, Some("V"), Status::Info),
            Row::text("Level", "full level", Status::Info),
            Row::text("Lines in alarm", "2 of 317", Status::Warn),
            Row::number("Elapsed", 63.5, Some("s"), Status::Info),
        ],
    );
    let message = json!({
        "type": "event", "topic": "random.live", "seq": 318,
        "data": {
            "run_id": "r-0007", "source": "HARDWARE", "class": "ni_real",
            "state": "running", "phase": "full_level", "mode": "auto",
            "elapsed_s": 63.5, "level_db": 0, "commanded_db": 0, "at_level_s": 12.5,
            "remaining_at_level_s": 287.5, "level_s": 300, "loop": 118,
            "control_rms_g": 6.02, "reference_rms_g": 6.06, "control_error_db": -0.06,
            "drive_rms_v": 0.412,
            "lines": {"in_band": 317, "alarm": 2, "abort": 0},
            "channels": [
                {"index": 1, "description": "Control", "role": "control", "rms": 6.02,
                 "unit": "g", "overload": false},
                {"index": 2, "description": "Fixture corner", "role": "monitor", "rms": 7.35,
                 "unit": "g", "overload": false},
            ],
            "alarms": [{"kind": "envelope", "lines": 2, "worst_db": 3.4}],
            "views": [control, drive, reading],
        },
    });
    (message, arrays)
}

/// The run behind `event_random_data`: four lines of a 6.25 Hz grid at full level,
/// two inputs, channel 2 limited on the middle two lines, and four samples of the
/// last loop at 8192 Hz.
fn data_run() -> RunView {
    let lines = vec![100.0, 106.25, 112.5, 118.75];
    let flat = |v: f64| vec![v; 4];
    let channel = |index: u32, description: &str, role: &'static str, rms: f64| LiveChannel {
        index,
        description: description.into(),
        role,
        rms: Some(rms),
        unit: "g".into(),
        overload: false,
    };
    RunView {
        run_id: "r-0007".into(),
        title: "Qualification Random".into(),
        state: State::Running,
        phase: "full_level",
        mode: hertzforge_random::RunMode::Auto,
        levels_off: Default::default(),
        levels_db: vec![-6.0, 0.0],
        spec_scale_db: None,
        full_level_s: 300.0,
        station: StationRef {
            kind: "ni",
            class: "ni_real",
            devices: vec![("cDAQ1Mod1".into(), "01A2B3C4".into())],
        },
        grid: Grid {
            fs_hz: 8192.0,
            n_pts: 2048,
            df_hz: 4.0,
            lines: 4,
            loop_s: 1.0,
            actual: true,
        },
        clock: Some("shared"),
        level_db: Some(0.0),
        live_level_db: Some(0.0),
        drive_now_db: Some(0.0),
        drive_level_db: Some(0.0),
        elapsed_s: Some(63.5),
        at_level_s: Some(12.5),
        remaining_at_level_s: Some(287.5),
        alarm: true,
        feasibility: None,
        checks: None,
        end: None,
        loops: 118,
        control_rms_g: Some(6.02),
        reference_rms_g: Some(6.06),
        drive_rms_v: Some(0.412),
        lines_alarm: 1,
        lines_abort: 0,
        channels: vec![
            channel(1, "Control", "control", 6.02),
            channel(2, "Fixture corner", "monitor", 7.35),
        ],
        alarms: vec![Alarm::Envelope {
            lines: 1,
            worst_db: 3.4,
        }],
        lines: Some(std::sync::Arc::new(Lines {
            freqs: lines.clone(),
            reference: flat(0.04),
            alarm_hi: flat(0.0798),
            alarm_lo: flat(0.02005),
            abort_hi: flat(0.1592),
            abort_lo: flat(0.01005),
        })),
        control_psd: Some(std::sync::Arc::new(vec![0.0398, 0.0402, 0.0411, 0.0389])),
        control_psd_level_db: Some(0.0),
        drive_psd: Some(std::sync::Arc::new(vec![
            0.00021, 0.00025, 0.00031, 0.00028,
        ])),
        inputs: Some(std::sync::Arc::new(Inputs {
            psd: vec![
                Some(vec![0.0398, 0.0402, 0.0411, 0.0389]),
                Some(vec![0.051, 0.062, 0.0705, 0.048]),
            ],
            time: vec![vec![0.5, -1.25, 2.0, -0.75], vec![0.25, 0.25, 0.25, 0.25]],
            fs_hz: 8192.0,
        })),
        coherence: None,
        frf: Some(std::sync::Arc::new(vec![(
            "Control".into(),
            vec![13.7, 12.6, 11.5, 11.8],
        )])),
        review: None,
        history: None,
        limits: std::sync::Arc::new(vec![LimitLines {
            channel: 2,
            freqs: vec![106.25, 112.5],
            ceiling: vec![0.06, 0.06],
        }]),
        limit_holds: None,
        level_s: Some(300.0),
        streaming: true,
        record: None,
        model: None,
        open_holds: Vec::new(),
    }
}

/// `event_random_data`, built by the service's own `random.data` builder from
/// [`data_run`] and the golden subscription's plots.
fn event_random_data() -> (Value, Arrays) {
    let params = json!({"plots": [
        {"id": "ctl", "quantity": "control"},
        {"id": "lim", "quantity": "response", "channels": [1, 2, 9]},
        {"id": "t1", "quantity": "time", "channels": [1]},
        {"id": "frf", "quantity": "frf"},
    ]});
    let sub = subscribe::parse(params.as_object().unwrap())
        .unwrap()
        .unwrap();
    let mut arrays = Arrays::new();
    let data = subscribe::data_json(&data_run(), &sub, &mut arrays);
    let message = json!({"type": "event", "topic": "random.data", "seq": 319, "data": data});
    (message, arrays)
}

/// The review in `event_random_state`, built by the service's own builder.
#[test]
fn the_identification_review_matches_its_golden() {
    use sds_control::review::{Drive, Mark, Review, Row};
    let row = |channel: u32, description: &str, mark, flag: &str| Row {
        channel,
        description: description.into(),
        control: channel == 1,
        limited: channel == 2,
        unit: "g".into(),
        snr_db: None,
        rms: None,
        peak: None,
        flags: Some(flag)
            .filter(|f| !f.is_empty())
            .map(Into::into)
            .into_iter()
            .collect(),
        mark,
    };
    let review = Review {
        level_db: 0.0,
        drive: Some(Drive {
            vrms: 0.41234,
            peak_v: None,
            ceiling_v: Some(2.5),
            flags: Vec::new(),
            mark: Mark::Plain,
        }),
        rows: vec![
            Row {
                snr_db: Some(31.26),
                rms: Some(6.0212),
                peak: Some(31.2),
                ..row(
                    1,
                    "Control",
                    Mark::Alarm,
                    "3 of 317 lines predicted outside the alarm band, worst +3.4 dB at 512 Hz",
                )
            },
            Row {
                snr_db: Some(28.0),
                rms: Some(7.35),
                peak: Some(38.1),
                ..row(
                    2,
                    "Fixture corner",
                    Mark::Limiting,
                    "Limit will be active from 480 to 524 Hz: it holds the drive down on 12 lines, by up to 2.1 dB",
                )
            },
            row(
                3,
                "Lid",
                Mark::Dead,
                "No response to the drive. Check the gauge and its cable",
            ),
            Row {
                snr_db: Some(30.5),
                rms: Some(5.9),
                peak: Some(30.6),
                ..row(4, "Base", Mark::Plain, "")
            },
        ],
        basis: "Predicted from this identification, taking the article to respond in proportion \
                to the drive."
            .into(),
    };
    let golden = read_json("event_random_state.json");
    same(&review.to_json(), &golden["data"]["review"], "review");
}

/// The text goldens of the hardware and Random control messages.
const CONTROL_TEXT: [&str; 32] = [
    "request_channels_set_restored",
    "response_channels_get_restored",
    "response_error_table_not_applied",
    "request_channels_apply",
    "response_channels_apply",
    "request_mimo_random_setup",
    "response_mimo_random_setup",
    "response_error_setup_invalid",
    "event_mimo_random_status",
    "request_mimo_random_override",
    "response_mimo_random_report",
    "request_laws_list",
    "response_laws_list",
    "request_laws_import",
    "response_laws_import",
    "request_laws_check",
    "response_laws_check",
    "event_laws_check",
    "request_random_subscribe",
    "response_random_subscribe",
    "request_random_configure",
    "response_random_configure",
    "response_station_list",
    "response_station_list_simulate",
    "response_channels_get",
    "event_random_state",
    "event_session_changed",
    "event_station_arming",
    "event_random_log",
    "response_error_controller_held",
    "response_error_above_spec_unconfirmed",
    "response_error_table_invalid",
];

#[test]
fn encoding_reproduces_the_golden_bytes() {
    for (name, (message, arrays)) in [
        ("response_spectrum", response_spectrum()),
        ("event_shape", event_shape()),
        ("event_random_live", event_random_live()),
        ("event_random_data", event_random_data()),
    ] {
        let want = read_bin(&format!("{name}.bin"));
        let got = codec::encode(&message, &arrays).unwrap();
        if got != want {
            let at = got.iter().zip(&want).position(|(a, b)| a != b);
            panic!(
                "{name}: {} bytes encoded vs {} golden; first difference at {at:?}\n got: {}\nwant: {}",
                got.len(),
                want.len(),
                String::from_utf8_lossy(&got[..got.len().min(200)]),
                String::from_utf8_lossy(&want[..want.len().min(200)]),
            );
        }
    }
}

#[test]
fn decoding_matches_the_expected_json() {
    for name in [
        "response_spectrum",
        "event_shape",
        "event_random_live",
        "event_random_data",
        "response_waterfall",
        "response_matrix",
        "response_motion",
        "request_upload",
    ] {
        let decoded = codec::decode(&read_bin(&format!("{name}.bin"))).unwrap();
        assert!(
            decoded.message.get("arrays").is_none(),
            "{name}: arrays list dropped"
        );
        same(
            &decoded.expanded(),
            &read_json(&format!("{name}.expected.json")),
            name,
        );
    }
    // Typed, not just numerically equal: dtypes and shapes survive.
    let d = codec::decode(&read_bin("event_shape.bin")).unwrap();
    assert_eq!(d.arrays["n"].shape, vec![4, 3]);
    assert!(matches!(d.arrays["n"].data, ArrayData::F32(_)));
    assert!(matches!(d.arrays["t"].data, ArrayData::U32(_)));
    let d = codec::decode(&read_bin("response_spectrum.bin")).unwrap();
    let unit = &d.message["result"]["views"][0]["y"]["unit"];
    assert_eq!(unit, "g²/Hz", "UTF-8 survives the round trip");
    let x = d
        .array(&d.message["result"]["views"][0]["series"][0]["x"])
        .unwrap();
    assert_eq!(x.to_f64(), vec![20.0, 80.0, 350.0, 1000.0, 2000.0]);
}

#[test]
fn decode_then_encode_round_trips_byte_for_byte() {
    for name in [
        "response_spectrum",
        "event_shape",
        "event_random_live",
        "event_random_data",
        "response_waterfall",
        "response_matrix",
        "response_motion",
        "request_upload",
    ] {
        let bytes = read_bin(&format!("{name}.bin"));
        let order = codec::header_array_order(&bytes).unwrap();
        let order: Vec<&str> = order.iter().map(String::as_str).collect();
        let decoded = codec::decode(&bytes).unwrap();
        assert_eq!(codec::reencode(&decoded, &order).unwrap(), bytes, "{name}");
    }
}

#[test]
fn the_golden_text_frames_parse_and_re_serialize() {
    for name in ["hello.json", "response_error.json"] {
        let text = std::fs::read_to_string(golden(name)).unwrap();
        let message = codec::decode_text(&text).unwrap();
        // A text frame on the wire is the compact form of the same message.
        match codec::encode_frame(&message, &Arrays::new()).unwrap() {
            Frame::Text(t) => same(&serde_json::from_str(&t).unwrap(), &message, name),
            Frame::Binary(_) => panic!("{name}: a message without arrays must be a text frame"),
        }
    }
    let hello = read_json("hello.json");
    let ours = sds_control::protocol::hello();
    let keys = |v: &Value| v.as_object().unwrap().keys().cloned().collect::<Vec<_>>();
    assert_eq!(keys(&ours), keys(&hello), "hello keys in contract order");
    assert_eq!(ours["service"], "control");
    assert_eq!(ours["protocol"], hello["protocol"]);
}

#[test]
fn the_random_live_frame_carries_stepped_series_on_shared_lines() {
    let d = codec::decode(&read_bin("event_random_live.bin")).unwrap();
    let views = d.message["data"]["views"].as_array().unwrap();
    assert_eq!(views.len(), 3);
    let roles: Vec<&str> = views[0]["series"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["role"].as_str().unwrap())
        .collect();
    assert_eq!(
        roles,
        [
            "measured",
            "reference",
            "tolerance",
            "tolerance",
            "abort",
            "abort"
        ]
    );
    let lines = d.array(&views[0]["series"][0]["x"]).unwrap().to_f64();
    for view in &views[..2] {
        for s in view["series"].as_array().unwrap() {
            assert_eq!(s["shape"], "steps");
            assert_eq!(d.array(&s["x"]).unwrap().to_f64(), lines);
            let edges = d.array(&s["edges"]).unwrap().to_f64();
            assert_eq!(
                edges,
                views::bin_edges(&lines),
                "edges are the lines' own bins"
            );
        }
    }
    assert_eq!(d.message["data"]["source"], "HARDWARE");
    assert_eq!(d.message["data"]["class"], "ni_real");
}

#[test]
fn the_control_text_goldens_parse_and_re_serialize_compactly() {
    for name in CONTROL_TEXT {
        let text = std::fs::read_to_string(golden(&format!("{name}.json"))).unwrap();
        let message = codec::decode_text(&text).unwrap();
        match codec::encode_frame(&message, &Arrays::new()).unwrap() {
            Frame::Text(t) => {
                assert_eq!(
                    t,
                    serde_json::to_string(&message).unwrap(),
                    "{name}: compact"
                );
                same(&serde_json::from_str(&t).unwrap(), &message, name);
            }
            Frame::Binary(_) => panic!("{name}: a message without arrays must be a text frame"),
        }
    }
}

#[test]
fn the_subscribe_request_parses_to_the_golden_result() {
    let request = read_json("request_random_subscribe.json");
    let parsed = sds_control::protocol::parse_request(&request).unwrap();
    assert_eq!(parsed.method, "random.subscribe");
    let sub = subscribe::parse(&parsed.params).unwrap().unwrap();
    let want = read_json("response_random_subscribe.json");
    same(
        &subscribe::result_json(Some(&sub)),
        &want["result"],
        "subscribe result",
    );
}

#[test]
fn the_data_frame_carries_each_plot_with_its_own_views() {
    let d = codec::decode(&read_bin("event_random_data.bin")).unwrap();
    let data = &d.message["data"];
    assert!(
        data.get("views").is_none(),
        "random.data carries plots, not views"
    );
    let plots = data["plots"].as_array().unwrap();
    let ids: Vec<&str> = plots.iter().map(|p| p["id"].as_str().unwrap()).collect();
    assert_eq!(ids, ["ctl", "lim", "t1", "frf"]);
    assert_eq!(
        plots[1]["channels"],
        json!([1, 2]),
        "index 9 is not in the run"
    );
    let ch2 = &plots[1]["views"][1]["series"];
    assert_eq!(ch2[1]["role"], "limit");
    let lim_x = d.array(&ch2[1]["x"]).unwrap().to_f64();
    let lim_edges = d.array(&ch2[1]["edges"]).unwrap().to_f64();
    let all_edges = views::bin_edges(&d.array(&ch2[0]["x"]).unwrap().to_f64());
    assert_eq!(lim_x, [106.25, 112.5]);
    assert_eq!(
        lim_edges,
        all_edges[1..=3],
        "the limit spans its lines' own bins"
    );
    assert_eq!(plots[3]["views"][0]["title"], "Drive to control");
    let time = &plots[2]["views"][0];
    assert_eq!(time["x"]["scale"], "linear");
    assert!(
        time["series"][0].get("shape").is_none(),
        "a time history is a line"
    );
}

#[test]
fn the_configure_request_parses_and_refusals_carry_a_reason() {
    let request = read_json("request_random_configure.json");
    let parsed = sds_control::protocol::parse_request(&request).unwrap();
    assert_eq!(parsed.method, "random.configure");
    assert_eq!(
        parsed.params["config"]["acquisition"]["n_pts"],
        json!(2048),
        "params arrive whole"
    );
    for name in [
        "response_error_controller_held",
        "response_error_table_invalid",
    ] {
        let error = &read_json(&format!("{name}.json"))["error"];
        let reason = error["reason"].as_str().unwrap();
        assert!(
            !reason.is_empty() && reason.bytes().all(|b| b == b'_' || b.is_ascii_lowercase()),
            "{name}: reason {reason:?} is a snake_case name"
        );
        assert!(error["detail"].is_object(), "{name}: detail");
    }
}

/// The control curve stays through the shutdown ramp and after the run, and its reference and
/// bands stay at the level it was measured at.
#[test]
fn a_held_control_curve_keeps_the_bands_of_its_own_level() {
    let bands = |v: &RunView| {
        let mut arrays = Arrays::default();
        let shown = control_view(v, &mut arrays);
        format!("{shown} {arrays:?}")
    };
    let mut at_level = data_run();
    at_level.live_level_db = Some(-6.0);
    at_level.control_psd_level_db = Some(-6.0);
    let mut ramping = at_level.clone();
    ramping.live_level_db = Some(-40.0);
    let mut over = at_level.clone();
    over.live_level_db = None;
    let mut full = at_level.clone();
    full.control_psd_level_db = Some(0.0);
    assert_eq!(bands(&at_level), bands(&ramping));
    assert_eq!(bands(&at_level), bands(&over));
    assert_ne!(bands(&at_level), bands(&full));
}
