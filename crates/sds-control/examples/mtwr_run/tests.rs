//! The runner's own checks: a case is refused by its cause and nothing is written; a run of
//! a tiny structure leaves the folder the format describes, marked SIM; a run folder is
//! never overwritten.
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
    let e = run(&cp, root, &out, false)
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
    let e = run(&cp, &root, &out, false).err().expect("refused");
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
    let done = run(&cp, &root, &out, true).expect("the case runs");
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
    let e = run(&cp, &root, &out, false).err().expect("refused");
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
    let done = run(&cp, root, &out, false).expect("the case runs");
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
