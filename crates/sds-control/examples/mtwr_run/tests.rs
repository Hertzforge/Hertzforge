//! The runner's own checks: a case is refused by its cause and nothing is written; a run of
//! a tiny structure leaves the folder the format describes, marked SIM; a run folder is
//! never overwritten; the model the law was given is written as its block says, per case
//! volt, and is the structure's own response under `--ideal-frf`; the first drive's ratio is
//! the engine's check; the station's own delay is what the run file says; a run the engine
//! holds for coherence ends `coherence_hold` with no play, whether or not its prediction then
//! fails; any other failed identification stays `refused_by_engine`.
use super::*;
use std::sync::atomic::{AtomicUsize, Ordering};

const FS: f64 = 8192.0;
const FRAMES: usize = 8192;

/// A fresh, empty scratch folder for one test.
fn scratch(tag: &str) -> PathBuf {
    static N: AtomicUsize = AtomicUsize::new(0);
    let d = std::env::temp_dir().join(format!(
        "mtwr_run-test-{}-{}-{tag}",
        std::process::id(),
        N.fetch_add(1, Ordering::SeqCst)
    ));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).expect("a scratch folder");
    d
}

/// A linear structure: two drives, two controls and one held-out gauge, three modes.
fn structure_json() -> Value {
    let mode = |f: f64, ds: [f64; 2], os: [f64; 3]| json!({"f_hz": f, "zeta": 0.03, "drive_shape": ds, "output_shape": os});
    json!({
        "kind": "modal", "n_modes": 3, "n_drives": 2, "n_outputs": 3,
        "drives": [{"name": "d01"}, {"name": "d02"}],
        "outputs": [
            {"name": "c01", "role": "control"},
            {"name": "c02", "role": "control"},
            {"name": "h01", "role": "held_out"},
        ],
        "simulator": {"feedthrough": 0.0, "residual": [], "transport_delay_samples": 0,
                      "discretization": {"kind": "biquad"}},
        "modes": [
            mode(150.0, [1.0, 0.4], [1.0, 0.5, 0.7]),
            mode(420.0, [0.3, 1.0], [-0.4, 1.0, 0.6]),
            mode(900.0, [0.8, -0.6], [0.6, -0.5, 0.9]),
        ],
    })
}

/// `rows` channels of a broadband signal at rest at both ends.
fn signal(rows: usize, seed: u64) -> Vec<f64> {
    let mut out = Vec::with_capacity(rows * FRAMES);
    for r in 0..rows {
        for i in 0..FRAMES {
            let t = i as f64 / FS;
            let mut x = 0.0;
            for k in 0..40u64 {
                let f = 40.0 + 45.0 * k as f64;
                let ph = ((seed + 7 * r as u64 + 13 * k) % 97) as f64 * 0.37;
                x += (2.0 * std::f64::consts::PI * f * t + ph).sin();
            }
            // A raised-cosine window: at rest at both ends.
            let w = 0.5 - 0.5 * (2.0 * std::f64::consts::PI * i as f64 / (FRAMES - 1) as f64).cos();
            out.push(0.05 * x * w);
        }
    }
    out
}

fn write_reference(root: &Path, name: &str, channels: &[&str], x: &[f64]) -> Value {
    let data = f8_bytes(x);
    std::fs::write(root.join(format!("{name}.f8")), &data).expect("data written");
    let header = json!({
        "schema": "mtwr-reference/1", "channels": channels, "fs_hz": FS, "frames": FRAMES,
        "units": UNITS, "data": {"file": format!("{name}.f8"), "sha256": sha256_hex(&data)},
    });
    let bytes = serde_json::to_vec(&header).expect("a JSON value");
    std::fs::write(root.join(format!("{name}.json")), &bytes).expect("header written");
    json!({"file": format!("{name}.json"), "sha256": sha256_hex(&bytes)})
}

/// A root holding the tiny structure and its references, and a case that runs it.
fn fixture(tag: &str) -> (PathBuf, Value) {
    let root = scratch(tag);
    let sb = serde_json::to_vec(&structure_json()).expect("a JSON value");
    std::fs::write(root.join("structure.json"), &sb).expect("structure written");
    let reference = write_reference(&root, "reference", &["c01", "c02"], &signal(2, 1));
    let held = write_reference(&root, "held_out", &["h01"], &signal(1, 5));
    let case = json!({
        "schema": "mtwr-case/1",
        "case_id": "tiny",
        "structure": {"file": "structure.json", "sha256": sha256_hex(&sb)},
        "grid": {"fs_hz": FS, "record_len": FRAMES, "section": [512, 7168]},
        "band_hz": [20.0, 2000.0],
        "reference": reference,
        "held_out_reference": held,
        "run": {"law": {"id": "matrix"}, "guard": "widened",
                "ladder": {"rungs_db": [-6.0, 0.0], "max_plays_per_rung": 3}},
    });
    (root, case)
}

fn write_case(root: &Path, case: &Value) -> PathBuf {
    let p = root.join("case.json");
    std::fs::write(&p, serde_json::to_vec(case).expect("a JSON value")).expect("case written");
    p
}

/// Run `case` into a fresh folder under `root`; the refusal's message, with the folder
/// checked to be absent.
fn refused(root: &Path, case: &Value) -> String {
    let cp = write_case(root, case);
    let out = root.join("run");
    let _ = std::fs::remove_dir_all(&out);
    let e = run(&cp, root, &out, Opts::default())
        .err()
        .expect("the case is refused");
    assert!(!out.exists(), "a refused case wrote its folder: {}", e.0);
    let _ = std::fs::remove_dir_all(root);
    e.0
}

#[test]
fn a_wrong_schema_is_refused() {
    let (root, mut case) = fixture("schema");
    case["schema"] = json!("mtwr-case/2");
    let m = refused(&root, &case);
    assert!(m.contains("not mtwr-case/1"), "{m}");
}

#[test]
fn an_unknown_key_is_refused() {
    let (root, mut case) = fixture("key");
    case["run"]["lawz"] = json!(1);
    let m = refused(&root, &case);
    assert!(m.contains("lawz"), "{m}");
}

#[test]
fn an_unknown_law_is_refused() {
    let (root, mut case) = fixture("law");
    case["run"]["law"]["id"] = json!("matrix_updating");
    let m = refused(&root, &case);
    assert!(m.contains("not a built-in MIMO TWR law"), "{m}");
}

#[test]
fn an_unknown_law_parameter_is_refused() {
    let (root, mut case) = fixture("param");
    case["run"]["law"]["params"] = json!({"no_such_parameter": 1.0});
    let m = refused(&root, &case);
    assert!(m.contains("run.law.params"), "{m}");
}

#[test]
fn a_held_out_gauge_that_is_a_control_is_refused() {
    let (root, mut case) = fixture("heldctl");
    case["controls"] = json!(["c01", "c02"]);
    case["held_out"] = json!(["c02"]);
    let m = refused(&root, &case);
    assert!(m.contains("is also a control"), "{m}");
}

#[test]
fn a_structure_sha_mismatch_is_refused() {
    let (root, mut case) = fixture("ssha");
    case["structure"]["sha256"] = json!("0".repeat(64));
    let m = refused(&root, &case);
    assert!(
        m.contains("structure") && m.contains("its SHA-256 is"),
        "{m}"
    );
}

#[test]
fn a_reference_data_sha_mismatch_is_refused() {
    let (root, case) = fixture("dsha");
    let mut x = signal(2, 1);
    x[100] += 1.0;
    std::fs::write(root.join("reference.f8"), f8_bytes(&x)).expect("data written");
    let m = refused(&root, &case);
    assert!(m.contains("reference") && m.contains("SHA-256"), "{m}");
}

#[test]
fn a_reference_with_the_wrong_channels_is_refused() {
    let (root, mut case) = fixture("chans");
    case["reference"] = write_reference(&root, "r1", &["c01", "h01"], &signal(2, 1));
    let m = refused(&root, &case);
    assert!(m.contains("reference") && m.contains("channels"), "{m}");
}

#[test]
fn a_reference_of_the_wrong_size_is_refused() {
    let (root, mut case) = fixture("size");
    let x = signal(2, 1);
    case["reference"] = write_reference(&root, "r2", &["c01", "c02"], &x[..x.len() - 8]);
    let m = refused(&root, &case);
    assert!(m.contains("reference") && m.contains("bytes"), "{m}");
}

#[test]
fn a_non_empty_run_folder_is_refused_and_left_alone() {
    let (root, case) = fixture("nonempty");
    let cp = write_case(&root, &case);
    let out = root.join("run");
    std::fs::create_dir(&out).expect("a folder");
    std::fs::write(out.join("run.json"), b"earlier").expect("a file");
    let e = run(&cp, &root, &out, Opts::default())
        .err()
        .expect("refused");
    assert!(e.0.contains("never overwritten"), "{}", e.0);
    assert_eq!(
        std::fs::read(out.join("run.json")).expect("kept"),
        b"earlier"
    );
    assert_eq!(std::fs::read_dir(&out).expect("a folder").count(), 1);
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn a_tiny_run_leaves_a_slim_sim_folder_and_is_never_overwritten() {
    let (root, case) = fixture("e2e");
    let cp = write_case(&root, &case);
    let out = root.join("run");
    let done = run(
        &cp,
        &root,
        &out,
        Opts {
            record: true,
            ..Opts::default()
        },
    )
    .expect("the case runs");
    let v: Value = serde_json::from_slice(&std::fs::read(out.join("run.json")).expect("run.json"))
        .expect("JSON");
    assert_eq!(v["schema"], "mtwr-run/1");
    assert_eq!(v["source"], "SIM");
    assert_eq!(v["case_id"], "tiny");
    let reached = v["outcome"]["reached_end"].as_bool().expect("reached_end");
    assert_eq!(done.exit, if reached { 0 } else { 1 });
    let plays = v["plays"].as_array().expect("plays");
    assert!(!plays.is_empty(), "no play was made: {}", v["outcome"]);
    let size = std::fs::metadata(out.join("run.json"))
        .expect("run.json")
        .len();
    assert!(size < 200_000, "run.json is {size} bytes");
    let t: Value =
        serde_json::from_slice(&std::fs::read(out.join("timing.json")).expect("timing.json"))
            .expect("JSON");
    assert_eq!(
        t["law_call_s"].as_array().expect("per play").len(),
        plays.len()
    );
    // The record: controls, gauges and drives of the last play, as their header says.
    let rec: Value = serde_json::from_slice(
        &std::fs::read(out.join("record/record.json")).expect("record.json"),
    )
    .expect("JSON");
    for (f, rows) in [("controls.f8", 2), ("held_out.f8", 1), ("drives.f8", 2)] {
        let len = std::fs::metadata(out.join("record").join(f))
            .expect(f)
            .len() as usize;
        assert_eq!(len, 8 * rows * FRAMES, "{f}");
        assert_eq!(rec["files"][f].as_array().expect(f).len(), rows, "{f}");
    }
    // The held-out gauge was read and aligned on every play.
    for p in plays {
        let h = &p["exposure"]["short_time_db_held_out"];
        assert!(h.as_array().is_some_and(|h| h.len() == 1), "{p}");
    }

    // A second run into the same folder is refused and changes nothing.
    let before = std::fs::read(out.join("run.json")).expect("run.json");
    let e = run(&cp, &root, &out, Opts::default())
        .err()
        .expect("refused");
    assert!(e.0.contains("never overwritten"), "{}", e.0);
    assert_eq!(
        std::fs::read(out.join("run.json")).expect("run.json"),
        before
    );
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn a_run_file_is_never_written_over() {
    let root = scratch("write_new");
    let p = root.join("run.json");
    write_new(&p, b"first").expect("a new file");
    assert!(write_new(&p, b"second").is_err());
    assert_eq!(std::fs::read(&p).expect("kept"), b"first");
    let _ = std::fs::remove_dir_all(&root);
}

/// The tiny case with all three outputs as controls on two drives: more controls than
/// drives, each with its own reference, so the prediction holds it.
fn held_fixture(tag: &str, guard: &str) -> (PathBuf, Value) {
    let (root, mut case) = fixture(tag);
    case["controls"] = json!(["c01", "c02", "h01"]);
    case["held_out"] = json!([]);
    case["held_out_reference"] = Value::Null;
    case["reference"] = write_reference(&root, "r3", &["c01", "c02", "h01"], &signal(3, 1));
    case["run"]["guard"] = json!(guard);
    (root, case)
}

fn run_json(root: &Path, case: &Value) -> (i32, Value) {
    let cp = write_case(root, case);
    let out = root.join("run");
    let done = run(&cp, root, &out, Opts::default()).expect("the case runs");
    let v = serde_json::from_slice(&std::fs::read(out.join("run.json")).expect("run.json"))
        .expect("JSON");
    (done.exit, v)
}

#[test]
fn the_default_guard_ends_a_held_run_and_the_widened_guard_answers_the_hold() {
    let (root, case) = held_fixture("hold-default", "default");
    let (exit, v) = run_json(&root, &case);
    assert_eq!(exit, 1);
    assert_eq!(v["outcome"]["class"], "held", "{}", v["outcome"]);
    assert_eq!(v["plays"].as_array().expect("plays").len(), 0);
    assert_eq!(v["prediction"]["held"], true);
    assert_eq!(v["prediction"]["hold_answered"], false);
    let _ = std::fs::remove_dir_all(&root);

    let (root, case) = held_fixture("hold-widened", "widened");
    let (_, v) = run_json(&root, &case);
    assert_ne!(v["outcome"]["class"], "held", "{}", v["outcome"]);
    assert!(!v["plays"].as_array().expect("plays").is_empty());
    assert_eq!(v["prediction"]["held"], true);
    assert_eq!(v["prediction"]["hold_answered"], true);
    let held = v["prediction"]["held_controls"]
        .as_array()
        .expect("names")
        .clone();
    assert!(!held.is_empty());
    assert_eq!(
        v["prediction"]["judged_reachable_controls"]
            .as_array()
            .expect("names"),
        &held
    );
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn the_widened_headroom_leaves_the_drive_in_the_case_volts() {
    // The seed play: the same drive and the same errors under either guard, the drive read
    // in the case's volts.
    let mut first = Vec::new();
    for guard in ["default", "widened"] {
        let (root, mut case) = fixture(&format!("headroom-{guard}"));
        case["run"]["guard"] = json!(guard);
        let (_, v) = run_json(&root, &case);
        first.push(v["plays"][0].clone());
        assert!(
            v["identification"]["drive_vrms"]
                .as_array()
                .is_some_and(|d| d.len() == 2),
            "{}",
            v["identification"]
        );
        first.push(v["identification"].clone());
        let _ = std::fs::remove_dir_all(&root);
    }
    let close = |a: &Value, b: &Value| {
        let (a, b) = (a.as_f64().expect("a number"), b.as_f64().expect("a number"));
        (a - b).abs() <= 1e-5 * a.abs().max(b.abs())
    };
    for k in ["drive_peak_v", "drive_rms_v", "rms_error_pct"] {
        let (a, b) = (
            first[0][k].as_array().expect(k),
            first[2][k].as_array().expect(k),
        );
        assert!(
            a.iter().zip(b).all(|(a, b)| close(a, b)),
            "{k}: {a:?} {b:?}"
        );
    }
    let (a, b) = (
        first[1]["drive_vrms"].as_array().expect("drive_vrms"),
        first[3]["drive_vrms"].as_array().expect("drive_vrms"),
    );
    assert!(a.iter().zip(b).all(|(a, b)| close(a, b)), "{a:?} {b:?}");
}

/// The station's own delay ([`PIPELINE_FRAMES`]): one unit sample on a drive of a
/// structure with no delay (the feedthrough alone) comes back whole on the frame it was
/// written to, whatever the quiet surrounds, on the station whose facts state a lookahead
/// of [`COVER_FRAMES`] and a block of 128 frames.
#[test]
fn a_unit_impulse_through_the_station_comes_back_after_the_pipeline() {
    use hertzforge_mimo_twr::{FirerShot, ShotPath};
    use hertzforge_shock_host::service::firer::{InputWatch, WatchVerdict};
    let (root, mut case) = fixture("pipeline");
    let mut st = structure_json();
    st["simulator"]["feedthrough"] = json!(1.0);
    for m in st["modes"].as_array_mut().expect("modes") {
        m["output_shape"] = json!([0.0, 0.0, 0.0]);
    }
    let sb = serde_json::to_vec(&st).expect("a JSON value");
    std::fs::write(root.join("structure.json"), &sb).expect("structure written");
    case["structure"]["sha256"] = json!(sha256_hex(&sb));
    let r = resolve(&serde_json::to_vec(&case).expect("JSON"), &root).expect("resolved");
    let (nc, nh, nd) = (r.controls.len(), r.held_out.len(), r.st.drive_names.len());
    let gain = r.case.drive_gain * r.case.guard.headroom();
    let station = station_of(&r, Arc::new(Mutex::new(Tap::default())));
    let firer = hertzforge_shock_host::BackendPulseFirer::new(
        station,
        table(nc, nh, nd),
        StationClass::HertzforgeSim,
    )
    .expect("a firer");
    let mut shot = FirerShot::new(firer);
    let facts = shot.arm(FS).expect("armed");
    assert_eq!(facts.cover_frames, Some(COVER_FRAMES as usize));
    assert_eq!(facts.derived_lag_frames, COVER_FRAMES as usize);
    assert_eq!(facts.block_frames, 128);
    let (len, at) = (4096, 300);
    for quiet in [512, 4224, 9000] {
        shot.set_quiet_frames(quiet);
        let mut drive = vec![0.0; len * nd];
        drive[at * nd + 1] = 1.0;
        let got = shot
            .fire(
                &drive,
                nd,
                None,
                InputWatch::new(0, |_| WatchVerdict::Continue),
            )
            .expect("fired");
        for row in &got.rows.rows[..nc + nh] {
            let p = quiet + at + PIPELINE_FRAMES;
            assert!(
                (row[p] - gain).abs() < 1e-6 * gain,
                "quiet {quiet}: frame {p} is {}, not {gain}",
                row[p]
            );
            let rest = row
                .iter()
                .enumerate()
                .filter(|(i, _)| *i != p)
                .fold(0.0f64, |a, (_, v)| a.max(v.abs()));
            assert!(
                rest < 1e-9 * gain,
                "quiet {quiet}: the impulse spread, {rest}"
            );
        }
    }
    let _ = std::fs::remove_dir_all(&root);
}

/// Run `case` with `opts` into the folder `name` under `root`: what `run` returned, the run
/// file, and the folder.
fn run_opts(root: &Path, case: &Value, opts: Opts, name: &str) -> (Done, Value, PathBuf) {
    let cp = write_case(root, case);
    let out = root.join(name);
    let done = run(&cp, root, &out, opts).expect("the case runs");
    let v = serde_json::from_slice(&std::fs::read(out.join("run.json")).expect("run.json"))
        .expect("JSON");
    (done, v, out)
}

fn write_model() -> Opts {
    Opts {
        write_model: true,
        ..Opts::default()
    }
}

/// The rows of a run's `law_identification.f8`, `width` values a row.
fn law_rows(out: &Path, width: usize) -> Vec<Vec<f64>> {
    let b = std::fs::read(out.join(LAW_ID_FILE)).expect("the model file");
    assert_eq!(b.len() % (8 * width), 0, "not whole rows of {width}");
    b.chunks(8 * width)
        .map(|r| {
            r.chunks(8)
                .map(|x| f64::from_le_bytes(x.try_into().expect("8 bytes")))
                .collect()
        })
        .collect()
}

/// The controls by drives response of one row (control-major), as complex numbers.
fn row_response(row: &[f64], nc: usize, nd: usize) -> Vec<C64> {
    (0..nc * nd)
        .map(|e| C64::new(row[1 + e], row[1 + nc * nd + e]))
        .collect()
}

/// A structure whose outputs trail its drives by 37 samples.
fn delayed_fixture(tag: &str) -> (PathBuf, Value) {
    let (root, mut case) = fixture(tag);
    let mut st = structure_json();
    st["simulator"]["transport_delay_samples"] = json!(37);
    let sb = serde_json::to_vec(&st).expect("a JSON value");
    std::fs::write(root.join("structure.json"), &sb).expect("structure written");
    case["structure"]["sha256"] = json!(sha256_hex(&sb));
    (root, case)
}

#[test]
fn the_model_file_is_the_size_and_sha_its_block_says_and_reads_back_as_the_engines_model() {
    let (root, case) = fixture("model-file");
    let (done, v, out) = run_opts(&root, &case, write_model(), "run");
    let id = &v["identification"];
    let lg = &id["law_given"];
    let (nc, nd, lines) = (2usize, 2usize, 4097usize);
    assert_eq!(id["source"], "engine");
    assert_eq!(v["options"]["write_model"], true);
    assert_eq!(lg["file"], LAW_ID_FILE);
    assert_eq!(
        lg["lines"],
        id["grid_points"].as_u64().expect("grid points") / 2 + 1
    );
    assert_eq!(lg["lines"], lines);
    assert_eq!(
        (lg["controls"].clone(), lg["drives"].clone()),
        (json!(nc), json!(nd))
    );
    assert_eq!(lg["limits"], 0);
    assert_eq!(lg["builds"], 1);
    assert_eq!(
        lg["columns"],
        json!([
            "frequency_hz",
            "response_re",
            "response_im",
            "limit_response_re",
            "limit_response_im",
            "coherence",
            "limit_coherence",
            "trusted",
            "condition"
        ])
    );
    assert_eq!(lg["units"], "m/s**2 per V (the case's volts)");
    let bytes = std::fs::read(out.join(LAW_ID_FILE)).expect("the model file");
    let width = 1 + 2 * nc * nd + 2 * nc + 1;
    assert_eq!(bytes.len(), 8 * lines * width);
    assert_eq!(bytes.len(), 458_864);
    assert_eq!(lg["sha256"], sha256_hex(&bytes));
    // The round trip: every column is the engine's model, per case volt.
    let m = done.model.expect("an identification");
    let k = Guard::Widened.headroom();
    let rows = law_rows(&out, width);
    assert_eq!(rows.len(), lines);
    let big = m
        .response
        .data()
        .iter()
        .map(|z| z.norm())
        .fold(0.0, f64::max);
    for (l, row) in rows.iter().enumerate() {
        assert_eq!(row[0], l as f64 * m.grid_df_hz, "line {l}'s frequency");
        for (e, z) in row_response(row, nc, nd).iter().enumerate() {
            let want = m.response.line(l)[e];
            assert!(
                (z * k - want).norm() <= 1e-12 * big,
                "line {l} element {e}: {z} {want}"
            );
        }
        let after = 1 + 2 * nc * nd;
        for c in 0..nc {
            assert_eq!(
                row[after + c],
                m.coherence[c * lines + l],
                "line {l}'s coherence"
            );
            let t = if m.trusted[c * lines + l] { 1.0 } else { 0.0 };
            assert_eq!(row[after + nc + c], t, "line {l}'s trust");
        }
        assert_eq!(
            row[width - 1].to_bits(),
            m.condition[l].to_bits(),
            "line {l}'s condition"
        );
    }
    // The run's own keys of what the engine did.
    assert_eq!(id["pipeline_frames"], PIPELINE_FRAMES);
    assert_eq!(id["delay_turn_samples"], id["lag_frames"]);
    assert_eq!(id["lag_source"], "measured");
    assert_eq!(id["steps"].as_array().expect("steps").len(), 2);
    assert_eq!(id["probe_drive_vrms"], 0.001);
    let _ = std::fs::remove_dir_all(&out);

    // Without the option: no file and no block, the rest as it was.
    let (_, v, out) = run_opts(&root, &case, Opts::default(), "plain");
    assert!(!out.join(LAW_ID_FILE).exists());
    assert_eq!(v["identification"]["law_given"], Value::Null);
    assert_eq!(v["identification"]["source"], "engine");
    assert_eq!(v["options"]["write_model"], false);
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn the_model_file_is_per_case_volt_under_either_guard() {
    let (root, mut case) = fixture("model-headroom");
    let width = 1 + 2 * 2 * 2 + 2 * 2 + 1;
    let (_, vw, ow) = run_opts(&root, &case, write_model(), "widened");
    case["run"]["guard"] = json!("default");
    let (_, vd, od) = run_opts(&root, &case, write_model(), "default");
    assert_eq!(vw["settings"]["guard"], "widened");
    assert_eq!(vd["settings"]["guard"], "default");
    let (w, d) = (law_rows(&ow, width), law_rows(&od, width));
    let big = w
        .iter()
        .flat_map(|r| row_response(r, 2, 2))
        .map(|z| z.norm())
        .fold(0.0, f64::max);
    assert!(big > 0.0);
    // To rounding: the station carries the drive and the response as 32-bit samples, and
    // the engine's drive under `widened` is a hundredth of the default's.
    let mut worst = 0.0f64;
    for (a, b) in w.iter().zip(&d) {
        for (x, y) in row_response(a, 2, 2).iter().zip(row_response(b, 2, 2)) {
            worst = worst.max((x - y).norm() / big);
        }
    }
    assert!(
        worst <= 1e-6,
        "the files differ by {worst} of the largest element"
    );
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn the_ideal_model_the_law_is_given_is_the_structures_response_turned() {
    let (root, case) = delayed_fixture("ideal");
    let opts = Opts {
        write_model: true,
        ideal_frf: true,
        ..Opts::default()
    };
    let (_, vi, oi) = run_opts(&root, &case, opts, "ideal");
    let (_, ve, oe) = run_opts(&root, &case, write_model(), "engine");
    let id = &vi["identification"];
    assert_eq!(id["source"], "ideal_frf");
    assert_eq!(ve["identification"]["source"], "engine");
    assert_eq!(id["lag_frames"], 37, "{id}");
    assert_eq!(id["delay_turn_samples"], 37);
    // The engine's own model is the measured one either way: the same prediction.
    assert_eq!(vi["prediction"], ve["prediction"]);
    let (nc, nd) = (2usize, 2usize);
    let width = 1 + 2 * nc * nd + 2 * nc + 1;
    let rows = law_rows(&oi, width);
    let r = resolve(&serde_json::to_vec(&case).expect("JSON"), &root).expect("resolved");
    let df = id["grid_df_hz"].as_f64().expect("grid");
    let h = r.plant.analytic_frf(rows.len(), df, FS);
    let gain = r.case.drive_gain;
    let big = h.data().iter().map(|z| z.norm()).fold(0.0, f64::max) * gain;
    for (l, row) in rows.iter().enumerate() {
        let f = l as f64 * df;
        let ph = std::f64::consts::TAU * f * 37.0 / FS;
        let turn = C64::new(ph.cos(), ph.sin());
        for (e, z) in row_response(row, nc, nd).iter().enumerate() {
            let want = h.get(l, e / nd, e % nd) * gain * turn;
            assert!(
                (z - want).norm() <= 1e-9 * big,
                "line {l} element {e}: {z} {want}"
            );
        }
        let after = 1 + 2 * nc * nd;
        assert!(
            row[after..after + 2 * nc].iter().all(|x| *x == 1.0),
            "line {l}"
        );
    }
    // The measured model, turned the same way, is the ideal's to the identification's error.
    let cmp = &id["ideal_vs_measured"];
    assert_eq!(cmp["delay_turn_samples"], 37);
    assert!(cmp["median_deg"].as_f64().expect("deg") < 0.5, "{cmp}");
    assert!(cmp["median_db"].as_f64().expect("db") < 0.05, "{cmp}");
    assert!(
        cmp["fitted_delay_samples"].as_f64().expect("delay").abs() < 0.01,
        "{cmp}"
    );
    // And the engine's file is not the ideal one.
    assert_ne!(
        std::fs::read(oe.join(LAW_ID_FILE)).expect("file"),
        std::fs::read(oi.join(LAW_ID_FILE)).expect("file")
    );
    let _ = std::fs::remove_dir_all(&root);
}

/// The first drive's ratio, read against the engine's own check: on a structure whose
/// pairs are coupled, `paired`'s first drive is refused on some references and taken on
/// others, and the runner's ratio is over the bound exactly where the engine refused.
#[test]
fn the_first_drive_ratio_is_over_the_bound_exactly_where_the_engine_refused_it() {
    let mode = |f: f64, ds: [f64; 2], os: [f64; 3]| json!({"f_hz": f, "zeta": 0.03, "drive_shape": ds, "output_shape": os});
    let bound = hertzforge_mimo_twr::limits::DEFAULT_FIRST_DRIVE_RATIO;
    let (mut refused, mut taken) = (0, 0);
    for seed in 2..=9u64 {
        let (root, mut case) = fixture(&format!("first-{seed}"));
        let mut st = structure_json();
        st["modes"] = json!([
            mode(150.0, [0.4, 1.0], [1.0, 0.5, 0.7]),
            mode(420.0, [1.0, 0.3], [-0.4, 1.0, 0.6]),
            mode(900.0, [-0.6, 0.8], [0.6, -0.5, 0.9]),
        ]);
        let sb = serde_json::to_vec(&st).expect("a JSON value");
        std::fs::write(root.join("structure.json"), &sb).expect("structure written");
        case["structure"]["sha256"] = json!(sha256_hex(&sb));
        case["run"]["guard"] = json!("default");
        case["run"]["law"]["id"] = json!("paired");
        case["reference"] = write_reference(&root, "r", &["c01", "c02"], &signal(2, seed));
        let (_, v, _) = run_opts(&root, &case, Opts::default(), "run");
        let o = &v["outcome"];
        let worst = |x: &Value| {
            let a = x.as_array().expect("a list per control");
            assert_eq!(a.len(), 2);
            a.iter()
                .map(|r| r.as_f64().expect("a ratio"))
                .fold(0.0, f64::max)
        };
        let first_refused = o["class"] == "law_fault"
            && o["detail"]
                .as_str()
                .is_some_and(|d| d.contains("first-drive bound"));
        if first_refused {
            refused += 1;
            assert!(v["plays"].as_array().expect("plays").is_empty());
            assert!(worst(&o["first_drive_ratio"]) > bound, "seed {seed}: {o}");
        } else {
            taken += 1;
            assert_eq!(o["first_drive_ratio"], Value::Null, "seed {seed}");
            let p0 = &v["plays"][0];
            assert_eq!(p0["kind"], "seed");
            assert!(
                worst(&p0["first_drive_ratio"]) <= bound,
                "seed {seed}: {p0}"
            );
        }
        let _ = std::fs::remove_dir_all(&root);
    }
    assert!(refused > 0 && taken > 0, "refused {refused}, taken {taken}");

    // And the ratio itself, from the seed play as it was played: one play on the one rung, full level, so
    // the record is the seed's (under `widened`, whose bound is 10 and whose envelope abort
    // is at its widest, so the seed plays). The model the law was given (the engine's)
    // through the drive at full level, on the record's own lines, which are the model's.
    let (root, mut case) = fixture("first-ratio");
    let mut st = structure_json();
    st["modes"] = json!([
        mode(150.0, [0.4, 1.0], [1.0, 0.5, 0.7]),
        mode(420.0, [1.0, 0.3], [-0.4, 1.0, 0.6]),
        mode(900.0, [-0.6, 0.8], [0.6, -0.5, 0.9]),
    ]);
    let sb = serde_json::to_vec(&st).expect("a JSON value");
    std::fs::write(root.join("structure.json"), &sb).expect("structure written");
    case["structure"]["sha256"] = json!(sha256_hex(&sb));
    case["run"]["guard"] = json!("widened");
    case["run"]["ladder"] = json!({"rungs_db": [0.0], "max_plays_per_rung": 1});
    case["run"]["law"]["id"] = json!("paired");
    // A slow hump under the band, at rest at both ends: the reference's mean is not 0, so
    // a peak not read about the mean reads otherwise.
    let reference: Vec<f64> = signal(2, 3)
        .iter()
        .enumerate()
        .map(|(i, x)| {
            let t = (i % FRAMES) as f64 / (FRAMES - 1) as f64;
            x + 0.5 * (0.5 - 0.5 * (std::f64::consts::TAU * t).cos())
        })
        .collect();
    case["reference"] = write_reference(&root, "r", &["c01", "c02"], &reference);
    let opts = Opts {
        record: true,
        write_model: true,
        ..Opts::default()
    };
    let (_, v, out) = run_opts(&root, &case, opts, "run");
    assert_eq!(
        v["plays"].as_array().expect("plays").len(),
        1,
        "{}",
        v["outcome"]
    );
    let meta: Value =
        serde_json::from_slice(&std::fs::read(out.join("record/record.json")).expect("meta"))
            .expect("JSON");
    assert_eq!(meta["play"]["index"], v["plays"][0]["index"]);
    let fac = 10f64.powf(meta["play"]["rung_db"].as_f64().expect("rung") / 20.0);
    let (nc, nd, n) = (2usize, 2usize, FRAMES);
    let drive: Vec<f64> = std::fs::read(out.join("record/drives.f8"))
        .expect("drives")
        .chunks(8)
        .map(|x| f64::from_le_bytes(x.try_into().expect("8 bytes")) / fac)
        .collect();
    let rows = law_rows(&out, 1 + 2 * nc * nd + 2 * nc + 1);
    use hertzforge_mimo_twr::law_math::spectrum::{channels_irfft, channels_rfft};
    let ds = channels_rfft(&drive, nd, n).expect("a spectrum");
    let lines = n / 2 + 1;
    assert_eq!(rows.len(), lines);
    let mut ys = vec![C64::new(0.0, 0.0); nc * lines];
    for (k, row) in rows.iter().enumerate() {
        let h = row_response(row, nc, nd);
        for c in 0..nc {
            ys[c * lines + k] = (0..nd).map(|d| h[c * nd + d] * ds[d * lines + k]).sum();
        }
    }
    let y = channels_irfft(&ys, nc, n).expect("a record");
    let peak = |x: &[f64]| {
        let m = x.iter().sum::<f64>() / x.len() as f64;
        x.iter().fold(0.0f64, |a, v| a.max((v - m).abs()))
    };
    let got = v["plays"][0]["first_drive_ratio"]
        .as_array()
        .expect("ratios")
        .clone();
    for c in 0..nc {
        let want = peak(&y[c * n..(c + 1) * n]) / peak(&reference[c * n..(c + 1) * n]);
        let g = got[c].as_f64().expect("a ratio");
        assert!(
            (g - want).abs() <= 1e-8 * want,
            "control {c}: {g} against {want}"
        );
    }
    let _ = std::fs::remove_dir_all(&root);
}

/// The tiny case with `c02`'s response 100 times weaker and measurement noise on every
/// output: `c02`'s identification does not reach its coherence over most of the band
/// (3.4 % of its lines trusted, under the engine's floor of 50 %), so the engine holds the
/// run in its coherence hold.
fn coherence_fixture(tag: &str, guard: &str) -> (PathBuf, Value) {
    let (root, mut case) = fixture(tag);
    let mut st = structure_json();
    for m in st["modes"].as_array_mut().expect("modes") {
        let x = m["output_shape"][1].as_f64().expect("a shape");
        m["output_shape"][1] = json!(x * 0.01);
    }
    let sb = serde_json::to_vec(&st).expect("a JSON value");
    std::fs::write(root.join("structure.json"), &sb).expect("structure written");
    case["structure"]["sha256"] = json!(sha256_hex(&sb));
    case["run"]["noise"] = json!({"rms": 0.001, "seed": 3});
    case["run"]["guard"] = json!(guard);
    (root, case)
}

#[test]
fn a_run_held_for_coherence_ends_coherence_hold_with_no_play() {
    for guard in ["default", "widened"] {
        let (root, case) = coherence_fixture(&format!("coherence-{guard}"), guard);
        let (exit, v) = run_json(&root, &case);
        let o = &v["outcome"];
        assert_eq!(exit, 1, "{o}");
        assert_eq!(o["class"], "coherence_hold", "{guard}: {o}");
        assert_eq!(o["reached_end"], false);
        assert_eq!(o["plays"], 0, "{o}");
        assert_eq!(v["plays"].as_array().expect("plays").len(), 0);
        assert!(o["engine_outcome"].is_null(), "{o}");
        // The control under the floor, with its share as the identification gives it.
        let trusted = v["identification"]["trusted_pct"]
            .as_array()
            .expect("trusted_pct")
            .clone();
        let h = &o["coherence_hold"];
        assert_eq!(h["floor_pct"], 50.0, "{h}");
        assert_eq!(h["controls"], json!(["c02"]), "{h}");
        assert_eq!(h["trusted_pct"], json!([trusted[1].clone()]), "{h}");
        assert!(trusted[0].as_f64().expect("a share") >= 50.0, "{trusted:?}");
        assert!(trusted[1].as_f64().expect("a share") < 50.0, "{trusted:?}");
        let detail = o["detail"].as_str().expect("detail");
        assert!(
            detail.contains("c02") && !detail.contains("c01"),
            "{detail}"
        );
        let _ = std::fs::remove_dir_all(&root);
    }
}

#[test]
fn a_run_held_for_coherence_whose_prediction_then_fails_ends_coherence_hold() {
    // Noise 100 times stronger: no control reaches its coherence, the engine sets the
    // hold, and the prediction it forms next is refused (nothing identified in the
    // band), so the identification returns an error with the run held.
    let (root, mut case) = coherence_fixture("coherence-err", "widened");
    case["run"]["noise"] = json!({"rms": 0.1, "seed": 3});
    let (exit, v) = run_json(&root, &case);
    let o = &v["outcome"];
    assert_eq!(exit, 1, "{o}");
    assert_eq!(o["class"], "coherence_hold", "{o}");
    assert_eq!(o["plays"], 0, "{o}");
    assert_eq!(v["plays"].as_array().expect("plays").len(), 0);
    let trusted = v["identification"]["trusted_pct"]
        .as_array()
        .expect("trusted_pct")
        .clone();
    let h = &o["coherence_hold"];
    assert_eq!(h["controls"], json!(["c01", "c02"]), "{h}");
    assert_eq!(h["trusted_pct"], json!(trusted), "{h}");
    let detail = o["detail"].as_str().expect("detail");
    assert!(detail.contains("the prediction was refused"), "{detail}");
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn an_identification_that_fails_without_the_hold_stays_refused_by_engine() {
    // No output responds and there is no noise: the engine refuses the identification
    // before it takes a model, so it never sets the coherence hold.
    let (root, mut case) = fixture("silent");
    let mut st = structure_json();
    for m in st["modes"].as_array_mut().expect("modes") {
        m["output_shape"] = json!([0.0, 0.0, 0.0]);
    }
    let sb = serde_json::to_vec(&st).expect("a JSON value");
    std::fs::write(root.join("structure.json"), &sb).expect("structure written");
    case["structure"]["sha256"] = json!(sha256_hex(&sb));
    let (exit, v) = run_json(&root, &case);
    let o = &v["outcome"];
    assert_eq!(exit, 1, "{o}");
    assert_eq!(o["class"], "refused_by_engine", "{o}");
    assert_eq!(o.get("coherence_hold"), Some(&Value::Null), "{o}");
    assert_eq!(o["plays"], 0, "{o}");
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn a_run_that_reaches_its_coherence_has_no_coherence_hold() {
    let (root, case) = fixture("coherent");
    let (exit, v) = run_json(&root, &case);
    let o = &v["outcome"];
    assert_ne!(o["class"], "coherence_hold", "{o}");
    // Written on every run, null where the engine did not hold for coherence.
    assert_eq!(o.get("coherence_hold"), Some(&Value::Null), "{o}");
    assert!(!v["plays"].as_array().expect("plays").is_empty(), "{o}");
    assert_eq!(exit, if o["reached_end"] == true { 0 } else { 1 });
    for s in v["identification"]["trusted_pct"]
        .as_array()
        .expect("trusted_pct")
    {
        assert!(s.as_f64().expect("a share") >= 50.0, "{s}");
    }
    let _ = std::fs::remove_dir_all(&root);
}
